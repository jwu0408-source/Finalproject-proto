r"""현재 DB(마이그레이션 0040 기준 최신)에서 ERD와 스키마 문서를 만든다 (DB는 읽기만 한다).
  C:\big21\interview\.venv-app\Scripts\python.exe -X utf8 C:\big21\interview\tools\build_erd.py
출력: C:\big21\interview\DB_ERD_스키마_<버전>.html (+ erd_<버전>\*.mmd 도메인별 mermaid erDiagram 원문). PDF는 Edge headless로 따로 변환.
"""
import html
import re
from collections import defaultdict
from pathlib import Path

import psycopg

DB = "postgresql://postgres:1234@127.0.0.1:5432/postgres"
ROOT = Path(r"C:\big21\interview")

DOMAINS = [
    ("pos", "공고·기준", "공고와 직군, JD, 기술 사전, 루브릭, 채용 정책, 코딩 등급 기준"),
    ("app", "지원자·이력서", "후보·개인정보(분리 표)·지원 건·이력서 원본과 항목 표, 1차 합격자 핸드오프"),
    ("doc", "회사 문서·검색", "회사 문서·청크·코퍼스 판·검색 짝·프롬프트 맥락"),
    ("scr", "1차 서류 평가", "필터·평가·라벨·유사도·근거·부서 매칭 (점수 칸 없음)"),
    ("dec", "결정·상태·안내", "1차·최종 결정(사람), 상태 전이 규칙, 응시 링크·장치 점검, 안내 기록, 메일 발송 시도 기록(0038)"),
    ("cod", "코딩 테스트", "문제·시험 세션·제출·리뷰·결과"),
    ("int", "화상 면접", "세션·문항·평가·근거·결과·LLM 호출"),
    ("fin", "종합 보고서·순위·감정 참고", "S3 보고서·LLM 순위·감정 참고 수치(점수·순위에 미반영)"),
    ("acc", "계정·문의·동의", "지원자 계정·세션(비밀번호·토큰은 해시만), 구글 간편 가입 연결(0040), 담당관 계정·세션(0038), 문의, 동의 기록 (0034)"),
    ("sys", "시스템", "LangGraph 체크포인트(PostgresSaver), 마이그레이션 버전"),
]
BY_NAME = {}
for key, names in {
    "pos": "job_families job_postings job_descriptions posting_skills skills skill_aliases skill_field_map hiring_policy rubrics algo_type grade_allowed_type gate_coding_by_grade schedules schedule_changes exam_window_log",
    "app": "candidates candidate_pii applications resumes resume_educations resume_awards resume_careers resume_certs resume_trainings resume_skills resume_skill_items resume_projects resume_essays resume_text_units handoff",
    "doc": "company_docs doc_chunks chunk_versions corpus_versions retrieval_pairs prompt_contexts",
    "scr": "screening_filters screening_evaluations screening_labels screening_similarity_opinions screening_dept_matches resume_evidence resume_similarity",
    "dec": "screening_decisions final_decisions status_transitions applicant_notice mail_log coding_invite device_check exam_heartbeat",
    "cod": "coding_problem coding_case coding_wrong_code coding_session coding_attempt coding_submission coding_review coding_result",
    "int": "interview_session interview_turn interview_eval interview_evidence interview_result interview_llm_call interview_context_eval",
    "fin": "final_report final_report_ref final_report_llm_call llm_ranking llm_ranking_run rank_comparison interview_affect interview_affect_pad interview_affect_run interview_affect_trait interview_affect_value affect_axis affect_note pad_map pad_map_version trait_formula_version",
    "acc": "applicant_accounts applicant_sessions applicant_social_identities staff_accounts staff_sessions inquiries applicant_consents",
    "sys": "checkpoints checkpoint_blobs checkpoint_writes checkpoint_migrations alembic_version",
}.items():
    for n in names.split():
        BY_NAME[n] = key

con = psycopg.connect(DB)
ver = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
tables = [r[0] for r in con.execute("""SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                                      WHERE n.nspname='public' AND c.relkind IN ('r','p') ORDER BY 1""")]
cols = defaultdict(list)
for t, n, typ, nn, df in con.execute("""SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull, pg_get_expr(d.adbin, d.adrelid)
    FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace
    LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
    WHERE n.nspname='public' AND c.relkind IN ('r','p') AND a.attnum>0 AND NOT a.attisdropped ORDER BY c.relname, a.attnum"""):
    cols[t].append((n, typ, nn, df))
