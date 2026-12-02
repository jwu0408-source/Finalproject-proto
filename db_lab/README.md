# db_lab — 정돌테크 면접 시스템 DB (1차 서류 범위, DB TRD v0.2 · 11-06)

Postgres 하나(RDB + pgvector). 계정주 규칙은 DB 제약으로 강제합니다. 문서: DB TRD v0.1 (11-06) + 11-06 v0.2 변경(corpus_v3).

## 설치 위치
`C:\big21\ProjectNewLab\db_lab` (rag_lab 옆). 가상환경은 `C:\big21\ProjectNewLab\.venv` (Python 3.12).

## 실행 (cmd)
```
cd C:\big21\ProjectNewLab\db_lab
..\.venv\Scripts\activate.bat
copy .env.example .env
docker compose up -d
pip install -r requirements-db.txt
python -c "import torch; print(torch.__version__)"     REM 2.14.1+cu130 인지 확인
alembic upgrade head
python -m load.load_docs "corpus\*.md" --corpus-version 1110b
python -m load.load_resumes "fixtures\*.json"
python -m load.screen
```
예상 결과
```
파싱: 파일 19, 문서 284, 섹션 879
...
공개판 짝 누락: 0건
13_JD요구역량체크리스트.md: 문서 5, 청크 130, 벡터 0, stages 기본값(2차) 5   (나머지 파일 줄 생략)
B07 → JP-BE-02: 통과 | 언어 공고 ['python'] 지원자 ['python'] ✓ | 관련 경력 0개월 / 전체 12개월 ✓ | 구간 신입
T01 → JP-BE-01: 통과 | 언어 공고 ['python'] 지원자 ['python'] ✓ | 관련 경력 36개월 / 전체 36개월 ✓ | 구간 주니어
T02 → JP-BE-02: 필수 요건 없음: python | 언어 공고 ['python'] 지원자 없음 | 관련 경력 0개월 / 전체 98개월 | 구간 신입
```
- 회사 문서 벡터까지: `python -m load.load_docs "corpus\*.md" --replace --corpus-version <판> --embed bge-m3`
- 1차 평가 결과가 문서를 가리켜 `--replace`가 멈추면: `--replace --reset-screening` (그 지원 건의 1차 평가 결과만 지움)
- DB에 쓰지 않고 검사만: `python -m load.load_docs "corpus\*.md" --check`
- 경력 판정이 `면접관 확인`이면 관련 여부를 모르는 경력(is_relevant NULL)이 있어 SQL이 정하지 않은 것입니다.

### 요약·임베딩까지
Ollama가 켜져 있어야 합니다 (기본 `qwen3.5:4b`, `.env`의 SUMMARY_MODEL).
```
python -m load.load_resumes "fixtures\*.json" --replace --summarizer ollama --embed bge-m3
```
- bge-m3는 기본 CPU (`--embed-device cuda`로 변경 가능). 요약 중인 Ollama와 VRAM 6GB를 다투지 않게.
- 요약 검증(원문보다 짧음, 원문에 없는 숫자 없음)에 두 번 걸리면 요약·벡터 없이 남기고 보고합니다.

### 1차 합격 후 (입사후포부·성격 → HyDE용 벡터)
```
psql 또는 관리 화면에서 applications.status = 'screen_passed' 로 바꾼 뒤
python -m load.load_resumes --post-pass B07 --summarizer ollama --embed bge-m3
```
합격한 지원 건만 처리합니다. 합격 전이면 적재 코드가 멈추고, DB 트리거도 한 번 더 거부합니다 (POST_PASS_BEFORE_PASS).

