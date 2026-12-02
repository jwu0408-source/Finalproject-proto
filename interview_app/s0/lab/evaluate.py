"""인사 도우미 LLM 평가 + 출력 검증 + 저장 (이력서 TRD v0.3 7절 6~10번 노드, 11.1, 11-08 D22~D27).

보내기 전 검사 (어기면 LLM을 부르지 않는다)
  BLIND_LEAK    : 프롬프트에 이름·연락처·주소·생년월일·학교 이름이 들어감
  LEAK_BLOCKED  : 넣은 회사 문서 중 tier 1·2가 있음 (1차는 tier 0·3만, 외부 API 경로)
받은 뒤 검사 (1회 다시 요청, 그래도 걸리면 verify_status='failed' = 자동 정리 실패, 결론 NULL)
  MISSING_REQ, UNKNOWN_LABEL, LABEL_QUOTE(충족·부분인데 인용 없음), QUOTE_NOT_FOUND(원문에 없는 인용),
  QUOTE_NEGATED(부정문을 충족·부분 근거로 씀), OPINION_VERDICT(결론 밖의 판정 문장), JSON_ERROR
결론 검사 (11-08 D22): 추천·비추천 = 근거(요건 ID + 이력서 원문) 2개 이상. 모자라면 1회 다시 요청,
  13:14 계정주: 추천 근거는 라벨 '충족' 요건에서만, 비추천 근거는 '부족'·'근거 없음' 요건에서만 (CONCLUSION_EVIDENCE_LABEL).
  13:37 계정주 추천 기준: 필수 전부 '충족' + (① 회사가 반기는 수상 wanted·직무 직접/기초 역량 또는 ② project_fit '높음')
    project_fit은 프로젝트 항목 검색이 BM25·벡터 모두 3위 안인 회사 프로젝트 청크만 (유사도 문턱 = 순위, 점수 값 아님).
    못 채우면 CONCLUSION_CRITERIA → 1회 재요청 → 그래도면 자동 보류.
  그래도 모자라면 결론만 보류(hold) + 이유로 바꾸고 평가는 통과 (CONCLUSION_DOWNGRADED). 보류는 이유 필수.
고쳐서 받는 것 (기록만): 근거 없음인데 인용 있음 → 인용 지움, 주지 않은 chunk_id·JDC ID → 지움, 모르는 루브릭 단계 → 비움
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from interview_app.s0.lab import requirements as reqmod
from interview_app.llm.providers import LLMError
from interview_app.s0.lab import masking

ROOT = Path(__file__).resolve().parent          # prompts/ 는 이 폴더 안
from interview_app.s0.lab.cfg import CONCLUSION_MIN_EVIDENCE, EVAL_PROMPT, FIT_MAX_RANK
PROMPT_VER = EVAL_PROMPT           # screening_hr_v6 (설정). v6 (11-08): 요건 = HRQ 요건 항목, JD 강점 요약, 수상 루브릭, 결론 3값. v5: 요건 = JD 체크리스트
FIELD_KO = {"project": "프로젝트", "tech_experience": "기술수행경험", "career_duty": "경력직무 상세",
            "skills": "보유기술", "motivation": "지원동기"}
LABELS = ("충족", "부분", "부족", "근거 없음")
CONCLUSION = {"추천": "recommend", "비추천": "not_recommend", "보류": "hold"}     # DB 0014 값
AWARD_LEVELS = ("직무 직접", "기초 역량", "성실성만", "관계없음")              # GDE-01 s7
WANTED_AWARD_LEVELS = {"직무 직접", "기초 역량"}                              # 13:37 추천 기준 ①
FIT_JUDGEMENTS = ("높음", "보통", "낮음")                                     # 13:37 추천 기준 ②
PROJECT_KINDS = ("project_vs_project", "tech_vs_project")
# 14:48 계정주: 담당자 화면 글에는 ID를 쓰지 않는다 (ID·검색 근거는 상세 화면). 걸리면 기록만 (치명 아님)
ADMIN_ID = re.compile(r"(?:PRJ|PUB|HRQ|JDC|INC|CRT|GDE|TAL)-[A-Z0-9][A-Z0-9-]*|#s\d+|\b(?:project|skills|career_duty|tech_experience|motivation)#\d+")
ADMIN_FIELDS = ("overall_opinion", "conclusion_reason")
HRQ_KINDS = ("resume_vs_hrq",)
STRENGTH_KINDS = ("strength_vs_jdcheck",)
B8_KIND = "tech_vs_hrq_req"
NEGATION = re.compile(r"(없습니다|없으며|없었|없다|않았|않습니다|않으며|못했|기재사항 없음)")
# 11-07 14:50 PC 실측: '순위' 낱말만으로 9명 중 8명이 걸림 (프롬프트 표의 '가장 높은 순위' 등을 그대로 씀),
# '뽑아'는 '뽑아낸'(추출)에도 걸림. 판정이 되는 꼴만 잡는다: 지원자에게 순위를 매기는 말, 뽑아야·뽑을 만.
# 11-08 D22: 결론 칸(conclusion·conclusion_reason)은 이 검사에서 뺀다. 다른 칸에서는 그대로 막는다.
VERDICT = re.compile(r"(추천|합격|탈락|뽑을\s*만|뽑아야|뽑는\s*(?:게|것이)|채용해야|채용을 권|배치해야|배치를 권|적합한 인재"
                     r"|\d+\s*점(?!검)|등급|순위를\s*(?:매기|매겨|정하|정해)|\d\s*순위|(?:지원자|후보자?)\s*(?:간\s*)?순위)")
# 결론 이유에도 점수·등급·합불은 쓰지 않는다 (추천·비추천만 허용)
REASON_BANNED = re.compile(r"(합격|불합격|탈락|\d+\s*점(?!검)|등급)")
# 11-07 PC 실측: 프롬프트가 'BM25 순위·벡터 순위'를 보여 주므로 LLM이 그 낱말을 그대로 쓴다 → 두 지원자 모두 RETRY.
# 검색 순위를 말하는 표현은 판정이 아니므로 검사 전에 지운다. 지원자에 대한 순위('순위를 매기면' 등)는 그대로 걸린다.
SEARCH_RANK = re.compile(r"(BM25|벡터|검색|재정렬|RRF|유사도|부서 탐색)\s*(?:결과\s*)?(?:·\s*\S+\s*)?(순위|\d+\s*위)")
# 계정주 11-13: 기술 용어로 쓴 '추천'(추천 모델·추천 시스템 등)은 판정 문장이 아니다. 앞뒤에 기술 명사가 붙은 '추천'만 판정 검사에서 뺀다.
# '추천합니다·추천드립니다·비추천' 같은 판정 형태는 그대로 걸린다. 이 규칙이 없으면 추천 시스템 경력 이력서의 평가가 OPINION_VERDICT로 실패한다.
_RECO_NOUN = r"(?:모델|시스템|엔진|알고리즘|서비스|기능|로직|API|피드|플랫폼|패턴|상품|콘텐츠|영상|영화|뉴스|광고|목록|리스트|서버|파이프라인|아키텍처|데이터|기법|방식|품질|정확도|랭킹|고도화|학습|실험)"
_RECO_HEAD = r"(?:상품|콘텐츠|영상|영화|뉴스|광고|도서|음악|맞춤|개인화|연관|친구|검색어|아이템|유저|사용자|영상|피드)"
TECH_RECO = re.compile(rf"(?:{_RECO_HEAD}\s*추천(?!\s*(?:합니다|드립|한다|할\s|함\b|해야|으로\s*(?:판단|분류|결론))))|(?:(?<!비)추천\s*{_RECO_NOUN})")
DEPT_NAME = {"BE": "백엔드", "AI": "AI", "FE": "프론트엔드", "EMB": "임베디드", "DATA": "데이터"}


# 계정주 11-16: 이력서 안의 '합격 기준·합격률·합격선'(시험·자격 설명)을 인용하면 OPINION_VERDICT로 평가가 실패했다. 명사로 붙은 꼴만 뺀다.
# '합격입니다·합격 추천·합격으로' 같은 판정 형태는 그대로 걸린다.
EXAM_TERM = re.compile(r"합격\s*(?:기준|률|선)")


def clean_for_verdict(t: str | None) -> str:
    """판정 낱말 검사 전에 정리: 검색 순위 표현, 기술 용어로 쓴 '추천', 시험 용어 '합격 기준'을 뺀다."""
    return EXAM_TERM.sub("", TECH_RECO.sub("", SEARCH_RANK.sub("", t or "")))


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip().strip("\"'“”‘’")


# ── 프롬프트 재료 ────────────────────────────────────────────────────────
def blind_resume(cur, app_id: int) -> tuple[str, list[str]]:
    """블라인드 이력서 본문과, 프롬프트에 있으면 안 되는 낱말 목록.
    11-07: 지원자가 서술 칸에 쓴 이름·학교·회사명·연락처도 모든 칸에서 가린다 (load/masking.py)."""
    cur.execute("SELECT resume_id FROM resumes WHERE application_id=%s", (app_id,))
    rid = cur.fetchone()[0]
    terms = masking.terms_for(cur, app_id)
    banned = [t for t, _ in terms if len(t) >= 3 or not t.isalpha()]   # 두 글자 이름은 가리되 검사에선 뺌(오탐)

    def m(x):
        return masking.apply(x, terms)[0]

    out = []
    cur.execute("SELECT company, role, months, summary_line, duty_detail FROM resume_careers WHERE resume_id=%s ORDER BY ord", (rid,))
    for comp, role, months, line, duty in cur.fetchall():
        out.append(f"[경력] {masking.company_token(terms, comp)} / {m(role)} / {months}개월\n- {m(line)}\n- 수행 직무: {m(duty)}")
    cur.execute("SELECT field_raw, skill_text_raw, description, is_empty FROM resume_skills WHERE resume_id=%s ORDER BY ord", (rid,))
    rows = [f"- {f}: {'기재사항 없음' if e else m(t)} — {m(d)}" for f, t, d, e in cur.fetchall()]
    if rows:
        out.append("[보유기술]\n" + "\n".join(rows))
    cur.execute("""SELECT title, start_date, end_date, team_size, motivation, env_raw, role, process_result, reflection
                   FROM resume_projects WHERE resume_id=%s ORDER BY ord""", (rid,))
    for t, s_, e, n, mot, env, role, proc, refl in cur.fetchall():
        out.append(f"[프로젝트] {m(t)} ({s_}~{e}, {n}명)\n- 동기/목표: {m(mot)}\n- 개발환경: {m(env)}\n"
                   f"- 담당역할: {m(role)}\n- 작업과정 및 성과: {m(proc)}\n- 느낀점: {m(refl)}")
    cur.execute("SELECT course, detail, start_ym, end_ym FROM resume_trainings WHERE resume_id=%s ORDER BY ord", (rid,))
    for c, d, s_, e in cur.fetchall():
        out.append(f"[교육] {m(c)} ({s_}~{e}) — {m(d)}")
    cur.execute("SELECT name, issuer, acquired_ym FROM resume_certs WHERE resume_id=%s ORDER BY ord", (rid,))
    for n, iss, ym in cur.fetchall():
        out.append(f"[자격증] {m(n)} / {m(iss)} / {ym}")
    cur.execute("SELECT name, issuer, description, award_ym FROM resume_awards WHERE resume_id=%s ORDER BY ord", (rid,))
    for n, iss, d, ym in cur.fetchall():
        out.append(f"[수상] {m(n)} / {m(iss)} / {ym} — 수상 내용: {m(d)}")
    cur.execute("SELECT item, body FROM resume_essays WHERE resume_id=%s AND item IN ('지원동기','기술수행경험') ORDER BY item DESC", (rid,))
    for item, body in cur.fetchall():          # 입사후포부·성격은 1차에 쓰지 않음 (합격 후 HyDE)
        out.append(f"[{item}]\n{m(body)}")
    return "\n\n".join(out), banned


def preferred_rows(text: str) -> list[tuple[str, str, str]]:
    """CRT-01 표의 행 → (PREF-n, 구분, 항목). 표 머리·구분선은 건너뛴다."""
    rows = []
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 2 and cells[0] and cells[0] not in ("구분",) and not set(cells[0]) <= set("-: "):
            if line.strip().startswith("|"):
                rows.append((f"PREF-{len(rows) + 1}", cells[0], cells[1]))
    return rows


def chunk(cur, doc_id: str, sec: str) -> tuple[str, str] | None:
    cur.execute("SELECT chunk_id, chunk_text FROM v_search_chunks WHERE doc_id=%s AND sec=%s", (doc_id, sec))
    return cur.fetchone()


def active_text(cur, sql: str, args=()) -> str | None:
    cur.execute(sql, args)
    r = cur.fetchone()
    return r[0] if r else None


def jd_from_jd01(table: str | None, job_family: str, level: str) -> str | None:
    """공고별 직무 기술서가 없을 때(TRD 20 §12 jd_from_JD-01): JD-01 s1 표에서 이 공고의 직군·레벨 한 줄을 돌려준다. 못 찾으면 None(기술서 없이 진행).
    표 모양: | 부서 | 신입 | 주니어 (2~5년) | 시니어 (5년 이상) |  / 행의 부서 칸이 '백엔드플랫폼팀 (BE)' 처럼 직군 코드로 끝난다. 정해진 코드 규칙이고 LLM은 관여하지 않는다."""
    rows = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in (table or "").splitlines() if ln.strip().startswith("|")]
    if len(rows) < 3 or not job_family or not level:
        return None
    col = next((i for i, h in enumerate(rows[0]) if h.startswith(level)), None)
    row = next((r for r in rows[2:] if r and r[0].endswith(f"({job_family})")), None)
    if col is None or row is None or col >= len(row) or not row[col]:
        return None
    return f"{row[0]} · {rows[0][col]} 직무 기준(공통 기준표 JD-01): {row[col]}"


def sim_lines(cur, app_id: int, cid: str, sim_items: dict, sim_ranks: dict | None = None) -> list[str]:
    """한 근거 청크의 이력서 항목별 검색 결과 (프롬프트용). B8 행은 '요건 → 이력서'에서 따로 보여 준다."""
    cur.execute("""SELECT query_kind, source_field, source_ord, bm25_rank, vec_rank, dense_mode, rerank_score
                   FROM resume_similarity WHERE application_id=%s AND chunk_id=%s AND query_kind <> %s
                   ORDER BY query_kind, source_field, source_ord""", (app_id, cid, B8_KIND))
    out = []
    for qk, f, o, bm, vec, mode, rs in cur.fetchall():
        item = f"{f}#{o}"
        sim_items.setdefault(cid, set()).add(item)
        if sim_ranks is not None and qk in PROJECT_KINDS:     # 업무 가능성 문턱 검사용 (가장 좋은 순위)
            old = sim_ranks.get((cid, item))
            cand = (bm or 99, vec or 99)
            sim_ranks[(cid, item)] = cand if not old or max(cand) < max(old) else old
        vtxt = f"{vec}위" if vec else "20위 밖"
        vtxt += "(대체 순위)" if mode == "standin" else ""
        strength = "" if rs is None else f" · 근거 매칭 강도 {rs:.2f}"
        out.append(f"  · {item}({FIELD_KO.get(f, f)}) [{qk}]: BM25 {f'{bm}위' if bm else '20위 밖'} · 벡터 {vtxt}{strength}")
    return out


def build_prompt(cur, app_id: int, ctx) -> dict:
    notes = []
    reqs, guidance = reqmod.load(cur, ctx.posting_code)
    req_chunks = {r.chunk_id for r in reqs}
    overview = active_text(cur, "SELECT body FROM prompt_contexts WHERE key='company_overview' AND is_active")
    jd = active_text(cur, "SELECT body FROM job_descriptions WHERE posting_code=%s AND is_active", (ctx.posting_code,))
    if not overview:
        notes.append("no_company_overview")
    cur.execute("SELECT title, career_level FROM job_postings WHERE posting_code=%s", (ctx.posting_code,))
    title, plevel = cur.fetchone()
    if not jd:                                            # 공고별 직무 기술서가 없으면 JD-01 s1 표의 직군·레벨 한 줄, 그것도 없으면 기술서 없이(TRD 20 §12)
        j1 = chunk(cur, "JD-01", "s1")
        jd = jd_from_jd01(j1[1] if j1 else None, ctx.job_family, plevel)
        notes.append("jd_from_JD-01" if jd else "no_job_description")
    s3 = chunk(cur, ctx.hrq_doc, "s3")                    # 비기술 요구 (라벨 없음)
    s4 = chunk(cur, ctx.hrq_doc, "s4")                    # 반기는 수상·자격
    gde = [chunk(cur, "GDE-01", s) for s in ("s4", "s5", "s7")]   # 수상 의견, 자격증 해석, 수상·자격 루브릭 (11-08 R2)
    crt = chunk(cur, "CRT-01", "s1")                      # 우대 항목 기준 (점수 없음, 표시만)
    prefs = preferred_rows(crt[1]) if crt else []
    awards_rules = "\n\n".join(f"({c[0]}) {c[1]}" for c in [s4, *gde] if c)
    if not (gde[2] if len(gde) > 2 else None):
        notes.append("no_award_rubric")
    # B8: 요건 → 이력서 가까운 항목
    cur.execute("""SELECT chunk_id, source_field, source_ord, bm25_rank, vec_rank, rrf_score FROM resume_similarity
                   WHERE application_id=%s AND query_kind=%s ORDER BY chunk_id, rrf_score DESC NULLS LAST""", (app_id, B8_KIND))
    near: dict[str, list[str]] = {}
    for cid, f, o, bm, vec, rrf_v in cur.fetchall():
        near.setdefault(cid, []).append(f"{f}#{o}({FIELD_KO.get(f, f)})")
    req_to_resume = "\n".join(f"- {r.req_id}: {', '.join(near.get(r.chunk_id, [])) or '가까운 항목 없음'}" for r in reqs)
    # 근거 묶음: HRQ / JD 강점 / 프로젝트 / 장애 회고. 같은 청크는 처음 나온 묶음에만 둔다.
    cur.execute("""SELECT e.query_kind, e.chunk_id, c.heading, c.chunk_text, c.tier, c.doc_type
                   FROM resume_evidence e JOIN v_search_chunks c USING (chunk_id)
                   JOIN retrieval_pairs rp ON rp.query_kind = e.query_kind
                   WHERE e.application_id=%s AND e.chunk_id IS NOT NULL AND rp.status = 'confirmed'
                     AND e.query_kind <> %s
                   ORDER BY e.query_kind, e.rank""", (app_id, B8_KIND))
    ev_rows, seen, sim_items, sim_ranks = cur.fetchall(), set(), {}, {}
    evidence = {"hrq": [], "strength": [], "project": [], "incident": []}
    jdc_ids: set[str] = set()
    for kind, cid, head, text, tier, dtype in ev_rows:
        if cid in seen:
            continue
        seen.add(cid)
        if kind in STRENGTH_KINDS:                         # 강점 요약: 항목 이름 + JD 문구만 (유사도 의견 대상 아님)
            jid = head.split(" ", 1)[0]
            jdc_ids.add(jid)
            evidence["strength"].append(f"- {jid} [{head}] {reqmod.line(text, 'JD 문구')}")
            continue
        group = "hrq" if kind in HRQ_KINDS else ("incident" if dtype == "incident" else "project")
        evidence[group].append(f"- chunk_id={cid} [{head}]\n  {text}\n" + "\n".join(sim_lines(cur, app_id, cid, sim_items, sim_ranks)))
    tiers = {r[4] for r in ev_rows}
    fit_ok = {k for k, (bm, vec) in sim_ranks.items() if k[1].startswith("project#")
              and bm <= FIT_MAX_RANK and vec <= FIT_MAX_RANK}            # 업무 가능성 후보 (프롬프트에 목록으로 준다, 14:17)
    heads = {r[1]: r[2] for r in ev_rows}
    cur.execute("""SELECT 'project#' || p.ord, p.title FROM resume_projects p
                   JOIN resumes r USING (resume_id) WHERE r.application_id = %s""", (app_id,))
    titles = dict(cur.fetchall())
    nontech_ids = {s3[0]} if s3 else set()
    nontech = f"({s3[0]}) {s3[1]}" if s3 else "-"
    injected = seen | req_chunks | nontech_ids | {c[0] for c in [s4, *gde, crt] if c}
    resume, banned = blind_resume(cur, app_id)
    tmpl = (ROOT / "prompts" / f"{PROMPT_VER}.md").read_text(encoding="utf-8").split("-->", 1)[1]
    system_t, user_t = tmpl.split("[USER]")
    fill = dict(
        dept_name=DEPT_NAME.get(ctx.job_family, ctx.job_family), hrq_doc=ctx.hrq_doc, level=ctx.level,
        company_overview=overview or "(등록된 회사·서비스 개요 없음)",
        posting_line=f"{ctx.posting_code} {title} / 모집 레벨 {plevel}",
        job_description=jd or "(등록된 직무 기술서 없음)",
        requirements="\n".join(f"- {r.req_id} [{reqmod.KIND_KO[r.kind]}] {r.text}" for r in reqs),
        jd_doc=f"CRT-JDC-{ctx.job_family}",
        guidance="\n".join(f"- {g}" for g in guidance) or "-",
        req_to_resume=req_to_resume or "-",
        nontech=nontech,
        awards_rules=awards_rules or "-",
        preferred="\n".join(f"- {pid} [{kind}] {text}" for pid, kind, text in prefs) or "(우대 항목 기준 없음)",
        evidence_hrq="\n".join(evidence["hrq"]) or "(검색된 근거 없음)",
        evidence_strength="\n".join(evidence["strength"]) or "(검색된 근거 없음)",
        evidence_project="\n".join(evidence["project"]) or "(검색된 근거 없음)",
        fit_allowed="\n".join(f"- {c} ↔ {i} (회사 프로젝트: {heads.get(c, '')} / 지원자 프로젝트: {titles.get(i, '')})"
                              for c, i in sorted(fit_ok)) or "없음",
        evidence_incident="\n".join(evidence["incident"]) or "(검색된 근거 없음)",
        resume=resume)
    return {"system": system_t.replace("[SYSTEM]", "").strip().format(**fill), "user": user_t.strip().format(**fill),
            "reqs": reqs, "injected": injected, "tiers": tiers, "sim_items": sim_items, "jdc_ids": jdc_ids,
            "fit_ok": fit_ok,
            "resume": resume, "banned": banned, "notes": notes,
            "prefs": {pid: (kind, text) for pid, kind, text in prefs}}


def preflight(p: dict) -> list[str]:
    text = p["system"] + p["user"]
    bad = [b for b in p["banned"] if b and len(b) >= 2 and b in text]
    issues = [f"BLIND_LEAK:{len(bad)}건"] if bad else []
    if p["tiers"] - {0, 3}:
        issues.append(f"LEAK_BLOCKED:tier {sorted(p['tiers'] - {0, 3})}")
    return issues


# ── 출력 검증 ────────────────────────────────────────────────────────────
EVIDENCE_LABELS = {"추천": {"충족"}, "비추천": {"부족", "근거 없음"}}   # 11-08 13:14 계정주 (나)


def check_conclusion(out: dict, p: dict, resume_n: str, labels: dict[str, str] | None = None) -> list[str]:
    """결론 검사 (D22). 문제 낱말 목록을 돌려준다. 빈 목록 = 통과.
    labels = 이번 응답의 요건별 라벨. 근거의 요건 라벨이 결론과 맞아야 한다 (추천 ← 충족, 비추천 ← 부족·근거 없음)."""
    labels = labels or {}
    issues = []
    c = out.get("conclusion")
    if c not in CONCLUSION:
        return [f"CONCLUSION_UNKNOWN:{c}"]
    reason = (out.get("conclusion_reason") or "").strip()
    if not reason:
        issues.append("CONCLUSION_NO_REASON")
    elif REASON_BANNED.search(reason):
        issues.append(f"CONCLUSION_VERDICT:{REASON_BANNED.search(reason).group(0)}")
    if c == "보류":
        return issues
    if c == "추천":                                       # 13:37 계정주 추천 기준
        req_ids = [r.req_id for r in p["reqs"] if r.kind == "required"]
        not_met = [rid for rid in req_ids if labels.get(rid) != "충족"]
        if not_met:
            issues.append("CONCLUSION_CRITERIA:필수 미충족 " + ",".join(not_met))
        award = any(o.get("wanted") is True and o.get("level") in WANTED_AWARD_LEVELS
                    for o in out.get("award_cert_opinion") or [])
        fit = (out.get("project_fit") or {}).get("judgement") == "높음"
        if not (award or fit):
            issues.append("CONCLUSION_CRITERIA:반기는 수상·업무 가능성 높음 둘 다 없음")
    want = {r.req_id for r in p["reqs"]}
    ok, seen = [], set()
    for e in out.get("conclusion_evidence") or []:
        rid, q = e.get("requirement_id"), e.get("candidate_quote")
        if rid not in want:
            issues.append(f"CONCLUSION_EVIDENCE_UNKNOWN_REQ:{rid}")
        elif not q or norm(q) not in resume_n:
            issues.append(f"CONCLUSION_QUOTE_NOT_FOUND:{rid}")
        elif c == "추천" and NEGATION.search(q):          # 비추천의 근거로는 '경험이 없다'는 문장도 쓸 수 있다
            issues.append(f"CONCLUSION_QUOTE_NEGATED:{rid}")
        elif labels.get(rid) not in EVIDENCE_LABELS[c]:
            issues.append(f"CONCLUSION_EVIDENCE_LABEL:{rid}:{labels.get(rid)}")
        elif (rid, norm(q)) not in seen:
            seen.add((rid, norm(q)))
            ok.append(e)
    out["conclusion_evidence"] = ok
    if len(ok) < CONCLUSION_MIN_EVIDENCE:
        issues.append(f"CONCLUSION_EVIDENCE:{len(ok)}/{CONCLUSION_MIN_EVIDENCE}")
    return issues


def validate(raw: str, p: dict) -> tuple[dict | None, list[str], bool]:
    issues: list[str] = []
    try:
        out = json.loads(raw)
    except json.JSONDecodeError as e:
        return None, [f"JSON_ERROR:{e.msg}"], True
    fatal = False
    want = {r.req_id: r for r in p["reqs"]}
    got = {}
    for item in out.get("requirements", []):
        rid = item.get("requirement_id")
        if rid not in want:
            issues.append(f"UNKNOWN_REQ:{rid}")
            continue
        got[rid] = item
    missing = sorted(set(want) - set(got))
    if missing:
        issues.append("MISSING_REQ:" + ",".join(missing))
        fatal = True
    resume_n = norm(p["resume"])
    for rid, it in got.items():
        lab, q = it.get("label"), it.get("candidate_quote")
        if lab not in LABELS:
            issues.append(f"UNKNOWN_LABEL:{rid}:{lab}")
            fatal = True
            continue
        if lab == "근거 없음" and q:
            issues.append(f"QUOTE_DROPPED:{rid}")
            it["candidate_quote"] = q = None
        if lab in ("충족", "부분") and not q:
            issues.append(f"LABEL_QUOTE:{rid}")
            fatal = True
        if q and norm(q) not in resume_n:
            issues.append(f"QUOTE_NOT_FOUND:{rid}")
            fatal = True
        if q and lab in ("충족", "부분") and NEGATION.search(q):
            issues.append(f"QUOTE_NEGATED:{rid}")
            fatal = True
        if it.get("chunk_id") and it["chunk_id"] not in p["injected"]:
            issues.append(f"CHUNK_NOT_FOUND:{rid}:{it['chunk_id']}")
            it["chunk_id"] = None
        if not it.get("reason"):
            issues.append(f"NO_REASON:{rid}")
            fatal = True
    # 항목별 유사도 의견: 근거 청크마다 하나 이상, 주어진 (chunk, 항목)만 (11-06 18시)
    sim, kept, covered = p.get("sim_items", {}), [], set()
    for o in out.get("similarity_opinion") or []:
        cid, item = o.get("chunk_id"), o.get("item")
        if cid not in sim or item not in sim[cid]:
            issues.append(f"UNKNOWN_SIM:{cid}:{item}")
            continue
        if not (o.get("opinion") or "").strip():
            issues.append(f"EMPTY_SIM:{cid}:{item}")
            continue
        kept.append(o)
        covered.add(cid)
    missing_sim = sorted(set(sim) - covered)
    if missing_sim:
        # 11-07 14:50 계정주: 빠진 의견은 표시만 하고 평가는 통과 (11-06 '빠지면 실패' 대체). 라벨·인용 검증은 그대로
        issues.append("MISSING_SIM_OPINION:" + ",".join(missing_sim))
    out["similarity_opinion"] = kept
    # ① JD 기술 강점 요약 (11-08 D23): 주어진 JDC ID만. 틀린 줄은 버린다(치명 아님)
    strengths = []
    for s_ in out.get("strength_summary") or []:
        if s_.get("jdc_id") in p.get("jdc_ids", set()) and (s_.get("note") or "").strip():
            strengths.append(s_)
        else:
            issues.append(f"STRENGTH_UNKNOWN:{s_.get('jdc_id')}")
    out["strength_summary"] = strengths
    # 우대 항목 (11-07): 주어진 PREF-n만, 인용은 이력서 원문, 부정문 인용 불가. 틀리면 그 줄만 버린다(치명 아님)
    prefs_ok = []
    for it in out.get("preferred_items") or []:
        pid, q = it.get("pref_id"), it.get("candidate_quote")
        if pid not in p.get("prefs", {}):
            issues.append(f"PREF_UNKNOWN:{pid}")
        elif not q or norm(q) not in resume_n:
            issues.append(f"PREF_QUOTE_NOT_FOUND:{pid}")
        elif NEGATION.search(q):
            issues.append(f"PREF_QUOTE_NEGATED:{pid}")
        else:
            prefs_ok.append(it)
    out["preferred_items"] = prefs_ok
    # 수상·자격 루브릭 단계 (11-08 D25): 4단계 밖이면 단계만 비우고 의견은 남긴다
    for o in out.get("award_cert_opinion") or []:
        if o.get("level") not in AWARD_LEVELS:
            issues.append(f"AWARD_LEVEL_UNKNOWN:{o.get('item')}:{o.get('level')}")
            o["level"] = None
        if not isinstance(o.get("wanted"), bool):
            o["wanted"] = False
    # 업무 가능성 (13:37 추천 기준 ②): 주어진 프로젝트 청크·항목이고 두 검색 모두 3위 안, 인용은 이력서 원문.
    # 틀리면 project_fit을 비운다(치명 아님). 비우면 추천 기준 ②를 쓸 수 없다.
    fit = out.get("project_fit")
    if fit:
        key = (fit.get("chunk_id"), fit.get("item"))
        q = fit.get("candidate_quote")
        why = None
        if fit.get("judgement") not in FIT_JUDGEMENTS:
            why = f"FIT_UNKNOWN_JUDGEMENT:{fit.get('judgement')}"
        elif key not in p.get("fit_ok", set()):
            why = f"FIT_NOT_ALLOWED:{key[0]}:{key[1]}"
        elif not q or norm(q) not in resume_n:
            why = f"FIT_QUOTE_NOT_FOUND:{key[0]}"
        elif NEGATION.search(q):
            why = f"FIT_QUOTE_NEGATED:{key[0]}"
        if why:
            issues.append(why)
            out["project_fit"] = None
        elif not (fit.get("summary") or "").strip():
            issues.append("FIT_NO_SUMMARY")                  # 화면에는 이유(reason)를 대신 보여 준다
            fit["summary"] = fit.get("reason")
    admin = {k: out.get(k) or "" for k in ADMIN_FIELDS}
    admin["project_fit.summary"] = (out.get("project_fit") or {}).get("summary") or ""
    for k, t in admin.items():
        ids = sorted(set(m.group(0) for m in ADMIN_ID.finditer(t)))
        if ids:
            issues.append(f"ADMIN_TEXT_ID:{k}:{','.join(ids[:4])}")
    opinions = [out.get("overall_opinion", ""), (out.get("project_fit") or {}).get("reason", ""),
                (out.get("project_fit") or {}).get("summary", "")] \
        + [o.get("note", "") for o in prefs_ok] + [o.get("note", "") for o in strengths] \
        + [o.get("opinion", "") for o in out.get("award_cert_opinion") or []] \
        + [o.get("opinion", "") for o in kept] + [it.get("reason", "") for it in got.values()] \
        + list(out.get("check_in_interview", []))
    found = {}
    for t in opinions:
        t = clean_for_verdict(t)
        for m in VERDICT.finditer(t):
            found.setdefault(m.group(0), t[max(0, m.start() - 15): m.end() + 15].replace("\n", " "))
    if found:   # 걸린 낱말과 앞뒤 글을 함께 남긴다: 재시도 때 LLM이, 보고서에서 사람이 어느 문장인지 안다
        issues.append("OPINION_VERDICT:" + ",".join(f"{k}「…{v}…」" for k, v in sorted(found.items())))
        fatal = True
    concl = check_conclusion(out, p, resume_n, {rid: it.get("label") for rid, it in got.items()})
    if concl:
        issues += concl
        out["_conclusion_issues"] = concl          # 재시도 뒤에도 남으면 결론만 보류로 바꾼다 (evaluate)
        fatal = True
    out["requirements"] = [got[r] for r in want if r in got]
    return out, issues, fatal


def downgrade_conclusion(out: dict) -> str:
    """재시도 뒤에도 결론 검사만 걸리면 결론을 보류로 바꾼다 (11-08 11:58 계정주: 모자라면 빈칸 + 이유)."""
    why = ", ".join(out.pop("_conclusion_issues"))
    out["conclusion_llm"] = out.get("conclusion")
    out["conclusion"] = "보류"
    out["conclusion_reason"] = f"자동 보류: 결론 근거 검사 통과 못함 ({why}). LLM 결론 = {out['conclusion_llm']}"
    out["conclusion_evidence"] = []
    return f"CONCLUSION_DOWNGRADED:{why}"


def only_conclusion_failed(issues: list[str], out: dict | None) -> bool:
    if not out or "_conclusion_issues" not in out:
        return False
    other_fatal = [i for i in issues if i not in out["_conclusion_issues"] and i.split(":")[0] in FATAL_CODES]
    return not other_fatal


FATAL_CODES = {"MISSING_REQ", "UNKNOWN_LABEL", "LABEL_QUOTE", "QUOTE_NOT_FOUND", "QUOTE_NEGATED", "NO_REASON",
               "OPINION_VERDICT", "JSON_ERROR"}


# ── 실행·저장 ────────────────────────────────────────────────────────────
def evaluate(conn, app_id: int, ctx, llm) -> dict:
    with conn.cursor() as cur:
        p = build_prompt(cur, app_id, ctx)
    result = {"code": ctx.code, "prompt": p, "issues": list(p["notes"]), "status": None, "out": None}
    pre = preflight(p)
    if pre:
        result["issues"] += pre
        result["status"] = "blocked"          # 보내지 않는다
        return result
    if llm is None:
        result["status"] = "prompt_only"
        return result
    if hasattr(llm, "bind"):                  # 우리 쪽 추가: 라우터가 tier·금지 낱말을 알아야 외부 전송 직전에 막는다
        llm.bind(tiers=p["tiers"], banned=p["banned"])
    user, out, issues, fatal = p["user"], None, [], True
    for attempt in range(2):
        try:
            raw = llm(p["system"], user, ctx.code)
        except LLMError as e:
            issues = [f"LLM_ERROR:{e}"]
            out = None
            break
        out, issues, fatal = validate(raw, p)
        if not fatal:
            break
        if attempt == 0:
            user = p["user"] + "\n\n## 이전 응답의 문제 (고쳐서 JSON만 다시 출력)\n" + "\n".join(f"- {i}" for i in issues)
            result["issues"].append("RETRY:" + ";".join(issues))
    if fatal and only_conclusion_failed(issues, out):
        issues.append(downgrade_conclusion(out))
        fatal = False
    result["issues"] += issues
    result["out"] = out
    result["status"] = "failed" if fatal else "passed"
    save(conn, app_id, p, out if not fatal else None, result, getattr(llm, "name", "unknown"))
    return result


def save(conn, app_id: int, p: dict, out: dict | None, result: dict, model: str) -> None:
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("SELECT array_agg(evidence_id ORDER BY evidence_id) FROM resume_evidence WHERE application_id=%s", (app_id,))
        ev_ids = cur.fetchone()[0] or []
        opinion = {} if out is None else {k: out.get(k) for k in
                                          ("award_cert_opinion", "check_in_interview", "no_evidence_docs", "preferred_items",
                                           "strength_summary", "conclusion_evidence", "conclusion_llm", "project_fit")}
        opinion["requirements_source"] = "v_posting_requirements (HRQ 요건 항목, 0014)"
        concl = CONCLUSION.get((out or {}).get("conclusion"))          # 실패면 NULL (0014)
        cur.execute("""INSERT INTO screening_evaluations (application_id, rubric_id, rubric_version, rationale, evidence_ids,
                         llm_model, prompt_version, verify_status, opinion, issues, conclusion, conclusion_reason)
                       VALUES (%s,'SCR-HRQ',1,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING evaluation_id""",
                    (app_id, (out or {}).get("overall_opinion"), ev_ids, model, PROMPT_VER,
                     "passed" if out else "failed", json.dumps(opinion, ensure_ascii=False), result["issues"],
                     concl, (out or {}).get("conclusion_reason") if concl else None))
        eid = cur.fetchone()[0]
        if out is None:
            return                              # 자동 정리 실패: 라벨·결론 없이 담당자가 원문으로 판단
        for o in out.get("similarity_opinion", []):
            cur.execute("""INSERT INTO screening_similarity_opinions (evaluation_id, application_id, chunk_id, item, opinion)
                           VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                        (eid, app_id, o["chunk_id"], o["item"], o["opinion"]))
        kinds = {r.req_id: (r.kind, r.text) for r in p["reqs"]}
        for it in out["requirements"]:
            kind, text = kinds[it["requirement_id"]]
            cur.execute("""INSERT INTO screening_labels (evaluation_id, requirement_id, kind, requirement, label,
                             candidate_quote, source_field, chunk_id, reason) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (eid, it["requirement_id"], kind, text, it["label"], it.get("candidate_quote"),
                         it.get("source_field"), it.get("chunk_id"), it["reason"]))
