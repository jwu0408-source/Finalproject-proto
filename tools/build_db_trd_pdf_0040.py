r"""DB TRD 확정본(migration 0040) PDF 생성 (0039판 생성기 build_db_trd_pdf.py 를 복사한 새 파일). 내용 원본은 impl_pkg/spec/60_db_trd.md(글 덤프)이고, 이 스크립트는 같은 내용을 표·절로 다시 짜서 HTML → Edge headless PDF로 만든다.
  C:\big21\interview\.venv-app\Scripts\python.exe -X utf8 C:\big21\interview\tools\build_db_trd_pdf_0040.py
숫자(표·뷰·함수·트리거 수)는 개발 DB에서 읽어 쓴다. 출력: C:\big21\interview\DB TRD 확정본 — 면접 시스템 (migration 0040).pdf (이전 판 PDF·원본 스크립트는 건드리지 않는다)
"""
import subprocess
from html import escape as e
from pathlib import Path

import psycopg

OUT = Path(r"C:\big21\interview")
NAME = "DB TRD 확정본 — 면접 시스템 (migration 0040)"
con = psycopg.connect("postgresql://postgres:1234@127.0.0.1:5432/postgres")
ver = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
q = lambda sql: con.execute(sql).fetchone()[0]                      # noqa: E731
N_TAB = q("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind IN ('r','p') AND c.relname NOT LIKE 'checkpoint%' AND c.relname<>'alembic_version'")
N_VIEW = q("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind='v'")
N_FUNC = q("SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.prokind='f' AND p.prorettype<>'trigger'::regtype AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid=p.oid AND d.deptype='e')")
N_TRIG = q("SELECT count(*) FROM pg_trigger g JOIN pg_class c ON c.oid=g.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND NOT g.tgisinternal")
assert ver == "0040", ver

H = []
add = H.append


def sec(title):
    add(f"<h2>{e(title)}</h2>")


def p(t, cls=""):
    add(f"<p class='{cls}'>{t}</p>")


def ul(items):
    add("<ul>" + "".join(f"<li>{t}</li>" for t in items) + "</ul>")


def tbl(head, rows, widths=None):
    cg = "<colgroup>" + "".join(f"<col style='width:{w}'>" for w in widths) + "</colgroup>" if widths else ""
    add("<table>" + cg + "<tr>" + "".join(f"<th>{t}</th>" for t in head) + "</tr>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</table>")


c = lambda s: f"<code>{e(s)}</code>"                               # noqa: E731

add(f"<h1>{e(NAME)}</h1><div class='sub'>원본 2026-11-11 · 0032~0040 반영 2026-11-17 · 편집 원본 impl_pkg/spec/60_db_trd.md</div>")
add("<div class='note'><b>이 판의 바뀐 곳</b> — 0031판 내용을 유지하고 0032~0040에서 바뀐 부분을 고쳤습니다: ‘0031 이후 변경’ 표, 지원자 계정·문의·구글 가입 절, 담당관 로그인·메일 절, 응시 기간·접속 신호·장치 점검과 글로 답하기, 화상 문항 칸, 정책 값, 처리 작업, 거부 규칙, 규모.</div>")

sec("개요")
p("정돌테크 면접 시스템의 데이터는 Postgres 하나에 담깁니다. 표(RDB)와 벡터(pgvector)가 같은 DB에 있어, 검색 근거·평가·결정을 FK로 직접 묶습니다. 이 문서는 migration 0040 기준 확정된 내용만 담습니다. 바뀐 결정의 이력은 DB TRD 원본의 [대체됨] 표시에 남아 있습니다.")
tbl(["항목", "내용"], [
    ["범위", "단일 회사(정돌테크) 프로토타입. 회사(테넌트) 칸 없음"],
    ["환경", "Docker pgvector/pgvector:pg17 · Python 3.12 · psycopg3 · Alembic(" + c("sql/NNNN_*.sql") + " + " + c("NNNN_down.sql") + ")"],
    ["규모", f"테이블 {N_TAB} · 뷰 {N_VIEW} · 함수 {N_FUNC}(트리거 함수 제외) · 트리거 {N_TRIG} (테이블은 LangGraph 체크포인트 4개·alembic_version 제외)"],
    ["벡터", "bge-m3 1024차원, HNSW(코사인, m 16 · ef_construction 64) — " + c("doc_chunks.embedding") + " · " + c("resume_text_units.embedding")],
], ["16%", "84%"])

sec("역할 원칙")
ul(["판단 = 사람(담당관). 사람 판단은 <b>1차 합격 선택과 최종 선발 두 곳</b>.",
    "DB 쓰기·상태 변경 = 코드(LangGraph 노드). DB는 트리거·CHECK로 규칙을 한 번 더 막음.",
    "글 = LLM. 출력은 코드 검사 뒤 저장.",
    "사람·시스템 결정, 보고서, 순위 판, 코퍼스 판은 쌓기만 하고 고치지 않음.",
    "기간·기준 값은 DB 한 곳(" + c("hiring_policy") + " · " + c("gate_coding_by_grade") + ")에 두고 코드에 적지 않음.",
    "tier 1·2 기밀 문서는 온프레미스 LLM만. 외부 API 호출 여부는 뷰로 항상 점검."])

