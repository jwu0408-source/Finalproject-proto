"""문제 풀 (CT-01~08, NFR-CT-02·05).

data/problems.json = 시연판 site/problems.js와 같은 데이터 (시드 + 해시 + 기대 출력, 정답 코드 포함).
이 파일은 서버만 읽는다. 지원자에게는 public_view()로 지문·예제만 보낸다.
채점 케이스 입력은 시드로 다시 만들고 해시로 확인한다 (생성기는 우리가 검증한 코드라 서버 안에서 돈다).
"""
from __future__ import annotations

import hashlib
import json
import random
from functools import lru_cache

from . import config as C

# 2번(solution 함수)의 Java 시그니처. 새 문제(AI 작성기 등)는 문제 데이터의 java_sig를 쓴다
JAVA_SIG = {"m2": "public long solution(int n, int[] times, int[] caps)", "m2-sjf": "public int solution(int[][] jobs)",
            "m2-mst": "public int solution(int n, int[][] costs)", "m2-grid": "public int solution(int rows, int cols, int[][] blocked)",
            "m2-camera": "public int solution(int[][] routes)"}
TIER = {"L5": "골드 2", "L4": "골드 3", "L3": "골드 4", "L2": "골드 5", "L1": "실버 1"}
POOL = {"L1": "q3-L1", "L2": "q3-L2", "L3": "q3-L3", "L4": "q3-L4", "L5": "q3-L5"}
TYPE_NAMES = {"impl": "구현", "bfsdfs": "DFS / BFS", "brute": "완전탐색", "greedy": "그리디", "dp": "동적 계획법", "bsearch": "이진 탐색",
              "twoptr": "투 포인터", "heap": "우선순위 큐", "hash": "해시", "shortest": "최단 경로", "unionfind": "Union Find", "sort": "정렬",
              "backtrack": "백트래킹", "prefix": "누적 합", "topo": "위상 정렬", "tree": "트리", "bitmask": "비트마스킹", "string": "문자열",
              "array": "배열"}
ALLOWED = {"L1": ["greedy", "sort", "prefix", "twoptr", "bfsdfs", "hash", "impl"], "L2": ["dp", "bfsdfs", "greedy", "bsearch", "twoptr", "heap"],
           "L3": ["shortest", "bfsdfs", "dp", "unionfind", "bsearch", "heap", "backtrack"], "L4": ["topo", "dp", "shortest", "unionfind", "bitmask", "tree"],
           "L5": ["bsearch", "dp", "tree", "bitmask", "shortest", "string"]}


@lru_cache(maxsize=1)
def all_problems() -> dict:
    data = json.loads(C.PROBLEMS_PATH.read_text(encoding="utf-8"))
    return {p["id"]: p for p in data["main"]}


def get(pid: str) -> dict:
    return all_problems()[pid]


def pick_12(rng: random.Random | None = None) -> tuple[str, str]:
    rng = rng or random.Random()
    ps = list(all_problems().values())
    q1 = rng.choice([p for p in ps if p["slot"] == 1])
    q2 = rng.choice([p for p in ps if p["slot"] == 2 and p["type"] != q1["type"]])
    return q1["id"], q2["id"]


def _gen_one(fn, seed, size, mode):
    v = fn(random.Random(seed), size)
    if mode == "stdin":
        s = v if isinstance(v, str) else "\n".join(map(str, v)) if isinstance(v, (list, tuple)) else str(v)
        return s if s.endswith("\n") else s + "\n"
    return json.dumps(list(v))


@lru_cache(maxsize=64)
def cases(pid: str) -> tuple:
    """채점 케이스 100개: (입력, 기대 출력, size, kills). 해시가 하나라도 다르면 멈춘다 (재현성, NFR-CT-05)."""
    P = get(pid)
    if P.get("_cases"):                      # 3번 AI 출제 문제는 입력을 그대로 들고 있다
        return tuple(P["_cases"])
    g = {"__name__": "__gen__"}
    exec(compile(P["gen"], f"{pid}_gen.py", "exec"), g)
    out = []
    for c in P["cases"]:
        s = _gen_one(g["generate"], c["seed"], c["size"], P["mode"])
        h = hashlib.sha256(s.encode()).hexdigest()[:16]
        if h != c["hash"]:
            raise RuntimeError(f"{pid}: 케이스 입력 해시 불일치 (seed {c['seed']}). problems.json과 생성기가 맞지 않습니다")
        out.append({"input": s, "expected": c["expected"], "size": c["size"], "kills": c.get("kills", [])})
    return tuple(out)


def samples(P: dict) -> list[dict]:
    if P["mode"] == "stdin":
        return [{"input": s["input"], "expected": s["output"], "size": 0} for s in P["samples"]]
    return [{"input": json.dumps(s["args"]), "args": s["args"], "expected": s["output"], "size": 0} for s in P["samples"]]


def java_sig(P: dict) -> str | None:
    return P.get("java_sig") or JAVA_SIG.get(P["id"])


def public_view(P: dict) -> dict:
    """지원자에게 보내는 것: 등급·유형·정답·비공개 케이스·출제 근거 없음 (CT-34)"""
    keep = ["title", "statement", "input", "output", "params", "constraints", "explanation", "mode", "limit_ms"]
    v = {k: P[k] for k in keep if k in P}
    v["samples"] = [{"input": s["input"], "output": s["output"]} if P["mode"] == "stdin" else {"args": s["args"], "output": s["output"]}
                    for s in P["samples"]]
    v["java_sig"] = java_sig(P)
    return v
