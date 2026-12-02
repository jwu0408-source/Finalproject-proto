r"""누출 검사 — 외부 API(Claude)로 나간 글에 tier 1·2 본문이나 금지 낱말이 없는지 확인한다 (CLAUDE.md §3, RAG-17).

이 도구는 앱을 바꾸지 않는다. 앱 코드를 고치지 않고, 서버가 불러 쓰지도 않는다. 세 가지 일을 한다.

  db      운영(또는 개발) DB의 호출 기록을 읽기 전용으로 점검한다. tier 1·2 표시가 있는데 외부로 간 호출, 외부로 간 호출의 tier 분포.
          ※ DB 에는 프롬프트 원문이 없어서 글자 단위 검사는 못 한다 (제공자·tier·토큰만 있음).
  record  다른 스크립트(예: tools/baseline_s2.py)를 이 프로세스 안에서 돌리면서 api.anthropic.com 으로 나가는 요청을 가로채 파일에 남기고,
          끝나면 scan 을 이어서 한다. 기본은 가짜 응답을 돌려줘서 외부로 나가지도 않고 비용도 없다(--passthrough 를 주면 그대로 보낸다).
          가짜 응답은 내용이 없어서 흐름이 대체 경로로 빠진다 — 이 도구는 ‘나가는 글’을 보는 것이지 흐름의 성공을 보는 것이 아니다.
  scan    record 가 남긴 JSONL 을 검사한다. tier 1·2 청크의 문장이 그대로 들어 있는지, 금지 낱말(고객사·제품 이름 등)이 들어 있는지.
          문서 ID 글자(PRJ-PAY-3C#s6 같은 것)는 설계상 에이전트가 보는 것이라 제외한다.

한계: 글이 그대로 복사된 경우만 잡는다. 요약·바꿔 쓴 문장, 이미지는 못 잡는다. 찾은 내용(기밀 본문)은 화면에 찍지 않고 청크 ID·길이만 보인다.

사용:
  set DATABASE_URL=postgresql://<사용자>:<비밀번호>@127.0.0.1:5432/<DB>       (또는 --db)
  .venv-app\Scripts\python.exe -X utf8 tools\leak_check.py db
  .venv-app\Scripts\python.exe -X utf8 tools\leak_check.py record --out cache\leak_req.jsonl -- tools\baseline_s2.py --runs 1 --ref --claude --coding --out <폴더>
  .venv-app\Scripts\python.exe -X utf8 tools\leak_check.py scan cache\leak_req.jsonl
종료 코드: 0 문제 없음 · 1 누출 의심 발견 · 2 사용법·환경 오류.
record 로 돌리는 스크립트는 반드시 시험·복제 DB 를 가리키게 한다(운영 DB postgres 를 쓰는 인자는 거부한다).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import runpy
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC_ID = re.compile(r"\b[A-Z]{2,5}(?:-[A-Z0-9]{1,6})+(?:#s\d+)?")          # 문서 ID 글자 — 설계상 에이전트가 보는 것
ID_LIKE = re.compile(r"[A-Z0-9]{2,6}(?:-[A-Z0-9]{1,6})*")                  # 금지 낱말 중 문서 ID 접두어 모양(제외)
SPLIT = re.compile(r"(?<=[.!?。])\s+|\n+")
KEY_LEN = 24                                                               # 색인 길이(= 가장 짧은 바늘)
PREFIX = 40                                                                # 문장의 앞 40자(짧으면 전체)가 그대로 있으면 복사로 본다 — 문장 일부만 베껴도 잡으려는 것
FAKE_BODY = {"id": "msg_leakcheck", "type": "message", "role": "assistant", "model": "leakcheck-fake",
             "content": [{"type": "text", "text": "{}"}], "stop_reason": "end_turn", "usage": {"input_tokens": 1, "output_tokens": 1}}


# ───────────────────────────── 글 다루기
def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def strings_in(obj) -> list[str]:
    """JSON 속 모든 문자열 값을 모은다(키 이름은 제외)."""
    out: list[str] = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            out += strings_in(v)
    elif isinstance(obj, list):
        for v in obj:
            out += strings_in(v)
    return out


def make_needles(chunks: list[tuple[str, int, str]], min_len: int) -> dict[str, list[tuple[str, str]]]:
    """(chunk_id, tier, 글) 목록 → {앞 24자: [(문장 앞 40자, chunk_id)...]}. 문장·줄 단위로 자르고 min_len 글자 이상만 쓴다."""
    idx: dict[str, list[tuple[str, str]]] = {}
    seen: set[str] = set()
    for cid, _tier, text in chunks:
        for piece in SPLIT.split(text or ""):
            p = norm(piece).rstrip(".!?。 ")                                  # 끝의 문장부호는 빼고(마침표 없이 복사돼도 잡음)
            if len(p) < max(min_len, KEY_LEN) or p in seen:
                continue
            seen.add(p)
            idx.setdefault(p[:KEY_LEN], []).append((p[:PREFIX], cid))
    return idx


def find_needles(text: str, idx: dict[str, list[tuple[str, str]]]) -> list[str]:
    """text 안에 들어 있는 바늘의 chunk_id 목록(중복 제거)."""
    t = norm(text)
    hits: list[str] = []
    for i in range(len(t) - KEY_LEN + 1):
        for needle, cid in idx.get(t[i:i + KEY_LEN], ()):
            if t.startswith(needle, i) and cid not in hits:
                hits.append(cid)
    return hits


def scan_requests(requests: list[dict], idx: dict, forbid: list[str], names: list[str]) -> list[dict]:
    """요청마다 tier 1·2 문장·금지 낱말·지원자 이름이 있는지. 결과는 {req, purpose, kind, ...}. 기밀 본문은 담지 않는다."""
    forbid = [w for w in forbid if len(w) >= 2 and not ID_LIKE.fullmatch(w)]
    findings: list[dict] = []
    for n, rq in enumerate(requests):
        text = "\n".join(strings_in(rq.get("body")))
        for cid in find_needles(text, idx):
            findings.append({"req": n, "kind": "tier1·2 문장", "chunk_id": cid})
        plain = DOC_ID.sub(" ", text)                                          # 문서 ID 글자는 제외하고 낱말 검사
        for w in forbid:
            if w in plain:
                findings.append({"req": n, "kind": "금지 낱말", "word": w})
        for w in names:
            if w in plain:
                findings.append({"req": n, "kind": "지원자 이름", "word": w})
    return findings


# ───────────────────────────── DB (읽기 전용)
def connect(url: str):
    import psycopg
    return psycopg.connect(url, options="-c default_transaction_read_only=on")


def load_reference(con, min_len: int):
    chunks = [(r[0], r[1], r[2]) for r in con.execute("SELECT chunk_id, tier, chunk_text FROM v_search_chunks WHERE tier IN (1,2)").fetchall()]
    forbid = sorted({w for (arr,) in con.execute("SELECT forbid FROM v_search_chunks WHERE forbid IS NOT NULL").fetchall() for w in arr})
    names = sorted({n for (n,) in con.execute("SELECT name FROM candidate_pii WHERE name IS NOT NULL").fetchall() if len(n) >= 2})
    return make_needles(chunks, min_len), forbid, names, len(chunks)


def cmd_db(args) -> int:
    con = connect(args.db)
    q = lambda s: con.execute(s).fetchall()                                    # noqa: E731
    bad = 0
    print(f"DB {q('select current_database()')[0][0]} · migration {q('select version_num from alembic_version')[0][0]} (읽기 전용)")
    for label, view in (("S2 면접 호출", "v_interview_confidential_external"), ("S3 종합 호출", "v_final_confidential_external")):
        n = q(f"select count(*) from {view}")[0][0]
        bad += n
        print(f"  {label}: tier 1·2 표시가 있는데 ollama 가 아닌 호출 {n}건 ({view})")
    for label, tab in (("S2 면접", "interview_llm_call"), ("S3 종합", "final_report_llm_call")):
        rows = q(f"select provider, min_tier, count(*) from {tab} group by 1,2 order by 1,2")
        print(f"  {label} 호출 제공자 × tier: " + ", ".join(f"{p}/tier{t}={c}" for p, t, c in rows))
        ext_bad = [r for r in rows if r[0] != "ollama" and r[1] not in (0, 3)]
        if ext_bad:
            bad += sum(r[2] for r in ext_bad)
            print(f"    ⚠ 외부 호출인데 tier 0·3 이 아닌 것: {ext_bad}")
    n = q("select count(*) from final_report_llm_call where node='affect_agent' and provider<>'ollama'")[0][0]
    bad += n
    print(f"  affect_agent 호출 중 ollama 가 아닌 것 {n}건 (온프레미스만 허용)")
    s1 = q("select e->>'provider', count(*) from coding_result r, jsonb_array_elements(coalesce(r.s1_trace->'llm_calls','[]'::jsonb)) e group by 1 order by 1")
    print("  S1 코딩 준비 호출 제공자(tier 기록 없음, 참고만): " + (", ".join(f"{p}={c}" for p, c in s1) or "없음"))
    print("  S0 1차 서류 호출: DB 에 호출 기록 표가 없어 점검하지 못함")
    print("결과:", "문제 없음" if bad == 0 else f"의심 {bad}건")
    print("이 점검의 한계: 프롬프트 원문은 DB 에 없다. 글자 단위 검사는 record/scan 으로 한다.")
    return 0 if bad == 0 else 1


# ───────────────────────────── 요청 가로채기
def install_recorder(out: Path, passthrough: bool) -> list:
    import httpx
    real = httpx.Client.request
    recs: list[dict] = []
    out.parent.mkdir(parents=True, exist_ok=True)
    fh = open(out, "w", encoding="utf-8")

    def patched(self, method, url, *a, **kw):
        u = str(url)
        if "api.anthropic.com" not in u:
            return real(self, method, url, *a, **kw)
        body = kw.get("json")
        if body is None and kw.get("content"):
            try:
                body = json.loads(kw["content"])
            except (ValueError, TypeError):
                body = None
        rec = {"n": len(recs), "t": time.strftime("%H:%M:%S"), "url": u, "model": (body or {}).get("model"), "body": body}   # 키·헤더는 남기지 않는다
        recs.append(rec)
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        fh.flush()
        if passthrough:
            return real(self, method, url, *a, **kw)
        return httpx.Response(200, json=FAKE_BODY, request=httpx.Request(method, u))

    httpx.Client.request = patched
    return recs


def cmd_record(args) -> int:
    script = args.cmd[1:] if args.cmd and args.cmd[0] == "--" else args.cmd
    if not script:
        print("실행할 스크립트가 없다. 예: record --out f.jsonl -- tools/baseline_s2.py --runs 1 ...")
        return 2
    if any(re.search(r"/postgres(\?|$)", a) for a in script):
        print("운영·개발 DB(postgres)를 가리키는 인자가 있어 돌리지 않는다. 시험·복제 DB 를 쓰세요.")
        return 2
    if not args.passthrough:
        os.environ.setdefault("ANTHROPIC_API_KEY", "leakcheck-fake")           # 가짜 모드: 키가 없어도 요청까지 가게(외부로 나가지 않음)
        os.environ.setdefault("ANTHROPIC_MODEL", "leakcheck-fake")
    recs = install_recorder(Path(args.out), args.passthrough)
    sys.path.insert(0, str(ROOT))
    sys.argv = script
    print(f"[record] {'실제 전송(passthrough)' if args.passthrough else '가짜 응답(외부로 안 나감)'} · 스크립트 {script[0]}")
    code = 0
    try:
        runpy.run_path(script[0], run_name="__main__")
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code in (None, 0) else 1)
    print(f"[record] 스크립트 종료 코드 {code} · 가로챈 외부 요청 {len(recs)}개 → {args.out}")
    if not recs:
        print("가로챈 요청이 없다. 스크립트가 외부 API 를 부르지 않았거나(가짜 모델 사용) 호출 전에 끝났다. 검사할 글이 없으므로 ‘문제 없음’이 아니라 ‘검사 못 함’이다.")
        return 2
    return cmd_scan(argparse.Namespace(file=args.out, db=args.db, min_len=args.min_len))


# ───────────────────────────── 검사
def cmd_scan(args) -> int:
    reqs = [json.loads(line) for line in open(args.file, encoding="utf-8") if line.strip()]
    con = connect(args.db)
    idx, forbid, names, n_chunks = load_reference(con, args.min_len)
    n_needles = sum(len(v) for v in idx.values())
    print(f"[scan] 요청 {len(reqs)}개 · 기준: tier 1·2 청크 {n_chunks}개에서 문장 {n_needles}개(≥{max(args.min_len, KEY_LEN)}자), 금지 낱말 {len(forbid)}개, 지원자 이름 {len(names)}개")
    findings = scan_requests(reqs, idx, forbid, names)
    if not findings:
        print("결과: 나간 글에서 tier 1·2 문장·금지 낱말·지원자 이름이 발견되지 않았다.")
        print("한계: 글이 그대로 복사된 경우만 잡는다(요약·바꿔 쓴 문장은 못 잡음).")
        return 0
    print(f"결과: 의심 {len(findings)}건")
    for f in findings[:50]:
        r = reqs[f["req"]]
        what = f.get("chunk_id") or f.get("word", "")
        h = hashlib.sha1(str(what).encode()).hexdigest()[:6]
        print(f"  요청 #{f['req']} ({r.get('model')}, {r.get('t')}): {f['kind']} — {what if f['kind'] == 'tier1·2 문장' else '낱말 ' + h}")
    return 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="외부 API 누출 검사 (읽기 전용 DB + 요청 가로채기)")
    ap.add_argument("--db", default=os.environ.get("DATABASE_URL"), help="DB 주소(기본: 환경변수 DATABASE_URL). 읽기 전용으로만 연다")
    sub = ap.add_subparsers(dest="cmd_name", required=True)
    sub.add_parser("db", help="DB 호출 기록 점검")
    r = sub.add_parser("record", help="스크립트를 돌리며 외부 요청을 가로채 검사")
    r.add_argument("--out", default=str(ROOT / "cache" / "leak_req.jsonl"))
    r.add_argument("--passthrough", action="store_true", help="가짜 응답 대신 실제로 보낸다(비용 발생)")
    r.add_argument("--min-len", type=int, default=KEY_LEN)
    r.add_argument("cmd", nargs=argparse.REMAINDER, help="-- 뒤에 실행할 스크립트와 인자")
    s = sub.add_parser("scan", help="record 가 남긴 JSONL 검사")
    s.add_argument("file")
    s.add_argument("--min-len", type=int, default=KEY_LEN)
    args = ap.parse_args(argv)
    if not args.db:
        print("DB 주소가 없다. 환경변수 DATABASE_URL 또는 --db 로 주세요(비밀번호를 이 파일에 적어 두지 않는다).")
        return 2
    return {"db": cmd_db, "record": cmd_record, "scan": cmd_scan}[args.cmd_name](args)


if __name__ == "__main__":
    sys.exit(main())
