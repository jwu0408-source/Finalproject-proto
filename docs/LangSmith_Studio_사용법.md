# LangSmith · LangGraph Studio 사용법

두 도구는 **개발·점검용**입니다. 지원자·담당관이 쓰는 기능이 아니고, 운영 서버에서는 켜지 않는 것이 기본입니다.

| | LangSmith | LangGraph Studio |
|---|---|---|
| 무엇 | 실행 기록(추적, trace)을 클라우드에 모아 **지난 실행을 열어 보는** 도구 | 그래프를 **그림으로 보면서 직접 돌려 보는** 도구 |
| 언제 | "이 면접에서 어느 노드가 어떤 입력으로 무엇을 냈나, 얼마나 걸렸나" | "S2 그래프를 한 단계씩 돌려 보고 싶다" |
| 어디서 | <https://smith.langchain.com> | 브라우저(LangSmith 로그인) + 내 PC의 `langgraph dev` 서버 |
| 데이터가 어디로 | **내 PC → LangSmith 클라우드로 업로드** | 내 PC 안(Studio 화면은 클라우드 웹이 내 PC 서버에 접속) |

---

## ⚠ 먼저 읽을 것 — 데이터가 클라우드로 나갑니다

1. **계정주 결정(2026-11-16)**: LangSmith 전체 기록은 **시험판 한정 예외**로 허용했습니다. 조건: **가상 지원자·가상 회사(정돌 테크) 데이터만**, **서버를 띄울 때 환경변수로만** 켜기, `.env`·설정 파일에 켜 둔 채 남기지 않기, **운영 전환 전 반드시 끄기**.
2. **코드에 있는 "tier 1·2는 기록하지 않는다" 장치는 지금 실제 실행에 연결되어 있지 않습니다.**
   `interview_app/tracing.py`에 `allow_io`·`scrub`·`tags`(tier 1·2 입출력 숨기기, 링크 토큰·금지어 칸 지우기, `application_id`·`phase`·`q_index` 태그)가 만들어져 있고 단위 테스트(`tests/test_stage0.py`)는 통과하지만,
   **앱 코드의 어디에서도 이 함수들을 부르지 않습니다.** 그래서 추적을 켜면 LangGraph/LangChain이 **노드 입출력을 있는 그대로** 올립니다.
   - 온프레미스 모델이 다루는 tier 1·2 회사 기밀 본문, 이력서·답변, 응시 링크 토큰이 **그대로 LangSmith 클라우드에 올라갈 수 있습니다.**
   - 앱이 붙여 주는 `application_id` 태그도 지금은 없습니다(그래서 지원자별 필터는 아래 §3의 방법을 씁니다).
   - 따라서 **운영에서는 절대 켜지 마세요.** 운영에서 쓰려면 이 장치를 실행 경로에 연결하는 코드 작업(입출력 숨김·태그)이 먼저 필요합니다.
3. 가상 데이터라도 **본인 메일(`TEST_MAIL_TO`)이 든 시험 건은 추적 대상에서 뺍니다**(개인 연락처가 올라가지 않게).
4. 외부 API(Anthropic) 호출 내용도 추적에 포함됩니다.

---

# 1부. LangSmith

## 1-1. 준비 (한 번만)
1. <https://smith.langchain.com> 에 가입·로그인합니다.
2. 왼쪽 아래 **Settings → API Keys → Create API Key** 로 키를 만듭니다. (키 이름은 `ls…`로 시작하는 긴 문자열입니다.)
3. 프로젝트 루트의 **`.env`**에 직접 적습니다. 채팅·문서·메신저에 붙여 넣지 마세요(코드는 키 값을 출력하지 않도록 만들어져 있습니다).
   ```
   LANGSMITH_API_KEY=여기에_키
   LANGSMITH_ENDPOINT=https://api.smith.langchain.com
   LANGSMITH_PROJECT=Jungdol-tech
   LANGSMITH_TRACING=false
   ```
   `LANGSMITH_TRACING`은 **`false` 그대로 둡니다.** 켜는 것은 서버를 띄울 때만 합니다(다음 절). 키 줄은 `.env.example`에서 주석(`#`)으로 되어 있으니 `#`를 지우세요.

