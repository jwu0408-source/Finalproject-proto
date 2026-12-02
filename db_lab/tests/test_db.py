"""DB TRD 11-06 v0.2 검증. TEST_DATABASE_URL의 DB를 비우고 다시 만든다 (운영 DB 쓰지 말 것)."""
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config

from load import load_docs, load_resumes, screen
from load.common import check_summary, SummaryRejected

ROOT = Path(__file__).resolve().parents[1]
URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL 필요")
FIXTURES = sorted((ROOT / "fixtures").glob("*.json"))
CORPUS = sorted((ROOT / "corpus").glob("*.md"))


class FakeSummarizer:
    model = "fake-summarizer"

    def __call__(self, label, original):
        return original[: len(original) // 2]          # 원문 앞 절반: 숫자는 원문 부분집합


class FakeEmbedder:
    name = "fake-1024"

    def __call__(self, texts):
        return [[(i + 1) / 1000.0] * 1024 for i, _ in enumerate(texts)]


@pytest.fixture(scope="module")
def conn():
    plain = URL.replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(plain, autocommit=True) as c:
        c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.cmd_opts = type("o", (), {"x": [f"url={URL}"]})()
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")          # 왕복 확인
    command.upgrade(cfg, "head")
    with psycopg.connect(plain) as c:
        for f in FIXTURES:
            load_resumes.load_one(c, json.loads(f.read_text(encoding="utf-8")), False, None, None)
        for f in CORPUS:
            load_docs.load_file(c, f, load_docs.parse_file(f), False, None)
        c.execute("SELECT snapshot_corpus('t1', 'test')")          # 0022: 적재 뒤 판 보관·활성
        c.commit()
        # 언어 ⊇ 확인용 교차 지원: 최서연(Python) → JP-BE-03{java}, 김도윤(Python, 36개월) → JP-BE-04{python,java}
        # 0010 확인용: 김도윤(36개월) → JP-BE-02(신입 0~23) fail, JP-AI-01(주니어 24~59) pass
        for code, posting in (("B07_choi", "JP-BE-03"), ("T01_kim", "JP-BE-04"),
                              ("T01_kim", "JP-BE-02"), ("T01_kim", "JP-AI-01")):
            d = json.loads((ROOT / "fixtures" / f"{code}.json").read_text(encoding="utf-8"))
            d["posting_code"] = posting
            load_resumes.load_one(c, d, False, None, None)
        screen.run(c)
        yield c


def expect_error(conn, sql, params=()):
    with pytest.raises(psycopg.errors.Error):
        with conn.transaction():
            conn.execute(sql, params)


def status(conn, code, posting=None):
    return conn.execute("""SELECT a.status FROM applications a JOIN candidates c USING (candidate_id)
                           WHERE candidate_code=%s AND (%s::text IS NULL OR posting_code=%s)
                           ORDER BY a.application_id LIMIT 1""", (code, posting, posting)).fetchone()[0]


def hard(conn, code, posting):
    cur = conn.execute("""SELECT h.* FROM v_hard_filter h JOIN applications a USING (application_id)
                          JOIN candidates c USING (candidate_id) WHERE candidate_code=%s AND h.posting_code=%s""",
                       (code, posting))
    return dict(zip([d.name for d in cur.description], cur.fetchone()))


# ── 규칙 제약 ───────────────────────────────────────────────
def test_posting_requires_python_or_java(conn):
    expect_error(conn, "INSERT INTO job_postings VALUES ('X1','BE','t','신입',0,NULL,'{go}')")
    expect_error(conn, "INSERT INTO job_postings VALUES ('X2','BE','t','신입',0,NULL,'{}')")
    expect_error(conn, "INSERT INTO job_postings VALUES ('X3','DESIGN','t','신입',0,NULL,'{python}')")  # 개발 직군만
    expect_error(conn, "INSERT INTO job_postings VALUES ('X4','BE','t','경력',0,NULL,'{python}')")     # '경력' → '시니어'


def test_tier_rules(conn):
    base = """INSERT INTO company_docs (doc_id, doc_type, title, tier, topic, disclosure, status, stages, source_file, raw_text)
              VALUES """
    expect_error(conn, base + "('X1','incident','t',1,'TKT','abstract','resolved','{2차}','f','x')")   # 장애 회고는 tier 2·3 (전환기)
    expect_error(conn, base + "('X9','open_issue','t',3,'TKT','public','unresolved','{1차}','f','x')")  # 미해결 과제는 기밀
    expect_error(conn, base + "('X2','open_issue','t',2,'TKT','abstract','resolved','{2차}','f','x')")  # 미해결 과제는 unresolved
    expect_error(conn, base + "('X3','project','t',2,'TKT','abstract','ongoing','{1차}','f','x')")      # 기밀 문서는 1차 불가
    expect_error(conn, base + "('X4','criteria','t',3,'COMMON','public',NULL,'{1차}','f','x')")         # tier 3은 프로젝트만
    expect_error(conn, base + "('X5','criteria','t',4,'COMMON','public',NULL,'{1차}','f','x')")         # tier 4 없음 (변환 안 함)
    expect_error(conn, base + "('X6','talent','t',0,'COMMON','public','done','{2차}','f','x')")         # tier 0은 status 없음
    expect_error(conn, base + "('X7','project','t',3,'TKT','abstract','ongoing','{1차}','f','x')")      # tier 3은 public
    expect_error(conn, base + "('X8','notice','t',0,'COMMON','public',NULL,'{3차}','f','x')")           # stages 값


def test_forbid_required_for_confidential(conn):
    expect_error(conn, """INSERT INTO doc_chunks (chunk_id, doc_id, ord, sec, heading, topic, dept, level, ct_band,
                          chunk_text, embed_text) VALUES ('INC-TKT-01#zz','INC-TKT-01',99,'zz','h','TKT','{BE}','{주니어}','중','x','x')""")


def test_corpus_loaded_as_is(conn):
    n_docs, n_chunks = conn.execute("SELECT (SELECT count(*) FROM company_docs), (SELECT count(*) FROM doc_chunks)").fetchone()
    assert (n_docs, n_chunks) == (366, 2154)         # 1110b: 새 제품 PAY·FAC·CSB 72 + 연구 10, 06 상세판 11섹션 등
    # 1차(외부 LLM)에서 보이는 문서는 tier 0·3뿐
    tiers = {r[0] for r in conn.execute("SELECT DISTINCT tier FROM v_search_chunks WHERE '1차' = ANY(stages)")}
    assert tiers == {0, 3}
    # 형식 B: 헤딩 ID가 섹션 ID, 섹션마다 topic이 다르면 문서 topic은 COMMON
    sec, topic = conn.execute("SELECT sec, topic FROM doc_chunks WHERE chunk_id='CRT-JDC-BE#JDC-BE-03'").fetchone()
    assert (sec, topic) == ("JDC-BE-03", "DRN")
    assert conn.execute("SELECT topic, stages FROM company_docs WHERE doc_id='CRT-JDC-BE'").fetchone() == ("COMMON", ["1차", "2차"])   # 1106g
    assert load_docs.check_postings(conn) == []          # 공고의 hrq_doc이 모두 있음


def test_tier4_source_rejected(conn, tmp_path):
    """11-07: tier 4는 변환하지 않고, 어느 파일의 어느 문서인지 알려 주며 거부한다."""
    src = (ROOT / "corpus" / "18_서류전형가이드.md").read_text(encoding="utf-8").replace("tier=0", "tier=4")
    f = tmp_path / "18_tier4.md"
    f.write_text(src.replace("doc=GDE-01", "doc=GDE-99"), encoding="utf-8")
    with pytest.raises(load_docs.CorpusError, match=r"18_tier4\.md: GDE-99 tier='4'"):
        load_docs.load_file(conn, f, load_docs.parse_file(f), False, None)
    assert conn.execute("SELECT count(*) FROM company_docs WHERE doc_id='GDE-99'").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM company_docs WHERE tier NOT IN (0,1,2,3)").fetchone()[0] == 0


def test_pairs_screening_only_public(conn):
    expect_error(conn, """INSERT INTO retrieval_pairs (query_kind, source_fields, target_doc_types, target_tiers, target_stage,
                          method, phase) VALUES ('x','{project}','{incident}','{2}','1차','hybrid','screening')""")
    kinds = {r[0] for r in conn.execute("SELECT query_kind FROM retrieval_pairs WHERE status='confirmed' AND phase <> 'interview'")}   # 화상 짝은 0024
    assert kinds == {"project_vs_project", "tech_vs_project", "tech_vs_incident", "hyde_talent", "tech_vs_hrq_req",
                     "resume_vs_hrq", "strength_vs_jdcheck"}                                 # 0014
    assert {r[0] for r in conn.execute("SELECT query_kind FROM retrieval_pairs WHERE status='inactive'")} == {
        "motivation_vs_talent", "motivation_vs_jdcheck", "dept_scan_project", "dept_scan_incident"}   # R7 비활성


def test_unit_100_char_rule(conn):
    app = conn.execute("SELECT min(application_id) FROM applications").fetchone()[0]
    v = "[" + ",".join(["0.01"] * 1024) + "]"
    ins = """INSERT INTO resume_text_units (application_id, source_field, source_ord, phase, original,
             summary, summary_model, summary_prompt_ver, embedding, embed_model) VALUES (%s,'project',9,'screening',%s,%s,%s,%s,%s::vector,%s)"""
    expect_error(conn, ins, (app, "가" * 150, None, None, None, v, "m"))           # 요약 없이 임베딩 불가
    expect_error(conn, ins, (app, "가" * 99, "요약", "m", "v1", None, None))       # 100자 미만은 요약 불가


def test_evidence_null_pairing(conn):
    app = conn.execute("SELECT min(application_id) FROM applications").fetchone()[0]
    expect_error(conn, "INSERT INTO resume_evidence (application_id, query_kind, unit_ids, rank) VALUES (%s,'tech_vs_project','{1}',1)", (app,))
    with conn.transaction():   # 근거 없음 = chunk·rank 모두 null
        conn.execute("INSERT INTO resume_evidence (application_id, query_kind, unit_ids) VALUES (%s,'tech_vs_project','{1}')", (app,))
        conn.execute("DELETE FROM resume_evidence")


# ── 하드 필터 ───────────────────────────────────────────────
def test_posting_langs_three_cases(conn):
    cases = {tuple(r[0]) for r in conn.execute("SELECT required_langs FROM job_postings")}
    assert cases == {("python",), ("java",), ("python", "java")}


def note(conn, code, posting, rule):
    return conn.execute("""SELECT note FROM screening_filters f JOIN applications a USING (application_id)
                           JOIN candidates c USING (candidate_id)
                           WHERE candidate_code=%s AND posting_code=%s AND rule=%s""", (code, posting, rule)).fetchone()[0]


def test_hard_filter_results(conn):
    assert status(conn, "T01", "JP-BE-01") == "submitted"      # 김도윤 Python, 관련 36개월 (주니어 24~59)
    assert hard(conn, "T01", "JP-BE-01")["career_band"] == "주니어"
    assert status(conn, "B07", "JP-BE-02") == "submitted"      # 최서연 Python, 신입
    assert status(conn, "T02", "JP-BE-02") == "submitted"      # 0019: 자동 탈락 없음 (이정훈 언어 없음)
    assert note(conn, "T02", "JP-BE-02", "coding_lang") == "필수 요건 없음: python"
    lee = conn.execute("""SELECT passed, detail FROM screening_filters f JOIN applications a USING (application_id)
                          JOIN candidates c USING (candidate_id) WHERE candidate_code='T02' AND rule='career_months'""").fetchone()
    assert lee[1]["relevant_months"] == 0 and lee[1]["total_months"] == 98   # 조리사 8년 2개월은 관련 경력 아님


def test_lang_superset(conn):
    assert hard(conn, "B07", "JP-BE-03")["lang_ok"] is False   # Python만 → {java} 탈락
    h = hard(conn, "T01", "JP-BE-04")
    assert h["lang_ok"] is False                               # Python만 → {python,java} 둘 다 필요
    assert h["months_status"] == "fail"                         # 36 < 60 (시니어)
    assert status(conn, "B07", "JP-BE-03") == "submitted"      # 0019
    assert note(conn, "B07", "JP-BE-03", "coding_lang") == "필수 요건 없음: java"
    assert note(conn, "T01", "JP-BE-04", "coding_lang") == "필수 요건 없음: java"
    assert note(conn, "T01", "JP-BE-04", "career_months") == "관련 경력 36개월 — 공고 범위 60개월 이상과 다름"


def test_career_band_and_review(conn):
    bands = conn.execute("SELECT career_band(0), career_band(23), career_band(24), career_band(59), career_band(60)").fetchone()
    assert bands == ("신입", "신입", "주니어", "주니어", "시니어")
    # 관련 여부를 모르는 경력이 있으면 SQL은 정하지 않는다 → review(면접관 확인), 구간 NULL
    app = conn.execute("""SELECT a.application_id FROM applications a JOIN candidates c USING (candidate_id)
                          WHERE candidate_code='T01' AND posting_code='JP-BE-01'""").fetchone()[0]
    with conn.transaction():
        conn.execute("""UPDATE resume_careers SET is_relevant = NULL WHERE resume_id =
                        (SELECT resume_id FROM resumes WHERE application_id=%s)""", (app,))
        h = conn.execute("SELECT months_status, career_band FROM v_hard_filter WHERE application_id=%s", (app,)).fetchone()
        conn.execute("""UPDATE resume_careers SET is_relevant = true WHERE resume_id =
                        (SELECT resume_id FROM resumes WHERE application_id=%s)""", (app,))
    assert h == ("review", None)


def test_no_screening_score(conn):
    cols = {r[0] for r in conn.execute("""SELECT column_name FROM information_schema.columns
                                          WHERE table_name='screening_evaluations'""")}
    assert "score" not in cols


def test_negation_not_extracted(conn):
    # 최서연 '설명' 칸 "관계형 저장소를 연동한 경험은 없습니다" → DB 기술로 잡히면 안 됨
    rows = conn.execute("""SELECT s.name FROM resume_skill_items i JOIN skills s USING (skill_id)
                           JOIN resume_skills rs USING (resume_skill_id) JOIN resumes r USING (resume_id)
                           JOIN applications a USING (application_id) JOIN candidates c USING (candidate_id)
                           WHERE candidate_code='B07'""").fetchall()
    names = {r[0] for r in rows}
    assert "Python" in names and "Pandas" in names
    assert not names & {"PostgreSQL", "MySQL", "SQL"}


def test_alias_normalization(conn):
    names = {r[0] for r in conn.execute("""SELECT s.name FROM resume_skill_items i JOIN skills s USING (skill_id)
             JOIN resume_skills rs USING (resume_skill_id) JOIN resumes r USING (resume_id)
             JOIN applications a USING (application_id) JOIN candidates c USING (candidate_id)
             WHERE candidate_code='T01'""")}
    assert {"HTML5", "CSS3", "Docker", "PostgreSQL", "Redis"} <= names   # HTML/CSS, Docker Compose


def test_pii_not_in_extracted(conn):
    for (ex,) in conn.execute("SELECT extracted FROM resumes"):
        text = json.dumps(ex, ensure_ascii=False)
        assert "pii" not in ex and "@example.com" not in text and "010-0000" not in text


# ── 합격 후 단계 ────────────────────────────────────────────
def test_post_pass_guard_and_load(conn):
    with pytest.raises(SystemExit):
        load_resumes.load_post_pass(conn, "B07", FakeSummarizer(), FakeEmbedder())   # 아직 submitted
    app = conn.execute("""SELECT a.application_id FROM applications a JOIN candidates c USING (candidate_id)
                          WHERE candidate_code='B07' AND posting_code='JP-BE-02'""").fetchone()[0]
    with pytest.raises(psycopg.errors.RaiseException):   # 적재 코드를 거치지 않아도 DB 트리거가 막는다
        with conn.transaction():
            conn.execute("""INSERT INTO resume_text_units (application_id, source_field, source_ord, phase, original)
                            VALUES (%s,'aspiration',1,'post_pass','x')""", (app,))
    with conn.transaction():                                             # 0017: 담당관 결정 → 상태
        conn.execute("INSERT INTO screening_decisions (application_id, decision, decided_by) VALUES (%s,'pass','hr01')", (app,))
        conn.execute("UPDATE applications SET status='screen_passed' WHERE application_id=%s", (app,))
    rep = load_resumes.load_post_pass(conn, "B07", FakeSummarizer(), FakeEmbedder())[0]
    assert set(rep["units"]) == {"aspiration#1 +요약 +벡터", "personality#1 +요약 +벡터"}


def test_summary_and_embedding_path(conn):
    d = json.loads((ROOT / "fixtures" / "T01_kim.json").read_text(encoding="utf-8"))
    rep = load_resumes.load_one(conn, d, True, FakeSummarizer(), FakeEmbedder())
    assert all("+벡터" in u for u in rep["units"]) and len(rep["units"]) == 5     # 0006 초안: 보유기술 단위
    n = conn.execute("""SELECT count(*) FROM resume_text_units u JOIN applications a USING (application_id)
                        JOIN candidates c USING (candidate_id)
                        WHERE candidate_code='T01' AND embedding IS NOT NULL""").fetchone()[0]
    assert n == 5


def test_summary_check():
    original = "평균 조회 시간이 420ms에서 110ms로 줄었습니다. 86개 테스트를 작성했습니다."
    check_summary(original, "조회 시간 420ms→110ms, 테스트 86개.")
    with pytest.raises(SummaryRejected):
        check_summary(original, "조회 시간이 75% 줄었습니다.")        # 원문에 없는 숫자
    with pytest.raises(SummaryRejected):
        check_summary(original, original + " 추가")                      # 원문보다 김


# ── 0004 보강 ──────────────────────────────────────────────
def test_evidence_must_match_pair_scope(conn):
    app = conn.execute("SELECT min(application_id) FROM applications").fetchone()[0]
    ins = "INSERT INTO resume_evidence (application_id, query_kind, unit_ids, chunk_id, rank) VALUES (%s,%s,'{1}',%s,1)"
    expect_error(conn, ins, (app, "tech_vs_project", "PRJ-MED-2#s1"))      # 1차 근거에 기밀(tier 2) 불가
    expect_error(conn, ins, (app, "tech_vs_project", "INC-TKT-01#s1"))     # 장애 회고도 불가
    expect_error(conn, ins, (app, "tech_vs_project", "INC-TKT-01-P#s1"))   # 프로젝트 짝에 장애 회고 공개판 불가 (분리 검색)
    expect_error(conn, ins, (app, "tech_vs_hrq_req", "CRT-JDC-BE#JDC-BE-01"))  # 0014: 요건 = HRQ, JD 아님
    expect_error(conn, ins, (app, "strength_vs_jdcheck", "CRT-JDC-AI#JDC-AI-01"))  # 공고 직군(BE)의 JD만
    hrq = conn.execute("""SELECT p.hrq_doc FROM applications a JOIN job_postings p USING (posting_code)
                          WHERE a.application_id=%s""", (app,)).fetchone()[0]
    other = conn.execute("SELECT min(chunk_id) FROM doc_chunks WHERE doc_id LIKE 'HRQ-%%' AND doc_id <> %s", (hrq,)).fetchone()[0]
    expect_error(conn, ins, (app, "resume_vs_hrq", other))                    # 다른 부서 HRQ 불가
    expect_error(conn, ins, (app, "resume_vs_hrq", f"{hrq}#s2"))              # 0015: 옛 s2([대체됨]) 불가
    expect_error(conn, ins, (app, "tech_vs_hrq_req", f"{hrq}#s2"))
    with conn.transaction():
        conn.execute(ins, (app, "tech_vs_hrq_req", f"{hrq}#s5"))              # 공고의 HRQ 요건 항목
        conn.execute(ins, (app, "resume_vs_hrq", f"{hrq}#s3"))
        conn.execute(ins, (app, "strength_vs_jdcheck", "CRT-JDC-BE#JDC-BE-01"))
        conn.execute(ins, (app, "tech_vs_project", "PRJ-MED-3#s3"))
        conn.execute(ins, (app, "project_vs_project", "PUB-01#s2"))
        conn.execute(ins, (app, "tech_vs_incident", "INC-TKT-01-P#s1"))
        conn.execute("DELETE FROM resume_evidence")
    # 1106g: JD 체크리스트 stages=1차|2차 → 1차 근거 가능 (11-07 계정주: 문서 META에 1차 추가)
    with conn.transaction():
        conn.execute("DELETE FROM resume_evidence")


def test_posting_band_matches_min_months(conn):
    cols = "(posting_code, job_family, title, career_level, min_relevant_months, required_langs)"
    expect_error(conn, f"INSERT INTO job_postings {cols} VALUES ('X5','BE','t','시니어',24,'{{python}}')")
    expect_error(conn, f"INSERT INTO job_postings {cols} VALUES ('X6','BE','t','신입',24,'{{python}}')")
    expect_error(conn, f"INSERT INTO job_postings {cols} VALUES ('X7','BE','t','주니어',60,'{{java}}')")


def test_resolved_incident_tier3_in_screening(conn):
    """11-07 결정 3′: 공개판(tier 3, 1차|2차)은 1차 tech_vs_incident 근거, 상세판(tier 2)은 아님."""
    app = conn.execute("SELECT min(application_id) FROM applications").fetchone()[0]
    ins = "INSERT INTO resume_evidence (application_id, query_kind, unit_ids, chunk_id, rank) VALUES (%s,'tech_vs_incident','{1}',%s,1)"
    expect_error(conn, ins, (app, "INC-TKT-01#s1"))
    with conn.transaction():
        conn.execute(ins, (app, "INC-TKT-01-P#s1"))
        conn.execute("DELETE FROM resume_evidence")


# ── 0007 (11-07) ─────────────────────────────────────────────
def test_paired_doc_public_detail(conn):
    """공개판 44 = 상세판 44, 짝은 상세판(tier 2)만, 상세판마다 공개판이 있다."""
    n, bad = conn.execute("""SELECT count(*), count(*) FILTER (WHERE d.doc_type <> 'incident' OR d.tier <> 2)
                             FROM company_docs p JOIN company_docs d ON d.doc_id = p.paired_doc""").fetchone()
    assert (n, bad) == (59, 0)   # 1110b: 44 + 새 제품 15
    assert load_docs.missing_public(conn) == []
    base = """SET CONSTRAINTS ALL IMMEDIATE;   -- 짝 검사는 커밋 때(DEFERRED)라 테스트에서는 바로 확인
              INSERT INTO company_docs (doc_id, doc_type, title, tier, topic, disclosure, status, stages, source_file, raw_text, paired_doc)
              VALUES """
    expect_error(conn, base + "('X-P','incident','t',3,'TKT','public','resolved','{1차}','f','x',NULL)")          # 공개판은 짝 필수
    expect_error(conn, base + "('X-P','incident','t',3,'TKT','public','resolved','{1차}','f','x','PRJ-TKT-2')")   # 짝은 장애 상세판만
    expect_error(conn, base + "('X-P','incident','t',3,'TKT','public','resolved','{1차}','f','x','INC-TKT-01')")  # 상세판 하나에 공개판 하나
    with conn.transaction():                                                            # 공개판을 지우면 누락으로 잡힌다
        conn.execute("UPDATE company_docs SET is_active = false WHERE doc_id='INC-TKT-01-P'")
        assert load_docs.missing_public(conn) == ["INC-TKT-01"]
        conn.execute("UPDATE company_docs SET is_active = true WHERE doc_id='INC-TKT-01-P'")


def test_onprem_routing(conn):
    assert conn.execute("SELECT needs_onprem(0), needs_onprem(1), needs_onprem(2), needs_onprem(3), needs_onprem(NULL)"
                        ).fetchone() == (False, True, True, False, True)
    rows = dict(conn.execute("SELECT tier, bool_and(onprem) FROM v_search_chunks GROUP BY tier").fetchall())
    assert rows == {0: False, 1: True, 2: True, 3: False}


def test_posting_requirements_by_band(conn):
    """0014: 1차 요건 = 공고 HRQ의 요건 항목(## HRQ-…-R<n>, 1106i). 신입·주니어 = 필수, 시니어 = 필수 + 우대.
    0008 레벨 조건 그대로: 공고 구간이 항목의 대상 레벨(level)에 있어야 한다. 옛 JD 뷰는 v_posting_jdc_requirements."""
    rows = {r[0]: (r[1], r[2]) for r in conn.execute("""SELECT posting_code, count(*) FILTER (WHERE kind='required'),
                                                          count(*) FILTER (WHERE kind='preferred')
                                                        FROM v_posting_requirements GROUP BY 1""")}
    assert rows["JP-BE-02"] == (2, 0) and rows["JP-BE-01"] == (3, 0)       # 신입·주니어 (1106i 보고 표)
    assert rows["JP-BE-04"] == (4, 2) and rows["JP-FE-01"] == (1, 0)       # 시니어 / FE-TKT 신입
    assert conn.execute("""SELECT count(*) FROM v_posting_requirements r JOIN doc_chunks c USING (chunk_id)
                           WHERE NOT (r.career_level = ANY (c.level))""").fetchone()[0] == 0
    ids = {r[0] for r in conn.execute("SELECT requirement_id FROM v_posting_requirements WHERE posting_code='JP-BE-02'")}
    assert ids == {"HRQ-BE-TKT-R1", "HRQ-BE-TKT-R2"}                       # R3·R4 주니어|시니어, R6·R7 우대
    assert conn.execute("SELECT count(*) FROM v_posting_requirements WHERE heading LIKE '%기술 요구%'").fetchone()[0] == 0  # 옛 s2
    old = {r[0]: r[1] for r in conn.execute("SELECT posting_code, count(*) FROM v_posting_jdc_requirements GROUP BY 1")}
    assert old["JP-BE-02"] == 10 and old["JP-BE-04"] == 25                 # 옛 JD 뷰 보관
    assert set(rows) == {r[0] for r in conn.execute("SELECT posting_code FROM job_postings")}   # 모든 공고에 요건이 있음
    docs = {r[0] for r in conn.execute("SELECT DISTINCT doc_id FROM v_posting_requirements WHERE posting_code='JP-AI-02'")}
    assert docs == {"HRQ-AI-DRN"}


def test_postings_balanced(conn):
    rows = conn.execute("SELECT job_family, career_level, required_langs, topic, hrq_doc FROM job_postings").fetchall()
    assert {r[0] for r in rows} == {"BE", "AI", "FE", "EMB", "DATA"}
    langs = [tuple(r[2]) for r in rows]
    assert {l: langs.count(l) for l in set(langs)} == {("python",): 3, ("java",): 3, ("python", "java"): 3}
    bands = [r[1] for r in rows]
    assert {b: bands.count(b) for b in set(bands)} == {"신입": 3, "주니어": 3, "시니어": 3}
    assert all(r[3] and r[4] for r in rows)
    assert load_docs.check_postings(conn) == []


def test_replace_keeps_records_by_version(conn, capsys):
    """0022: 평가 결과가 문서 조각을 가리켜도 --replace는 멈추지 않는다. 기록은 이전 판(청크)을 가리킨 채 남는다.
    --reset-screening을 주면 지금처럼 그 지원 건 결과를 지운다. 판 이름은 필수, 같은 이름은 거부."""
    app = conn.execute("""SELECT a.application_id FROM applications a JOIN candidates c USING (candidate_id)
                          WHERE candidate_code='T01' AND posting_code='JP-BE-01'""").fetchone()[0]
    with conn.transaction():
        conn.execute("""INSERT INTO resume_evidence (application_id, query_kind, unit_ids, chunk_id, rank)
                        VALUES (%s,'tech_vs_project','{1}','PRJ-TKT-3#s1',1)""", (app,))
    conn.commit()                                   # 로더는 다른 연결을 쓴다: 이 연결의 열린 트랜잭션을 닫아 잠금을 푼다
    url = os.environ["TEST_DATABASE_URL"].replace("+psycopg", "")
    f = str(ROOT / "corpus" / "01_3급프로젝트.md")
    assert conn.execute("SELECT corpus_version FROM resume_evidence").fetchone()[0] == "t1"     # 비우면 활성 판으로
    with pytest.raises(SystemExit, match="corpus-version"):
        load_docs.main([f, "--replace", "--db-url", url])
    with pytest.raises(SystemExit, match="이미 있습니다"):
        load_docs.main([f, "--replace", "--corpus-version", "t1", "--db-url", url])
    load_docs.main([f, "--replace", "--corpus-version", "t2", "--db-url", url])
    assert "이전 판 근거로 남김" in capsys.readouterr().out
    conn.commit()
    assert conn.execute("SELECT count(*) FROM resume_evidence").fetchone()[0] == 1                 # 기록 그대로
    assert conn.execute("SELECT corpus_version FROM corpus_versions WHERE is_active").fetchone()[0] == "t2"
    # 옛 판 근거로 새 기록은 못 넣음, 판 보관 표는 고칠 수 없음
    expect_error(conn, """INSERT INTO resume_evidence (application_id, query_kind, unit_ids, chunk_id, rank, corpus_version)
                          VALUES (%s,'tech_vs_project','{1}','PRJ-TKT-3#s1',2,'t1')""", (app,))
    expect_error(conn, "DELETE FROM chunk_versions WHERE corpus_version='t1'")
    expect_error(conn, "UPDATE chunk_versions SET chunk_text='x' WHERE corpus_version='t1'")
    conn.commit()
    load_docs.main([f, "--replace", "--reset-screening", "--corpus-version", "t3", "--db-url", url])
    assert "1차 평가 결과 지움" in capsys.readouterr().out
    assert conn.execute("SELECT count(*) FROM resume_evidence").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM doc_chunks WHERE doc_id='PRJ-TKT-3'").fetchone()[0] > 0



# ── 0009 기술 카드 (11-07 15시) ──────────────────────────────
def test_cards_for_jdc(conn):
    """카드는 related의 JD 역량 ID로 꺼낸다. 없으면 0행(카드 없음). 없는 ID를 가리키면 검사 뷰에 잡힌다."""
    # 1106g 실제 카드: 38장, 없는 JD ID 0
    assert conn.execute("SELECT count(*) FROM company_docs WHERE doc_id LIKE 'CRT-CARD%'").fetchone()[0] == 38
    assert load_docs.card_unknown_jdc(conn) == []
    jdc, card = conn.execute("""SELECT r, chunk_id FROM doc_chunks, unnest(related) r
                                WHERE doc_id LIKE 'CRT-CARD-BE%' AND r LIKE 'JDC-%' ORDER BY 1 LIMIT 1""").fetchone()
    assert card in [x[0] for x in conn.execute("SELECT chunk_id FROM cards_for_jdc(%s)", (jdc,))]
    assert conn.execute("SELECT count(*) FROM cards_for_jdc('JDC-XX-99')").fetchone()[0] == 0          # 카드 없음
    with conn.transaction(force_rollback=True):
        conn.execute("""INSERT INTO company_docs (doc_id, doc_type, title, tier, topic, disclosure, status, stages, source_file, raw_text)
                        VALUES ('CRT-CARD-ZZ','criteria','기술 카드 시험',0,'COMMON','public',NULL,'{2차}','15','x')""")
        conn.execute("""INSERT INTO doc_chunks (chunk_id, doc_id, ord, sec, heading, topic, dept, level, ct_band, related, chunk_text, embed_text)
                        VALUES ('CRT-CARD-ZZ#s1','CRT-CARD-ZZ',1,'s1','트랜잭션','COMMON','{BE}','{주니어}','중',
                                '{JDC-ZZ-03,JDC-ZZ-05}','카드 본문','x'),
                               ('CRT-CARD-ZZ#s2','CRT-CARD-ZZ',2,'s2','캐시','COMMON','{BE}','{주니어}','중',
                                '{JDC-ZZ-05,JDC-BE-99}','카드 본문','x')""")
        assert [r[0] for r in conn.execute("SELECT chunk_id FROM cards_for_jdc('JDC-ZZ-03')")] == ["CRT-CARD-ZZ#s1"]
        assert [r[0] for r in conn.execute("SELECT chunk_id FROM cards_for_jdc('JDC-ZZ-05')")] == ["CRT-CARD-ZZ#s1", "CRT-CARD-ZZ#s2"]
        bad = load_docs.card_unknown_jdc(conn)
        assert "CRT-CARD-ZZ#s2 → JDC-BE-99" in bad and "CRT-CARD-ZZ#s1 → JDC-ZZ-03" in bad



# ── 0010 공고 경력 범위 = 구간 범위 (11-07 15:36) ─────────────
def test_posting_range_matches_band(conn):
    rows = conn.execute("""SELECT posting_code, career_level, min_relevant_months, max_relevant_months
                           FROM job_postings ORDER BY 1""").fetchall()
    assert len(rows) == 9
    assert {r[0]: (r[1], r[2], r[3]) for r in rows} == {     # 9개 모두 구간 범위 (CHECK 통과)
        "JP-AI-01": ("주니어", 24, 59), "JP-AI-02": ("시니어", 60, None), "JP-BE-01": ("주니어", 24, 59),
        "JP-BE-02": ("신입", 0, 23), "JP-BE-03": ("신입", 0, 23), "JP-BE-04": ("시니어", 60, None),
        "JP-DATA-01": ("주니어", 24, 59), "JP-EMB-01": ("시니어", 60, None), "JP-FE-01": ("신입", 0, 23)}
    cols = "(posting_code, job_family, title, career_level, min_relevant_months, max_relevant_months, required_langs)"
    expect_error(conn, f"INSERT INTO job_postings {cols} VALUES ('X8','BE','t','신입',0,NULL,'{{python}}')")    # 신입 상한 필수
    expect_error(conn, f"INSERT INTO job_postings {cols} VALUES ('X9','BE','t','신입',0,30,'{{python}}')")      # 신입 상한 ≤ 23
    expect_error(conn, f"INSERT INTO job_postings {cols} VALUES ('X10','BE','t','주니어',24,NULL,'{{python}}')") # 주니어 상한 필수
    expect_error(conn, f"INSERT INTO job_postings {cols} VALUES ('X11','BE','t','주니어',24,70,'{{python}}')")   # 주니어 상한 ≤ 59
    with conn.transaction(force_rollback=True):                                                            # 시니어는 상한 없음
        conn.execute(f"INSERT INTO job_postings {cols} VALUES ('X12','BE','t','시니어',60,NULL,'{{python}}')")


def test_t01_by_band(conn):
    assert hard(conn, "T01", "JP-BE-02")["months_status"] == "fail"     # 36 > 23
    assert status(conn, "T01", "JP-BE-02") == "submitted"      # 0019: 비고만
    assert note(conn, "T01", "JP-BE-02", "career_months") == "관련 경력 36개월 — 공고 범위 0~23개월과 다름"
    assert note(conn, "T01", "JP-AI-01", "career_months") is None        # 통과면 비고 없음
    assert hard(conn, "T01", "JP-BE-01")["months_status"] == "pass"
    assert hard(conn, "T01", "JP-AI-01")["months_status"] == "pass"
    assert status(conn, "T01", "JP-AI-01") == "submitted"



# ── 0011 career_vs_project 미채택 (11-07 15:52) ──────────────
def test_career_pair_not_in_screening(conn):
    kinds = {r[0] for r in conn.execute("SELECT query_kind FROM retrieval_pairs WHERE phase='screening'")}
    assert "career_vs_project" not in kinds
    assert kinds == {"project_vs_project", "tech_vs_project", "tech_vs_incident", "tech_vs_hrq_req",
                     "motivation_vs_talent", "motivation_vs_jdcheck", "dept_scan_project", "dept_scan_incident",
                     "resume_vs_hrq", "strength_vs_jdcheck"}                 # 0014 (비활성 4개 포함)



# ── 0012 라벨 종류 정리 (11-07 16:14 #15) ─────────────────────
def test_label_kind_only_required_preferred(conn):
    rub = conn.execute("SELECT rubric_id, version FROM rubrics LIMIT 1").fetchone()
    app = conn.execute("SELECT min(application_id) FROM applications").fetchone()[0]
    with conn.transaction(force_rollback=True):
        ev = conn.execute("""INSERT INTO screening_evaluations (application_id, rubric_id, rubric_version, llm_model, prompt_version)
                             VALUES (%s,%s,%s,'fake','t') RETURNING evaluation_id""", (app, rub[0], rub[1])).fetchone()[0]
        ins = """INSERT INTO screening_labels (evaluation_id, requirement_id, kind, requirement, label, reason)
                 VALUES (%s,%s,%s,'r','근거 없음','x')"""
        for k in ("core", "experience"):
            expect_error(conn, ins, (ev, f"X-{k}", k))
        conn.execute(ins, (ev, "JDC-BE-01", "required"))
        conn.execute(ins, (ev, "JDC-BE-02", "preferred"))



# ── 0013 단위 코드 알고리즘 유형 (11-08 계정주 ①) ─────────────
def test_unit_code_algo(conn):
    n, kinds = conn.execute("""SELECT count(*), count(DISTINCT algo) FROM doc_chunks
                               WHERE doc_id LIKE 'UNT-A%' AND algo IS NOT NULL""").fetchone()
    assert (n, kinds) == (53, 18)                                          # 14: 53/53, 18유형
    assert conn.execute("SELECT algo FROM v_search_chunks WHERE chunk_id='UNT-A01#UNT-A01'").fetchone()[0] == "impl"   # 1106j 키 (0016)
    assert conn.execute("SELECT count(*) FROM doc_chunks WHERE algo IS NOT NULL AND doc_id NOT LIKE 'UNT-A%'").fetchone()[0] == 0


def test_1106g_stages_for_screening(conn):
    """1106g: TAL-02·CRT-JDC·JD-01이 1차|2차 → 1차 짝 근거가 된다. TAL-01은 보관(2차)."""
    st = dict(conn.execute("""SELECT doc_id, stages FROM company_docs
                              WHERE doc_id IN ('TAL-01','TAL-02','JD-01','CRT-JDC-BE')""").fetchall())
    assert st == {"TAL-01": ["2차"], "TAL-02": ["1차", "2차"], "JD-01": ["1차", "2차"], "CRT-JDC-BE": ["1차", "2차"]}
    app = conn.execute("""SELECT a.application_id FROM applications a JOIN candidates c USING (candidate_id)
                          WHERE candidate_code='T01' AND posting_code='JP-BE-01'""").fetchone()[0]
    sec = conn.execute("SELECT sec FROM doc_chunks WHERE doc_id='TAL-02' ORDER BY ord LIMIT 1").fetchone()[0]
    with conn.transaction(force_rollback=True):
        conn.execute("""INSERT INTO resume_evidence (application_id, query_kind, unit_ids, chunk_id, rank)
                        VALUES (%s,'motivation_vs_talent','{1}',%s,1)""", (app, f"TAL-02#{sec}"))
    expect_error(conn, """INSERT INTO resume_evidence (application_id, query_kind, unit_ids, chunk_id, rank)
                          VALUES (%s,'motivation_vs_talent','{1}','TAL-01#s1',1)""", (app,))   # TAL-01은 대상 아님


# ── 0014 1차 서류 평가 재설계 (11-08) ─────────────────────────
def test_conclusion_column(conn):
    app = conn.execute("SELECT min(application_id) FROM applications").fetchone()[0]
    rid, ver = conn.execute("SELECT rubric_id, version FROM rubrics LIMIT 1").fetchone()
    ins = """INSERT INTO screening_evaluations (application_id, rubric_id, rubric_version, llm_model, prompt_version,
             conclusion, conclusion_reason) VALUES (%s,%s,%s,'m','v',%s,%s)"""
    expect_error(conn, ins, (app, rid, ver, "pass", None))          # 3값만
    expect_error(conn, ins, (app, rid, ver, "hold", None))          # hold면 이유 필수
    expect_error(conn, ins, (app, rid, ver, "hold", "  "))
    with conn.transaction():
        for v, why in [("recommend", None), ("not_recommend", None), ("hold", "HRQ 근거 인용 1개뿐"), (None, None)]:
            conn.execute(ins, (app, rid, ver, v, why))                # NULL = LLM·검사 실패
        conn.execute("DELETE FROM screening_evaluations")
    cols = {r[0] for r in conn.execute("""SELECT column_name FROM information_schema.columns
                                          WHERE table_name='screening_evaluations'""")}
    assert not any("score" in c for c in cols)                        # 1차 점수 없음


def test_pairs_0014(conn):
    rows = {r[0]: r[1:] for r in conn.execute(
        "SELECT query_kind, source_fields, target_doc_ids, target_tiers, status FROM retrieval_pairs")}
    assert rows["resume_vs_hrq"] == (["motivation", "career_duty", "skills", "project"], ["<hrq>"], [0], "confirmed")
    assert rows["strength_vs_jdcheck"][:2] == (["career_duty", "skills"], ["CRT-JDC-<dept>"])
    assert rows["tech_vs_hrq_req"][1] == ["<hrq>"]
    assert rows["tech_vs_incident"][0] == ["career_duty", "skills", "project", "tech_experience"]
    assert rows["hyde_talent"][3] == "confirmed"
    ex = {r[0]: r[1] for r in conn.execute("SELECT query_kind, exclude_secs FROM retrieval_pairs WHERE exclude_secs IS NOT NULL")}
    assert ex == {"resume_vs_hrq": ["s2"], "tech_vs_hrq_req": ["s2"]}    # 0015
    assert all("[대체됨" in r[0] for r in conn.execute(
        "SELECT chunk_text FROM doc_chunks WHERE doc_id LIKE 'HRQ-%' AND sec = 's2'"))   # 뺀 섹션 = 옛 문단뿐
    expect_error(conn, "UPDATE retrieval_pairs SET status='off' WHERE query_kind='hyde_talent'")
    cols = {r[0] for r in conn.execute("""SELECT column_name FROM information_schema.columns
                                          WHERE table_name='resume_similarity'""")}
    assert "rrf_score" in cols                                        # R6 하이브리드 값


def test_every_posting_has_required(conn):
    assert load_docs.check_postings(conn) == []                       # 9개 공고 모두 필수 요건 1개 이상


# ── 0016 알고리즘 유형표 (코딩 세션 11-08 요청 1~3) ──────────────
def test_algo_type(conn, tmp_path):
    assert conn.execute("SELECT count(*) FROM algo_type").fetchone()[0] == 18
    for label, key in [("impl", "impl"), ("구현", "impl"), ("구현/시뮬레이션", "impl"), ("최단 경로(다익스트라)", "shortest"),
                       ("DFS/BFS", "bfsdfs"), ("배열", None), ("다익스트라", None)]:
        assert conn.execute("SELECT algo_key_of(%s)", (label,)).fetchone()[0] == key      # 추측 없음
    g = {r[0]: set(r[1]) for r in conn.execute(
        "SELECT grade, array_agg(algo_key) FROM grade_allowed_type WHERE version=1 GROUP BY 1")}
    assert g["L1"] == {"greedy", "sort", "prefix", "twoptr", "bfsdfs", "hash", "impl"} and len(g) == 5
    expect_error(conn, "INSERT INTO grade_allowed_type VALUES (1,'L6','dp')")
    expect_error(conn, "INSERT INTO grade_allowed_type VALUES (2,'L1','array')")
    expect_error(conn, "UPDATE doc_chunks SET algo='array' WHERE chunk_id='UNT-A01#UNT-A01'")   # FK
    # 13 JD 칸: 없음 = 빈 집합, 모르는 표기 0
    n, empty, unknown = conn.execute("""SELECT count(*), count(*) FILTER (WHERE algo_keys='{}'),
                                        count(*) FILTER (WHERE unknown_labels<>'{}') FROM v_jdc_algo""").fetchone()
    assert (n, empty, unknown) == (130, 42, 0)
    # 로더: 모르는 표기면 멈춤 (단위 코드 algo, JD 칸 둘 다)
    src = (ROOT / "corpus" / "14_단위코드설명서.md").read_text(encoding="utf-8")
    f = tmp_path / "14_bad.md"
    f.write_text(src.replace("doc=UNT-A", "doc=UNT-Z").replace("algo=impl", "algo=다익스트라", 1), encoding="utf-8")
    with pytest.raises(load_docs.CorpusError, match="algo='다익스트라'"):
        load_docs.load_file(conn, f, load_docs.parse_file(f), False, None)
    jd = (ROOT / "corpus" / "13_JD요구역량체크리스트.md").read_text(encoding="utf-8")
    f = tmp_path / "13_bad.md"
    f.write_text(jd.replace("doc=CRT-JDC-", "doc=CRT-JDC-Z").replace("연결 알고리즘 유형: 해시", "연결 알고리즘 유형: 해쉬", 1),
                 encoding="utf-8")
    with pytest.raises(load_docs.CorpusError, match="연결 알고리즘 유형"):
        load_docs.load_file(conn, f, load_docs.parse_file(f), False, None)
    assert conn.execute("SELECT count(*) FROM company_docs WHERE doc_id LIKE 'UNT-Z%' OR doc_id LIKE 'CRT-JDC-Z%'").fetchone()[0] == 0


# ── 0017 담당관 결정·상태 전이·일정 (11-08 이력서 세션 요청 2) ─────────
def _app(conn, code="B07", posting="JP-BE-02"):
    return conn.execute("""SELECT a.application_id FROM applications a JOIN candidates c USING (candidate_id)
                           WHERE candidate_code=%s AND posting_code=%s""", (code, posting)).fetchone()[0]


def _fresh(conn):          # 아직 결정이 없는 submitted 지원 건 (앞 테스트가 상태를 바꾼다)
    return conn.execute("""SELECT min(application_id) FROM applications a WHERE status='submitted'
                           AND NOT EXISTS (SELECT 1 FROM screening_decisions d WHERE d.application_id=a.application_id)""").fetchone()[0]


def test_decision_and_status_flow(conn):
    app = _fresh(conn)
    dec = "INSERT INTO screening_decisions (application_id, decision, decided_by) VALUES (%s,%s,'hr01')"
    up = "UPDATE applications SET status=%s WHERE application_id=%s"
    expect_error(conn, up, ("screen_passed", app))                 # 결정 없이 합격 불가
    expect_error(conn, up, ("coding", app))                        # 허용 전이 아님
    with conn.transaction():
        conn.execute(dec, (app, "hold"))                           # 보류 = 상태 그대로
    expect_error(conn, up, ("screen_rejected", app))               # 최근 결정 = hold
    expect_error(conn, "UPDATE screening_decisions SET decision='pass' WHERE application_id=%s", (app,))   # 쌓기만
    expect_error(conn, dec.replace("'hr01'", "' '"), (app, "pass"))   # 결정자 필수
    with conn.transaction():
        conn.execute(dec, (app, "pass"))
        conn.execute(up, ("screen_passed", app))
    expect_error(conn, dec, (app, "reject"))                       # 1차 결정은 submitted에서만
    with conn.transaction():
        conn.execute(up, ("coding_waiting", app))
    expect_error(conn, up, ("scheduled", app))                     # 0026: 일정(날짜) 흐름 사용 안 함
    expect_error(conn, up, ("invite_sent", app))                   # 응시 안내 없이 불가
    with conn.transaction():
        conn.execute(up, ("withdrawn", app))
    expect_error(conn, up, ("submitted", app))                     # 철회 뒤 되돌리기 없음


def test_reject_and_insert_guard(conn):
    app = _fresh(conn)
    with conn.transaction():
        conn.execute("INSERT INTO screening_decisions (application_id, decision, decided_by, reason) VALUES (%s,'reject','hr01','필수 R3 근거 없음')", (app,))
        conn.execute("UPDATE applications SET status='screen_rejected' WHERE application_id=%s", (app,))
    with pytest.raises(psycopg.errors.RaiseException):             # 담당관 불합격자는 합격 후 단계 불가
        with conn.transaction():
            conn.execute("""INSERT INTO resume_text_units (application_id, source_field, source_ord, phase, original)
                            VALUES (%s,'aspiration',1,'post_pass','x')""", (app,))
    cand = conn.execute("SELECT candidate_id FROM candidates WHERE candidate_code='T01'").fetchone()[0]
    expect_error(conn, "INSERT INTO applications (candidate_id, posting_code, as_of, status) VALUES (%s,'JP-AI-02','2026-11-01','screen_passed')", (cand,))
    other = conn.execute("SELECT min(application_id) FROM applications WHERE application_id <> %s", (app,)).fetchone()[0]
    eid = conn.execute("""INSERT INTO screening_evaluations (application_id, rubric_id, rubric_version, llm_model, prompt_version)
                          SELECT %s, rubric_id, version, 'm', 'v' FROM rubrics LIMIT 1 RETURNING evaluation_id""", (other,)).fetchone()[0]
    expect_error(conn, "INSERT INTO screening_decisions (application_id, decision, decided_by, evaluation_id) VALUES (%s,'hold','hr01',%s)",
                 (app, eid))                                          # 다른 지원 건의 평가 ID 불가
    row = conn.execute("SELECT application_id, detail_conclusion FROM v_screening_display WHERE evaluation_id=%s", (eid,)).fetchone()
    assert row == (other, None)


# ── 0018 화면 결론 칸 (11-08 14:50 R1) ─────────────────────────
def test_conclusion_display_blank_for_hold(conn):
    app = conn.execute("SELECT min(application_id) FROM applications").fetchone()[0]
    rid, ver = conn.execute("SELECT rubric_id, version FROM rubrics LIMIT 1").fetchone()
    ins = """INSERT INTO screening_evaluations (application_id, rubric_id, rubric_version, llm_model, prompt_version,
             conclusion, conclusion_reason) VALUES (%s,%s,%s,'m','v',%s,%s) RETURNING evaluation_id"""
    want = {"recommend": "추천", "not_recommend": "비추천", "hold": "", None: ""}
    for v, shown in want.items():
        eid = conn.execute(ins, (app, rid, ver, v, "근거 1개뿐" if v == "hold" else None)).fetchone()[0]
        row = conn.execute("""SELECT conclusion_display, detail_conclusion FROM v_screening_display
                              WHERE evaluation_id=%s""", (eid,)).fetchone()
        assert row == (shown, v)                                     # 보류·실패 = 빈칸, 원값은 상세 칸에
    conn.rollback()


# ── 11-09 요약 실패 대체 (이력서 세션 #2, 계정주 ①: 지금 제약 그대로) ──────
def test_summary_original_fallback_fits(conn):
    app = conn.execute("SELECT min(application_id) FROM applications").fetchone()[0]
    text = "가" * 120
    with conn.transaction():
        conn.execute("""INSERT INTO resume_text_units (application_id, source_field, source_ord, phase, original,
                        summary, summary_model, summary_prompt_ver, embedding, embed_model)
                        VALUES (%s,'career_duty',99,'screening',%s,%s,'none:original','original_fallback',
                                array_fill(0.01, ARRAY[1024])::vector,'bge-m3')""", (app, text, text))
        conn.execute("DELETE FROM resume_text_units WHERE application_id=%s AND source_ord=99", (app,))


# ── 0019 자동 탈락 없음 (11-09 18:02 계정주) ─────────────────────
def test_no_auto_fail(conn):
    assert conn.execute("SELECT count(*) FROM applications WHERE status='screen_failed'").fetchone()[0] == 0
    assert conn.execute("""SELECT count(*) FROM status_transitions WHERE to_status='screen_failed'""").fetchone()[0] == 0
    app = conn.execute("""SELECT min(application_id) FROM applications a WHERE status='submitted'
                          AND NOT EXISTS (SELECT 1 FROM screening_decisions d WHERE d.application_id=a.application_id)""").fetchone()[0]
    expect_error(conn, "UPDATE applications SET status='screen_failed' WHERE application_id=%s", (app,))   # 전이 없음
    # 하드 필터 미충족 지원 건도 담당관이 결정할 수 있다
    bad = conn.execute("""SELECT f.application_id FROM screening_filters f JOIN applications a USING (application_id)
                          WHERE f.passed IS FALSE AND a.status='submitted'
                          AND NOT EXISTS (SELECT 1 FROM screening_decisions d WHERE d.application_id=a.application_id)
                          LIMIT 1""").fetchone()[0]
    with conn.transaction(force_rollback=True):
        conn.execute("INSERT INTO screening_decisions (application_id, decision, decided_by) VALUES (%s,'reject','hr01')", (bad,))
        conn.execute("UPDATE applications SET status='screen_rejected' WHERE application_id=%s", (bad,))


# ── 0020 코딩 테스트 저장 (11-10 코딩 세션 요청·확인, 계정주 결정) ────────
def _mk_problem(conn, pid, slot, typ, origin="collected", wrongs=("0", "1"), cases=True, kill_all=True):
    conn.execute("""INSERT INTO coding_problem (problem_id, slot, grade, type, mode, origin, statement)
                    VALUES (%s,%s,'L3',%s,'stdin',%s,'지문')""", (pid, slot, typ, origin))
    for w in wrongs:
        conn.execute("INSERT INTO coding_wrong_code VALUES (%s,1,%s,'minor','python','print(0)')", (pid, w))
    if cases:
        n = 0
        for g in range(1, 6):
            for i in range(20):
                n += 1
                kills = list(wrongs) if (kill_all and n == 1) else []
                conn.execute("""INSERT INTO coding_case (problem_id, version, case_no, size_group, input, expected,
                                in_grading_set, kills) VALUES (%s,1,%s,%s,'1','1',true,%s)""", (pid, n, g, kills))


def _scheduled_app(conn, sent_ago_days=0):
    """0026부터: 1차 합격 → 코딩 대기 → 응시 안내 발송(invite_sent). 이름은 옛 테스트와 맞추려고 그대로."""
    app = conn.execute("""SELECT min(application_id) FROM applications a WHERE status='submitted'
                          AND NOT EXISTS (SELECT 1 FROM screening_decisions d WHERE d.application_id=a.application_id)""").fetchone()[0]
    return _invite(conn, app, sent_ago_days)


def _invite(conn, app, sent_ago_days=0):
    conn.execute("INSERT INTO screening_decisions (application_id, decision, decided_by) VALUES (%s,'pass','hr01')", (app,))
    for st in ("screen_passed", "coding_waiting"):
        conn.execute("UPDATE applications SET status=%s WHERE application_id=%s", (st, app))
    conn.execute("""INSERT INTO coding_invite (application_id, sent_by, sent_at, token_hash)
                    VALUES (%s,'hr01', now() - make_interval(days => %s), md5(%s::text))""", (app, sent_ago_days, app))
    conn.execute("UPDATE applications SET status='invite_sent' WHERE application_id=%s", (app,))
    return app


def test_coding_problem_validation(conn):
    with conn.transaction(force_rollback=True):
        _mk_problem(conn, "P1", 1, "dp", wrongs=("0",))
        with pytest.raises(psycopg.errors.RaiseException, match="PROBLEM_WRONG_CODES"):
            with conn.transaction():
                conn.execute("UPDATE coding_problem SET status='validated', validated_at=now() WHERE problem_id='P1'")
        _mk_problem(conn, "P2", 1, "dp", cases=False)
        with pytest.raises(psycopg.errors.RaiseException, match="PROBLEM_GRADING_SET"):
            with conn.transaction():
                conn.execute("UPDATE coding_problem SET status='validated', validated_at=now() WHERE problem_id='P2'")
        _mk_problem(conn, "P3", 1, "dp", kill_all=False)
        with pytest.raises(psycopg.errors.RaiseException, match="PROBLEM_WRONG_NOT_KILLED"):
            with conn.transaction():
                conn.execute("UPDATE coding_problem SET status='validated', validated_at=now() WHERE problem_id='P3'")
        _mk_problem(conn, "P4", 1, "dp")
        conn.execute("UPDATE coding_problem SET status='validated', validated_at=now() WHERE problem_id='P4'")
        for bad in ["UPDATE coding_problem SET type='array' WHERE problem_id='P4'",                 # algo_type 키만
                    "UPDATE coding_problem SET mode='file' WHERE problem_id='P4'",
                    "UPDATE coding_problem SET status='approved' WHERE problem_id='P4'",            # 승인자 필요
                    "INSERT INTO coding_wrong_code VALUES ('P4',1,'9','typo','python','x')"]:       # minor·major·NULL
            with pytest.raises(psycopg.Error):
                with conn.transaction():
                    conn.execute(bad)
        conn.execute("INSERT INTO coding_wrong_code VALUES ('P4',1,'7',NULL,'java','x')")          # 3번 대체 오답은 kind 없음


def test_coding_session_flow(conn):
    with conn.transaction(force_rollback=True):
        sub = conn.execute("SELECT min(application_id) FROM applications WHERE status='submitted'").fetchone()[0]
        with pytest.raises(psycopg.errors.RaiseException, match="CODING_SESSION_STATUS"):
            with conn.transaction():
                conn.execute("INSERT INTO coding_session (application_id) VALUES (%s)", (sub,))
        app = _scheduled_app(conn)
        sid = conn.execute("INSERT INTO coding_session (application_id, graph_version) VALUES (%s,'g1') RETURNING session_id",
                           (app,)).fetchone()[0]
        with pytest.raises(psycopg.errors.UniqueViolation):                                          # 지금은 1회만
            with conn.transaction():
                conn.execute("INSERT INTO coding_session (application_id) VALUES (%s)", (app,))
        for pid, slot, typ in [("A1", 1, "dp"), ("A2", 2, "dp"), ("A3", 2, "greedy")]:
            _mk_problem(conn, pid, slot, typ)
            conn.execute("""UPDATE coding_problem SET status='approved', validated_at=now(), approved_by='hr01',
                            approved_at=now() WHERE problem_id=%s""", (pid,))
        _mk_problem(conn, "D1", 1, "hash")                                                            # draft
        att = "INSERT INTO coding_attempt (session_id, slot, problem_id, version) VALUES (%s,%s,%s,1) RETURNING attempt_id"
        for slot, pid, err in [(1, "D1", "ATTEMPT_NOT_APPROVED"), (1, "A2", "ATTEMPT_SLOT")]:
            with pytest.raises(psycopg.errors.RaiseException, match=err):
                with conn.transaction():
                    conn.execute(att, (sid, slot, pid))
        a1 = conn.execute(att, (sid, 1, "A1")).fetchone()[0]                                          # language NULL 허용
        with pytest.raises(psycopg.errors.RaiseException, match="ATTEMPT_SAME_TYPE"):
            with conn.transaction():
                conn.execute(att, (sid, 2, "A2"))
        conn.execute(att, (sid, 2, "A3"))
        # 쓰인 판본은 고칠 수 없음, retired만
        for bad in ["UPDATE coding_problem SET statement='고침' WHERE problem_id='A1'",
                    "DELETE FROM coding_case WHERE problem_id='A1' AND case_no=1",
                    "INSERT INTO coding_wrong_code VALUES ('A1',1,'5','major','python','x')"]:
            with pytest.raises(psycopg.errors.RaiseException, match="PROBLEM_USED"):
                with conn.transaction():
                    conn.execute(bad)
        conn.execute("UPDATE coding_problem SET status='retired', retired_at=now(), retired_by='hr01@jeongdol.com', retire_reason='시험용 내리기' WHERE problem_id='A1'")   # 0039: 내릴 때는 사유·담당관이 함께 들어간다
        # 제출: 코드 원문, 설명 1500자 상한
        sub_sql = """INSERT INTO coding_submission (attempt_id, language, code, note, case_verdicts, group_scores, partial_score)
                     VALUES (%s,'python','print(1)',%s,'{}','{}',80)"""
        conn.execute(sub_sql, (a1, "설명"))
        with pytest.raises(psycopg.errors.CheckViolation):
            with conn.transaction():
                conn.execute(sub_sql, (a1, "가" * 1501))
        # 결과: related는 tier 3만, 유형 키만, S1 호출 6 이하
        tier3 = conn.execute("SELECT min(doc_id) FROM company_docs WHERE tier=3").fetchone()[0]
        tier2 = conn.execute("SELECT min(doc_id) FROM company_docs WHERE tier=2").fetchone()[0]
        res = """INSERT INTO coding_result (session_id, related_doc_ids, s1_llm_calls, hyde_variant, critic_overlap_types, s1_trace)
                 VALUES (%s,%s,%s,'D2',%s,'{"top3":[]}')"""
        for args, err in [(([tier2], 3, ["dp"]), psycopg.errors.RaiseException),
                          (([tier3], 3, ["dijkstra"]), psycopg.errors.RaiseException),
                          (([tier3], 7, ["dp"]), psycopg.errors.CheckViolation)]:
            with pytest.raises(err):
                with conn.transaction():
                    conn.execute(res, (sid, *args))
        conn.execute(res, (sid, [tier3], 6, ["dp"]))


# ── 0021 면접 난이도 밴드 기록 (코딩 TRD CT-37) ─────────────────
def test_coding_band_columns(conn):
    with conn.transaction(force_rollback=True):
        app = _scheduled_app(conn)
        sid = conn.execute("INSERT INTO coding_session (application_id) VALUES (%s) RETURNING session_id", (app,)).fetchone()[0]
        ok = """INSERT INTO coding_result (session_id, interview_band, band_source, band_score, band_items, band_reason, rule_band,
                band_model, band_prompt_version, nli_check)
                VALUES (%s,'중',%s,%s,'{"total":62}','이유',%s,'m','v1','[{"doc":"UNT-A01#UNT-A01","contradiction":false}]')"""
        for args in [("auto", 50, "중"), ("llm", 101, "중"), ("llm", 50, "보통")]:
            with pytest.raises(psycopg.errors.CheckViolation):
                with conn.transaction():
                    conn.execute(ok, (sid, *args))
        conn.execute(ok, (sid, "rule", 62.5, "중"))                     # LLM 실패 시 rule


# ── 0022 코퍼스 판: sec 번호가 바뀌어도 기록 근거가 남는다 (실험실 0절) ─────────
def test_sec_renumber_keeps_evidence(conn, tmp_path):
    app = conn.execute("""SELECT a.application_id FROM applications a JOIN candidates c USING (candidate_id)
                          WHERE candidate_code='T01' AND posting_code='JP-BE-01'""").fetchone()[0]
    old_text = conn.execute("SELECT chunk_text FROM doc_chunks WHERE chunk_id='PRJ-TKT-3#s1'").fetchone()[0]
    with conn.transaction():
        conn.execute("""INSERT INTO resume_evidence (application_id, query_kind, unit_ids, chunk_id, rank)
                        VALUES (%s,'tech_vs_project','{1}','PRJ-TKT-3#s1',1)""", (app,))
    conn.commit()
    src = (ROOT / "corpus" / "01_3급프로젝트.md").read_text(encoding="utf-8")
    head, tail = src.split("doc=PRJ-TKT-3;", 1)
    f = tmp_path / "01_3급프로젝트.md"
    f.write_text(head + "doc=PRJ-TKT-3;" + tail.replace("sec=s1;", "sec=s91;", 1), encoding="utf-8")   # 1110처럼 번호 바뀜
    url = os.environ["TEST_DATABASE_URL"].replace("+psycopg", "")
    load_docs.main([str(f), "--replace", "--corpus-version", "t4", "--db-url", url])
    conn.commit()
    assert conn.execute("SELECT count(*) FROM doc_chunks WHERE chunk_id='PRJ-TKT-3#s1'").fetchone()[0] == 0   # 검색에서는 사라짐
    row = conn.execute("""SELECT e.corpus_version, v.chunk_text FROM resume_evidence e
                          JOIN chunk_versions v USING (corpus_version, chunk_id)
                          WHERE e.application_id=%s AND e.chunk_id='PRJ-TKT-3#s1'""", (app,)).fetchone()
    assert row == ("t3", old_text)                                                    # 기록은 옛 판 원문으로 남음
    with conn.transaction():
        conn.execute("DELETE FROM resume_evidence WHERE application_id=%s", (app,))
    conn.commit()
    load_docs.main([str(ROOT / "corpus" / "01_3급프로젝트.md"), "--replace", "--corpus-version", "t5", "--db-url", url])
    conn.commit()


# ── 0024 화상 면접 저장 (11-10 실험실 요청·확인) ─────────────────
def test_interview_flow(conn):
    with conn.transaction(force_rollback=True):
        ver = conn.execute("SELECT corpus_version FROM corpus_versions WHERE is_active").fetchone()[0]
        chunk = {t: conn.execute("SELECT min(chunk_id) FROM chunk_versions WHERE corpus_version=%s AND tier=%s",
                                 (ver, t)).fetchone()[0] for t in (0, 1, 2, 3)}
        app = _scheduled_app(conn)
        sess = "INSERT INTO interview_session (application_id, graph_version, corpus_version, start_band, band_source, consent_api) VALUES (%s,'1109k',%s,'중','default',true) RETURNING session_id"
        with pytest.raises(psycopg.errors.RaiseException, match="INTERVIEW_SESSION_STATUS"):   # 안내 발송됨에서는 안 됨
            with conn.transaction():
                conn.execute(sess, (app, ver))
        conn.execute("UPDATE applications SET status='coding' WHERE application_id=%s", (app,))
        sid = conn.execute(sess, (app, ver)).fetchone()[0]
        turn = """INSERT INTO interview_turn (session_id, item, kind, track, band, depth, question, answer, answer_status, min_tier,
                  retry_of, retry_reason) VALUES (%s,%s,%s,%s,%s,%s,'질문',%s,%s,%s,%s,%s)"""
        conn.execute(turn, (sid, 1, "q1", "nontech", None, None, "답", "ok", 3, None, None))
        conn.execute(turn, (sid, 3, "main", "tech", "중", 0, "답", "ok", 3, None, None))
        conn.execute(turn, (sid, 4, "f1", "tech", "중", 1, None, "quit", 2, None, None))         # 중단: answer NULL
        conn.execute(turn, (sid, 5, "retry", "tech", "하", 1, "답", "ok", 3, 4, "off_target"))  # 꼬리 1 재질문 깊이 1
        conn.execute(turn, (sid, 12, "f2", "tech", "중", 2, "답", "ok", 1, None, None))          # item은 1 이상이면 됨
        for args in [(sid, 6, "main", "tech", "중", 1, "답", "ok", 3, None, None),      # main 깊이 0만
                     (sid, 7, "f1", "tech", "중", 2, "답", "ok", 2, None, None),        # f1 깊이 1만
                     (sid, 8, "q2", "nontech", None, 0, "답", "ok", 3, None, None),     # nontech 깊이 NULL
                     (sid, 9, "main", "nontech", None, None, "답", "ok", 3, None, None),# main은 tech
                     (sid, 0, "q1", "nontech", None, None, "답", "ok", 3, None, None)]: # item ≥ 1
            with pytest.raises(psycopg.errors.CheckViolation):
                with conn.transaction():
                    conn.execute(turn, args)
        ev = "INSERT INTO interview_evidence (session_id, item, role, corpus_version, chunk_id) VALUES (%s,%s,%s,%s,%s)"
        conn.execute(ev, (sid, 3, "question", ver, chunk[3]))
        conn.execute(ev, (sid, 3, "card", ver, chunk[0]))          # tier 0은 경로 검사 안 함 (min_tier 3이어도 됨)
        conn.execute(ev, (sid, 1, "talent", ver, chunk[0]))
        conn.execute(ev, (sid, 4, "eval", ver, chunk[2]))           # min_tier 2 ≤ tier 2
        conn.execute(ev, (sid, 12, "gen", ver, chunk[1]))           # min_tier 1 ≤ tier 1
        with pytest.raises(psycopg.errors.RaiseException, match="EVIDENCE_ROUTE"):
            with conn.transaction():
                conn.execute(ev, (sid, 3, "eval", ver, chunk[2]))   # 문항 3 min_tier 3 인데 tier 2 근거
        with pytest.raises(psycopg.errors.RaiseException, match="EVIDENCE_ROUTE"):
            with conn.transaction():
                conn.execute("UPDATE interview_turn SET min_tier=3 WHERE session_id=%s AND item=4", (sid,))
        with pytest.raises(psycopg.errors.CheckViolation):
            with conn.transaction():
                conn.execute(ev, (sid, 3, "hint", ver, chunk[3]))
        # 평가·결과
        conn.execute("INSERT INTO interview_eval (session_id, item, scores, total) VALUES (%s,3,'{\"accuracy\":3}',72.5)", (sid,))
        with pytest.raises(psycopg.errors.CheckViolation):
            with conn.transaction():
                conn.execute("INSERT INTO interview_eval (session_id, item, card_signal_met) VALUES (%s,4,true)", (sid,))
        conn.execute("""INSERT INTO interview_result (session_id, tech_score, recommendation, final_route, report)
                        VALUES (%s,71,'extra_interview','min_tier','{}')""", (sid,))
        # LLM 감사: tier 1·2가 외부로 가면 뷰에 잡힘
        conn.execute("INSERT INTO interview_llm_call (session_id, item, provider, model, min_tier, purpose) VALUES (%s,4,'ollama','q','2','eval:f1')", (sid,))
        assert conn.execute("SELECT count(*) FROM v_interview_confidential_external WHERE session_id=%s", (sid,)).fetchone()[0] == 0
        conn.execute("INSERT INTO interview_llm_call (session_id, item, provider, model, min_tier, purpose) VALUES (%s,4,'anthropic','c','2','eval:f1')", (sid,))
        assert conn.execute("SELECT count(*) FROM v_interview_confidential_external WHERE session_id=%s", (sid,)).fetchone()[0] == 1
        # 최종 결정: 0025부터 report_ready에서만 (보고서 흐름은 test_final_report_flow)
        conn.execute("UPDATE applications SET status='interview' WHERE application_id=%s", (app,))
        with pytest.raises(psycopg.errors.RaiseException, match="DECISION_WRONG_STATUS"):
            with conn.transaction():
                conn.execute("INSERT INTO final_decisions (application_id, decision, decided_by) VALUES (%s,'pass','hr01')", (app,))
        with pytest.raises(psycopg.errors.RaiseException, match="STATUS_TRANSITION"):        # interview → final_pass 직행 없음
            with conn.transaction():
                conn.execute("UPDATE applications SET status='final_pass' WHERE application_id=%s", (app,))


def test_video_pairs(conn):
    rows = {r[0]: r[1:] for r in conn.execute(
        "SELECT query_kind, target_tiers, filter_by, method FROM retrieval_pairs WHERE phase='interview'")}
    assert set(rows) == {"video_main", "video_f1", "video_f2", "video_card", "video_talent"}
    assert rows["video_main"] == ([3], ["topic", "dept", "ct_band"], "hybrid")
    assert rows["video_f1"][0] == [2] and rows["video_f2"][0] == [1] and rows["video_card"][2] == "designated"


# ── 0025 종합(S3) 보고서·감정 참고 (11-11 종합 평가 세션 S3 초안) ─────────
def _interview_app(conn):
    """보고서 직전 상태: interview + 화상 세션(문항 1·3) + 코딩 결과(3번 점수) + 화상 결과."""
    ver = conn.execute("SELECT corpus_version FROM corpus_versions WHERE is_active").fetchone()[0]
    app = _scheduled_app(conn)
    conn.execute("UPDATE applications SET status='coding' WHERE application_id=%s", (app,))
    cs = conn.execute("INSERT INTO coding_session (application_id) VALUES (%s) RETURNING session_id", (app,)).fetchone()[0]
    conn.execute("INSERT INTO coding_result (session_id, q1_partial, q2_partial, q3_scaled) VALUES (%s,90,70,64)", (cs,))
    sid = conn.execute("""INSERT INTO interview_session (application_id, graph_version, corpus_version, start_band, band_source, consent_api)
                          VALUES (%s,'1109k',%s,'중','default',true) RETURNING session_id""", (app, ver)).fetchone()[0]
    turn = """INSERT INTO interview_turn (session_id, item, kind, track, band, depth, question, answer, answer_status, min_tier)
              VALUES (%s,%s,%s,%s,%s,%s,'질문','답','ok',3)"""
    conn.execute(turn, (sid, 1, "q1", "nontech", None, None))
    conn.execute(turn, (sid, 3, "main", "tech", "중", 0))
    conn.execute("INSERT INTO interview_result (session_id, tech_score, recommendation) VALUES (%s,71,'extra_interview')", (sid,))
    conn.execute("UPDATE applications SET status='interview' WHERE application_id=%s", (app,))
    return app, sid, ver


REPORT = """INSERT INTO final_report (application_id, interview_session_id, graph_version, corpus_version, status, checks, judge,
            conclusion, conclusion_reason, judge_calls) VALUES (%s,%s,'s3v1',%s,%s,%s,%s,%s,%s,1) RETURNING report_id"""
JUDGE = json.dumps({"tech_strengths": [{"text": "그래프 탐색", "refs": [], "repeated": False}],
                    "tech_weaknesses": [{"text": "a", "repeated": True}, {"text": "b", "repeated": False}],
                    "nontech": [], "contradictions": [{"text": "c"}], "overall": "총평", "followup_questions": []})


def test_final_report_flow(conn):
    with conn.transaction(force_rollback=True):
        app, sid, ver = _interview_app(conn)
        other = conn.execute("SELECT min(corpus_version) FROM corpus_versions WHERE corpus_version <> %s", (ver,)).fetchone()[0]
        # 판이 다르면, judge 실패(delayed)인데 결론이 있으면, 결론에 이유가 없으면 거부
        with pytest.raises(psycopg.errors.RaiseException, match="EVIDENCE_OTHER_VERSION"):
            with conn.transaction():
                conn.execute(REPORT, (app, sid, other, "ok", "[]", JUDGE, "recommend", "이유"))
        for args in [("delayed", "[]", None, "recommend", "이유"), ("ok", "[]", JUDGE, "recommend", " ")]:
            with pytest.raises(psycopg.errors.CheckViolation):
                with conn.transaction():
                    conn.execute(REPORT, (app, sid, ver, *args))
        with pytest.raises(psycopg.errors.RaiseException, match="STATUS_NEEDS_REPORT"):
            with conn.transaction():
                conn.execute("UPDATE applications SET status='report_ready' WHERE application_id=%s", (app,))
        rid = conn.execute(REPORT, (app, sid, ver, "ok", '["결시 없음"]', JUDGE, "hold", "V5 자동 보류")).fetchone()[0]
        with pytest.raises(psycopg.errors.RaiseException, match="REPORT_IMMUTABLE"):
            with conn.transaction():
                conn.execute("UPDATE final_report SET conclusion='recommend' WHERE report_id=%s", (rid,))
        # 근거: 그 지원 건 기록만
        skill_q = "SELECT min(resume_skill_id) FROM resume_skills s JOIN resumes r USING (resume_id) WHERE r.application_id {} %s"
        unit = conn.execute(skill_q.format("="), (app,)).fetchone()[0]          # 0027: judge가 읽는 resume_skills 행
        far = conn.execute(skill_q.format("<>"), (app,)).fetchone()[0]
        ref = "INSERT INTO final_report_ref (report_id, section, ord, n, src, ref_id, quote, talent_id) VALUES (%s,%s,1,%s,%s,%s,'답',%s)"
        conn.execute(ref, (rid, "tech_strength", 1, "turn", "3", None))
        conn.execute(ref, (rid, "tech_strength", 2, "resume_skill", str(unit), None))
        conn.execute(ref, (rid, "tech_strength", 3, "resume_essay", "기술수행경험", None))
        conn.execute(ref, (rid, "nontech", 1, "turn", "1", "OWN"))
        for args in [(rid, "tech_weakness", 1, "turn", "9", None),          # 없는 문항
                     (rid, "tech_weakness", 1, "coding", "3", None),        # 응시 기록 없음
                     (rid, "tech_weakness", 1, "resume_skill", str(far), None),   # 다른 지원자 이력서
                     (rid, "tech_weakness", 1, "resume_essay", "지원동기", None),     # 기술수행경험만
                     (rid, "tech_weakness", 1, "screening", "HRQ-X-R1", None)]:
            with pytest.raises(psycopg.errors.RaiseException, match="REPORT_REF_SCOPE"):
                with conn.transaction():
                    conn.execute(ref, args)
        with pytest.raises(psycopg.errors.CheckViolation):                  # nontech는 talent_id 필수
            with conn.transaction():
                conn.execute(ref, (rid, "nontech", 2, "turn", "1", None))
        # 화면: hold는 빈칸, 점수는 원 표에서, S2 추천은 상세 칸
        row = conn.execute("""SELECT conclusion_display, coding_q3_score, tech_score, detail_coding_q1, detail_interview_recommendation
                              FROM v_final_report_display WHERE report_id=%s""", (rid,)).fetchone()
        assert row == ("", 64, 71, 90, "extra_interview")
        cmp_cols = [d.name for d in conn.execute("SELECT * FROM v_final_compare LIMIT 0").description]
        assert not any(k in c for c in cmp_cols for k in ("total", "sum", "combined", "affect"))     # 합산 칸 없음 (D6)
        assert conn.execute("SELECT repeated_weaknesses, checks_count FROM v_final_compare WHERE report_id=%s",
                            (rid,)).fetchone() == (1, 2)
        # 결정: report_ready에서만, 그 지원 건 보고서와 함께 (0030: 공고 마감 뒤)
        conn.execute("UPDATE applications SET status='report_ready' WHERE application_id=%s", (app,))
        _close_posting(conn, app)
        fd = "INSERT INTO final_decisions (application_id, decision, decided_by, report_id) VALUES (%s,%s,'hr01',%s)"
        with pytest.raises(psycopg.errors.RaiseException, match="DECISION_STALE_REPORT"):
            with conn.transaction():
                conn.execute(fd, (app, "pass", None))
        with pytest.raises(psycopg.errors.RaiseException, match="STATUS_NEEDS_DECISION"):
            with conn.transaction():
                conn.execute("UPDATE applications SET status='final_pass' WHERE application_id=%s", (app,))
        conn.execute(fd, (app, "hold", rid))
        conn.execute(fd, (app, "reject", rid))
        with pytest.raises(psycopg.errors.RaiseException, match="DECISION_APPEND_ONLY"):
            with conn.transaction():
                conn.execute("DELETE FROM final_decisions WHERE application_id=%s", (app,))
        conn.execute("UPDATE applications SET status='final_fail' WHERE application_id=%s", (app,))


def test_final_llm_audit(conn):
    with conn.transaction(force_rollback=True):
        app, sid, ver = _interview_app(conn)
        call = "INSERT INTO final_report_llm_call (application_id, node, attempt, provider, model, min_tier) VALUES (%s,%s,%s,%s,'m',%s)"
        conn.execute(call, (app, "judge", 1, "anthropic", 3))
        conn.execute(call, (app, "affect_agent", 1, "ollama", 3))
        assert conn.execute("SELECT count(*) FROM v_final_confidential_external WHERE application_id=%s", (app,)).fetchone()[0] == 0
        conn.execute(call, (app, "judge", 2, "anthropic", 2))                # tier 2 글이 외부로 → 뷰에 잡힘
        assert conn.execute("SELECT count(*) FROM v_final_confidential_external WHERE application_id=%s", (app,)).fetchone()[0] == 1
        for args in [(app, "affect_agent", 1, "anthropic", 3),             # 감정 에이전트는 온프레미스만
                     (app, "judge", 4, "anthropic", 3)]:                    # judge 호출 상한 3
            with pytest.raises(psycopg.errors.CheckViolation):
                with conn.transaction():
                    conn.execute(call, args)


def test_affect_reference_only(conn):
    """0025 + 0031: 감정은 동의·켜짐·완료일 때만, 얼굴만(목소리·거리 칸 사용 안 함), PAD·지표 5개는 판과 함께."""
    with conn.transaction(force_rollback=True):
        app, sid, ver = _interview_app(conn)
        aff = "INSERT INTO interview_affect (session_id, item, face_frames, face_found) VALUES (%s,%s,30,%s)"
        with pytest.raises(psycopg.errors.RaiseException, match="AFFECT_NOT_ALLOWED"):      # 실행 기록 없음
            with conn.transaction():
                conn.execute(aff, (sid, 3, 20))
        run = "INSERT INTO interview_affect_run (session_id, consent, enabled, status, pad_map_version, trait_formula_version) VALUES (%s,%s,%s,%s,%s,%s)"
        for args in [(sid, False, True, "done", None, None), (sid, True, False, "done", None, None),   # 동의 없음·꺼짐인데 done
                     (sid, True, True, "done", None, None)]:                                       # 0031: done이면 판 필수
            with pytest.raises(psycopg.errors.CheckViolation):
                with conn.transaction():
                    conn.execute(run, args)
        conn.execute("INSERT INTO pad_map_version VALUES ('pad-t1','테스트 출처')")
        conn.execute("INSERT INTO trait_formula_version VALUES ('tf-t1','가설 식')")
        conn.execute(run, (sid, True, True, "done", "pad-t1", "tf-t1"))
        with pytest.raises(psycopg.errors.CheckViolation):                   # 도구 호출 ≤ 2 (18:22)
            with conn.transaction():
                conn.execute("UPDATE interview_affect_run SET agent_tool_calls=3 WHERE session_id=%s", (sid,))
        with pytest.raises(psycopg.errors.CheckViolation):                   # 찾은 프레임 ≤ 뽑은 프레임
            with conn.transaction():
                conn.execute(aff, (sid, 3, 31))
        for sql in ["INSERT INTO interview_affect (session_id, item, face_frames, face_found, distance) VALUES (%s,3,30,20,0.4)",
                    "INSERT INTO interview_affect (session_id, item, face_frames, face_found, voice_seconds) VALUES (%s,3,30,20,5)"]:
            with pytest.raises(psycopg.errors.RaiseException, match="AFFECT_VOICE_UNUSED"):   # 목소리·거리 칸 사용 안 함
                with conn.transaction():
                    conn.execute(sql, (sid,))
        conn.execute(aff, (sid, 3, 20))
        conn.execute(aff, (sid, 1, 25))
        val = "INSERT INTO interview_affect_value VALUES (%s,%s,%s,%s,%s)"
        for item, ax, v in [(3, "neutral", 0.7), (3, "fear", 0.3), (1, "happy", 0.6), (1, "neutral", 0.4)]:
            conn.execute(val, (sid, item, "face", ax, v))
        for args, err in [((sid, 3, "voice", "fear", 0.8), "AFFECT_VOICE_UNUSED"),
                          ((sid, 3, "face", "confidence", 0.5), "AFFECT_AXIS")]:            # 지표 축은 원값 표에 못 씀
            with pytest.raises(psycopg.errors.RaiseException, match=err):
                with conn.transaction():
                    conn.execute(val, args)
        conn.execute("INSERT INTO interview_affect_pad VALUES (%s,3,-0.2,0.5,0.1), (%s,1,0.4,0.1,0.2)", (sid, sid))
        with pytest.raises(psycopg.errors.CheckViolation):
            with conn.transaction():
                conn.execute("UPDATE interview_affect_pad SET p=1.5 WHERE session_id=%s AND item=3", (sid,))
        tr = "INSERT INTO interview_affect_trait VALUES (%s,%s,%s,%s)"
        for item, vals in [(3, (40, 30, 80, 45, 35)), (1, (70, 75, 20, 65, 70))]:
            for t, v in zip(("confidence", "stability", "tension", "openness", "passion"), vals):
                conn.execute(tr, (sid, item, t, v))
        with pytest.raises(psycopg.errors.RaiseException, match="AFFECT_AXIS"):       # 원값 축은 지표 표에 못 씀
            with conn.transaction():
                conn.execute(tr, (sid, 3, "fear", 50))
        with pytest.raises(psycopg.errors.RaiseException, match="AFFECT_AXIS"):       # pad_map은 감정 7개만
            with conn.transaction():
                conn.execute("INSERT INTO pad_map VALUES ('pad-t1','passion',0,0,0)")
        # 방사형 = 지표 5개 평균·표준편차, 원값 7감정은 따로, z값
        radar = dict(conn.execute("SELECT trait, value FROM v_interview_affect_avg WHERE session_id=%s", (sid,)).fetchall())
        assert set(radar) == {"confidence", "stability", "tension", "openness", "passion"} and radar["tension"] == pytest.approx(50)
        assert conn.execute("SELECT value FROM v_interview_emotion_avg WHERE session_id=%s AND emotion='neutral'",
                            (sid,)).fetchone()[0] == pytest.approx(0.55)
        z = conn.execute("SELECT z FROM v_interview_affect_trait_z WHERE session_id=%s AND item=3 AND trait='tension'", (sid,)).fetchone()[0]
        assert z == pytest.approx(0.7071, abs=1e-3)
        note = "INSERT INTO affect_note (session_id, item, body) VALUES (%s,%s,%s)"
        conn.execute(note, (sid, 3, "3번 문항에서 표정 기반 긴장 지표가 평소보다 높음"))
        conn.execute(note, (sid, None, "면접 전체 한 단락"))
        for body in ["긴장을 숨김", "답변이 거짓일 수 있음", "의도적으로 감춤"]:   # 해석 낱말 금지
            with pytest.raises(psycopg.errors.CheckViolation):
                with conn.transaction():
                    conn.execute(note, (sid, None if body[0] == "긴" else 3, body))
        with pytest.raises(psycopg.errors.RaiseException, match="AFFECT_NOT_ALLOWED"):      # 값이 있는데 동의 철회
            with conn.transaction():
                conn.execute("UPDATE interview_affect_run SET consent=false, status='no_consent' WHERE session_id=%s", (sid,))


def test_affect_not_in_scoring_views(conn):
    """D12: 감정 표를 읽는 뷰는 감정 뷰 3개뿐. 채점·보고서·비교·순위·1차·화상 뷰는 감정 표에 의존하지 않는다(0031 새 표 포함)."""
    rows = conn.execute("""
        SELECT DISTINCT v.relname, t.relname FROM pg_depend d
        JOIN pg_rewrite r ON r.oid = d.objid JOIN pg_class v ON v.oid = r.ev_class
        JOIN pg_class t ON t.oid = d.refobjid
        WHERE v.relkind = 'v' AND v.relname <> t.relname
          AND t.relname IN ('interview_affect','interview_affect_value','interview_affect_run','affect_note','affect_axis',
                            'interview_affect_pad','interview_affect_trait','pad_map','pad_map_version','trait_formula_version')""").fetchall()
    assert {v for v, _ in rows} == {"v_interview_affect_avg", "v_interview_emotion_avg", "v_interview_affect_trait_z"}
    # 감정 뷰끼리만 서로 읽음 (채점·순위 뷰가 감정 뷰를 읽지 않음)
    rows = conn.execute("""
        SELECT DISTINCT v.relname FROM pg_depend d
        JOIN pg_rewrite r ON r.oid = d.objid JOIN pg_class v ON v.oid = r.ev_class
        JOIN pg_class t ON t.oid = d.refobjid
        WHERE v.relkind = 'v' AND v.relname <> t.relname AND t.relname LIKE 'v_interview_%%affect%%'""").fetchall()
    assert {r[0] for r in rows} <= {"v_interview_affect_trait_z"}
    # 채점·judge가 읽는 표에 감정 칸이 없음
    cols = conn.execute("""SELECT table_name, column_name FROM information_schema.columns
                           WHERE table_name IN ('interview_eval','interview_result','interview_turn','final_report','coding_result',
                                                'v_final_ranking','v_final_report_display','v_final_compare','rank_comparison','llm_ranking')
                             AND (column_name ~ '(affect|emotion|face|voice)')""").fetchall()
    assert cols == []


# ── 0026 응시 안내·불참·보관 + 평가 순위·예비 합격자·공고 평가 완료 (11-11) ─────────
def _close_posting(conn, app, by="hr01"):
    """담당자 재량 마감 (0030). 공고 평가 완료·최종 결정에 필요."""
    conn.execute("""UPDATE job_postings SET closed_at=now(), closed_by=%s
                    WHERE posting_code=(SELECT posting_code FROM applications WHERE application_id=%s) AND closed_at IS NULL""",
                 (by, app))


def _new_app(conn, posting, code):
    cid = conn.execute("INSERT INTO candidates (candidate_code) VALUES (%s) RETURNING candidate_id", (code,)).fetchone()[0]
    return conn.execute("""INSERT INTO applications (candidate_id, posting_code, as_of) VALUES (%s,%s,current_date)
                           RETURNING application_id""", (cid, posting)).fetchone()[0]


def _q3_problem(conn, grade):
    """3번 즉석 문제 (ai_live, validated면 배정 가능). 등급마다 하나."""
    pid = "Q3-" + grade
    if not conn.execute("SELECT 1 FROM coding_problem WHERE problem_id=%s", (pid,)).fetchone():
        conn.execute("""INSERT INTO coding_problem (problem_id, slot, grade, type, mode, origin, statement)
                        VALUES (%s,3,%s,'dp','stdin','ai_live','지문')""", (pid, grade))
        conn.execute("UPDATE coding_problem SET status='validated', validated_at=now() WHERE problem_id=%s", (pid,))
    return pid


def _reported(conn, app, q3, tech, conclusion, ago_min, grade="L3"):
    """invite_sent → coding → interview → 보고서 → report_ready (점수·결론·보고서 시각 지정)."""
    ver = conn.execute("SELECT corpus_version FROM corpus_versions WHERE is_active").fetchone()[0]
    cs = conn.execute("INSERT INTO coding_session (application_id) VALUES (%s) RETURNING session_id", (app,)).fetchone()[0]
    conn.execute("UPDATE applications SET status='coding' WHERE application_id=%s", (app,))
    conn.execute("INSERT INTO coding_result (session_id, q3_scaled) VALUES (%s,%s)", (cs, q3))
    if grade:
        conn.execute("INSERT INTO coding_attempt (session_id, slot, problem_id, version) VALUES (%s,3,%s,1)", (cs, _q3_problem(conn, grade)))
    sid = conn.execute("""INSERT INTO interview_session (application_id, graph_version, corpus_version, start_band, band_source, consent_api)
                          VALUES (%s,'1109k',%s,'중','default',true) RETURNING session_id""", (app, ver)).fetchone()[0]
    conn.execute("INSERT INTO interview_result (session_id, tech_score) VALUES (%s,%s)", (sid, tech))
    conn.execute("UPDATE applications SET status='interview' WHERE application_id=%s", (app,))
    rid = conn.execute("""INSERT INTO final_report (application_id, interview_session_id, graph_version, corpus_version, status,
                          judge, conclusion, conclusion_reason, created_at)
                          VALUES (%s,%s,'s3v1',%s,'ok','{}',%s,'이유', now() - make_interval(mins => %s)) RETURNING report_id""",
                       (app, sid, ver, conclusion, ago_min)).fetchone()[0]
    conn.execute("UPDATE applications SET status='report_ready' WHERE application_id=%s", (app,))
    return rid


def test_invite_deadline_and_no_show(conn):
    with conn.transaction(force_rollback=True):
        assert conn.execute("SELECT invite_days, notice_days, hold_days, retain_days FROM hiring_policy").fetchone() == (7, 3, 3, 3)
        a = _new_app(conn, "JP-BE-01", "IV1")
        with pytest.raises(psycopg.errors.RaiseException, match="INVITE_WRONG_STATUS"):     # 1차 합격 전 발송 불가
            with conn.transaction():
                conn.execute("INSERT INTO coding_invite (application_id, sent_by, token_hash) VALUES (%s,'hr01','x')", (a,))
        _invite(conn, a)
        sent, exp = conn.execute("SELECT sent_at, expires_at FROM coding_invite WHERE application_id=%s", (a,)).fetchone()
        assert exp - sent == datetime.timedelta(days=7)                                      # 링크 만료 = 발송 + 7일
        with pytest.raises(psycopg.errors.RaiseException, match="INVITE_IMMUTABLE"):
            with conn.transaction():
                conn.execute("UPDATE coding_invite SET expires_at = expires_at + interval '1 day' WHERE application_id=%s", (a,))
        with pytest.raises(psycopg.errors.UniqueViolation):                                  # 살아 있는 링크 1개
            with conn.transaction():
                conn.execute("INSERT INTO coding_invite (application_id, sent_by, token_hash) VALUES (%s,'hr01','y')", (a,))
        with pytest.raises(psycopg.errors.RaiseException, match="NO_SHOW_BEFORE_DEADLINE"):
            with conn.transaction():
                conn.execute("UPDATE applications SET status='no_show' WHERE application_id=%s", (a,))
        inv = conn.execute("SELECT invite_id FROM coding_invite WHERE application_id=%s", (a,)).fetchone()[0]
        for n in (1, 2, 3):
            conn.execute("INSERT INTO device_check (invite_id, try_no, ok, phase) VALUES (%s,%s,false,'interview')", (inv, n))
        with pytest.raises(psycopg.errors.RaiseException, match="DEVICE_TRIES"):            # 장치 점검 3회까지
            with conn.transaction():
                conn.execute("INSERT INTO device_check (invite_id, try_no, ok, phase) VALUES (%s,4,true,'interview')", (inv,))
        # 기한 지난 안내: 코딩 세션 불가 → 불참, 보관 기한 채움, 안내 대상
        b = _invite(conn, _new_app(conn, "JP-BE-01", "IV2"), sent_ago_days=8)
        for sql in ["INSERT INTO coding_session (application_id) VALUES (%s)",
                    "UPDATE applications SET status='coding' WHERE application_id=%s"]:
            with pytest.raises(psycopg.errors.RaiseException, match="INVITE_EXPIRED"):
                with conn.transaction():
                    conn.execute(sql, (b,))
        assert conn.execute("SELECT count(*) FROM v_invite_expired WHERE application_id=%s", (b,)).fetchone()[0] == 1
        conn.execute("UPDATE applications SET status='no_show' WHERE application_id=%s", (b,))
        left = conn.execute("SELECT retain_until - now() FROM applications WHERE application_id=%s", (b,)).fetchone()[0]
        assert datetime.timedelta(days=2, hours=23) < left <= datetime.timedelta(days=3)
        assert conn.execute("SELECT kind, overdue FROM v_notice_due WHERE application_id=%s", (b,)).fetchone() == ("no_show", False)   # 기한 1일 지남, 안내 3일 안
        conn.execute("INSERT INTO applicant_notice (application_id, kind, stage, sent_by) VALUES (%s,'no_show','coding','hr01')", (b,))
        assert conn.execute("SELECT count(*) FROM v_notice_due WHERE application_id=%s", (b,)).fetchone()[0] == 0
        with pytest.raises(psycopg.errors.RaiseException, match="NOTICE_APPEND_ONLY"):
            with conn.transaction():
                conn.execute("DELETE FROM applicant_notice WHERE application_id=%s", (b,))
        # 정책 값은 표 한 곳: 바꾸면 다음 안내부터 적용
        conn.execute("UPDATE hiring_policy SET invite_days = 14")
        c = _invite(conn, _new_app(conn, "JP-BE-01", "IV3"))
        assert conn.execute("SELECT expires_at - sent_at FROM coding_invite WHERE application_id=%s", (c,)).fetchone()[0] \
            == datetime.timedelta(days=14)


def test_ranking_and_posting_complete(conn):
    with conn.transaction(force_rollback=True):
        # 다른 앞 테스트 지원 건이 이 공고를 막지 않게, 테스트 전용 공고 하나를 씀
        conn.execute("""INSERT INTO job_postings (posting_code, job_family, title, career_level, min_relevant_months,
                        max_relevant_months, required_langs, topic, hrq_doc)
                        SELECT 'JP-TST-01', job_family, '순위 테스트', career_level, min_relevant_months, max_relevant_months,
                               required_langs, topic, hrq_doc FROM job_postings WHERE posting_code='JP-BE-01'""")
        apps = {}
        #  이름: (코딩 3번, tech, 결론, 보고서 n분 전)
        for name, args in {"A": (90, 60, "recommend", 5), "B": (90, 80, "recommend", 1), "C": (80, 95, "not_recommend", 9),
                           "D": (None, 99, "recommend", 3), "E": (75, 75, "recommend", 2), "F": (72, 71, "recommend", 4),
                           "G": (71, 90, "recommend", 6), "H": (70, 70, "recommend", 7), "I": (65, 99, "hold", 8)}.items():
            apps[name] = _invite(conn, _new_app(conn, "JP-TST-01", "RK" + name))
            _reported(conn, apps[name], *args)
        rows = {r[0]: r[1:] for r in conn.execute("""SELECT application_id, score_rank, preliminary, gate_pass, conclusion_display, hrq_doc,
                                                     rank_source, rank_in_posting FROM v_final_ranking WHERE posting_code='JP-TST-01'""")}
        by = {n: rows[a] for n, a in apps.items()}
        # 점수 순(score_rank): 코딩 3번 ↓ → tech ↓ → 보고서 이른 순, 점수 없음은 맨 뒤
        assert [n for n, _ in sorted(by.items(), key=lambda kv: kv[1][0])] == ["B", "A", "C", "E", "F", "G", "H", "I", "D"]
        # 0027: LLM 순위 판이 없으면 recommend는 '순위 대기'(점수 순으로 위), 그 밖은 아래. 예비 합격자 없음
        assert [n for n, _ in sorted(by.items(), key=lambda kv: kv[1][6])] == ["B", "A", "E", "F", "G", "H", "D", "C", "I"]
        assert {v[5] for n, v in by.items() if n not in "CI"} == {"pending"} and by["C"][5] == "score"
        # 0029: LLM 판이 없으면 추천 예비 0명 → 충원: 추천 아님 + 75 초과(C tech 95, I tech 99), 보류(I) 먼저
        assert {n for n, v in by.items() if v[1]} == {"C", "I"}
        # gate (D17, 0028 등급별): 모두 L3 → 코딩 ≥ 60 그리고 tech ≥ 70. A tech 60, D 코딩 없음 → 미충족
        assert {n for n, v in by.items() if v[2]} == {"B", "C", "E", "F", "G", "H", "I"}
        assert by["I"][3] == "" and by["B"][4] == "HRQ-BE-TKT"
        _rank_run(conn, "JP-TST-01", 1, "finalize", [apps[n] for n in "HGFEDBA"])   # LLM 순위 (점수 순과 다름)
        # 공고 평가 완료: 응시 중인 지원자가 있으면 최종 결정 거부 (D20)
        late = _invite(conn, _new_app(conn, "JP-TST-01", "RKZ"))
        assert conn.execute("SELECT posting_eval_complete('JP-TST-01')").fetchone()[0] is False
        rid = conn.execute("SELECT report_id FROM final_report WHERE application_id=%s", (apps["E"],)).fetchone()[0]
        fd = "INSERT INTO final_decisions (application_id, decision, decided_by, report_id, rank_at_decision) VALUES (%s,%s,'hr01',%s,99)"
        with pytest.raises(psycopg.errors.RaiseException, match="POSTING_EVAL_INCOMPLETE"):
            with conn.transaction():
                conn.execute(fd, (apps["E"], "pass", rid))
        conn.execute("UPDATE applications SET status='withdrawn' WHERE application_id=%s", (late,))
        assert conn.execute("SELECT complete FROM v_posting_eval_status WHERE posting_code='JP-TST-01'").fetchone() == (False,)  # 0030: 마감 전
        _close_posting(conn, apps["E"])
        assert conn.execute("SELECT complete, report_ready FROM v_posting_eval_status WHERE posting_code='JP-TST-01'").fetchone() == (True, 9)
        conn.execute(fd, (apps["E"], "pass", rid))                    # 예비 밖 지원자도 고를 수 있음 (D20)
        assert conn.execute("SELECT rank_at_decision, preliminary_at_decision FROM final_decisions WHERE application_id=%s",
                            (apps["E"],)).fetchone() == (4, True)        # 결정 당시 사본 = LLM 순위 4위 (입력값 99는 덮어씀)
        # 불합격 → 보관 기한 채움, 안내 대상
        rid_c = conn.execute("SELECT report_id FROM final_report WHERE application_id=%s", (apps["C"],)).fetchone()[0]
        conn.execute(fd, (apps["C"], "reject", rid_c))
        conn.execute("UPDATE applications SET status='final_fail' WHERE application_id=%s", (apps["C"],))
        assert conn.execute("SELECT retain_until IS NOT NULL FROM applications WHERE application_id=%s", (apps["C"],)).fetchone()[0]
        assert conn.execute("SELECT stage, kind FROM v_notice_due WHERE application_id=%s", (apps["C"],)).fetchone() == ("final", "reject")


def test_headcount_and_unused_schedules(conn):
    hc = dict(conn.execute("SELECT posting_code, headcount FROM job_postings WHERE posting_code LIKE 'JP-%'").fetchall())
    assert hc["JP-AI-01"] == 2 and hc["JP-BE-04"] == 1 and hc["JP-BE-02"] == 2 and hc["JP-BE-03"] is None   # 0031 C5
    assert not conn.execute("""SELECT count(*) FROM status_transitions
                               WHERE to_status='scheduled' OR (from_status='scheduled' AND to_status='coding')""").fetchone()[0]
    assert "사용 안 함" in conn.execute("SELECT obj_description('schedules'::regclass)").fetchone()[0]


# ── 0027 LLM 순위 에이전트 (rank_agent) ─────────────────────────────
def _rank_run(conn, posting, version, phase, order, inserted=None, fallback=()):
    conn.execute("INSERT INTO llm_ranking_run (posting_code, version, phase, application_id) VALUES (%s,%s,%s,%s)",
                 (posting, version, phase, inserted))
    for pos, app in enumerate(order, 1):
        conn.execute("INSERT INTO llm_ranking VALUES (%s,%s,%s,%s,%s)",
                     (posting, version, app, pos, "score_fallback" if app in fallback else "llm"))


def test_llm_ranking(conn):
    with conn.transaction(force_rollback=True):
        conn.execute("""INSERT INTO job_postings (posting_code, job_family, title, career_level, min_relevant_months,
                        max_relevant_months, required_langs, topic, hrq_doc)
                        SELECT 'JP-TST-02', job_family, 'LLM 순위 테스트', career_level, min_relevant_months, max_relevant_months,
                               required_langs, topic, hrq_doc FROM job_postings WHERE posting_code='JP-BE-01'""")
        A, B, C, X = (_invite(conn, _new_app(conn, "JP-TST-02", "LR" + n)) for n in "ABCX")
        _reported(conn, A, 95, 90, "recommend", 3)
        _reported(conn, B, 80, 80, "recommend", 2)
        _reported(conn, X, 99, 99, "not_recommend", 1)
        cmp = """INSERT INTO rank_comparison (posting_code, app_a, app_b, asked_order, phase, winner, reason, provider, model, fail_reason)
                 VALUES ('JP-TST-02',%s,%s,%s,'insert',%s,'이유','anthropic','m',%s)"""
        conn.execute(cmp, (B, A, "ab", "a", None))
        conn.execute(cmp, (B, A, "ba", "a", None))                       # 두 순서 모두 B 승
        for args, err in [((A, X, "ab", "a", None), "RANK_NOT_RECOMMEND"),   # 비추천은 비교 대상 아님
                          ((A, C, "ab", "a", None), "RANK_NOT_RECOMMEND")]:  # 보고서 없는 지원자
            with pytest.raises(psycopg.errors.RaiseException, match=err):
                with conn.transaction():
                    conn.execute(cmp, args)
        for args in [(A, A, "ab", "a", None), (A, B, "ab", None, None)]:      # 자기 자신, 실패인데 이유 없음
            with pytest.raises(psycopg.errors.CheckViolation):
                with conn.transaction():
                    conn.execute(cmp, args)
        with pytest.raises(psycopg.errors.RaiseException, match="RANK_APPEND_ONLY"):
            with conn.transaction():
                conn.execute("UPDATE rank_comparison SET winner='b' WHERE app_a=%s", (B,))
        _rank_run(conn, "JP-TST-02", 1, "insert", [A], inserted=A)
        _rank_run(conn, "JP-TST-02", 2, "insert", [B, A], inserted=B)           # 점수는 A가 높지만 LLM은 B 위
        assert conn.execute("SELECT array_agg(application_id ORDER BY position) FROM v_llm_ranking_latest WHERE posting_code='JP-TST-02'"
                            ).fetchone()[0] == [B, A]
        with pytest.raises(psycopg.errors.RaiseException, match="RANK_APPEND_ONLY"):
            with conn.transaction():
                conn.execute("DELETE FROM llm_ranking WHERE posting_code='JP-TST-02' AND version=1")
        with pytest.raises(psycopg.errors.UniqueViolation):                   # 같은 판에 같은 자리 둘
            with conn.transaction():
                _rank_run(conn, "JP-TST-02", 3, "insert", [A, A], inserted=A)
        rows = conn.execute("""SELECT application_id, rank_in_posting, rank_source, score_rank, preliminary FROM v_final_ranking
                               WHERE posting_code='JP-TST-02' ORDER BY rank_in_posting""").fetchall()
        assert rows == [(B, 1, "llm", 3, True), (A, 2, "llm", 2, True), (X, 3, "score", 1, True)]   # X = 충원(0029)
        # 공고 평가 완료(C 철회) 뒤에도 확정 패스 전에는 결정 거부
        conn.execute("UPDATE applications SET status='withdrawn' WHERE application_id=%s", (C,))
        _close_posting(conn, A)
        rid = conn.execute("SELECT report_id FROM final_report WHERE application_id=%s", (A,)).fetchone()[0]
        fd = "INSERT INTO final_decisions (application_id, decision, decided_by, report_id) VALUES (%s,'pass','hr01',%s)"
        with pytest.raises(psycopg.errors.RaiseException, match="POSTING_RANK_NOT_FINAL"):
            with conn.transaction():
                conn.execute(fd, (A, rid))
        _rank_run(conn, "JP-TST-02", 3, "finalize", [A, B], fallback=(B,))   # 확정 패스: 자리 교환, B는 비교 실패
        st = conn.execute("SELECT complete, rank_final, rank_finalized_at IS NOT NULL FROM v_posting_eval_status WHERE posting_code='JP-TST-02'").fetchone()
        assert st == (True, True, True)
        assert conn.execute("SELECT rank_source FROM v_final_ranking WHERE application_id=%s", (B,)).fetchone()[0] == "score_fallback"
        conn.execute(fd, (A, rid))
        assert conn.execute("SELECT rank_at_decision, preliminary_at_decision FROM final_decisions WHERE application_id=%s",
                            (A,)).fetchone() == (1, True)


# ── 0028 코딩 추천 기준 등급별 (11-11 14:1x) ─────────────────────────
def test_gate_by_grade(conn):
    with conn.transaction(force_rollback=True):
        assert dict(conn.execute("SELECT grade, min_q3 FROM gate_coding_by_grade").fetchall()) == \
            {"L1": 40, "L2": 51, "L3": 60, "L4": 60, "L5": 60}
        apps = {}
        for name, (q3, tech, grade) in {"L1ok": (40, 80, "L1"), "L1tech": (40, 69, "L1"), "L2no": (50, 90, "L2"),
                                        "L2ok": (51, 70, "L2"), "L5ok": (60, 70, "L5"), "L4no": (59.9, 99, "L4"),
                                        "nogr": (99, 99, None)}.items():
            apps[name] = _invite(conn, _new_app(conn, "JP-BE-01", "GT" + name))
            _reported(conn, apps[name], q3, tech, "recommend", 1, grade=grade)
        got = {n: conn.execute("SELECT gate_pass, coding_q3_grade, gate_coding_min FROM v_final_ranking WHERE application_id=%s",
                               (a,)).fetchone() for n, a in apps.items()}
        assert {n for n, v in got.items() if v[0]} == {"L1ok", "L2ok", "L5ok"}
        assert got["L2no"][1:] == ("L2", 51) and got["nogr"][1:] == (None, None)      # 3번 배정 없음 = 미충족
        conn.execute("UPDATE gate_coding_by_grade SET min_q3 = 50 WHERE grade = 'L2'")  # 값만 바꾸면 바로 반영
        assert conn.execute("SELECT gate_pass FROM v_final_ranking WHERE application_id=%s", (apps["L2no"],)).fetchone()[0]


# ── 0029 예비 합격자 충원 미달 + 3번 등급 검사 (계정주 11-11 15:02) ─────────
def test_preliminary_fill(conn):
    with conn.transaction(force_rollback=True):
        assert conn.execute("SELECT fill_score_min FROM hiring_policy").fetchone()[0] == 75
        conn.execute("""INSERT INTO job_postings (posting_code, job_family, title, career_level, min_relevant_months,
                        max_relevant_months, required_langs, topic, hrq_doc)
                        SELECT 'JP-TST-03', job_family, '충원 테스트', career_level, min_relevant_months, max_relevant_months,
                               required_langs, topic, hrq_doc FROM job_postings WHERE posting_code='JP-BE-01'""")
        apps = {}
        #  이름: (코딩 3번, 화상, 결론, 3번 등급)
        for name, (q3, tech, concl, grade) in {
                "R1": (90, 90, "recommend", "L3"),
                "H1": (76, 60, "hold", "L5"),               # 코딩 76 > 75 (경계 76), gate 아님(화상 60)
                "H2": (40, 76, "hold", "L1"),               # L1은 코딩 최고 40 → 화상 76만으로 편입, gate 충족 → H1보다 먼저
                "E1": (70, 80, "extra_interview", "L3"),
                "N1": (50, 90, "not_recommend", "L2"),
                "B75": (75, 75, "hold", "L5"),              # 75는 초과 아님 → 편입 안 됨
                "L3x": (70, 74, "hold", "L3")}.items():     # L3 코딩 최고 70 + 화상 74 → 편입 안 됨
            apps[name] = _invite(conn, _new_app(conn, "JP-TST-03", "PF" + name))
            _reported(conn, apps[name], q3, tech, concl, 1, grade=grade)
        _rank_run(conn, "JP-TST-03", 1, "finalize", [apps["R1"]])
        q = """SELECT application_id, preliminary_order, preliminary_reason FROM v_final_ranking
               WHERE posting_code='JP-TST-03' AND preliminary ORDER BY preliminary_order"""
        got = [(next(n for n, a in apps.items() if a == r[0]), r[1], r[2]) for r in conn.execute(q)]
        assert [(n, o) for n, o, _ in got] == [("R1", 1), ("H2", 2), ("H1", 3), ("E1", 4), ("N1", 5)]
        assert got[0][2] == {"kind": "recommend", "llm_position": 1}
        assert got[1][2] == {"kind": "shortfall_fill", "conclusion": "hold", "gate_pass": True, "over": ["tech"], "fill_score_min": 75}
        assert got[2][2]["over"] == ["coding"] and got[2][2]["gate_pass"] is False
        # 자리가 남으면 빈칸: 7명으로 늘려도 편입 가능한 사람은 5명뿐
        conn.execute("UPDATE hiring_policy SET preliminary_top = 7")
        assert conn.execute("SELECT count(*) FROM v_final_ranking WHERE posting_code='JP-TST-03' AND preliminary").fetchone()[0] == 5
        # 기준값은 설정 표: 74로 낮추면 L3x(화상 74)는 아직 아님, B75(75) 편입
        conn.execute("UPDATE hiring_policy SET fill_score_min = 74")
        names = {next(n for n, a in apps.items() if a == r[0]) for r in conn.execute(
            "SELECT application_id FROM v_final_ranking WHERE posting_code='JP-TST-03' AND preliminary")}
        assert names == {"R1", "H1", "H2", "E1", "N1", "B75"}
        conn.execute("UPDATE hiring_policy SET preliminary_top = 5, fill_score_min = 75")
        # 결정 당시 사본에 예비 이유 포함
        _close_posting(conn, apps["H2"])
        rid = conn.execute("SELECT report_id FROM final_report WHERE application_id=%s", (apps["H2"],)).fetchone()[0]
        conn.execute("INSERT INTO final_decisions (application_id, decision, decided_by, report_id) VALUES (%s,'pass','hr01',%s)",
                     (apps["H2"], rid))
        assert conn.execute("""SELECT preliminary_at_decision, preliminary_reason_at_decision->>'kind' FROM final_decisions
                               WHERE application_id=%s""", (apps["H2"],)).fetchone() == (True, "shortfall_fill")
        # 3번 등급 검사: 배정 문제 등급 = q3_grade
        cs = conn.execute("SELECT session_id FROM coding_session WHERE application_id=%s", (apps["E1"],)).fetchone()[0]
        conn.execute("UPDATE coding_result SET q3_grade='L3' WHERE session_id=%s", (cs,))
        with pytest.raises(psycopg.errors.RaiseException, match="Q3_GRADE_MISMATCH"):
            with conn.transaction():
                conn.execute("UPDATE coding_result SET q3_grade='L2' WHERE session_id=%s", (cs,))


# ── 0030 공고 마감 날짜·재량 마감 (아키텍처 11-11 14:23, 계정주 16:5x) ─────────
def test_posting_close(conn):
    with conn.transaction(force_rollback=True):
        conn.execute("""INSERT INTO job_postings (posting_code, job_family, title, career_level, min_relevant_months,
                        max_relevant_months, required_langs, topic, hrq_doc, apply_until, close_at)
                        SELECT 'JP-TST-04', job_family, '마감 테스트', career_level, min_relevant_months, max_relevant_months,
                               required_langs, topic, hrq_doc, now() - interval '10 days', now() + interval '3 days'
                        FROM job_postings WHERE posting_code='JP-BE-01'""")
        with pytest.raises(psycopg.errors.CheckViolation):                    # 지원 마감 < 전형 마감
            with conn.transaction():
                conn.execute("UPDATE job_postings SET apply_until = close_at + interval '1 day' WHERE posting_code='JP-TST-04'")
        # 응시 기한 = min(발송 + 7일, 전형 마감 3일 뒤)
        a = _invite(conn, _new_app(conn, "JP-TST-04", "PC1"))
        exp, close = conn.execute("""SELECT i.expires_at, p.close_at FROM coding_invite i JOIN applications a USING (application_id)
                                     JOIN job_postings p USING (posting_code) WHERE i.application_id=%s""", (a,)).fetchone()
        assert exp == close
        # 응시 중(코딩)인 지원자 + 응시 전 지원자
        b = _invite(conn, _new_app(conn, "JP-TST-04", "PC2"))
        conn.execute("INSERT INTO coding_session (application_id) VALUES (%s)", (b,))
        conn.execute("UPDATE applications SET status='coding' WHERE application_id=%s", (b,))
        for app, err in [(a, "NO_SHOW_BEFORE_DEADLINE"), (b, "NO_SHOW_POSTING_OPEN")]:   # 마감 전에는 불참 처리 불가
            with pytest.raises(psycopg.errors.RaiseException, match=err):
                with conn.transaction():
                    conn.execute("UPDATE applications SET status='no_show' WHERE application_id=%s", (app,))
        assert conn.execute("SELECT closed, complete FROM v_posting_eval_status WHERE posting_code='JP-TST-04'").fetchone() == (False, False)
        # 장치 점검 위치 칸 (0031: 화상 직전만, 회차는 링크 단위 합산)
        inv = conn.execute("SELECT invite_id FROM coding_invite WHERE application_id=%s", (a,)).fetchone()[0]
        with pytest.raises(psycopg.errors.CheckViolation):
            with conn.transaction():
                conn.execute("INSERT INTO device_check (invite_id, try_no, ok, phase) VALUES (%s,1,true,'lobby')", (inv,))
        conn.execute("INSERT INTO device_check (invite_id, try_no, ok, phase) VALUES (%s,1,false,'interview')", (inv,))
        conn.execute("INSERT INTO device_check (invite_id, try_no, ok, phase) VALUES (%s,2,true,'interview')", (inv,))
        # 담당자 재량 마감 → 링크 기한도 그 시각으로, 새 안내 불가, 멈춘 건 목록에 뜸
        with pytest.raises(psycopg.errors.CheckViolation):                    # 마감자 필수
            with conn.transaction():
                conn.execute("UPDATE job_postings SET closed_at=now() WHERE posting_code='JP-TST-04'")
        conn.execute("UPDATE job_postings SET closed_at=now(), closed_by='hr02', close_reason='장치 문제로 멈춘 건 정리' WHERE posting_code='JP-TST-04'")
        with pytest.raises(psycopg.errors.RaiseException, match="POSTING_CLOSE_IMMUTABLE"):
            with conn.transaction():
                conn.execute("UPDATE job_postings SET closed_at=NULL WHERE posting_code='JP-TST-04'")
        c = _new_app(conn, "JP-TST-04", "PC3")
        with pytest.raises(psycopg.errors.RaiseException, match="INVITE_POSTING_CLOSED"):
            with conn.transaction():
                _invite(conn, c)
        due = {r[0] for r in conn.execute("SELECT application_id FROM v_posting_close_due WHERE posting_code='JP-TST-04'")}
        assert due == {a, b}
        assert conn.execute("SELECT count(*) FROM v_invite_expired WHERE application_id=%s", (a,)).fetchone()[0] == 1
        with pytest.raises(psycopg.errors.RaiseException, match="INVITE_EXPIRED"):          # 마감 뒤 접속 불가
            with conn.transaction():
                conn.execute("UPDATE applications SET status='coding' WHERE application_id=%s", (a,))
        for app in (a, b):                                                    # 마감 뒤: 응시 전·응시 중 모두 no_show
            conn.execute("UPDATE applications SET status='no_show' WHERE application_id=%s", (app,))
        assert conn.execute("SELECT closed, complete, no_show FROM v_posting_eval_status WHERE posting_code='JP-TST-04'").fetchone() \
            == (True, True, 2)


# ── 0031 보류 3일 자동 불합격·재발송 없음·장치 점검 화상만·모집 인원 (계정주 11-11 18:1x) ─────────
def test_hold_expiry_and_invite_once(conn):
    with conn.transaction(force_rollback=True):
        a = _new_app(conn, "JP-BE-01", "HX1")
        sd = "INSERT INTO screening_decisions (application_id, decision, decided_by, decided_at) VALUES (%s,%s,%s,%s)"
        conn.execute(sd, (a, "hold", "hr01", datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=2)))
        with pytest.raises(psycopg.errors.RaiseException, match="HOLD_NOT_EXPIRED"):        # 보류 2일 → 아직
            with conn.transaction():
                conn.execute(sd, (a, "reject", "system:hold_expired", datetime.datetime.now(datetime.timezone.utc)))
        for by, dec in [("system:auto", "reject"), ("system:hold_expired", "pass")]:      # 다른 시스템 결정은 거부
            with pytest.raises(psycopg.errors.RaiseException, match="SYSTEM_DECISION"):
                with conn.transaction():
                    conn.execute(sd, (a, dec, by, datetime.datetime.now(datetime.timezone.utc)))
        b = _new_app(conn, "JP-BE-01", "HX2")
        conn.execute(sd, (b, "hold", "hr01", datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=3, minutes=1)))
        assert conn.execute("SELECT stage FROM v_hold_expired WHERE application_id=%s", (b,)).fetchone() == ("screening",)
        conn.execute(sd, (b, "reject", "system:hold_expired", datetime.datetime.now(datetime.timezone.utc)))
        conn.execute("UPDATE applications SET status='screen_rejected' WHERE application_id=%s", (b,))
        assert conn.execute("SELECT stage, kind FROM v_notice_due WHERE application_id=%s", (b,)).fetchone() == ("screening", "reject")
        assert conn.execute("SELECT retain_until IS NOT NULL FROM applications WHERE application_id=%s", (b,)).fetchone()[0]
        # 재발송 없음: 지원 건당 1회
        c = _invite(conn, _new_app(conn, "JP-BE-01", "HX3"))
        conn.execute("UPDATE coding_invite SET revoked_at=now() WHERE application_id=%s", (c,))
        with pytest.raises(psycopg.errors.UniqueViolation):
            with conn.transaction():
                conn.execute("INSERT INTO coding_invite (application_id, sent_by, token_hash) VALUES (%s,'hr01','again')", (c,))
        # 장치 점검 = 화상 직전만
        inv = _invite(conn, _new_app(conn, "JP-BE-01", "HX4"))
        inv = conn.execute("SELECT invite_id FROM coding_invite WHERE application_id=%s", (inv,)).fetchone()[0]
        conn.execute("INSERT INTO device_check (invite_id, try_no, ok) VALUES (%s,1,true)", (inv,))         # phase 기본 interview
        with pytest.raises(psycopg.errors.CheckViolation):
            with conn.transaction():
                conn.execute("INSERT INTO device_check (invite_id, try_no, ok, phase) VALUES (%s,2,true,'coding')", (inv,))
    hc = dict(conn.execute("SELECT posting_code, headcount FROM job_postings WHERE posting_code IN ('JP-BE-02','JP-BE-03')").fetchall())
    assert hc == {"JP-BE-02": 2, "JP-BE-03": None}


