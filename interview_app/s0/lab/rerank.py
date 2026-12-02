"""bge-reranker-v2-m3 참고 점수 (이력서 TRD D5·D7·10절). 1차에서는 항상 실행해 '근거 매칭 강도(참고)'를 남긴다.
점수는 0~1. 확률이 아니며 합불 기준으로 쓰지 않는다. fp16에서 NaN이 나오면 fp32로 다시 계산한다."""
from __future__ import annotations

import math


class BgeReranker:
    name = "BAAI/bge-reranker-v2-m3"

    def __init__(self, device: str | None = None, batch_size: int = 16):
        from sentence_transformers import CrossEncoder
        self.model = CrossEncoder(self.name, device=device, max_length=1024)
        self.batch_size = batch_size
        self._fp16 = bool(device and device.startswith("cuda"))
        if self._fp16:
            self.model.model.half()

    @staticmethod
    def _to01(s: float) -> float:
        # sentence-transformers 버전에 따라 predict가 이미 시그모이드를 적용한다 → 0~1 밖일 때만 적용
        return s if 0.0 <= s <= 1.0 else 1.0 / (1.0 + math.exp(-s))

    def score_many(self, pairs: list[tuple[str, str]]) -> list[float]:
        if not pairs:
            return []
        raw = [float(x) for x in self.model.predict(pairs, batch_size=self.batch_size)]
        if any(math.isnan(x) for x in raw) and self._fp16:
            self.model.model.float()
            self._fp16 = False
            raw = [float(x) for x in self.model.predict(pairs, batch_size=self.batch_size)]
        if any(math.isnan(x) for x in raw):
            raise ValueError("reranker NaN")
        return [self._to01(x) for x in raw]

    def __call__(self, query: str, passage: str) -> float:
        return self.score_many([(query, passage)])[0]
