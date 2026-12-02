# 마이그레이션 0038 제안서 — 담당관 로그인(E-02)과 메일 발송(E-12) (아직 DB는 만들지 않았다)

루트 `CLAUDE.md` §2: DB 스키마 변경은 사람에게 먼저 묻는다. 승인 뒤에만 `db_lab/sql/0038_*`(+ 내림), alembic 래퍼, 시험을 만든다. 계정주 결정 11-14를 전제로 한다.

## 1. 받은 결정 (11-14)
- **얼굴 대조(본인 확인)는 구현하지 않는다.** → `device_check.detail.identity` 는 계속 `null`(통과로 봄), 장치 점검·동의 화면에서 본인 확인 안내·선택 동의를 뺐다. (FR-05 anti-spoofing·IF-04는 이번 범위 밖으로 기록.)
- **담당관 로그인**: 회사 내부 아이디·비밀번호. **로그인 이메일이 `…@….com` 형태면 로그인할 수 있다.**
- **알림은 메일로 발송한다.**

## 2. 담당관 로그인

### 가정(틀리면 고쳐 주세요)
| # | 내용 |
|---|---|
| 1 | 로그인 ID = 이메일(`이름@회사도메인.com`). 형식 검사는 이메일 형태 + 도메인이 `.com` 으로 끝남. **허용 도메인 목록을 둘지(예: `jeongdol.com` 만)는 질문 1** |
| 2 | 비밀번호는 지원자 계정과 같은 scrypt 해시·같은 규칙(8자 이상, 영문·숫자·특수문자), 로그인 실패 5회/10분 잠금 |
| 3 | 세션 쿠키 `ad_session`(HttpOnly·SameSite=Lax), 토큰은 sha256 해시만 저장, 관리자 사이트 전용(지원자 쿠키와 분리) |
| 4 | 결정자 기록(`decided_by`·`sent_by`·`closed_by` 등 text 칸)에는 **로그인 이메일**이 들어간다(지금은 화면에서 입력한 이름). 시스템 자동 결정은 `system:*` 그대로 |
| 5 | 2단계 인증·부서원 가입 신청·승인은 이번에 만들지 않는다(회사 내부 계정이라는 결정). 역할은 `staff`(모든 담당관 화면) 하나 |
| 6 | 계정 만들기: 사이트에 가입 화면은 없고, **관리 명령(`tools/staff_account.py add|passwd|disable`)으로 만든다**(질문 2) |

### DB 변경 초안
```sql
CREATE TABLE staff_accounts (
  staff_id      bigserial PRIMARY KEY,
  login_email   text NOT NULL CHECK (login_email ~* '^[^@\s]+@[^@\s]+\.com$'),
  password_hash text NOT NULL,                             -- scrypt$..., 평문 저장 안 함
  display_name  text NOT NULL CHECK (btrim(display_name) <> ''),
  active        boolean NOT NULL DEFAULT true,             -- 퇴사 등: 비활성하면 로그인 불가(기록은 그대로)
  created_at    timestamptz NOT NULL DEFAULT now(),
  last_login_at timestamptz
);
CREATE UNIQUE INDEX staff_accounts_email_uq ON staff_accounts (lower(login_email));
CREATE TABLE staff_sessions (
  token_hash text PRIMARY KEY,
  staff_id   bigint NOT NULL REFERENCES staff_accounts ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL
);
```
- 내림(`0038_down.sql`)은 계정이 있으면 `DOWN_0038_HAS_DATA` 로 막는다. 새 상태 전이·결정 규칙 변경은 없다.
- 코드: 관리자 앱의 `staff()` 의존성(지금은 `X-Staff` 헤더에 이름만 있으면 통과)을 세션 쿠키 검사로 바꾼다. 로그인 화면 `#/login`(담당관), 로그아웃. **지원자 사이트와 쿠키·표가 분리**된다. 기존 `X-Staff` 방식은 설정 `staff.dev_header_login`(개발용, 기본 꺼짐)으로만 남긴다 — 시험 도구(`live_flow`·`ui_check`)는 로그인 경유로 고친다.

## 3. 메일 발송

### 무엇을 보내나(제안 — 질문 3)
| 메일 | 때 | 내용 | 기록 |
|---|---|---|---|
| 응시 안내 | 담당관이 응시 안내를 보낼 때 | 1회용 응시 링크, 응시 기간, 준비물 | `coding_invite`(발송자·시각) 기존 |
| 불합격·보류·불참 안내 | `v_notice_due`(3일 안) | 결과 안내 문구(점수·AI 근거 없음) | `applicant_notice`(kind·stage·sent_by·sent_at) 기존 |
| 합격 통보 | (E-12: 원래 범위 밖) | — | 질문 3 |

### 방식
- **SMTP**로 보낸다(`smtplib`, 설치 없음). 접속 정보(`MAIL_HOST·PORT·USER·PASSWORD·FROM`)는 `.env` 에서만 읽고 코드·로그·DB·설정 파일에 쓰지 않는다. 전송 라이브러리·서비스(Gmail·사내 SMTP 등)는 **질문 4**.
- 설정이 없으면 **파일 발신함**(`outbox/*.eml`)에 쌓기만 하고 실제로 나가지 않는다(개발 기본값). 켜기 전까지 어떤 메일도 외부로 나가지 않는다.
- 수신자 주소는 `candidate_pii.email`(개인정보). 본문에 점수·AI 의견·판정 근거를 넣지 않는다. 실패하면 상태·기록을 바꾸지 않고 재시도 대상으로 남긴다(`applicant_notice` 는 **발송 성공 뒤에만** 기록).
- **새 표는 필요 없다고 본다**(발송 이력은 위 기존 표가 담음). 다만 *실패·재시도 기록*(`mail_log`: 종류·지원 건·상태·오류·시각)이 필요하면 0038에 같이 넣을 수 있다 — **질문 5**.

## 4. 계정주께 묻는 것
1. **허용 도메인**: `.com` 으로 끝나는 모든 이메일을 허용하나요, 회사 도메인 목록(예: `jeongdol.com`)만 허용하나요? (제안: 목록을 설정값으로 두고 비어 있으면 `.com` 전체)
2. **담당관 계정은 누가 어떻게 만드나요?** 제안: 관리 명령으로 최고 담당자가 만든다(가입 화면 없음). 또는 로그인 화면에서 가입 신청 → 승인(원안 ADM-001)?
3. **어떤 메일을 보내나요?** 응시 안내 + 불합격·보류·불참 안내까지로 할까요, 합격 통보도 포함할까요? 본문 문구는 제가 초안을 쓰고 확인받겠습니다.
4. **어떤 SMTP를 쓰나요?** (서버 주소·포트·보내는 주소). 정해지기 전에는 파일 발신함만 동작합니다. 비밀번호는 `.env` 에 직접 넣어 주세요(저는 읽지 않습니다).
5. **실패·재시도 기록 표(`mail_log`)를 둘까요?** 제안: 둔다(메일은 실패가 흔하고 담당관이 재발송 대상을 봐야 함). 새 표 1개.

## 5. 작업 순서·예상
승인 → 0038 SQL·내림·alembic → 시험 DB 왕복 → 계정·세션 모듈과 관리 명령 → 관리자 앱 로그인·쿠키 검사 → 담당관 화면 로그인·로그아웃 → 시험·도구 수정 → 메일 모듈(파일 발신함 → SMTP) + 응시 안내·불합격 안내 연결 → 개발 DB 적용(백업 **성공 확인 후**). 약 4~5시간.
