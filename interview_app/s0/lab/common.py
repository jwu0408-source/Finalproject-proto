"""요약 검증·요약기·임베더 (ProjectNewLab db_lab/load/common.py를 복사해 우리 구조에 맞춘 것).
바꾼 점: 직접 HTTP로 부르던 요약기를 LLM 라우터 호출로 대체(외부 경로는 라우터가 tier·금지어 검사),
.env 읽기·connect는 interview_app.config / interview_app.db 가 한다, 숫자는 cfg(설정)에서 읽는다.
"""
from __future__ import annotations

import re
from pathlib import Path

from interview_app.llm.providers import LLMError
from interview_app.llm.router import LLMRouter
from interview_app.s0.lab.cfg import EMBED_DIM, MIN_UNIT_CHARS, SUMMARY_MAX_RATIO, SUMMARY_PROMPT  # noqa: F401 (MIN_UNIT_CHARS 재노출)

PROMPTS = Path(__file__).resolve().parent / "prompts"
SUMMARY_PROMPT_VER = f"resume_unit_{SUMMARY_PROMPT}"      # settings: screening.summary_prompt = v3
FALLBACK_VER = "original_fallback"                         # 요약이 두 번 다 검증 실패 → 원문을 그대로 임베딩

_NUM = re.compile(r"\d+(?:\.\d+)?")


class SummaryRejected(Exception):
    pass


def check_summary(original: str, summary: str) -> None:
    """요약 검증: 원문보다 짧고, 원문에 없는 숫자가 없어야 한다 (지어내기 1차 방어)."""
    if not summary.strip():
        raise SummaryRejected("빈 요약")
    if len(summary) >= len(original):
        raise SummaryRejected(f"원문보다 김 ({len(summary)} ≥ {len(original)})")
    extra = set(_NUM.findall(summary)) - set(_NUM.findall(original))
    if extra:
        raise SummaryRejected(f"원문에 없는 숫자: {sorted(extra)}")


def fill_summary_prompt(template: str, field_label: str, original: str) -> str:
    n = len(original)
    return template.format(field_label=field_label, original=original,
                           original_chars=n, max_chars=int(n * SUMMARY_MAX_RATIO))


def load_template() -> str:
    text = (PROMPTS / f"summarize_{SUMMARY_PROMPT_VER}.md").read_text(encoding="utf-8")
    return text.split("-->", 1)[1].strip()


class RouterSummarizer:
    """항목 요약. 호출은 라우터 한 곳으로 간다. 이력서는 가린 글만 들어온다(호출하는 쪽이 가림 + 낱말 재검사).
    tier 3 이하 = 외부 경로, 국외 전송 동의가 없으면 라우터가 온프레미스로 보낸다."""
    external = True        # 보내기 전에 insert_units가 개인정보 낱말을 검사한다

    def __init__(self, router: LLMRouter, *, max_tokens: int, consent_overseas: bool = True):
        self.router, self.max_tokens, self.consent = router, max_tokens, consent_overseas
        self.template = load_template()
        self.banned: list[str] = []          # 지원자마다 호출하는 쪽이 채운다 (보내기 직전 재검사)

    @property
    def model(self) -> str:
        return self.router.external.model if self.consent else self.router.onprem.model

    def __call__(self, field_label: str, original: str) -> str:
        prompt = fill_summary_prompt(self.template, field_label, original)
        return self.router.call(prompt, tiers=(3,), node="split_store.summary", consent_overseas=self.consent,
                                banned_words=self.banned, max_tokens=self.max_tokens,
                                profile="summary").strip()


def summarize_checked(summarizer, field_label: str, original: str, retries: int = 1) -> tuple[str | None, str]:
    """검증 통과한 요약 또는 (None, 실패 이유). 실패하면 1회 다시 요청. 401·403(AuthError)은 그대로 던진다."""
    from interview_app.llm.providers import AuthError
    reason = ""
    for _ in range(retries + 1):
        try:
            s = summarizer(field_label, original)
            check_summary(original, s)
            return s, ""
        except SummaryRejected as e:
            reason = str(e)
        except AuthError:
            raise
        except (LLMError, RuntimeError) as e:   # 잘림·거절·연결 오류도 이 항목만 실패 → 원문 벡터 대체, 적재는 계속
            reason = f"LLM: {e}"
    return None, reason


# ── 임베딩 ──────────────────────────────────────────────────────────────
class BgeM3Embedder:
    """bge-m3 dense (1024차원, 정규화). 문서·이력서 쪽에는 지시문을 붙이지 않음."""
    name = "BAAI/bge-m3"

    def __init__(self, device: str | None = None):
        from sentence_transformers import SentenceTransformer
        self.model = SentenceTransformer(self.name, device=device)

    def __call__(self, texts: list[str]) -> list[list[float]]:
        vecs = self.model.encode(texts, normalize_embeddings=True, batch_size=8)
        if vecs.shape[1] != EMBED_DIM:
            raise RuntimeError(f"임베딩 차원 {vecs.shape[1]} ≠ {EMBED_DIM}")
        return vecs.tolist()


def vec_literal(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.7f}" for x in v) + "]"