sec("0031 이후 변경 (0032~0040)")
tbl(["번호", "내용", "표·칸·규칙"], [
    ["0032", "1차 합격 뒤 화상 1·2번 입력", c("handoff") + " (지원 건당 1행, 같은 키로 덮어씀). HANDOFF_BEFORE_PASS · HANDOFF_KEY_CHANGE"],
    ["0033", "보충 질문과 ‘확정 아님’", c("interview_turn.kind") + " supp · " + c("supp_of") + ", " + c("interview_result.provisional") + " · " + c("provisional_reason")],
    ["0034", "지원자 계정·지원서 수정·문의·동의", "applicant_accounts · applicant_sessions · inquiries · applicant_consents, resumes.updated_at, resume_editable() · RESUME_EDIT_CLOSED"],
    ["0035", "응시 기간·연장 기록·응시 중 오류", "job_postings.exam_from · source, exam_window_log, extend_close_at() · exam_start_state() · exam_last_start_at() · invite_expiry() 새 정의, hiring_policy.expected_minutes, coding_session.error_at · error_note, v_exam_system_failure"],
    ["0036", "응시 접속 신호", "exam_heartbeat, v_posting_close_due.last_seen_at"],
    ["0037", "인식 글 확인·수정, 글로 답하기", "interview_turn.answer_source · answer_raw · answer_edit_ratio · answer_input_ms, v_interview_answer_review (새 표 없음)"],
    ["0038", "담당관 로그인·메일 발송 기록", "staff_accounts · staff_sessions · mail_log (쌓기만, MAIL_LOG_APPEND_ONLY)"],
    ["0039", "공고 발표일·코딩 언어·시간, 문제 내리기 사유", "job_postings.announce_on · coding_minutes(기본 90, 10~300) · coding_langs(기본 python·java) + 지원자가 생기면 잠금(POSTING_CODING_LOCKED), coding_problem.retired_at · retired_by · retire_reason (재가입 제한은 만들지 않음)"],
    ["0040", "구글 가입·로그인", "applicant_social_identities (구글 고유 ID만, 토큰·프로필 없음), applicant_accounts.password_hash · phone NULL 허용 (구글 전용 계정·가입 직후 연락처 입력 전)"],
], ["8%", "28%", "64%"])
p("공통 규칙: 새 표·칸에 데이터가 있으면 되돌리기(" + c("NNNN_down.sql") + ")가 " + c("DOWN_NNNN_HAS_DATA") + "로 막습니다.", "mute")

sec("전체 흐름과 상태 전이")
p("지원 건 상태는 허용된 전이만 갈 수 있고(" + c("status_transitions") + " + 트리거), 사람의 판단은 1차 합격과 최종 선발 두 곳뿐입니다. 상태는 11개이고 담당관 결정은 2곳입니다.")
tbl(["다음 상태", "DB가 확인하는 조건"], [
    [c("screen_passed") + " · " + c("screen_rejected"), "최근 1차 결정이 pass · reject"],
    [c("invite_sent"), "살아 있는 응시 안내가 있음"],
    [c("coding"), "응시 기한 안"],
    [c("no_show"), "응시 기한이 지남(안내 발송됨) 또는 공고가 닫힘(코딩·화상 중 — 접속 신호가 끊겼거나 기간 끝 뒤 추가 시간을 넘김)"],
    [c("report_ready"), "종합 보고서가 있음"],
    [c("final_pass") + " · " + c("final_fail"), "최근 최종 결정이 pass · reject"],
], ["26%", "74%"])
p("새 지원 건은 submitted로만 들어오고, 불합격·불참이 되면 보관 기한(" + c("retain_until") + ", 3일)이 자동으로 채워집니다.")

sec("테이블 묶음")
p(f"테이블 {N_TAB}개는 10개 묶음으로 나뉩니다. 모든 단계 기록은 지원 건(" + c("applications.application_id") + ")에 이어집니다. 칸·타입·CHECK·트리거는 ERD 페이지에 있습니다.")
tbl(["묶음", "테이블", "역할"], [
    ["공고·기준", "job_families, job_postings, posting_skills, job_descriptions, skills, skill_aliases, skill_field_map, rubrics, prompt_contexts, algo_type, grade_allowed_type", "공고(직군·레벨·필수 언어·경력 범위·HRQ·제품·모집 인원·마감·<b>응시 기간 exam_from·출처 source·발표일 announce_on·코딩 언어·시간</b>), 기술 사전, 루브릭, 알고리즘 유형 18개·등급별 허용"],
    ["지원자·이력서", "candidates, candidate_pii, applications, resumes, resume_careers, resume_educations, resume_projects, resume_awards, resume_certs, resume_trainings, resume_essays, resume_skills, resume_skill_items, resume_text_units, <b>handoff</b>", "개인정보는 candidate_pii로 분리. 서술 칸은 resume_text_units(100자 넘으면 요약 → 벡터). handoff(0032) = 1차 합격 뒤 화상 1·2번 입력"],
    ["지원자 계정·문의·동의 (0034 · 0040)", "applicant_accounts, applicant_sessions, applicant_social_identities, inquiries, applicant_consents", "계정·세션(비밀번호·토큰은 해시만), 구글 간편 가입 연결(0040, 구글 고유 ID만), 문의, 동의 기록"],
    ["담당관 계정·메일 (0038)", "staff_accounts, staff_sessions, mail_log", "담당관 계정·세션(비밀번호·토큰은 해시만), 메일 발송 기록(본문·링크·전체 주소 없음)"],
    ["회사 문서·검색", "company_docs, doc_chunks, corpus_versions, chunk_versions, retrieval_pairs", "doc_chunks = 활성 판(검색), chunk_versions = 판별 보관(기록 근거), retrieval_pairs = 검색 짝"],
    ["1차 서류 평가", "screening_filters, screening_evaluations, screening_labels, screening_similarity_opinions, screening_dept_matches, resume_evidence, resume_similarity", "하드 필터 비고, AI 요건 라벨·결론, 검색 근거·유사도 (점수 칸 없음)"],
    ["결정·상태·안내", "status_transitions, screening_decisions, final_decisions, hiring_policy, gate_coding_by_grade, coding_invite, device_check, applicant_notice, <b>exam_window_log, exam_heartbeat</b>", "허용 전이, 담당관·시스템 결정, 정책 값, 응시 안내·장치 점검·지원자 안내, 응시 기간 연장 기록, 접속 신호"],
    ["코딩 테스트", "coding_session, coding_problem, coding_wrong_code, coding_case, coding_attempt, coding_submission, coding_review, coding_result", "문제 판본·오답·채점 표본, 배정·제출·리뷰, 응시 결과"],
    ["화상 면접", "interview_session, interview_turn, interview_evidence, interview_eval, interview_result, interview_llm_call, interview_context_eval", "세션·문항·근거·평가·결과, LLM 호출 감사"],
    ["종합·순위·감정 참고", "final_report, final_report_ref, final_report_llm_call, rank_comparison, llm_ranking_run, llm_ranking, interview_affect_run, interview_affect, interview_affect_value, interview_affect_pad, interview_affect_trait, affect_note, affect_axis, pad_map_version, pad_map, trait_formula_version", "S3 보고서·근거·LLM 감사, LLM 순위, 감정 참고 수치"],
], ["15%", "47%", "38%"])
p(c("schedules") + " · " + c("schedule_changes") + "(날짜 입력 일정) 2개는 기록 보관용으로만 남아 있고 쓰지 않습니다.", "mute")

