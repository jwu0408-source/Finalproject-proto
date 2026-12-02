"""문의하기 (CAN-009·013, DB 0034 inquiries). 지원자가 장치 점검 실패·시스템 오류·기타를 알리면 담당관이 목록에서 보고 회사가 따로 연락한다.

- 사람 판단 단계가 아니다. 문의는 상태·점수·판정에 아무 영향이 없고, 담당관 '처리 완료' 표시(answered_by·answered_at)만 남는다(D2: 승인 단계 없음).
- 길이 한도·건당 미처리 문의 상한은 settings inquiries 한 곳(스팸 방지).
"""
from __future__ import annotations

import psycopg

from interview_app.config import Settings

KINDS = ("device", "system", "other")


class InquiryError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(code)
        self.code, self.message = code, message


def create_inquiry(conn: psycopg.Connection, settings: Settings, application_id: int, kind: str, body: str) -> int:
    body = (body or "").strip()
    if kind not in KINDS:
        raise InquiryError("INQUIRY_KIND", "문의 종류가 맞지 않습니다")
    if not body:
        raise InquiryError("INQUIRY_EMPTY", "문의 내용을 입력해 주세요")
    mx = settings.get("inquiries.max_body_chars")
    if len(body) > mx:
        raise InquiryError("INQUIRY_TOO_LONG", f"문의 내용은 {mx}자 이내로 입력해 주세요")
    with conn.transaction():
        conn.execute("SELECT 1 FROM applications WHERE application_id=%s FOR UPDATE", (application_id,))      # 같은 건의 동시 문의가 상한을 넘지 않게 줄 세운다
        open_n = conn.execute("SELECT count(*) FROM inquiries WHERE application_id=%s AND answered_at IS NULL", (application_id,)).fetchone()[0]
        if open_n >= settings.get("inquiries.max_open_per_application"):
            raise InquiryError("INQUIRY_LIMIT", "처리 중인 문의가 많습니다. 담당자의 답변을 기다려 주세요")
        return conn.execute("INSERT INTO inquiries (application_id, kind, body) VALUES (%s,%s,%s) RETURNING inquiry_id", (application_id, kind, body)).fetchone()[0]


def list_inquiries(conn: psycopg.Connection, *, open_only: bool = True) -> list[dict]:
    """담당관 목록. 연락에 필요한 이름·이메일·연락처는 담당관만 본다(지원자 응답에는 내지 않는다)."""
    cur = conn.execute(f"""SELECT q.inquiry_id, q.application_id, a.posting_code, a.status, q.kind, q.body, q.created_at, q.answered_by, q.answered_at,
                                  p.name, p.email, p.phone
                           FROM inquiries q JOIN applications a USING (application_id) LEFT JOIN candidate_pii p USING (candidate_id)
                           {"WHERE q.answered_at IS NULL" if open_only else ""} ORDER BY q.created_at DESC, q.inquiry_id DESC""")
    cols = [d.name for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def mark_answered(conn: psycopg.Connection, inquiry_id: int, staff: str) -> bool:
    """'처리 완료' 표시. 이미 처리된 건은 그대로 둔다(False)."""
    with conn.transaction():
        return conn.execute("UPDATE inquiries SET answered_by=%s, answered_at=now() WHERE inquiry_id=%s AND answered_at IS NULL", (staff, inquiry_id)).rowcount == 1