# ───────── 0034 지원자 계정·지원서 수정·문의·동의 기록 (E-01) ─────────
def test_0034_accounts_sessions_inquiries_and_consents(conn):
    cid = conn.execute("INSERT INTO candidates (candidate_code) VALUES ('ACC34') RETURNING candidate_id").fetchone()[0]
    acc = conn.execute("""INSERT INTO applicant_accounts (email, password_hash, name, phone, candidate_id)
                          VALUES ('Kim@Example.com', 'scrypt$x', '김지원', '010-1234-5678', %s) RETURNING account_id""", (cid,)).fetchone()[0]
    ins = "INSERT INTO applicant_accounts (email, password_hash, name, phone) VALUES (%s, %s, %s, %s)"
    expect_error(conn, ins, ("kim@example.com", "h", "다른 사람", "010"))            # 이메일은 대소문자 구분 없이 하나
    expect_error(conn, ins, ("noat", "h", "이름", "010"))                               # 이메일 형식
    expect_error(conn, ins, ("a@b.c", "h", "  ", "010"))                                # 이름 비어 있음
    expect_error(conn, ins, ("a@b.c", " ", "이름", "010"))                              # 비밀번호 해시 비어 있음
    expect_error(conn, "INSERT INTO applicant_accounts (email, password_hash, name, phone, candidate_id) VALUES ('c@d.e','h','이름','010',%s)", (cid,))   # 후보 하나에 계정 하나
    expect_error(conn, "UPDATE applicant_accounts SET rejoin_blocked_until = now() + interval '3 days' WHERE account_id=%s", (acc,))   # 탈퇴 전에는 재가입 제한 없음
    conn.execute("UPDATE applicant_accounts SET withdrawn_at = now(), rejoin_blocked_until = now() + interval '3 days' WHERE account_id=%s", (acc,))
    # 세션: 토큰은 해시만, 만료는 생성 뒤
    conn.execute("INSERT INTO applicant_sessions (token_hash, account_id, expires_at) VALUES ('h1', %s, now() + interval '1 day')", (acc,))
    expect_error(conn, "INSERT INTO applicant_sessions (token_hash, account_id, created_at, expires_at) VALUES ('h2', %s, now(), now() - interval '1 day')", (acc,))
    # D1-A: 계정이 묶은 같은 후보는 같은 공고에 두 번 지원할 수 없고, 다른 공고에는 지원할 수 있다
    conn.execute("INSERT INTO applications (candidate_id, posting_code, as_of) VALUES (%s,'JP-BE-01',current_date)", (cid,))
    expect_error(conn, "INSERT INTO applications (candidate_id, posting_code, as_of) VALUES (%s,'JP-BE-01',current_date)", (cid,))
    conn.execute("INSERT INTO applications (candidate_id, posting_code, as_of) VALUES (%s,'JP-BE-02',current_date)", (cid,))
    app = conn.execute("SELECT application_id FROM applications WHERE candidate_id=%s AND posting_code='JP-BE-01'", (cid,)).fetchone()[0]
    # 문의·동의
    conn.execute("INSERT INTO inquiries (application_id, kind, body) VALUES (%s, 'device', '카메라가 안 켜집니다')", (app,))
    expect_error(conn, "INSERT INTO inquiries (application_id, kind, body) VALUES (%s, 'x', '내용')", (app,))
    expect_error(conn, "INSERT INTO inquiries (application_id, kind, body) VALUES (%s, 'other', ' ')", (app,))
    expect_error(conn, "INSERT INTO inquiries (application_id, kind, body, answered_by) VALUES (%s, 'other', '내용', '담당관A')", (app,))    # 답변자와 답변 시각은 함께
    conn.execute("INSERT INTO applicant_consents (application_id, kind, agreed) VALUES (%s, 'audio', true)", (app,))
    expect_error(conn, "INSERT INTO applicant_consents (application_id, kind, agreed) VALUES (%s, 'audio', false)", (app,))              # 같은 키는 덮어써 갱신(INSERT 중복 금지)
    expect_error(conn, "INSERT INTO applicant_consents (application_id, kind, agreed) VALUES (%s, 'voice', true)", (app,))
    conn.execute("""INSERT INTO applicant_consents (application_id, kind, agreed) VALUES (%s, 'audio', false)
                    ON CONFLICT (application_id, kind) DO UPDATE SET agreed = EXCLUDED.agreed, at = now()""", (app,))
    assert conn.execute("SELECT agreed FROM applicant_consents WHERE application_id=%s AND kind='audio'", (app,)).fetchone() == (False,)
    conn.execute("DELETE FROM applicant_accounts WHERE account_id=%s", (acc,))          # 계정을 지우면 세션도 같이
    assert conn.execute("SELECT count(*) FROM applicant_sessions WHERE account_id=%s", (acc,)).fetchone() == (0,)


