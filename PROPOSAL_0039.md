# 마이그레이션 0039 제안서 — 공고 항목(발표일·코딩 언어·시간), 재가입 제한, 문제 내리기 사유 (아직 DB는 만들지 않았다)

루트 `CLAUDE.md` §2: DB 스키마 변경은 사람에게 먼저 묻는다. 승인(및 질문 답변) 뒤에만 `db_lab/sql/0039_*`(+ 내림), alembic 래퍼, 코드, 시험을 만든다. 출처: `SCREEN_GAP_6.1.md`(화면정의서 6.1 대조에서 DB 변경이 필요해 남은 3건, 계정주 11-14 '좋아').

## 1. 공고 항목 — 발표일·공고별 코딩 언어·코딩 시간 (ADM-020)
정의서: "작성·수정 양식(직무·경력·모집 인원·접수 마감·전형 마감·**발표일**), **코딩 테스트 언어(Python·Java, 기본 둘 다)·시간(분, 기본 90)**, … 지원자가 생긴 뒤에는 직무·분야·경력 **잠금(코딩 언어·시간도 잠금)**".

```sql
ALTER TABLE job_postings
  ADD COLUMN announce_at    timestamptz,                                   -- 결과 발표일(최종 발표 예정). 지원자 응시 완료 화면의 '발표 예정일'과 재가입 제한 기준
  ADD COLUMN coding_minutes smallint NOT NULL DEFAULT 90 CHECK (coding_minutes BETWEEN 10 AND 300),   -- 코딩 제한 시간(분). 지금은 설정 exam.coding_minutes 한 값
  ADD COLUMN coding_langs   text[]   NOT NULL DEFAULT '{python,java}' CHECK (coding_langs <@ ARRAY['python','java'] AND cardinality(coding_langs) >= 1);
-- 지원자가 생긴 뒤에는 coding_minutes·coding_langs 변경 거부(트리거, 기존 job_postings 잠금 규칙과 같은 방식): POSTING_CODING_LOCKED
```
- 코드: 응시 화면의 남은 시간·언어 선택, 샌드박스 허용 언어, 공고 작성 양식, 게시 전 검사가 이 칸을 읽는다. 설정 `exam.coding_minutes`는 **새 공고의 기본값**으로만 남는다.
- `announce_at` 은 선택 칸(비어 있으면 응시 완료 화면은 지금처럼 "담당관이 결정한 뒤 안내" 문구만).
- **공고 삭제**: DB 변경 없이 가능하다(초안 상태이고 지원 건이 없을 때만 허용, FK가 막는다). 게시된 공고는 삭제하지 않고 마감만(질문 4).

## 2. 재가입 제한 (CAN-002)
정의서: "탈퇴 뒤에는 **진행 중 공고의 최종 발표일까지** 재가입 제한".
- 탈퇴하면 계정 이메일을 지우므로(`withdrawn-<id>@withdrawn.invalid`) 같은 이메일을 알아볼 방법이 필요하다. 이메일 자체는 남기지 않고 **해시만** 남긴다.
```sql
CREATE TABLE withdrawn_emails (
  email_hash    text PRIMARY KEY,              -- sha256(소문자 이메일). 원문은 남기지 않는다
  blocked_until timestamptz NOT NULL,          -- 이 시각까지 같은 이메일로 재가입 불가
  withdrawn_at  timestamptz NOT NULL DEFAULT now()
);
```
- 가입(`signup`)이 이 표를 보고 `blocked_until` 이 지나지 않았으면 `REJOIN_BLOCKED` 로 거절한다. 시간이 지난 행은 가입 때 지운다.
- `blocked_until` = 탈퇴 시점에 그 사람이 진행 중이던 공고들의 `announce_at` 중 가장 늦은 값(없으면 제한 없음). → **§1의 `announce_at` 에 의존**한다.

## 3. 문제 내리기 사유 (ADM-035)
정의서: "내리기: 사유 입력 → retired. 시험에 쓰인 판본은 고칠 수 없고 내리기만 가능".
```sql
ALTER TABLE coding_problem
  ADD COLUMN retired_at    timestamptz,
  ADD COLUMN retired_by    text,
  ADD COLUMN retire_reason text,
  ADD CONSTRAINT coding_problem_retire_cols CHECK ((status = 'retired') = (retired_at IS NOT NULL AND btrim(coalesce(retire_reason, '')) <> '' AND btrim(coalesce(retired_by, '')) <> ''));
```
- 기존 `retired` 행이 있으면 채울 값이 없어 CHECK가 깨지므로 적용 전에 개수를 확인한다(지금 개발 DB는 확인 필요, 있으면 `retire_reason='(0039 이전 기록)'` 로 채움).
- 코드: 문제 은행 화면에 '내리기'(사유 필수) 버튼, `POST /coding-problems/{id}/{version}/retire`. 내린 문제는 이후 배정에서 빠진다(배정은 이미 `status='approved'` 만 고른다). **이미 배정된 응시에는 영향 없음.**

## 4. 계정주께 묻는 것
1. **탈퇴 정책**: 지금 코드는 *진행 중인 지원이 있으면 탈퇴를 거절*한다(철회 기준 OPEN-D4 미결). 정의서는 "탈퇴 뒤 진행 중 공고의 최종 발표일까지 재가입 제한"이라 **진행 중에도 탈퇴할 수 있다**는 뜻으로 읽힌다. ① 진행 중에도 탈퇴 허용(지원은 철회 처리, 재가입 제한 적용) / ② 지금처럼 거절하고 재가입 제한은 **진행 중 지원이 없어도 마지막 발표일까지**만 적용 / ③ 재가입 제한을 만들지 않음. 권장: ③(탈퇴가 진행 중에는 막혀 있어 제한이 필요 없음) — 그렇다면 §2는 빠진다.
2. **발표일**은 날짜만(`date`)이면 되나요, 시각까지(`timestamptz`, 제안)?
3. **코딩 시간 범위** 10~300분 제한과 기본 90분(현재 설정값)이 맞나요?
4. **공고 삭제**는 초안·지원자 없음일 때만 허용(제안)으로 충분한가요?
5. 문제 **내리기 사유**는 담당관 이메일(`retired_by`)과 함께 남기는 것으로 충분한가요? 내린 문제를 다시 올리는 기능은 만들지 않습니다(새 판본으로).

## 5. 작업 순서·예상
승인·답변 → 0039 SQL·내림·alembic → 시험 DB 왕복 → 공고 양식·응시 화면·샌드박스 언어·문제 은행 코드 → 시험·브라우저 → 개발 DB 적용(백업 **성공 확인 후**) → DB TRD 갱신. 약 3~4시간.
