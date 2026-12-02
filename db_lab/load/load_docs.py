"""회사 문서 적재 (DB TRD 11-06 v0.2). corpus_v3 마크다운의 META 주석을 읽어 company_docs·doc_chunks에 넣는다.

  python -m load.load_docs corpus/*.md                      # 벡터 없이 (검증·BM25용)
  python -m load.load_docs corpus/*.md --embed bge-m3       # 벡터까지
  python -m load.load_docs corpus/*.md --check              # DB에 쓰지 않고 파싱·검사만
  python -m load.load_docs corpus/*.md --replace --reset-screening   # 1차 평가 결과가 문서를 가리키고 있을 때

형식 A (META_SPEC v0.3, 01~12·01b·17·18)
  # 제목
  <!--meta: doc=…; doc_type=…; tier=…; topic=…; disclosure=…; [status=…;] stages=…[; paired_doc=…]-->
  ## 섹션 헤딩
  <!--meta: sec=…; dept=…; level=…; ct_band=…[; related=…]-->
  <!--forbid: …-->        (tier 1·2만)
  본문
형식 B (13·14)
  ## ID 제목
  <!--meta: doc=…; doc_type=…; tier=…; topic=…; dept=…; level=…; ct_band=…; disclosure=…[; related=…]-->
  본문 (### 하위 제목 포함)
  → 섹션 ID = 헤딩 첫 낱말, topic·related·algo는 청크 단위, stages 없으면 {2차} (11-06 계정주 결정)
     algo = 단위 코드 알고리즘 유형 (14, 11-08 계정주 ①) → doc_chunks.algo = algo_type 키 (0016, 이름·별칭도 받아 키로)

문서 값은 바꾸지 않는다. tier는 0~3만 받는다: tier 4 등은 파일·문서 ID를 알려 주고 거부한다(변환 없음, 11-07).
paired_doc(장애 회고 공개판 → 상세판, 11-07 결정 3′)은 company_docs.paired_doc 칸에 넣는다.
파일 하나 = 트랜잭션 하나. 같은 doc_id가 있으면 --replace일 때만 지우고 다시 넣는다.
"""
from __future__ import annotations

import argparse
import glob
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from load.common import connect, vec_literal

LIST_KEYS = {"dept", "level", "stages", "related"}
DOC_KEYS = {"doc", "doc_type", "tier", "topic", "disclosure", "status", "stages", "paired_doc"}
SEC_KEYS = {"sec", "dept", "level", "ct_band", "related"}
B_SEC_KEYS = {"dept", "level", "ct_band", "related", "topic", "algo"}     # 형식 B에서 섹션마다 달라도 되는 값
DEFAULT_STAGES = ["2차"]

META = re.compile(r"^<!--meta:\s*(.*?)\s*-->\s*$")
FORBID = re.compile(r"^<!--forbid:\s*(.*?)\s*-->\s*$")
COMMENT = re.compile(r"^<!--.*-->\s*$")


class CorpusError(Exception):
    pass


def parse_meta(s: str) -> dict:
    out = {}
    for part in s.split(";"):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise CorpusError(f"meta 형식 오류: {part!r}")
        k, v = (x.strip() for x in part.split("=", 1))
        out[k] = [x for x in v.split("|") if x] if k in LIST_KEYS else v
    return out


@dataclass
class Section:
    sec: str
    heading: str
    meta: dict
    forbid: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(self.lines).strip()


@dataclass
class Doc:
    doc_id: str
    title: str
    meta: dict
    fmt: str                       # 'A' 또는 'B'
    sections: list[Section] = field(default_factory=list)


