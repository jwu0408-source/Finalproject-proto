"""공고 만들기·고치기·게시. **공고를 만드는 함수는 `create_posting` 하나뿐이다** — 관리자 화면(source='manual')도, 나중에 문서 편입 에이전트(source='doc_agent')도 같은 함수를 부른다.

- 만들면 draft. 게시(open)는 `publish_posting` 한 곳이고, 아래 검사를 모두 통과해야 한다(하나라도 안 맞으면 막고 이유 목록을 돌려준다):
  필수 언어·접수 마감(apply_until)·모집 인원이 채워짐 / HRQ 문서가 있고 그 공고의 직군(부서)과 맞음 / 공고 레벨의 필수 요건 1개 이상, 문서가 다루는 레벨마다 필수 요건 1개 이상 /
  직군 JD(CRT-JDC-<직군>) 존재 / 제품 코드(topic)가 DB CHECK 목록 안.
- HRQ 요건은 코퍼스에 이미 적재된 HRQ 문서를 **고르기만** 한다. 요건 직접 입력·DB에 문서를 직접 넣는 일은 하지 않는다(문서 편입 에이전트와 같은 경로 코퍼스 파일 → load_docs 로 붙일 때까지).
  HRQ 계약: 요건 ID `HRQ-<부서>-<제품>-R<n>`, 레벨은 META level, 요건 섹션은 s5부터 — `v_posting_requirements`(0014)가 읽는 형식 그대로.
- 허용 값 목록(제품 코드·경력 레벨·언어)은 코드에 적지 않고 DB CHECK 정의에서 읽는다.
- 지원자가 한 명이라도 생기면 직군·경력 레벨·경력 개월·코딩 언어·제품 코드·HRQ 문서는 잠긴다(update_posting 이 거절).
- 이 함수들은 applications.status 를 건드리지 않는다.
"""
from __future__ import annotations

import re
import secrets
from datetime import date, datetime
from typing import Iterable

import psycopg

SOURCES = ("manual", "doc_agent")
LOCKED_AFTER_APPLICANTS = ("job_family", "career_level", "min_relevant_months", "max_relevant_months", "required_langs", "topic", "hrq_doc", "coding_minutes", "coding_langs")
EDITABLE = ("title", "job_family", "career_level", "min_relevant_months", "max_relevant_months", "required_langs", "topic", "hrq_doc",
            "headcount", "headcount_note", "apply_until", "close_at", "exam_from", "opens_at", "announce_on", "coding_minutes", "coding_langs")


class PostingError(Exception):
    def __init__(self, code: str, message: str = "", reasons: list[str] | None = None):
        super().__init__(code)
        self.code, self.message, self.reasons = code, message or code, reasons or []


def _check_defs(conn: psycopg.Connection) -> list[str]:
    return [d for (d,) in conn.execute("""SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'job_postings'::regclass AND contype = 'c'""")]


def allowed_values(conn: psycopg.Connection) -> dict[str, list[str]]:
    """제품 코드(topic)·경력 레벨(career_level)·코딩 언어(required_langs) 허용 목록 = job_postings CHECK 정의에서 읽는다."""
    out: dict[str, list[str]] = {"topics": [], "levels": [], "langs": []}
    for d in _check_defs(conn):
        vals = re.findall(r"'([^']+)'::text", d)
        if "topic = ANY" in d:
            out["topics"] = sorted(set(vals))
        elif re.search(r"career_level = ANY", d):
            out["levels"] = vals
        elif "required_langs <@" in d:
            out["langs"] = vals
    return out


def topic_codes(conn: psycopg.Connection) -> list[str]:
    return allowed_values(conn)["topics"]


def hrq_docs(conn: psycopg.Connection) -> list[dict]:
    """코퍼스에 적재된 HRQ 문서(선택지). 직군=부서 코드, 제품 코드, 요건 개수."""
    rows = conn.execute("""SELECT d.doc_id, d.title, split_part(d.doc_id, '-', 2) AS dept, split_part(d.doc_id, '-', 3) AS product,
                                  (SELECT count(*) FROM v_search_chunks c WHERE c.doc_id = d.doc_id AND split_part(c.heading, ' ', 1) ~ ('^' || d.doc_id || '-R[0-9]+$')) AS n_req
                           FROM company_docs d WHERE d.doc_id LIKE 'HRQ-%%' AND d.tier = 0 ORDER BY d.doc_id""").fetchall()
    return [dict(zip(("doc_id", "title", "dept", "product", "requirements"), r)) for r in rows]


