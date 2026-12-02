"""S3 공고 단위 LLM 순위 에이전트 rank_agent (S3 TRD v0.2 5.2).

- 대상은 결론 recommend인 지원자만. 이진 삽입: 순위표 가운데와 비교해 이기면 위 절반, 지면 아래 절반 (n명이면 비교 ≤ ⌈log₂(n+1)⌉).
- 한 번의 비교 = 호출 2회: (A,B)·(B,A) 두 번 묻는다(위치 편향). 엇갈리면 동급 → 점수 순. 이름 대신 A·B, 보고서만 읽는다(감정·꼬리 원문 없음).
- 출력 검사: winner, 이유 reason_max_sentences 문장 이내, refs가 두 보고서의 실제 칸을 가리킴, 감정·해석 낱말 없음. 어기면 1회 재요청 → 그 비교는 점수 순.
- 실패한 지원자는 점수 순 자리(source score_fallback). 순위표는 멈추지 않는다. 401·403만 멈춘다.
- 비교마다 rank_comparison, 순위표는 llm_ranking_run·llm_ranking에 새 판으로 쌓는다(고치지 않음). 공고별 잠금(advisory lock), 한 번에 한 명.
  연결은 autocommit이어야 한다(비교 기록이 LLM 호출 사이에 바로 남도록) — 부르는 쪽(posting.py)이 맞춘다.
- 확정 패스: 공고 평가가 끝나면 상위 finalize_top명을 앞에서부터 인접 쌍으로 다시 비교(≤ finalize_max_compares), 바뀌면 자리 바꿈. 바뀐 게 없어도 finalize 판을 남긴다.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

import psycopg
from pydantic import BaseModel, ValidationError, field_validator

from interview_app.config import Settings
from interview_app.llm.providers import AuthError, LLMError
from interview_app.llm.router import LLMRouter, parse_json
from interview_app.s3.load import load

PROMPT_FILE = Path(__file__).resolve().parent / "prompts" / "rank_v1.md"
PROMPT_VERSION = "rank_v1"
SECTIONS = ("scores", "tech_strengths", "tech_weaknesses", "nontech", "contradictions", "overall", "conclusion_reason")


class RankRef(BaseModel):
    side: str
    section: str
    ord: int

    @field_validator("side")
    @classmethod
    def _side(cls, v: str) -> str:
        if v not in ("A", "B"):
            raise ValueError("side는 A 또는 B")
        return v


class RankOut(BaseModel):
    winner: str
    reason: str
    refs: list[RankRef]

    @field_validator("winner")
    @classmethod
    def _winner(cls, v: str) -> str:
        if v not in ("A", "B"):
            raise ValueError("winner는 A 또는 B")
        return v


@dataclass
class Card:
    app: int
    text: str
    cells: set[tuple[str, int]]            # 가리킬 수 있는 (칸, 번호)
    banned: list[str]
    consent: bool


def _points(items: list[dict], key: str, label: str) -> tuple[list[str], set[tuple[str, int]]]:
    return [f"  [{i}] {x.get('text', '')}" for i, x in enumerate(items, 1)], {(key, i) for i in range(1, len(items) + 1)}


def build_card(conn: psycopg.Connection, app: int) -> Card:
    judge, reason = conn.execute("SELECT judge, conclusion_reason FROM final_report WHERE application_id=%s", (app,)).fetchone()
    q3, tech = conn.execute("SELECT coding_q3_score, tech_score FROM v_final_ranking WHERE application_id=%s", (app,)).fetchone()
    consent = conn.execute("""SELECT consent_api FROM interview_session WHERE application_id=%s ORDER BY session_id DESC LIMIT 1""", (app,)).fetchone()[0]
    inp = load(conn, app)                                          # 가림 낱말(이름·학교 등)과 tier 1·2 forbid 낱말만 쓴다
    banned = sorted(set(inp.resume["banned"]) | {w for t in inp.turns for w in t["forbid"]})
    lines = [f"[1] 코딩 3번 환산 점수: {q3 if q3 is not None else '없음'} / 화상 기술 점수: {tech if tech is not None else '없음'}"]
    cells: set[tuple[str, int]] = {("scores", 1)}
    j = judge or {}
    for key, title in (("tech_strengths", "기술 강점"), ("tech_weaknesses", "기술 약점"), ("contradictions", "확인 필요")):
        body, c = _points(j.get(key) or [], key, title)
        if body:
            lines += [f"{title}:"] + body
            cells |= c
    nt = j.get("nontech") or []
    if nt:
        lines.append("비기술(인재상):")
        lines += [f"  [{i}] {x.get('talent_id')} {x.get('label')}: {x.get('text', '')}" for i, x in enumerate(nt, 1)]
        cells |= {("nontech", i) for i in range(1, len(nt) + 1)}
    if j.get("overall"):
        lines.append(f"총평 [1]: {j['overall']}")
        cells.add(("overall", 1))
    if reason:
        lines.append(f"결론 이유 [1]: {reason}")
        cells.add(("conclusion_reason", 1))
    return Card(app, "\n".join(lines), cells, banned, bool(consent))


def _check(text: str, a: Card, b: Card, settings: Settings) -> tuple[RankOut | None, str]:
    data = parse_json(text)
    if data is None:
        return None, "JSON이 아님"
    try:
        out = RankOut.model_validate(data)
    except ValidationError as e:
        return None, "스키마 불일치: " + "; ".join(f"{'.'.join(map(str, x['loc']))}:{x['type']}" for x in e.errors()[:4])
    if not out.refs:
        return None, "refs가 비어 있음"
    for r in out.refs:
        if (r.section, r.ord) not in (a if r.side == "A" else b).cells:
            return None, f"refs가 보고서에 없는 칸을 가리킴: {r.side} {r.section} {r.ord}"
    if len(re.findall(r"[.!?。]+(?:\s|$)", out.reason.strip())) > settings.get("final.rank.reason_max_sentences"):
        return None, "이유가 정해진 문장 수를 넘음"
    if any(w in out.reason for w in settings.get("affect.banned_words")):
        return None, "해석 낱말이 이유에 있음"
    return out, ""


def _prompt(first: Card, second: Card) -> str:
    p = PROMPT_FILE.read_text(encoding="utf-8")
    p = p.replace("{{card_a}}", first.text).replace("{{card_b}}", second.text)
    assert "{{" not in p
    return p


def _record(conn, posting: str, x: int, y: int, order: str, phase: str, winner: str | None, reason: str | None, refs: list,
            audit, attempt: int, fail: str | None) -> None:
    conn.execute("""INSERT INTO rank_comparison (posting_code, app_a, app_b, asked_order, phase, winner, reason, refs, provider, model,
                                                 prompt_version, attempt, fail_reason)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                 (posting, x, y, order, phase, winner, reason, json.dumps(refs, ensure_ascii=False), audit.provider, audit.model,
                  PROMPT_VERSION, attempt, fail))


