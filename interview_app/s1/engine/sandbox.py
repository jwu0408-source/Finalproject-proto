"""서버 채점 (CT-20·26). Python·Java 모두 이 PC의 별도 프로세스에서 돈다.

공통 규칙 (기존 시연판과 같음)
- 코드를 한 번 준비하고 프로세스 하나에서 케이스를 이어 실행한다. 케이스마다 전역 상태는 새로 만든다.
- 케이스가 (제한 + 2초) 안에 끝나지 않으면 HANG → 시간 초과로 적고 새 프로세스로 다음 케이스부터 잇는다.
- 판정: 예외 → RE, 시간 > 제한 → TLE, 출력 비교(줄 끝 공백·마지막 빈 줄 무시) → AC/WA. 컴파일 실패 → 전부 CE.

주의: 판매판은 이 실행 부분을 네트워크 차단·자원 제한 컨테이너로 바꾼다 (NFR-CT-01). 지금은 실험용이다.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import traceback

from . import config as C
from . import java_runner
from .proc import stream_run

HANG_EXTRA_MS = 2000

PY_HARNESS = r'''
import base64, builtins, io, json, sys, threading, time, traceback
code_path, mode, cases_path, start, limit = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), float(sys.argv[5])
src = open(code_path, encoding="utf-8").read()
code = compile(src, "solution.py", "exec")
cases = [base64.b64decode(l.strip()).decode("utf-8") for l in open(cases_path, encoding="utf-8") if l.strip()]
real_out, real_in = sys.stdout, sys.stdin
sys.setrecursionlimit(1000000)
for _mb in (200, 128, 64, 0):        # Windows는 256MB 미만만 허용, 안 되면 줄인다
    try:
        threading.stack_size(_mb * 1024 * 1024); break
    except (ValueError, RuntimeError):
        pass

def fmt(r):
    if isinstance(r, bool):
        return "true" if r else "false"
    if isinstance(r, (list, tuple, dict)):
        return json.dumps(r, ensure_ascii=False, separators=(",", ":"))
    return str(r)

def emit(i, st, ms, out, err):
    enc = lambda s: base64.b64encode(s.encode("utf-8")).decode()
    real_out.write(f"{i}\t{st}\t{ms}\t{enc(out)}\t{enc(err)}\n"); real_out.flush()

for i in range(start, len(cases)):
    data = cases[i]
    box = {"out": None, "err": None}
    buf = io.StringIO()
    def work():
        g = {"__name__": "__main__", "__builtins__": builtins}
        sys.stdin = io.TextIOWrapper(io.BytesIO(data.encode("utf-8") if mode == "stdin" else b""), encoding="utf-8")
        sys.stdout = buf
        try:
            exec(code, g)
            if mode == "func":
                f = g.get("solution")
                if not callable(f):
                    raise NameError("solution 함수를 찾을 수 없습니다")
                box["out"] = fmt(f(*json.loads(data)))
        except SystemExit:
            pass
        except BaseException as e:
            te = traceback.TracebackException(type(e), e, e.__traceback__)
            te.stack = traceback.StackSummary.from_list([fr for fr in te.stack if fr.filename == "solution.py"])
            box["err"] = "".join(te.format())
    t = threading.Thread(target=work, daemon=True)
    t0 = time.perf_counter(); t.start(); t.join((limit + 2000) / 1000)
    ms = (time.perf_counter() - t0) * 1000
    sys.stdout, sys.stdin = real_out, real_in
    if t.is_alive():
        emit(i, "HANG", ms, "", ""); real_out.flush(); import os; os._exit(3)
    out = box["out"] if (mode == "func" and box["err"] is None and box["out"] is not None) else buf.getvalue()
    emit(i, "RE" if box["err"] else "OK", ms, out, box["err"] or "")
'''


def _work():
    d = C.CACHE_DIR / "sandbox"
    d.mkdir(parents=True, exist_ok=True)
    h = d / "py_harness.py"
    if not h.exists() or h.read_text(encoding="utf-8") != PY_HARNESS:
        h.write_text(PY_HARNESS, encoding="utf-8")
    return d, h


def python_compile_error(code: str):
    try:
        compile(code, "solution.py", "exec")
        return None
    except SyntaxError as e:
        return "".join(traceback.format_exception_only(type(e), e))


def run_python(code: str, mode: str, inputs: list[str], limit_ms: int, on_each=None) -> dict:
    """inputs: stdin 문자열 또는 func 인자 JSON 배열 문자열. 반환 {'ce': msg} 또는 {'results': [...]}
    on_each(k, 결과): 케이스 k가 끝날 때마다 (진행 게이지). 비정상 종료로 채운 케이스도 알린다."""
    ce = python_compile_error(code)
    if ce:
        return {"ce": ce}
    d, harness = _work()
    tag = os.urandom(6).hex()
    code_f, cases_f = d / f"{tag}.py", d / f"{tag}.txt"
    code_f.write_text(code, encoding="utf-8")
    cases_f.write_text("\n".join(base64.b64encode(x.encode()).decode() for x in inputs) + "\n", encoding="utf-8")
    results = [None] * len(inputs)

    def put(k, r):
        results[k] = r
        if on_each:
            on_each(k, r)
    i = 0
    try:
        while i < len(inputs):
            budget = (limit_ms + HANG_EXTRA_MS) * (len(inputs) - i) / 1000 + 15
            state = {"restarted": False}

            def on_line(line):
                p = line.split("\t")
                if len(p) != 5 or not p[0].isdigit():
                    return
                k, st, ms = int(p[0]), p[1], float(p[2])
                out = base64.b64decode(p[3]).decode("utf-8", "replace")
                err = base64.b64decode(p[4]).decode("utf-8", "replace")
                if st == "HANG":
                    state["restarted"] = True
                    put(k, {"out": "", "err": None, "ms": limit_ms + HANG_EXTRA_MS, "hang": True})
                else:
                    put(k, {"out": out, "err": err if st == "RE" else None, "ms": ms})
            stdout, rc, stderr = stream_run([sys.executable, "-I", str(harness), str(code_f), mode, str(cases_f), str(i), str(limit_ms)], budget, on_line)
            restarted = state["restarted"]
            while i < len(inputs) and results[i] is not None:
                i += 1
            if i < len(inputs) and not restarted and not stdout.strip() and "Traceback" in (stderr or ""):
                msg = "채점기 시작 오류 (지원자 코드 문제 아님):\n" + stderr[-1500:]
                for k in range(i, len(inputs)):
                    put(k, {"out": "", "err": msg, "ms": 0, "harness": True})
                break
            if i < len(inputs) and not restarted:
                msg = (stderr or "")[-1500:]
                put(i, {"out": "", "err": None, "ms": limit_ms + HANG_EXTRA_MS, "hang": True} if rc == -9 else
                    {"out": "", "err": f"실행이 비정상 종료되었습니다 (종료 코드 {rc}).\n{msg}", "ms": 0})
                i += 1
    finally:
        for f in (code_f, cases_f):
            try:
                f.unlink()
            except OSError:
                pass
    return {"results": results}


def run(lang: str, code: str, mode: str, inputs: list[str], limit_ms: int, java_call: str | None = None, on_each=None) -> dict:
    if lang == "java":
        return java_runner.run(code, mode, java_call, inputs, limit_ms, on_each)
    return run_python(code, mode, inputs, limit_ms, on_each)


# ---------------- 판정 (기존 시연판 judge·grade와 같은 규칙) ----------------
def norm(s) -> str:
    lines = str(s).replace("\r", "").split("\n")
    return "\n".join(l.rstrip() for l in lines).rstrip("\n")


def judge(expected: str, m: dict, limit_ms: int) -> dict:
    if m.get("err") is not None:
        return {"v": "RE", "err": m["err"], "out": m.get("out", ""), "ms": m.get("ms")}
    if m.get("hang") or m.get("ms", 0) > limit_ms:
        return {"v": "TLE", "out": m.get("out", ""), "ms": m.get("ms")}
    return {"v": "AC" if norm(m.get("out", "")) == norm(expected) else "WA", "out": m.get("out", ""), "ms": m.get("ms")}


def grade(verdicts: list[str], sizes: list[int]) -> dict:
    groups = [{"p": 0, "n": 0} for _ in range(5)]
    cnt = {"AC": 0, "WA": 0, "TLE": 0, "RE": 0, "CE": 0}
    for v, s in zip(verdicts, sizes):
        g = groups[max(1, min(5, s)) - 1]
        g["n"] += 1
        cnt[v] += 1
        if v == "AC":
            g["p"] += 1
    used = [g for g in groups if g["n"]]
    partial = sum(g["p"] / g["n"] for g in used) / len(used) * 100 if used else 0
    return {"groups": groups, "partial": round(partial, 1), "pass": cnt["AC"], "total": len(verdicts), "cnt": cnt,
            "verdicts": "".join(v[0] for v in verdicts)}


def judge_all(lang, code, mode, cases, limit_ms, java_call=None, on_case=None) -> dict:
    """cases: [{'input': str, 'expected': str, 'size': int}] → 채점 결과 + 케이스별 판정
    on_case(k, 판정): 케이스가 끝날 때마다 (제출 진행 게이지, 11-06). 컴파일 에러면 부르지 않는다."""
    each = (lambda k, m: on_case(k, judge(cases[k]["expected"], m, limit_ms)["v"])) if on_case else None
    r = run(lang, code, mode, [c["input"] for c in cases], limit_ms, java_call, each)
    if "ce" in r:
        res = [{"v": "CE", "err": r["ce"]} for _ in cases]
    else:
        res = [judge(c["expected"], m, limit_ms) for c, m in zip(cases, r["results"])]
    g = grade([x["v"] for x in res], [c.get("size", 1) for c in cases])
    first = next((x for x in res if x["v"] in ("CE", "RE")), None)
    g["firstErr"] = (first.get("err") or "")[:600] if first else None
    return {"grade": g, "cases": res}