_FRIENDLY = {"job_postings_band_range": "경력 레벨과 경력 개월이 맞지 않습니다(레벨마다 허용되는 개월 범위가 다릅니다)",
             "job_postings_dates": "접수 마감은 전형 마감(응시 기간 끝)보다 앞서야 합니다",
             "job_postings_exam_from": "응시 시작은 전형 마감보다 앞서야 하고, 응시 시작을 정하면 전형 마감도 있어야 합니다"}


def _db_reason(e: psycopg.errors.Error) -> str:
    name = getattr(e.diag, "constraint_name", None)
    return _FRIENDLY.get(name or "", str(e).splitlines()[0])


def _next_code(conn: psycopg.Connection, family: str) -> str:
    n = conn.execute("""SELECT coalesce(max(substring(posting_code FROM '[0-9]+$')::int), 0) + 1 FROM job_postings WHERE posting_code ~ %s""", (f"^JP-{family}-[0-9]+$",)).fetchone()[0]
    return f"JP-{family}-{n:02d}"


def _req_levels(conn: psycopg.Connection, hrq: str) -> dict[str, int]:
    """HRQ 문서가 다루는 레벨 → 그 레벨의 필수 요건 개수 (요건 항목 = 헤딩 첫 낱말이 '<doc>-R<n>'인 섹션)."""
    rows = conn.execute("""SELECT lv, count(*) FILTER (WHERE gubun = '필수') FROM (
                               SELECT unnest(c.level) AS lv, substring(c.chunk_text FROM '구분:\\s*(필수|우대)') AS gubun
                               FROM v_search_chunks c WHERE c.doc_id = %s AND split_part(c.heading, ' ', 1) ~ ('^' || %s || '-R[0-9]+$')) t GROUP BY lv""", (hrq, hrq)).fetchall()
    return {lv: n for lv, n in rows}


def readiness(conn: psycopg.Connection, posting_code: str) -> list[str]:
    """게시(open) 전 검사. 막는 이유 목록(비어 있으면 게시할 수 있다)."""
    row = conn.execute("""SELECT job_family, career_level, required_langs, topic, hrq_doc, headcount, apply_until, title FROM job_postings WHERE posting_code=%s""", (posting_code,)).fetchone()
    if row is None:
        raise PostingError("POSTING_NOT_FOUND", f"공고 {posting_code} 가 없습니다")
    family, level, langs, topic, hrq, headcount, apply_until, title = row
    why: list[str] = []
    if not (title or "").strip():
        why.append("제목이 비어 있습니다")
    if not langs:
        why.append("필수 언어(required_langs)가 비어 있습니다")
    if apply_until is None:
        why.append("접수 마감(apply_until)이 비어 있습니다")
    if headcount is None:
        why.append("모집 인원(headcount)이 비어 있습니다")
    if not topic or topic not in topic_codes(conn):
        why.append(f"제품 코드(topic)가 허용 목록({', '.join(topic_codes(conn))})에 없습니다: {topic!r}")
    if not conn.execute("SELECT 1 FROM company_docs WHERE doc_id = %s", (f"CRT-JDC-{family}",)).fetchone() and \
            not conn.execute("SELECT 1 FROM job_descriptions WHERE posting_code = %s AND is_active", (posting_code,)).fetchone():
        why.append(f"직군 JD(CRT-JDC-{family})가 없습니다")
    if not hrq:
        why.append("HRQ 요건 문서(hrq_doc)가 붙어 있지 않습니다")
    elif not conn.execute("SELECT 1 FROM company_docs WHERE doc_id = %s AND doc_id LIKE 'HRQ-%%'", (hrq,)).fetchone():
        why.append(f"HRQ 문서 {hrq} 가 코퍼스에 없습니다")
    else:
        if not hrq.startswith(f"HRQ-{family}-"):
            why.append(f"HRQ 문서 {hrq} 의 부서가 공고 직군({family})과 다릅니다")
        by_level = _req_levels(conn, hrq)
        if not by_level:
            why.append(f"HRQ 문서 {hrq} 에 요건 항목({hrq}-R<n>)이 없습니다")
        else:
            if by_level.get(level, 0) < 1:
                why.append(f"공고 레벨({level})의 필수 요건이 1개 이상 있어야 합니다(HRQ {hrq})")
            for lv, n in sorted(by_level.items()):
                if n < 1 and lv != level:
                    why.append(f"HRQ 문서 {hrq} 의 레벨({lv})에 필수 요건이 없습니다")
    return why