def parse_file(path: Path) -> list[Doc]:
    lines = path.read_text(encoding="utf-8").splitlines()
    docs: dict[str, Doc] = {}
    order: list[str] = []
    file_title = ""
    doc: Doc | None = None
    sec: Section | None = None
    pending_h1: str | None = None
    pending_h2: str | None = None

    def nxt(i):
        j = i + 1
        while j < len(lines) and not lines[j].strip():
            j += 1
        return lines[j] if j < len(lines) else ""

    for i, raw in enumerate(lines):
        line = raw.rstrip()
        where = f"{path.name}:{i + 1}"
        if line.startswith("# "):
            sec = None
            if META.match(nxt(i)) and "doc=" in nxt(i):
                pending_h1 = line[2:].strip()
            else:
                file_title = line[2:].strip()
                doc = None
            continue
        if line.startswith("## "):
            pending_h2 = line[3:].strip()
            sec = None
            continue
        m = META.match(line)
        if m:
            meta = parse_meta(m.group(1))
            if pending_h1 is not None and "doc" in meta:              # 형식 A 문서 시작
                unknown = set(meta) - DOC_KEYS
                if unknown:
                    raise CorpusError(f"{where} 문서 meta에 모르는 키 {unknown}")
                if meta["doc"] in docs:
                    raise CorpusError(f"{where} doc ID 중복 {meta['doc']}")
                doc = Doc(meta["doc"], pending_h1, meta, "A")
                docs[doc.doc_id] = doc
                order.append(doc.doc_id)
                pending_h1 = None
            elif pending_h2 is not None and "sec" in meta:            # 형식 A 섹션
                if doc is None or doc.fmt != "A":
                    raise CorpusError(f"{where} 문서 meta 없이 섹션 meta가 나옴")
                unknown = set(meta) - SEC_KEYS
                if unknown:
                    raise CorpusError(f"{where} 섹션 meta에 모르는 키 {unknown}")
                sec = Section(meta["sec"], pending_h2, meta)
                doc.sections.append(sec)
                pending_h2 = None
            elif pending_h2 is not None and "doc" in meta:            # 형식 B 섹션 (doc meta를 섹션마다)
                unknown = set(meta) - DOC_KEYS - B_SEC_KEYS
                if unknown:
                    raise CorpusError(f"{where} 형식 B meta에 모르는 키 {unknown}")
                did = meta["doc"]
                doc_meta = {k: v for k, v in meta.items() if k not in B_SEC_KEYS}
                if did not in docs:
                    title = re.sub(r"^\(가상\)\s*정돌테크\s*", "", file_title) or did
                    docs[did] = Doc(did, f"{title} · {did}", doc_meta, "B")
                    order.append(did)
                elif docs[did].fmt != "B" or docs[did].meta != doc_meta:
                    raise CorpusError(f"{where} {did}의 문서 값이 앞 섹션과 다름: {doc_meta} vs {docs[did].meta}")
                doc = docs[did]
                sec_id = pending_h2.split()[0]
                sec = Section(sec_id, pending_h2, {k: v for k, v in meta.items() if k in B_SEC_KEYS})
                doc.sections.append(sec)
                pending_h2 = None
            else:
                raise CorpusError(f"{where} 제목 없이 meta가 나옴")
            continue
        f = FORBID.match(line)
        if f:
            if sec is None:
                raise CorpusError(f"{where} 섹션 밖 forbid")
            sec.forbid = [x for x in f.group(1).split("|") if x]
            continue
        if COMMENT.match(line):
            continue
        if pending_h2 is not None and line.strip():
            raise CorpusError(f"{where} 섹션 meta가 없는 헤딩: {pending_h2!r}")
        if sec is not None:
            sec.lines.append(raw)
    return [docs[d] for d in order]


TIERS = {"0", "1", "2", "3"}


def tier_check(docs: list[Doc], source: str) -> list[str]:
    """tier 0~3 밖의 값 (예: 예전 tier 4)은 변환하지 않고 어디인지 알려 준다."""
    return [f"{source}: {d.doc_id} tier={d.meta.get('tier')!r} (허용 0~3, 변환하지 않음)"
            for d in docs if str(d.meta.get("tier")) not in TIERS]


def doc_row(d: Doc, source: str) -> dict:
    m = d.meta
    stages = m.get("stages")
    rec = {}
    if not stages:
        stages, rec["stages_default"] = DEFAULT_STAGES, True
    topic = m.get("topic")
    if d.fmt == "B":
        topics = {s.meta.get("topic") for s in d.sections}
        topic = topics.pop() if len(topics) == 1 else "COMMON"
        rec["section_topics"] = len(topics) > 1 or None
    return {
        "doc_id": d.doc_id, "doc_type": m.get("doc_type"), "title": d.title,
        "tier": int(m["tier"]) if m.get("tier", "").isdigit() else m.get("tier"),
        "topic": topic, "disclosure": m.get("disclosure"), "status": m.get("status"),
        "stages": stages, "source_file": source, "paired_doc": m.get("paired_doc"),
        "raw_text": "\n\n".join(f"## {s.heading}\n{s.text}" for s in d.sections),
        "meta": json.dumps({k: v for k, v in rec.items() if v}, ensure_ascii=False),
    }


