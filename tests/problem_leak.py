"""지원자에게 나가는 문제(API·화면)에 모범 답안(정답 코드)·비공개 케이스·등급·유형 표시가 없는지 **직접** 확인하는 검사 (CT-34).
단어 일치("solution" 등)로 검사하지 않는다 — 문제 지문은 함수 이름(`solution`)·`return` 같은 정상 표현을 쓴다. 대신 참조 데이터(모범 풀이 코드·해설·비공개 케이스·등급·유형 이름)가
응답에 들어 있는지를 본다."""
from __future__ import annotations

import json
import re

from interview_app.s1.engine import problems as PR

PUBLIC_KEYS = {"statement", "title", "예시", "입력", "출력", "제약", "설명", "mode", "limit_ms", "slot"}      # 지원자 문제 화면이 받는 칸의 전부 (설명 = 예제 설명, 문제 지문의 공개 부분 — problems.public_view 도 같은 목록)
MIN_CODE_LINE = 12                                                                                    # 모범 풀이 코드에서 이 글자 수 이상인 줄이 그대로 나오면 유출로 본다
MIN_EXPECTED = 6                                                                                      # 비공개 케이스 기대 출력은 이 길이 이상일 때만 글자 일치로 본다(짧은 숫자는 우연히 겹침)


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def problem_leaks(view: dict, ref: dict) -> list[str]:
    """view = 지원자에게 보내는 문제(exam.public_problem 결과), ref = 정답 쪽 원본(problems.get(pid)). 유출 항목 목록(비어 있으면 유출 없음)."""
    out: list[str] = []
    extra = sorted(set(view) - PUBLIC_KEYS)
    if extra:
        out.append(f"허용되지 않은 칸이 응답에 있다: {extra}")
    blob = json.dumps(view, ensure_ascii=False)
    nb = _norm(blob)
    for key in ("ref_python", "ref_java"):                                                            # 모범 풀이(정답 코드)
        lines = [ln for ln in (ref.get(key) or "").splitlines() if len(_norm(ln)) >= MIN_CODE_LINE]
        hit = [ln.strip() for ln in lines if _norm(ln) in nb]
        if hit:
            out.append(f"{key} 의 코드 줄이 응답에 있다: {hit[:2]}")
    for label, what in ((ref.get("tier_label"), "등급 표시"), (PR.TYPE_NAMES.get(ref.get("type") or ""), "유형 이름")):
        if label and label in blob:
            out.append(f"{what}('{label}')가 응답에 있다")
    sample_outs = {_norm(s.get("output", "")) for s in ref.get("samples") or []}
    for c in ref.get("cases") or []:                                                                  # 비공개 케이스: 시드·해시, 예시가 아닌 긴 기대 출력
        for key in ("seed", "hash"):
            if c.get(key) not in (None, "") and len(str(c[key])) >= 8 and str(c[key]) in blob:
                out.append(f"비공개 케이스 {key} 가 응답에 있다")
        exp = _norm(str(c.get("expected", "")))
        if len(exp) >= MIN_EXPECTED and exp not in sample_outs and exp in nb:
            out.append(f"비공개 케이스 기대 출력 '{exp[:20]}' 이 응답에 있다")
    return out
