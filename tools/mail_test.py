r"""메일 설정 점검: 시험 메일 한 통을 보낸다(.env 의 MAIL_* 가 모두 채워졌으면 실제 발송, 아니면 outbox 파일에만 저장).
  python tools/mail_test.py jwu0408@gmail.com
본문에는 점검 문구만 있다(점수·개인정보 없음). 오류는 코드만 출력하고 비밀번호·서버 응답은 출력하지 않는다.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from interview_app import mailer as MAIL  # noqa: E402
from interview_app.config import load_env, load_settings  # noqa: E402

load_env()
S = load_settings()
m = MAIL.Mailer(S)
to = sys.argv[1] if len(sys.argv) > 1 else ""
if "@" not in to:
    sys.exit("사용법: python tools/mail_test.py 받을주소@example.com")
print("백엔드:", m.backend)
try:
    st = m.send(to, f"[{S.get('mail.company_name')}] 메일 설정 점검", "이 메일은 채용 시스템의 메일 설정을 점검하려고 보낸 시험 메일입니다. 답장하지 않으셔도 됩니다.")
    print("결과:", "실제로 발송했습니다" if st == "sent" else "발신함 폴더에만 저장했습니다(실제 발송 아님: .env 의 MAIL_PASSWORD 등이 비어 있음)")
except MAIL.MailError as e:
    print("실패:", e.code)
    sys.exit(1)
