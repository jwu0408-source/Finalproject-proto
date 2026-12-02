"""실행 환경 한 곳: 설정 · DB 연결 · PostgresSaver(체크포인트) · LLM 라우터 · (선택) 임베더/재정렬/NLI, 그리고 단계별 그래프.

웹 서버와 점검 스크립트가 같은 모양으로 쓴다. 테스트는 `Runtime(...)`에 가짜 라우터를 넣어 만든다.
- 체크포인트는 PostgresSaver만(Redis 금지). `open()`이 연결을 열고 `close()`가 닫는다(with 문도 된다).
- 그래프는 처음 쓸 때 만든다(S2는 코퍼스·루브릭을 DB에서 읽어 오래 걸린다).
- 외부 API 키는 .env에서 읽고 출력하지 않는다.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Callable

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver

from interview_app.config import Settings, load_env, load_settings
from interview_app.db import connect as db_connect
from interview_app.llm.router import LLMRouter


@dataclass
class Runtime:
    settings: Settings
    db_url: str
    router: LLMRouter
    embedder: Any = None                       # BgeM3Embedder (없으면 벡터 대신 대체 순위)
    reranker: Any = None                       # BgeReranker (없으면 CE 검사 없음)
    nli: Any = None                            # 꼬리 질문 NLI (없으면 검사 생략을 기록)
    stt: Any = None                            # 음성 인식 Transcriber (없으면 음성 답변 불가: 화면에 알리고 nostt로 넘김)
    google: Any = None                         # google_auth.exchange 대신 쓸 함수(시험은 가짜를 넣는다: (code, verifier, settings) → claims)
    emotion: Any = None                       # affect.EmotionModel (없으면 설정 affect.model 로 처음 쓸 때 만든다). 시험은 가짜를 넣는다
    mailer: Any = None                         # 알림 메일 Mailer (없으면 설정(mail.backend)으로 만든다). 시험은 가짜를 넣는다
    s1_llm: Any = None                         # S1LLM (없으면 router로 만든다)
    s1_agent_llm: Any = None                   # AGENT_LEAD_S1 출제 모델(없으면 AnthropicToolChat). 시험은 FakeToolChat을 넣는다
    s2_agent_llm: Any = None                   # AGENT_LEAD_S2 면접관 모델(없으면 AnthropicToolChat). 시험은 FakeToolChat을 넣는다
    affect_agent_llm: Any = None               # affect_agent(표정 수치 설명) 온프레미스 도구 호출 모델. from_env가 OllamaToolChat을 넣고, 없으면 affect_agent를 돌리지 않는다(시험은 FakeToolChat)
    saver: PostgresSaver | None = None
    _cm: Any = field(default=None, repr=False)
    _graphs: dict = field(default_factory=dict, repr=False)

    # ── 연결 ──
    def connect(self) -> psycopg.Connection:
        return db_connect(self.db_url)

    def open(self) -> "Runtime":
        if self.saver is None:
            self._cm = PostgresSaver.from_conn_string(self.db_url)
            self.saver = self._cm.__enter__()
            self.saver.setup()
        return self

    def close(self) -> None:
        if self._cm is not None:
            self._cm.__exit__(None, None, None)
            self._cm, self.saver = None, None
        self._graphs.clear()

    def __enter__(self) -> "Runtime":
        return self.open()

    def __exit__(self, *exc) -> None:
        self.close()

    # ── 그래프 (처음 쓸 때 만든다) ──
    def _get(self, key: str, make: Callable[[], Any]) -> Any:
        if key not in self._graphs:
            if self.saver is None:
                raise RuntimeError("Runtime.open()을 먼저 부르세요 (체크포인트 연결)")
            self._graphs[key] = make()
        return self._graphs[key]

    @property
    def s0(self):
        from interview_app.s0.graph import build_s0_graph
        return self._get("s0", lambda: build_s0_graph(self.settings, connect=self.connect, router=self.router, checkpointer=self.saver,
                                                      reranker=self.reranker, embedder=self.embedder))

    @property
    def s1(self):
        from interview_app.s1 import agent as s1_agent
        from interview_app.s1.graph import build_s1_graph
        from interview_app.s1.llm import S1LLM

        def make():
            llm = self.s1_llm or S1LLM(self.settings)
            agent_llm = None
            if s1_agent.agent_on(self.settings):                     # AGENT_LEAD_S1: 출제 에이전트 모델(외부 API, 지원자 코드·문서 본문은 보지 않음)
                from interview_app.llm.tool_chat import AnthropicToolChat
                c = self.settings.get("coding.agent")
                agent_llm = self.s1_agent_llm or AnthropicToolChat(model=c["model"], api_version=self.settings.get("llm.anthropic_version"),
                                                                   max_tokens=c["max_tokens"], effort=c["effort"], timeout=c["timeout_s"])
            return build_s1_graph(self.settings, connect=self.connect, llm=llm, embedder=self.embedder, checkpointer=self.saver, agent_llm=agent_llm)
        return self._get("s1", make)

    @property
    def s2(self):
        """(그래프, Deps)"""
        from interview_app.s2 import agent_rules
        from interview_app.s2.graph import build_s2_graph
        from interview_app.s2.llm import LabRouter

        def make():
            llm = None
            if agent_rules.agent_on(self.settings):                # AGENT_LEAD_S2: 면접관 에이전트 모델(외부 API, tier 1·2 원문은 보지 않음)
                from interview_app.llm.tool_chat import AnthropicToolChat
                c = self.settings.get("interview.agent")
                llm = self.s2_agent_llm or AnthropicToolChat(model=c["model"], api_version=self.settings.get("llm.anthropic_version"),
                                                             max_tokens=c["max_tokens"], effort=c["effort"], timeout=c["timeout_s"])
            return build_s2_graph(self.settings, connect=self.connect, router=LabRouter(self.settings, self.router, consent_api=True),
                                  embedder=self.embedder, reranker=self.reranker, nli=self.nli, checkpointer=self.saver, agent_llm=llm)
        return self._get("s2", make)

    @property
    def s3(self):
        from interview_app.s3.graph import build_s3_graph
        return self._get("s3", lambda: build_s3_graph(self.settings, connect=self.connect, router=self.router, checkpointer=self.saver))

    @property
    def posting(self):
        from interview_app.s3.posting import build_posting_graph
        return self._get("posting", lambda: build_posting_graph(self.settings, connect=self.connect, router=self.router, checkpointer=self.saver))


def from_env(*, models: bool = True, db_url: str | None = None) -> Runtime:
    """운영·점검용: .env의 키로 Anthropic(외부)·Ollama(온프레미스) 라우터를 만든다. models=True면 bge-m3·재정렬을 CPU로 올린다(느림)."""
    from interview_app.llm.providers import AnthropicProvider, OllamaProvider
    load_env()
    s = load_settings()
    url = db_url or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL이 없습니다 (.env)")
    router = LLMRouter(s, external=AnthropicProvider(version=s.get("llm.anthropic_version"), profiles=s.get("llm.anthropic_profiles")),
                       onprem=OllamaProvider(s.get("llm.onprem_model")))
    emb = rer = nli = stt = None
    if models:
        from interview_app.s0.lab.common import BgeM3Embedder
        from interview_app.s0.lab.rerank import BgeReranker
        from interview_app.s2.lab.guard import NLI
        emb, rer, nli = BgeM3Embedder("cpu"), BgeReranker("cpu"), NLI(s.get("interview.nli_model"), "cpu")
        from interview_app.stt import Transcriber
        stt = Transcriber(s)                                   # 모델은 처음 쓸 때(또는 서버가 미리) 올린다
    from interview_app.llm.ollama_tool_chat import OllamaToolChat
    return Runtime(s, url, router, embedder=emb, reranker=rer, nli=nli, stt=stt,
                   affect_agent_llm=OllamaToolChat(model=s.get("llm.onprem_model")))
