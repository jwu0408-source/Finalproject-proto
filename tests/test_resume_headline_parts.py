"""머리말 칸 구분(지원 직무 · 소개 첫 줄 · 둘째 줄)이 양식 → 저장 → 양식 왕복에서 합쳐지지 않는다 (직무 줄이 '지원'으로 끝나지 않아도)."""
from interview_app.config import load_settings
from interview_app.s0.resume_form import form_from_raw, raw_from_form

S = load_settings()
FORM = {"headline": "서비스 개발-백엔드 딥러닝으로 흉부 영상 모델을 학습해 왔습니다.", "pii": {"name": "배소연"},
        "headline_parts": {"job": "서비스 개발-백엔드", "l1": "딥러닝으로 흉부 영상 모델을 학습해 왔습니다.", "l2": ""}}


def test_parts_survive_the_round_trip_so_the_job_is_not_mixed_into_the_intro():
    raw = raw_from_form(FORM, S, candidate_code="C1", posting_code="P1")
    assert raw["headline_parts"] == {"job": "서비스 개발-백엔드", "l1": "딥러닝으로 흉부 영상 모델을 학습해 왔습니다.", "l2": ""}
    back = form_from_raw(raw, raw["pii"])
    assert back["headline_parts"]["job"] == "서비스 개발-백엔드" and back["headline"] == FORM["headline"]


def test_old_stored_resumes_without_parts_still_load():
    raw = raw_from_form({"headline": "한 줄", "pii": {}}, S, candidate_code="C1", posting_code="P1")
    assert "headline_parts" not in raw and "headline_parts" not in form_from_raw(raw, {})
