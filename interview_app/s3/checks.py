"""S3 checks (코드, S3 TRD v0.2 4.1 '확인 필요' 칸의 코드 몫): 결시·장애·감독 이벤트, 기준선 근처, 코딩 점수 ↔ 3번 설명, 점수 확정 아님.
답변 사이 모순·이력서 ↔ 답변 대조는 judge가 찾아 같은 칸에 합친다. 이 파일은 LLM을 부르지 않고 숫자는 설정·DB 값만 쓴다.
각 항목: {"kind", "text", "refs"} — text는 담당관 화면에 그대로 나가는 존댓말 한 문장(ID 없음)."""
from __future__ import annotations

from interview_app.config import Settings
from interview_app.s3.load import S3Input

STATUS_TEXT = {"silent": "무응답", "no_stt": "음성 인식 실패", "nostt": "음성 인식 실패", "timeout": "시간 초과", "quit": "중단"}


def run_checks(inp: S3Input, settings: Settings) -> list[dict]:
    out: list[dict] = []
    margin = settings.get("final.near_gate_margin")
    g = inp.gate
    if g["coding_min"] is None:
        out.append({"kind": "gate", "text": "코딩 3번 등급이 없어 추천 기준을 확인할 수 없습니다.", "refs": [{"src": "coding", "id": "3"}]})
    elif g["q3"] is not None and abs(g["q3"] - g["coding_min"]) <= margin:
        out.append({"kind": "gate", "text": "코딩 3번 점수가 추천 기준선 근처입니다. 담당관 확인이 필요합니다.", "refs": [{"src": "coding", "id": "3"}]})
    if g["tech"] is not None and abs(g["tech"] - g["tech_min"]) <= margin:
        out.append({"kind": "gate", "text": "화상 기술 점수가 추천 기준선 근처입니다. 담당관 확인이 필요합니다.", "refs": []})
    if inp.result and inp.result["provisional"]:
        out.append({"kind": "provisional", "text": "평가하지 못한 문항이 있어 화상 기술 점수가 확정이 아닙니다. 담당관이 해당 문항 답변을 직접 확인해 주세요.",
                    "refs": [{"src": "turn", "id": str(i)} for i in _unmeasured(inp)]})
    for t in inp.turns:
        if t["track"] == "tech" and t["answer_status"] in ("silent", "nostt", "timeout", "quit"):
            out.append({"kind": "event", "text": f"{t['item']}번 문항에서 {STATUS_TEXT[t['answer_status']]}이(가) 있었습니다.",
                        "refs": [{"src": "turn", "id": str(t["item"])}]})
        if t["fallback"] and t["track"] == "tech":
            out.append({"kind": "fallback", "text": f"{t['item']}번 문항은 근거 문서를 찾지 못해 기본 질문으로 진행했습니다.",
                        "refs": [{"src": "turn", "id": str(t["item"])}]})
        g_ = (t["checks"] or {}).get("guard")
        if g_ and not g_.get("ok", True):
            out.append({"kind": "question_low_trust", "text": f"{t['item']}번 꼬리 질문은 검사에 실패해 질문 신뢰도가 낮습니다.",
                        "refs": [{"src": "turn", "id": str(t["item"])}]})
    for slot, s in sorted(((inp.coding or {}).get("slots") or {}).items()):
        if s.get("note_suspect"):
            out.append({"kind": "coding_note", "text": f"코딩 {slot}번 코드 설명에 평가 지시로 보이는 문장이 있어 참고하지 않았습니다.",
                        "refs": [{"src": "coding", "id": str(slot)}]})
        ex = s.get("explain") or ""
        if ex and any(w in ex for w in ("다릅니다", "맞지 않", "일치하지")):
            out.append({"kind": "coding_explain", "text": f"코딩 {slot}번은 지원자 설명과 코드가 일치하지 않는다는 리뷰 의견이 있습니다.",
                        "refs": [{"src": "coding", "id": str(slot)}]})
    for f in inp.flags:
        if f.startswith("missing:"):
            out.append({"kind": "missing", "text": {"missing:screening": "1차 서류 평가 기록이 없습니다.", "missing:coding": "코딩 테스트 기록이 없습니다.",
                                                    "missing:handoff": "1차 인계 정보가 없어 2번 질문은 기본 질문으로 진행했습니다.",
                                                    "missing:interview_result": "화상 면접 결과가 없습니다."}.get(f, f), "refs": []})
    return out


def _unmeasured(inp: S3Input) -> list[int]:
    return [t["item"] for t in inp.turns if t["track"] == "tech" and t["total"] is None and t["answer_status"] not in ("silent", "nostt", "timeout", "quit")]