sec("회사 문서·코퍼스·검색")
p("코퍼스는 corpus_v3_1110b 19개 파일(366문서·2,154섹션)이고, 문서 메타데이터와 벡터가 같은 행에 있어 필터와 벡터 검색을 SQL 한 번에 겁니다. 검색은 " + c("v_search_chunks") + " 뷰로 합니다.")
ul(["<b>문서 단위</b>(company_docs): doc_id·title, doc_type(incident·unit_code·criteria·project·research·open_issue·test_result·notice·talent), tier, disclosure(public·abstract·internal), status, stages(1차·2차), topic, paired_doc(공개판 ↔ 상세판), version·is_active.",
    "<b>청크 단위</b>(doc_chunks): sec·heading, topic, dept(팀, 여러 개), level(신입·주니어·시니어), ct_band(코딩 난이도 구간), related(관련 문서), forbid(밖으로 나가면 안 되는 낱말), algo(알고리즘 유형 키), chunk_text·embed_text(문서 제목 > 섹션 제목 + 본문), embedding, embed_model."])
tbl(["기준", "값"], [
    ["tier", "0 공통 기준 · 1·2 기밀(온프레미스만) · 3 공개. tier 4는 적재 거부"],
    ["1차(외부 LLM) 노출", "tier 3 85문서(564섹션) + stages에 1차가 있는 tier 0 19문서(243섹션)"],
    ["제품 topic", "MED 루미스캔 · DRN 스카이패스 · FAC 팩토리워치 · TKT 줄서기 · PAY 페이셈 · CSB 말동무 · COMMON"],
    ["팀 dept", "AI · BE · FE · EMB · DATA (job_families)"],
    ["부서", "HRQ(팀 × 사업부, 17번 부서인력요청서) → 공고 hrq_doc"],
], ["22%", "78%"])
p("코퍼스 판: 적재는 " + c("load_docs --corpus-version <이름>") + "으로 하고, 판 이름은 필수·중복 불가입니다. 적재 뒤 " + c("snapshot_corpus()") + "가 청크를 chunk_versions에 쌓고(고치지 않음), 활성 판은 하나입니다. 1차·화상·종합의 근거는 모두 (판, 청크)를 가리켜, 문서가 바뀌어도 그때 본 글을 다시 볼 수 있습니다.")
add("<h3>검색 짝 (retrieval_pairs, 사용 중 12개)</h3>")
tbl(["단계", "짝", "대상", "방식"], [
    ["1차", "strength_vs_jdcheck", "CRT-JDC-‹공고 직군› (criteria, tier 0)", "hybrid 상위 5"],
    ["1차", "resume_vs_hrq", "‹공고 HRQ› (s2 제외)", "hybrid 상위 5"],
    ["1차", "tech_vs_hrq_req", "‹공고 HRQ› 요건 → 그 지원자 이력서 (s2 제외)", "designated 30"],
    ["1차", "project_vs_project · tech_vs_project", "project, tier 3 (dept·level 필터)", "hybrid 상위 3"],
    ["1차", "tech_vs_incident", "incident 공개판, tier 3", "hybrid 상위 3"],
    ["합격 후", "hyde_talent", "TAL-02 (인재상)", "HyDE 상위 3"],
    ["화상", "video_main", "project·incident, tier 3 (topic·dept·ct_band)", "hybrid 상위 3"],
    ["화상", "video_f1", "incident·open_issue·project·test_result, tier 2 (topic·dept)", "hybrid 상위 3"],
    ["화상", "video_f2", "research·project, tier 1 (topic)", "hybrid 상위 3"],
    ["화상", "video_card · video_talent", "CRT-CARD-% · TAL-02 (tier 0)", "designated 3·5"],
], ["9%", "27%", "46%", "18%"])
p("hybrid = BM25 + 벡터를 RRF로 합침(BM25는 검색 코드, DB에는 순위·rrf_score만 저장). 재정렬은 점수만 붙이고 순서는 RRF를 따릅니다. HNSW 조정·양자화는 구현 뒤 측정하고 정합니다.", "mute")

sec("1차 서류")
p("1차는 지원 마감(" + c("apply_until") + ") 뒤 일괄로 돌고, 점수·자동 탈락 없이 담당관 결정으로만 다음 단계가 열립니다.")
ul(["<b>하드 필터</b>(SQL, screening_filters): 필수 언어({python}·{java}·{python, java})와 IT 관련 경력 구간(신입 0~23 · 주니어 24~59 · 시니어 60~개월)을 봅니다. 맞지 않아도 상태는 submitted 그대로이고, note에 “필수 요건 없음: java”, “관련 경력 N개월 — 공고 범위와 다름”, “미판정 경력 — 면접관 확인”을 남깁니다.",
    "<b>AI 평가</b>(screening_evaluations · screening_labels): 요건 = 공고 HRQ 요건 항목(v_posting_requirements, 필수·우대). 요건별 라벨 + 근거 인용 + AI 결론(참고) recommend·not_recommend·hold(+이유), NULL = 실패. 화면 conclusion_display = 추천·비추천·빈칸(hold·NULL), 원값은 상세 칸.",
    "<b>근거</b>(resume_evidence · resume_similarity): 이력서 단위 ↔ (코퍼스 판, 청크), 짝 이름, BM25·벡터 순위와 RRF 점수. 1차 짝에는 tier 1·2 청크가 들어갈 수 없음.",
    "<b>담당관 결정</b>(screening_decisions, 쌓기만): submitted일 때만 pass·reject·hold. 최근 결정이 pass면 screen_passed, reject면 screen_rejected. hold는 submitted에 머물고, 3일이 지나면 시스템이 system:hold_expired reject를 넣어 자동 불합격합니다.",
    "<b>합격 후 단계</b>: 포부·성격 서술(phase = post_pass)은 1차 합격(최근 결정 pass) 뒤에만 적재되고, hyde_talent 검색이 열립니다. 끝나면 coding_waiting."])
