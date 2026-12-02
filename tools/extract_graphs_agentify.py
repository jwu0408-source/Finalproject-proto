r"""컴파일된 실제 LangGraph에서 mermaid 그림 원문과 노드·엣지 목록을 뽑는다 (손으로 그리지 않는다).
  C:\big21\interview\.venv-app\Scripts\python.exe -X utf8 C:\big21\interview\tools\extract_graphs.py
- 앱 소스는 읽기만 한다(C:\big21\interview). DB는 읽기만(코퍼스·루브릭 로드). 출력: C:\big21\interview\graphs_agentify_20261120\ (11-20판. graphs_0040 은 11-17판 그대로 둔다). 에이전트 그래프 3개: S1·S2 에이전트판 + affect_agent(온프레미스, 체크포인트 없이 한 번 도는 서브 루프)
"""
import json
import os
import sys
from pathlib import Path

SRC = Path(r"C:\big21\interview")
OUT = Path(r"C:\big21\interview\graphs_agentify_20261120")
sys.path[:0] = [str(SRC), str(SRC / "db_lab")]
os.chdir(SRC)
os.environ.setdefault("HF_HUB_OFFLINE", "1")
DB = os.environ.get("EXTRACT_DB", "postgresql://postgres:1234@127.0.0.1:5432/postgres")

from interview_app.config import load_settings          # noqa: E402
from interview_app.db import connect                    # noqa: E402
from interview_app.llm.providers import FakeProvider    # noqa: E402
from interview_app.llm.router import LLMRouter          # noqa: E402
from interview_app.llm.tool_chat import FakeToolChat    # noqa: E402
from interview_app.affect_agent import AffectAgent      # noqa: E402
from interview_app.s1.graph import build_s1_graph       # noqa: E402
from interview_app.s1.llm import S1LLM                  # noqa: E402
from interview_app.s2.graph import build_s2_graph       # noqa: E402
from interview_app.s2.llm import LabRouter              # noqa: E402

S = load_settings()
OUT.mkdir(parents=True, exist_ok=True)
fake_agent = lambda: FakeToolChat(script=lambda m: None)   # noqa: E731  (그림용: 호출하지 않음)


def dump(name, g):
    gg = g.get_graph(xray=True)
    (OUT / f"{name}.mmd").write_text(gg.draw_mermaid(), encoding="utf-8")
    nodes = sorted(gg.nodes)
    edges = [{"from": e.source, "to": e.target, "conditional": bool(e.conditional), "label": e.data} for e in gg.edges]
    (OUT / f"{name}.json").write_text(json.dumps({"nodes": nodes, "edges": edges}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(name, len(nodes), "nodes", len(edges), "edges")


def s1(agent):
    f = lambda p: "{}"      # noqa: E731
    routers = {t: LLMRouter(S, external=FakeProvider(f, name="ext", model="x", is_onprem=False),
                            onprem=FakeProvider(f, name="on", model="x", is_onprem=True)) for t in ("quick", "default", "complex")}
    llm = S1LLM(S, routers=routers, onprem=routers["quick"].onprem)
    return build_s1_graph(S, connect=lambda: connect(DB), llm=llm, embedder=None, checkpointer=None, agent_llm=fake_agent() if agent else None)


def s2(agent):
    f = lambda p: "{}"      # noqa: E731
    router = LLMRouter(S, external=FakeProvider(f, name="ext", model="x", is_onprem=False), onprem=FakeProvider(f, name="on", model="x", is_onprem=True))
    g, _D = build_s2_graph(S, connect=lambda: connect(DB), router=LabRouter(S, router, consent_api=True), checkpointer=None,
                           agent_llm=fake_agent() if agent else None)
    return g


for flag in ("AGENT_LEAD_S1", "AGENT_LEAD_S2"):
    os.environ.pop(flag, None)
dump("s1_rule", s1(False))
dump("s2_rule", s2(False))
os.environ["AGENT_LEAD_S1"] = "1"
os.environ["AGENT_LEAD_S2"] = "1"
dump("s1_agent", s1(True))
dump("s2_agent", s2(True))
dump("affect_agent", AffectAgent(lambda: connect(DB), S, 0, fake_agent()).graph)     # 그림용: 호출하지 않음(session_id 0)
