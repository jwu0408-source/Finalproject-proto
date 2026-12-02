r"""S0·S3(지원 건)·공고 thread 그래프의 노드·엣지를 컴파일된 실제 LangGraph에서 뽑는다 (전체 구성도의 근거). 앱 소스는 읽기만 한다.
  C:\big21\interview\.venv-app\Scripts\python.exe -X utf8 C:\big21\interview\tools\extract_overview_graphs.py
출력(11-20판): C:\big21\interview\graphs_20261120\s0.{mmd,json}, s3.{mmd,json}, posting.{mmd,json}
"""
import json
import os
import sys
from pathlib import Path

SRC = Path(r"C:\big21\interview")
OUT = Path(r"C:\big21\interview\graphs_20261120")
sys.path[:0] = [str(SRC), str(SRC / "db_lab")]
os.chdir(SRC)
os.environ.setdefault("HF_HUB_OFFLINE", "1")
DB = os.environ.get("EXTRACT_DB", "postgresql://postgres:1234@127.0.0.1:5432/postgres")

from interview_app.config import load_settings          # noqa: E402
from interview_app.db import connect                    # noqa: E402
from interview_app.llm.providers import FakeProvider    # noqa: E402
from interview_app.llm.router import LLMRouter          # noqa: E402
from interview_app.s0.graph import build_s0_graph       # noqa: E402
from interview_app.s3.graph import build_s3_graph       # noqa: E402
from interview_app.s3.posting import build_posting_graph  # noqa: E402

S = load_settings()
f = lambda p: "{}"      # noqa: E731
router = LLMRouter(S, external=FakeProvider(f, name="ext", model="x", is_onprem=False), onprem=FakeProvider(f, name="on", model="x", is_onprem=True))
kw = dict(connect=lambda: connect(DB), router=router)


def dump(name, g):
    gg = g.get_graph(xray=True)
    (OUT / f"{name}.mmd").write_text(gg.draw_mermaid(), encoding="utf-8")
    edges = [{"from": e.source, "to": e.target, "conditional": bool(e.conditional), "label": e.data} for e in gg.edges]
    (OUT / f"{name}.json").write_text(json.dumps({"nodes": sorted(gg.nodes), "edges": edges}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(name, len(gg.nodes), "nodes", len(edges), "edges")


dump("s0", build_s0_graph(S, checkpointer=None, **kw))
dump("s3", build_s3_graph(S, **kw))
dump("posting", build_posting_graph(S, **kw))
