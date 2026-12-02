"""PDF 글 읽기: 반복되는 머리글·바닥글 제거(계정주 결정 11-13). 정해진 코드 규칙이고 LLM이 관여하지 않는다."""
import pymupdf
import pytest

from interview_app.s0 import pdf_extract as X
from interview_app.s0.pdf_extract import ExtractError, read_pdf, strip_repeated_edges

W = "가나다라마바사아"          # 쪽마다 다른 글자(숫자만 다른 줄은 규칙상 같은 줄로 보기 때문에 시험 데이터는 글자로 구분한다)
FOOT = "가상 지원자 / 로컬 시연·테스트용 / 개인정보는 모두 예시"


def page(body, head="", foot="", num=""):
    return "\n".join(x for x in (head, *body, foot, num) if x)


def test_numbers_are_normalized_so_page_counters_count_as_the_same_line():
    assert X._norm_line("2/4") == X._norm_line("3/4") == "#/#"
    assert X._norm_line("  2 / 4 ") == X._norm_line("3 / 4") == "# / #"
    assert X._norm_line("가상   지원자  12쪽") == "가상 지원자 #쪽"


def test_repeated_footer_and_page_number_are_removed_but_body_stays():
    pages = [page([f"{W[i]}본문", f"{W[i]}내용"], foot=FOOT, num=str(i + 1)) for i in range(4)]
    out, removed = strip_repeated_edges(pages)
    assert [p.split("\n") for p in out] == [[f"{W[i]}본문", f"{W[i]}내용"] for i in range(4)]
    assert "#" in removed and any("가상 지원자" in r for r in removed)


def test_repeated_header_is_removed_too():
    pages = [page([f"{W[i]}본문A", f"{W[i]}본문B"], head="정돌 테크 이력서 양식 v0.3", num=f"{i + 1}/3") for i in range(3)]
    out, _ = strip_repeated_edges(pages)
    assert [p.split("\n") for p in out] == [[f"{W[i]}본문A", f"{W[i]}본문B"] for i in range(3)]


def test_lines_repeated_in_the_middle_of_the_body_are_kept():
    """같은 줄이 모든 쪽에 있어도 맨 위·맨 아래 2줄 밖(본문 중간)이면 지우지 않는다."""
    pages = [page([f"{W[i]}위1", f"{W[i]}위2", f"{W[i]}위3", "반복되는 중간 줄", f"{W[i]}아래1", f"{W[i]}아래2", f"{W[i]}아래3"]) for i in range(4)]
    out, removed = strip_repeated_edges(pages)
    assert out == pages and removed == []


def test_single_page_pdf_is_untouched():
    one = [page(["본문"], foot="가상 지원자", num="1")]
    assert strip_repeated_edges(one) == (one, [])


def test_a_line_must_appear_on_at_least_half_of_the_pages_and_on_two_or_more():
    foot = "표지에만 있는 문구"
    only_one = [page(["가"], foot=foot), page(["나"]), page(["다"]), page(["라"])]
    assert strip_repeated_edges(only_one)[1] == []                                  # 4쪽 중 1쪽
    two_of_four = [page(["가"], foot=foot), page(["나"], foot=foot), page(["다"]), page(["라"])]
    out, removed = strip_repeated_edges(two_of_four)                                # 4쪽 중 2쪽 = 절반 → 지운다
    assert removed == [foot] and all(foot not in p for p in out)
    assert strip_repeated_edges([page(["가"], foot=foot), page(["나"]), page(["다"])])[1] == []     # 3쪽 중 1쪽
    assert strip_repeated_edges([page(["가"], foot=foot), page(["나"])])[1] == []                   # 2쪽 중 1쪽(2쪽 이상 아님)


def test_same_text_at_the_top_of_one_page_and_the_bottom_of_another_counts_by_page():
    pages = [page(["가", "나", "다"], head="공통"), page(["라", "마", "바"], foot="공통"), page(["사", "아", "자"]), page(["차", "카", "타"])]
    out, removed = strip_repeated_edges(pages)
    assert removed == ["공통"] and all("공통" not in p for p in out)


def test_the_result_is_deterministic():
    pages = [page([f"{W[i]}본문"], foot="바닥글", num=str(i)) for i in range(5)]
    assert strip_repeated_edges(pages) == strip_repeated_edges(list(pages))


def make_pdf(pages: list[list[str]]) -> bytes:
    doc = pymupdf.open()
    for lines in pages:
        pg = doc.new_page()
        y = 60
        for ln in lines:
            pg.insert_text((50, y), ln, fontname="korea", fontsize=11)
            y += 18
    return doc.tobytes()


