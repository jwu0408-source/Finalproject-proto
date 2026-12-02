# 정돌 테크 AI 채용 면접 시스템 — 사용 설명서

정돌 테크(가상 회사)의 채용 흐름을 한 시스템으로 돌립니다.
**1차 서류 평가 → 코딩 테스트(3문항) → AI 화상 면접(10문항) → 종합 보고서 → 최종 합격 결정.**
AI는 참고 의견만 내고, 합격·불합격은 사람(채용 담당관)이 두 곳(1차 서류, 최종)에서 정합니다.

| 문서 | 내용 |
|---|---|
| **README.md** (이 문서) | 설치, 사이트 띄우기, 쓰는 법, 설정, 테스트, 문제 해결 |
| [docs/배포_가이드.md](docs/배포_가이드.md) | 직접 서버에 배포하는 방법, 운영 전환 체크리스트 |
| [docs/LangSmith_Studio_사용법.md](docs/LangSmith_Studio_사용법.md) | LangSmith 추적 보기, LangGraph Studio로 그래프 하나씩 돌려 보기 |
| `PRD …`, `TRD 기능/비기능 …`, `DB_ERD_스키마_0040.pdf`, `LangGraph 멀티 에이전트 구조 설명 ….pdf` | 요구사항·설계·DB·그래프 구조 문서 |
| `CLAUDE.md` | 바꾸면 안 되는 규칙(불변 규칙). 코드를 고치기 전에 읽는 문서 |
| `README_코딩화면디자인_옛.md` | 예전 README(코딩 화면 디자인 미리보기). 내용은 그대로 보관 |

---

## 1. 한눈에 보는 구성

```
[지원자 브라우저] ──► 지원자 사이트 (FastAPI, 8765) ─┐
[담당관 브라우저] ──► 관리자 사이트 (FastAPI, 8766) ─┼─► Pipeline ─► LangGraph 그래프 5개 ─► Postgres 17 (+pgvector, 체크포인트)
[연습 방문자]     ──► 연습 사이트 (FastAPI, 8767) ───┘        │
                                                              ├─► Anthropic API (외부 LLM, tier 0·3 내용만)
                                                              ├─► Ollama (온프레미스 LLM, tier 1·2 내용은 여기서만)
                                                              ├─► bge-m3 · 재정렬 · NLI (서버 안, CPU)
                                                              ├─► Whisper (음성 인식, 서버 안)
                                                              ├─► TTS 서버 (MeloTTS, 8768, 127.0.0.1만)
                                                              └─► Redis (보조 저장소·작업 큐)
```

- 사이트 3개는 같은 코드(`tools/serve.py`)를 다른 옵션으로 띄운 것입니다. 하나로 합쳐 띄울 수도 있습니다(`--site both`).
- LangGraph 그래프는 5개입니다: **S0**(1차 서류) · **S1**(코딩 3번 출제) · **S2**(화상 면접) · **S3**(지원자별 종합 평가) · **공고 그래프**(순위·최종 결정).
  사람이 판단하는 ⏸ 지점은 `S0.hr_screen`, `S3.hr_decide` 두 곳뿐입니다.
- 에이전트판(S1·S2를 LLM이 이끄는 판)은 **환경변수로만** 켭니다. 꺼져 있으면 규칙판입니다(§6).

### 사이트와 포트

| 사이트 | 포트 | 누가 쓰나 | 비고 |
|---|---|---|---|
| 지원자(채용) 사이트 | **8765** | 지원자 | 가입·지원·응시. 응시 링크는 메일의 1회용 링크 |
| 관리자 사이트 | **8766** | 채용 담당관 | 공고·결정·결과. 로그인 필요 |
| 연습 사이트 | **8767** | 누구나 | DB·모델 없이 뜬다. 저장하지 않는 연습용 |
| TTS 서버 | **8768** | 지원자 서버만(127.0.0.1) | 면접관 음성. 꺼져 있으면 브라우저 음성으로 대신 |
| Postgres | 5432 | 앱 | Docker 컨테이너 `interview` |
| Redis | 6379 | 앱 | Docker 컨테이너 `interview-redis` |
| LangGraph Studio | 2025 | 개발자 | 시험 전용(`tools/studio_up.py`) |