def test_0034_resume_edit_closes_at_apply_until_but_system_updates_still_work(conn):
    app = _new_app(conn, "JP-BE-01", "RE34")
    conn.execute("INSERT INTO resumes (application_id, form_version, file_name, file_sha256, extracted) VALUES (%s, 'v0.3', 'a.pdf', 'x', '{}'::jsonb)", (app,))
    upd = "UPDATE resumes SET updated_at = now() WHERE application_id=%s"
    assert conn.execute("SELECT resume_editable(%s)", (app,)).fetchone() == (True,)       # 마감일이 없으면 제출 상태에서 수정 가능
    conn.execute(upd, (app,))
    conn.execute("UPDATE job_postings SET apply_until = now() + interval '1 day' WHERE posting_code='JP-BE-01'")
    try:
        conn.execute(upd, (app,))                                                          # 마감 전: 수정 가능
        conn.execute("UPDATE job_postings SET apply_until = now() - interval '1 hour' WHERE posting_code='JP-BE-01'")
        assert conn.execute("SELECT resume_editable(%s)", (app,)).fetchone() == (False,)
        with pytest.raises(psycopg.errors.Error, match="RESUME_EDIT_CLOSED"):
            with conn.transaction():
                conn.execute(upd, (app,))                                                  # 마감 뒤: 거부
        conn.execute("UPDATE resumes SET headline = '시스템이 고친 요약' WHERE application_id=%s", (app,))   # 시스템 적재·요약 갱신은 updated_at을 안 건드려 영향 없음
        assert conn.execute("SELECT headline FROM resumes WHERE application_id=%s", (app,)).fetchone() == ("시스템이 고친 요약",)
    finally:
        conn.execute("UPDATE job_postings SET apply_until = NULL WHERE posting_code='JP-BE-01'")
    assert conn.execute("SELECT resume_editable(%s)", (10**9,)).fetchone() == (False,)    # 없는 지원 건은 수정 불가