pk, uq, ck, fk = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
for t, ctype, name, defn, ccols in con.execute("""SELECT c.relname, k.contype, k.conname, pg_get_constraintdef(k.oid),
        (SELECT array_agg(a.attname ORDER BY x.ord) FROM unnest(k.conkey) WITH ORDINALITY x(attnum, ord) JOIN pg_attribute a ON a.attrelid=k.conrelid AND a.attnum=x.attnum)
    FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' ORDER BY c.relname, k.conname"""):
    if ctype == "p":
        pk[t] = ccols
    elif ctype == "u":
        uq[t].append((name, defn))
    elif ctype == "c":
        ck[t].append((name, defn))
for t, name, ref, lc, rc in con.execute("""SELECT c.relname, k.conname, r.relname,
        (SELECT array_agg(a.attname ORDER BY x.ord) FROM unnest(k.conkey) WITH ORDINALITY x(attnum, ord) JOIN pg_attribute a ON a.attrelid=k.conrelid AND a.attnum=x.attnum),
        (SELECT array_agg(a.attname ORDER BY x.ord) FROM unnest(k.confkey) WITH ORDINALITY x(attnum, ord) JOIN pg_attribute a ON a.attrelid=k.confrelid AND a.attnum=x.attnum)
    FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid JOIN pg_class r ON r.oid=k.confrelid JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname='public' AND k.contype='f' ORDER BY 1, 2"""):
    fk[t].append((name, ref, lc, rc))
trg = defaultdict(list)
for t, name, fn in con.execute("""SELECT c.relname, g.tgname, p.proname FROM pg_trigger g JOIN pg_class c ON c.oid=g.tgrelid JOIN pg_proc p ON p.oid=g.tgfoid
    JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND NOT g.tgisinternal ORDER BY 1, 2"""):
    trg[t].append((name, fn))
views = []
for v, in con.execute("SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind='v' ORDER BY 1"):
    vc = [r[0] for r in con.execute("""SELECT a.attname FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid WHERE c.relname=%s AND c.relnamespace='public'::regnamespace
                                      AND a.attnum>0 AND NOT a.attisdropped ORDER BY a.attnum""", (v,))]
    deps = [r[0] for r in con.execute("""SELECT DISTINCT c2.relname FROM pg_rewrite w JOIN pg_depend d ON d.objid=w.oid JOIN pg_class c2 ON c2.oid=d.refobjid
        JOIN pg_class v ON v.oid=w.ev_class WHERE v.relname=%s AND v.relnamespace='public'::regnamespace AND c2.relname<>%s AND c2.relkind IN ('r','v','p') ORDER BY 1""", (v, v))]
    views.append((v, vc, deps))
funcs = [(r[0], r[1]) for r in con.execute("""SELECT p.proname, coalesce(obj_description(p.oid,'pg_proc'), '') FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
    WHERE n.nspname='public' AND p.prokind='f' AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid=p.oid AND d.deptype='e') ORDER BY 1""")]  # pgvector 확장 함수는 제외
tcomment = dict(con.execute("""SELECT c.relname, coalesce(obj_description(c.oid,'pg_class'),'') FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname='public' AND c.relkind IN ('r','p')""").fetchall())
ccomment = defaultdict(dict)
for t, col, cm in con.execute("""SELECT c.relname, a.attname, col_description(c.oid, a.attnum) FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
    WHERE c.relnamespace='public'::regnamespace AND c.relkind IN ('r','p') AND a.attnum>0 AND NOT a.attisdropped AND col_description(c.oid, a.attnum) IS NOT NULL"""):
    ccomment[t][col] = cm
unmapped = [t for t in tables if t not in BY_NAME]
if unmapped:  # 새 표가 도메인 매핑(BY_NAME)에 빠지면 멈춘다 (누락 검사)
    raise SystemExit(f"도메인 매핑에 없는 표: {unmapped} — BY_NAME에 추가하세요")
stale = [n for n in BY_NAME if n not in tables]
if stale:  # 매핑에 있는데 DB에 없는 표도 알린다
    raise SystemExit(f"DB에 없는 표가 매핑에 있음: {stale}")
ERD_DIR = ROOT / f"erd_{ver}"
ERD_DIR.mkdir(exist_ok=True)
e = html.escape