---

## 2. 필요한 것

| 항목 | 내용 |
|---|---|
| OS | Windows 10/11 (이 저장소 기준). Linux도 가능하지만 이 저장소에서 확인하지 않았습니다 |
| Python | **3.12** (앱 `.venv-app`), **3.10** (TTS 전용 `.venv-tts`, MeloTTS가 앱 패키지와 맞지 않아 분리) |
| Docker Desktop | Postgres 17 + pgvector, Redis |
| Ollama | 온프레미스 모델 `qwen3.5:4b`(질문·평가), `bge-m3`. 설정의 `onprem_model`이 기준 |
| 외부 API | Anthropic API 키(`.env`의 `ANTHROPIC_API_KEY`) |
| 디스크 | 모델 캐시(bge-m3, NLI, 재정렬, Whisper `cache/stt/…`)가 수 GB |
| 메일(선택) | SMTP 정보가 있으면 실제 발송, 없으면 `outbox/` 폴더에 파일로만 쌓임 |

현재 PC의 가상환경은 이미 만들어져 있습니다: `.venv-app`(앱), `.venv-tts`(TTS), `.venv`(예비).

---

## 3. 처음 설치 (새 PC에서)

> 이 PC에서는 이미 되어 있습니다. 새 PC에 옮길 때만 따라 하세요. 배포는 [docs/배포_가이드.md](docs/배포_가이드.md)를 보세요.

### 3-1. 파이썬 환경

```bat
py -3.12 -m venv .venv-app
.venv-app\Scripts\activate
pip install -r impl_pkg\env\requirements-dev.txt
```
`requirements-dev.txt`는 앱 패키지 + 테스트(pytest) + LangGraph Studio(`langgraph-cli[inmem]`)를 함께 설치합니다.
감정 분석 쪽은 TensorFlow 충돌 때문에 별도 환경 파일(`impl_pkg/env/requirements-affect.txt`)입니다.

### 3-2. DB와 Redis (Docker)

이 PC의 컨테이너 이름은 `interview`(Postgres 17 + pgvector, 포트 5432)와 `interview-redis`(포트 6379)입니다.
새로 만든다면 예시는 다음과 같습니다(값은 본인 환경에 맞게 바꾸세요).

```bat
docker run -d --name interview -e POSTGRES_PASSWORD=<비밀번호> -e TZ=Asia/Seoul -p 127.0.0.1:5432:5432 pgvector/pgvector:pg17
docker run -d --name interview-redis -p 127.0.0.1:6379:6379 redis:7-alpine
```
`db_lab\docker-compose.yml`(컨테이너 `jungdol-db`, DB `interview`)도 있습니다. 이 PC의 실제 DB는 컨테이너 `interview`의 `postgres` 데이터베이스입니다.

### 3-3. 환경 파일 `.env`

`impl_pkg\env\.env.example`을 프로젝트 루트에 `.env`로 복사하고 값을 채웁니다. **`.env`는 git에 넣지 않습니다.** 읽는 변수는 아래와 같습니다.

| 변수 | 용도 |
|---|---|
| `DATABASE_URL` | DB 접속(alembic·도구가 읽음) |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | 외부 LLM |
| `OLLAMA_HOST` | 온프레미스 LLM 주소 (기본 `http://localhost:11434`) |
| `REDIS_URL` | Redis 주소(없으면 `settings.yaml`의 `redis.url`) |
| `MAIL_HOST` `MAIL_PORT` `MAIL_USER` `MAIL_PASSWORD` `MAIL_FROM` | SMTP. **다섯 개가 모두 있어야** 실제 발송 |
| `TEST_MAIL_TO` | 시험 모드에서 메일을 보낼 본인 주소 |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | 구글 가입·로그인(둘 다 있어야 켜짐) |
| `STAFF_DEV_EMAIL`, `STAFF_DEV_PASSWORD` | **시험 모드 전용** 관리자 빠른 로그인 |
| `LANGSMITH_TRACING`, `LANGSMITH_ENDPOINT`, `LANGSMITH_PROJECT`, `LANGSMITH_API_KEY` | LangSmith. **기본은 `LANGSMITH_TRACING=false`** (자세히는 LangSmith 문서) |
| `AGENT_LEAD_S1`, `AGENT_LEAD_S2` | 에이전트판 켜기(`.env`가 아니라 **서버를 띄울 때 환경변수**로 줍니다, §6) |
| `HUGGING_FACE_TOKEN` | 모델을 처음 내려받을 때만 |

