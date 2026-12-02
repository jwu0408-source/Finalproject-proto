# 상태 (2026-11-13 12:10) — 이 제안서는 3판으로 대체됨

- **0034 구현·적용됨**: `db_lab/sql/0034_applicant_accounts.sql`(+`0034_down.sql`, alembic 0034). 개발 DB에 적용(적용 직전 `pg_dump` 백업 `backup/postgres_before_0034_*.dump`). 제안서 대비 변경: 지원서 수정은 `1차 평가 시작 전`까지만, 자식 표(`resumes`·`resume_*`)는 `SET LOCAL interview.actor='applicant'` 경로만 마감·평가 시작 검사를 받음(시스템 적재·요약은 영향 없음), 동의는 세션 스냅샷 칸만 동작 판단에 읽음.
- **0035는 α안으로 바뀜**: `exam_until`·`exam_window_log.old_until` 대신 **`close_at`을 기간 끝**으로 쓰고 **`exam_from`**만 새로 둔다. `exam_from`이 있는 공고는 기한 = min(close_at, 재량 마감)(7일 미사용), 없으면 지금 규칙. 마지막 시작 시각·시작 가능 여부는 지원 건별 함수(`exam_last_start_at`, `exam_start_state`). 연장은 `close_at`만(`extend_close_at()`), `exam_window_log`(old_close_at·new_close_at). `db_lab/sql/0035_exam_window.sql`(+down, alembic 0035) — **시험 DB 통과, 개발 DB 미적용**.
- 결정 기록: `impl_pkg/spec/90_open_items.md` OPEN-G1~G3 (TRD의 '발송 + 7일' 문구 수정 필요 표시 포함).
- 아래 본문은 개정 2판(β안 포함)이며 역사 기록으로 남긴다.

# 마이그레이션 0034·0035 제안서 (개정 2판, 2026-11-13) — 아직 아무것도 적용하지 않았다

루트 `CLAUDE.md` §2에 따라 DB 스키마·마이그레이션 변경은 승인 뒤에만 한다. 이 문서는 **사용자 결정(11-13)을 반영해 고친 제안**이다. 승인·수정 후에만 `db_lab/sql/0034_*`·`0035_*`(+ 내림 SQL)와 `migrations/versions/0034_*`·`0035_*`를 만든다(0033 형식: 내림은 데이터가 있으면 `RAISE EXCEPTION`, 시험 `up → down → up`).

## 1. 반영한 결정

| 항목 | 결정 | 이 제안서에서의 처리 |
|---|---|---|
| D1 진행 중 지원 정책 | **A: 같은 공고만 막기** (확인 답변 11-13) | 새 정책·새 칸 없음. 계정이 후보를 한 사람으로 묶으면 기존 `UNIQUE(candidate_id, posting_code)`가 같은 공고 중복을 막는다. 다른 공고 동시 지원은 허용 |
| D2 '면접 결과 확인함' 표 | 만들지 않음. 면접 결과 확인은 S3로 가는 문이 아님(사람이 멈추는 곳은 `hr_screen`·`hr_decide` 두 곳뿐) | 제안서에서 뺌. 화면에도 확인 버튼·기록 없음(1단계 그대로) |
| D3 응시 도중 끊긴 채 기간이 끝난 경우 | 문의하기 또는 회사 연락 → **회사에서 처리**. 담당관 개입 지점(승인 단계)은 새로 만들지 않음. **기간이 끝나면 상태는 불참(`no_show`) 그대로 두고**, 끊긴 원인이 서버 오류로 기록돼 있으면 담당관 화면에 **'시스템 장애로 중단' 표시만** 남김 | 아래 §3.3 |
| 분리 | **0034 = 지원자 계정·지원서(E-01)**, **0035 = 응시 기간·마지막 시작 시각** | §2, §3 |
| 예상 소요 시간 | **150분**, `hiring_policy` 설정값. 코딩 시험 시간이 아직 확인 필요라 **잠정값으로 표시** | §3.2 |
| OPEN-C2 보충 질문 저장 칸 | 0032~0035 어디에도 없으면 0035에 같이 | **이미 0033에 있다 → 0035에 넣지 않음** (§4 근거) |

## 2. 0034 — 지원자 계정·지원서 (E-01)

