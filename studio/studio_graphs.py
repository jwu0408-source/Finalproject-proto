"""LangGraph Studio용 진입점(시험 전용). 체크포인터 없이 그래프만 내보낸다(Studio 서버가 자기 저장소를 붙인다).
실제 구성(외부 Anthropic·온프레미스 Ollama·bge-m3·NLI)을 그대로 쓴다. 앱 코드는 바꾸지 않는다.
시험 DB가 아니라 개발 DB(postgres)를 읽는다. DATABASE_URL이 있으면 그것을 쓴다.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "db_lab")]

import interview_app.runtime as _R  # noqa: E402
from interview_app.config import load_env  # noqa: E402
from interview_app.runtime import from_env  # noqa: E402

os.environ["LANGSMITH_TRACING"] = "true"     # 시험판 예외(계정주 11-16): 이 Studio 서버 프로세스에서만 켠다. .env에는 켜 두지 않는다
load_env()                              # .env의 키를 이 서버 프로세스 환경으로(값은 출력하지 않는다). LANGSMITH_API_KEY가 없으면 Studio 실행 기록이 안 올라간다
_rt = None
_g = {}                                  # Studio는 화면을 열 때마다 팩토리를 부른다. 12초씩 걸리는 그래프 조립을 한 번만 하도록 담아 둔다


def _runtime():
    rt = getattr(_R, "_studio_rt", None)
    if rt is None:
        url = os.environ.get("STUDIO_DB_URL") or "postgresql://postgres:1234@127.0.0.1:5432/postgres"
        rt = _R._studio_rt = from_env(models=True, db_url=url)          # saver는 열지 않는다 → 그래프는 체크포인터 없이 만들어진다
        _R._studio_graphs = {}
    return rt


def _cached(key, make):
    _runtime()
    g = _R._studio_graphs
    if key not in g:
        g[key] = make()
    return g[key]


def s2_interview():
    return _cached("s2", _s2)


def _s2():
    """S2 화상 면접 (⏸ ask에서 답변 입력). 규칙판(AGENT_LEAD_S2 꺼짐)."""
    from interview_app.s2.graph import build_s2_graph
    from interview_app.s2.llm import LabRouter
    rt = _runtime()
    return build_s2_graph(rt.settings, connect=rt.connect, router=LabRouter(rt.settings, rt.router, consent_api=True),
                          embedder=rt.embedder, reranker=rt.reranker, nli=rt.nli, checkpointer=None, agent_llm=None)[0]


def s3_evaluate():
    return _cached("s3", _s3)


def _s3():
    """S3 지원자별 종합 평가."""
    from interview_app.s3.graph import build_s3_graph
    rt = _runtime()
    return build_s3_graph(rt.settings, connect=rt.connect, router=rt.router, checkpointer=None)


def s3_posting():
    return _cached("post", _post)


def _post():
    """S3 공고 thread (순위 → ⏸ 최종 결정)."""
    from interview_app.s3.posting import build_posting_graph
    rt = _runtime()
    return build_posting_graph(rt.settings, connect=rt.connect, router=rt.router, checkpointer=None)


def s1_coding():
    return _cached("s1", _s1)


def _s1():
    """S1 코딩 시험 (1·2번 채점 → 리뷰 → 3번 출제 → finalize). 규칙판(AGENT_LEAD_S1 꺼짐)."""
    from interview_app.s1.graph import build_s1_graph
    from interview_app.s1.llm import S1LLM
    rt = _runtime()
    return build_s1_graph(rt.settings, connect=rt.connect, llm=S1LLM(rt.settings), embedder=rt.embedder, checkpointer=None, agent_llm=None)


def s0_screening():
    return _cached("s0", _s0)


def _s0():
    """S0 1차 서류 평가 (검색 → AI 평가 → ⏸ hr_screen)."""
    from interview_app.s0.graph import build_s0_graph
    rt = _runtime()
    return build_s0_graph(rt.settings, connect=rt.connect, router=rt.router, checkpointer=None, reranker=rt.reranker, embedder=rt.embedder)