`.env`의 값은 로그·오류 메시지에 싣지 않도록 만들어져 있습니다. 이미 설정된 환경변수가 `.env`보다 **우선**합니다.

### 3-4. DB 만들기와 문서 넣기

```bat
cd db_lab
..\.venv-app\Scripts\alembic.exe upgrade head
cd ..
```
스키마는 마이그레이션 0001~**0040**입니다(`db_lab\migrations\versions`). 회사 문서(코퍼스)·이력서 적재는 `db_lab\README.md`의 `python -m load.load_docs …` 절차를 따릅니다
(`db_lab` 폴더에서 실행, 임베딩은 `--embed bge-m3`).

### 3-5. 담당관 계정

사이트에는 담당관 가입 화면이 없고 명령으로 만듭니다.

```bat
.venv-app\Scripts\python.exe tools\staff_account.py add --email hr01@회사.com --name 홍길동
.venv-app\Scripts\python.exe tools\staff_account.py list
```
비밀번호는 입력창에 치면 화면에 보이지 않습니다(8자 이상, 영문·숫자·특수문자).
`passwd`(변경) · `disable`/`enable`(로그인 막기/풀기)도 있습니다.

---

## 4. 사이트 띄우기

프로젝트 루트(`C:\big21\interview`)에서, **별도 창 4개**에 각각 실행합니다. (순서: DB·Redis·Ollama가 먼저 떠 있어야 합니다.)

```bat
:: 0) 먼저 확인: Docker의 interview, interview-redis가 Up 인지, Ollama가 켜져 있는지
docker ps

:: 1) 지원자 사이트
.venv-app\Scripts\python.exe tools\serve.py --site applicant --port 8765 --test-mode

:: 2) 관리자 사이트 (응시 링크가 지원자 사이트 주소로 만들어지도록 --applicant-url)
.venv-app\Scripts\python.exe tools\serve.py --site admin --port 8766 --applicant-url http://127.0.0.1:8765 --test-mode

:: 3) 연습 사이트 (DB·모델 없이 바로 뜸)
.venv-app\Scripts\python.exe tools\serve.py --site practice --port 8767

:: 4) 면접관 음성 서버 (선택, 별도 가상환경)
.venv-tts\Scripts\python.exe tools\tts_server.py --port 8768
```

접속 주소
- 지원자: <http://127.0.0.1:8765>  · 관리자: <http://127.0.0.1:8766> · 연습: <http://127.0.0.1:8767>

서버가 뜨는 데 시간이 걸립니다(bge-m3·재정렬·음성 인식 모델을 올리는 시간). 지원자 서버는 뜬 뒤 음성 인식 모델을 따로 미리 올려 둡니다.

옵션 요약 (`tools/serve.py`)

| 옵션 | 뜻 |
|---|---|
| `--site both\|applicant\|admin\|practice` | 어느 사이트를 띄울지. `both`는 한 서버에 지원자(`/`)+관리자(`/admin/`) |
| `--port`, `--host` | 포트·바인드 주소(기본 `127.0.0.1`: 이 PC에서만 접속) |
| `--db <url>` | DB 접속 주소. 없으면 환경변수 `DATABASE_URL`, 그것도 없으면 개발용 기본값 |
| `--applicant-url <url>` | (관리자) 메일에 넣을 응시 링크의 지원자 사이트 주소 |
| `--test-mode` | **시험용**: 코딩 모범 답안·화상 예시 답변 보기, 글로 답하기, 관리자 빠른 로그인을 엽니다. **운영에서는 끕니다** |
| `--no-models` | 임베딩·음성 인식 모델을 안 올림(빨리 뜨지만 검색은 대체 순위, 음성 면접 불가) |