def test_0034_down_refuses_when_account_data_exists(conn):
    conn.execute("INSERT INTO applicant_accounts (email, password_hash, name, phone) VALUES ('down@x.com','h','다운','010')")
    down = (ROOT / "sql" / "0034_down.sql").read_text(encoding="utf-8")
    with pytest.raises(psycopg.errors.Error, match="DOWN_0034_HAS_DATA"):
        with conn.transaction():
            conn.execute(down)
    conn.execute("DELETE FROM applicant_accounts WHERE email='down@x.com'")


def test_0034_actor_guard_covers_child_tables_for_applicant_edits_only(conn):
    """지원자 수정 경로(SET LOCAL interview.actor='applicant')만 마감을 검사한다. 시스템 작업은 같은 표를 마감 뒤에도 고칠 수 있다."""
    app = _new_app(conn, "JP-BE-01", "AG34")
    rid = conn.execute("INSERT INTO resumes (application_id, form_version, file_name, file_sha256, extracted) VALUES (%s,'v0.3','a.pdf','x','{}'::jsonb) RETURNING resume_id", (app,)).fetchone()[0]
    conn.execute("INSERT INTO resume_essays (resume_id, item, body) VALUES (%s, '지원동기', '자기소개')", (rid,))
    kids = ("UPDATE resume_essays SET body = '고침' WHERE resume_id = %s", "DELETE FROM resume_essays WHERE resume_id = %s",
            "INSERT INTO resume_essays (resume_id, item, body) VALUES (%s, '기술수행경험', '추가')", "UPDATE resumes SET headline = '고침' WHERE resume_id = %s")
    try:
        conn.execute("SET LOCAL interview.actor = 'applicant'")
        conn.execute(kids[0], (rid,))                                                       # 마감 전·평가 전: 지원자 수정 가능
        conn.execute("UPDATE job_postings SET apply_until = now() - interval '1 hour' WHERE posting_code='JP-BE-01'")
        for sql in kids:                                                                    # 마감 뒤: 지원자 경로는 자식 표·resumes 내용 모두 거부
            with pytest.raises(psycopg.errors.Error, match="RESUME_EDIT_CLOSED"):
                with conn.transaction():
                    conn.execute(sql, (rid,))
        conn.execute("RESET interview.actor")                                               # 시스템 작업(요약·재색인)은 그대로
        conn.execute("UPDATE resume_essays SET body = '시스템 갱신' WHERE resume_id = %s", (rid,))
        conn.execute("INSERT INTO resume_essays (resume_id, item, body) VALUES (%s, '입사후포부', '시스템 적재')", (rid,))
        assert conn.execute("SELECT count(*) FROM resume_essays WHERE resume_id=%s", (rid,)).fetchone() == (2,)
    finally:
        conn.execute("RESET interview.actor")
        conn.execute("UPDATE job_postings SET apply_until = NULL WHERE posting_code='JP-BE-01'")


