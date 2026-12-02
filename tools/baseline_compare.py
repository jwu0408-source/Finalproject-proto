"""기준선과 새 판의 S2 결과를 나란히 비교한다 (AGENTIFY 판정 기준 적용).
  python tools/baseline_compare.py baseline/v2 baseline/agent_s2
판정 기준(계정주 11-12): 같은 시나리오의 기술 점수 평균 차이가 settings agentify.score_noise(10점) 이내면
'판 간 흔들림 범위'로 보고 우열 판단을 하지 않는다. 그 밖에는 방향(높음·낮음)만 적고, 사람이 판단한다.
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from interview_app.config import load_settings  # noqa: E402


def verdict(base_scores: list[float], new_scores: list[float], noise: float) -> tuple[float, str]:
    """(평균 차이 = 새 판 − 기준선, 판정 문구). 판정은 방향만 말하고 우열 결론은 noise 밖일 때만."""
    diff = statistics.mean(new_scores) - statistics.mean(base_scores)
    if abs(diff) <= noise:
        return round(diff, 1), "판 간 흔들림 범위 - 우열 판단 안 함"
    return round(diff, 1), "새 판이 더 높음(흔들림 범위 밖)" if diff > 0 else "새 판이 더 낮음(흔들림 범위 밖)"


def main(base_dir: str, new_dir: str) -> None:
    noise = load_settings().get("agentify.score_noise")
    a = json.loads((Path(base_dir) / "summary.json").read_text(encoding="utf-8"))
    b = json.loads((Path(new_dir) / "summary.json").read_text(encoding="utf-8"))
    print(f"판정 기준: 기술 점수 평균 차이 ±{noise}점 이내는 우열 판단 안 함")
    for name in a:
        if name not in b:
            continue
        d, text = verdict(a[name]["tech_score"], b[name]["tech_score"], noise)
        print(f"{name}: 기준선 {a[name]['tech_score']} → 새 판 {b[name]['tech_score']} | 평균 차이 {d:+} | {text}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