def chunk_rows(d: Doc) -> list[dict]:
    rows = []
    for ord_, s in enumerate(d.sections, 1):
        m = s.meta
        for k in ("dept", "level", "ct_band"):
            if not m.get(k):
                raise CorpusError(f"{d.doc_id} {s.sec}: {k} 없음")
        rows.append({
            "chunk_id": f"{d.doc_id}#{s.sec}", "doc_id": d.doc_id, "ord": ord_, "sec": s.sec,
            "heading": s.heading, "topic": m.get("topic") or d.meta.get("topic"),
            "dept": m["dept"], "level": m["level"], "ct_band": m["ct_band"],
            "related": m.get("related", []), "forbid": s.forbid, "algo": m.get("algo"),
            "chunk_text": s.text, "embed_text": f"{d.title} > {s.heading}\n{s.text}",
        })
    return rows


def leak_check(all_docs: list[Doc]) -> list[str]:
    """tier 0·3 본문에 tier 1·2 forbid 고유명(고객·내부 시스템 이름)이 나오면 경고."""
    names = set()
    for d in all_docs:
        if d.meta.get("tier") in ("1", "2"):
            for s in d.sections:
                names |= {x for x in s.forbid if not re.fullmatch(r"[A-Z]{3}-[A-Z]{3}", x)}   # ID 접두어는 제외
    out = []
    for d in all_docs:
        if d.meta.get("tier") in ("0", "3"):
            for s in d.sections:
                hit = sorted(n for n in names if n in s.text)
                if hit:
                    out.append(f"{d.doc_id}#{s.sec}: {hit}")
    return out


# 1차 평가 결과 중 문서 조각(chunk_id)을 가리키는 테이블. 문서를 다시 넣으면 이 행들이 가리킬 곳을 잃는다.
SCREENING_REFS = ("resume_evidence", "resume_similarity", "screening_labels", "screening_similarity_opinions")


def screening_refs(conn, doc_ids: list[str]) -> dict[str, int]:
    """다시 넣을 문서를 가리키는 1차 평가 행 수 (테이블별, 0건은 뺌)."""
    out = {}
    for t in SCREENING_REFS:
        n = conn.execute(f"""SELECT count(*) FROM {t} x JOIN doc_chunks c USING (chunk_id)
                             WHERE c.doc_id = ANY(%s)""", (doc_ids,)).fetchone()[0]
        if n:
            out[t] = n
    return out


def reset_screening(conn, doc_ids: list[str]) -> dict[str, int]:
    """그 문서를 근거로 쓴 지원 건의 1차 평가 결과를 통째로 지운다 (일부만 지우면 평가가 반쪽이 됨).
    지원 건·이력서·요약·벡터는 남긴다. 다시 평가하려면 screening.run을 다시 돌린다."""
    with conn.transaction():
        apps = [r[0] for r in conn.execute("""
            SELECT x.application_id FROM resume_evidence x JOIN doc_chunks c USING (chunk_id) WHERE c.doc_id = ANY(%(d)s)
            UNION SELECT x.application_id FROM resume_similarity x JOIN doc_chunks c USING (chunk_id) WHERE c.doc_id = ANY(%(d)s)
            UNION SELECT x.application_id FROM screening_similarity_opinions x JOIN doc_chunks c USING (chunk_id)
                  WHERE c.doc_id = ANY(%(d)s)
            UNION SELECT e.application_id FROM screening_labels x JOIN screening_evaluations e USING (evaluation_id)
                  JOIN doc_chunks c USING (chunk_id) WHERE c.doc_id = ANY(%(d)s)""", {"d": doc_ids})]
        n = {"지원 건": len(apps)}
        n["screening_evaluations"] = conn.execute(
            "DELETE FROM screening_evaluations WHERE application_id = ANY(%s)", (apps,)).rowcount   # 라벨·의견·부서 근거는 CASCADE
        n["resume_evidence"] = conn.execute("DELETE FROM resume_evidence WHERE application_id = ANY(%s)", (apps,)).rowcount
        n["resume_similarity"] = conn.execute("DELETE FROM resume_similarity WHERE application_id = ANY(%s)", (apps,)).rowcount
    return n