## 테스트
```
docker exec jungdol-db createdb -U jungdol interview_test
python -m pytest -q tests          REM .env 의 TEST_DATABASE_URL 사용, 그 DB를 지웠다 다시 만듦
```
49개 (0024 화상, 0023 topic, 0022 코퍼스 판, 0021 밴드 기록, 0020 코딩 저장, 0019 자동 탈락 없음, 11-09 요약 대체 확인, 0018 화면 결론 칸, 0017 결정·전이·일정, 0016 유형표, 0015 옛 s2 제외, 0014 결론 칸·HRQ 요건·짝, 1106i 포함): 결론 3값·hold 이유, 짝 0014(비활성 4·<hrq>), 공고마다 필수 요건 1개 이상, 공개판↔상세판 짝, 라우팅 함수, 공고별 HRQ 요건, 공고 구성, --replace 보호, 장애 회고 공개판 근거, 언어·직군·경력 이름 제약, 공고 구간 ↔ 최소 경력, 근거 범위 트리거, 문서 tier 규칙 8개, 기밀 섹션 forbid, 코퍼스 그대로 적재(284문서·939섹션), tier 4 원본 거부, 1차 검색 짝은 tier 0·3만, 공고 언어 세 경우, 하드 필터, 언어 ⊇, 경력 구간·면접관 확인, 1차 점수 없음, 100자 규칙, 근거 없음 표기, 부정문 오탐, 별칭, 개인정보 분리, 합격 후 가드, 요약·임베딩 경로, 요약 검증.

