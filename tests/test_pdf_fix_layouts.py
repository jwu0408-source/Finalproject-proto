"""PDF 읽기 뒤 코드 보정: 학점·만점, 프로젝트 주제/이름 (모델이 틀리던 실제 사례, EMB-A수상_차민재.pdf)."""
from interview_app.s0.pdf_extract import fix_known_layouts

TEXT = "학력사항\n2009.03 - 2015.02\n바다대학교 / 전자공학과 / 3.5·4.5\n졸업"


def test_gpa_and_scale_are_read_from_the_pdf_line():
    raw = {"educations": [{"school": "바다대학교", "gpa": 4.5, "gpa_scale": None}], "projects": []}
    fix_known_layouts(raw, TEXT)
    assert (raw["educations"][0]["gpa"], raw["educations"][0]["gpa_scale"]) == (3.5, 4.5)


def test_no_gpa_in_the_line_leaves_the_model_values():
    raw = {"educations": [{"school": "한빛대", "gpa": None, "gpa_scale": None}], "projects": []}
    fix_known_layouts(raw, "한빛대 / 컴퓨터공학 / 졸업")
    assert raw["educations"][0]["gpa"] is None


def test_merged_topic_and_title_are_split_only_when_topic_is_empty():
    raw = {"educations": [], "projects": [{"title": "드론 통신 끊김 대응 / 통신 단절 안전 복귀", "topic": ""}, {"title": "A / B", "topic": "주제"}]}
    fix_known_layouts(raw, "")
    assert (raw["projects"][0]["topic"], raw["projects"][0]["title"]) == ("드론 통신 끊김 대응", "통신 단절 안전 복귀")
    assert (raw["projects"][1]["topic"], raw["projects"][1]["title"]) == ("주제", "A / B")