# ───────── 0035 응시 기간(α안): exam_from + close_at, 마지막 시작 시각, 연장 기록, 공고 출처, 코딩 오류 기록 ─────────
def _tst_posting(conn, code, close_in, exam_from=None):
    conn.execute("""INSERT INTO job_postings (posting_code, job_family, title, career_level, min_relevant_months,
                    max_relevant_months, required_langs, topic, hrq_doc, apply_until, close_at, exam_from)
                    SELECT %s, job_family, '응시 기간 테스트', career_level, min_relevant_months, max_relevant_months,
                           required_langs, topic, hrq_doc, now() - interval '30 days', now() + make_interval(days => %s), %s
                    FROM job_postings WHERE posting_code='JP-BE-01'""", (code, close_in, exam_from))


def test_0035_exam_window_deadline_start_state_and_last_start(conn):
    with conn.transaction(force_rollback=True):
        _tst_posting(conn, "JP-TST-W1", 20)                                                # 기간 없음: 지금 규칙(발송 + 7일, 전형 마감 20일 뒤)
        _tst_posting(conn, "JP-TST-W2", 20)
        conn.execute("UPDATE job_postings SET exam_from = now() + interval '2 days' WHERE posting_code='JP-TST-W2'")   # 기간 있음: 2일 뒤 시작, 20일 뒤 끝
        a = _invite(conn, _new_app(conn, "JP-TST-W1", "W1A"))
        b = _invite(conn, _new_app(conn, "JP-TST-W2", "W2A"))                             # 안내는 기간 시작 전에도 보낼 수 있다
        ia = conn.execute("SELECT invite_id, sent_at, expires_at FROM coding_invite WHERE application_id=%s", (a,)).fetchone()
        ib = conn.execute("SELECT invite_id, sent_at, expires_at FROM coding_invite WHERE application_id=%s", (b,)).fetchone()
        days = conn.execute("SELECT invite_days FROM hiring_policy").fetchone()[0]
        assert ia[2] - ia[1] == datetime.timedelta(days=days)                              # 기간 없는 공고: 발송 + 7일
        close_w2 = conn.execute("SELECT close_at FROM job_postings WHERE posting_code='JP-TST-W2'").fetchone()[0]
        assert ib[2] == close_w2 and ib[2] - ib[1] > datetime.timedelta(days=days)         # 기간 있는 공고: 7일을 쓰지 않는다 = 전형 마감
        assert conn.execute("SELECT invite_expiry(%s)", (ib[0],)).fetchone()[0] == close_w2
        # 마지막 시작 시각 = 기한 − expected_minutes(150, 잠정). 지원 건별 계산값
        assert conn.execute("SELECT expected_minutes, expected_minutes_note FROM hiring_policy").fetchone() == (150, "잠정값: 코딩 시험 시간 확인 필요")
        last = conn.execute("SELECT exam_last_start_at(%s)", (ib[0],)).fetchone()[0]
        assert last == close_w2 - datetime.timedelta(minutes=150)
        conn.execute("UPDATE hiring_policy SET expected_minutes = 60")
        assert conn.execute("SELECT exam_last_start_at(%s)", (ib[0],)).fetchone()[0] == close_w2 - datetime.timedelta(minutes=60)
        conn.execute("UPDATE hiring_policy SET expected_minutes = 150")
        now = conn.execute("SELECT now()").fetchone()[0]

        def state(inv, at):
            return conn.execute("SELECT exam_start_state(%s, %s)", (inv, at)).fetchone()[0]

        assert state(ib[0], now) == "not_yet"                                              # 기간 시작 전: 링크는 유효하지만 시작 불가
        assert state(ib[0], now + datetime.timedelta(days=3)) == "ok"                      # 기간 중
        assert state(ib[0], last + datetime.timedelta(minutes=1)) == "too_late"            # 마지막 시작 시각 뒤
        assert state(ib[0], close_w2) == "expired"                                         # 기한 지남
        assert state(ia[0], now) == "ok"                                                   # 기간 없는 공고는 시작 시각 제한 없음(기한만)
        conn.execute("UPDATE coding_invite SET revoked_at = now() WHERE invite_id = %s", (ib[0],))
        assert state(ib[0], now + datetime.timedelta(days=3)) == "revoked"