p("이력서 서술 칸은 100자를 넘으면 요약해 벡터로 넣고, 요약이 두 번 실패하면 원문을 씁니다. 개인정보는 candidate_pii에만 두고, LLM에는 가린 글만 보냅니다. <b>이력서 접수 검사</b>: 반복되는 머리글·바닥글은 추출 전에 지우고, 비어 있는 영역은 접수를 막지 않고 ‘기재 없음’(SECTION_EMPTY)으로 표시만 합니다(판단은 담당관).", "mute")

sec("지원자 계정·지원서 수정·문의·구글 가입 (0034 · 0040)")
p("지원은 로그인한 계정으로만 합니다(설정 " + c("accounts.apply_requires_login") + "). 같은 사람이 같은 공고에 두 번 지원하는 것만 막습니다(" + c("UNIQUE(candidate_id, posting_code)") + "). 다른 공고 지원은 막지 않습니다.")
tbl(["표", "확정 내용"], [
    ["applicant_accounts", "이메일(대소문자 구분 없이 유일) · scrypt 해시 · 이름 · 연락처, candidate_id(첫 지원 때 연결). 탈퇴하면 개인 칸을 지우고 이메일을 풀어 줌. <b>0040: password_hash · phone은 NULL 허용</b> — password_hash NULL = 구글 전용 계정(비밀번호 로그인 불가), phone NULL = 구글 가입 뒤 아직 입력 전(입력 전에는 지원 불가, 코드가 막음). 빈 글 금지 CHECK는 그대로"],
    ["applicant_sessions", "세션 토큰은 sha256 해시만 저장, 만료"],
    ["applicant_social_identities", "<b>0040</b> 구글 가입·로그인 연결. PK (account_id, provider) = 계정당 제공사별 하나(provider는 google만), UNIQUE (provider, provider_subject) = 같은 구글 계정은 한 지원자 계정에만. 구글 사용자 고유 ID(sub)만 저장하고 토큰·프로필 사진·이메일은 저장하지 않음(이메일은 바뀔 수 있어 열쇠로 쓰지 않음). 계정이 지워지면 함께 지워지고, 탈퇴하면 코드가 이 행을 지움"],
    ["inquiries", "문의(device · system · other), 담당관 ‘처리 완료’ 표시(answered_by · answered_at). 상태·점수와 무관"],
    ["applicant_consents", "지원 건별 동의(privacy · overseas · audio · ai_eval · face_match · affect). 면접 시작 때 세션 동의 칸으로 복사"],
    ["지원서 수정", "resumes.updated_at + resume_editable() = 접수(submitted) 상태 · 접수 마감 전 · 1차 평가 시작 전. 마감·평가 시작 뒤에는 RESUME_EDIT_CLOSED"],
], ["24%", "76%"])

sec("담당관(관리자) 로그인·알림 메일 (0038)")
p("담당관은 <b>회사 내부 아이디·비밀번호</b>로 로그인합니다. 로그인 이메일은 …@….com 형태이고(허용 도메인은 설정 " + c("staff.allowed_domains") + "), 계정은 관리 명령(" + c("tools/staff_account.py") + ")으로만 만듭니다 — 가입 화면·2단계 인증·승인은 없습니다. 결정자 기록(decided_by 등)에는 로그인 이메일이 들어갑니다. 지원자 계정과 표·쿠키(" + c("ad_session") + ")를 나눕니다.")
tbl(["표", "확정 내용"], [
    ["staff_accounts", "login_email(대소문자 구분 없이 유일, …@….com) · scrypt 해시 · 이름 · active(false면 로그인만 막음, 기록은 그대로)"],
    ["staff_sessions", "세션 토큰은 sha256 해시만 저장, 만료"],
    ["mail_log", "메일 발송 시도 기록: kind(invite · reject · hold · no_show), status(sent · outbox · failed), backend, 가린 주소, 오류 코드, 보낸 담당관. 쌓기만. 본문·링크·토큰·전체 주소는 남기지 않음"],
], ["22%", "78%"])
ul(["알림은 <b>메일로 발송</b>합니다(응시 안내, 불합격·보류·불참 안내). 본문에 점수·AI 근거를 넣지 않습니다. SMTP 접속 정보는 환경변수(.env)에서만 읽고, 설정이 없으면 파일 발신함에만 저장하고 실제로는 나가지 않습니다(status outbox).",
    "안내 기록(applicant_notice)은 <b>실제로 발송된 경우(sent)에만</b> 쌓습니다. 메일 실패는 응시 안내 발송(상태 invite_sent)과 결정을 되돌리지 않습니다."])