def mtype(t):
    return re.sub(r"[^A-Za-z0-9_]", "_", t.replace("character varying", "varchar").replace("timestamp with time zone", "timestamptz").replace("timestamp without time zone", "timestamp")).strip("_") or "x"


def erd(key):
    mine = [t for t in tables if BY_NAME[t] == key]
    ext = set()
    rels = []
    for t in mine:
        for name, ref, lc, rc in fk[t]:
            rels.append((ref, t, lc))
            if BY_NAME.get(ref) != key:
                ext.add(ref)
    for t in tables:
        if BY_NAME[t] != key:
            for name, ref, lc, rc in fk[t]:
                if ref in mine:
                    rels.append((ref, t, lc))
                    ext.add(t)
    lines = ["erDiagram"]
    for t in mine + sorted(ext):
        fkc = {c for _, _, lcs, _ in fk[t] for c in lcs}
        keep = [c for c in cols[t] if c[0] in pk[t] or c[0] in fkc]
        lines.append(f"  {t} {{")
        for n, typ, nn, df in keep:
            tag = "PK" if n in pk[t] else "FK"
            lines.append(f"    {mtype(typ)} {n} {tag}")
        rest = len(cols[t]) - len(keep)
        if rest > 0:
            lines.append(f"    more other_columns_{rest}")
        if not keep and not rest:
            lines.append("    none x")
        lines.append("  }")
    seen = set()
    for parent, child, lcs in rels:
        k = (parent, child, tuple(lcs))
        if k in seen:
            continue
        seen.add(k)
        lines.append(f'  {parent} ||--o{{ {child} : "{",".join(lcs)}"')
    text = "\n".join(lines) + "\n"
    (ERD_DIR / f"{key}.mmd").write_text(text, encoding="utf-8")
    return text


def table_html(t):
    rows = []
    fkmap = {}
    for name, ref, lc, rc in fk[t]:
        for a, b in zip(lc, rc):
            fkmap[a] = f"{ref}.{b}"
    for n, typ, nn, df in cols[t]:
        tags = []
        if n in pk[t]:
            tags.append("PK")
        if n in fkmap:
            tags.append("FK→" + fkmap[n])
        note = ccomment[t].get(n, "")
        rows.append(f"<tr><td><code>{e(n)}</code></td><td>{e(typ)}</td><td>{'NOT NULL' if nn else ''}</td><td>{e(df or '')}</td><td>{e(' · '.join(tags))}</td><td>{e(note)}</td></tr>")
    ex = []
    for name, defn in uq[t]:
        ex.append(f"<li>UNIQUE <code>{e(name)}</code>: {e(defn)}</li>")
    for name, defn in ck[t]:
        ex.append(f"<li>CHECK <code>{e(name)}</code>: {e(defn)}</li>")
    for name, fn in trg[t]:
        ex.append(f"<li>TRIGGER <code>{e(name)}</code> → <code>{e(fn)}()</code></li>")
    cm = tcomment.get(t, "")
    return (f"<h4><code>{e(t)}</code> <span class='sub'>{len(cols[t])}칸</span></h4>" + (f"<p class='sub'>{e(cm)}</p>" if cm else "") +
            "<table><tr><th>칸</th><th>형</th><th>NULL</th><th>기본값</th><th>키</th><th>설명</th></tr>" + "".join(rows) + "</table>" +
            (f"<ul class='cons'>{''.join(ex)}</ul>" if ex else ""))