끄기: 해당 창에서 `Ctrl+C`. 처리 작업(불참·보류 만료)은 Celery로 따로 돌립니다(§7).

---

## 5. 쓰는 법

### 지원자
1. 지원자 사이트에서 **가입**(이메일 또는 구글) → 로그인.
2. 공고를 고르고 **이력서 PDF를 올립니다.** 서버가 PDF를 읽어 양식을 채워 주고, 지원자가 확인·수정해서 **제출**합니다(접수 마감 전까지 수정 가능).
3. 담당관이 1차 합격을 확정하고 **응시 안내 메일**을 보내면, 메일의 **1회용 링크**로 들어옵니다.
4. 응시 안내 → **장치 점검·동의**(카메라·마이크, 최대 3회) → **코딩 테스트 3문항**(3번은 지원자 이력서 기반 맞춤 문제, 준비 시간 동안 대기 화면) → **AI 화상 면접 10문항**(질문을 듣고 생각 시간 뒤 말로 답변, 인식된 글을 확인·수정).
5. 지원자 화면에는 점수·판정·AI 근거·코딩 등급이 **나오지 않습니다.**

### 채용 담당관 (관리자 사이트)
왼쪽 메뉴 순서가 업무 순서입니다.

| 메뉴 | 하는 일 |
|---|---|
| 채용 공고 | 공고 만들기·수정(상태 draft→open), 게시 전 검사, 접수 마감·응시 기간 연장 |
| 지원자 현황 | 지원자별 단계·AI 결론·코딩·면접 상태. **응시 안내 발송**, **종합 평가 실행**, 이력서 열람 |
| 1차 서류 결정 | **1차 평가 시작** → AI 근거(요건별 판정·원문 인용) 확인 → 합격/불합격/보류 선택 + **사유(필수)** → 결정 확인. 합격 확정 뒤 "응시 안내 보내기" |
| 코딩 결과 | 3문항 결과·리뷰·3번 출제 경로 |
| AI 면접 설정 | 면접 설정값을 읽기 전용으로 표시 |
| AI 면접 결과 | 문항별 질문·답변, 화상 기술 점수, AI 결론(참고), **종합 평가 실행** |
| 최종 합격 결정 | 순위·예비 명단 확인 후 합격/불합격/보류 + 사유 → 결과 확정 |
| 문제 은행 · 문의 · 안내 메일 | 코딩 문제 관리, 지원자 문의 답변, 불합격·보류·불참 안내 메일 발송 |

사용 팁
- 오래 걸리는 평가를 시작한 뒤 다른 공고·메뉴에 갔다 와도 버튼이 **"평가 중…"**으로 유지됩니다(브라우저를 새로고침하면 사라지지만 서버는 계속 돕니다).
- 결정 **사유와 합격/불합격/보류 선택은 자동 저장**됩니다(이 브라우저에만). "사유 비우기"로 한 번에 지웁니다.
- 결정은 "결정 확인"을 눌러야 확정되고, 확정은 **되돌릴 수 없습니다.**
- 종합 점수는 없습니다. 코딩 3번 환산 점수와 화상 기술 점수를 따로 봅니다. 표정 분석 값은 점수·순위에 쓰지 않고 참고로만 보입니다.

### 시험(테스트) 지원자 만들기
시험 모드의 지원자 현황 화면에 **시험 지원자** 카드가 있어, 가상 지원자를 만들고 응시 링크를 받을 수 있습니다.
`tools/live_flow.py`(전체 흐름 자동 실행), `tools/ui_check.py`(화면 캡처)도 있습니다.
**주의:** 실제 Anthropic 호출과 메일 발송이 일어날 수 있습니다(`TEST_MAIL_TO`).