def _ask_once(conn, router: LLMRouter, settings: Settings, posting: str, x: Card, y: Card, x_first: bool, phase: str) -> str | None:
    """한 방향 질문. 'x'·'y'(이긴 쪽) 또는 None(호출·검사 실패). 호출 실패는 다시 묻지 않고, 검사 실패는 retry회 재요청."""
    first, second = (x, y) if x_first else (y, x)
    order = "ab" if x_first else "ba"
    consent = first.consent and second.consent
    banned = sorted(set(first.banned) | set(second.banned))
    prompt = _prompt(first, second)
    max_tokens = settings.get("final.rank.max_tokens")
    why = ""
    for attempt in range(1, 2 + settings.get("final.rank.retry")):
        p = prompt if attempt == 1 else prompt + "\n\n## 이전 출력의 문제 (고쳐서 JSON만 다시 출력)\n" + why
        try:
            text = router.call(p, (3,), node="rank_agent", consent_overseas=consent, banned_words=banned, max_tokens=max_tokens, profile="eval")
        except AuthError:
            raise
        except LLMError as e:
            _record(conn, posting, x.app, y.app, order, phase, None, None, [], router.audit[-1], attempt, f"llm_failed: {str(e)[:150]}")
            return None
        out, why = _check(text, first, second, settings)
        a = router.audit[-1]
        if out is not None:
            winner_card = first if out.winner == "A" else second
            who = "a" if winner_card.app == x.app else "b"
            _record(conn, posting, x.app, y.app, order, phase, who, out.reason.strip(), [r.model_dump() for r in out.refs], a, attempt, None)
            return "x" if who == "a" else "y"
        _record(conn, posting, x.app, y.app, order, phase, None, None, [], a, attempt, why)
    return None