sec("응시 안내·코딩 테스트")
p("담당관이 웹에서 응시 안내를 한 번 보내고, 지원자는 기한 안에 한 접속으로 코딩과 화상을 이어서 봅니다. 날짜 예약은 없습니다.")
add("<h3>응시 안내 (coding_invite)</h3>")
ul(["coding_waiting에서만 발송, 지원 건당 1회(재발송 없음). 발송자·발송 시각을 남기고 상태는 invite_sent. 링크 토큰은 해시만 저장. 발송 시각·만료·토큰은 고치지 않음.",
    "<b>응시 기한</b> = 응시 기간(exam_from)이 있으면 min(전형 마감, 담당관이 공고를 닫은 시각), 없으면 min(발송 + 7일, 전형 마감, 담당관이 공고를 닫은 시각) — " + c("invite_expiry()") + ". 기한 시각부터 접속 불가. 닫힌 공고에는 안내를 보낼 수 없음.",
    "기한 안 미응시 = no_show. 공고가 닫힌 뒤 코딩·화상 중 멈춘 건도 no_show(접속 신호가 설정 시간 없거나 기간 끝 뒤 추가 시간을 넘긴 건).",
    "<b>응시 기간(0035)</b>: 공고에 exam_from이 있으면 그 기간 안에서만 응시합니다(전형 마감 close_at = 기간 끝). 시작 전 접속은 링크를 쓰지 않고 거절(" + c("exam_start_state()") + " = ok · not_yet · too_late · expired · revoked), 마지막 시작 시각 = 기한 − hiring_policy.expected_minutes(150, 잠정)(" + c("exam_last_start_at()") + "). 기간 끝은 <b>늘리는 것만</b> 되고(EXAM_WINDOW_EXTEND_ONLY) 같은 트랜잭션에 exam_window_log(이전·새 마감·담당관·사유)가 있어야 하며, 안내가 나간 뒤에는 exam_from을 고칠 수 없습니다(EXAM_FROM_LOCKED).",
    "<b>응시 접속 신호(0036)</b>: exam_heartbeat(지원 건당 1행, phase coding · interview, last_seen_at)를 화면이 30초마다 갱신합니다. 끊김·추가 시간 판정에만 쓰고 점수·상태와 무관합니다.",
    "<b>장치 점검</b>(device_check) = 화상 직전, 링크당 최대 3회. 점검마다 (try_no, ok, detail{camera · mic · identity})를 남기고, <b>카메라·본인 확인은 통과하고 마이크만 3회 실패하면 글로 답하기(E-06)를 승인 없이 허용</b>합니다(서버가 이 기록으로 판정). 카메라·본인 확인 실패 뒤 조치는 고객사 운영 몫."])
add("<h3>코딩 테스트</h3>")
tbl(["표", "확정 내용"], [
    ["coding_session", "지원 건당 1개. invite_sent(기한 안 링크)·coding에서만 생성. graph_thread_id · graph_version. 응시 중 서버 오류는 error_at · error_note(0035)"],
    ["coding_problem", "(problem_id, version) 판본 행. slot 1·2·3, grade L1~L5, type = algo_type, mode stdin·func, origin ai_written·ai_revised·ai_live, status draft → validated → approved → retired. 1·2번은 API가 만들고 approved_by = 'system:auto'"],
    ["coding_wrong_code · coding_case", "1·2번을 validated로 올리려면 오답 2개 이상, 채점 표본 5×20, 모든 오답이 표본에서 걸려야 함. 시험에 쓰인 판본은 고칠 수 없음(retired만)"],
    ["coding_attempt", "슬롯이 맞고 approved(ai_live는 validated도)만 배정. 1·2번 유형 겹침 없음. 3번 배정 문제 등급 = coding_result.q3_grade"],
    ["coding_submission · coding_review", "코드 원문(note ≤ 1500자), 문항별 리뷰·품질 판정(quality_eval)"],
    ["coding_result", "q1·q2_partial, q3_scaled(= 등급 시작 + 40 × 통과율), q3_grade, related(tier 3 문서만), weakness_summary, interview_band(화상 시작 난이도)·band 산출 기록, nli_check, s1_trace"],
], ["24%", "76%"])
p("코딩 추천 기준(gate)은 3번 문제 등급별입니다: <b>L1 40 · L2 51 · L3·L4·L5 60</b>(gate_coding_by_grade). 등급별 최고점은 L1 40 · L2 55 · L3 70 · L4 85 · L5 100입니다.")

sec("화상 면접")
p("화상은 코딩에 이어 같은 접속에서 열리고, 문항마다 근거를 (코퍼스 판, 청크)로 남기며 tier 1·2 글이 들어간 호출은 온프레미스로만 보냅니다.")
tbl(["표", "확정 내용"], [
    ["interview_session", "지원 건당 1개, coding·interview에서만 생성. thread_id · graph_version · corpus_version(판), start_band · band_source(코딩 interview_band, 없으면 이력서 + ‘중’), topic_order, consent_api, settings(jsonb)"],
    ["interview_turn", "세션 + item. 비기술 q1·q2 / 기술 main·retry·f1·f2, 깊이 main 0 · retry 0~1 · f1 1 · f2 2, 문항별 난이도 band, min_tier, jdc_id(공고 직군 JD 목록은 비어 있을 수 있음), card_ids, fallback, checks·meta(jsonb), answer. <b>supp_of</b>(0033, 보충 질문이 대신하는 문항). <b>0037: answer_source(voice · text) · answer_raw(음성 인식 원본) · answer_edit_ratio(수정률) · answer_input_ms(글 입력 시간)</b>. answer는 지원자가 확정한 글이고 평가는 이 글만 읽음"],
    ["interview_evidence", "role question · gen · eval · card · talent, (판, 청크, 세션과 같은 판만). 청크는 그 문항 tier 1·2일 때만 min_tier ≤ tier"],
    ["interview_eval", "문항별 평가(잘한 점·부족한 점, 깊이·점수)"],
    ["interview_result", "tech_score(100점), <b>provisional · provisional_reason</b>(0033, 평가 못 한 문항이 있으면 ‘확정 아님’), recommendation recommend · extra_interview · not_recommend(S2 추천, 화면에서는 상세 칸만), final_route"],
    ["interview_llm_call", "호출 감사(provider · model · min_tier 등)"],
    ["interview_context_eval", "문맥 평가 기록"],
], ["22%", "78%"])
ul(["난이도 이동: 본 질문 < 40점이면 한 단계 낮춘 같은 주제 새 문서로 재질문(retry), 꼬리로 갈 때마다 한 단계 올림. 문항별 사용 밴드는 interview_turn에 남음.",
    "기밀 경로 점검: " + c("v_interview_confidential_external") + " = min_tier 1·2인데 provider가 ollama가 아닌 호출. <b>항상 0건</b>이어야 함.",
    "화상 검색 짝 5개는 앞 절의 검색 짝 표(video_main · f1 · f2 · card · talent).",
    "<b>답변 확인(0037)</b>: 음성은 서버 안에서 글로 바뀌고(녹음은 저장하지 않음) 지원자가 60초 안에 오인식을 고칩니다(공백·문장부호 제외 편집 거리 ÷ 원본 길이가 상한 이하). 확정한 글이 answer, 원본·수정률은 담당관 확인용(" + c("v_interview_answer_review") + ")이며 <b>점수·AI 추천·순위·judge에 쓰지 않습니다</b>. 글로 답함·수정률 높음은 담당관 화면 배지만.",
    "원본 영상은 저장하지 않습니다."])

