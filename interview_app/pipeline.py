"""단계 사이를 잇는 코드 오케스트레이션 (CLAUDE.md §1: 흐름은 코드가 정하고 LLM이 정하지 않는다).

S0 → 코딩 1·2 → S1 → 코딩 3 → S2 → (면접 끝) S3 → 공고 thread → ⏸ 담당관 최종 결정. 웹 API는 이 클래스의 메서드만 부른다.
- 사람 판단은 두 곳: decide_screening(S0.hr_screen), decide_final(S3.hr_decide). AI 출력은 참고이고 결정은 사람이다.
- 상태(applications.status) 변경은 각 단계의 코드 노드에서만 한다(S0 save_decision·handoff, invite, S2 create_session, S3 report, S3 save_final_decision, 배치 no_show).
- 링크 토큰 원문은 send_invite의 반환값으로 한 번만 나가고 어디에도 남기지 않는다(DB에는 해시만).
- 재개 값은 각 그래프의 pydantic이 검증한다(phase·graph_version 불일치는 무시하고 flags 기록).
"""
from __future__ import annotations

import random
from typing import Any

from interview_app.runtime import Runtime
from interview_app.s0 import graph as g0
from interview_app.s0.ingest import ingest, split_store
from interview_app.s0.invite import InviteError, hash_token, issue_invite, start_with_token
from interview_app.s0.lab.common import RouterSummarizer
from interview_app.s1 import exam
from interview_app.redis_store import FailCounter
from interview_app.s1 import graph as g1
from interview_app.s2 import graph as g2
from interview_app.s3 import graph as g3
from interview_app.s3 import posting as gp
from interview_app.s3.decide import PHASE_S3