def load_file(conn, path: Path, docs: list[Doc], replace: bool, embedder) -> dict:
    rep = {"file": path.name, "docs": len(docs), "chunks": 0, "stages_default": 0, "embedded": 0}
    bad = tier_check(docs, path.name)
    if bad:
        raise CorpusError("; ".join(bad))
    with conn.transaction(), conn.cursor() as cur:
        for d in docs:
            row = doc_row(d, path.name)
            if replace:
                cur.execute("DELETE FROM company_docs WHERE doc_id=%s", (d.doc_id,))
            cur.execute("""INSERT INTO company_docs (doc_id, doc_type, title, tier, topic, disclosure, status,
                                                     stages, source_file, raw_text, meta, paired_doc)
                           VALUES (%(doc_id)s,%(doc_type)s,%(title)s,%(tier)s,%(topic)s,%(disclosure)s,%(status)s,
                                   %(stages)s,%(source_file)s,%(raw_text)s,%(meta)s,%(paired_doc)s)""", row)
            rep["stages_default"] += "stages_default" in row["meta"]
            chunks = chunk_rows(d)
            vecs = embedder([c["embed_text"] for c in chunks]) if embedder else [None] * len(chunks)
            for c, v in zip(chunks, vecs):
                c["embedding"] = vec_literal(v) if v is not None else None
                c["embed_model"] = embedder.name if v is not None else None
                if c["algo"]:                                    # 0016: 키·표시 이름·별칭 → 키, 없으면 멈춤
                    key = cur.execute("SELECT algo_key_of(%s)", (c["algo"],)).fetchone()[0]
                    if key is None:
                        raise CorpusError(f"{path.name}: {c['chunk_id']} algo={c['algo']!r} 가 algo_type에 없음 (추측하지 않음)")
                    c["algo"] = key
                cur.execute("""INSERT INTO doc_chunks (chunk_id, doc_id, ord, sec, heading, topic, dept, level, ct_band,
                                                       related, forbid, chunk_text, embed_text, embedding, embed_model, algo)
                               VALUES (%(chunk_id)s,%(doc_id)s,%(ord)s,%(sec)s,%(heading)s,%(topic)s,%(dept)s,%(level)s,
                                       %(ct_band)s,%(related)s,%(forbid)s,%(chunk_text)s,%(embed_text)s,
                                       %(embedding)s::vector,%(embed_model)s,%(algo)s)""", c)
                rep["embedded"] += v is not None
            rep["chunks"] += len(chunks)
        bad = cur.execute("""SELECT chunk_id, unknown_labels FROM v_jdc_algo
                             WHERE doc_id = ANY(%s) AND unknown_labels <> '{}'""", ([d.doc_id for d in docs],)).fetchall()
        if bad:                                                  # 0016: 13 JD '연결 알고리즘 유형' 표기 검사
            raise CorpusError(f"{path.name}: 연결 알고리즘 유형 표기가 algo_type에 없음 {bad[:5]}")
    return rep


def missing_public(conn) -> list[str]:
    """장애 회고 상세판(tier 2)인데 공개판(tier 3, paired_doc)이 없는 문서 (11-07 결정 3′)."""
    return [r[0] for r in conn.execute("SELECT doc_id FROM v_incident_missing_public ORDER BY 1")]


def card_unknown_jdc(conn) -> list[str]:
    """기술 카드(CRT-CARD) related의 JD 역량 ID 중 JD 체크리스트에 없는 것 (11-07 15시)."""
    return [f"{c} → {j}" for c, j in conn.execute("SELECT chunk_id, jdc FROM v_card_unknown_jdc ORDER BY 1, 2")]


