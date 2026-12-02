"""입력 검증 V1·V3~V5와 오류 코드 (이력서 TRD v0.3 3·4절). 화면·API·적재가 이 함수 하나를 함께 쓴다.

- 문자열은 모두 NFC 정규화한 뒤 판정한다(한글 자모 분리 입력이 글자 수를 부풀리지 않게).
- 오류는 모아서 한 번에 돌려준다. 응답 모양: {"field", "code", "level", "meta"} (4절).
- level: reject(제출 차단) · warn(제출 허용, 플래그) · hold(보류: 미등록 기술 목록에 올리고 안내 없음).
- 필수·선택 목록, 장문 상한, V3 임계값 대부분은 아직 미결(20절 11절 → OPEN-E1). 여기서는
  '적재가 실제로 필요로 하는 칸'만 필수로 두고, 임계값이 정해진 V3 규칙(같은 문자 연속)만 구현한다.
- DB 조회(공고 접수 중·표준 기술 목록)는 호출하는 쪽이 함수로 넘긴다. 이 파일은 DB를 모른다.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable

from interview_app.config import Settings

REJECT, WARN, HOLD = "reject", "warn", "hold"

# 적재(load_one)가 직접 읽는 칸. 이 밖의 필수·선택 구분은 계정주가 정할 때까지 두지 않는다(OPEN-E1).
REQUIRED_TOP = ("candidate_code", "posting_code", "as_of", "form_version")
REQUIRED_PII = ("name",)
REQUIRED_ITEM = {"educations": ("school", "start_ym", "end_ym"),
                 "careers": ("company", "start_ym", "months"),
                 "projects": ("title",),
                 "skills": ("field_raw", "skill_text_raw"),
                 "certs": ("name", "acquired_ym"),
                 "awards": ("name", "award_ym"),
                 "trainings": ("course", "start_ym", "end_ym")}
SECTIONS = {"educations": "학력", "awards": "수상경력", "careers": "경력", "certs": "자격증", "trainings": "교육·활동",
            "skills": "보유기술", "projects": "프로젝트", "essays": "자기소개서"}      # 영역 → 담당자 화면에 보일 이름
LONG_TEXT = {"careers": ("duty_detail", "summary_line"), "projects": ("motivation", "role", "process_result", "reflection"),
             "skills": ("description",), "awards": ("description",), "trainings": ("detail",)}
PERIODS = {"educations": ("start_ym", "end_ym"), "careers": ("start_ym", "end_ym"),
           "projects": ("start_date", "end_date"), "trainings": ("start_ym", "end_ym")}
START_FIELDS = {"educations": "start_ym", "careers": "start_ym", "projects": "start_date", "trainings": "start_ym"}
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE = re.compile(r"^\+?[\d\-\s()]+$")


@dataclass
class Issue:
    field: str
    code: str
    level: str
    meta: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"field": self.field, "code": self.code, "level": self.level, "meta": self.meta}


@dataclass
class Checked:
    data: dict
    issues: list[Issue]

    @property
    def blocked(self) -> bool:
        return any(i.level == REJECT for i in self.issues)


def nfc(x: Any) -> Any:
    if isinstance(x, str):
        return unicodedata.normalize("NFC", x)
    if isinstance(x, list):
        return [nfc(v) for v in x]
    if isinstance(x, dict):
        return {nfc(k): nfc(v) for k, v in x.items()}
    return x


def parse_date(v: Any) -> date | None:
    if isinstance(v, date):
        return v
    if not isinstance(v, str):
        return None
    m = re.match(r"^(\d{4})-(\d{2})(?:-(\d{2}))?$", v.strip())
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3) or 1))
    except ValueError:
        return None


def _blank(v: Any) -> bool:
    """빈 값: None · 공백뿐인 글 · 0 · 빈 목록/객체. (참·거짓 값은 내용이 아니라 표시 칸이라 세지 않는다)"""
    return v is None or (isinstance(v, str) and not v.strip()) or (not isinstance(v, bool) and not v) or (isinstance(v, (list, dict)) and not v)


def empty_sections(d: dict) -> list[str]:
    """'기재 없음'인 영역: 행이 0개이거나 모든 행이 빈 값이다. 자기소개서는 네 항목이 모두 비었을 때. 입력 순서가 아니라 SECTIONS 순서로 돌려준다."""
    out = []
    for k in SECTIONS:
        if k == "essays":
            if all(_blank(v) for v in (d.get("essays") or {}).values()):
                out.append(k)
        elif all(all(_blank(v) for c, v in (r or {}).items() if not isinstance(v, bool)) for r in (d.get(k) or [])):
            out.append(k)
    return out


def validate(raw: dict, settings: Settings, *, today: date | None = None,
             posting_is_open: Callable[[str], bool] | None = None,
             skill_is_registered: Callable[[str], bool] | None = None) -> Checked:
    d = nfc(raw)
    for k in SECTIONS:                                                # 모든 칸이 빈 행은 없는 행으로 본다: 필수 칸 검사(V1)로 막지 않고, 저장도 하지 않는다(영역은 아래에서 '기재 없음'으로 표시).
        if k != "essays" and isinstance(d.get(k), list):             # '기재사항 없음' 기술 행(is_empty)은 그대로 둔다
            d[k] = [r for r in d[k] if not (isinstance(r, dict) and not r.get("is_empty") and all(_blank(v) for v in r.values() if not isinstance(v, bool)))]
    issues: list[Issue] = []
    placeholders = {p.casefold() for p in settings.get("screening.input.placeholders")}
    run_len = settings.get("screening.input.repeat_char_run")
    today = today or date.today()

    def required(path: str, value: Any) -> None:                     # V1
        if value is None or (isinstance(value, str) and not value.strip()):
            issues.append(Issue(path, "FIELD_REQUIRED", REJECT))
        elif isinstance(value, str) and value.strip().casefold() in placeholders:
            issues.append(Issue(path, "FIELD_PLACEHOLDER", REJECT))

    for k in REQUIRED_TOP:
        required(k, d.get(k))
    pii = d.get("pii") or {}
    for k in REQUIRED_PII:
        required(f"pii.{k}", pii.get(k))
    for coll, keys in REQUIRED_ITEM.items():
        for i, item in enumerate(d.get(coll) or []):
            for k in keys:
                if coll == "skills" and k == "skill_text_raw" and item.get("is_empty"):
                    continue                                          # '기재사항 없음' 행은 기술내역이 비어도 된다
                required(f"{coll}[{i}].{k}", item.get(k))

    for coll, keys in LONG_TEXT.items():                              # V3: 경고만, 제출은 막지 않음
        for i, item in enumerate(d.get(coll) or []):
            for k in keys:
                if re.search(rf"(.)\1{{{run_len - 1},}}", item.get(k) or ""):
                    issues.append(Issue(f"{coll}[{i}].{k}", "TEXT_LOW_QUALITY", WARN, {"rule": "repeat_char"}))
    for k, v in (d.get("essays") or {}).items():
        if re.search(rf"(.)\1{{{run_len - 1},}}", v or ""):
            issues.append(Issue(f"essays.{k}", "TEXT_LOW_QUALITY", WARN, {"rule": "repeat_char"}))

    empty = empty_sections(d)                                         # 기재 없음(계정주 11-13): 막지 않고 표시만 한다. 판단은 담당관(하드 필터 비고 D31과 같은 방식)
    for k in empty:
        issues.append(Issue(k, "SECTION_EMPTY", WARN, {"area": SECTIONS[k]}))
    d["warnings"] = [w for w in (d.get("warnings") or []) if not str(w).startswith("SECTION_EMPTY:")] + [f"SECTION_EMPTY:{SECTIONS[k]}" for k in empty]

    email = pii.get("email")                                          # V4
    if email and not EMAIL.match(email):
        issues.append(Issue("pii.email", "FORMAT_INVALID", REJECT))
    phone = pii.get("phone")
    if phone and not PHONE.match(phone):
        issues.append(Issue("pii.phone", "FORMAT_INVALID", REJECT))
    if posting_is_open and d.get("posting_code") and not posting_is_open(d["posting_code"]):
        issues.append(Issue("posting_code", "POSTING_CLOSED", REJECT))
    if skill_is_registered:
        for i, s in enumerate(d.get("skills") or []):
            if s.get("is_empty") or not s.get("skill_text_raw"):
                continue
            for tok in dict.fromkeys(t.strip() for t in re.split(r"[,/]", s["skill_text_raw"]) if t.strip()):
                if not skill_is_registered(tok):
                    issues.append(Issue(f"skills[{i}].skill_text_raw", "SKILL_UNREGISTERED", HOLD, {"token": tok}))

    for coll, (a, b) in PERIODS.items():                              # V5
        for i, item in enumerate(d.get(coll) or []):
            s, e = parse_date(item.get(a)), parse_date(item.get(b))
            if s and e and e < s:
                issues.append(Issue(f"{coll}[{i}].{b}", "PERIOD_REVERSED", REJECT))
            if s and s > today and coll in START_FIELDS and START_FIELDS[coll] == a:
                issues.append(Issue(f"{coll}[{i}].{a}", "DATE_IN_FUTURE", REJECT))
    return Checked(d, issues)
