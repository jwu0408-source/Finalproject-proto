"""알고리즘 유형표 (11-08 계정주 #10, DB 0016 algo_type과 같은 값).

키 하나로 1·2번 문제 type, 14 단위 코드 META algo=, 13 JD '연결 알고리즘 유형' 칸, 등급별 허용표를 잇는다.
표시 이름은 problems.TYPE_NAMES(1·2번)와 같다. 별칭은 13 JD 칸·14 제목 괄호 표기.
모르는 표기는 추측하지 않는다: key_of()는 None을 돌려주고, 로더는 멈춘다.
"""
from __future__ import annotations

ALGO = {  # key: (표시 이름, 별칭)
    "impl": ("구현", ["구현/시뮬레이션"]),
    "bfsdfs": ("DFS / BFS", ["DFS/BFS"]),
    "brute": ("완전탐색", []),
    "greedy": ("그리디", []),
    "dp": ("동적 계획법", []),
    "bsearch": ("이진 탐색", []),
    "twoptr": ("투 포인터", ["투 포인터/슬라이딩 윈도우"]),
    "heap": ("우선순위 큐", ["우선순위 큐/힙"]),
    "hash": ("해시", []),
    "shortest": ("최단 경로", ["최단 경로(다익스트라)"]),
    "unionfind": ("Union Find", []),
    "sort": ("정렬", []),
    "backtrack": ("백트래킹", []),
    "prefix": ("누적 합", []),
    "topo": ("위상 정렬", []),
    "tree": ("트리", []),
    "bitmask": ("비트마스킹", []),
    "string": ("문자열", []),
}
NONE_LABEL = "없음"
_LOOKUP = {}
for _k, (_name, _aliases) in ALGO.items():
    for _label in [_k, _name, *_aliases]:
        _LOOKUP[_label.strip()] = _k


def key_of(label: str) -> str | None:
    """키·표시 이름·별칭 → 키. 모르면 None (DB algo_key_of와 같은 규칙)."""
    return _LOOKUP.get((label or "").strip())


def jd_keys(text: str) -> tuple[list[str], list[str]]:
    """13 JD 본문의 '연결 알고리즘 유형:' 줄 → (키 목록, 모르는 표기). '없음' = 빈 목록 (DB v_jdc_algo와 같음)."""
    for line in (text or "").splitlines():
        line = line.strip().lstrip("-").strip()
        if line.startswith("연결 알고리즘 유형"):
            raw = line.split(":", 1)[1] if ":" in line else ""
            keys, unknown = [], []
            for part in raw.split(","):
                part = part.strip()
                if not part or part == NONE_LABEL:
                    continue
                k = key_of(part)
                if k is None:
                    unknown.append(part)
                elif k not in keys:
                    keys.append(k)
            return sorted(keys), unknown
    return [], []