def check_postings(conn) -> list[str]:
    rows = conn.execute("""SELECT p.posting_code, p.hrq_doc FROM job_postings p
                           LEFT JOIN company_docs d ON d.doc_id = p.hrq_doc
                           WHERE p.hrq_doc IS NOT NULL AND d.doc_id IS NULL""").fetchall()
    out = [f"{code}: hrq_doc {hrq} 이 company_docs에 없음" for code, hrq in rows]
    # 0014: 필수 요건 0개 공고 = 1차 평가 불가 (경고만, 막지 않음)
    rows = conn.execute("""SELECT p.posting_code, p.hrq_doc, p.career_level FROM job_postings p
                           WHERE NOT EXISTS (SELECT 1 FROM v_posting_requirements r
                                             WHERE r.posting_code = p.posting_code AND r.kind = 'required')
                           ORDER BY 1""").fetchall()
    out += [f"{code}: {hrq} {lvl} 필수 요건 0개 (1차 평가 불가)" for code, hrq, lvl in rows]
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--embed", choices=["none", "bge-m3"], default="none")
    ap.add_argument("--embed-device", default="cpu")
    ap.add_argument("--replace", action="store_true")
    ap.add_argument("--check", action="store_true", help="DB에 쓰지 않고 파싱·검사만")
    ap.add_argument("--reset-screening", action="store_true",
                    help="--replace 때 그 문서를 근거로 쓴 1차 평가 결과를 지우고 진행 (0022부터는 지우지 않아도 기록이 깨지지 않음)")
    ap.add_argument("--corpus-version", help="이 적재의 코퍼스 판 이름(예 1110a). 적재 뒤 doc_chunks 전체를 이 판으로 보관하고 활성으로 (0022)")
    ap.add_argument("--db-url")
    a = ap.parse_args(argv)

    paths = sorted({Path(p) for f in a.files for p in (glob.glob(f) or [f])})   # Windows cmd는 glob을 안 펼침
    parsed = [(p, parse_file(p)) for p in paths]
    all_docs = [d for _, ds in parsed for d in ds]
    bad_tier = [w for p, ds in parsed for w in tier_check(ds, p.name)]
    if bad_tier:
        raise SystemExit("tier 값 오류 (적재 안 함):\n  " + "\n  ".join(bad_tier))
    dup = {d.doc_id for d in all_docs if sum(x.doc_id == d.doc_id for x in all_docs) > 1}
    if dup:
        raise SystemExit(f"파일 사이 doc ID 중복: {sorted(dup)}")
    for w in leak_check(all_docs):
        print("⚠ 고유명 누출 의심", w)
    print(f"파싱: 파일 {len(paths)}, 문서 {len(all_docs)}, 섹션 {sum(len(d.sections) for d in all_docs)}")
    if a.check:
        return
    if not a.corpus_version:
        raise SystemExit("--corpus-version <판> 이 필요합니다 (예 --corpus-version 1110a). 판마다 섹션을 보관해 기록 근거가 깨지지 않게 합니다 (0022)")

    embedder = None
    if a.embed == "bge-m3":
        from load.common import BgeM3Embedder
        embedder = BgeM3Embedder(device=a.embed_device)
    with connect(a.db_url) as conn:
        if conn.execute("SELECT 1 FROM corpus_versions WHERE corpus_version=%s", (a.corpus_version,)).fetchone():
            raise SystemExit(f"판 {a.corpus_version} 은 이미 있습니다. 새 판 이름을 주세요 (판은 고치지 않고 쌓습니다)")
        if a.replace:
            refs = screening_refs(conn, [d.doc_id for d in all_docs])
            if refs and a.reset_screening:
                print("1차 평가 결과 지움:", ", ".join(f"{k} {v}" for k, v in reset_screening(conn, [d.doc_id for d in all_docs]).items()))
            elif refs:   # 0022: 기록은 이전 판 청크를 가리키므로 그대로 둔다
                print("1차 기록은 이전 판 근거로 남김:", ", ".join(f"{t} {n}행" for t, n in refs.items()))
        for p, ds in parsed:
            r = load_file(conn, p, ds, a.replace, embedder)
            note = f", stages 기본값(2차) {r['stages_default']}" if r["stages_default"] else ""
            print(f"{r['file']}: 문서 {r['docs']}, 청크 {r['chunks']}, 벡터 {r['embedded']}{note}")
        for w in check_postings(conn):
            print("⚠", w)
        miss = missing_public(conn)
        print(f"공개판 짝 누락: {len(miss)}건" + (f" {miss}" if miss else ""))
        with conn.transaction():
            n = conn.execute("SELECT snapshot_corpus(%s, %s)", (a.corpus_version, f"load_docs {len(paths)}파일")).fetchone()[0]
        print(f"코퍼스 판 {a.corpus_version}: 섹션 {n}개 보관, 활성")
        cards = conn.execute("SELECT count(DISTINCT doc_id), count(*) FROM doc_chunks WHERE doc_id LIKE 'CRT-CARD%'").fetchone()
        bad = card_unknown_jdc(conn)
        print(f"기술 카드: 문서 {cards[0]}, 섹션 {cards[1]}, 없는 JD 역량 ID {len(bad)}건" + (f" {bad[:10]}" if bad else ""))


if __name__ == "__main__":
    main()
