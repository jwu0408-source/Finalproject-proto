"""채점 프로세스 실행 공통: 출력 줄을 실시간으로 읽어 케이스가 끝날 때마다 알린다 (진행 게이지용, 11-06).
subprocess.run(capture_output, timeout)과 같은 결과(stdout 전체, 종료 코드, stderr)를 돌려준다. 시간 초과면 종료 코드 -9."""
from __future__ import annotations

import subprocess
import threading


def stream_run(cmd: list[str], timeout: float, on_line=None) -> tuple[str, int, str]:
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", bufsize=1)
    err: list[str] = []
    te = threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True)   # stderr가 차서 멈추지 않게 따로 읽는다
    te.start()
    killed = threading.Event()

    def kill():
        killed.set()
        try:
            p.kill()
        except OSError:
            pass
    timer = threading.Timer(timeout, kill)
    timer.start()
    out: list[str] = []
    try:
        for line in p.stdout:
            out.append(line)
            if on_line:
                try:
                    on_line(line.rstrip("\r\n"))
                except Exception:  # noqa  화면 알림 실패가 채점을 멈추면 안 된다
                    pass
        p.wait()
    finally:
        timer.cancel()
    te.join(5)
    if killed.is_set():
        return "".join(out), -9, ""
    return "".join(out), p.returncode, "".join(err)