sec("종합 평가·순위·예비 합격자·최종 결정")
p("<b>종합 점수는 없습니다.</b> 화면 점수는 코딩 3번 점수(q3_scaled)와 화상 tech_score를 따로 보여 주고, ‘AI 추천(참고)’은 S3 결론 하나입니다.")
add("<h3>종합 보고서 (final_report)</h3>")
ul(["지원 건당 1개, interview 상태에서만 넣고 넣은 뒤 고치지 않음. 화상 세션과 같은 코퍼스 판.",
    "status ok · delayed(judge 실패 = ‘보고서 지연’, 결론 없음), checks(확인 필요), judge(FinalJudge jsonb), conclusion recommend · extra_interview · not_recommend · hold + 이유, auto_hold, verify, flags, judge 호출 ≤ 3.",
    "근거 final_report_ref: src = turn(화상 문항) · coding(문항 1·2·3) · screening(1차 요건 ID) · resume_skill(resume_skills 행) · resume_essay(‘기술수행경험’). 그 지원 건 기록만 받음.",
    "LLM 호출 final_report_llm_call: judge · affect_agent(affect_agent는 ollama만). tier 1·2 외부 호출 점검 = v_final_confidential_external 0건.",
    "저장하면 상태 report_ready."])
p("추천 기준(gate_pass): 코딩 3번 q3_scaled ≥ 등급별 기준(L1 40 · L2 51 · L3~L5 60) <b>그리고</b> tech_score ≥ 70. 점수·등급이 없으면 미충족. v_final_ranking.gate_pass로 계산하고 코드는 이 칸을 읽음.")
add("<h3>순위 (v_final_ranking, 공고별, 저장하지 않는 뷰)</h3>")
ul(["recommend 중 LLM 최신 판에 있는 지원자 — LLM 순위(position) 순.", "recommend인데 아직 판에 없는 지원자 — ‘순위 대기’, 점수 순.", "그 밖(추가 면접·비추천·보류) — 점수 순(코딩 3번 ↓ → tech_score ↓ → 보고서 저장 시각 ↑)."])
p("LLM 순위는 rank_comparison(둘씩 비교, 묻는 순서 ab·ba 두 번, 쌓기만)과 llm_ranking_run · llm_ranking(갱신마다 새 판, source llm · score_fallback)에 남습니다. 비교·순위는 같은 공고의 recommend 지원자만. 점수 순은 score_rank 칸으로 함께 보여 줍니다.")
add("<h3>예비 합격자 (표시 라벨, 상태 아님)</h3>")
ul(["LLM 순위 상위 5명(preliminary_top).", "모자라면 충원: 추천 아님 그리고 (코딩 3번 > 75 또는 화상 > 75). 순서 = 보류 → 추가 면접 → 비추천, 같은 결론 안에서 gate_pass 먼저, 그다음 점수 순. L1~L3은 코딩 최고점이 75 이하라 화상 점수로만 들어옴.",
    "그래도 남으면 빈칸. 결론이 없는 보고서(지연)는 충원 대상 아님.", "칸: preliminary, preliminary_order, preliminary_reason(추천 / 충원 + 결론·gate·75 넘은 점수 종류)."])
add("<h3>최종 결정 (final_decisions, 쌓기만)</h3>")
ul(["report_ready 상태에서만, 그 지원 건 보고서(report_id)와 함께.",
    "공고 평가 완료 뒤에만: 공고가 닫혔고(전형 마감 지남 또는 담당관이 닫음) 응시 중(invite_sent · coding · interview)인 지원 건이 없어야 함.",
    "순위 확정 뒤에만: recommend가 없거나, 최신 순위 판이 확정 패스(finalize)이고 recommend 전원을 담고 있어야 함.",
    "결정할 때 그때의 순위·예비 여부·예비 이유 사본을 트리거가 남김. 담당관은 예비 밖 지원자도 고를 수 있음.",
    "최근 결정이 pass면 final_pass, reject면 final_fail. 보류는 3일 뒤 시스템 자동 불합격."])
p("화면 뷰: v_final_report_display(보고서 한 건, 감정 칸 없음), v_final_compare(공고별 나란히, 합산 칸 없음), v_posting_eval_status(공고별 진행·마감·평가 완료·순위 확정).", "mute")

sec("감정 참고")
p("감정은 얼굴(DeepFace, emotion만) 7감정을 PAD를 거쳐 표정 기반 지표 5개로 바꾼 참고 수치입니다. <b>점수·판정·AI 추천·순위·judge 입력에 쓰지 않고</b>, 감정 동의가 있고 기능이 켜져 있을 때만 저장합니다. 나이·성별·인종 추정은 하지 않습니다.")
tbl(["단계", "표", "값"], [
    ["세션", "interview_affect_run", "동의·켜짐·상태(done · failed · no_consent · disabled), 얼굴 모델·백엔드, 계산 판(pad_map_version · trait_formula_version, done이면 필수), affect_agent 상태·도구 ≤ 2회·LLM ≤ 3회"],
    ["문항", "interview_affect", "뽑은 프레임·얼굴 찾은 프레임, 표본 부족(low_sample)"],
    ["원값", "interview_affect_value", "문항 × 얼굴 7감정(angry · disgust · fear · happy · sad · surprise · neutral) 확률"],
    ["PAD", "interview_affect_pad", "문항별 P·A·D(−1~1) = Σ 확률 × 감정별 PAD 좌표"],
    ["지표", "interview_affect_trait", "문항별 자신감·안정감·긴장·개방성·열정(0~100)"],
    ["글", "affect_note", "affect_agent 설명. ‘거짓·진실·숨김·의도·정직’ 같은 해석 낱말은 DB가 거부"],
], ["10%", "27%", "63%"])
ul(["설정: affect_axis(kind emotion 7 · trait 5), pad_map_version(출처 필수) · pad_map(감정 7개 → P·A·D), trait_formula_version(지표 식 판). 값은 DB에만 두고 코드에 적지 않음.",
    "뷰: 방사형 = v_interview_affect_avg, 상세 = v_interview_emotion_avg · v_interview_affect_trait_z.",
    "격리: 감정 표를 읽는 뷰는 위 감정 뷰 3개뿐이고, 채점·보고서·비교·순위 뷰와 채점·judge가 읽는 표에는 감정 칸이 없음(테스트로 확인). affect_agent는 온프레미스(ollama)만."])

