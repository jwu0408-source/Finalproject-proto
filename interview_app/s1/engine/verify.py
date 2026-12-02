"""S1.cross_verify: LLM이 낸 3번 문제를 케이스 100개로 교차 검증한다 (CT-03~05·08, 시연판 verifySpec과 같은 규칙).

1) 생성기로 size 1~5 × 20개 입력을 만들고 검사기를 통과시킨다 (별도 프로세스, 시간 제한)
2) 정답 2개가 모든 입력에서 같다, size 1~2는 완전탐색과도 같다, 예제 출력이 정답 출력과 같다
3) 오답 2개가 각각 최소 1개 케이스에서 틀린 답을 낸다
4) 제한 시간 = 정답 최대 시간 × 6 (2~8초), 오답이 걸러지는 케이스(kills)를 기록한다
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys

from . import config as C
from . import sandbox as SB

GEN_HARNESS = r'''
import json, random, sys
spec = json.load(open(sys.argv[1], encoding="utf-8"))
g = {"__name__": "__gen__"}; exec(compile(spec["generator"], "generator.py", "exec"), g)
v = {"__name__": "__val__"}; exec(compile(spec["validator"], "validator.py", "exec"), v)
out = []
for size in range(1, 6):
    for k in range(20):
        seed = size * 1000 + k
        s = g["generate"](random.Random(seed), size)
        s = s if isinstance(s, str) else "\n".join(map(str, s)) if isinstance(s, (list, tuple)) else str(s)
        if not s.endswith("\n"): s += "\n"
        v["validate"](s)
        out.append({"size": size, "seed": seed, "input": s})
for smp in spec["samples"]:
    v["validate"](smp["input"] if smp["input"].endswith("\n") else smp["input"] + "\n")
print(json.dumps(out))
'''


def _gen_inputs(spec):
    d = C.CACHE_DIR / "sandbox"
    d.mkdir(parents=True, exist_ok=True)
    h = d / "gen_harness.py"
    h.write_text(GEN_HARNESS, encoding="utf-8")
    f = d / f"spec_{os.urandom(6).hex()}.json"   # 동시에 여러 세션이 출제해도 겹치지 않게
    f.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    try:
        r = subprocess.run([sys.executable, "-I", str(h), str(f)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    except subprocess.TimeoutExpired:
        raise ValueError("생성기·검사기가 120초 안에 끝나지 않음")
    finally:
        f.unlink(missing_ok=True)
    if r.returncode != 0:
        raise ValueError("생성기 또는 검사기 오류: " + r.stderr.strip()[-600:])
    return json.loads(r.stdout)


def _outs(code, inputs, limit, label):
    r = SB.run_python(code, "stdin", inputs, limit)
    if "ce" in r:
        raise ValueError(f"{label} 문법 오류: {r['ce'][:300]}")
    return r["results"]


def verify(spec: dict, progress=lambda s: None) -> dict:
    need = ["title", "statement", "input", "output", "samples", "solution", "solution2", "brute", "generator", "validator", "wrongs"]
    miss = [k for k in need if not spec.get(k)]
    if miss:
        raise ValueError("필드 누락: " + ", ".join(miss))
    if not isinstance(spec["wrongs"], list) or len(spec["wrongs"]) < 2:
        raise ValueError("wrongs는 2개여야 함")
    progress("테스트 케이스 100개 생성")
    cases = _gen_inputs(spec)
    inputs = [c["input"] for c in cases]
    progress("정답 코드 실행")
    a = _outs(spec["solution"], inputs, 10000, "solution")
    bad = [i for i, x in enumerate(a) if x.get("err") or x.get("hang")]
    if bad:
        x = a[bad[0]]
        raise ValueError(f"solution이 size {cases[bad[0]]['size']} 입력에서 실패: " + ((x.get("err") or "시간 초과")[:300]))
    maxms = max(x["ms"] for x in a)
    if maxms > 3000:
        raise ValueError(f"solution이 너무 느림 (최대 {round(maxms)}ms). 제약을 줄이거나 더 빠른 풀이로")
    progress("두 번째 정답과 비교")
    b = _outs(spec["solution2"], inputs, 10000, "solution2")
    diff = [i for i in range(len(cases)) if b[i].get("err") or SB.norm(b[i]["out"]) != SB.norm(a[i]["out"])]
    if diff:
        i = diff[0]
        raise ValueError(f"solution과 solution2가 다름 (size {cases[i]['size']}): 입력 {inputs[i][:200]!r} → {a[i]['out'][:80]!r} vs {b[i]['out'][:80]!r}")
    progress("작은 입력 완전탐색 비교")
    small = [i for i, c in enumerate(cases) if c["size"] <= 2]
    br = _outs(spec["brute"], [inputs[i] for i in small], 10000, "brute")
    for j, i in enumerate(small):
        if br[j].get("err") or br[j].get("hang") or SB.norm(br[j]["out"]) != SB.norm(a[i]["out"]):
            raise ValueError(f"완전탐색과 다름 (size {cases[i]['size']}): 입력 {inputs[i][:200]!r} → 정답 {a[i]['out'][:80]!r}, 완전탐색 {br[j]['out'][:80]!r}")
    progress("예제 확인")
    sm_in = [s["input"] if s["input"].endswith("\n") else s["input"] + "\n" for s in spec["samples"]]
    sm = _outs(spec["solution"], sm_in, 10000, "solution")
    for s, o in zip(spec["samples"], sm):
        if SB.norm(o["out"]) != SB.norm(s["output"]):
            raise ValueError(f"예제 출력이 정답 코드와 다름: 예제 {s['output'][:60]!r}, 정답 {o['out'][:60]!r}")
    progress("오답 코드 걸러지는지 확인")
    kills, winfo = [[] for _ in cases], []
    for j, w in enumerate(spec["wrongs"][:3]):
        o = _outs(w["code"], inputs, 10000, f"오답 {j + 1}")
        fails = [i for i in range(len(cases)) if not o[i].get("hang") and (o[i].get("err") or SB.norm(o[i]["out"]) != SB.norm(a[i]["out"]))]
        if not fails:
            raise ValueError(f"오답 {j + 1} \"{w.get('name', '')}\"이 모든 케이스를 통과함. 더 많이 틀리는 오답이나 그 오답을 잡는 케이스가 필요")
        for i in fails:
            kills[i].append(j)
        winfo.append({"name": w.get("name", ""), "fail_grading": len(fails)})
    limit = int(min(8000, max(2000, math.ceil(maxms * 6 / 100) * 100)))
    return {"cases": [{"input": c["input"], "expected": SB.norm(a[i]["out"]), "size": c["size"], "kills": kills[i]} for i, c in enumerate(cases)],
            "samples": [{"input": i_, "output": SB.norm(o["out"])} for i_, o in zip(sm_in, sm)],
            "limit_ms": limit, "verify": {"generated": len(cases), "refs_agree": len(cases), "brute_checked": len(small), "validator_ok": len(cases),
                                          "java_ok": None, "wrongs": winfo, "maxms": round(maxms)}}