## 1-2. 추적 켜기 (서버를 띄울 때만)
이미 설정된 환경변수가 `.env`보다 **우선**하므로, 서버를 띄우는 창에서 환경변수로 켭니다.

```bat
:: cmd
set LANGSMITH_TRACING=true
.venv-app\Scripts\python.exe tools\serve.py --site applicant --port 8765 --test-mode
```
```powershell
# PowerShell
$env:LANGSMITH_TRACING="true"
.venv-app\Scripts\python.exe tools\serve.py --site applicant --port 8765 --test-mode
```
- 추적할 사이트(지원자·관리자 서버)마다 그 창에서 설정합니다. 켠 창에서만 올라갑니다.
- 끄려면 그 창을 닫고(또는 `set LANGSMITH_TRACING=false`) 서버를 다시 띄웁니다.
- 키가 없거나 `true`가 아니면 아무것도 올라가지 않습니다(앱 동작에는 영향 없음).

## 1-3. 화면 보는 법
<https://smith.langchain.com> → **Tracing(Projects)** → 프로젝트 **`Jungdol-tech`**.
- **Runs 목록**: 실행 한 번이 한 줄(그래프 하나의 한 번 실행). 이름·시간·지연·토큰·비용(모델 단가 기준 추정)이 보입니다.
- 한 줄을 열면 **트리**가 나옵니다: 그래프 → 노드 → 그 안의 LLM 호출·도구 호출. 노드를 누르면 **입력·출력·소요 시간·오류**를 봅니다.
- 에이전트판(S2/S1)이라면 `interviewer(LLM) ⇄ 도구` 루프가 단계마다 펼쳐 보입니다. 어느 도구를 어떤 인자로 불렀는지, 도구가 거절했는지 확인하기 좋습니다.
- **필터**: 상태(오류만), 시간 범위, 이름(그래프/노드 이름), 지연·토큰 정렬.
- **Threads**: 같은 `thread_id`(예: S2는 `S2-<지원번호>`, S0는 지원번호)의 실행들을 묶어 보는 화면.

## 1-4. 이 프로젝트에서 자주 하는 확인
| 알고 싶은 것 | 보는 곳 |
|---|---|
| 어느 노드가 느린가 | 실행 트리에서 노드별 시간(예: S1의 출제 LLM) |
| 에이전트가 도구를 몇 번 불렀나, 어떤 도구를 거절당했나 | 에이전트판 트리의 도구 호출 줄 |
| 한 면접에 LLM이 몇 번 불렸나 | 실행 한 건의 LLM 호출 수(총합) |
| 오류가 난 지점 | 빨간 줄. 입력·오류 메시지 |
| 지원자별로 모아 보기 | 아래 §3 |

> 정확한 **청구 비용**은 LangSmith가 아니라 Anthropic 콘솔이 기준입니다. LangSmith의 비용은 토큰 수 × 단가로 추정한 값입니다.
> 앱 자체 기록(DB)도 있습니다: `interview_llm_call`(S2), `final_report_llm_call`(S3), `coding_result.s1_trace`(S1). 단 일부 호출은 토큰 수를 남기지 않습니다.

## 1-5. 끝나면
- 시험이 끝나면 `LANGSMITH_TRACING`을 켠 창을 닫습니다.
- LangSmith 프로젝트의 실행 기록에는 가상 데이터라도 이력서·답변 본문이 남아 있습니다. 필요 없으면 LangSmith 프로젝트에서 실행 기록을 삭제하거나 보존 기간을 줄입니다.
- 계정주 허용 범위 밖의 데이터(실제 지원자, 본인 메일 시험 건)가 올라갔다면 해당 실행을 삭제하세요.

---

# 2부. LangGraph Studio

Studio는 `langgraph dev`가 내 PC에 띄우는 개발 서버에 LangSmith 웹 화면이 접속하는 방식입니다. 이 프로젝트에는 이미 준비되어 있습니다.
- `langgraph.json` — 그래프 5개 등록
- `studio/studio_graphs.py` — Studio용 진입점
- `tools/studio_up.py` — 실행 도우미
- `langgraph-cli`는 `.venv-app`에 설치되어 있습니다(`requirements-dev.txt`에 포함).

