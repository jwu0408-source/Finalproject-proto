"""S0 입력 검증(V1·V3~V5)과 split_store. 앞부분은 DB 없이, 뒷부분은 S0_TEST_URL이 있을 때."""
import copy
import json
import unicodedata
from datetime import date
from pathlib import Path

import pytest

from interview_app.config import load_settings
from interview_app.llm.providers import AuthError, FakeProvider, LLMError
from interview_app.llm.router import LLMRouter
from interview_app.s0.ingest import ingest, split_store
from interview_app.s0.lab.common import RouterSummarizer
from interview_app.s0.validate import validate
from conftest import needs_db

S = load_settings()
FIX = Path(__file__).resolve().parents[1] / "db_lab" / "fixtures"
TODAY = date(2026, 11, 12)


def base():
    return json.loads((FIX / "T01_kim.json").read_text(encoding="utf-8"))


def codes(r):
    return [(i.field, i.code, i.level) for i in r.issues]


def test_valid_fixture_has_no_issues():
    r = validate(base(), S, today=TODAY)
    assert r.issues == [] and not r.blocked


@pytest.mark.parametrize("value,code", [("", "FIELD_REQUIRED"), ("   ", "FIELD_REQUIRED"), (None, "FIELD_REQUIRED"),
                                        ("-", "FIELD_PLACEHOLDER"), ("N/A", "FIELD_PLACEHOLDER"),
                                        ("null", "FIELD_PLACEHOLDER"), (" 값 없음 ", "FIELD_PLACEHOLDER")])
def test_v1_required_and_placeholder(value, code):
    d = base()
    d["projects"][0]["title"] = value
    r = validate(d, S, today=TODAY)
    assert ("projects[0].title", code, "reject") in codes(r) and r.blocked


def test_errors_are_collected_not_first_only():
    d = base()
    d["pii"]["name"] = ""
    d["careers"][0]["company"] = "-"
    d["pii"]["email"] = "not-an-email"
    assert len(validate(d, S, today=TODAY).issues) == 3


def test_empty_skill_row_may_have_no_skill_text():
    d = base()
    d["skills"].append({"field_raw": "프론트엔드", "skill_text_raw": "", "description": None, "is_empty": True})
    assert validate(d, S, today=TODAY).issues == []


def test_nfc_normalization_before_judging():
    d = base()
    d["projects"][0]["title"] = unicodedata.normalize("NFD", "주문노트")        # 자모 분리 입력
    r = validate(d, S, today=TODAY)
    assert r.data["projects"][0]["title"] == "주문노트" and r.issues == []


def test_v3_repeated_chars_warn_but_do_not_block():
    d = base()
    d["essays"]["지원동기"] = "아" * 12 + " 정상 문장"
    r = validate(d, S, today=TODAY)
    assert ("essays.지원동기", "TEXT_LOW_QUALITY", "warn") in codes(r) and not r.blocked


def test_v4_email_phone_format():
    d = base()
    d["pii"]["email"], d["pii"]["phone"] = "a@b", "전화번호"
    assert {c for _, c, _ in codes(validate(d, S, today=TODAY))} == {"FORMAT_INVALID"}


def test_v5_reversed_period_and_future_start():
    d = base()
    d["projects"][0]["start_date"], d["projects"][0]["end_date"] = "2026-08-31", "2026-07-01"
    d["careers"][0]["start_ym"] = "2030-01-01"
    got = codes(validate(d, S, today=TODAY))
    assert ("projects[0].end_date", "PERIOD_REVERSED", "reject") in got
    assert ("careers[0].start_ym", "DATE_IN_FUTURE", "reject") in got


def test_closed_posting_and_unregistered_skill():
    d = base()
    d["skills"][0]["skill_text_raw"] = "Python, 듣도보도못한기술"
    r = validate(d, S, today=TODAY, posting_is_open=lambda c: False, skill_is_registered=lambda t: t != "듣도보도못한기술")
    got = codes(r)
    assert ("posting_code", "POSTING_CLOSED", "reject") in got
    assert ("skills[0].skill_text_raw", "SKILL_UNREGISTERED", "hold") in got
    assert [i.meta for i in r.issues if i.code == "SKILL_UNREGISTERED"] == [{"token": "듣도보도못한기술"}]


def test_issue_response_shape():
    d = base()
    d["pii"]["name"] = ""
    assert validate(d, S, today=TODAY).issues[0].as_dict() == {"field": "pii.name", "code": "FIELD_REQUIRED",
                                                                "level": "reject", "meta": {}}