sec("정책 값·처리 작업·거부 규칙")
p("기간·기준 값은 두 표(" + c("hiring_policy") + " · " + c("gate_coding_by_grade") + ")에만 있고, 값을 바꾸면 다음 건부터 바로 반영됩니다.")
tbl(["값 (hiring_policy)", "현재"], [
    ["invite_days 응시 기한(응시 기간 없는 공고만)", "7일"], ["device_tries 장치 점검", "3회"], ["notice_days 불합격·보류·불참 안내", "3일 안"], ["hold_days 보류", "3일(지나면 자동 불합격)"],
    ["retain_days 불합격·불참 보관", "3일"], ["<b>expected_minutes 응시 예상 시간(0035)</b>", "150분 (잠정: 코딩 시험 시간 확인 필요)"], ["gate_tech 화상 추천 기준", "70점"],
    ["preliminary_top 예비 합격자", "공고별 5명"], ["fill_score_min 충원 기준", "75점 초과"], ["gate_coding_by_grade 코딩 3번 기준", "L1 40 · L2 51 · L3 60 · L4 60 · L5 60"],
], ["62%", "38%"])
add("<h3>처리 작업 (LangGraph 코드 노드가 하루 단위로 읽음. 예약 작업은 신호만, 상태 변경은 노드. LLM 호출 없음)</h3>")
tbl(["뷰", "대상", "처리"], [
    ["v_invite_expired", "기한 지난 응시 안내(장치 점검 실패 수 포함)", "no_show"],
    ["v_posting_close_due", "닫힌 공고에서 아직 응시 중인 건 (마지막 접속 신호 last_seen_at 포함, 0036)", "no_show"],
    ["v_hold_expired", "보류 3일 지남(1차·최종)", "system:hold_expired reject → screen_rejected · final_fail"],
    ["v_notice_due", "불합격·보류·불참 안내 대상(due_at · overdue)", "안내 후 applicant_notice 기록"],
    ["v_retention_due", "보관 기한 지남", "지원자 데이터 삭제"],
    ["<b>v_exam_system_failure</b> (0035)", "응시 중 서버 오류가 기록된 건", "담당관 화면 ‘시스템 장애로 중단’ 표시만(상태 그대로)"],
], ["24%", "44%", "32%"])
add("<h3>DB가 거부하는 규칙 (오류 코드는 메시지 앞에 붙음)</h3>")
tbl(["영역", "코드", "막는 것"], [
    ["상태", "STATUS_TRANSITION · STATUS_INSERT", "허용 전이 밖 변경, submitted 아닌 새 지원 건"],
    ["상태", "STATUS_NEEDS_DECISION · STATUS_NEEDS_INVITE · STATUS_NEEDS_REPORT", "결정·응시 안내·보고서 없이 다음 상태"],
    ["결정", "DECISION_APPEND_ONLY · DECISION_WRONG_STATUS · DECISION_STALE_REPORT · DECISION_OTHER_SESSION · DECISION_OTHER_EVALUATION", "결정 수정·삭제, 다른 단계·다른 지원 건 보고서·세션"],
    ["결정", "POSTING_EVAL_INCOMPLETE · POSTING_RANK_NOT_FINAL", "공고 평가 완료·순위 확정 전 최종 결정"],
    ["결정", "SYSTEM_DECISION · HOLD_NOT_EXPIRED", "system:hold_expired reject 밖 시스템 결정, 보류 3일 전 자동 불합격"],
    ["응시", "INVITE_WRONG_STATUS · INVITE_POSTING_CLOSED · INVITE_IMMUTABLE · INVITE_EXPIRED", "잘못된 상태·닫힌 공고에서 발송, 링크 수정, 기한 뒤 접속"],
    ["<b>응시 (0035)</b>", "EXAM_WINDOW_EXTEND_ONLY · EXAM_WINDOW_CLOSED · EXAM_WINDOW_LOG_REQUIRED · EXAM_WINDOW_LOG_APPEND_ONLY · EXAM_WINDOW_NO_CLOSE_AT · EXAM_FROM_LOCKED", "응시 기간 끝 줄이기, 마감 뒤 연장, 연장 기록 없는 연장, 연장 기록 수정, 안내 뒤 시작 시각 변경"],
    ["응시", "NO_SHOW_BEFORE_DEADLINE · NO_SHOW_POSTING_OPEN · DEVICE_TRIES · POSTING_CLOSE_IMMUTABLE", "기한·마감 전 불참 처리, 장치 점검 4회째, 공고 닫기 되돌리기"],
    ["코딩", "CODING_SESSION_STATUS · PROBLEM_USED · PROBLEM_WRONG_CODES · PROBLEM_GRADING_SET · PROBLEM_WRONG_NOT_KILLED", "상태 밖 세션, 쓰인 판본 수정, 검증 조건 미달"],
    ["코딩", "ATTEMPT_SLOT · ATTEMPT_NOT_APPROVED · ATTEMPT_SAME_TYPE · Q3_GRADE_MISMATCH · RESULT_RELATED_TIER · RESULT_ALGO_KEY", "배정 규칙, 3번 등급 불일치, 결과의 tier·유형키"],
    ["근거", "EVIDENCE_OUT_OF_SCOPE · EVIDENCE_OTHER_VERSION · EVIDENCE_ROUTE · CORPUS_NOT_ACTIVE · CHUNK_VERSION_IMMUTABLE", "1차 짝 밖 청크, 다른 판, tier 1·2 경로, 판 없이 기록, 판 보관 수정"],
    ["화상", "INTERVIEW_SESSION_STATUS", "coding·interview 밖 세션"],
    ["종합", "REPORT_IMMUTABLE · REPORT_WRONG_STATUS · REPORT_OTHER_SESSION · REPORT_REF_SCOPE", "보고서 수정, 상태·세션·근거 범위"],
    ["순위", "RANK_APPEND_ONLY · RANK_NOT_RECOMMEND", "비교·판 수정, recommend 아닌 지원자 비교"],
    ["감정", "AFFECT_NOT_ALLOWED · AFFECT_AXIS · AFFECT_VOICE_UNUSED", "동의·켜짐 없이 저장, 축 종류 잘못, 목소리·거리값"],
    ["메일 (0038)", "MAIL_LOG_APPEND_ONLY", "메일 발송 기록 수정·삭제"],
    ["공고 (0039)", "POSTING_CODING_LOCKED", "지원자가 생긴 공고의 코딩 언어·시간 변경"],
    ["적재", "FORBID_MISSING · PAIRED_DOC_INVALID · CORPUS_VERSION_EXISTS · POST_PASS_BEFORE_PASS", "금지어 누락, 짝 문서 오류, 판 이름 중복, 1차 합격 전 합격 후 적재"],
    ["<b>지원자 (0032·0034)</b>", "RESUME_EDIT_CLOSED · HANDOFF_BEFORE_PASS · HANDOFF_KEY_CHANGE", "접수 마감·1차 평가 시작 뒤 지원서 수정, 1차 합격 전 handoff, handoff 키 변경"],
], ["10%", "46%", "44%"])

