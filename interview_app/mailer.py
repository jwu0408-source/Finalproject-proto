"""알림 메일 (E-12, DB 0038 mail_log). 응시 안내와 불합격·보류·불참 안내를 메일로 보낸다.

- 백엔드: `auto`(기본) = SMTP 값(MAIL_HOST·PORT·USER·PASSWORD·FROM)이 모두 있으면 smtp, 아니면 file / `file` = 발신함 폴더에 .eml 로만 저장하고 실제로는 나가지 않는다 / `smtp` = 표준 라이브러리 smtplib.
  SMTP 접속 정보(MAIL_HOST·MAIL_PORT·MAIL_USER·MAIL_PASSWORD·MAIL_FROM)는 환경변수(.env)에서만 읽고 코드·설정·로그·DB에 쓰지 않는다.
- 본문에는 점수·AI 의견·판정 근거를 넣지 않는다. 수신 주소는 candidate_pii.email 이고 mail_log 에는 가린 주소만 남긴다(본문·링크·토큰은 남기지 않음).
- 메일 실패는 상태·결정·응시 안내 발송 자체를 막지 않는다. 안내 기록(applicant_notice)은 **실제로 발송된 경우(sent)에만** 쌓는다(발신함 저장은 발송이 아니다).
- 값(백엔드·폴더·시간 제한·회사 이름)은 settings mail 한 곳. 보관 일수 같은 정책 값은 hiring_policy 에서 읽는다.
"""
from __future__ import annotations

import os
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

import psycopg

from interview_app.config import Settings

ROOT = Path(__file__).resolve().parents[1]


class MailError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def mask(addr: str) -> str:
    """수신 주소를 앞 글자만 남기고 가린다(d***@example.com)."""
    local, _, dom = (addr or "").partition("@")
    return f"{local[:1]}***@{dom}" if dom else "***"


class Mailer:
    def __init__(self, settings: Settings, backend: str | None = None):
        self.S = settings
        b = backend or settings.get("mail.backend")
        if b == "auto":                                                    # SMTP 접속 값이 모두 채워져 있으면 실제 발송, 하나라도 비면 발신함 파일에만 저장
            b = "smtp" if all(os.environ.get(k) for k in ("MAIL_HOST", "MAIL_PORT", "MAIL_USER", "MAIL_PASSWORD", "MAIL_FROM")) else "file"
        self.backend = b

    def send(self, to: str, subject: str, body: str) -> str:
        """보낸 결과 상태를 돌려준다: 'sent'(SMTP로 나감) | 'outbox'(파일 발신함에만 저장). 실패하면 MailError(코드만, 오류 본문·비밀번호는 싣지 않는다)."""
        msg = EmailMessage()
        msg["To"], msg["Subject"] = to, subject
        msg.set_content(body)
        if self.backend == "file":
            msg["From"] = "no-reply@localhost"
            d = ROOT / self.S.get("mail.outbox_dir")
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{datetime.now():%Y%m%d_%H%M%S_%f}.eml").write_bytes(bytes(msg))
            return "outbox"
        if self.backend != "smtp":
            raise MailError("MAIL_BACKEND")
        host, port, user, pw, sender = (os.environ.get(k) for k in ("MAIL_HOST", "MAIL_PORT", "MAIL_USER", "MAIL_PASSWORD", "MAIL_FROM"))
        if not host or not port or not sender:
            raise MailError("MAIL_NOT_CONFIGURED")
        msg["From"] = sender
        try:
            t = self.S.get("mail.smtp_timeout_s")
            if int(port) == 465:
                srv = smtplib.SMTP_SSL(host, int(port), timeout=t, context=ssl.create_default_context())
            else:
                srv = smtplib.SMTP(host, int(port), timeout=t)
            with srv:
                if int(port) != 465:
                    srv.starttls(context=ssl.create_default_context())
                if user and pw:
                    srv.login(user, pw)
                srv.send_message(msg)
        except smtplib.SMTPAuthenticationError:
            raise MailError("SMTP_AUTH") from None
        except (smtplib.SMTPException, OSError, ValueError) as e:
            raise MailError(f"SMTP_{type(e).__name__}"[:60]) from None
        return "sent"


# ───────── 본문(점수·AI 근거 없음) ─────────
def compose_invite(company: str, name: str, link: str, until: str, tries: int) -> tuple[str, str]:
    return (f"[{company}] 2차 응시 안내",
            f"{name}님, 안녕하세요. {company} 채용팀입니다.\n\n1차 서류 전형을 통과하셨습니다. 아래 1회용 링크로 코딩 테스트와 AI 화상면접을 한 번에 이어서 응시해 주세요.\n\n"
            f"응시 링크: {link}\n응시 가능 기한: {until}\n\n"
            f"- 링크는 본인만 사용하며 한 번만 쓸 수 있습니다. 다른 사람에게 전달하지 마세요.\n- 크롬 브라우저와 카메라·마이크가 필요합니다. 장치 점검은 화상 면접 직전에 최대 {tries}회 할 수 있습니다.\n"
            f"- 응시 도중 문제가 생기면 응시 화면의 '문의하기'로 알려 주세요.\n\n감사합니다.\n{company} 채용팀")


def compose_notice(kind: str, company: str, name: str, retain_days: int) -> tuple[str, str]:
    head = f"{name}님, 안녕하세요. {company} 채용팀입니다.\n\n"
    tail = f"\n\n지원 기록은 {retain_days}일 뒤 파기됩니다. 문의가 있으면 채용팀으로 연락해 주세요.\n\n감사합니다.\n{company} 채용팀"
    if kind == "reject":
        return f"[{company}] 전형 결과 안내", head + "지원해 주셔서 감사합니다. 심사 결과 이번 전형에서는 함께하지 못하게 되었습니다." + tail
    if kind == "hold":
        return f"[{company}] 전형 진행 안내", head + "지원하신 전형은 현재 심사 중입니다. 결과가 정해지는 대로 다시 안내드리겠습니다." + tail
    if kind == "no_show":
        return f"[{company}] 응시 기한 종료 안내", head + "정해진 응시 기한 안에 응시하지 않으셔서 이번 전형은 종료되었습니다." + tail
    raise ValueError(kind)


def _recipient(conn: psycopg.Connection, application_id: int) -> tuple[str | None, str]:
    row = conn.execute("""SELECT p.email, p.name FROM applications a JOIN candidate_pii p USING (candidate_id) WHERE a.application_id=%s""", (application_id,)).fetchone()
    return (row[0], row[1]) if row else (None, "")


def send_logged(conn: psycopg.Connection, mailer: Mailer, application_id: int, kind: str, sent_by: str, build) -> dict:
    """수신자를 찾아 `build(name)` 으로 만든 (제목, 본문)을 보내고 mail_log 에 한 줄 남긴다. 결과: {"status": sent|outbox|failed, "error": 코드|None}. 예외로 끝나지 않는다."""
    to, name = _recipient(conn, application_id)
    status, err = "failed", None
    if not to:
        err = "NO_EMAIL"
    else:
        try:
            subject, body = build(name)
            status = mailer.send(to, subject, body)
        except MailError as e:
            err = e.code
        except Exception as e:                                                       # noqa: BLE001  메일 때문에 담당관 동작이 깨지지 않게
            err = f"MAIL_{type(e).__name__}"[:60]
    with conn.transaction():
        conn.execute("INSERT INTO mail_log (application_id, kind, status, backend, to_masked, error, sent_by) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                     (application_id, kind, status, mailer.backend, mask(to or ""), err, sent_by))
    return {"status": status, "error": err}