---

## 6. 에이전트판 켜고 끄기

기본은 **규칙판**(코드가 흐름을 정함)입니다. 에이전트판은 S1(코딩 3번 출제)·S2(화상 면접)의 **안쪽 흐름만** LLM이 정합니다. 바깥 순서·사람 판단·상태 변경·보안 규칙은 그대로입니다.

서버를 띄우는 창에서 환경변수를 주고 시작합니다(읽는 곳은 **프로세스 환경변수**뿐, `.env`가 아님).

```bat
set AGENT_LEAD_S1=1
set AGENT_LEAD_S2=1
.venv-app\Scripts\python.exe tools\serve.py --site applicant --port 8765 --test-mode
```
PowerShell이라면 `$env:AGENT_LEAD_S1="1"; $env:AGENT_LEAD_S2="1"`.
끄려면 변수 없이 서버를 다시 띄웁니다. 값은 `1`·`true`·`on`·`yes`가 켜짐입니다.

어느 판으로 돌았는지 확인
- S1: `coding_result.s1_trace` 안에 `agent` 항목이 있으면 에이전트판
- S2: `interview_llm_call.purpose`에 `agent:interviewer`가 있으면 에이전트판
- 그래프 버전 이름: 규칙판 S1 `s1-1`·S2 `1109r`, 에이전트판 S1 `s1-1-agent1`·S2 `1109r-agent1` (설정 `graph_version`)

비용·호출 상한은 `config/settings.yaml`의 `agent` 절(`llm_total`, `llm_per_question`, `seconds_per_question` 등)에서 코드 카운터로 막습니다.

---

## 7. 정기 작업 (불참·보류 만료)

하루 한 번(기본 새벽 3시, `jobs.daily_hour`) 불참 처리와 보류 만료(자동 불합격)를 돌립니다. Redis가 필요합니다.

```bat
:: 별도 창 2개 (Windows는 solo 풀)
.venv-app\Scripts\celery.exe -A interview_app.tasks worker --pool=solo -l info
.venv-app\Scripts\celery.exe -A interview_app.tasks beat -l info

:: 지금 한 번만 돌리기
.venv-app\Scripts\python.exe tools\run_jobs.py
```
안내 메일(불합격·보류·불참)은 자동 발송하지 않고 담당관이 "안내 메일" 탭에서 보냅니다.

---

## 8. 설정 위치

| 바꾸고 싶은 것 | 어디서 |
|---|---|
| 문항 수·시간·모델·상한 등 모든 숫자 | `config/settings.yaml` 한 곳 (코드에 숫자를 박지 않는 규칙) |
| 합격 기준(gate)·보류 일수·코딩 등급별 기준 | **DB**(`hiring_policy`, `gate_coding_by_grade`). 임의로 바꾸지 않습니다 |
| 비밀 값(API 키·비밀번호) | `.env` (git 제외) |
| 담당관 허용 도메인 | `settings.yaml`의 `staff.allowed_domains` (비어 있으면 …@….com 전체) |
| 구글 로그인 리디렉션 주소 | `settings.yaml`의 `google_auth.redirect_uri` (구글 콘솔 값과 글자까지 같아야 함) |
| 메일 방식 | `settings.yaml`의 `mail.backend` (`auto`: SMTP 정보가 모두 있으면 발송, 아니면 `outbox/`에 저장) |

기준값(40·70, CE 0.4, NLI 0.3·0.6, gate)은 코드에 넣지 않고 설정·DB에서 읽습니다. DB 스키마·기준값·다른 단계의 프롬프트를 바꾸기 전에는 먼저 협의하세요(`CLAUDE.md` §2).

---

## 9. 테스트