def foot_pages(n=4, body_lines=3):
    return [[f"{W[i]}쪽 첫째 줄 이력서 내용입니다"] + [f"{W[i]}쪽 {W[j]} 줄 내용" for j in range(body_lines)] + [FOOT, str(i + 1)] for i in range(n)]


def test_read_pdf_removes_the_footer_from_the_text_sent_to_the_model():
    text, removed = read_pdf(make_pdf(foot_pages()))
    assert "가상 지원자" not in text and "가쪽 첫째 줄" in text and "라쪽 다 줄 내용" in text
    assert any("가상 지원자" in r for r in removed)


def test_a_blank_form_no_longer_gets_the_footer_as_content():
    """빈 양식: 바닥글을 지우고 나면 모델이 볼 글에 '가상 지원자 …'가 없다 → 빈 칸을 바닥글로 채울 수 없다."""
    blank = [["이력서", "인적사항", "성명 강도현", "휴대전화 010-0000-1111 이메일 a@example.com", FOOT, "1"],
             ["자기소개서", "지원동기", "기술수행경험 및 문제해결경험", "입사후포부", "성격의 장/단점", FOOT, "2"]]
    prompts = []
    empty = '{"pii": {"name": "강도현"}, "educations": [], "awards": [], "careers": [], "certs": [], "trainings": [], "skills": [], "projects": [], "essays": {}}'
    raw = X.to_raw(make_pdf(blank), lambda p: prompts.append(p) or empty, candidate_code="C", posting_code="JP", file_name="blank.pdf")
    assert prompts and "가상 지원자" not in prompts[0] and "지원동기" in prompts[0]
    assert raw["pii"]["name"] == "강도현"


def test_non_pdf_and_empty_text_are_still_refused():
    with pytest.raises(ExtractError) as e:
        read_pdf(b"not a pdf")
    assert e.value.code == "EXTRACT_NOT_PDF"
    doc = pymupdf.open(); doc.new_page(); doc.new_page()
    with pytest.raises(ExtractError) as e:
        read_pdf(doc.tobytes())
    assert e.value.code == "EXTRACT_NO_TEXT"


# ───────── 빈 영역 표시(계정주 11-13): 막지 않고 표시만 한다 ─────────
import copy
import json

from conftest import DB_LAB, needs_db
from interview_app.config import load_settings
from interview_app.s0.pdf_extract import blank_edge_values
from interview_app.s0.validate import SECTIONS, empty_sections, validate

S = load_settings()
AREAS = list(SECTIONS)
KIM = json.loads((DB_LAB / "fixtures" / "T01_kim.json").read_text(encoding="utf-8"))


def section_issues(checked):
    return [(i.field, i.meta["area"]) for i in checked.issues if i.code == "SECTION_EMPTY"]


def test_blank_form_is_not_blocked_and_every_area_is_recorded_as_empty_without_the_footer():
    """빈 양식 PDF: 모델이 옛 버그처럼 바닥글을 칸에 채워 와도 → 칸은 빈 값, 접수는 막지 않고(blocked=False), 모든 영역이 SECTION_EMPTY로 기록된다."""
    blank = [["이력서", "인적사항", "성명 강도현", FOOT, "1"], ["자기소개서", "지원동기", "입사후포부", FOOT, "2"]]
    filled = {"headline": FOOT, "pii": {"name": "강도현", "phone": FOOT},
              "educations": [], "awards": [{"name": FOOT, "issuer": None}], "careers": [], "certs": [], "trainings": [],
              "skills": [{"field_raw": FOOT, "skill_text_raw": FOOT, "description": FOOT, "is_empty": False}], "projects": [{"title": FOOT, "role": FOOT}],
              "essays": {"지원동기": FOOT, "기술수행경험": FOOT, "입사후포부": FOOT, "성격장단점": FOOT}}
    raw = X.to_raw(make_pdf(blank), lambda p: json.dumps(filled, ensure_ascii=False), candidate_code="C", posting_code="JP-BE-02", file_name="blank.pdf")
    assert "가상 지원자" not in json.dumps(raw, ensure_ascii=False)                      # 칸 값에 바닥글이 없다
    assert raw["pii"]["name"] == "강도현" and raw["pii"]["phone"] is None and raw["headline"] is None
    assert raw["essays"] == {"지원동기": "", "기술수행경험": "", "입사후포부": "", "성격장단점": ""}
    checked = validate(raw, S)
    assert not checked.blocked                                                           # 접수는 막지 않는다
    assert [f for f, _ in section_issues(checked)] == AREAS                              # 모든 영역(학력·수상·경력·자격증·교육·기술·프로젝트·자기소개서)
    assert checked.data["warnings"] == [f"SECTION_EMPTY:{a}" for a in SECTIONS.values()]
    assert all(i.level == "warn" for i in checked.issues if i.code == "SECTION_EMPTY")  # 경고 자리(V3와 같은 곳)