## 구성
| 경로 | 내용 |
| --- | --- |
| `sql/0001_schema.sql` | 테이블 29 · 뷰 3 · 트리거 1 |
| `sql/0002_seed.sql` | 직군 5, 기술 사전 119 (계정주 6분류), 별칭 140, 분야 매핑 16, 검색 짝 6, 공고 2 |
| `sql/0003_corpus_v3.sql` | corpus_v3 맞춤: 회사 문서·청크 META v0.3, 검색 짝 5, 언어 ⊇, 경력 구간, 면접관 확인, 1차 점수 제거, 공고 4 (`0003_down.sql`로 되돌림) |
| `sql/0004_guards.sql` | 검색 근거는 짝이 허용한 문서에서만(트리거), 공고 구간 이름 = 최소 경력 구간(CHECK) |
| `sql/0005_incident_tier3.sql` | 해결된 장애 회고 tier 3 허용(재작성 전까지 tier 2·3), 1차 기술수행 짝에 incident 포함 |
| `sql/0006_screening_eval.sql` | 1차 평가 (이력서 세션 초안 합침): 보유기술 단위, 짝 tech_vs_hrq_req·dept_scan, 요건 라벨, 항목별 유사도·LLM 의견·부서별 근거 |
| `sql/0007_1107.sql` | 11-07: `needs_onprem()`, `paired_doc`(공개판→상세판)·`v_incident_missing_public`, `v_posting_requirements`(JD 필수/우대), `target_doc_ids`, 짝 분리(tech_vs_incident, dept_scan_project/incident), 지원동기 → TAL-02 + JD, HyDE → TAL-02, 공고 5개 |
| `sql/0008_req_level.sql` | 11-07 13시: 공고별 요건 뷰가 JD 항목의 대상 레벨도 봄 (공고 구간 ∈ level) |
| `sql/0009_tech_cards.sql` | 11-07 15시: 기술 카드 조회 `cards_for_jdc(JD 역량 ID)`, 카드 related 검사 뷰 `v_card_unknown_jdc` |
| `sql/0010_band_range.sql` | 11-07 15:36: 공고 경력 범위 = 구간 범위 CHECK (신입 0~23·주니어 24~59 상한 필수, 시니어 60~), JP-BE-02 상한 23 |
| `sql/0011_drop_career_pair.sql` | 11-07 15:52: career_vs_project 짝 미채택 (행 삭제, 부서 탐색 짝과 겹침) |
| `sql/0012_label_kind.sql` | 11-07 16:14 #15: `screening_labels.kind` = required·preferred만. 옛 core·experience 행이 있으면 지우지 않고 멈춤 |
| `sql/0013_chunk_algo.sql` | 11-08 ①: `doc_chunks.algo` (14 단위 코드 알고리즘 유형, 코딩 3번 critic용), `v_search_chunks.algo` |
| `sql/0014_hrq_screening.sql` (+ `0014_down.sql`) | 11-08 1차 재설계: `screening_evaluations.conclusion`(recommend·not_recommend·hold, NULL=실패)·`conclusion_reason`(hold 필수), `v_posting_requirements` = 공고 HRQ 요건 항목(옛 JD 뷰 = `v_posting_jdc_requirements`), 짝 `resume_vs_hrq`·`strength_vs_jdcheck` 새로, `tech_vs_hrq_req` → `<hrq>`, `tech_vs_incident` 질의 확장, 4개 `inactive`, 트리거 `<hrq>`, `resume_similarity.rrf_score` |
| `sql/0015_exclude_old_s2.sql` (+ `0015_down.sql`) | 11-08 12:19 계정주 ㉡: `retrieval_pairs.exclude_secs`, `resume_vs_hrq`·`tech_vs_hrq_req`는 옛 HRQ s2([대체됨]) 제외, 트리거도 거부 |
| `sql/0016_algo_type.sql` (+ `0016_down.sql`) | 11-08 코딩 세션 요청 1~3: `algo_type` 18유형(key·name·aliases), `grade_allowed_type`(version·L1~L5), `algo_key_of()`(키·이름·별칭 → 키, 없으면 NULL), `doc_chunks.algo` = 키(FK), `v_jdc_algo`(13 JD 연결 알고리즘 유형 → 키 집합, 없음 = 빈 집합). 로더는 모르는 표기면 멈춤 |
| `sql/0017_decision_flow.sql` (+ `0017_down.sql`) | 11-08 다음 흐름: 상태 `screen_rejected`·`coding_waiting`·`scheduled` 추가, `status_transitions`(허용 전이만, 트리거), `screening_decisions`(pass·reject·hold, 결정자·시각·참고 평가, 쌓기만), `v_latest_decision`, `schedules`(coding·video)·`schedule_changes`(변경 이력), 새 지원 건은 submitted로만, 합격 후 가드 = 최근 결정 pass, `v_screening_display`(opinion jsonb 펼침) |
| `sql/0018_conclusion_display.sql` (+ `0018_down.sql`) | 11-08 14:50 R1: `v_screening_display.conclusion_display` = 추천/비추천/빈칸(hold·NULL), 원값은 `detail_conclusion`·`detail_conclusion_reason`(상세 전용) |
| `sql/0019_no_auto_fail.sql` (+ `0019_down.sql`) | 11-09 18:02 계정주: 자동 탈락 없음. `screening_filters.note`(필수 요건 없음·공고 경력 범위와 다름·면접관 확인), submitted→screen_failed 전이 삭제(값은 옛 기록용), 기존 screen_failed → submitted |
| `sql/0020_coding.sql` (+ `0020_down.sql`) | 11-10 코딩 저장(코딩 TRD 9장 + 코딩 세션 확인 + 계정주 결정): `coding_session`(application_id FK UNIQUE, graph_thread_id·graph_version), `coding_problem`(판본 행, type → algo_type, mode stdin·func, origin 4값, status draft→validated→approved→retired), `coding_wrong_code`(minor·major·NULL), `coding_case`(채점 표본 100, kills), `coding_attempt`, `coding_submission`(코드 원문, note ≤1500), `coding_review`(문항별), `coding_result`(3번 응시별 값·critic·weakness_summary·s1_trace). 트리거: 쓰인 판본 잠금, 검증 조건, 세션 시작 상태, 배정 규칙, related tier 3·유형 키 |
| `sql/0021_coding_band.sql` (+ `0021_down.sql`) | 11-10 코딩 CT-37: `coding_result` band_source(llm·rule)·band_score(0~100)·band_items·band_reason·rule_band(상·중·하)·band_model·band_prompt_version·nli_check. interview_band는 그대로 최종값 |
| `sql/0022_corpus_versions.sql` (+ `0022_down.sql`) | 11-10 코퍼스 판 관리: `corpus_versions`(활성 1개)·`chunk_versions`(판별 섹션, 쌓기만), `snapshot_corpus()`, 1차 기록 4표의 근거 FK → (판, 청크), 판을 비우면 활성 판으로 채움. `load_docs --corpus-version <판>` 필수 |
| `sql/0023_topics_1110.sql` (+ down) | 1110 새 topic PAY·FAC·CSB (company_docs·doc_chunks·job_postings CHECK) |
| `sql/0024_interview.sql` (+ down) | 11-10 화상 저장(실험실 요청·확인): interview_session·turn·evidence(판·청크 FK, 역할 question·gen·eval·card·talent)·eval·result·final_decisions(쌓기만)·llm_call(+ v_interview_confidential_external)·context_eval, 화상 짝 5개(phase interview, filter ct_band). 트리거: 세션 생성 상태, 근거 판·경로(tier 1·2만), 최종 결정 쌓기만, final_* 전이에 최종 결정 |
| `migrations/` | Alembic (sql 파일 실행). `alembic downgrade base`로 되돌림 |
| `load/load_resumes.py` | 정제 JSON → 적재. 한 파일 = 한 트랜잭션 |
| `load/load_docs.py` | 회사 문서 마크다운(형식 A·B) → `company_docs`·`doc_chunks`. 값 변환 없음, 고유명 누출 검사 |
| `load/screen.py` | 하드 필터 (`v_hard_filter`) → `screening_filters`(passed + note 비고). 상태는 바꾸지 않음(0019, 자동 탈락 없음), 면접관 확인은 `passed = NULL` |
| `corpus/` | corpus_v3_1110b 19개 (문서 세션 11-10, 고친 곳 없음, 366문서·2154섹션, 새 제품 PAY·FAC·CSB): 14 algo=키, 17 HRQ 요건 항목 58(`## HRQ-…-R<n>`), 15 기술 카드 38, 16 TAL-02 포함 |
| `load/load_context.py` | 회사 개요 → `prompt_contexts` (정본 = 이력서 세션, 11-07 #14. 여기는 사본). `python -m load.load_context company_overview "corpus_extra\00_프롬프트_회사개요.md"` |
| `corpus_extra/` | 코퍼스 밖 고정 주입 문서 (회사 개요) |

1차 평가 실행기(`screening/`)와 그 테스트는 이력서 세션 패키지가 정본입니다(11-07 계정주). `load_resumes.py`·`common.py`의 요약 부분도 정본은 이력서 세션이고, 여기 사본은 DB 테스트용입니다.
| `prompts/summarize_resume_unit.md` | 요약 프롬프트 `resume_unit_v1` |
| `tools/pdf_to_fixture.py` | v0.3 PDF → fixture JSON (테스트용. 운영은 resume/extract.py) |
| `fixtures/` | 김도윤 T01, 최서연 B07, 이정훈 T02 (코드 T01·T02는 임시) |

## 정제 JSON 계약 (적재기가 읽는 키)
`candidate_code, posting_code, as_of, form_version, file_name, file_sha256, headline,
pii{name, gender, birth_date, phone, email, address, github_url},
educations[], awards[], careers[{company, role, start_ym, end_ym, months, summary_line, duty_detail, is_relevant}],
certs[], trainings[], skills[{field_raw, skill_text_raw, description, is_empty}],
projects[{title, url, start_date, end_date, team_size, motivation, env_raw, role, process_result, reflection}],
essays{지원동기, 기술수행경험, 입사후포부, 성격장단점}`
연월은 `YYYY-MM-01`. PC의 `resume/extract.py` 출력과 다르면 한쪽으로 맞춰야 합니다 (DB TRD 불일치 DB-9).

## 아직 없는 것
- 검색 실행기: `retrieval_pairs`를 읽어 `exp/search.py`로 검색 → `resume_evidence`
- 코딩 테스트·화상 면접·리포트 테이블, LangGraph 체크포인터(`PostgresSaver.setup()`)는 다음 판본
