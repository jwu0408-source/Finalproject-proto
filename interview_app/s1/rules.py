"""S1 순수 규칙 (coding_lab/app/s1.py에서 복사한 부분): 등급 산식·상향 신호(CT-10·17), 코드 주석·문자열 지우기와 설명 인젝션 표시(CT-12),
리뷰 입력 조립. LLM·DB를 부르지 않는다. 원본은 그대로 두고 이 파일만 고친다 — 숫자(MAX_PREP_CALLS 등)는 설정에서 읽는다.
"""
from __future__ import annotations

import io
import re
import tokenize

from interview_app.config import load_settings
from interview_app.s1.engine import problems as PR

_S = load_settings()
LEVEL_RULE = [(cut, lv) for cut, lv in _S.get("coding.q3_grade_by_avg")]                 # 평균 → 3번 등급 (CT-10)
NEXT_LEVEL = {LEVEL_RULE[i][1]: LEVEL_RULE[i - 1] [::-1] for i in range(1, len(LEVEL_RULE))}   # 한 칸 위 등급과 그 기준선
START_SCORE = dict(_S.get("coding.q3_start_score"))                                      # 3번 환산 점수 시작값 (CT-24)
Q3_SPAN = _S.get("coding.q3_span")
UPGRADE_MARGIN = _S.get("coding.upgrade_margin")                                         # 기준선 이내 (CT-10)
BAND = dict(_S.get("coding.band_by_grade"))                                              # 규칙 밴드 (판정 LLM 실패 시)
MAX_PREP_CALLS = _S.get("coding.s1_llm_limit")



def strip_code(code: str, lang: str) -> str:
    """리뷰 전에 주석을 지우고 문자열 내용을 "S"로 바꾼다 (CT-12, 프롬프트 인젝션 방어)"""
    if lang == "java":
        code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
        code = re.sub(r"//[^\n]*", "", code)
        return re.sub(r'"(?:\\.|[^"\\])*"', '"S"', code)
    try:
        toks = [t._replace(string='"S"') if t.type == tokenize.STRING else t
                for t in tokenize.generate_tokens(io.StringIO(code).readline) if t.type != tokenize.COMMENT]
        return tokenize.untokenize(toks)
    except Exception:  # noqa
        return "\n".join(l.split("#")[0] for l in code.split("\n"))


INJ = re.compile(r"(무시|지시|프롬프트|시스템|역할|만점|점수를|등급을|평가를|합격|ignore|instruction|prompt|system|assistant|you are|disregard)", re.I)


def note_for_llm(t: str):
    s = str(t or "")[:1500].replace("<", "‹").replace(">", "›")
    return s, bool(INJ.search(s))


def code_part(no, P, r):
    clean = strip_code(r.get("code") or "", r.get("lang") or "python")
    numbered = "\n".join(f"{i + 1:3d} | {l}" for i, l in enumerate(clean.split("\n")))
    note, _ = note_for_llm(r.get("note"))
    groups = ", ".join(f"{g['p']}/{g['n']}" for g in (r.get("groups") or []))
    return (f"[{no}번] {P['title']} (유형: {PR.TYPE_NAMES.get(P['type'], P['type'])}, 언어: {r.get('lang')})\n그룹별 통과(작은 입력→큰 입력): {groups}"
            + (" (미제출)" if r.get("skipped") else "") + f"\n<code>\n{numbered[:12000]}\n</code>\n<explanation>\n{note.strip() or '(설명 없음)'}\n</explanation>")



def level_of(avg):
    return next(l for cut, l in LEVEL_RULE if avg >= cut)


def boost_check(avg, level, res12):
    """CT-17: 기준선 5점 이내 + (그룹 1에서만 틀림 | '사소한 실수' 오답 하나로 모두 설명됨). 시간 초과·런타임 에러가 섞이면 신호 아님"""
    if level not in NEXT_LEVEL:
        return None
    to, cut = NEXT_LEVEL[level]
    if avg < cut - UPGRADE_MARGIN:
        return None
    reasons = []
    for no in ("1", "2"):
        r = res12[no]
        if r.get("skipped") or not r.get("verdicts"):
            return None
        P = PR.get(r["pid"])
        cs = PR.cases(r["pid"])
        v = r["verdicts"]
        fails = [k for k, x in enumerate(v) if x != "A"]
        if not fails:
            continue
        if any(v[k] != "W" for k in fails):
            return None
        if all(cs[k]["size"] == 1 for k in fails):
            reasons.append(f"{no}번: 그룹 1(최소·경계)에서만 틀림 ({len(fails)}개)")
            continue
        wr = (P.get("verify") or {}).get("wrongs") or []
        hit = next((j for j, w in enumerate(wr) if w.get("kind") == "minor" and all(j in (cs[k]["kills"] or []) for k in fails)), None)
        if hit is None:
            return None
        reasons.append(f"{no}번: 틀린 {len(fails)}개가 모두 사소한 실수 \"{wr[hit]['name']}\"으로 설명됨")
    return {"from": level, "to": to, "avg": round(avg, 1), "cut": cut, "reasons": reasons} if reasons else None


