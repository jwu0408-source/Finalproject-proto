S3   종합 평가 TRD v0.2 확정본 (11-11)



S3         종합 평가 TRD v0.2 확정본 (11-11)
 ​Nov 11, 2026      ·   ​@YOUNGCHAN

S3 는 화상 면접이 끝나면 앞 단계 기록만 읽어 AI 평가 보고서를 만들고, 공고 평가가 끝나면 담당관 최종
선발(⏸)을 받는다. 검색(RAG)은 하지 않는다. 숫자는 코드가 채우고, 글은 LLM이 쓰며, 결정은 사람이
한다. 이 문서는 11-11 18:3x 기준 확정 내용만 담는다(이력·[대체됨]은 「S3 종합 평가 TRD v0.2 (11-
11)」).


1.    확정 결정 요약
     영역       확정 내용                                        근거
     역할       판단 = 사람(담당관), DB 쓰기·상태 변경 = 코드(그래프 노 11-08
              드 + DB 트리거), 글 = LLM. LLM 출력은 코드 검사 후 저
              장
     검색       S3는 RAG 없음. 앞 단계 기록 조회와 문서 ID 키 조회(TAL-      D3·D4, FR-40
              02)만. 점수·깊이는 다시 계산하지 않음

     judge 입력 본 질문 질문·답변·의견, 꼬리 질문·답변 원문(금지어 재검사 D1·D8·D9·D13·D16
              통과분), 문항별 잘한 점·부족한 점(꼬리는 방어 검사 통과
              분), 모든 점수·깊이 숫자, 코딩 1·2·3번, 가린 이력서 기술 원
              문, S2 추천. tier 1·2 근거는 문서 ID만
     judge 경로 외부 API(입력에 tier 1·2 글 없음), 국외 전송 동의 필수       D2

     방어 검사 금지어 → 공개 정책 → 코드 점검. 공개 제품명 허용, 내부 시 D9·D10
              스템·고객사 이름과 tier 1·2에만 있는 방식은 빼기
     보고서 틀 확인 필요 → 기술 강점 → 기술 약점 → 비기술(TAL-02) → D7·D11
              종합평가 → AI 추천(참고) → 참고(감정·진행 기록). 문항표
              에 문항별 AI 의견. 강점·약점 개수 고정 없음
     코딩 쓰는 법 문제 번호 대신 알고리즘 유형·응용 능력, 이력서 기술과 대 D13
              조
     점수 표시 종합 점수 없음. 코딩 3번 점수와 화상 tech_score(100점) D6
              를 따로. 1·2번 점수는 '상세'
     추천       gate(코딩 3번 ≥ 등급별 기준 L1 40·L2 51·L3~L5 60, 화상 D16·D17·D24
              ≥ 70) + judge의 직무 역량 판단. 담당관 화면 AI 추천 = S3
              결론 하나
     순위       추천 지원자는 LLM이 둘씩 비교해 이진 삽입, (A,B)·(B,A), D21~D23
              공고 완료 때 확정 패스


                                                                          Page 1 of 4
S3   종합 평가 TRD v0.2 확정본 (11-11)


     영역     확정 내용                                  근거
     예비 합격자 LLM 순위 상위 5. 모자라면 차순위 충원(코딩 3번 > 75 또 D19·D25
            는 화상 > 75). 표시 라벨일 뿐 상태 아님
     담당관 선택 공고 마감 + 응시 중 없음 + 순위 확정 뒤. 누구든 선택 가능. D20, 18:1x A1
            보류 3일 뒤 자동 불합격
     감정     DeepFace(얼굴)만, 7감정 → PAD → 표정 기반 지표 5개 D5·D12·D26·D27
            (자신감·안정감·긴장·개방성·열정). 참고 수치로만, judge·
            채점·순위 입력 아님. 방사형 5축
     화면     사용자 = 고객사 내부 직원. 이력서 대조 문구는 원문으로 표 18:1x C1·C4·B1
            시. 보관 3일

3.       입력 (load)
  는 application_id 하나로 RDB만 읽는다. 체크포인트 State는 키만 갖고 내용은 다시 읽는다. 모든
