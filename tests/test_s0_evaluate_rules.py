"""S0 평가 규칙(계정주 11-13): ① 기술 용어 '추천 모델'은 판정 문장이 아니다 ② 공고별 직무 기술서가 없으면 JD-01 표의 직군·레벨 한 줄(jd_from_JD-01)."""
import pytest

from interview_app.s0.lab import evaluate as EV


def hits(t):
    return [m.group(0) for m in EV.VERDICT.finditer(EV.clean_for_verdict(t))]


@pytest.mark.parametrize("t", [
    "Python 추천 모델 학습, A/B 실험을 맡았습니다.", "추천 시스템을 개발하며 지연을 줄였습니다.", "상품 추천 API를 구현했습니다.", "콘텐츠 추천 서비스를 개선했습니다.",
    "추천 알고리즘의 정확도를 비교했습니다.", "추천 파이프라인 구현 경험이 있습니다.", "개인화 추천 엔진 운영", "Java 백엔드와 추천 모델 개발을 합쳐 4년의 경험이 있습니다.",
    "…API 개발과 Python 추천 모델 학습, A/B 실험을…",                                    # 144번 건(실제 실패 사례)
    "자격증 합격 기준을 충족했다고 기재했습니다.", "이력서에 합격률 90% 사례가 있습니다.", "사내 시험 합격선을 넘긴 경험이 있습니다.",   # 시험·자격 용어(11-16)
])
def test_technical_uses_of_recommend_are_not_verdicts(t):
    assert hits(t) == [], t


@pytest.mark.parametrize("t,word", [
    ("이 지원자를 추천합니다.", "추천"), ("추천드립니다.", "추천"), ("필수 요건을 충족하므로 추천 의견입니다.", "추천"), ("전체적으로 비추천입니다.", "추천"),
    ("사용자 추천합니다.", "추천"), ("추천 개발자입니다.", "추천"), ("합격으로 보입니다.", "합격"), ("점수는 80점입니다.", "80점"), ("탈락 가능성이 높습니다.", "탈락"),
    ("추천 시스템 경험이 있어 추천합니다.", "추천"),                                         # 기술 용어는 빼도 판정 형태는 남는다
    ("합격 기준을 넘어 합격입니다.", "합격"), ("합격 기준 충족, 합격 추천", "합격"),             # '합격 기준'만 빼고 판정 꼴은 남는다
])
def test_real_verdict_wording_is_still_caught(t, word):
    assert word in hits(t), t


TABLE = """| 부서 | 신입 | 주니어 (2~5년) | 시니어 (5년 이상) |
| --- | --- | --- | --- |
| 백엔드플랫폼팀 (BE) | 신입BE | 주니어BE | 시니어BE |
| AI연구팀 (AI) | 신입AI | 주니어AI | 시니어AI |
"""


def test_jd_fallback_picks_the_row_by_job_family_and_the_column_by_level():
    assert EV.jd_from_jd01(TABLE, "BE", "신입").endswith("신입BE") and "백엔드플랫폼팀 (BE)" in EV.jd_from_jd01(TABLE, "BE", "신입")
    assert EV.jd_from_jd01(TABLE, "AI", "주니어").endswith("주니어AI") and "주니어 (2~5년)" in EV.jd_from_jd01(TABLE, "AI", "주니어")
    assert EV.jd_from_jd01(TABLE, "BE", "시니어").endswith("시니어BE")


def test_jd_fallback_returns_none_when_it_cannot_decide():
    assert EV.jd_from_jd01(TABLE, "FE", "신입") is None          # 표에 없는 직군
    assert EV.jd_from_jd01(TABLE, "BE", "경력") is None          # 표에 없는 레벨
    assert EV.jd_from_jd01(None, "BE", "신입") is None and EV.jd_from_jd01("", "BE", "신입") is None
    assert EV.jd_from_jd01("표가 아닌 글", "BE", "신입") is None and EV.jd_from_jd01(TABLE, "", "신입") is None


# ───────── DB: 실제 JD-01(코퍼스)로 프롬프트가 만들어지는지 ─────────
from conftest import needs_db


def _prompt(conn, app):
    from interview_app.s0.lab.retrieve import app_context
    with conn.cursor() as cur:
        ctx = app_context(cur, app)
        return EV.build_prompt(cur, app, ctx), ctx


@needs_db
def test_without_a_posting_jd_the_prompt_uses_the_jd01_row_and_notes_jd_from_jd01(conn, new_app):
    app = new_app("T01_kim")
    conn.execute("DELETE FROM job_descriptions WHERE posting_code = (SELECT posting_code FROM applications WHERE application_id=%s)", (app,))
    p, ctx = _prompt(conn, app)
    assert "jd_from_JD-01" in p["notes"] and "no_job_description" not in p["notes"]
    assert "직무 기준(공통 기준표 JD-01)" in p["user"] and "(등록된 직무 기술서 없음)" not in p["user"]


@needs_db
def test_a_posting_jd_wins_over_the_jd01_fallback(conn, new_app):
    app = new_app("T01_kim")
    code = conn.execute("SELECT posting_code FROM applications WHERE application_id=%s", (app,)).fetchone()[0]
    conn.execute("DELETE FROM job_descriptions WHERE posting_code=%s", (code,))
    conn.execute("INSERT INTO job_descriptions (posting_code, version, body, is_active) VALUES (%s, 1, '공고 전용 직무 기술서 본문', true)", (code,))
    try:
        p, _ = _prompt(conn, app)
        assert "공고 전용 직무 기술서 본문" in p["user"] and not {"jd_from_JD-01", "no_job_description"} & set(p["notes"])
    finally:
        conn.execute("DELETE FROM job_descriptions WHERE posting_code=%s", (code,))
