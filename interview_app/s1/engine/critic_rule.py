"""critic 실행 기준 B안 (11-07 계정주) + #7·#9 (11-07 16:14).

- 실행: 틀린 문제의 출제 유형 키 집합 ∩ RRF Top 3의 유형 키 집합 = ∅ → S1.critic 1회.
- 생략: 틀린 문제가 없으면(1·2번 모두 100점, 또는 #7 기준에서 모두 빠짐).
- #7 '틀린 문제' 기준 두 가지를 모두 계산해 기록한다:
    lt100      = 부분 점수 100 미만
    minor_excl = 100 미만 중, 상향 신호(사소한 실수, CT-17)가 있는 문제는 뺀다
- #9 Top 3 유형 세기 두 가지를 모두 계산해 기록한다:
    unit    = 단위 코드(UNT-A)의 algo= 키만
    unit_jd = + JD 항목의 '연결 알고리즘 유형' 칸 키
- 실제 분기는 CT_CRITIC_WRONG·CT_CRITIC_COUNT 설정값 하나만 쓴다. 평가 세트로 4조합 발동 수를 비교 보고한 뒤 계정주가 확정.
- 틀린 문제 유형의 단위 코드가 코퍼스에 아예 없어서 걸린 경우는 '단위 코드 보강 필요 유형'으로 기록한다.
LLM·검색 호출 없음 (서버가 아는 채점 결과와 문서 META만 씀).
"""
from __future__ import annotations

from . import problems as PR

WRONG_RULES = ("lt100", "minor_excl")
COUNT_RULES = ("unit", "unit_jd")


def minor_signal(r: dict) -> str | None:
    """한 문제의 상향 신호(CT-17과 같은 조건). 있으면 이유 글, 없으면 None."""
    v = r.get("verdicts") or []
    fails = [k for k, x in enumerate(v) if x != "A"]
    if not fails or any(v[k] != "W" for k in fails):   # 시간 초과·런타임 에러가 섞이면 신호 아님
        return None
    cs = PR.cases(r["pid"])
    if all(cs[k]["size"] == 1 for k in fails):
        return "그룹 1에서만 틀림"
    wr = (PR.get(r["pid"]).get("verify") or {}).get("wrongs") or []
    hit = next((j for j, w in enumerate(wr) if w.get("kind") == "minor" and all(j in (cs[k]["kills"] or []) for k in fails)), None)
    return f"사소한 실수 \"{wr[hit]['name']}\"" if hit is not None else None


def wrong_types(res12: dict, rule: str) -> tuple[list[str], list[dict]]:
    out, why = [], []
    for no in ("1", "2"):
        r = res12.get(no) or {}
        if not r.get("pid") or r.get("partial", 100) >= 100:
            continue
        t = PR.get(r["pid"])["type"]
        sig = minor_signal(r) if r.get("verdicts") else None
        if rule == "minor_excl" and sig:
            why.append({"no": no, "type": t, "excluded": sig})
            continue
        why.append({"no": no, "type": t, "partial": r.get("partial")})
        if t not in out:
            out.append(t)
    return out, why


def top_types(top: list[dict], rule: str) -> list[str]:
    out = []
    for x in top:
        if x.get("kind") == "unit" or (rule == "unit_jd" and x.get("kind") == "jd"):
            for t in x.get("types") or []:
                if t not in out:
                    out.append(t)
    return out


def check(res12: dict, top: list[dict], corpus_unit_types: set[str], wrong_rule: str, count_rule: str) -> dict:
    """모든 조합을 계산하고, 설정된 조합의 판정을 run으로 돌려준다."""
    combos = {}
    for wr in WRONG_RULES:
        wt, why = wrong_types(res12, wr)
        for cr in COUNT_RULES:
            tt = top_types(top, cr)
            overlap = sorted(set(wt) & set(tt))
            run = bool(wt) and not overlap
            combos[f"{wr}/{cr}"] = {"run": run, "wrong_types": wt, "top_types": tt, "overlap": overlap,
                                   "reason": ("틀린 문제 없음 → 생략" if not wt else
                                              f"겹친 유형 {overlap} → generate" if overlap else "유형이 하나도 안 겹침 → critic"),
                                   "wrong_detail": why}
    used = f"{wrong_rule}/{count_rule}"
    c = combos[used]
    if not top:                                # 검색 결과가 비면(코퍼스 없음 등) 예전처럼 critic
        c = dict(c, run=True, reason="Top 3 없음 → critic")
    need_more = sorted(t for t in c["wrong_types"] if t not in corpus_unit_types) if c["run"] else []
    return {"rule": used, "run": c["run"], "reason": c["reason"], "overlap": c["overlap"], "wrong_types": c["wrong_types"],
            "top_types": c["top_types"], "needs_unit_types": need_more, "combos": combos}