def test_0035_exam_window_checks_extension_rules_and_log(conn):
    with conn.transaction(force_rollback=True):
        _tst_posting(conn, "JP-TST-W3", 10)
        with pytest.raises(psycopg.errors.CheckViolation):                                 # 끝 없는 기간 불가
            with conn.transaction():
                conn.execute("INSERT INTO job_postings (posting_code, job_family, title, career_level, min_relevant_months, max_relevant_months, required_langs, topic, hrq_doc, exam_from) "
                             "SELECT 'JP-TST-W9', job_family, 'x', career_level, min_relevant_months, max_relevant_months, required_langs, topic, hrq_doc, now() FROM job_postings WHERE posting_code='JP-BE-01'")
        with pytest.raises(psycopg.errors.CheckViolation):                                 # 시작 ≥ 끝 불가
            with conn.transaction():
                conn.execute("UPDATE job_postings SET exam_from = close_at WHERE posting_code='JP-TST-W3'")
        close0 = conn.execute("SELECT close_at FROM job_postings WHERE posting_code='JP-TST-W3'").fetchone()[0]
        with pytest.raises(psycopg.errors.RaiseException, match="EXAM_WINDOW_EXTEND_ONLY"):          # 단축 불가
            with conn.transaction():
                conn.execute("UPDATE job_postings SET close_at = close_at - interval '1 day' WHERE posting_code='JP-TST-W3'")
        with pytest.raises(psycopg.errors.RaiseException, match="EXAM_WINDOW_LOG_REQUIRED"):         # 기록 없이 늘리기 불가
            with conn.transaction():
                conn.execute("UPDATE job_postings SET close_at = close_at + interval '1 day' WHERE posting_code='JP-TST-W3'")
        conn.execute("SELECT extend_close_at('JP-TST-W3', %s, '담당관A', '지원자 장애로 하루 연장')", (close0 + datetime.timedelta(days=1),))
        assert conn.execute("SELECT close_at FROM job_postings WHERE posting_code='JP-TST-W3'").fetchone()[0] == close0 + datetime.timedelta(days=1)
        assert conn.execute("SELECT old_close_at, new_close_at, changed_by FROM exam_window_log WHERE posting_code='JP-TST-W3'").fetchall() == [(close0, close0 + datetime.timedelta(days=1), "담당관A")]
        with pytest.raises(psycopg.errors.RaiseException, match="EXAM_WINDOW_LOG_APPEND_ONLY"):
            with conn.transaction():
                conn.execute("UPDATE exam_window_log SET reason = '고침' WHERE posting_code='JP-TST-W3'")
        with pytest.raises(psycopg.errors.CheckViolation):                                 # 사유 필수
            with conn.transaction():
                conn.execute("SELECT extend_close_at('JP-TST-W3', now() + interval '30 days', '담당관A', ' ')")
        # 응시 안내가 나간 뒤에는 응시 시작 시각을 고칠 수 없다
        conn.execute("UPDATE job_postings SET exam_from = now() + interval '1 day' WHERE posting_code='JP-TST-W3'")
        conn.execute("UPDATE job_postings SET exam_from = now() + interval '2 days' WHERE posting_code='JP-TST-W3'")   # 안내 전에는 고칠 수 있다
        _invite(conn, _new_app(conn, "JP-TST-W3", "W3A"))
        with pytest.raises(psycopg.errors.RaiseException, match="EXAM_FROM_LOCKED"):
            with conn.transaction():
                conn.execute("UPDATE job_postings SET exam_from = now() + interval '3 days' WHERE posting_code='JP-TST-W3'")
        # 재량 마감 뒤에는 연장할 수 없다
        conn.execute("UPDATE job_postings SET closed_at=now(), closed_by='hr02', close_reason='정리' WHERE posting_code='JP-TST-W3'")
        with pytest.raises(psycopg.errors.RaiseException, match="EXAM_WINDOW_CLOSED"):
            with conn.transaction():
                conn.execute("SELECT extend_close_at('JP-TST-W3', now() + interval '40 days', '담당관A', '재량 마감 뒤 연장 시도')")
        # 마감되면 기간 중이던 응시 건은 기존 경로(v_posting_close_due)로 불참 대상이 된다(D3)
        assert conn.execute("SELECT count(*) FROM v_posting_close_due WHERE posting_code='JP-TST-W3'").fetchone()[0] >= 1


