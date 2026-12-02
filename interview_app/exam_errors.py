"""응시 도중 서버 오류 기록(record_exam_error)과 동의 기록·스냅샷(consents). 계정주 결정 11-13.

- 끊긴 원인이 서버 오류로 기록된 건에만 담당관 화면에 '시스템 장애로 중단' 표시를 한다(v_exam_system_failure). 상태 전이·점수·순위에는 영향이 없고,
  기간이 끝나면 불참(no_show) 그대로다(D3). 화상은 interview_session.status='error', 코딩은 coding_session.error_at·error_note(DB 0035)에 기록한다.
- 오류 메모에는 예외 종류와 경로만 남기고 예외 본문·개인정보·코드·답변은 넣지 않는다.
- 동의: applicant_consents 는 기록·화면용이고, 동작을 가르는 판단(외부 전송 허용)은 세션 스냅샷 칸(interview_session.consent_api)만 읽는다.
  세션 시작 때 이 표의 overseas 값을 한 번 복사한다(consent_for_session). 표정 분석(affect)도 같은 규칙으로 interview_affect_run.consent 에 복사해야 한다 — 그 작업이 켜질 때(OPEN-D2) snapshot() 을 쓴다.
"""
from __future__ import annotations

import psycopg

CONSENT_KINDS = ("privacy", "overseas", "audio", "ai_eval", "face_match", "affect")
REQUIRED_TRUE = ("audio", "ai_eval")                      # 음성 녹음·AI 평가 활용은 동의 없이는 응시를 시작할 수 없다(국외 전송은 거절하면 전부 온프레미스로 간다)


def record_exam_error(conn: psycopg.Connection, application_id: int, note: str) -> str | None:
    """응시 중(coding·interview)인 지원 건의 서버 오류를 기록한다. 반환: 'coding' | 'interview' | None(응시 중이 아님, 기록 안 함)."""
    row = conn.execute("SELECT status FROM applications WHERE application_id=%s", (application_id,)).fetchone()
    if row is None:
        return None
    with conn.transaction():
        if row[0] == "coding":
            n = conn.execute("""UPDATE coding_session SET error_at=now(), error_note=%s WHERE application_id=%s AND ended_at IS NULL""", (note[:300], application_id)).rowcount
            return "coding" if n else None
        if row[0] == "interview":
            n = conn.execute("""UPDATE interview_session SET status='error', ended_at=coalesce(ended_at, now()) WHERE application_id=%s AND status='running'""", (application_id,)).rowcount
            return "interview" if n else None
    return None


def record_consents(conn: psycopg.Connection, application_id: int, values: dict[str, bool]) -> None:
    """동의 기록(같은 키 덮어쓰기). 알 수 없는 종류는 거절한다."""
    bad = [k for k in values if k not in CONSENT_KINDS]
    if bad:
        raise ValueError(f"알 수 없는 동의 종류: {', '.join(bad)}")
    with conn.transaction():
        for kind, agreed in values.items():
            conn.execute("""INSERT INTO applicant_consents (application_id, kind, agreed) VALUES (%s,%s,%s)
                            ON CONFLICT (application_id, kind) DO UPDATE SET agreed = EXCLUDED.agreed, at = now()""", (application_id, kind, bool(agreed)))


def snapshot(conn: psycopg.Connection, application_id: int) -> dict[str, bool]:
    return dict(conn.execute("SELECT kind, agreed FROM applicant_consents WHERE application_id=%s", (application_id,)).fetchall())


def consent_for_session(conn: psycopg.Connection, application_id: int, fallback: bool = True) -> bool:
    """세션 시작 때 interview_session.consent_api 로 복사할 값 = 기록된 국외 전송 동의. 기록이 없으면(동의 화면을 거치지 않은 옛 경로) fallback."""
    snap = snapshot(conn, application_id)
    return snap["overseas"] if "overseas" in snap else fallback
