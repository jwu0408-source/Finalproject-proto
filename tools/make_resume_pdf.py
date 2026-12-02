"""이력서 양식 JSON(db_lab/fixtures 와 같은 모양) → 우리 이력서 양식 PDF (4쪽). 가상 이력서 시험용.
  python tools/make_resume_pdf.py 입력.json 출력.pdf
PDF는 Chromium(playwright)으로 만든다. 글자 층이 있어 서버의 PDF 읽기(/api/resume/extract)가 그대로 읽는다.
머리말 3줄(지원 직무·소개 첫 줄·둘째 줄)은 PDF 첫 쪽 맨 위에 '이력서' 제목 다음 줄부터 놓는다(s0/pdf_extract.header_lines 가 읽는 자리).
"""
from __future__ import annotations

import html
import json
import sys
from datetime import date
from pathlib import Path

e = lambda v: html.escape("" if v is None else str(v))
ym = lambda v: (str(v)[:7].replace("-", ".") if v else "")
ymd = lambda v: (str(v)[:10].replace("-", ".") if v else "")


def age_of(birth: str, today: date) -> int:
    y, m, d = (int(x) for x in str(birth)[:10].split("-"))
    return today.year - y - ((today.month, today.day) < (m, d))


def period(a, b) -> str:
    return f"{ym(a)} - {ym(b)}" if b else f"{ym(a)} -"


CSS = """
@page{size:A4;margin:16mm 14mm 16mm 14mm}*{box-sizing:border-box}body{font-family:"Malgun Gothic","Noto Sans KR",sans-serif;font-size:10.5pt;color:#111;line-height:1.5;word-break:keep-all;overflow-wrap:anywhere}
h1{font-size:22pt;margin:0 0 6px}.hl div{font-size:11.5pt;font-weight:600}.top{display:flex;justify-content:space-between;gap:16px;margin-bottom:10px}
.photo{width:30mm;height:38mm;border:1px solid #999;display:flex;flex-direction:column;align-items:center;justify-content:center;color:#666;font-size:9pt}
h2{font-size:12.5pt;margin:14px 0 4px;border-bottom:2px solid #333;padding-bottom:2px}table{width:100%;border-collapse:collapse;margin:0 0 4px}th,td{border:1px solid #bbb;padding:4px 6px;vertical-align:top;text-align:left;font-size:10pt}
th{background:#f1f1f1;font-weight:600;width:24mm}.pb{break-before:page}.wide td{white-space:pre-wrap}
"""


