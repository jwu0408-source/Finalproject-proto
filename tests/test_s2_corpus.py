"""S2 코퍼스 로드·검색기. DB 부분은 S0_TEST_URL 필요 (이 테스트 DB에는 임베딩이 없어 대체 순위로 돈다)."""
import numpy as np

from interview_app.s2.corpus import Searcher, load_chunks, toks
from conftest import needs_db


def test_tokens_drop_particles():
    assert "kafka" in toks("Kafka를 도입했습니다")


@needs_db
def test_chunks_have_the_fields_the_interview_nodes_use(conn):
    chunks, mat, model = load_chunks(conn)
    assert len(chunks) > 1000 and mat is None and model is None                 # 임베딩 없는 테스트 DB
    need = {"id", "doc", "sec", "title", "heading", "doc_type", "tier", "stages", "disclosure", "status", "topic", "dept", "level",
            "ct_band", "related", "forbid", "text", "embed_text", "paired_doc"}
    assert all(need <= set(c) for c in chunks[:50])
    assert {c["tier"] for c in chunks} <= {0, 1, 2, 3}
    assert any(c["doc"].startswith("TAL-02") for c in chunks) and any(c["doc_type"] == "incident" for c in chunks)


@needs_db
def test_mask_filters_and_hybrid_ranks_within_the_mask(conn):
    chunks, mat, _ = load_chunks(conn)
    s = Searcher(chunks, mat, embedder=None)
    assert "dense_standin" in s.flags
    mask = s.mask(lambda c: c["tier"] == 3 and c["doc_type"] == "project")
    h = s.hybrid("주문 결제 중복 요청 방지", mask, n=5)
    assert 0 < len(h["hybrid"]) <= 5
    assert all(chunks[i]["tier"] == 3 and chunks[i]["doc_type"] == "project" for i in h["hybrid"])   # 필터를 벗어난 근거 0건
    empty = s.hybrid("무엇이든", s.mask(lambda c: False), n=5)
    assert empty["hybrid"] == []


@needs_db
def test_pair_score_is_none_without_a_reranker(conn):
    chunks, mat, _ = load_chunks(conn)
    assert Searcher(chunks, mat).pair_score("질문", "답변") is None


@needs_db
def test_dense_uses_the_matrix_when_embeddings_exist(conn):
    chunks, _, _ = load_chunks(conn)
    mat = np.random.default_rng(0).normal(size=(len(chunks), 4)).astype("float32")
    mat /= np.linalg.norm(mat, axis=1, keepdims=True)                          # 임베딩은 정규화되어 있다
    s = Searcher(chunks, mat, embedder=lambda texts: [mat[7] for _ in texts])
    assert "dense_standin" not in s.flags
    top = s.dense_rank("아무 글", s.mask(lambda c: True), 3)
    assert top[0] == 7                                                          # 질의 벡터 = 7번 청크 → 7번이 1위
