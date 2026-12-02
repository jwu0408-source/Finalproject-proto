"""S0 handoff 노드 (10_architecture §3 노드 7, 메인 TRD 3.10·FR-71·72). 1차 합격자만.

만드는 것(DB 0032 `handoff`): 면접 확인 필요 목록(화상 1번) · 결핍 가치(화상 2번, TAL-02 가치 5개 중 하나) · HyDE 가상 문서.
결핍 가치 = '근거를 인용할 수 없는 가치'. 유사도는 후보 순서만 정하고 판정은 인용 검사(코드)가 한다.
  1) HyDE 가상 문서(LLM). 인용 근거에서는 뺀다.
  2) 가치별 커버리지(행동 지표 ↔ 지원자 문장+HyDE 문장 최대 코사인) → z 점수가 낮은 순 후보 2개
  3) 후보 가치마다 LLM에 '이 행동 지표를 보여 주는 이력서 문장을 인용하라, 없으면 빈 문자열'. 인용이 가린 이력서에 있는지 코드가 검사
  4) 인용 없는 가치 = 결핍 / 둘 다 있으면 커버리지가 가장 낮은 가치(weak_basis = lowest_coverage)
실패 처리(아키텍처 §11): HyDE 실패 → HyDE 없이 진행, 가치 인용 확인·임베딩 실패 → 결핍 가치 없이 저장. flags에 기록.
401·403(AuthError)만 멈춘다. 저장과 상태 변경(screen_passed → coding_waiting)은 한 트랜잭션, 같은 키로 덮어쓴다.
LLM은 상태를 바꾸지 않는다. 외부로 나가는 글은 가린 글(이름·학교·회사·연락처)이고, 라우터가 보내기 직전 낱말을 다시 검사한다.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import psycopg

from interview_app.db import error_code
from interview_app.llm.providers import AuthError, LLMError
from interview_app.llm.router import LLMRouter, parse_json
from interview_app.s0.lab import masking
from interview_app.s0.lab.cfg import MAX_TOKENS_SUMMARY
from interview_app.s0.lab.evaluate import NEGATION, blind_resume, norm

PROMPTS = Path(__file__).resolve().parent / "lab" / "prompts"
VALUES = ("OWN", "COL", "INT", "CUS", "GRW")          # TAL-02 가치 5개 (DB 0032 CHECK와 같음)
TAL_DOC = "TAL-02"
INDICATOR = re.compile(r"행동 지표:\s*(.+)")
INDICATOR_ITEM = re.compile(r"\d+\)\s*")
SENTENCE_END = re.compile(r"(?<=[.!?。])\s+|\n+")


def prompt_text(name: str, **fill: str) -> str:
    text = (PROMPTS / f"{name}.md").read_text(encoding="utf-8")
    for k, v in fill.items():
        text = text.replace("{{" + k + "}}", v)
    return text


def indicators(cur) -> dict[str, list[str]]:
    """TAL-02 가치별 행동 지표 문장. 가치마다 하나라도 없으면 멈춘다(문서 문제)."""
    out: dict[str, list[str]] = {}
    for v in VALUES:
        cur.execute("SELECT chunk_text FROM v_search_chunks WHERE chunk_id=%s", (f"{TAL_DOC}#{v}",))
        row = cur.fetchone()
        m = INDICATOR.search(row[0]) if row else None
        items = [x.strip() for x in INDICATOR_ITEM.split(m.group(1)) if x.strip()] if m else []
        if not items:
            raise LookupError(f"{TAL_DOC}#{v}: 행동 지표가 없습니다 (인재상 문서 확인)")
        out[v] = items
    return out


def split_sentences(text: str) -> list[str]:
    return [s.strip(" -•\t") for s in SENTENCE_END.split(text) if len(s.strip(" -•\t")) >= 8]


def masked_resume_text(cur, app_id: int) -> tuple[str, list[str]]:
    """가린 이력서(1차와 같은 본문) + 합격 후 서술(입사후포부·성격 장단점). 두 번째는 가려서 붙인다."""
    text, banned = blind_resume(cur, app_id)
    terms = masking.terms_for(cur, app_id)
    cur.execute("""SELECT e.item, e.body FROM resume_essays e JOIN resumes r USING (resume_id)
                   WHERE r.application_id=%s AND e.item IN ('입사후포부','성격장단점') ORDER BY e.item""", (app_id,))
    extra = [f"[{item}]\n{masking.apply(body, terms)[0]}" for item, body in cur.fetchall()]
    return "\n\n".join([text, *extra]), banned


def coverage(embedder, inds: dict[str, list[str]], sentences: list[str]) -> dict[str, float]:
    """가치별 커버리지 = 행동 지표마다 지원자 문장과의 최대 코사인을 구해 평균 (임베딩은 정규화되어 있음)."""
    S = np.asarray(embedder(sentences), dtype="float32")
    cov = {}
    for v, items in inds.items():
        I = np.asarray(embedder(items), dtype="float32")
        cov[v] = round(float(np.mean(np.max(I @ S.T, axis=1))), 4)
    return cov


def zscores(cov: dict[str, float], population: list[dict[str, float]]) -> dict[str, float]:
    """가치마다 지원자 전체(저장된 handoff 포함)의 평균·표준편차로 보정. 모집단이 1명이면 보정 없이 커버리지 그대로."""
    pop = [*population, cov]
    if len(pop) < 2:
        return dict(cov)
    out = {}
    for v in VALUES:
        xs = np.array([p[v] for p in pop if v in p])
        sd = float(xs.std()) or 1.0
        out[v] = round((cov[v] - float(xs.mean())) / sd, 3)
    return out


def check_in_list(cur, app_id: int) -> list[dict]:
    """1차 check_in_interview(면접에서 확인할 점) + '부족' 요건 → 화상 1번 재료 (이력서 TRD 10.2)."""
    cur.execute("""SELECT evaluation_id, opinion -> 'check_in_interview' FROM screening_evaluations
                   WHERE application_id=%s AND verify_status='passed' ORDER BY evaluation_id DESC LIMIT 1""", (app_id,))
    row = cur.fetchone()
    if not row:
        return []
    items = [{"kind": "check_in", "text": t} for t in (row[1] or []) if isinstance(t, str) and t.strip()]
    cur.execute("SELECT requirement_id, requirement FROM screening_labels WHERE evaluation_id=%s AND label='부족' ORDER BY requirement_id",
                (row[0],))
    return items + [{"kind": "weak_requirement", "requirement_id": rid, "text": text} for rid, text in cur.fetchall()]


def ask_json(router: LLMRouter, prompt: str, banned: list[str], consent: bool, node: str) -> dict | None:
    """JSON 하나를 받는다. 형식이 틀리면 1회 다시 요청. 호출 실패·형식 실패는 None(대체 경로). AuthError만 던진다."""
    for _ in (1, 2):
        try:
            text = router.call(prompt, (0,), node=node, consent_overseas=consent, banned_words=banned,
                               max_tokens=MAX_TOKENS_SUMMARY, profile="handoff")
        except AuthError:
            raise
        except LLMError:
            return None
        data = parse_json(text)
        if data is not None:
            return data
    return None


def build_handoff(conn: psycopg.Connection, router: LLMRouter, embedder, application_id: int, *,
                  consent_overseas: bool = True) -> dict:
    flags: list[str] = []
    with conn.cursor() as cur:
        resume, banned = masked_resume_text(cur, application_id)
        inds = indicators(cur)
        cur.execute("""SELECT h.coverage FROM handoff h WHERE h.application_id <> %s AND h.coverage <> '{}'::jsonb""",
                    (application_id,))
        population = [r[0] for r in cur.fetchall()]
        checks = check_in_list(cur, application_id)

    hyde_doc = None                                                      # 1) HyDE: 실패하면 없이 진행
    d = ask_json(router, prompt_text("hyde_profile", resume=resume), banned, consent_overseas, "handoff.hyde")
    if d and isinstance(d.get("hyde_doc"), str) and d["hyde_doc"].strip():
        hyde_doc = d["hyde_doc"].strip()
    else:
        flags.append("hyde_failed")

    weak_value = weak_basis = None
    cov: dict[str, float] = {}
    try:                                                                 # 2) 커버리지·z
        sentences = split_sentences(resume) + (split_sentences(hyde_doc) if hyde_doc else [])
        cov = coverage(embedder, inds, sentences)
        z = zscores(cov, population)
        order = sorted(VALUES, key=lambda v: z[v])
        candidates = order[:2]
    except Exception as e:                                               # 임베딩 모델·메모리 오류: 결핍 가치 없이 저장
        flags.append(f"embed_failed:{type(e).__name__}")
        candidates = []

    if candidates:                                                       # 3) 인용 확인 (HyDE 문장은 근거가 아니다)
        values_txt = "\n".join(f"- {v}: " + " / ".join(inds[v]) for v in candidates)
        d = ask_json(router, prompt_text("value_quote", values=values_txt, resume=resume), banned, consent_overseas,
                     "handoff.value_quote")
        if d is None or not isinstance(d.get("values"), list):
            flags.append("value_quote_failed")
        else:
            resume_n, valid = norm(resume), {}
            for it in d["values"]:
                if isinstance(it, dict) and it.get("value") in candidates:
                    q = (it.get("quote") or "").strip()
                    valid[it["value"]] = bool(q) and norm(q) in resume_n and not NEGATION.search(q)
            lacking = [v for v in candidates if not valid.get(v)]
            if lacking:                                                  # 4) 결핍 = 인용 없는 가치
                weak_value, weak_basis = lacking[0], "no_citation"
            else:
                weak_value, weak_basis = candidates[0], "lowest_coverage"

    with conn.transaction(), conn.cursor() as cur:                       # 저장 + 상태 변경 한 트랜잭션 (같은 키로 덮어씀)
        cur.execute("""INSERT INTO handoff (application_id, check_in_list, weak_value, weak_basis, coverage, hyde_doc,
                                            llm_model, prompt_version, flags)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (application_id) DO UPDATE SET check_in_list=EXCLUDED.check_in_list,
                         weak_value=EXCLUDED.weak_value, weak_basis=EXCLUDED.weak_basis, coverage=EXCLUDED.coverage,
                         hyde_doc=EXCLUDED.hyde_doc, llm_model=EXCLUDED.llm_model, prompt_version=EXCLUDED.prompt_version,
                         flags=EXCLUDED.flags""",
                    (application_id, json.dumps(checks, ensure_ascii=False), weak_value, weak_basis,
                     json.dumps(cov), hyde_doc, router.external.model if consent_overseas else router.onprem.model,
                     "handoff_v1", flags))
        cur.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s AND status='screen_passed'",
                    (application_id,))
    return {"weak_value": weak_value, "weak_basis": weak_basis, "flags": flags}


def handoff_node(conn: psycopg.Connection, router: LLMRouter, embedder, application_id: int, *,
                 consent_overseas: bool = True) -> dict:
    """DB 트리거 오류(합격 전 등)는 flags로 돌려주고 그래프를 멈추지 않는다."""
    try:
        return build_handoff(conn, router, embedder, application_id, consent_overseas=consent_overseas)
    except psycopg.errors.Error as e:
        return {"weak_value": None, "weak_basis": None, "flags": [f"handoff:{error_code(e)}"]}