def test_0035_posting_source_and_coding_error_record(conn):
    with conn.transaction(force_rollback=True):
        _tst_posting(conn, "JP-TST-W4", 10)
        assert conn.execute("SELECT source FROM job_postings WHERE posting_code='JP-TST-W4'").fetchone() == ("manual",)
        expect_error(conn, "UPDATE job_postings SET source = 'x' WHERE posting_code='JP-TST-W4'")
        conn.execute("UPDATE job_postings SET source = 'doc_agent' WHERE posting_code='JP-TST-W4'")
        a = _invite(conn, _new_app(conn, "JP-TST-W4", "W4A"))
        conn.execute("INSERT INTO coding_session (application_id) VALUES (%s)", (a,))
        conn.execute("UPDATE applications SET status='coding' WHERE application_id=%s", (a,))
        expect_error(conn, "UPDATE coding_session SET error_at = now() WHERE application_id=%s", (a,))      # 시각과 메모는 함께
        conn.execute("UPDATE coding_session SET error_at = now(), error_note = '3번 준비 중 서버 오류' WHERE application_id=%s", (a,))
        assert conn.execute("SELECT phase, note FROM v_exam_system_failure WHERE application_id=%s", (a,)).fetchall() == [("coding", "3번 준비 중 서버 오류")]
        conn.execute("UPDATE coding_session SET error_note = '메모 보강' WHERE application_id=%s", (a,))      # coding_session 트리거는 INSERT 전용이라 갱신 가능


