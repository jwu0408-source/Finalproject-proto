"""5단계 처리 작업 (10_architecture §10). 하루 1회 DB 목록(뷰)을 읽어 처리한다. 기간 값은 모두 hiring_policy(DB) 한 곳.

원칙: 그래프가 그 지원 건을 기다리는 중이면 스케줄러는 재개 신호만 보내고 상태는 그래프 노드가 바꾼다. 그래프가 이미 끝났거나 만든 적 없는 건은 그래프 밖 배치(이 파일의 코드 노드)가 처리한다.
상태 변경은 결정·결과 기록과 같은 트랜잭션으로, DB 트리거 오류 코드(NO_SHOW_BEFORE_DEADLINE 등)는 그대로 flags에 남기며 작업은 멈추지 않는다. LLM 없음.

- run_no_show: v_invite_expired(응시 링크 만료) + v_posting_close_due(공고 마감인데 응시 중) → status no_show. 기한 판정은 DB 트리거가 한다.
  마감 뒤에도 접속 신호(exam_heartbeat)가 살아 있는 세션(exam.inactive_minutes 안)은 기간 끝 + exam.after_deadline_grace_minutes 까지 이번에 제외하고,
  신호가 끊기거나 추가 시간이 지나면 불참 처리한다(계정주 11-13, D3).
- run_hold_expiry: v_hold_expired → S0 hr_screen / S3 hr_decide 를 {hold_expired} 신호로 재개 → 노드가 system:hold_expired 불합격을 남긴다.
- notice_due / record_notice: 안내 대상 목록(v_notice_due)과 보낸 기록(쌓기만, 자동 발송 없음).
- retention_due / delete_checkpoints: 보관 기한 지난 목록과 PostgresSaver 체크포인트 삭제. 원본 행 삭제는 아직 안 한다(OPEN-E6: 추가만 가능한 표 때문에 cascade 삭제가 막힘 + OPEN-D4 법적 확인).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import psycopg

from interview_app.db import error_code


@dataclass
class JobReport:
    done: list[int] = field(default_factory=list)            # 처리된 application_id
    flags: list[str] = field(default_factory=list)           # "<application_id>:<오류 코드>"


# ─── 불참 (no_show) ──────────────────────────────────────────

def no_show_ids(conn: psycopg.Connection, inactive_minutes: int | None = None, grace_minutes: int | None = None) -> list[int]:
    """불참 대상. 응시 링크 만료(안 열었음) + 공고 마감 때 멈춰 있는 건.
    마감 때 응시 중인 세션(코딩·화상)은 **접속 신호(exam_heartbeat)가 살아 있고 기간 끝 + grace 분 안**이면 이번에 제외한다.
    신호가 없거나 inactive_minutes 분 넘게 없으면(끊김, D3), 또는 기간 끝 + grace 분을 넘기면(추가 시간 소진, 접속 중이어도) 대상이다.
    값을 주지 않으면 settings exam.inactive_minutes·exam.after_deadline_grace_minutes."""
    if inactive_minutes is None or grace_minutes is None:
        from interview_app.config import load_settings
        st = load_settings()
        inactive_minutes = st.get("exam.inactive_minutes") if inactive_minutes is None else inactive_minutes
        grace_minutes = st.get("exam.after_deadline_grace_minutes") if grace_minutes is None else grace_minutes
    return [r[0] for r in conn.execute(
        """SELECT application_id FROM v_invite_expired
           UNION SELECT application_id FROM v_posting_close_due
                 WHERE status = 'invite_sent'
                    OR last_seen_at IS NULL OR last_seen_at <= now() - make_interval(mins => %(inactive)s)
                    OR now() > closed_at + make_interval(mins => %(grace)s)
           ORDER BY 1""", {"inactive": inactive_minutes, "grace": grace_minutes})]


def mark_no_show(conn: psycopg.Connection, application_id: int) -> str | None:
    """불참 처리 코드 노드(그래프 밖). 성공하면 None, DB 트리거가 거부하면 오류 코드."""
    try:
        with conn.transaction():
            conn.execute("UPDATE applications SET status='no_show' WHERE application_id=%s", (application_id,))
        return None
    except psycopg.errors.Error as e:
        return error_code(e)


def run_no_show(conn: psycopg.Connection, inactive_minutes: int | None = None, grace_minutes: int | None = None) -> JobReport:
    rep = JobReport()
    for app in no_show_ids(conn, inactive_minutes, grace_minutes):
        flag = mark_no_show(conn, app)
        (rep.flags.append(f"{app}:{flag}") if flag else rep.done.append(app))
    return rep


# ─── 보류 만료 ───────────────────────────────────────────────

def expired_holds(conn: psycopg.Connection) -> list[tuple[int, str, str]]:
    """(application_id, stage, posting_code). stage = screening | final."""
    return [(a, s, p) for a, s, p in conn.execute(
        """SELECT h.application_id, h.stage, a.posting_code FROM v_hold_expired h JOIN applications a USING (application_id)
           ORDER BY h.stage, h.application_id""")]


def run_hold_expiry(conn: psycopg.Connection, *, resume_screening: Callable[[int], dict], resume_final: Callable[[str, int], dict]) -> JobReport:
    """보류 만료 건마다 해당 그래프에 재개 신호를 보낸다. 반환 flags에 그래프가 남긴 DB 오류 코드(HOLD_NOT_EXPIRED 등)를 옮긴다."""
    rep = JobReport()
    for app, stage, posting in expired_holds(conn):
        out = resume_screening(app) if stage == "screening" else resume_final(posting, app)
        bad = [f for f in (out or {}).get("flags", []) if "save_decision:" in f or "save_final_decision:" in f]
        # 같은 thread의 지난 flags가 섞여 있을 수 있어 이번 결과는 상태로 다시 확인한다
        done = conn.execute("SELECT status FROM applications WHERE application_id=%s", (app,)).fetchone()[0] in ("screen_rejected", "final_fail")
        if done:
            rep.done.append(app)
        else:
            rep.flags.append(f"{app}:{bad[-1].split(':')[-1] if bad else 'NOT_PROCESSED'}")
    return rep


# ─── 안내 ───────────────────────────────────────────────────

def notice_due(conn: psycopg.Connection) -> list[dict]:
    """안내해야 할 지원 건(불합격·보류·불참, 결정 뒤 notice_days 안). 보낸 기록이 결정 뒤에 있으면 목록에서 빠진다."""
    cur = conn.execute("SELECT * FROM v_notice_due ORDER BY due_at, application_id")
    cols = [d.name for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def record_notice(conn: psycopg.Connection, application_id: int, kind: str, stage: str, sent_by: str) -> int:
    """안내를 보냈다는 기록(쌓기만). 발송 자체는 담당관의 별도 행동이다(자동 발송 없음)."""
    return conn.execute("INSERT INTO applicant_notice (application_id, kind, stage, sent_by) VALUES (%s,%s,%s,%s) RETURNING notice_id",
                        (application_id, kind, stage, sent_by)).fetchone()[0]


# ─── 보관 기한 ──────────────────────────────────────────────

def retention_due(conn: psycopg.Connection) -> list[dict]:
    cur = conn.execute("SELECT * FROM v_retention_due ORDER BY retain_until, application_id")
    cols = [d.name for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def checkpoint_threads(application_id: int) -> list[str]:
    """이 지원 건의 체크포인트 thread 이름(S0은 application_id, S1·S2·S3는 S1-{id}·S2-{id}·S3-{id} (단계마다 따로 — 한 지원 건의 단계가 체크포인트를 섞지 않게)). 공고 thread는 지원자 단위가 아니라 대상 아님."""
    return [str(application_id), f"S1-{application_id}", f"S2-{application_id}", f"S3-{application_id}"]


def delete_checkpoints(saver, application_id: int) -> list[str]:
    """PostgresSaver에서 이 지원 건의 체크포인트 행을 지운다. 지운 thread 목록을 돌려준다."""
    gone = []
    for t in checkpoint_threads(application_id):
        saver.delete_thread(t)
        gone.append(t)
    return gone


# ─── 하루 1회 묶음 ───────────────────────────────────────────

def make_resumers(settings, s0_graph, posting_graph) -> tuple[Callable[[int], dict], Callable[[str, int], dict]]:
    """보류 만료 재개 신호 보내는 함수 두 개: (1차 hr_screen, 최종 hr_decide). 재개 값은 각 그래프의 pydantic이 검증한다."""
    from interview_app.s0 import graph as g0
    from interview_app.s3 import posting as gp

    def screening(app: int) -> dict:
        return g0.resume(s0_graph, settings, app, {"phase": "HR1", "hold_expired": True})

    def final(posting: str, app: int) -> dict:
        return gp.resume(posting_graph, settings, posting, {"phase": "S3", "graph_version": settings.get("final.posting_graph_version"),
                                                            "hold_expired": True, "application_id": app})
    return screening, final


def run_daily(conn: psycopg.Connection, *, resume_screening, resume_final) -> dict[str, JobReport]:
    """만료 → 불참, 보류 만료. 안내 목록·보관 목록은 읽기 전용이라 호출하는 쪽이 따로 본다. 한 작업이 실패해도 다음 작업은 계속한다."""
    out: dict[str, JobReport] = {}
    for name, fn in (("no_show", lambda: run_no_show(conn)),
                     ("hold_expiry", lambda: run_hold_expiry(conn, resume_screening=resume_screening, resume_final=resume_final))):
        try:
            out[name] = fn()
        except psycopg.errors.Error as e:
            out[name] = JobReport(flags=[f"job:{error_code(e)}"])
    return out