def compare(conn, router: LLMRouter, settings: Settings, posting: str, x: Card, y: Card, phase: str) -> str | None:
    """'x'(앞 지원자 승) · 'y' · 'tie'(두 방향이 엇갈림) · None(실패). 위치 편향을 막으려고 (x,y)·(y,x) 두 번 묻는다."""
    r1 = _ask_once(conn, router, settings, posting, x, y, True, phase)
    if r1 is None:
        return None
    if not settings.get("final.rank.compare_both_orders"):
        return r1
    r2 = _ask_once(conn, router, settings, posting, x, y, False, phase)
    if r2 is None:
        return None
    return r1 if r1 == r2 else "tie"


# ─── 순위표 ───────────────────────────────────────────────────

def latest_ranking(conn: psycopg.Connection, posting: str) -> list[tuple[int, str]]:
    return [(a, s) for a, s in conn.execute(
        "SELECT application_id, source FROM v_llm_ranking_latest WHERE posting_code=%s ORDER BY position", (posting,))]


def pending(conn: psycopg.Connection, posting: str) -> list[int]:
    """순위 요청 대기: recommend 보고서가 있는데 최신 순위표에 아직 없는 지원 건(보고서 시각 순). DB가 큐다 — 다시 돌려도 중복이 없다."""
    return [r[0] for r in conn.execute(
        """SELECT r.application_id FROM final_report r JOIN applications a USING (application_id)
           WHERE a.posting_code=%s AND r.conclusion='recommend'
             AND NOT EXISTS (SELECT 1 FROM v_llm_ranking_latest l WHERE l.posting_code=a.posting_code AND l.application_id=r.application_id)
           ORDER BY r.created_at, r.application_id""", (posting,))]


def _score_rank(conn, posting: str) -> dict[int, int]:
    return {a: r for a, r in conn.execute("SELECT application_id, score_rank FROM v_final_ranking WHERE posting_code=%s", (posting,))}


def _write_version(conn, posting: str, phase: str, app: int | None, comps: int, model: str, table: list[tuple[int, str]]) -> int:
    with conn.transaction():
        v = conn.execute("SELECT coalesce(max(version),0)+1 FROM llm_ranking_run WHERE posting_code=%s", (posting,)).fetchone()[0]
        conn.execute("INSERT INTO llm_ranking_run (posting_code, version, phase, application_id, comparisons, model) VALUES (%s,%s,%s,%s,%s,%s)",
                     (posting, v, phase, app, comps, model))
        for pos, (a, src) in enumerate(table, 1):
            conn.execute("INSERT INTO llm_ranking (posting_code, version, application_id, position, source) VALUES (%s,%s,%s,%s,%s)",
                         (posting, v, a, pos, src))
    return v


