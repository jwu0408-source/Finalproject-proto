r"""담당관 계정 관리 (E-02, DB 0038). 사이트에 가입 화면은 없고 이 명령으로 만든다.
  python tools/staff_account.py add   --email hr01@회사.com --name 홍길동 [--password ...]     # 비밀번호를 주지 않으면 입력창이 뜬다(화면에 보이지 않음)
  python tools/staff_account.py passwd  --email hr01@회사.com [--password ...]
  python tools/staff_account.py disable --email hr01@회사.com        # 로그인 막기(기록은 그대로) · enable 로 다시 허용
  python tools/staff_account.py list
- 로그인 이메일은 …@….com 형태(설정 staff.allowed_domains 가 있으면 그 도메인만). 비밀번호는 8자 이상, 영문·숫자·특수문자 포함.
- 비밀번호를 명령줄 인자로 주면 셸 기록에 남으니, 운영에서는 입력창이나 환경변수 STAFF_PASSWORD 를 쓴다.
"""
import argparse
import getpass
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "db_lab")]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["add", "passwd", "disable", "enable", "list"])
    ap.add_argument("--email")
    ap.add_argument("--name")
    ap.add_argument("--password")
    ap.add_argument("--db", default=os.environ.get("DATABASE_URL") or "postgresql://postgres:1234@127.0.0.1:5432/postgres")
    a = ap.parse_args()
    from interview_app.config import load_settings
    from interview_app.db import connect
    from interview_app.web import staff_auth as SA
    S = load_settings()
    with connect(a.db) as c:
        if a.cmd == "list":
            for r in c.execute("SELECT login_email, display_name, active, last_login_at FROM staff_accounts ORDER BY staff_id").fetchall():
                print(f"{r[0]}\t{r[1]}\t{'활성' if r[2] else '비활성'}\t마지막 로그인 {r[3] or '-'}")
            return 0
        if not a.email:
            ap.error("--email 이 필요합니다")
        try:
            if a.cmd in ("add", "passwd"):
                pw = a.password or os.environ.get("STAFF_PASSWORD") or getpass.getpass("비밀번호: ")
                if a.cmd == "add":
                    if not a.name:
                        ap.error("add 에는 --name 이 필요합니다")
                    SA.create_account(c, S, email=a.email, password=pw, name=a.name)
                    print("만들었습니다:", a.email)
                else:
                    SA.set_password(c, S, email=a.email, password=pw)
                    print("비밀번호를 바꿨습니다(다른 기기 로그인은 끊깁니다):", a.email)
            else:
                SA.set_active(c, email=a.email, active=a.cmd == "enable")
                print(("다시 허용했습니다: " if a.cmd == "enable" else "로그인을 막았습니다: ") + a.email)
        except SA.StaffError as e:
            print("실패:", e.code, e.message)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