```bat
.venv-app\Scripts\python.exe -m pytest -q
```
- DB가 필요한 테스트는 **별도 테스트 DB**를 가리키는 환경변수가 있어야 돕니다: `S0_TEST_URL`(대부분), `CHECKPOINT_TEST_URL`(체크포인트), `TEST_DATABASE_URL`(db_lab: **`postgresql+psycopg://…` 형식**이고 **`db_lab` 폴더 안에서** `python -m pytest tests`로 실행. 그렇지 않으면 `psycopg2`·`load` 모듈 오류가 납니다).
  **그 DB의 `public` 스키마를 지우고 다시 만듭니다. 운영·개발 DB(`postgres`)를 절대 가리키지 마세요.**
  Docker 컨테이너에 `interview_test`, `interview_s0_test`, `interview_ckpt_test`, `interview_dblab_test` 데이터베이스가 만들어져 있습니다.
  환경변수가 없으면 해당 테스트는 건너뜁니다.
- 면접 흐름 검사 `run_lab3.py check`, 외부 전송 누출 검사 `tools/leak_check.py`, 가짜 LLM 서버 `tools/fake_llm_server.py`는 `CLAUDE.md` §3에 적힌 추가 검증 명령입니다.

---

## 10. 폴더 안내

| 경로 | 내용 |
|---|---|
| `interview_app/` | 앱 코드. `s0`·`s1`·`s2`·`s3`(단계별 그래프), `web`(사이트 3개와 화면 `static/`), `llm`(라우터: tier별 외부/온프레미스 강제), `search.py`, `runtime.py`, `pipeline.py` |
| `config/settings.yaml` | 모든 설정 숫자 |
| `db_lab/` | DB 마이그레이션(`sql`, `migrations`), 코퍼스 적재 도구, DB 테스트 |
| `corpus_v3/`, `db_lab/corpus/` | 회사 가상 문서(코퍼스) |
| `studio/`, `langgraph.json` | LangGraph Studio 진입점 |
| `tools/` | 서버 실행(`serve.py`), 담당관 계정, 작업 실행, 화면 점검, 문서 생성(`build_*.py`) 등 |
| `tests/` | 테스트(pytest) |
| `impl_pkg/` | 설계 명세(`spec/`)·환경 파일(`env/`) |
| `cache/` | 모델 캐시(음성 인식 등), 서버 로그. 용량이 큼 |
| `outbox/` | 메일 파일 발신함(SMTP 없을 때) |
| `backups/`, `baseline/` | 백업, 에이전트판 측정 기록 |

---

## 11. 문제가 생겼을 때

| 증상 | 확인 |
|---|---|
| 서버가 안 뜸 / DB 오류 | `docker ps`에서 `interview`가 Up인지. `--db` 주소·비밀번호 |
| 서버 시작이 매우 느림 | 정상입니다(모델 로딩). `--no-models`로 빨리 띄울 수는 있지만 음성 면접·검색 품질이 빠집니다 |
| 응시 링크 메일이 안 옴 | `.env`의 `MAIL_*` 다섯 개가 모두 있는지. 없으면 `outbox/` 폴더에 파일로만 쌓임. 관리자 화면이 링크를 한 번 보여 줍니다 |
| 면접관 목소리가 브라우저 음성으로 나옴 | TTS 서버(8768)가 꺼져 있음. `.venv-tts`로 `tools/tts_server.py` 실행 |
| 음성 답변이 인식되지 않음 | `cache/stt/whisper-large-v3-turbo-ct2` 폴더가 있는지, 마이크 권한. 안 되면 글로 답하기가 열립니다 |
| 관리자 로그인이 안 됨 | 담당관 계정이 있는지 `tools/staff_account.py list`. 5회 실패하면 10분 잠깐 막힘 |
| 구글 로그인 오류 | 구글 콘솔의 리디렉션 URI와 `google_auth.redirect_uri`가 글자까지 같은지 |
| 3번 문제 준비가 오래 걸림 | 에이전트판에서는 상한 480초(`wait_cap_s`)에 닿으면 규칙판 경로로 대신합니다 |
| 평가가 "실패"로 표시 | 지원자 현황·AI 면접 결과의 "확정 아님"/실패 표시. 같은 버튼으로 다시 실행 |

로그: `cache/applicant_server.log`, `cache/admin_server.log`(그 방식으로 띄웠을 때).