load
입력은 면접 당시 코퍼스 판(interview_session.corpus_version)으로 읽는다.
     단계 읽는 곳                                     칸                 judge 입력 보고
                                                                             서
                                                                             표시
     차
     1        v_screening_display,               결론·종합 의견·수상·자격 의견 넣음 (PII 마 요약
     서류       screening_decisions                ·업무 가능성, 담당관 1차 결정, 스킹 뒤) 한
                                                 하드 필터 비고                    줄
     이력       masking.resume_tech_for_judge():   가린 원문 행, banned 낱말 넣음 (가린 대조
     서        resume_skills(      보유기술
                                 ),                                  글)      문구
     기술       resume_essays '      기술수행경험
                                       '                                     는
                                                                             원문
     합격       handoff (hyde_talent ↔ TAL-02)     결핍 가치, 입사후포부·성격 요 넣음        비기
     후                                           약                           술
                                                                             칸




                                                                            Page 2 of 4
S3   종합 평가 TRD v0.2 확정본 (11-11)


     단계 읽는 곳                                     칸                      judge    입력 보고
                                                                                    서
                                                                                    표시
     코딩       coding_result, coding_review,      1·2·3번 점수(q3_scaled), 문     넣음 (점수 코딩
              coding_attempt                     항별 algo_type, 리뷰 품질 판 는 숫자로 칸
                                                 정                           만)     (3번
                                                 (quality_eval.level·reason,        점수
                                                 attempt_id → slot 1·2·3),          만,
                                                 critic 판정,                         1·2
                                                 weakness_summary                   번은
                                                                                    '상
                                                                                    세')
     화상       interview_turn (main·retry)        상황 카드·질문·답변, API 평가 넣음             문항
     ·본                                          의견(잘한 점·부족한 점)                     표
     질문
     화상       interview_turn (f1·f2)             질문·답변 원문               넣음 (금지     문항
     ·꼬                                                                 어 재검사      표
     리                                                                  통과분만)
     1·2

     화상       interview_eval (    꼬리, 온프레미스)     잘한 점·부족한 점             방어 검사 문항
     ·꼬                                                                 통과 문장만 표
     리                                                                            원문
     의견                                                                           (사
                                                                                  내
                                                                                  화면
                                                                                  만)
     화상       interview_eval, interview_result   문항 점수, 난이도 B·깊이 D,     넣음 (숫자) 화상
     ·점                                          repeat_capped,                   칸,
     수                                           tech_score, S2                   S2
                                                 recommendation                   추천
                                                                                  은
                                                                                  '상
                                                                                  세'
     화상       interview_eval (nontech)           화상 1·2번 비기술 의견         넣음        비기
     ·비                                                                           술
     기술                                                                           칸
     화상       interview_evidence →               판 청크), 역할
                                                 ( ,                    tier 0·3만 '상
     ·근       chunk_versions                                            원문, tier 세'
     거                                                                  1·2는 ID만




                                                                                   Page 3 of 4
S3   종합 평가 TRD v0.2 확정본 (11-11)


     단계 읽는 곳                                   칸                     입력 보고
                                                                  judge
                                                                        서
                                                                        표시
     인재       TAL-02     항목·행동지표 (키 조회, tier 0) 항목 ID·정의·행동지표     넣음    항목
     상                                                                  이름
     기준
     점수       v_final_ranking                  gate_pass,         gate_pass   확인
     기준                                        gate_coding_min,   만           필요
                                               coding_q3_grade
                                                        는
                                               (gate_tech
                                               hiring_policy)

     기록 context_batch, 감독 이벤트(FR-07), 맥락 평가, 얼굴 없음·여러 명,          안 넣음        참고
     용 장애 기록, flags                   끊김                          (FR-        칸
                                                                  08·FR-41)

     감정                           절
              interview_affect_* (6 )          표정 기반 5지표          안 넣음        참고
                                                                              칸·
                                                                              방사
                                                                              형
        빠진 단계(결시, 맥락 평가 실패 등)는 멈추지 않고 '없음'으로 flags에 기록한다.
        방어 검사를 통과 못 한 꼬리 문항은 '꼬리 n번: 기밀 포함으로 제외'로 표시하고 점수·주제·깊이만 넘
        긴다.
        judge 프롬프트 조립 함수는 tier 1·2 청크 본문이 들어가면 assert로 멈추고, 외부 전송 직전 프롬프
        트 전체에 banned 낱말을 다시 검사한다.
        judge가 꼬리 답변에서 끌어내는 것은 정답 여부가 아니라 인재상 행동 근거, 답변 사이 일관성, 이력
        서·코딩 설명과의 대조, 깊어질 때 구체성 변화다. 정답 판단은 S2 점수만 쓴다.




                                                                              Page 4 of 4