def build_html(d: dict, today: date) -> str:
    pii = d.get("pii") or {}
    lines = (d.get("headline_lines") or [])
    if not lines:                                                     # 한 줄 소개만 있으면 한 줄로
        lines = [d.get("headline") or ""]
    age = f" (만 {age_of(pii['birth_date'], today)}세)" if pii.get("birth_date") else ""
    bd = pii.get("birth_date") or ""
    bd_k = f"{bd[:4]}년 {bd[5:7]}월 {bd[8:10]}일" if bd else ""
    p = []
    p.append(f'<h1>이력서</h1><div class="top"><div class="hl">{"".join(f"<div>{e(x)}</div>" for x in lines)}</div><div class="photo"><div>사진</div><div>가상 인물</div><div>(생략)</div></div></div>')
    p.append(f'<h2>인적사항</h2><table><tr><th>성명</th><td>{e(pii.get("name"))} / {e(pii.get("gender"))}</td></tr><tr><th>생년월일</th><td>{e(bd_k)}{e(age)}</td></tr>'
             f'<tr><th>휴대전화 / E-mail</th><td>{e(pii.get("phone"))} / {e(pii.get("email"))}</td></tr><tr><th>Github</th><td>{e(pii.get("github_url") or "")}</td></tr><tr><th>주소</th><td>{e(pii.get("address") or "")}</td></tr></table>')
    edu = "".join(f'<tr><td style="width:34mm">{e(period(r.get("start_ym"), r.get("end_ym")))}</td><td>{e(" / ".join(str(x) for x in [r.get("school"), r.get("major"), (f"{r['gpa']}·{r['gpa_scale']}" if r.get("gpa") else "")] if x))}</td><td style="width:18mm">{e(r.get("status"))}</td></tr>' for r in d.get("educations") or [])
    p.append(f"<h2>학력사항</h2><table>{edu}</table>")
    aw = "".join(f'<tr><td style="width:22mm">{e(ym(r.get("award_ym")))}</td><td>{e(r.get("name"))}</td><td>{e(r.get("issuer"))}</td><td>{e(r.get("description"))}</td></tr>' for r in d.get("awards") or [])
    p.append(f'<h2>수상경력</h2><table><tr><th>수상일</th><th>수상명</th><th>수여기관</th><th>수상 내용</th></tr>{aw}</table>')
    car = "".join(f'<tr><td style="width:34mm">{e(period(r.get("start_ym"), r.get("end_ym")))}</td><td>{e(" / ".join(str(x) for x in [r.get("company"), r.get("role"), r.get("total_text")] if x))}</td></tr><tr><td colspan="2">{e(r.get("summary_line"))}</td></tr>' for r in d.get("careers") or [])
    p.append(f"<h2>경력사항</h2><table>{car}</table>")
    ce = "".join(f'<tr><td style="width:22mm">{e(ym(r.get("acquired_ym")))}</td><td>{e(r.get("name"))}</td><td>{e(r.get("issuer"))}</td></tr>' for r in d.get("certs") or [])
    p.append(f'<h2>보유자격증</h2><table><tr><th>취득일</th><th>자격증명</th><th>발급기관</th></tr>{ce}</table>')
    tr = "".join(f'<tr><th>교육기간 / 기관</th><td>{e(period(r.get("start_ym"), r.get("end_ym")))} / {e(r.get("institution"))}</td></tr><tr><th>교육과정</th><td>{e(r.get("course"))}</td></tr><tr><td colspan="2">{e(r.get("detail"))}</td></tr>' for r in d.get("trainings") or [])
    p.append(f'<div class="pb"></div><h2>교육사항 &amp; 활동사항</h2><table class="wide">{tr}</table>')
    cd = "".join(f'<tr><th>회사명 / 근무기간</th><td>{e(r.get("company"))} / {e(period(r.get("start_ym"), r.get("end_ym")))} / {e(r.get("total_text"))}</td></tr><tr><th>수행 직무</th><td>{e(r.get("duty_detail"))}</td></tr>' for r in d.get("careers") or [])
    sk = "".join(f'<tr><td>{e(r.get("field_raw"))}</td><td>{e(r.get("skill_text_raw"))}</td><td>{e(r.get("description"))}</td></tr>' for r in d.get("skills") or [])
    p.append(f'<h2>경력직무 상세 · 보유기술</h2><h3 style="font-size:11pt;margin:6px 0 2px">경력직무 상세</h3><table class="wide">{cd}</table><h3 style="font-size:11pt;margin:8px 0 2px">보유기술</h3><table><tr><th>분야</th><th>기술내역</th><th>설명</th></tr>{sk}</table>')
    pr = "".join(f'<tr><th>프로젝트주제 / 명</th><td>{e(r.get("topic"))} / {e(r.get("title"))}</td></tr><tr><th>프로젝트주소</th><td>{e(r.get("url"))}</td></tr><tr><th>수행기간 / 인원</th><td>{e(ymd(r.get("start_date")))} - {e(ymd(r.get("end_date")))} / {e(r.get("team_size"))}명</td></tr>'
                 f'<tr><th>동기 / 목표</th><td>{e(r.get("motivation"))}</td></tr><tr><th>개발환경</th><td>{e(r.get("env_raw"))}</td></tr><tr><th>담당역할</th><td>{e(r.get("role"))}</td></tr><tr><th>작업과정 및 성과</th><td>{e(r.get("process_result"))}</td></tr><tr><th>느낀점 / 성장점</th><td>{e(r.get("reflection"))}</td></tr>' for r in d.get("projects") or [])
    p.append(f'<div class="pb"></div><h2>프로젝트 소개서</h2><table class="wide">{pr}</table>')
    es = d.get("essays") or {}
    ess = "".join(f'<tr><th>{e(k)}</th></tr><tr><td>{e(es.get(k))}</td></tr>' for k in ("지원동기", "기술수행경험", "입사후포부", "성격장단점"))
    p.append(f'<div class="pb"></div><h2>자기소개서</h2><table class="wide">{ess}</table>')
    return f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><style>{CSS}</style></head><body>{"".join(p)}</body></html>'


def make_pdf(src: Path, dst: Path, today: date | None = None) -> None:
    from playwright.sync_api import sync_playwright
    d = json.loads(Path(src).read_text(encoding="utf-8"))
    html_doc = build_html(d, today or date.today())
    footer = '<div style="font-size:8px;width:100%;text-align:center;color:#777">가상 지원자 / 로컬 시연·테스트용 / 개인정보는 모두 예시 &nbsp; <span class="pageNumber"></span></div>'
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.set_content(html_doc)
        pg.pdf(path=str(dst), format="A4", print_background=True, display_header_footer=True, header_template="<div></div>", footer_template=footer,
               margin={"top": "16mm", "bottom": "18mm", "left": "14mm", "right": "14mm"})
        b.close()


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("사용법: python tools/make_resume_pdf.py 입력.json 출력.pdf")
    make_pdf(Path(sys.argv[1]), Path(sys.argv[2]))
    print("저장:", sys.argv[2])