# ── DB가 있는 부분 ─────────────────────────────────────────
def summary_router(reply):
    ext = FakeProvider(reply, name="ext", model="fake-ext", is_onprem=False)
    on = FakeProvider(lambda p: "{}", name="on", model="fake-on", is_onprem=True)
    return LLMRouter(S, external=ext, onprem=on), ext, on


@needs_db
def test_blocked_input_is_not_stored(conn):
    d = base()
    d["candidate_code"] = "ING_BLOCK"
    d["pii"]["name"] = ""
    checked = ingest(conn, S, d, today=TODAY)
    assert checked.blocked
    with pytest.raises(ValueError):
        split_store(conn, checked)
    assert conn.execute("SELECT count(*) FROM candidates WHERE candidate_code='ING_BLOCK'").fetchone()[0] == 0


@needs_db
def test_unknown_posting_counts_as_not_open(conn):
    d = base()
    d["candidate_code"], d["posting_code"] = "ING_NOPOST", "JP-NOPE-99"
    assert ("posting_code", "POSTING_CLOSED", "reject") in codes(ingest(conn, S, d, today=TODAY))


@needs_db
def test_store_keeps_pii_out_of_extracted_and_masks_text_sent_out(conn):
    d = base()
    d["candidate_code"] = "ING_STORE"
    name = d["pii"]["name"]
    d["careers"][0]["duty_detail"] = f"{name}가 주문 처리 API를 만들었고 중복 요청을 막는 규칙을 구현했습니다. " * 3
    router, ext, on = summary_router(lambda p: "주문 처리 API와 중복 요청 방지 규칙을 만들었다.")
    summ = RouterSummarizer(router, max_tokens=S.get("screening.max_tokens.summary"))
    res = split_store(conn, ingest(conn, S, d, today=TODAY), summarizer=summ)
    app = res["application_id"]
    extracted = conn.execute("SELECT extracted::text FROM resumes WHERE application_id=%s", (app,)).fetchone()[0]
    assert '"pii"' not in extracted and "010-0000" not in extracted       # 개인정보 칸은 extracted에 없음 (서술 속 이름은 RDB 원문 그대로)
    assert ext.calls and all(name not in c for c in ext.calls)               # 외부로 간 글에는 이름이 없음
    assert on.calls == []
    row = conn.execute("""SELECT summary, summary_prompt_ver FROM resume_text_units
                          WHERE application_id=%s AND source_field='career_duty'""", (app,)).fetchone()
    assert row == ("주문 처리 API와 중복 요청 방지 규칙을 만들었다.", "resume_unit_v3")


@needs_db
def test_failed_summary_falls_back_to_original_for_that_item_only(conn):
    d = base()
    d["candidate_code"] = "ING_FALLBACK"
    router, _, _ = summary_router(lambda p: "원문에 없는 숫자 999가 들어간 요약")     # 검증(원문에 없는 숫자)에 두 번 걸림
    summ = RouterSummarizer(router, max_tokens=S.get("screening.max_tokens.summary"))
    res = split_store(conn, ingest(conn, S, d, today=TODAY), summarizer=summ)
    assert res["report"]["summary_fallback"], "요약 실패 항목이 원문 대체로 남아야 한다"
    rows = conn.execute("""SELECT summary = original, summary_prompt_ver FROM resume_text_units
                           WHERE application_id=%s AND phase='screening'""", (res["application_id"],)).fetchall()
    assert rows and all(r == (True, "original_fallback") for r in rows)


@needs_db
def test_llm_outage_does_not_stop_store(conn):
    d = base()
    d["candidate_code"] = "ING_OUTAGE"
    router, _, _ = summary_router(lambda p: (_ for _ in ()).throw(LLMError("down")))
    summ = RouterSummarizer(router, max_tokens=S.get("screening.max_tokens.summary"))
    res = split_store(conn, ingest(conn, S, d, today=TODAY), summarizer=summ)
    assert res["application_id"] and res["report"]["summary_fallback"]


@needs_db
def test_auth_error_stops_store_and_leaves_nothing(conn):
    d = base()
    d["candidate_code"] = "ING_AUTH"
    router, _, _ = summary_router(lambda p: (_ for _ in ()).throw(AuthError("401")))
    summ = RouterSummarizer(router, max_tokens=S.get("screening.max_tokens.summary"))
    with pytest.raises(AuthError):
        split_store(conn, ingest(conn, S, d, today=TODAY), summarizer=summ)
    assert conn.execute("SELECT count(*) FROM candidates WHERE candidate_code='ING_AUTH'").fetchone()[0] == 0