## 2-1. 실행

```bat
:: 먼저 Docker(Postgres)·Ollama가 떠 있어야 합니다. 앱 사이트 서버(8765 등)는 꼭 켤 필요 없습니다.
.venv-app\Scripts\python.exe tools\studio_up.py --port 2025
```
- 처음 시작은 **오래 걸립니다**(그래프를 조립하며 모델을 올림, 12초 안팎~수 분). 터미널에 서버 주소가 나올 때까지 기다립니다.
- `tools/studio_up.py`는 **이 프로세스에만** `LANGSMITH_TRACING=true`를 주고 `.env`의 `LANGSMITH_API_KEY`를 읽어 옵니다. 즉 **Studio를 띄우면 LangSmith 추적이 함께 켜집니다**(1부 ⚠ 참고).
  첫 줄에 `LANGSMITH_API_KEY 있음: True/False`가 출력됩니다. `False`면 `.env`에 키를 넣고 다시 띄우세요(Studio 화면이 "LangSmith API 키가 없다"고 하는 것은 **서버를 시작할 때** 키가 없었기 때문입니다).
- 내부적으로 `langgraph dev --no-browser --no-reload --port 2025 --allow-blocking`을 실행합니다.

## 2-2. 브라우저에서 열기
브라우저(LangSmith에 로그인된 상태)에서:

```
https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:2025
```
- 왼쪽 위에서 그래프를 고릅니다: **`s0_screening`**, **`s1_coding`**, **`s2_interview`**, **`s3_evaluate`**, **`s3_posting`**.
- API 문서·상태 확인: <http://127.0.0.1:2025/docs>
- Safari·Brave는 `localhost` 접속을 막는 경우가 있습니다. 그땐 Chrome/Edge를 쓰세요.

## 2-3. 쓰는 법
1. 그래프를 고르면 **노드·엣지 그림**이 나옵니다(분기는 조건부 엣지).
2. 아래 **Input**에 시작 값(JSON)을 넣고 **Submit**. 단계마다 어느 노드가 실행되는지 강조되고, 노드를 누르면 **그 시점의 State와 출력**이 보입니다.
3. ⏸(interrupt)에서 멈추면 **사람 판단 입력**(재개 값)을 넣어 이어갑니다. 이 프로젝트의 ⏸는 `S0.hr_screen`, `S3.hr_decide`, S2의 `ask`(답변 입력)입니다.
4. 이전 단계로 돌아가 **State를 고쳐 다시 실행**(fork)하거나, 노드 앞에 **breakpoint**를 걸어 멈출 수 있습니다.

### 그래프별 시작 입력 예 (코드의 `start()` 함수가 만드는 값과 같음)
`graph_version`은 `config/settings.yaml`의 값과 같아야 재개 검사를 통과합니다.

| 그래프 | Input 예 |
|---|---|
| `s0_screening` | `{"graph_version": "s0-1", "application_id": "<지원번호>", "consent_overseas": true, "flags": []}` |
| `s1_coding` | `{"graph_version": "s1-1", "application_id": "<지원번호>", "job": null, "event_flags": [], "fallback_flags": [], "llm_calls": [], "steps": [], "verify_errors": []}` |
| `s2_interview` | `{"thread_id": "S2-<지원번호>", "cand_id": "<지원번호>", "ct_band": "중", "band_source": "default", "consent_api": true, "graph_version": "1109r", "event_flags": []}` |
| `s3_evaluate` | `{"graph_version": "s3-1", "application_id": "<지원번호>", "flags": []}` |
| `s3_posting` | `{"graph_version": "s3p-1", "posting_code": "<공고 코드>", "ranked_now": 0, "pending": 0, "flags": []}` |

(`<…>`는 DB에 있는 값으로 바꿉니다. 면접 시작 난이도 `ct_band`는 상·중·하.)

