# 95. 구현 순서와 단계별 완료 기준

목표: **지원자 1~3명이 1차 → 코딩 → 화상(텍스트) → S3 → 담당관 선발까지 한 번에 끝나는 것**(약 1주). 실제 화상·감정·품질은 그 뒤.
방식: 단계마다 Plan 모드로 계획 승인 → 구현 → 그 단계 테스트 통과 → 다음 단계. 이미 있는 코드(db_lab·rag_lab·coding_lab)에 이어 붙이고 다시 쓰지 않는다.

| 단계 | 하는 일 | 다시 쓰는 기존 코드 | 완료 기준 (검증) | 먼저 풀 미결 |
|---|---|---|---|---|
| 0 기반 | 레포 구조, `config/settings.yaml` 로더, LLM 라우터(tier 1·2 → ollama, 위반 assert), 공용 `search(질의, 필터)` 하나로 통일, PostgresSaver 연결, 가짜 LLM 서버, LangSmith 태그 | db_lab(0031, 테스트 61개), rag_lab `exp/search.py`·`exp/guard.py` | db_lab 테스트 61개 그대로 통과 · tier 1·2 프롬프트를 외부로 보내면 assert(T-100) · 같은 질의에서 새 search와 rag_lab 결과 Top 3 일치 | OPEN-C5 |
| 1 S0 1차 | ingest → split_store → qualify(비고만) → retrieve(짝 6개) → score(v6) → ⏸ hr_screen → save_decision → handoff → wait_invite → wait_access | db_lab `load_resumes`·`screen`·`masking` | 지원자 3명 끝까지 · 점수 칸 0건 · 인용이 원문에 있음(T-93) · 1차 기록에 tier 1·2 근거 0건 · 보류 3일 뒤 `system:hold_expired` | — |
| 2 S1 코딩 | 채점 서버(그래프 밖) 사건 → wait_ct2 → grade → review_12 → hyde(D2T) → retrieve → critic → generate → cross_verify/editor → wait_ct_end → finalize(CT-37) | coding_lab(8770) S1 그래프, `export_0020` → 운영 DB 적재로 교체 | 등급 표 경계값(T-CT-07) · S1 LLM ≤ 6 · `q3_grade` = 배정 문제 등급(DB 거부 없음) · weakness_summary·interview_band 저장(T-CT-18) | — |
| 3 S2 화상 | device_check → setup → generate → defend → ask(텍스트 입력) → evaluate → decide → save, 1109r 규칙 | rag_lab 화상 그래프 1109r, SQLite 저장부 → DB 0024 표로 교체 | 10문항 종료(T-88) · CE<0.4 재질문 · `v_interview_confidential_external` 0건 · v3p 기록 시험 DB 적재 | **OPEN-C2** |
| 4 S3 + 공고 thread | load → checks → judge(≤3) → verify(V10) → report → 순위 요청 → rank_agent(이진 삽입·확정 패스) → ⏸ hr_decide → save_final_decision. judge는 고정 흐름으로 먼저 | db_lab 0025~0029 뷰(`v_final_ranking` 등), `resume_tech_for_judge` | gate 미충족 + 추천 → hold · 감정 값을 바꿔도 judge input_hash 동일 · 평가 완료 전 재개 거부(POSTING_EVAL_INCOMPLETE) · 예비 합격자 표시 | **OPEN-C3**, OPEN-D1 |
| 5 일괄·스케줄러 | context_batch, (플래그) affect_batch → compute → agent, Celery beat: 만료 → no_show, 보류 만료, 안내 목록, 보관 파기(체크포인트·LangSmith 포함) | `tools/context_batch.py` | 각 뷰(`v_invite_expired`·`v_hold_expired`·`v_notice_due`·`v_retention_due`)가 노드 재개로 처리됨 · 일괄 실패해도 S3 진행(T-90) | OPEN-C1, OPEN-D2, OPEN-D4 |
| 6 한 명 끝까지 | FastAPI 재개 엔드포인트 하나 + 최소 화면(담당관 1차·최종, 지원자 응시) | — | 지원자 1~3명 E2E, 재접속 시 같은 문항부터(NFR-03) | OPEN-D1 |

## 주의 (오류가 나기 쉬운 곳)

- interrupt 노드에 부작용 금지. 재개 때 노드가 처음부터 다시 돈다 → 저장은 앞 노드, 저장은 같은 키 덮어쓰기.
- 재개 값은 pydantic 검증 + `phase` 검사. 다른 단계 사건은 무시하고 `flags`에 기록.
- State 칸은 추가만(이름 변경·삭제 금지), `graph_version` 재개 때 검사.
- 서브그래프마다 `recursion_limit` 명시(S3 20). LLM 상한은 코드 카운터로도 막는다.
- 상태를 바꾸는 노드는 결정·결과 저장 → 상태 변경을 한 트랜잭션으로. DB 트리거 오류 코드(60 거부 규칙 표)를 그대로 잡아 flags에 남긴다.
- 6GB GPU를 Ollama와 나눠 쓰므로 bge-m3는 CPU. GPU 일괄 작업(context_batch·DeepFace)은 면접이 끝난 뒤 순차.
- Windows cmd 기준 명령. 경로 `C:\big21\ProjectNewLab`.