def _validate_fields(conn: psycopg.Connection, f: dict) -> None:
    av = allowed_values(conn)
    if "career_level" in f and av["levels"] and f["career_level"] not in av["levels"]:
        raise PostingError("LEVEL_NOT_ALLOWED", f"경력 레벨은 {', '.join(av['levels'])} 중 하나여야 합니다")
    if "required_langs" in f:
        ls = list(f["required_langs"] or [])
        if not ls or (av["langs"] and not set(ls) <= set(av["langs"])):
            raise PostingError("LANGS_NOT_ALLOWED", f"필수 언어는 {', '.join(av['langs'])} 중 1개 이상이어야 합니다")
    if f.get("coding_minutes") is not None and not 10 <= int(f["coding_minutes"]) <= 300:
        raise PostingError("CODING_MINUTES_INVALID", "코딩 시간은 10~300분이어야 합니다")
    if "coding_langs" in f and f["coding_langs"] is not None:
        cl = list(f["coding_langs"])
        if not cl or (av["langs"] and not set(cl) <= set(av["langs"])):
            raise PostingError("CODING_LANGS_INVALID", f"코딩 언어는 {', '.join(av['langs'])} 중 1개 이상이어야 합니다")
    if f.get("topic") is not None and f["topic"] not in av["topics"]:
        raise PostingError("TOPIC_NOT_ALLOWED", f"제품 코드는 {', '.join(av['topics'])} 중 하나여야 합니다")
    if "job_family" in f and not conn.execute("SELECT 1 FROM job_families WHERE code=%s", (f["job_family"],)).fetchone():
        raise PostingError("JOB_FAMILY_UNKNOWN", f"직군 {f['job_family']} 가 없습니다")
    if f.get("hrq_doc") is not None and not conn.execute("SELECT 1 FROM company_docs WHERE doc_id=%s AND doc_id LIKE 'HRQ-%%'", (f["hrq_doc"],)).fetchone():
        raise PostingError("HRQ_NOT_FOUND", f"HRQ 문서 {f['hrq_doc']} 가 코퍼스에 없습니다(기존 HRQ 문서만 고를 수 있습니다)")
    if f.get("headcount") is not None and int(f["headcount"]) < 1:
        raise PostingError("HEADCOUNT_INVALID", "모집 인원은 1명 이상이어야 합니다")
    ap, ca, ef = f.get("apply_until"), f.get("close_at"), f.get("exam_from")
    if ap and ca and not ap < ca:
        raise PostingError("DATES_INVALID", "접수 마감은 전형 마감(응시 기간 끝)보다 앞서야 합니다")
    if ef and not ca:
        raise PostingError("DATES_INVALID", "응시 시작을 정하려면 전형 마감(응시 기간 끝)도 정해야 합니다")
    if ef and ca and not ef < ca:
        raise PostingError("DATES_INVALID", "응시 시작은 전형 마감(응시 기간 끝)보다 앞서야 합니다")


def create_posting(conn: psycopg.Connection, *, source: str, title: str, job_family: str, career_level: str, min_relevant_months: int,
                   required_langs: Iterable[str], hrq_doc: str, topic: str | None = None, max_relevant_months: int | None = None,
                   headcount: int | None = None, headcount_note: str | None = None, apply_until: datetime | None = None,
                   close_at: datetime | None = None, exam_from: datetime | None = None, opens_at: date | None = None, announce_on: date | None = None,
                   coding_minutes: int | None = None, coding_langs: Iterable[str] | None = None) -> str:
    """공고를 만든다(상태 draft). 공고를 만드는 유일한 함수. source = manual(관리자 화면) | doc_agent(문서 편입 에이전트). HRQ 문서는 기존 문서를 골라야 한다."""
    if source not in SOURCES:
        raise PostingError("SOURCE_INVALID", f"source는 {', '.join(SOURCES)} 중 하나여야 합니다")
    if not (title or "").strip():
        raise PostingError("TITLE_REQUIRED", "제목이 필요합니다")
    if not hrq_doc:
        raise PostingError("HRQ_REQUIRED", "공고에는 HRQ 요건 문서가 반드시 붙어야 합니다")
    fields = dict(title=title.strip(), job_family=job_family, career_level=career_level, min_relevant_months=min_relevant_months,
                  max_relevant_months=max_relevant_months, required_langs=list(required_langs), topic=topic, hrq_doc=hrq_doc, headcount=headcount,
                  headcount_note=headcount_note, apply_until=apply_until, close_at=close_at, exam_from=exam_from, opens_at=opens_at)
    for k, v in (("announce_on", announce_on), ("coding_minutes", coding_minutes), ("coding_langs", None if coding_langs is None else list(coding_langs))):
        if v is not None:                                                                       # 비우면 DB 기본값(코딩 90분·Python과 Java)
            fields[k] = v
    _validate_fields(conn, fields)
    for _ in range(3):                                                                         # 코드 충돌(동시 생성)이면 다시 뽑는다
        code = _next_code(conn, job_family)
        try:
            with conn.transaction():
                cols = ["posting_code", "status", "source", *fields]
                conn.execute(f"INSERT INTO job_postings ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})", [code, "draft", source, *fields.values()])
            return code
        except psycopg.errors.UniqueViolation:
            continue
        except psycopg.errors.Error as e:
            raise PostingError("DB_REJECTED", _db_reason(e)) from None
    raise PostingError("CODE_CONFLICT", "공고 코드를 만들지 못했습니다. 다시 시도해 주세요")


