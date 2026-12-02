"""이력서 양식(v0.3, 4쪽)을 화면에서 직접 입력한 값 ↔ 적재용 정제 JSON (화면정의서 6.1 CAN-005).

- 입력 칸은 PDF에서 읽은 정제 형식(`pdf_extract.SCHEMA`)과 **같은 이름**이다. 그래서 이 모듈이 만든 JSON은 PDF 경로와 똑같이 `validate`(V1·V3~V5)·`split_store`로 간다.
- 화면이 보낸 값은 **신뢰할 수 없는 입력**이다: 알려진 칸만 남기고(나머지는 버림), 길이·행 수 상한을 걸고, 숫자·날짜를 코드로 바로잡는다. 필수 칸 검사는 여기서 하지 않고 validate 가 한다(오류 코드 표를 하나로 유지).
- 경력의 `months`·`total_text` 는 입력받지 않고 기간에서 계산한다(재직 중이면 as_of 까지).
- 값(행 수·글자 수)은 settings resume_form 한 곳.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date

from interview_app.config import Settings

SECTION_KEYS = ("educations", "awards", "careers", "certs", "trainings", "skills", "projects")
PII_KEYS = ("name", "gender", "birth_date", "phone", "email", "address", "github_url")
ROW_KEYS = {
    "educations": ("start_ym", "end_ym", "school", "major", "gpa", "gpa_scale", "status"),
    "awards": ("award_ym", "name", "issuer", "description"),
    "careers": ("company", "role", "start_ym", "end_ym", "summary_line", "duty_detail", "is_relevant"),
    "certs": ("acquired_ym", "name", "issuer"),
    "trainings": ("start_ym", "end_ym", "institution", "course", "detail"),
    "skills": ("field_raw", "skill_text_raw", "description", "is_empty"),
    "projects": ("title", "topic", "url", "start_date", "end_date", "team_size", "motivation", "env_raw", "role", "process_result", "reflection"),
}
ESSAY_KEYS = ("지원동기", "기술수행경험", "입사후포부", "성격장단점")
MONTH_FIELDS = {"start_ym", "end_ym", "award_ym", "acquired_ym"}            # YYYY-MM 입력 → YYYY-MM-01
FLOAT_FIELDS, INT_FIELDS, BOOL_FIELDS = {"gpa", "gpa_scale"}, {"team_size"}, {"is_relevant", "is_empty"}


class FormError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


def _text(v, limit: int) -> str | None:
    if v is None:
        return None
    if isinstance(v, (dict, list)):
        raise FormError("FORM_BAD_VALUE", "글 칸에 글이 아닌 값이 들어 있습니다")
    s = str(v).strip()
    if len(s) > limit:
        raise FormError("FORM_TOO_LONG", f"{limit}자를 넘는 칸이 있습니다")
    return s or None


def _num(v, kind):
    s = _text(v, 20)
    if s is None:
        return None
    try:
        return kind(s)
    except ValueError:
        raise FormError("FORM_BAD_VALUE", "숫자 칸에 숫자가 아닌 값이 있습니다") from None


def _month_day(s: str | None) -> str | None:
    """2023-02 → 2023-02-01 (이미 YYYY-MM-DD 면 그대로). 모양이 다르면 그대로 두어 validate 가 형식 오류로 돌려준다."""
    return s + "-01" if s and re.fullmatch(r"\d{4}-\d{2}", s) else s


def _row(section: str, src, limit: int) -> dict:
    if not isinstance(src, dict):
        raise FormError("FORM_BAD_VALUE", f"{section} 행이 객체가 아닙니다")
    out: dict = {}
    for k in ROW_KEYS[section]:
        v = src.get(k)
        if k in BOOL_FIELDS:
            if isinstance(v, bool):
                out[k] = v
            elif k == "is_empty":
                out[k] = False                                     # 적재 코드가 꼭 읽는 칸: 화면이 안 보내면 '기재함'
        elif k in FLOAT_FIELDS:
            out[k] = _num(v, float)
        elif k in INT_FIELDS:
            out[k] = _num(v, int)
        else:
            s = _text(v, limit)
            out[k] = _month_day(s) if k in MONTH_FIELDS else s
    if section == "educations" and out.get("gpa") is not None:        # DB가 '학점이 있으면 만점도 있고 학점 ≤ 만점'을 요구한다. 어기면 접수 단계에서 500이 나던 것
        if out.get("gpa_scale") is None:
            raise FormError("FORM_GPA_SCALE", "학점에는 만점도 함께 적어 주세요 (예: 3.72/4.5). 학점이 없으면 칸을 비워 두세요")
        if out["gpa"] > out["gpa_scale"]:
            raise FormError("FORM_GPA_SCALE", "학점이 만점보다 클 수 없습니다. 학점과 만점을 확인해 주세요 (예: 3.72/4.5)")
    return out


def _months(start: str | None, end: str | None, as_of: date) -> int | None:
    m = re.match(r"^(\d{4})-(\d{2})", start or "")
    if not m:
        return None
    e = re.match(r"^(\d{4})-(\d{2})", end or "")
    y2, m2 = (int(e.group(1)), int(e.group(2))) if e else (as_of.year, as_of.month)
    n = (y2 - int(m.group(1))) * 12 + (m2 - int(m.group(2))) + 1
    return n if n > 0 else None


def _total_text(months: int) -> str:
    y, m = divmod(months, 12)
    return f"총 {y}년" if y and not m else (f"총 {y}년 {m}개월" if y else f"총 {m}개월")


def raw_from_form(form: dict, settings: Settings, *, candidate_code: str, posting_code: str, today: date | None = None, form_version: str = "v0.3") -> dict:
    """화면 입력 → 적재용 정제 JSON(검증 전). 알려진 칸만 남긴다."""
    if not isinstance(form, dict):
        raise FormError("FORM_BAD_VALUE", "양식이 객체가 아닙니다")
    today = today or date.today()
    limit, max_rows = settings.get("resume_form.max_field_chars"), settings.get("resume_form.max_rows")
    pii_src = form.get("pii") if isinstance(form.get("pii"), dict) else {}
    pii = {k: _text(pii_src.get(k), 300) for k in PII_KEYS}
    if pii["gender"] not in (None, "남", "여"):
        raise FormError("FORM_BAD_VALUE", "성별은 남·여 중에서 고르세요")
    raw: dict = {"headline": _text(form.get("headline"), 300), "pii": pii}
    hp = form.get("headline_parts")                                   # 머리말 칸 구분(지원 직무·소개 첫 줄·둘째 줄). 합친 headline 만으로는 나중에 다시 나눌 수 없다
    if isinstance(hp, dict):
        raw["headline_parts"] = {k: _text(hp.get(k), 300) or "" for k in ("job", "l1", "l2")}
    for sec in SECTION_KEYS:
        rows = form.get(sec) or []
        if not isinstance(rows, list):
            raise FormError("FORM_BAD_VALUE", f"{sec}가 목록이 아닙니다")
        if len(rows) > max_rows:
            raise FormError("FORM_TOO_MANY_ROWS", f"{sec}는 {max_rows}행까지 입력할 수 있습니다")
        raw[sec] = [_row(sec, r, limit) for r in rows]
    for c in raw["careers"]:
        c["months"] = _months(c["start_ym"], c["end_ym"], today)
        c["total_text"] = _total_text(c["months"]) if c["months"] else None
    es = form.get("essays") if isinstance(form.get("essays"), dict) else {}
    raw["essays"] = {k: _text(es.get(k), limit) or "" for k in ESSAY_KEYS}
    body = json.dumps(raw, ensure_ascii=False, sort_keys=True)
    raw.update({"candidate_code": candidate_code, "posting_code": posting_code, "as_of": today.isoformat(), "form_version": form_version,
                "file_name": "form-entry", "file_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(), "warnings": []})
    return raw


def form_from_raw(extracted: dict | None, pii: dict | None) -> dict:
    """저장된 지원서(resumes.extracted + candidate_pii) 또는 PDF에서 읽은 정제 JSON → 화면 입력 모양. 날짜는 YYYY-MM-DD 그대로 두고 화면이 월 단위로 자른다."""
    e = extracted or {}
    form: dict = {"headline": e.get("headline"), "pii": {k: (pii or e.get("pii") or {}).get(k) for k in PII_KEYS}}
    if isinstance(e.get("headline_parts"), dict):
        form["headline_parts"] = e["headline_parts"]
    for sec in SECTION_KEYS:
        form[sec] = [{k: r.get(k) for k in ROW_KEYS[sec]} for r in (e.get(sec) or []) if isinstance(r, dict)]
    form["essays"] = {k: (e.get("essays") or {}).get(k) or "" for k in ESSAY_KEYS}
    return form
