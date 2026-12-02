"""LangGraph Studio 서버를 띄운다(시험 전용). 계정주 11-16: 시험판 한정으로 LangSmith 전체 기록을 켠다.

  .venv-app\Scripts\python.exe tools/studio_up.py [--port 2025]

Studio 화면이 'LangSmith API 키가 없다'고 하는 것은 서버가 **시작할 때** 환경변수에 LANGSMITH_API_KEY·LANGSMITH_TRACING=true가 없어서다.
.env에는 TRACING=false로 둬야 하므로(운영 전환 때 켜진 채 남지 않게) 여기서 이 프로세스에만 true로 켜고, .env의 키를 환경으로 읽어 온다(값은 출력하지 않는다).
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["LANGSMITH_TRACING"] = "true"                 # load_env()보다 먼저: .env의 false가 이 값을 덮지 않는다
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ["PYTHONUTF8"] = "1"
os.environ["PYTHONIOENCODING"] = "utf-8"

from interview_app.config import load_env  # noqa: E402

load_env()
ap = argparse.ArgumentParser()
ap.add_argument("--port", default="2025")
a = ap.parse_args()
print("LANGSMITH_API_KEY 있음:", bool(os.environ.get("LANGSMITH_API_KEY")), "· tracing:", os.environ["LANGSMITH_TRACING"], flush=True)
exe = ROOT / ".venv-app" / "Scripts" / "langgraph.exe"
sys.exit(subprocess.call([str(exe), "dev", "--no-browser", "--no-reload", "--port", a.port, "--allow-blocking"], cwd=str(ROOT)))