def update_posting(conn: psycopg.Connection, posting_code: str, **changes) -> None:
    """공고 고치기. 지원자가 생기면 직군·레벨·경력 개월·코딩 언어·제품 코드·HRQ 문서는 잠긴다. 마감된 공고는 고치지 않는다."""
    changes = {k: v for k, v in changes.items() if k in EDITABLE}
    row = conn.execute("SELECT status, closed_at FROM job_postings WHERE posting_code=%s", (posting_code,)).fetchone()
    if row is None:
        raise PostingError("POSTING_NOT_FOUND", f"공고 {posting_code} 가 없습니다")
    if row[0] == "closed" or row[1] is not None:
        raise PostingError("POSTING_CLOSED", "마감된 공고는 고칠 수 없습니다")
    if conn.execute("SELECT 1 FROM applications WHERE posting_code=%s LIMIT 1", (posting_code,)).fetchone():
        bad = [k for k in changes if k in LOCKED_AFTER_APPLICANTS]
        if bad:
            raise PostingError("POSTING_LOCKED", f"지원자가 있어 고칠 수 없는 항목입니다: {', '.join(bad)}")
    cur = conn.execute("SELECT job_family, career_level, apply_until, close_at, exam_from FROM job_postings WHERE posting_code=%s", (posting_code,)).fetchone()
    merged = {"job_family": cur[0], "career_level": cur[1], "apply_until": cur[2], "close_at": cur[3], "exam_from": cur[4], **changes}
    _validate_fields(conn, {k: v for k, v in merged.items() if k in changes or k in ("apply_until", "close_at", "exam_from")})
    if not changes:
        return
    try:
        with conn.transaction():
            conn.execute(f"UPDATE job_postings SET {', '.join(f'{k}=%s' for k in changes)} WHERE posting_code=%s", [*changes.values(), posting_code])
    except psycopg.errors.Error as e:
        raise PostingError("DB_REJECTED", _db_reason(e)) from None


def delete_posting(conn: psycopg.Connection, posting_code: str) -> None:
    """공고 삭제(ADM-020): 초안(draft)이고 지원 건이 없을 때만. 게시된 공고는 지우지 않고 마감만 한다."""
    row = conn.execute("SELECT status FROM job_postings WHERE posting_code=%s", (posting_code,)).fetchone()
    if row is None:
        raise PostingError("POSTING_NOT_FOUND", f"공고 {posting_code} 가 없습니다")
    if row[0] != "draft":
        raise PostingError("POSTING_NOT_DELETABLE", "게시된 공고는 삭제할 수 없습니다(마감만 할 수 있습니다)")
    if conn.execute("SELECT 1 FROM applications WHERE posting_code=%s LIMIT 1", (posting_code,)).fetchone():
        raise PostingError("POSTING_NOT_DELETABLE", "지원 건이 있는 공고는 삭제할 수 없습니다")
    try:
        with conn.transaction():
            conn.execute("DELETE FROM job_postings WHERE posting_code=%s AND status='draft'", (posting_code,))
    except psycopg.errors.Error as e:
        raise PostingError("DB_REJECTED", _db_reason(e)) from None


def publish_posting(conn: psycopg.Connection, posting_code: str) -> None:
    """draft → open. 게시 전 검사(readiness)를 모두 통과해야 한다. 하나라도 안 맞으면 PostingError(POSTING_NOT_READY, reasons=[...])."""
    row = conn.execute("SELECT status FROM job_postings WHERE posting_code=%s", (posting_code,)).fetchone()
    if row is None:
        raise PostingError("POSTING_NOT_FOUND", f"공고 {posting_code} 가 없습니다")
    if row[0] != "draft":
        raise PostingError("NOT_DRAFT", f"초안(draft) 상태의 공고만 게시할 수 있습니다(지금 {row[0]})")
    why = readiness(conn, posting_code)
    if why:
        raise PostingError("POSTING_NOT_READY", "게시 전 검사를 통과하지 못했습니다", why)
    with conn.transaction():
        conn.execute("UPDATE job_postings SET status='open' WHERE posting_code=%s AND status='draft'", (posting_code,))
