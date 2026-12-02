"""[요약·임베딩 부분의 정본은 이력서 세션 (11-07 계정주). connect·vec_literal은 DB 로더가 쓴다.]
DB 연결, 요약기, 임베더 (DB TRD 11-06 v0.1)."""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

import psycopg

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

ROOT = Path(__file__).resolve().parents[1]
MIN_UNIT_CHARS = 100          # 11-06 결정 3: 100자 이상 항목만 요약 → 벡터
SUMMARY_PROMPT_VER = "resume_unit_v2"     # 11-06: 계정주 역할 문장 + v1 규칙
PROMPT_FILES = {"resume_unit_v1": "summarize_resume_unit.md", "resume_unit_v2": "summarize_resume_unit_v2.md"}
EMBED_DIM = 1024              # bge-m3


def connect(url: str | None = None) -> psycopg.Connection:
    url = url or os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL이 없습니다. .env.example을 .env로 복사하세요.")
    return psycopg.connect(url.replace("postgresql+psycopg://", "postgresql://"))


# ── 요약 ────────────────────────────────────────────────────────────────
class SummaryRejected(Exception):
    pass


_NUM = re.compile(r"\d+(?:\.\d+)?")


def check_summary(original: str, summary: str) -> None:
    """요약 검증: 원문보다 짧고, 원문에 없는 숫자가 없어야 한다 (지어내기 1차 방어)."""
    if not summary.strip():
        raise SummaryRejected("빈 요약")
    if len(summary) >= len(original):
        raise SummaryRejected(f"원문보다 김 ({len(summary)} ≥ {len(original)})")
    extra = set(_NUM.findall(summary)) - set(_NUM.findall(original))
    if extra:
        raise SummaryRejected(f"원문에 없는 숫자: {sorted(extra)}")


class OllamaSummarizer:
    """온프레미스 요약 (이력서는 개인정보라 기본은 Ollama)."""

    def __init__(self, model: str | None = None, url: str | None = None):
        self.model = model or os.environ.get("SUMMARY_MODEL", "qwen3.5:4b")
        self.url = (url or os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")).rstrip("/")
        self.template = (ROOT / "prompts" / PROMPT_FILES[SUMMARY_PROMPT_VER]).read_text(encoding="utf-8")
        self.template = self.template.split("-->", 1)[1].strip()

    def __call__(self, field_label: str, original: str) -> str:
        prompt = self.template.format(field_label=field_label, original=original)
        body = json.dumps({"model": self.model, "prompt": prompt, "stream": False, "think": False,
                           "options": {"temperature": 0}}).encode()
        req = urllib.request.Request(self.url + "/api/generate", body, {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read())["response"].strip()
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise RuntimeError(f"Ollama 연결 실패 ({self.url}): {e}") from e


def summarize_checked(summarizer, field_label: str, original: str, retries: int = 1) -> tuple[str | None, str]:
    """검증 통과한 요약 또는 (None, 실패 이유). 실패하면 1회 다시 요청."""
    reason = ""
    for _ in range(retries + 1):
        s = summarizer(field_label, original)
        try:
            check_summary(original, s)
            return s, ""
        except SummaryRejected as e:
            reason = str(e)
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