css = """
@page { size: A4; margin: 13mm 11mm; } @page land { size: A4 landscape; margin: 11mm 10mm; } .land { page: land; } .land figure svg { max-height: 165mm; }
body { font-family: "Malgun Gothic", sans-serif; font-size: 9.5pt; line-height: 1.5; color: #1b232e; margin: 0; }
h1 { font-size: 20pt; color: #1f3a5f; margin: 0 0 4px; } h2 { font-size: 14pt; color: #1f3a5f; border-bottom: 2px solid #1f3a5f; padding-bottom: 3px; margin: 22px 0 6px; page-break-after: avoid; }
h4 { font-size: 10.5pt; margin: 12px 0 2px; page-break-after: avoid; } .sub { color: #5b6572; font-size: 8.8pt; font-weight: normal; }
table { border-collapse: collapse; width: 100%; margin: 3px 0 6px; font-size: 8.2pt; } th, td { border: 1px solid #cfd6e0; padding: 2px 5px; vertical-align: top; text-align: left; } th { background: #eaf0f8; } tr { page-break-inside: avoid; }
code { font-family: Consolas, monospace; font-size: 8pt; background: #f2f4f7; padding: 0 2px; } ul.cons { margin: 0 0 6px 16px; padding: 0; font-size: 8pt; } ul.cons li { margin: 1px 0; word-break: break-all; }
figure { margin: 8px 0 12px; text-align: center; } figure svg { max-width: 100%; height: auto; max-height: 230mm; } .pg { page-break-before: always; }
.toc span { display: inline-block; border: 1px solid #cfd6e0; border-radius: 999px; padding: 1px 10px; margin: 2px; font-size: 8.8pt; }
"""
parts = [f"<!doctype html><html lang='ko'><head><meta charset='utf-8'><title>면접 시스템 DB — ERD와 스키마 (migration {ver})</title><style>{css}</style></head><body>",
         f"<h1>면접 시스템 DB — ERD와 스키마 (migration {ver})</h1>",
         f"<div class='sub'>정돌 테크 채용 시스템 · 2026-11-17 · 실제 DB의 <code>pg_catalog</code>에서 뽑음(alembic_version = {ver}) · 표 {len(tables)}개 · 뷰 {len(views)}개 · 함수 {len(funcs)}개(pgvector 확장 함수 제외). 그림은 mermaid <code>erDiagram</code>(원문 <code>erd_{ver}/*.mmd</code>): 도메인별로 그 도메인의 표와 외래키로 이어진 다른 도메인 표(키 칸만)를 보인다. 아래 칸 표가 전체 스키마다.</div>",
         "<div class='toc'>" + "".join(f"<span>{e(n)} ({sum(1 for t in tables if BY_NAME[t] == k)})</span>" for k, n, _ in DOMAINS) + "<span>뷰·함수</span></div>"]
scripts = []
WIDE = {"pos", "app", "scr", "dec", "int", "fin"}
for key, name, desc in DOMAINS:
    mine = [t for t in tables if BY_NAME[t] == key]
    if not mine:
        continue
    wide = key in WIDE  # 가로로 긴 그림은 가로 쪽에 따로 둔다
    parts.append(("<div class='land'>" if wide else "") + f"<h2 class='pg'>{e(name)} <span class='sub'>표 {len(mine)}개</span></h2><p class='sub'>{e(desc)}</p>")
    text = erd(key)
    scripts.append(f'<script type="text/plain" id="mmd-{key}">{text}</script>')
    parts.append(f"<figure><div class='diagram' data-src='{key}'></div><figcaption class='sub'>{e(name)} ERD (PK·FK 칸만, 나머지는 other_columns_N 한 줄로 묶음)</figcaption></figure>" + ("</div>" if wide else ""))
    for t in mine:
        parts.append(table_html(t))
parts.append("<h2 class='pg'>뷰·함수</h2><h4>뷰</h4><table><tr><th>뷰</th><th>읽는 표·뷰</th><th>칸</th></tr>")
for v, vc, deps in views:
    parts.append(f"<tr><td><code>{e(v)}</code></td><td>{e(', '.join(deps))}</td><td>{e(', '.join(vc))}</td></tr>")
parts.append("</table><h4>함수</h4><table><tr><th>함수</th><th>설명</th></tr>")
for f, cm in funcs:
    parts.append(f"<tr><td><code>{e(f)}</code></td><td>{e(cm)}</td></tr>")
parts.append("</table>")
parts += scripts
parts.append("""<script src="assets/mermaid.min.js"></script><script>
(async () => { mermaid.initialize({startOnLoad: false, securityLevel: "loose", er: {useMaxWidth: true}});
  let n = 0;
  for (const el of document.querySelectorAll(".diagram")) {
    try { const {svg} = await mermaid.render("e" + (n++), document.getElementById("mmd-" + el.dataset.src).textContent); el.innerHTML = svg; }
    catch (x) { el.innerHTML = "<pre>그림 렌더링 실패: " + x.message + "</pre>"; }
  }
})();
</script></body></html>""")
out = ROOT / f"DB_ERD_스키마_{ver}.html"
out.write_text("\n".join(parts), encoding="utf-8")
print(out.name, len(tables), "tables", len(views), "views", len(funcs), "funcs")