sec("실행·검증·남은 것")
add("<pre>rem 새로 만들 때 (DB 내용을 전부 지움)\ndocker compose down -v\ndocker compose up -d\npip install -r requirements-db.txt\nalembic upgrade head\npython -m load.load_docs \"corpus\\*.md\" --corpus-version 1110b --embed bge-m3\npython -m load.load_context company_overview \"corpus_extra\\00_프롬프트_회사개요.md\"\npython -m load.load_resumes \"fixtures\\*.json\"\npython -m load.screen\n\nrem 판본만 올릴 때\nalembic upgrade head\npython -m load.load_docs \"corpus\\*.md\" --replace --corpus-version &lt;새 판&gt; --embed bge-m3</pre>")
ul(["코퍼스만 검사(DB에 쓰지 않음): " + c('python -m load.load_docs "corpus\\*.md" --check'), "판을 바꿔 적재해도 이전 기록은 옛 판을 가리킨 채 남습니다.", "bge-m3는 기본 CPU에서 돕니다(6GB GPU를 Ollama와 나눠 쓰지 않기 위해).",
    "<b>마이그레이션 적용 전에는 pg_dump 백업을 받고 성공을 확인한 뒤 적용합니다</b>(backup 폴더). migrations/versions에는 DB 세션이 만든 파일만 둡니다."])
p("<b>검증:</b> db_lab 테스트 74개(Postgres 17 + pgvector, 0040 시험 포함). 매 실행마다 전체 되돌리기·다시 올리기를 포함합니다.")
add("<h3>남은 것</h3>")
ul(["PAD 좌표표 값(문헌 출처)·지표 식 판 넣기 — 실험실", "공고 9개 실제 날짜(apply_until, 필요하면 close_at) — 담당관이 닫기 전에는 열린 공고", "최종 합격자·철회자 보관 기한 — 계정주",
    "현장 응시 기록 방식(기한 안이면 같은 링크) — 운영 규칙", "HNSW 조정·양자화 — 구현 뒤 측정", "담당관 계정 표(지금 결정자는 text)", "기술 사전 밖 표기 9개, is_relevant 판정 주체, GDE s3 언어 확인",
    "본인 확인(얼굴 대조) 결과 저장 구조 — 모델·일치 기준 결정 전 (얼굴 사진은 저장하지 않음)"])

CSS = """@page{size:A4;margin:14mm 13mm 16mm}*{box-sizing:border-box}body{font-family:'Malgun Gothic',sans-serif;font-size:10.5px;line-height:1.55;color:#1b1b2f;margin:0}
h1{font-size:22px;margin:0 0 2px}.sub{color:#6b6e85;margin-bottom:10px;font-size:10px}h2{font-size:15px;margin:20px 0 7px;padding:3px 0 4px;border-bottom:2px solid #3b3f8f;color:#262a4d;break-after:avoid}
h3{font-size:11.5px;margin:12px 0 4px;color:#3b3f8f;break-after:avoid}p{margin:5px 0}p.mute{color:#5d6075;font-size:10px}ul{margin:4px 0 6px;padding-left:17px}li{margin:2px 0}
table{width:100%;border-collapse:collapse;margin:6px 0 8px;table-layout:fixed;break-inside:auto}tr{break-inside:avoid}th{background:#eceefa;text-align:left;font-weight:700;color:#262a4d}
th,td{border:1px solid #c6c9df;padding:3.5px 6px;vertical-align:top;word-break:keep-all;overflow-wrap:anywhere}code{font-family:Consolas,'Malgun Gothic',monospace;font-size:9.4px;background:#f1f2fa;padding:0 3px;border-radius:3px}
pre{font-family:Consolas,'Malgun Gothic',monospace;font-size:9.4px;background:#f6f6fb;border:1px solid #dcdcee;border-radius:5px;padding:7px 9px;white-space:pre-wrap}
.note{background:#f3f0ff;border:1px solid #cfc8f5;border-radius:6px;padding:7px 11px;margin:8px 0 4px;font-size:10px}"""
html = f"<!doctype html><html lang='ko'><head><meta charset='utf-8'><title>{e(NAME)}</title><style>{CSS}</style></head><body>" + "".join(H) + "</body></html>"
h = OUT / "_db_trd_0040.html"
h.write_text(html, encoding="utf-8")
pdf = OUT / f"{NAME}.pdf"
subprocess.run([r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "--headless", "--disable-gpu", "--no-pdf-header-footer", f"--print-to-pdf={pdf}", h.as_uri()], check=True, capture_output=True, timeout=180)
h.unlink()
print(pdf.name, pdf.stat().st_size, "표", N_TAB, "뷰", N_VIEW, "함수", N_FUNC, "트리거", N_TRIG)