def test_0035_down_refuses_when_window_data_exists(conn):
    with conn.transaction(force_rollback=True):
        _tst_posting(conn, "JP-TST-W5", 10)
        conn.execute("UPDATE job_postings SET exam_from = now() + interval '1 day' WHERE posting_code='JP-TST-W5'")
        down = (ROOT / "sql" / "0035_down.sql").read_text(encoding="utf-8")
        with pytest.raises(psycopg.errors.Error, match="DOWN_0035_HAS_DATA"):
            with conn.transaction():
                conn.execute(down)



# ───────── 0036 응시 접속 신호(exam_heartbeat) + v_posting_close_due.last_seen_at ─────────
def test_0036_heartbeat_table_view_and_down_restores_the_0035_view(conn):
    with conn.transaction(force_rollback=True):
        _tst_posting(conn, "JP-TST-H1", 10)
        a = _invite(conn, _new_app(conn, "JP-TST-H1", "H1A"))
        conn.execute("INSERT INTO coding_session (application_id) VALUES (%s)", (a,))
        conn.execute("UPDATE applications SET status='coding' WHERE application_id=%s", (a,))
        expect_error(conn, "INSERT INTO exam_heartbeat (application_id, phase) VALUES (%s, 'lobby')", (a,))        # phase는 coding·interview만
        expect_error(conn, "INSERT INTO exam_heartbeat (application_id, phase) VALUES (%s, 'coding') ON CONFLICT DO NOTHING; INSERT INTO exam_heartbeat (application_id, phase) VALUES (%s, 'coding')", (a, a))
        conn.execute("INSERT INTO exam_heartbeat (application_id, phase) VALUES (%s, 'coding') ON CONFLICT (application_id) DO UPDATE SET last_seen_at = now()", (a,))
        conn.execute("UPDATE job_postings SET closed_at=now(), closed_by='hr02', close_reason='정리' WHERE posting_code='JP-TST-H1'")
        cols = [r[0] for r in conn.execute("SELECT column_name FROM information_schema.columns WHERE table_name='v_posting_close_due' ORDER BY ordinal_position")]
        assert cols == ["posting_code", "closed_at", "application_id", "status", "last_seen_at"] and "last_activity_at" not in cols
        assert conn.execute("SELECT last_seen_at IS NOT NULL FROM v_posting_close_due WHERE application_id=%s", (a,)).fetchone() == (True,)
        with pytest.raises(psycopg.errors.Error, match="DOWN_0036_HAS_DATA"):                                      # 신호 기록이 있으면 되돌리기 거부
            with conn.transaction():
                conn.execute((ROOT / "sql" / "0036_down.sql").read_text(encoding="utf-8"))
        conn.execute("DELETE FROM exam_heartbeat WHERE application_id=%s", (a,))
        conn.execute((ROOT / "sql" / "0036_down.sql").read_text(encoding="utf-8"))                                  # 기록이 없으면 되돌린다
        cols = [r[0] for r in conn.execute("SELECT column_name FROM information_schema.columns WHERE table_name='v_posting_close_due' ORDER BY ordinal_position")]
        assert cols == ["posting_code", "closed_at", "application_id", "status", "last_activity_at"]                # 0035 뷰로 복원
        assert conn.execute("SELECT to_regclass('exam_heartbeat')").fetchone() == (None,)
        assert conn.execute("SELECT count(*) FROM v_posting_close_due WHERE application_id=%s", (a,)).fetchone()[0] == 1


# ───────── 0037 인식 글 확인·수정(E-07)·글로 답하기(E-06): interview_turn 칸 4개 + v_interview_answer_review ─────────
def test_0037_answer_columns_constraints_view_and_down(conn):
    with conn.transaction(force_rollback=True):
        app, sid, ver = _interview_app(conn)
        old = conn.execute("SELECT answer_source, answer_raw, answer_edit_ratio, answer_input_ms FROM interview_turn WHERE session_id=%s AND item=1", (sid,)).fetchone()
        assert old == ("voice", None, None, None)                                                                     # 기존 행은 voice 기본값
        base = "UPDATE interview_turn SET {} WHERE session_id=%s AND item=1"
        conn.execute(base.format("answer_raw='원본 글', answer_edit_ratio=0.125, answer='확정 글'"), (sid,))           # 음성: 원본·수정률
        expect_error(conn, base.format("answer_edit_ratio=1.5"), (sid,))                                              # 0~1 밖
        expect_error(conn, base.format("answer_source='speech'"), (sid,))                                             # voice·text만
        expect_error(conn, base.format("answer_input_ms=1200"), (sid,))                                               # 입력 시간은 글 답변만
        expect_error(conn, base.format("answer_input_ms=-1, answer_source='text', answer_raw=NULL, answer_edit_ratio=NULL"), (sid,))
        expect_error(conn, base.format("answer_source='text'"), (sid,))                                               # 글 답변에 음성 원본·수정률이 남아 있으면 안 됨
        conn.execute(base.format("answer_source='text', answer_raw=NULL, answer_edit_ratio=NULL, answer_input_ms=45300"), (sid,))
        row = conn.execute("SELECT answer_source, answer_confirmed, answer_input_ms, answer_raw FROM v_interview_answer_review WHERE application_id=%s AND item=1", (app,)).fetchone()
        assert row == ("text", "확정 글", 45300, None)                                                                 # 뷰는 확정 글(answer)과 출처를 보여 준다
        with pytest.raises(psycopg.errors.Error, match="DOWN_0037_HAS_DATA"):                                         # 기록이 있으면 되돌리기 거부
            with conn.transaction():
                conn.execute((ROOT / "sql" / "0037_down.sql").read_text(encoding="utf-8"))
        conn.execute(base.format("answer_source='voice', answer_input_ms=NULL"), (sid,))
        conn.execute((ROOT / "sql" / "0037_down.sql").read_text(encoding="utf-8"))                                     # 기록이 없으면 되돌린다
        cols = {r[0] for r in conn.execute("SELECT column_name FROM information_schema.columns WHERE table_name='interview_turn'")}
        assert not ({"answer_source", "answer_raw", "answer_edit_ratio", "answer_input_ms"} & cols)
        assert conn.execute("SELECT to_regclass('v_interview_answer_review')").fetchone() == (None,)


# ───────── 0038 담당관 계정·세션·메일 발송 기록 ─────────
def test_0038_staff_accounts_sessions_mail_log_and_down(conn):
    with conn.transaction(force_rollback=True):
        ins = "INSERT INTO staff_accounts (login_email, password_hash, display_name) VALUES (%s, 'scrypt$x', '담당관')"
        conn.execute(ins, ("hr01@jeongdol.com",))
        expect_error(conn, ins, ("HR01@JEONGDOL.COM",))                                                              # 이메일은 대소문자 구분 없이 하나
        for bad in ("no-at-sign", "a@b.org", "a@b", "a b@c.com", "@c.com"):
            expect_error(conn, ins, (bad,))                                                                          # …@….com 형태만
        expect_error(conn, "INSERT INTO staff_accounts (login_email, password_hash, display_name) VALUES ('x@y.com', 'h', '  ')")
        sid = conn.execute("SELECT staff_id FROM staff_accounts WHERE login_email='hr01@jeongdol.com'").fetchone()[0]
        conn.execute("INSERT INTO staff_sessions (token_hash, staff_id, expires_at) VALUES ('t1', %s, now() + interval '1 day')", (sid,))
        a = _scheduled_app(conn)
        ml = "INSERT INTO mail_log (application_id, kind, status, backend, to_masked, error, sent_by) VALUES (%s, %s, %s, %s, 'd***@x.com', %s, 'hr01@jeongdol.com')"
        conn.execute(ml, (a, "invite", "sent", "smtp", None))
        conn.execute(ml, (a, "reject", "outbox", "file", None))
        conn.execute(ml, (a, "hold", "failed", "smtp", "SMTP_TIMEOUT"))
        expect_error(conn, ml, (a, "invite", "failed", "smtp", None))                                                # 실패는 오류 사유가 있어야 한다
        expect_error(conn, ml, (a, "invite", "sent", "smtp", "x"))                                                   # 성공에 오류 사유가 있으면 안 된다
        expect_error(conn, ml, (a, "pass", "sent", "smtp", None))                                                    # 종류는 응시 안내·불합격·보류·불참만
        expect_error(conn, "UPDATE mail_log SET status='sent'")                                                      # 쌓기만
        expect_error(conn, "DELETE FROM mail_log")
        with pytest.raises(psycopg.errors.Error, match="DOWN_0038_HAS_DATA"):
            with conn.transaction():
                conn.execute((ROOT / "sql" / "0038_down.sql").read_text(encoding="utf-8"))
    with conn.transaction(force_rollback=True):                                                                        # 기록이 없으면 되돌린다
        conn.execute((ROOT / "sql" / "0038_down.sql").read_text(encoding="utf-8"))
        assert conn.execute("SELECT to_regclass('staff_accounts'), to_regclass('staff_sessions'), to_regclass('mail_log')").fetchone() == (None, None, None)


# ───────── 0039 공고 발표일·코딩 언어·시간 / 문제 내리기 사유 ─────────
def test_0039_posting_coding_columns_lock_and_retire_reason_and_down(conn):
    with conn.transaction(force_rollback=True):
        _tst_posting(conn, "JP-TST-C1", 10)
        d = conn.execute("SELECT announce_on, coding_minutes, coding_langs FROM job_postings WHERE posting_code='JP-TST-C1'").fetchone()
        assert d == (None, 90, ["python", "java"])                                                                   # 기본값
        up = "UPDATE job_postings SET {} WHERE posting_code='JP-TST-C1'"
        conn.execute(up.format("announce_on='2026-12-31', coding_minutes=120, coding_langs='{python}'"))              # 지원자 없으면 고칠 수 있다
        for bad in ("coding_minutes=9", "coding_minutes=301", "coding_langs='{}'", "coding_langs='{ruby}'", "coding_langs='{python,cobol}'"):
            expect_error(conn, up.format(bad))
        _new_app(conn, "JP-TST-C1", "C1A")
        conn.execute(up.format("announce_on='2027-01-05', title='제목 변경'"))                                         # 발표일·제목은 지원자가 생겨도 고친다
        for bad in ("coding_minutes=100", "coding_langs='{java}'"):
            with pytest.raises(psycopg.errors.Error, match="POSTING_CODING_LOCKED"):
                with conn.transaction():
                    conn.execute(up.format(bad))
        conn.execute(up.format("coding_minutes=120"))                                                                  # 값이 그대로면 통과(변경 아님)
    with conn.transaction(force_rollback=True):
        _mk_problem(conn, "R1", 1, "dp")
        conn.execute("UPDATE coding_problem SET status='validated', validated_at=now() WHERE problem_id='R1'")
        up = "UPDATE coding_problem SET {} WHERE problem_id='R1'"
        for bad in ("status='retired'", "status='retired', retired_at=now(), retired_by='hr', retire_reason='  '", "status='retired', retired_at=now(), retire_reason='사유'",
                    "retired_at=now(), retired_by='hr', retire_reason='사유'"):
            expect_error(conn, up.format(bad))                                                                          # 사유·담당관·시각이 모두 있어야 하고 내린 문제에만 있다
        conn.execute(up.format("status='retired', retired_at=now(), retired_by='hr01@jeongdol.com', retire_reason='오답 코드 오류'"))
        assert conn.execute("SELECT retire_reason, retired_by FROM coding_problem WHERE problem_id='R1'").fetchone() == ("오답 코드 오류", "hr01@jeongdol.com")
        with pytest.raises(psycopg.errors.Error, match="DOWN_0039_HAS_DATA"):                                           # 내린 기록이 있으면 되돌리기 거부
            with conn.transaction():
                conn.execute((ROOT / "sql" / "0039_down.sql").read_text(encoding="utf-8"))
    with conn.transaction(force_rollback=True):                                                                          # 기록이 없으면 되돌린다
        conn.execute((ROOT / "sql" / "0039_down.sql").read_text(encoding="utf-8"))
        cols = {r[0] for r in conn.execute("SELECT column_name FROM information_schema.columns WHERE table_name IN ('job_postings','coding_problem')")}
        assert not ({"announce_on", "coding_minutes", "coding_langs", "retired_at", "retired_by", "retire_reason"} & cols)


# ───────── 0040 구글 가입·로그인 ─────────
def test_0040_social_identities_nullable_password_phone_and_down(conn):
    with conn.transaction(force_rollback=True):
        a1 = conn.execute("INSERT INTO applicant_accounts (email, password_hash, name, phone) VALUES ('g1@x.com', NULL, '구글1', NULL) RETURNING account_id").fetchone()[0]
        a2 = conn.execute("INSERT INTO applicant_accounts (email, password_hash, name, phone) VALUES ('g2@x.com', 'h', '구글2', '010-1') RETURNING account_id").fetchone()[0]
        expect_error(conn, "INSERT INTO applicant_accounts (email, password_hash, name, phone) VALUES ('g3@x.com', NULL, '이름', '  ')")      # 빈 휴대폰 글은 여전히 거절(NULL 만 '아직 없음')
        expect_error(conn, "INSERT INTO applicant_accounts (email, password_hash, name, phone) VALUES ('g4@x.com', ' ', '이름', NULL)")      # 빈 해시도 거절
        ins = "INSERT INTO applicant_social_identities (account_id, provider, provider_subject) VALUES (%s, %s, %s)"
        conn.execute(ins, (a1, "google", "sub-1"))
        expect_error(conn, ins, (a2, "google", "sub-1"))                  # 같은 구글 계정은 한 지원자 계정에만
        expect_error(conn, ins, (a1, "google", "sub-2"))                  # 한 계정에 제공사별 하나
        expect_error(conn, ins, (a2, "kakao", "sub-3"))                   # 구글만 허용
        expect_error(conn, ins, (a2, "google", "  "))                     # 고유 ID 비어 있음
        down = (ROOT / "sql" / "0040_down.sql").read_text(encoding="utf-8")
        with pytest.raises(psycopg.errors.Error, match="0040_down"):      # 연결·비밀번호 없는 계정이 있으면 되돌리지 않는다
            with conn.transaction():
                conn.execute(down)
        conn.execute("DELETE FROM applicant_social_identities WHERE account_id=%s", (a1,))
        conn.execute("DELETE FROM applicant_accounts WHERE account_id=%s", (a1,))
        conn.execute("DELETE FROM applicant_accounts WHERE account_id=%s", (a2,))
