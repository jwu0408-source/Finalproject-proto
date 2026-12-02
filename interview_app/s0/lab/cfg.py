"""S0가 쓰는 기준값을 config/settings.yaml에서 한 곳으로 읽는다 (코드에 숫자 금지).
vendored 모듈(text·retrieve·evaluate·common)이 이름으로 가져다 쓴다."""
from interview_app.config import load_settings

S = load_settings()

MIN_UNIT_CHARS = S.get("screening.summarize_min_chars")          # 100자 이상 항목만 요약·벡터
SUMMARY_MAX_RATIO = S.get("screening.summary_max_ratio")         # 요약 상한 = 원문 × 비율
CONCLUSION_MIN_EVIDENCE = S.get("screening.conclusion_min_quotes")
FIT_MAX_RANK = S.get("screening.fit_candidate_rank")             # BM25·벡터 모두 이 순위 안
B8_TOP = S.get("screening.b8_top")                               # 요건마다 남길 이력서 항목 수
RRF_K = S.get("search.rrf_k")
POOL = S.get("search.candidates_per_retriever")
EVAL_PROMPT = S.get("screening.eval_prompt")
SUMMARY_PROMPT = S.get("screening.summary_prompt")
EMBED_DIM = S.get("search.embedding.dim")
MAX_TOKENS_SUMMARY = S.get("screening.max_tokens.summary")
MAX_TOKENS_EVAL = S.get("screening.max_tokens.eval")
