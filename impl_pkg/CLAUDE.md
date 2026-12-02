# CLAUDE.md — 정돌테크 AI 채용 면접 시스템 (구현)

## 0. 작업 원칙 (카파시 지침, 최우선)
1. **코드 전에 생각한다.** 가정을 적고, 해석이 둘이면 고르지 말고 묻는다. 확정본에 없는 것은 만들지 않는다.
2. **단순하게.** 요청·spec에 없는 기능, 추상화, 설정을 더하지 않는다.
3. **외과적으로 고친다.** 맡은 단계 밖 코드·주석·포맷은 건드리지 않는다. 기존 코드(db_lab·rag_lab·coding_lab)에 이어 붙인다.
4. **완료 기준으로 끝낸다.** 각 단계는 `spec/95_build_plan.md`의 검증이 통과해야 끝이다.

## 1. 기준 문서 (spec/)
| 파일 | 내용 |
|---|---|
| 00_main_trd.md | 메인 TRD 현재 결정만 (요구사항 ID FR·RAG·NFR·FT·T) |
| 10_architecture.md | LangGraph 아키텍처 확정본 (그래프·노드·멈추는 곳·오류 처리) |
| 20_resume_trd.md | S0 1차 서류 |
| 30_coding_trd.md | 코딩·S1 (CT-xx) |
| 40_rag_trd.md | RAG 공통·S2 화상 |
| 50_s3_trd.md | S3 종합 평가 (사본 일부만 — OPEN-C3) |
| 60_db_trd.md, 61_db_erd_0031.html | DB migration 0031 (실제 칸·제약·트리거) |
| 90_open_items.md | 미결·문서 간 어긋남 — **미결은 여기만** |
| 95_build_plan.md | 구현 순서·단계별 완료 기준 |

**문서가 서로 다르면:** ① 계정주의 더 나중 결정 ② DB 0031(실제로 강제되는 규칙) ③ 그 영역 TRD 확정본 ④ 아키텍처 ⑤ 메인 TRD 사본 순으로 따른다. 그래도 애매하면 구현을 멈추고 `90_open_items.md`에 적은 뒤 묻는다. 코드에서 미결을 가리킬 때는 번호(`OPEN-C2`)를 쓴다.

## 2. 바꾸면 안 되는 규칙
- **역할:** 판단 = 사람(⏸ 2곳: 1차 hr_screen, 최종 hr_decide). DB 쓰기·상태 변경 = 코드 노드. 글 = LLM. LLM은 상태를 바꾸지 않고, LLM 출력은 코드가 검사한 뒤 저장한다.
- **tier 경로:** 프롬프트에 tier 1·2 내용이 하나라도 있으면 온프레미스. `needs_onprem = tier IN (1,2)`. 외부로 보내려 하면 assert. tier 0은 본·꼬리 질문 검색에서 제외(키 조회·지정 검색만).
- **점수:** 1차는 점수·합격 판정 없음(AI 추천 참고 3값). 종합 점수 없음(코딩 q3_scaled와 화상 tech_score 따로). 검색 유사도·CE·NLI·감정 값은 채점·judge·순위 입력에 넣지 않는다.
- **원본은 RDB.** State는 위치와 키만. 화면은 RDB 뷰만 읽고 체크포인트를 읽지 않는다. 근거는 (corpus_version, chunk_id).
- **숫자는 한 곳.** DB 정책 값은 `hiring_policy`·`gate_coding_by_grade`에서, 나머지는 `config/settings.yaml`에서 읽는다. 코드에 숫자를 적지 않는다.
- **개인정보:** 외부로 나가는 글은 가린 글만, 보내기 직전 banned 낱말 재검사. 링크 토큰·PII는 로그·LangSmith에 남기지 않는다.

## 3. LangGraph 구현 규칙
- 지원 건 thread_id = application_id, 공고 thread_id = posting_code. 체크포인트는 PostgresSaver만(Redis 금지).
- interrupt 노드에는 부작용 없음. 재개 값은 pydantic 스키마 + `phase` 검사.
- State 칸은 추가만. `graph_version` 재개 때 검사. 서브그래프마다 `recursion_limit` 명시.
- LLM 실패는 그래프를 멈추지 않고 정해진 대체 경로로(10 §11), `flags`에 기록. 401·403만 멈춤.
- 상태 변경은 결정·결과 저장과 같은 트랜잭션. DB 트리거 오류 코드를 그대로 기록.

## 4. 작업 순서 (단계마다)
1. Plan 모드로 그 단계 계획: 바꿀 파일, 다시 쓰는 기존 함수, 테스트, 걸리는 미결 번호.
2. 계정주 승인 → 구현.
3. 그 단계 테스트 + db_lab 테스트 전체 통과 → 결과와 남은 것을 한 문단으로 보고.
4. 새로 생긴 미결은 `90_open_items.md`에만 추가.

## 5. 환경
Windows cmd, `C:\big21\ProjectNewLab`, Python 3.12, Docker `pgvector/pgvector:pg17`, GTX 1660 SUPER 6GB(Ollama와 공유 → bge-m3는 CPU). 명령 예시는 cmd 기준으로 쓴다.