class Pipeline:
    def __init__(self, rt: Runtime):
        self.rt, self.S = rt, rt.settings
        self._reenter = FailCounter("exam_reenter", rt.settings)       # 화상 면접 중 창을 닫았을 때 같은 링크로 다시 들어온 횟수(Redis, 키에 TTL)

    # ── 접수 ───────────────────────────────────────────────
    def apply(self, raw: dict, *, consent_overseas: bool = True, replace: bool = False) -> dict:
        """정제 JSON을 검증(V1·V3~V5)하고 저장·요약·벡터까지. 반환 {application_id|None, issues, blocked}.
        PDF는 s0.pdf_extract.to_raw로 먼저 이 JSON으로 바꾼다(온프레미스). 요약은 가린 글만 외부로 나간다."""
        with self.rt.connect() as c:
            checked = ingest(c, self.S, raw)
            issues = [i.as_dict() for i in checked.issues]
            if checked.blocked:
                return {"application_id": None, "issues": issues, "blocked": True}
            summ = RouterSummarizer(self.rt.router, max_tokens=self.S.get("screening.max_tokens.summary")) if consent_overseas else None
            res = split_store(c, checked, summarizer=summ, embedder=self.rt.embedder, replace=replace)      # replace=True: 지원서 수정(같은 공고의 기존 접수본을 새 파일로 바꿔 적재)
        return {"application_id": res["application_id"], "issues": issues, "blocked": False, "report": res["report"]}

    # ── S0 ────────────────────────────────────────────────
    def start_screening(self, application_id: int, *, consent_overseas: bool = True) -> dict:
        """하드 필터 → 검색 → AI 평가 → ⏸ hr_screen 대기. 마감 뒤 일괄로 부르거나 시험에서는 바로 부른다."""
        return g0.start(self.rt.s0, self.S, application_id, consent_overseas=consent_overseas)

    def decide_screening(self, application_id: int, decision: str, decided_by: str, reason: str, evaluation_id: int | None = None) -> dict:
        return g0.resume(self.rt.s0, self.S, application_id, {"phase": "HR1", "decision": decision, "decided_by": decided_by,
                                                              "reason": reason, "evaluation_id": evaluation_id})

    # ── 응시 안내·코딩 ──────────────────────────────────────
    def send_invite(self, application_id: int, sent_by: str) -> str:
        """코딩 대기 → invite_sent. 토큰 원문을 돌려준다(링크로 만들어 담당관이 전달). 저장·로그 금지."""
        with self.rt.connect() as c:
            return issue_invite(c, application_id, sent_by)

    def open_exam(self, token: str, *, job: str | None = None, rng: random.Random | None = None) -> dict:
        """링크 접속: 코딩 세션·상태 coding, 문제 3개 배정(재접속이면 그대로), S1 그래프가 CT2 대기까지 간다."""
        with self.rt.connect() as c:
            row = c.execute("SELECT application_id FROM coding_invite WHERE token_hash=%s", (hash_token(token),)).fetchone()
            if row is None:
                raise InviteError("INVITE_INVALID")
            re = c.execute("""SELECT a.status, i.used_at, i.revoked_at, (SELECT s.status FROM interview_session s WHERE s.application_id=a.application_id
                                                                          ORDER BY s.session_id DESC LIMIT 1)
                               FROM coding_invite i JOIN applications a USING (application_id) WHERE i.token_hash=%s""", (hash_token(token),)).fetchone()
            if re[0] == "interview" and re[1] is not None and re[2] is None and re[3] == "running":
                # 계정주 결정 11-16: 화상 면접 도중 창을 닫았어도 같은 링크로 **한 번은** 다시 들어와 이어 간다(대기 중인 질문부터). 두 번째부터는 거절.
                who, win = f"app{row[0]}", self.S.get("exam.reenter_window_s")
                if self._reenter.count(who, win) >= self.S.get("exam.reenter_max"):
                    raise InviteError("INVITE_INVALID")
                self._reenter.add(who, win)
                return {"application_id": row[0], "assigned": {}, "resumed": "interview"}
            app = start_with_token(c, token, f"S1-{row[0]}", g1.AG.graph_version(self.S))      # coding_session.graph_thread_id = S1 thread
            assigned = exam.start_exam(c, app, rng)
            job = job or c.execute("SELECT p.job_family FROM applications a JOIN job_postings p USING (posting_code) WHERE a.application_id=%s", (app,)).fetchone()[0]
        if not self.rt.s1.get_state(g1.run_config(self.S, app)).values:                 # 재접속이면 다시 시작하지 않는다
            g1.start(self.rt.s1, self.S, app, job)
        return {"application_id": app, "assigned": {k: list(v) for k, v in assigned.items()}}

    def problem(self, application_id: int, slot: int) -> dict:
        with self.rt.connect() as c:
            return exam.public_problem(c, application_id, slot)

    def submit_code(self, application_id: int, slot: int, lang: str, code: str, note: str = "") -> dict:
        with self.rt.connect() as c:
            return exam.submit(c, self.S, application_id, slot, lang, code, note)

    def finish_ct12(self, application_id: int) -> dict:
        """1·2번을 마쳤다 → S1이 3번을 준비(등급·리뷰·HyDE·검색·출제)한다. 3번이 준비되면 wait_ct_end까지 간다."""
        return g1.resume(self.rt.s1, self.S, application_id, {"phase": "CT", "event": "ct2_done"})

    def finish_ct3(self, application_id: int) -> dict:
        """3번을 마쳤다 → S1 finalize(coding_result 저장)."""
        return g1.resume(self.rt.s1, self.S, application_id, {"phase": "CT", "event": "ct3_done"})

    # ── S2 화상 ────────────────────────────────────────────
    def start_interview(self, application_id: int, *, consent_api: bool = True) -> dict:
        """코딩이 끝난 지원 건의 화상 면접 시작(상태 coding → interview는 여기서). 첫 질문에서 ⏸."""
        graph, D = self.rt.s2
        st = graph.get_state(g2.run_config(self.S, application_id))
        if st.values:                                          # 새로고침·재접속: 다시 시작하지 않고 기다리는 질문(⏸)을 그대로 돌려준다
            its = [i for t in st.tasks for i in t.interrupts]
            return {"__interrupt__": its, "resumed": True}
        with self.rt.connect() as c, c.transaction():          # 코딩 끝 → 화상 면접 (status_transitions 0017). S2 그래프는 상태를 바꾸지 않는다
            c.execute("UPDATE applications SET status='interview' WHERE application_id=%s AND status='coding'", (application_id,))
        return g2.start(graph, self.S, D, application_id, consent_api=consent_api)

    def answer(self, application_id: int, text: str, kind: str = "answer", *, source: str = "voice", raw_text: str | None = None,
               edit_ratio: float | None = None, input_ms: int | None = None) -> dict:
        """답변을 S2에 넘긴다. source·raw_text·edit_ratio·input_ms 는 0037(E-06·E-07) 확인용 기록이고 평가는 text(확정한 글)만 읽는다."""
        return g2.resume(self.rt.s2[0], self.S, application_id, {"phase": "S2", "kind": kind, "text": text, "source": source,
                                                                 "raw_text": raw_text, "edit_ratio": edit_ratio, "input_ms": input_ms})

    def pending_key(self, application_id: int) -> str | None:
        """지금 답을 기다리는 문항의 키 "item:kind"(⏸ ask의 item·kind; 보충 질문은 item이 같아 kind를 함께 쓴다). 없으면 None. 읽기만 한다."""
        st = self.rt.s2[0].get_state(g2.run_config(self.S, application_id))
        for t in st.tasks:
            for i in t.interrupts:
                v = getattr(i, "value", None)
                if isinstance(v, dict) and v.get("item") is not None:
                    return f"{v['item']}:{v.get('kind')}"
        return None

    # ── S3 ────────────────────────────────────────────────
    def evaluate(self, application_id: int) -> dict:
        """면접이 끝난 지원 건의 종합 평가(보고서 생성, 상태 interview → report_ready). 같은 건을 다시 불러도 보고서는 하나."""
        return g3.run(self.rt.s3, self.S, application_id)

    def rank_and_open(self, posting_code: str) -> dict | None:
        """공고 thread: 순위 대기 처리 → (마감·확정이면) ⏸ hr_decide. 이미 ⏸에서 기다리는 중이면 None."""
        return gp.start(self.rt.posting, self.S, posting_code)

    def decide_final(self, posting_code: str, report_id: int, decision: str, decided_by: str, reason: str) -> dict:
        """⏸ hr_decide 재개 값 하나로만 들어온다(FastAPI 재개 엔드포인트). 아직 ⏸가 열리지 않았으면(마감·순위 확정 전) 거절하고 flags에 남긴다."""
        if not gp.waiting(self.rt.posting, self.S, posting_code):
            return {"hr_outcome": None, "open_reports": None, "flags": ["hr_decide:not_open"]}
        return gp.resume(self.rt.posting, self.S, posting_code, {"phase": PHASE_S3, "graph_version": self.S.get("final.posting_graph_version"),
                                                                 "decision": decision, "decided_by": decided_by, "reason": reason, "report_id": str(report_id)})

    def close_posting(self, posting_code: str, closed_by: str, reason: str | None = None) -> None:
        """담당관이 공고를 닫는다(재량 마감). 넣은 뒤 고치지 않는다(DB)."""
        with self.rt.connect() as c:
            c.execute("UPDATE job_postings SET closed_at=now(), closed_by=%s, close_reason=%s WHERE posting_code=%s", (closed_by, reason, posting_code))

    # ── 읽기 (화면은 RDB 뷰만 읽고 체크포인트는 읽지 않는다) ───────
    def view(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self.rt.connect() as c:
            cur = c.execute(sql, params)
            cols = [d.name for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]
