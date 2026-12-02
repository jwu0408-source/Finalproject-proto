"""공용 search(): 규칙(필터 필수·tier 경로)과 실제 문서 검색. DB 부분은 S0_TEST_URL 필요."""
import pytest

from interview_app.search import SearchError, SearchSpec, search
from conftest import needs_db


@pytest.mark.parametrize("spec,why", [
    (SearchSpec("q", tiers=[0]), "tier 0은 지정 검색에서만"),
    (SearchSpec("q", tiers=[1]), "tier 1·2는 온프레미스만"),
    (SearchSpec("q", tiers=[3, 2], allow_tier0=True), "tier 2를 외부 경로에서"),
    (SearchSpec("q", tiers=[4]), "tier 범위 밖"),
    (SearchSpec("q", target="resume"), "이력서 검색은 application_id 필수"),
])
def test_rule_violations_stop_before_touching_the_db(spec, why):
    with pytest.raises(SearchError):
        search(None, spec)


@needs_db
def test_unit_code_search_finds_matching_algorithm_type(conn):
    spec = SearchSpec("최단 경로 다익스트라 가중치 그래프", tiers=[0], doc_types=["unit_code"], doc_id_like=["UNT-A%"],
                      allow_tier0=True, top_k=3)
    r = search(conn, spec)
    assert 0 < len(r.hits) <= 3 and r.candidates == 53
    assert "shortest" in {h.algo for h in r.hits}
    assert all(h.doc_id.startswith("UNT-A") and h.tier == 0 for h in r.hits)
    assert "dense_standin" in r.flags                       # 이 DB에는 벡터가 없어 대체 순위로 간다 (표시)
    assert r.hits[0].nrrf <= 1.0 and r.hits[0].bm25_rank is not None


@needs_db
def test_job_filter_keeps_only_that_jobs_jd_checklist(conn):
    spec = SearchSpec("백엔드 API 설계 데이터베이스", tiers=[0], doc_types=["criteria"], doc_id_like=["CRT-JDC-BE%"],
                      allow_tier0=True, top_k=5)
    r = search(conn, spec)
    assert r.hits and all(h.doc_id == "CRT-JDC-BE" for h in r.hits)


@needs_db
def test_no_candidates_is_reported_not_crashed(conn):
    r = search(conn, SearchSpec("q", tiers=[0], doc_id_like=["NOPE-%"], allow_tier0=True))
    assert r.hits == [] and r.flags == ["no_candidates"]


@needs_db
def test_tier_3_search_never_returns_tier_0_or_confidential(conn):
    r = search(conn, SearchSpec("주문 결제 중복 방지", tiers=[3], top_k=5))
    assert r.hits and all(h.tier == 3 for h in r.hits)
