# PROPOSAL 0040 — 구글 가입·로그인 (계정주 11-15 승인·구현됨)

- 적용: `db_lab/sql/0040_google_signup.sql` (+ `0040_down.sql`, alembic 0040). 개발 DB 적용 직전 `pg_dump` 백업 `backup/postgres_before_0040_20261115_024855.dump` (137MB, 목차 715개 확인 뒤 적용). 왕복(down→up) 시험 통과.
- 변경: ① `applicant_accounts.password_hash`·`phone` NULL 허용(빈 글 금지 CHECK는 그대로) ② 새 표 `applicant_social_identities(account_id, provider='google', provider_subject, created_at)` — PK (계정, 제공사), UNIQUE (제공사, 고유 ID).
- 제안서 대비 추가: **휴대폰도 NULL 허용**(구글 가입 직후 화면에서 받기 위해). 입력 전에는 지원 API가 403 PHONE_REQUIRED.
- 되돌리기: 구글 연결 행이나 비밀번호·휴대폰이 없는 계정이 있으면 `0040_down: …`으로 멈춘다.
- 동작: 인가 코드 + PKCE + state(쿠키 g_oauth, 10분) + nonce, id_token의 iss·aud·exp·nonce·email_verified 확인. 토큰·프로필 저장 없음. 같은 이메일의 비밀번호 계정은 자동으로 합치지 않고, 로그인한 뒤 '구글 연결'(mode=link)으로 묶는다. 탈퇴하면 연결 행을 지운다.
- 켜는 법: `.env`의 `GOOGLE_CLIENT_ID`·`GOOGLE_CLIENT_SECRET`을 직접 입력(둘 다 있어야 화면에 버튼이 나온다). 구글 콘솔의 승인된 리디렉션 URI = 설정 `google_auth.redirect_uri`(기본 `http://127.0.0.1:8765/api/auth/google/callback`).
