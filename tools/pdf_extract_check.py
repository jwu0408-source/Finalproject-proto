"""이력서 PDF 추출 점검 (온프레미스 Ollama, DB 안 씀): PDF → 정제 JSON → 같은 사람의 fixtures JSON과 항목 수·핵심 값 비교.
사용: python tools/pdf_extract_check.py 이력서_김도윤_v0.3_수정본.pdf db_lab/fixtures/T01_kim.json
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from interview_app.config import load_env, load_settings          # noqa: E402
from interview_app.llm.providers import OllamaProvider              # noqa: E402
from interview_app.s0 import pdf_extract as X                       # noqa: E402


def main(pdf: str, fixture: str | None) -> int:
    load_env()
    s = load_settings()
    prov = OllamaProvider(s.get("llm.onprem_model"))
    data = Path(pdf).read_bytes()
    t0 = time.time()
    raw = X.to_raw(data, lambda p: prov.chat(p, max_tokens=s.get("screening.pdf_extract_max_tokens")), candidate_code="X", posting_code="JP-BE-01", file_name=Path(pdf).name)
    print(f"추출 {time.time() - t0:.0f}초")
    if fixture:
        ref = json.loads(Path(fixture).read_text(encoding="utf-8"))
        for k in X.LIST_KEYS:
            print(f"{k:11} 추출 {len(raw.get(k) or [])} / 기준 {len(ref.get(k) or [])}")
        for k in ("name", "birth_date", "phone", "email"):
            a, b = raw["pii"].get(k), ref["pii"].get(k)
            print(f"pii.{k:10} {'일치' if a == b else f'다름 추출={a!r} 기준={b!r}'}")
        for k, v in (ref.get("essays") or {}).items():
            got = (raw.get("essays") or {}).get(k) or ""
            print(f"essay {k}: 기준 {len(v)}자 / 추출 {len(got)}자, 앞 20자 {'일치' if got[:20] == v[:20] else '다름'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None))