```sql
-- 지원자 계정 (CAN-002~004). 비밀번호는 scrypt 해시만(표준 라이브러리), 평문 저장 없음.
CREATE TABLE applicant_accounts (
  account_id bigserial PRIMARY KEY,
  email text NOT NULL, password_hash text NOT NULL,
  name text NOT NULL, phone text NOT NULL,
  candidate_id bigint UNIQUE REFERENCES candidates(candidate_id),   -- 첫 지원 때 연결, 이후 같은 후보를 재사용 → UNIQUE(candidate_id, posting_code)가 같은 공고 중복을 막음(D1-A)
  created_at timestamptz NOT NULL DEFAULT now(),
  withdrawn_at timestamptz,
  rejoin_blocked_until timestamptz);                                -- 탈퇴 뒤 재가입 제한. 값 규칙은 OPEN-D4(철회 기준)로 정해질 때까지 NULL
CREATE UNIQUE INDEX applicant_accounts_email_uq ON applicant_accounts (lower(email));
CREATE TABLE applicant_sessions (token_hash text PRIMARY KEY,         -- 토큰은 해시만. 쿠키 HttpOnly·SameSite=Lax
  account_id bigint NOT NULL REFERENCES applicant_accounts,
  created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL);

-- 지원서 수정 (CAN-005): 접수 마감(apply_until) 전까지만
ALTER TABLE resumes ADD COLUMN updated_at timestamptz;
-- + 트리거: 공고 apply_until 이후 resumes·resume_* 의 변경을 RESUME_EDIT_CLOSED 로 거부(마감 시점 저장본이 제출본)
```
**함께 넣는 것(배치 확인 요청 — 이 둘은 지시에 명시가 없어 제가 0034에 묶었습니다. 0035로 옮기거나 빼라고 하시면 따르겠습니다):**
```sql
-- 문의하기 (D3: 지원자가 문의하기를 누르면 회사가 처리. 장치 점검 실패·응시 완료 화면)
CREATE TABLE inquiries (inquiry_id bigserial PRIMARY KEY, application_id bigint REFERENCES applications,
  kind text NOT NULL CHECK (kind IN ('device','system','other')), body text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), answered_by text, answered_at timestamptz);
-- 동의 기록 (장치 점검·동의 화면): 어떤 동의를 언제 했는지 (지금은 국외 전송만 interview_session.consent_api)
CREATE TABLE applicant_consents (application_id bigint REFERENCES applications,
  kind text NOT NULL CHECK (kind IN ('privacy','overseas','audio','ai_eval','face_match','affect')),
  agreed boolean NOT NULL, at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (application_id, kind));
```
- 구현 시 확인(코드): `Pipeline.apply`가 계정의 후보를 재사용하게 하는 방법(`candidate_pii` 갱신 포함), 기존 fixture·시험 영향. 로그인 뒤에만 '내 지원 현황'(추측 불가능한 세션 기반 조회)을 만든다.

## 3. 0035 — 응시 기간·마지막 시작 시각

### 3.1 공고 단위 응시 기간 (연장만 허용, 기록 남김)
```sql
ALTER TABLE job_postings
  ADD COLUMN exam_from  timestamptz,                                       -- 1차 합격 후 코딩·화상 면접을 볼 수 있는 기간
  ADD COLUMN exam_until timestamptz,
  ADD CONSTRAINT job_postings_exam_window CHECK ((exam_from IS NULL AND exam_until IS NULL) OR exam_from < exam_until);
CREATE TABLE exam_window_log (log_id bigserial PRIMARY KEY, posting_code text NOT NULL REFERENCES job_postings,
  old_until timestamptz NOT NULL, new_until timestamptz NOT NULL CHECK (new_until > old_until),   -- 연장만
  changed_by text NOT NULL, reason text NOT NULL, at timestamptz NOT NULL DEFAULT now());
-- + 트리거: 기간 설정 뒤 exam_from 변경·exam_until 단축 거부(EXAM_WINDOW_EXTEND_ONLY), 연장하면 exam_window_log 행 필수, log 표 append-only
```
- 기존 `invite_days`(7일)는 **응시 기간이 없을 때만** 쓰는 기본값으로 남는다: `invite_expiry()`를 `exam_until`이 있으면 `least(exam_until, closed_at)`, 없으면 지금 정의(`least(expires_at, closed_at)`)로 바꾼다.
- 링크 규칙(코드·시험): 기간 시작 전 접속 → "응시 기간 아님 + 시작 시각" 안내, **링크는 사용 처리(used_at)하지 않음**. 끝난 뒤 접속 → `INVITE_EXPIRED`. **마지막 시작 시각 = `exam_until` − `expected_minutes`**, 그 뒤 접속은 막고 이유 표시.
- 스케줄러: 기간 끝이 지나면 `wait_access`·`wait_staff`에 멈춘 thread를 재개해 노드가 `no_show`로 바꾼다(지금 A안 그대로, 새 뷰 `v_exam_window_due`: `exam_until <= now()`이고 상태가 `invite_sent·coding·interview`인 건. `no_show` 전이 허용 여부는 `status_transitions`로 확인).

### 3.2 예상 소요 시간 — `hiring_policy` 설정값, 잠정 표시
```sql
ALTER TABLE hiring_policy
  ADD COLUMN expected_minutes smallint NOT NULL DEFAULT 150 CHECK (expected_minutes > 0),   -- 마지막 시작 시각 계산용 예상 소요(코딩 + 화상)
  ADD COLUMN expected_minutes_note text NOT NULL DEFAULT '잠정값: 코딩 시험 시간 확인 필요';
UPDATE hiring_policy SET expected_minutes = 150 WHERE id = 1;       -- 기본값이 이미 150이라 값 변경 없음(기존 행 채움 확인용)
```
- 값은 코드·화면에 적지 않고 `GET /api/policy`가 DB에서 읽어 내려준다. 관리자 화면(공고 응시 기간 입력·면접 설정)에 `expected_minutes_note`를 그대로 '잠정'으로 표시한다. 코딩 시험 시간이 확정되면 이 행 값과 note만 바꾼다.