class _Lock:
    """공고별 잠금: 한 번에 한 명만 순위를 바꾼다 (세션 단위 advisory lock, 비교 중 트랜잭션을 길게 잡지 않으려고)."""
    def __init__(self, conn, posting: str):
        self.conn, self.key = conn, f"rank:{posting}"

    def __enter__(self):
        self.conn.execute("SELECT pg_advisory_lock(hashtext(%s))", (self.key,))
        return self

    def __exit__(self, *exc):
        self.conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (self.key,))


def insert_application(conn: psycopg.Connection, router: LLMRouter, settings: Settings, posting: str, app: int) -> dict:
    """이진 삽입 한 명. 반환: {version, position, source, comparisons, flags}. 이미 순위표에 있으면 아무것도 하지 않는다."""
    with _Lock(conn, posting):
        table = latest_ranking(conn, posting)
        if any(a == app for a, _ in table):
            return {"version": None, "position": None, "source": None, "comparisons": 0, "flags": ["rank:already_ranked"]}
        score = _score_rank(conn, posting)
        new = build_card(conn, app)
        cards: dict[int, Card] = {}
        cap = math.ceil(math.log2(len(table) + 1)) if table else 0
        lo, hi, comps, fallback, flags = 0, len(table), 0, False, []
        while lo < hi:
            mid = (lo + hi) // 2
            other = table[mid][0]
            better_by_score = score.get(app, 10**9) < score.get(other, 10**9)
            if fallback or comps >= cap:
                fallback = True
                new_better = better_by_score
            else:
                cards.setdefault(other, build_card(conn, other))
                res = compare(conn, router, settings, posting, new, cards[other], "insert")
                comps += 1
                if res is None:
                    fallback = True
                    flags.append("rank:compare_failed")
                    new_better = better_by_score
                else:
                    new_better = better_by_score if res == "tie" else res == "x"
            if new_better:
                hi = mid
            else:
                lo = mid + 1
        source = "score_fallback" if fallback else "llm"
        table = table[:lo] + [(app, source)] + table[lo:]
        model = router.audit[-1].model if router.audit else ""
        v = _write_version(conn, posting, "insert", app, comps, model, table)
        return {"version": v, "position": lo + 1, "source": source, "comparisons": comps, "flags": flags}


def finalize(conn: psycopg.Connection, router: LLMRouter, settings: Settings, posting: str) -> dict:
    """확정 패스: 상위 finalize_top명을 앞에서부터 인접 쌍으로 한 번 훑으며 다시 비교, 바뀌면 자리 바꿈. 항상 finalize 판을 남긴다."""
    with _Lock(conn, posting):
        table = latest_ranking(conn, posting)
        if not table:
            return {"version": None, "comparisons": 0, "swaps": 0, "flags": ["rank:nothing_to_finalize"]}
        top = min(len(table), settings.get("final.rank.finalize_top"))
        cap = settings.get("final.rank.finalize_max_compares")
        score = _score_rank(conn, posting)
        cards: dict[int, Card] = {}
        comps = swaps = 0
        flags: list[str] = []
        for i in range(top - 1):
            if comps >= cap:
                flags.append("rank:finalize_cap")
                break
            hi_app, lo_app = table[i][0], table[i + 1][0]                       # 지금 위·아래
            for a in (hi_app, lo_app):
                cards.setdefault(a, build_card(conn, a))
            res = compare(conn, router, settings, posting, cards[lo_app], cards[hi_app], "finalize")      # x = 아래 지원자
            comps += 1
            if res is None:
                flags.append("rank:compare_failed")
                continue
            lower_wins = score.get(lo_app, 10**9) < score.get(hi_app, 10**9) if res == "tie" else res == "x"      # 엇갈림 = 동급 → 점수 순
            if lower_wins:
                table[i], table[i + 1] = table[i + 1], table[i]
                swaps += 1
        model = router.audit[-1].model if router.audit else ""
        v = _write_version(conn, posting, "finalize", None, comps, model, table)
        return {"version": v, "comparisons": comps, "swaps": swaps, "flags": flags}