## 2-4. 이 Studio 구성의 특성과 주의 (중요)
- **진짜 DB·진짜 모델을 씁니다.** 시험 DB가 아니라 **개발 DB(`postgres`)**를 읽고 씁니다(`STUDIO_DB_URL` 환경변수로 바꿀 수 있음). 실제 Anthropic·Ollama 호출이 일어나 **비용이 듭니다.** 결정·결과 저장 노드가 실제 행을 만들 수 있으니 **가상 지원자 건으로만** 돌리세요.
- **체크포인터 없이** 그래프를 내보냅니다(Studio 서버가 자기 저장소를 붙임). 그래서 Studio의 실행 기록·스레드는 사이트 서버의 체크포인트와 **별개**입니다. Studio에서 만든 thread를 사이트에서 이어 갈 수는 없습니다.
- **규칙판으로만** 등록되어 있습니다(`agent_llm=None`). 에이전트판 그래프(S1/S2 에이전트)는 Studio에 올라 있지 않습니다. 에이전트판 흐름을 보려면 LangSmith의 실행 트리(1부)를 이용하세요.
- S2는 사이트의 `start()`가 하던 준비(라우터의 동의·thread 설정 등)를 Studio가 하지 않으므로, **S2는 사이트에서 돌린 것과 완전히 같게 동작한다고 보장하지 않습니다**(이 문서에서 실제로 돌려 확인하지 않았습니다).
- `langgraph dev`는 개발용 서버입니다. 운영 배포(LangGraph Platform)와는 다릅니다. 이 프로젝트의 운영 배포는 `docs/배포_가이드.md`의 방식(FastAPI 직접 실행)입니다.
- Studio를 띄우는 동안 추적이 켜져 있으니 **가상 데이터 건만** 넣으세요.
- 끄려면 Studio를 띄운 창에서 `Ctrl+C`.

---

# 3부. 같이 쓰는 법과 문제 해결

## 지원자별로 추적 찾기
앱이 `application_id` 태그를 붙이지 않으므로(1부 ⚠ 2) 다음으로 찾습니다.
- 실행 트리의 **입력(Input)** 안에 `application_id`(또는 `thread_id: S2-<번호>`)가 들어 있습니다. LangSmith의 검색(Filter → Input contains)으로 번호를 찾습니다.
- **Threads** 화면에서 `thread_id`로 묶어 봅니다.

## 문제 해결
| 증상 | 해결 |
|---|---|
| Studio가 "LangSmith API 키가 없다"고 함 | 서버를 띄울 때 환경에 키가 없었음. `.env`의 `LANGSMITH_API_KEY` 확인 후 `studio_up.py`를 **다시** 실행 |
| Studio 브라우저 화면이 접속 실패 | `studio_up.py`가 아직 시작 중(오래 걸림). 터미널에 주소가 나온 뒤 접속. 포트가 사용 중이면 `--port 2026` |
| 사이트에서 추적이 안 올라옴 | 그 서버를 띄운 창에서 `LANGSMITH_TRACING=true`와 키가 설정됐는지. 서버를 **다시** 띄워야 적용 |
| LangSmith에 기록이 안 보임 | 프로젝트 이름(`Jungdol-tech`)과 `.env`의 `LANGSMITH_PROJECT`, 우측 위 시간 범위, 워크스페이스 확인 |
| Studio에서 그래프가 버전 불일치로 멈춤 | Input의 `graph_version`이 `settings.yaml`과 다름 |
| 오래 걸리거나 비용이 걱정 | Studio는 진짜 모델을 부름. 필요한 노드까지만, 가상 건으로 |

## 운영 전환 시 (되돌리기)
- `LANGSMITH_TRACING`이 어디에도 `true`로 남아 있지 않은지(환경변수·서비스 설정·`.env`) 확인.
- `.env`의 `LANGSMITH_API_KEY` 제거(추적을 안 쓸 것이면).
- 운영에서 추적이 필요해지면: `tracing.py`의 숨김·태그를 실행 경로에 연결하는 작업(요청 시 진행)과 NFR-08 검증(클라우드에 tier 1·2 본문 0건)을 먼저 합니다.