### 3.3 D3 — 응시 도중 끊긴 채 기간이 끝난 경우 (결정 반영)
- 기간이 끝나면 **상태는 불참(`no_show`) 그대로**(담당관 승인 단계·새 상태 없음). 이후 문의하기/회사 연락으로 오면 회사가 밖에서 처리한다(재응시 허용은 시스템 기능이 아님).
- **'시스템 장애로 중단' 표시(담당관 화면 읽기 전용):** 끊긴 원인이 서버 오류로 기록된 경우에만 붙인다.
  - 화상 면접: **기존 칸을 쓴다** — `interview_session.status = 'error'`(CHECK에 이미 있으나 코드가 지금 한 번도 쓰지 않음). 웹/면접 API가 처리 중 서버 예외를 만나면 그 세션을 `error`로 기록하도록 **코드만** 고친다(스키마 변경 없음). `interview_llm_call.fail_reason`도 참고로 함께 보인다.
  - 코딩: 코딩 세션에는 상태·오류 칸이 없다. **(선택, 결정 필요)** `ALTER TABLE coding_session ADD COLUMN error_at timestamptz, ADD COLUMN error_note text;` 를 0035에 넣으면 코딩 중 서버 오류도 같은 방식으로 표시할 수 있다. 넣지 않으면 코딩 중 끊김은 '시스템 장애' 표시 없이 불참만 보인다.
- 표시 위치: 지원자 현황·AI 면접 결과 목록의 상태 옆 `시스템 장애로 중단` 배지(상태 전이·점수·순위에 영향 없음). 공정성 문제를 사람이 볼 수 있게 하는 용도다.

### 3.4 공고 출처 `source` (4단계 `create_posting`) — 배치 확인 요청
```sql
ALTER TABLE job_postings ADD COLUMN source text NOT NULL DEFAULT 'manual' CHECK (source IN ('manual','doc_agent'));
```
공고 칸이라 0035에 묶었습니다(지시에 명시된 배치 없음). 0034로 옮기라고 하시면 따릅니다.

### 0035 시험(승인 뒤 구현)
기간 전 접속 거부(링크 미사용 유지), 기간 중 정상 응시, 마지막 시작 시각 이후 거부, 기간 끝 `no_show` 전환(스케줄러 재개), 연장 기록·단축/시작 변경 거부, `expected_minutes` 값이 바뀌면 마지막 시작 시각도 바뀜, `interview_session.status='error'`일 때 '시스템 장애로 중단' 표시 조회.

## 4. OPEN-C2 — 보충 질문 저장 칸은 이미 있다 (0035에 넣지 않음)
`db_lab/sql/0033_supp_provisional.sql`(+ `0033_down.sql`, `migrations/versions/0033_supp_provisional.py`)이 0033에서 넣었고, **개발 DB(`alembic_version = 0033`)에서 확인했다**:
- `interview_turn.kind` CHECK에 `'supp'` 포함, `interview_turn.supp_of` 칸, CHECK `(kind = 'supp') = (supp_of IS NOT NULL)`, 깊이 CHECK에 supp(0·1·2).
- `interview_result.provisional boolean`, `provisional_reason text`, CHECK `provisional OR provisional_reason IS NULL`.
- `impl_pkg/spec/90_open_items.md` OPEN-C2에 "결정됨(11-12): DB 0033"으로 기록, S3 `checks.py`가 `provisional`이면 보류. 0032는 handoff이고 0034·0035는 이 제안서의 내용이다.
그래서 0035에는 보충 질문 칸을 **넣지 않는다**(중복 정의가 되어 마이그레이션이 실패한다).

## 5. 넣지 않는 것 (별도 결정·승인 필요)
본인 확인(얼굴 대조) 결과 저장(사진 저장 금지, 모델·기준 미정) · 부서 요청·확인 공고 워크플로(E-03 확정 전) · 공고별 면접 설정 표(스펙이 읽기 전용) · 알림 채널·본문(메일·SMS 연동 없음) · 담당관 계정·2단계 인증(OPEN-E8) · 간편 가입 · 면접 결과 '확인함' 표(D2로 제외).

## 6. 승인 요청 (아래만 확인해 주세요)
1. **0034에 문의(`inquiries`)·동의 기록(`applicant_consents`)을 함께 넣는 배치**가 맞는지(아니면 0035 또는 제외).
2. **`job_postings.source`를 0035에 두는 배치**가 맞는지.
3. **코딩 중 서버 오류 표시용 `coding_session.error_at`·`error_note`(§3.3 선택 항목)** 를 넣을지.
4. `hiring_policy.expected_minutes`(150)와 `expected_minutes_note`(잠정 표시) **칸 이름·기본값**이 맞는지.
5. 위 4개 외에 이대로 승인하시면 0034 → 0035 순서로 SQL·내림·alembic·시험을 만들어 **적용 전에 한 번 더 파일을 보여 드립니다.**