def test_an_empty_education_list_records_exactly_one_empty_area():
    raw = copy.deepcopy(KIM)
    raw["educations"] = []
    checked = validate(raw, S)
    assert section_issues(checked) == [("educations", "학력")] and not checked.blocked
    assert checked.data["warnings"] == ["SECTION_EMPTY:학력"]


def test_rows_that_are_all_blank_count_as_an_empty_area():
    raw = copy.deepcopy(KIM)
    raw["certs"] = [{"name": None, "issuer": "", "acquired_ym": None}, {"name": "  ", "issuer": None, "acquired_ym": None}]
    raw["skills"] = [{"field_raw": None, "skill_text_raw": None, "description": None, "is_empty": True}]       # '기재사항 없음' 행
    assert [f for f, _ in section_issues(validate(raw, S))] == ["certs", "skills"]
    raw["certs"][1]["name"] = "정보처리기사"                                                                   # 한 행이라도 내용이 있으면 기재된 것
    assert [f for f, _ in section_issues(validate(raw, S))] == ["skills"]


def test_essays_are_empty_only_when_all_four_are_blank():
    raw = copy.deepcopy(KIM)
    raw["essays"] = {"지원동기": "", "기술수행경험": None, "입사후포부": "  ", "성격장단점": ""}
    assert [f for f, _ in section_issues(validate(raw, S))] == ["essays"]
    raw["essays"]["입사후포부"] = "열심히 하겠습니다"
    assert section_issues(validate(raw, S)) == []


def test_a_normal_resume_has_no_empty_area():
    for f in ("T01_kim", "T02_lee", "B07_choi"):
        raw = json.loads((DB_LAB / "fixtures" / f"{f}.json").read_text(encoding="utf-8"))
        checked = validate(raw, S)
        assert section_issues(checked) == [] and not [w for w in checked.data.get("warnings", []) if str(w).startswith("SECTION_EMPTY")], f
        assert empty_sections(raw) == []


def test_a_cell_made_only_of_removed_lines_is_stored_as_empty_but_real_text_and_numbers_stay():
    removed = ["가상 지원자 / 로컬 시연·테스트용 / 개인정보는 모두 예시", "#"]
    raw = {"headline": FOOT, "pii": {"name": "강도현", "phone": "01012345678", "email": FOOT},
           "educations": [{"school": "가온대학교", "status": f"{FOOT}\n{FOOT}", "major": "컴퓨터공학과"}],
           "careers": [], "awards": [], "certs": [], "trainings": [], "projects": [],
           "skills": [{"skill_text_raw": "2024", "description": f"좋은 설명\n{FOOT}"}],
           "essays": {"지원동기": FOOT, "기술수행경험": "", "입사후포부": f"  {FOOT}  \n\n", "성격장단점": "장점은 성실함입니다."}}
    n = blank_edge_values(raw, removed)
    assert raw["headline"] is None and raw["pii"]["email"] is None and raw["educations"][0]["status"] is None     # 줄이 모두 바닥글 → 빈 값
    assert raw["essays"]["지원동기"] == "" and raw["essays"]["입사후포부"] == ""                                      # 자기소개서는 ""
    assert raw["pii"]["phone"] == "01012345678" and raw["skills"][0]["skill_text_raw"] == "2024"                   # 숫자 값은 '#' 쪽 번호 줄과 같게 보지 않는다
    assert raw["skills"][0]["description"] == f"좋은 설명\n{FOOT}"                                                 # 진짜 글이 섞여 있으면 그대로
    assert raw["educations"][0]["school"] == "가온대학교" and raw["essays"]["성격장단점"] == "장점은 성실함입니다."
    assert n == 5


def test_no_removed_lines_means_nothing_is_blanked():
    raw = {"headline": FOOT, "pii": {}, "essays": {"지원동기": FOOT}}
    assert blank_edge_values(raw, []) == 0 and raw["headline"] == FOOT


@needs_db
def test_a_blank_form_is_accepted_and_stored(conn):
    """기재 없음은 접수를 막지 않는다: 영역이 모두 빈 이력서도 검증을 통과하고 적재된다."""
    from interview_app.s0.ingest import ingest, split_store
    raw = copy.deepcopy(KIM)
    raw["candidate_code"] = "BLANK_FORM_1"
    for k in ("educations", "awards", "careers", "certs", "trainings", "skills", "projects"):
        raw[k] = []
    raw["essays"] = {"지원동기": "", "기술수행경험": "", "입사후포부": "", "성격장단점": ""}
    checked = ingest(conn, S, raw)
    assert not checked.blocked and [f for f, _ in section_issues(checked)] == AREAS
    assert isinstance(split_store(conn, checked)["application_id"], int)
