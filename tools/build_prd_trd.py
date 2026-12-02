r"""TRD(기능) · TRD(비기능) 최신판 생성 (기준일 2026-11-20, DB migration 0040). PRD 는 --with-prd 를 줄 때만 다시 만든다(PRD 는 11-17판 그대로).
  C:\big21\interview\.venv-app\Scripts\python.exe -X utf8 C:\big21\interview\tools\build_prd_trd.py
수치(표·뷰·정책 값·등급 기준)는 개발 DB에서 읽고, 설정값은 config/settings.yaml 에서 읽는다. DB는 읽기만 한다.
출력: C:\big21\interview\ 아래 TRD PDF 2개 + 같은 이름의 HTML 원본 2개(PRD는 --with-prd). PDF 변환은 Edge headless(설치 없음).
"""
import subprocess
from html import escape as e
from pathlib import Path

import psycopg
import yaml

ROOT = Path(r"C:\big21\interview")
STAMP = "2026-11-20"
con = psycopg.connect("postgresql://postgres:1234@127.0.0.1:5432/postgres")
q = lambda sql: con.execute(sql).fetchone()[0]                                    # noqa: E731
VER = q("SELECT version_num FROM alembic_version")
N_TAB = q("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind IN ('r','p')")
N_VIEW = q("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind='v'")
N_TRIG = q("SELECT count(*) FROM pg_trigger g JOIN pg_class c ON c.oid=g.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND NOT g.tgisinternal")
POL = dict(zip([d.name for d in con.execute("SELECT * FROM hiring_policy").description], con.execute("SELECT * FROM hiring_policy").fetchone()))
GATES = con.execute("SELECT grade, min_q3 FROM gate_coding_by_grade ORDER BY grade").fetchall()
S = yaml.safe_load(open(ROOT / "config" / "settings.yaml", encoding="utf-8"))
IV, EX, STT = S["interview"], S["exam"], S["stt"]
CA, IA, AA = S["coding"]["agent"], S["interview"]["agent"], S["affect"]["agent"]        # S1·S2·affect 에이전트 설정
BASE = f"기준일 {STAMP} · DB migration {VER} · tests/ 535개 통과(11-19)·db_lab 74개 통과(11-18) · 코드 C:\\big21\\interview"

CSS = """@page{size:A4;margin:14mm 13mm 16mm}*{box-sizing:border-box}body{font-family:'Malgun Gothic',sans-serif;font-size:10.5px;line-height:1.55;color:#1b1b2f;margin:0}
h1{font-size:22px;margin:0 0 2px}.sub{color:#6b6e85;margin-bottom:10px;font-size:10px}h2{font-size:15px;margin:20px 0 7px;padding:3px 0 4px;border-bottom:2px solid #3b3f8f;color:#262a4d;break-after:avoid}
h3{font-size:11.5px;margin:12px 0 4px;color:#3b3f8f;break-after:avoid}p{margin:5px 0}p.mute{color:#5d6075;font-size:10px}ul{margin:4px 0 6px;padding-left:17px}li{margin:2px 0}
table{width:100%;border-collapse:collapse;margin:6px 0 8px;table-layout:fixed;break-inside:auto}tr{break-inside:avoid}th{background:#eceefa;text-align:left;font-weight:700;color:#262a4d}
th,td{border:1px solid #c6c9df;padding:3.5px 6px;vertical-align:top;word-break:keep-all;overflow-wrap:anywhere}code{font-family:Consolas,'Malgun Gothic',monospace;font-size:9.4px;background:#f1f2fa;padding:0 3px;border-radius:3px}
pre{font-family:Consolas,'Malgun Gothic',monospace;font-size:9.4px;background:#f6f6fb;border:1px solid #dcdcee;border-radius:5px;padding:7px 9px;white-space:pre-wrap}
.note{background:#f3f0ff;border:1px solid #cfc8f5;border-radius:6px;padding:7px 11px;margin:8px 0 4px;font-size:10px}.warn{background:#fff6e5;border:1px solid #f0d49a;border-radius:6px;padding:7px 11px;margin:8px 0 4px;font-size:10px}
.ok{color:#17753d;font-weight:700}.mid{color:#9a6200;font-weight:700}.no{color:#b3261e;font-weight:700}"""

c = lambda s: f"<code>{e(s)}</code>"                                               # noqa: E731
OK, MID, NO = "<span class='ok'>✅ 구현</span>", "<span class='mid'>🔶 일부</span>", "<span class='no'>⛔ 하지 않음</span>"


class Doc:
    def __init__(self, title, sub):
        self.title, self.H = title, []
        self.add(f"<h1>{e(title)}</h1><div class='sub'>{sub}</div>")

    def add(self, h): self.H.append(h)
    def sec(self, t): self.add(f"<h2>{e(t)}</h2>")
    def sub3(self, t): self.add(f"<h3>{e(t)}</h3>")
    def p(self, t, cls=""): self.add(f"<p class='{cls}'>{t}</p>")
    def ul(self, items): self.add("<ul>" + "".join(f"<li>{t}</li>" for t in items) + "</ul>")
    def note(self, t, cls="note"): self.add(f"<div class='{cls}'>{t}</div>")

    def tbl(self, head, rows, widths=None):
        cg = "<colgroup>" + "".join(f"<col style='width:{w}'>" for w in widths) + "</colgroup>" if widths else ""
        self.add("<table>" + cg + "<tr>" + "".join(f"<th>{t}</th>" for t in head) + "</tr>" + "".join("<tr>" + "".join(f"<td>{x}</td>" for x in r) + "</tr>" for r in rows) + "</table>")

    def build(self, name):
        html = f"<!doctype html><html lang='ko'><head><meta charset='utf-8'><title>{e(self.title)}</title><style>{CSS}</style></head><body>" + "".join(self.H) + "</body></html>"
        h = ROOT / f"{name}.html"
        h.write_text(html, encoding="utf-8")
        pdf = ROOT / f"{name}.pdf"
        subprocess.run([r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "--headless", "--disable-gpu", "--no-pdf-header-footer", f"--print-to-pdf={pdf}", h.as_uri()],
                       check=True, capture_output=True, timeout=240)
        print(pdf.name, pdf.stat().st_size)


# ════════════════════════════════════════════════════════════════════ PRD
def prd():
    d = Doc("PRD — 정돌 테크 AI 채용 면접 시스템", f"제품 요구사항 · {BASE}")
    d.note("<b>이 문서는 무엇인가</b> — 지원자와 채용 담당관이 이 시스템으로 무엇을 할 수 있어야 하는지(무엇을·왜)를 적은 제품 요구사항입니다. 어떻게 만들고 얼마나 빨라야 하는지는 "
           "「TRD 기능 요구사항」「TRD 비기능 요구사항」「DB TRD·ERD」에 있습니다. 회사 이름은 정돌 테크(가상 회사)입니다. 기준은 계정주 지시(필수요청사항·설계사항·화면 기능 사항), "
           "화면정의서 6.1, 확정 TRD(면접 시스템·이력서·코딩·RAG·S3)와 AGENTIFY(S1·S2 에이전트판)입니다.")

    d.sec("1. 배경과 목표")
    d.p("채용 담당관이 지원서 읽기, 코딩 평가, 면접, 종합 판단을 사람 손으로 반복하면 시간이 들고 기준이 흔들립니다. 이 시스템은 <b>1차 서류 → 코딩 테스트 → AI 화상 면접 → 종합 평가</b>를 "
        "자동으로 진행하고 모든 질문·답변·근거를 DB에 남깁니다. <b>합격 여부를 정하는 것은 사람</b>(담당관)이고, AI는 참고 의견과 글을 씁니다.")
    d.tbl(["목표", "의미", "확인 방법"], [
        ["G1 한 줄로 이어지는 채용", "지원 → 1차 → 코딩 → 면접 → 보고서 → 최종 선발이 한 시스템에서 끊김 없이 이어진다", "지원자 한 명을 끝까지 돌리는 시험(live_flow)·전체 시험 506개"],
        ["G2 사람이 결정한다", "사람이 멈추는 곳은 두 곳(1차 서류 결정, 최종 합격 결정)뿐. AI 결론은 참고이고 자동 합격·불합격이 없다", "상태 전이는 DB 트리거가 강제, 시험으로 확인"],
        ["G3 근거가 남는다", "질문·답변·평가·근거 문서·결정자를 모두 RDB에 남긴다. 담당관은 근거를 보고 판단한다", "관리자 화면에서 문항별 근거·인용 확인"],
        ["G4 지원자 정보를 지킨다", "기밀 문서가 든 질문은 온프레미스에서만 처리, 영상·녹음은 저장하지 않음, 점수는 지원자에게 비공개", "누출 시험·라우터 시험, 화면정의서 1쪽 규칙"],
        ["G5 공정하다", "같은 문제 난이도·같은 기준표를 모든 지원자에게 적용, 감정·표정 값은 점수와 순위에 쓰지 않는다", "점수 입력에 감정 값이 없음을 시험(S3 judge input_hash)"],
    ], ["24%", "50%", "26%"])

    d.sec("2. 사용자")
    d.tbl(["사용자", "하는 일", "쓰는 곳"], [
        ["지원자", "계정을 만들고(이메일·구글), 공고를 고르고, 이력서 PDF를 올려 양식을 고쳐 제출한다. 1차 합격 뒤 메일 링크로 코딩 테스트와 AI 화상 면접을 한 번에 본다", "채용 사이트(8765), 연습 사이트(8767)"],
        ["채용 담당관", "공고를 만들고, 1차 서류와 최종 합격을 결정하고, 응시 안내·불합격·보류 안내 메일을 보내고, 코딩·면접 결과와 근거를 확인한다", "관리자 사이트(8766)"],
        ["계정주(운영 책임)", "기준값·모델·보관 기한·법무 확인을 결정한다. 담당관 계정을 만든다", "설정 파일·DB·명령 도구"],
    ], ["16%", "58%", "26%"])

    d.sec("3. 범위")
    d.tbl(["포함", "제외 (결정)"], [[
        "회원가입·로그인(이메일·구글), 공고 4상태 홈, 지원서(PDF 읽기 → 양식 확인·수정·임시 저장), 지원 현황·알림, 1차 서류 평가와 담당관 결정, 응시 링크 메일, "
        "코딩 3문항(예제 실행·자동 저장·코드 설명), AI 화상 면접 10문항(음성·영상 WebRTC, 음성 인식·확인, 면접관 음성), 표정 참고 수치(동의 시), 종합 평가 보고서, 공고별 순위·예비 합격자, 최종 합격 결정, "
        "관리자 공고 작성·게시·연장, 문제 은행, 문의, 연습 사이트",
        "얼굴 대조(본인 확인) — 구현하지 않음(계정주 11-14) · 네이버·카카오 가입 · 다른 목소리 의심(목소리 분석) · 화이트보드 테스트 · 합격 통보 자동 발송 · 응시 감독(탭 이탈·시선) · "
        "합격 취소(E-12) · 부서 확인 워크플로(E-03) · 탈퇴 뒤 재가입 제한 · 나이·성별·인종 추정"]], ["58%", "42%"])

    d.sec("4. 사용자 여정")
    d.tbl(["단계", "지원자가 하는 것", "담당관이 하는 것", "시스템이 하는 것", "지원 건 상태"], [
        ["① 지원", "공고 선택 → PDF 올리기 → 양식 확인·수정 → 국외 전송 동의 → 제출 (임시 저장 가능)", "공고 작성·게시", "PDF를 온프레미스로 읽어 양식을 채운다. 입력 검증, 이력서 적재", "submitted"],
        ["② 1차 서류", "알림·지원 현황 확인", "AI 의견·요건별 근거·이력서 인용을 보고 합격/불합격/보류 결정(사유 필수)", "접수 마감 뒤 일괄 평가(S0). 하드 필터는 비고만", "screen_passed · screen_rejected · (보류는 submitted)"],
        ["③ 응시 안내", "메일의 1회용 링크 받기", "합격 확정 직후 ‘응시 안내 보내기’(또는 지원자 현황에서)", "링크 발급(해시만 저장)·메일 기록", "coding_waiting → invite_sent"],
        ["④ 코딩", "안내 → 1·2·3번 풀기(예제 실행, 코드 설명 입력) → 결과", "코딩 결과·코드 리뷰·검색 근거 확인", "1·2번 채점 → 3번 등급·출제(S1)", "coding"],
        ["⑤ 화상 면접", "장치 점검·동의 → 면접 안내 → 10문항 → 완료", "AI 면접 결과·문항별 근거·표정 참고 확인", "질문 생성·검증·평가(S2), 끝 일괄(표정 분석)", "interview"],
        ["⑥ 종합·선발", "발표 대기(점수 비공개)", "공고 마감 → 종합 평가 → 순위·예비 합격자 → 최종 합격/불합격 결정", "보고서(S3), 순위(공고 단위)", "report_ready → final_pass · final_fail"],
    ], ["9%", "27%", "25%", "27%", "12%"])
    d.p("그 밖의 상태: 응시 기한이 지나면 <code>no_show</code>, 철회는 <code>withdrawn</code>, 1차 평가가 끝내 실패하면 <code>screen_failed</code>. 보류는 "
        f"{POL['hold_days']}일 안에 결정하지 않으면 자동 불합격입니다(정책 값).", "mute")

    d.sec("5. 제품 요구사항")
    d.p("우선순위 M = 반드시, S = 가능하면. 상세 기술 요구사항과 검증 시험은 「TRD 기능 요구사항」의 같은 번호 영역에 있습니다.", "mute")
    rows = [
        ["PRD-01", "M", "지원자는 이메일 또는 구글 계정으로 가입·로그인하고 내 정보를 고치고 탈퇴할 수 있다(진행 중 지원이 있으면 탈퇴 거절)", "계정"],
        ["PRD-02", "M", "공고는 접수 중·접수 예정·서류 심사 중·지난 공고 4상태로 보이고, 예정 공고에는 지원 버튼이 없다", "홈"],
        ["PRD-03", "M", "지원자는 이력서 PDF를 올리면 항목이 양식에 자동으로 채워지고, 직접 고쳐 제출할 수 있다. 작성 중 내용은 임시 저장되고, 접수 마감 전·1차 평가 전에는 수정할 수 있다", "지원"],
        ["PRD-04", "M", "지원 직무는 필수, 소개 첫 줄은 선택이다. 국외 전송 동의는 필수이며 거부하면 지원·응시할 수 없다", "지원"],
        ["PRD-05", "M", "지원자는 알림과 지원 현황에서 진행 상태와 다음 할 일을 본다. 점수·AI 판단·코딩 등급은 절대 보이지 않는다", "현황"],
        ["PRD-06", "M", "접수 마감 뒤 AI가 1차 서류를 요건별로 평가하고, 담당관이 합격/불합격/보류를 사유와 함께 결정한다. AI 결론은 참고이며 자동 합격·탈락이 없다", "1차"],
        ["PRD-07", "M", "담당관은 1차 합격을 확정한 직후 응시 안내(1회용 링크 메일)를 바로 보낼 수 있다. 자동 발송은 하지 않는다", "1차·안내"],
        ["PRD-08", "M", "응시 링크는 공고의 응시 기간 안에서만 유효하고 한 번만 쓴다. 화상 면접 중 창을 닫으면 같은 링크로 한 번만 다시 들어와 이어 간다", "응시"],
        ["PRD-09", "M", "코딩 테스트는 3문항(기본 90분, 공고별 10~300분·Python/Java)이다. 예제 실행·자동 저장·제출 반복(마지막 제출 반영)·코드 설명 입력이 된다. 3번 문제는 1·2번 결과로 난이도가 정해진다", "코딩"],
        ["PRD-10", "M", "AI 화상 면접은 10문항이다. 1·2번은 인성(이력서 경험 확인·인재상), 3번부터는 코딩 약점과 회사 문서를 바탕으로 한 기술 질문과 꼬리 질문이다. 음성으로 답하고, 인식된 글을 확인·수정해 확정한다", "면접"],
        ["PRD-11", "M", "마이크만 고장 난 경우 글로 답하기로 진행할 수 있다(승인 없음, 담당관 화면에 표시, 점수에는 영향 없음)", "면접"],
        ["PRD-12", "S", "면접관 질문은 음성으로 읽어 주고(서버 합성 음성, 실패 시 브라우저 음성), 다시 듣기·소리 끄기·글자 크기를 바꿀 수 있다", "면접"],
        ["PRD-13", "S", "동의한 지원자에 한해 표정 참고 수치(5개 지표)를 만든다. 점수·순위·AI 결론에 쓰지 않고 담당관에게 참고로만 보인다", "표정"],
        ["PRD-14", "M", "면접이 끝나면 종합 평가 보고서가 만들어진다. 종합 점수는 없고 코딩 3번 환산 점수와 화상 기술 점수를 따로 본다", "S3"],
        ["PRD-15", "M", "공고가 마감되면 지원자 순위와 예비 합격자가 나오고, 담당관이 최종 합격/불합격/보류를 결정한다", "최종"],
        ["PRD-16", "M", "담당관은 공고를 만들고 게시하고 마감을 연장한다. 지원자가 생기면 코딩 설정은 잠긴다. 초안·지원자 없는 공고만 삭제한다", "공고"],
        ["PRD-17", "M", "담당관은 코딩 결과(문항별 통과·코드·리뷰·검색 근거)와 AI 면접 결과(문항별 질문·답변·평가·근거)를 읽는다. 이 화면은 관리자만 본다", "결과"],
        ["PRD-18", "M", "담당관은 불합격·보류·불참 안내 메일을 보낸다. 메일에는 점수와 AI 근거를 넣지 않는다", "안내"],
        ["PRD-19", "S", "담당관은 문제 은행에서 문제를 미리 풀어 보고 문제를 내릴 수 있다(사유·담당관·시각 필수)", "문제"],
        ["PRD-20", "S", "지원자는 문의를 남기고, 담당관은 처리 완료로 표시한다", "문의"],
        ["PRD-21", "S", "연습 사이트에서 저장 없이 코딩과 면접(질문 2개)을 연습할 수 있다", "연습"],
        ["PRD-22", "M", "담당관은 회사 이메일 계정으로 로그인한다(2단계 인증 없음). 세션은 시간 제한이 있고 로그인 실패는 잠금된다", "관리자"],
    ]
    d.tbl(["ID", "순위", "요구사항", "영역"], rows, ["8%", "6%", "76%", "10%"])

    d.sec("6. 화면")
    d.tbl(["사이트", "화면", "상태"], [
        ["지원자", "채용 홈(소개·절차·FAQ·공고 4상태), 회원가입·로그인(구글), 내 정보, 알림, 지원 현황(3단계 표시·임시 저장 목록), 지원서 작성·수정, 응시 안내", OK],
        ["지원자", "코딩 테스트(1·2·3번, 타이머, 채점 게이지, 코드 설명, 3번 준비 대기 화면, 결과), 장치 점검·동의, 면접 안내, 화상 면접, 응시 완료, 문의", OK],
        ["지원자", "본인 확인(얼굴 대조), 증명사진", NO],
        ["관리자", "로그인, 채용 공고(목록·작성·게시·연장·삭제), 지원자 현황(이력서 보기), 1차 서류 결정(일괄 결정·응시 안내 보내기), 코딩 결과(목록·상세), AI 면접 설정(읽기), AI 면접 결과, 최종 합격 결정", OK],
        ["관리자", "문제 은행, 문의, 안내 메일(발송·기록)", OK],
        ["연습", "코딩 연습·면접 연습 (저장 없음)", OK],
    ], ["12%", "74%", "14%"])
    d.p("디자인 기준은 화면정의서 6.1(1순위)과 테스트 화면 6.1(참고)이며, 코딩 화면은 <code>coding_test_design_preview.html</code>의 채점 게이지·코드 설명 칸·3번 대기 화면을 따릅니다. "
        "현재는 시험 단계라 시험 모드에서만 코딩 모범 답안과 화상 답변 자동 입력 버튼이 보입니다(운영에서는 꺼짐).", "mute")

    d.sec("7. 정책과 제약")
    d.ul([
        "<b>사람 판단은 두 곳</b>: 1차 서류 결정, 최종 합격 결정. AI 출력은 참고이고 상태는 코드가 바꾼다.",
        "<b>지원자에게 숨기는 것</b>: 점수, 판정, AI 근거, 코딩 등급, 정답, 비공개 케이스.",
        "<b>개인정보</b>: 성별·나이·연락처는 후보 개인정보 표에 분리 저장하고 관리자만 본다. AI 평가에는 가려서 보낸다. 영상·녹음·프레임은 저장하지 않는다.",
        "<b>외부 전송</b>: 기밀(등급 1·2) 문서가 든 질문 생성·평가는 온프레미스로만 보낸다. 외부 API 사용에는 지원자의 국외 전송 동의가 필수다.",
        "<b>감정·표정</b>: 동의한 경우에만 만들고, 점수·순위·AI 결론·종합 판단 입력에 넣지 않는다. 사람의 상태나 의도를 뜻하지 않는다.",
        f"<b>기준값</b>: 1차 보류 {POL['hold_days']}일, 응시 링크 기본 {POL['invite_days']}일, 장치 점검 {POL['device_tries']}회, 보관 {POL['retain_days']}일, 화상 기술 합격선 {POL['gate_tech']:g}점 등은 코드가 아니라 DB·설정에서 읽는다.",
        "<b>하지 않는 것</b>: 얼굴로 나이·성별·인종을 추정하지 않는다. 목소리를 분석해 사람을 의심하지 않는다.",
    ])

    d.sec("8. 구현 현황과 남은 것")
    d.tbl(["영역", "상태", "비고"], [
        ["계정·지원·1차·응시·코딩·면접·종합·선발 전 구간", OK, "한 명을 끝까지 돌리는 시험과 전체 시험 506개 통과(11-17)"],
        ["구글 가입·로그인", MID, "구현·가짜 교환으로 시험 완료. 실제 구글 연결은 클라이언트 ID·비밀 입력 뒤 직접 확인 필요"],
        ["면접관 음성(MeloTTS)", MID, "구현·연동 완료. 실제 면접에서 들어 보며 확인하는 단계. 합성에 9~11초(CPU)가 걸려 미리 합성해 둠. 서버는 수동 실행"],
        ["표정 참고 수치", MID, "구현. PAD 좌표·지표 식은 잠정 값이라 계정주 확인 필요"],
        ["응시 화면 다듬기", MID, "코딩 화면·장치 점검·면접 읽기 화면을 고치는 중(계정주 확인 따라 진행)"],
        ["합격 취소(E-12) · 부서 확인(E-03) · 응시 감독(E-09)", NO, "확정 전 또는 보류 — 만들지 않음"],
        ["‘2차 응시 안내’ 별도 버튼", NO, "지원 현황에 두려면 DB 변경이 필요해 승인 대기"],
        ["운영 전환", MID, "STAFF_DEV_*·TEST_MAIL_TO·LangSmith 설정 제거, 가상 지원자 메일 복원, 시험 모드 끄기, 구글 운영 주소, 카메라·마이크용 HTTPS 결정"],
    ], ["34%", "13%", "53%"])

    d.sec("9. 가정·위험·미결")
    d.ul([
        "<b>회사와 데이터는 가상</b>이다(정돌 테크, 가상 지원자·문서). 실제 채용 전에 법무·개인정보 확인이 필요하다(계정주 확인 항목).",
        "LLM 제공사(운영)와 온프레미스 모델 크기는 미정이다. 실험값은 외부 Claude, 온프레미스 Ollama qwen3.5:4b다.",
        "화상 질문 분기 점수(deep 45·low 30)와 화상 합격선(40)은 계정주가 시험 중 낮춘 값이며 실측 뒤 다시 정한다.",
        "카메라·마이크는 보안 컨텍스트가 필요하다. 지금은 localhost에서만 시험했고 운영 HTTPS는 미정이다.",
        "회사 이름·이메일·로고 등 브랜드 값은 가상이며 운영 전에 바꾼다.",
    ])
    d.sec("10. 용어")
    d.tbl(["용어", "뜻"], [
        ["S0 · S1 · S2 · S3", "S0 1차 서류, S1 코딩 3번 준비, S2 화상 면접, S3 종합 평가"],
        ["⏸ (멈춤)", "사람이 결정할 때까지 흐름이 멈추는 자리(1차 결정, 최종 결정)"],
        ["tier", "문서 보안 등급. 1·2 기밀(온프레미스만), 3 공용, 0 기준 문서"],
        ["L1~L5", "코딩 3번 도달 등급. 1·2번 부분 점수 평균으로 정한다"],
        ["체크포인트", "LangGraph가 진행 위치를 DB에 저장해 끊겨도 이어 가게 하는 기능(PostgresSaver)"],
        ["호출 상한", "LLM 호출·횟수·시간을 프롬프트가 아니라 코드 카운터로 막는 규칙"],
    ], ["22%", "78%"])
    d.build(f"PRD — 정돌테크 AI 채용 면접 시스템 ({STAMP})")


# ════════════════════════════════════════════════════════════════════ TRD 기능
def trd_func():
    d = Doc("TRD 기능 요구사항 — 정돌 테크 AI 채용 면접 시스템", f"기능 기술 요구사항 · {BASE}")
    d.note("<b>이 문서는</b> 현재 구현을 기준으로 기능 요구사항(무엇을 만족해야 하고 어디서 어떻게 만족하는지)과 시험을 짝지은 표입니다. 기존 확정 TRD(면접 시스템·이력서·코딩·RAG·S3)의 "
           "요구사항 번호(FR-·RAG-·CT-)는 ‘원문’ 칸에 적어 이어 읽을 수 있게 했습니다. 숫자 기준값은 코드에 박지 않고 설정·DB에서 읽습니다. ‘검증’ 칸은 그 영역을 다루는 시험 파일이며 개별 시험 이름까지 대조한 것은 아닙니다. "
           "비기능 항목(성능·보안·가용성)은 「TRD 비기능 요구사항」에 있습니다.")

    d.note("<b>기준 판</b> — 이 문서의 S1(코딩 3번 준비)·S2(화상 면접) 요구사항은 <b>에이전트판</b>(환경변수 AGENT_LEAD_S1·AGENT_LEAD_S2=1)을 기준으로 씁니다. 이 시스템의 목표가 멀티 에이전트(출제·면접관·표정 설명)이기 때문입니다. 플래그가 꺼진 규칙판은 에이전트가 못 끝낼 때 그 문항·단계를 대신 처리하는 ‘대체 경로’이자 기본 동작입니다(11-17판은 규칙판을 기준으로 썼고 11-20에 에이전트판 기준으로 다시 썼습니다). "
           "<b>현재 기본값은 꺼짐</b>이며(켜는 법은 환경변수뿐, CLAUDE.md §1-1 실험 예외), 에이전트판이 규칙판보다 낫다는 근거는 아직 없습니다(기술 점수 차이가 흔들림 범위 안 — 비기능 10장). 에이전트판의 그림·도구 계약 전체는 「AGENTIFY_TRD」에 있습니다.", "warn")

    d.sec("0. 11-17판 이후 바뀐 것")
    d.tbl(["날짜", "변경", "위치"], [
        ["11-20", "<b>S1·S2 요구사항을 에이전트판 기준으로 재구성</b> — 에이전트 구성 3종·AG 요구사항 14개·도구/상한 표 추가, 규칙판은 대체 경로로 표기", "1장 · 1-2장 AG · 5·6장"],
        ["11-20", "LangChain 사용 범위 명시(langchain-core 만)", "AG-11"],
        ["11-17", "이력서 PDF의 보유기술 표·프로젝트 소개서 표를 모델이 아니라 코드가 PDF 표 구조에서 읽는다", "APP-01 · test_pdf_tables"],
        ["11-17", "양식의 머리말(지원 직무·소개 첫 줄·둘째 줄) 구분을 저장·불러오기에서 합치지 않는다", "APP-06 · test_resume_headline_parts"],
        ["11-18", "관리자 화면: 오래 걸리는 평가 중 표시 유지, 결정 사유 임시 저장", "ADM-05"],
        ["11-18", "실제 모델 실험(S0 7회·S2 규칙판 3회·에이전트판 3회)과 전체 시험 재실행(593개)", "11. 검증 · NFR-P4·P5"],
        ["11-19", "표정 수치를 설명하는 글(affect_agent)을 온프레미스 모델로 구현 — OPEN-C1 계정주 (가)", "IV-06b · test_affect_agent"],
        ["11-19", "면접 중 마이크·카메라·인터넷 끊김 시 같은 창에서 자동 재연결, 끊긴 동안 시계 정지", "EX-09 · NFR-A8"],
        ["11-18~19", "배포 가이드·LangSmith/Studio 사용법·팀원 인계 가이드·README, 외부 공개 점검 절차, 개발 안전장치", "비기능 문서 NFR-O7~O9"],
    ], ["10%", "70%", "20%"])
    d.p("DB는 11-17 이후 바뀌지 않았습니다(migration 0040 그대로). 그래서 DB TRD·ERD(0040)는 다시 만들지 않았습니다.", "mute")

    d.sec("1. 구조")
    d.tbl(["구성", "내용"], [
        ["웹", "FastAPI 3개 앱 — 지원자(8765) · 관리자(8766) · 연습(8767). 같은 Pipeline 객체를 쓴다. 관리자·지원자 인증은 서로 다른 쿠키"],
        ["흐름", "LangGraph 지원 건 그래프(thread_id: S0 = application_id, S1 = S1-&lt;id&gt;, S2 = S2-&lt;id&gt;, S3 = S3-&lt;id&gt;): S0 → ⏸ 1차 결정 → 안내 → 코딩(S1: 출제 에이전트) → 화상(S2: 면접관 에이전트) → 끝 일괄(표정 계산 → affect_agent) → S3. 공고 그래프(thread_id = posting_code): 순위 → ⏸ 최종 결정. 바깥 순서는 코드가 정하고 에이전트는 S1·S2 안쪽 흐름만 고른다"],
        ["저장", "Postgres 17 한 개 — RDB, pgvector(HNSW), 체크포인트(PostgresSaver). 보조로 Redis(로그인 실패 횟수·코드 초안·타이머·재접속 횟수, 모든 키 TTL, 개인정보·점수 없음)"],
        ["모델", f"외부 Claude — S1·S2 에이전트 {CA['model']}, 출제·평가·질문·순위 모델은 별도(설정). 온프레미스 Ollama qwen3.5:4b(기밀 문서·PDF 읽기·affect_agent), bge-m3 임베딩, bge-reranker, Whisper large-v3-turbo(STT), MeloTTS(음성), NLI·감정 모델"],
        ["규모", f"테이블 {N_TAB}(체크포인트·버전 표 포함) · 뷰 {N_VIEW} · 트리거 {N_TRIG}. 상세는 DB TRD·ERD(0040)"],
    ], ["12%", "88%"])
    d.sub3("지원 건 상태 전이 (applications.status — 전이는 DB 트리거가 강제)")
    d.p("submitted → (⏸ 1차) screen_passed → coding_waiting → invite_sent → coding → interview → report_ready → (⏸ 최종) final_pass / final_fail. "
        "분기: screen_rejected(불합격) · 보류는 submitted 유지 · screen_failed(평가 실패) · no_show(기한 지남) · withdrawn(철회). 상태 변경은 결정·결과 저장과 같은 트랜잭션의 코드 노드 한 곳에서만 한다.")
    d.sub3("에이전트 구성 (멀티 에이전트 3종)")
    d.tbl(["에이전트", "하는 일", "모델 · 위치", "도구", "루프 · 상한", "대체 경로"], [
        ["S1 출제 에이전트", "코딩 3번 준비의 안쪽 흐름(무엇을 검색하고 언제 출제·검증·수정·대체할지)을 고른다. 3번 등급과 검증 통과 여부는 코드가 정한다", f"{CA['model']}(외부 Claude API, tier 3·0만) · s1/agent.py", "8개: review_code · make_hyde · search_units · run_critic · write_problem · fix_problem · verify_problem · use_fallback", f"ToolNode 루프(interviewer ⇄ tools) · 에이전트 LLM {CA['llm_total']}회 · 대기 {CA['wait_cap_s']}초 · 검색 {CA['search_max']}회 · recursion_limit {CA['recursion_limit']}", "a_rule(규칙판 순서로 마저 진행) → S1.wait_ct_end"],
        ["S2 면접관 에이전트", "3번 문항부터 다음 질문의 종류·주제·난이도·근거 문서·꼬리·종료를 고른다. 1·2번 문항과 채점·점수는 코드", f"{IA['model']}(외부 Claude API, tier 1·2 원문은 못 봄) · s2/agent.py", "6개: search_evidence · write_question · ask_candidate · score_answer · end_topic · end_interview", f"문항당 LLM {IA['llm_per_question']}회·{IA['seconds_per_question']}초 · 면접 전체 {IA['llm_total']}회 · recursion_limit {IA['recursion_limit']}", "r_decide(그 문항만 규칙판으로) → a_back → interviewer"],
        ["affect_agent", "표정 참고 수치를 글로 서술한다(판단·점수 아님)", f"{S['llm']['onprem_model']}(온프레미스 Ollama) · affect_agent.py", "4개(읽기 전용): interview_traits · list_shift · pad_traits · get_affect", f"agent ⇄ tools → check · 도구 {AA['max_tool_calls']}회 · LLM {AA['max_llm_calls']}회 · recursion_limit {3 * AA['max_llm_calls'] + 3}", "검사 실패 시 글 없이 수치만(numbers_only)"],
    ], ["12%", "24%", "17%", "17%", "18%", "12%"])
    d.sub3("그래프 노드 — 에이전트판 기준 (소스·컴파일된 그래프에서 확인)")
    d.tbl(["그래프", "노드(순서)", "비고"], [
        ["S0 (1차)", "qualify → retrieve → score → hr_screen ⏸ → save_decision → handoff", "고정 흐름(에이전트화 없음). 점수 칸 없음, 요건별 라벨·인용"],
        ["S1 (코딩 3번)", "wait_ct2 → S1.grade → a_init → interviewer ⇄ tools(ToolNode) → S1.wait_ct_end ⏸ → S1.finalize", f"에이전트판 graph_version {CA['graph_version']}, recursion_limit {CA['recursion_limit']}. 대체 경로 interviewer → a_rule → S1.wait_ct_end. S1.review_12·hyde·retrieve·critic·generate·cross_verify는 엣지가 아니라 도구와 a_rule 안에서 함수로 호출된다. 규칙판(꺼짐): grade → review_12 → hyde → retrieve → critic|generate → cross_verify → wait_ct_end, recursion_limit {S['coding']['recursion_limit']}"],
        ["S2 (화상)", "setup → [generate → defend → ask ⏸ → evaluate → save → decide]×2(1·2번, 코드) → decide → a_init → interviewer ⇄ tools(ToolNode; 안에서 ask_candidate가 ⏸) → final", f"에이전트판 graph_version {IA['graph_version']}, recursion_limit {IA['recursion_limit']}. 대체 경로 interviewer → r_decide → (generate|ask|evaluate|final) → … → save → a_back → interviewer. 규칙판(꺼짐): 8노드(setup·generate·defend·ask·evaluate·save·decide·final), recursion_limit {IV['recursion_limit']}"],
        ["affect_agent", "agent ⇄ tools → check → (agent | END)", f"면접 끝 일괄에서 표정 값 계산 다음에 한 번. 체크포인트 없이 컴파일한 서브 루프(지원 건 thread에 속하지 않음), recursion_limit {3 * AA['max_llm_calls'] + 3}"],
        ["S3 (종합)", "load → checks → judge_report", f"recursion_limit {S['final']['recursion_limit']}"],
        ["공고", "rank_next → finalize → hr_decide ⏸ → save_final_decision", f"recursion_limit {S['final']['posting_recursion_limit']}"],
    ], ["13%", "42%", "45%"])
    d.p("그림(그래프 4개: 규칙판·에이전트판 × S1·S2)과 도구별 입력·출력·거절 사유 전체는 「AGENTIFY_TRD」에 있습니다. 아래 1-2장은 그 요구사항을 줄여 옮긴 것입니다.", "mute")

    def req(rows):
        d.tbl(["ID", "요구사항", "구현", "검증", "상태"], rows, ["8%", "37%", "27%", "18%", "10%"])

    d.sec("1-2. 에이전트 (AG)")
    req([
        ["AG-01", "바깥 순서(S0 → 코딩 1·2번 → S1 → S2 → 끝 일괄 → S3)·사람 판단 ⏸ 두 곳·상태(applications.status) 변경은 코드가 한다. 에이전트는 S1·S2의 안쪽 흐름만 고른다. S0 1차 서류는 고정 흐름이다. 에이전트·도구는 상태를 바꾸지 않는다", "pipeline.py · s1/graph.py · s2/graph.py · CLAUDE.md §1·§1-1", "test_s1_agent · test_s2_agent", OK],
        ["AG-02", "에이전트 루프는 ToolNode + 조건부 엣지(경로 함수는 모델을 부르지 않음)로 만든다. S1·S2는 한 번에 도구 하나만 실행한다(병렬 금지, 응답에 여러 개여도 첫 번째만). affect_agent는 병렬 호출을 허용하고 합산해 센다", "s1/agent.py · s2/agent.py(route_interviewer·route_tools) · llm/tool_chat.py · affect_agent.py", "test_s1_agent · test_s2_agent · test_affect_agent", OK],
        ["AG-03", "넘으면 안 되는 선(문항 수·꼬리 깊이·재질문·예산·시간·필터·tier 라우팅)은 프롬프트가 아니라 도구 안과 코드 카운터에서 막는다. 값은 설정 한 곳(interview.agent · coding.agent · affect.agent)", "s2/agent_rules.py(plan_write·check_end) · 카운터 ag · config/settings.yaml", f"test_s2_agent_rules · test_s2_agent · test_s1_agent", OK],
        ["AG-04", "도구가 선을 어기는 요청을 거절하면 사유(ok:false, rejected)를 에이전트에게 돌려주고 거절 횟수를 센다. 거절된 요청은 실행되지 않는다(실행된 위반 0). 실제 모델 측정에서는 거절이 0건이어서 거절 경로는 대본 시험으로만 확인했다", "s1/agent.py · s2/agent.py 도구 계약", "test_s1_agent · test_s2_agent(대본)", MID],
        ["AG-05", "에이전트가 못 끝내면(호출 실패·시간·예산·도구 미호출·금지 낱말 가드) S2는 그 문항만, S1은 남은 준비를 규칙판 방식으로 대신 처리하고 기록한다. 401·403(AuthError)만 대체 없이 멈춘다", "s2: r_decide·a_back · s1: a_rule", "test_s1_agent · test_s2_agent", OK],
        ["AG-06", "에이전트(외부 Claude)는 tier 1·2 원문을 보지 않는다. S2는 문서 ID·주제·검사를 통과한 질문 글·점수·가린 답변만, S1은 알고리즘 이름·약점 태그·문서 ID/제목/유형·검증 오류만 본다. tier 1·2를 쓰는 생성·채점은 도구 안에서 온프레미스로 돈다. 외부로 나가는 글은 가린 뒤 직전에 금지 낱말을 재검사하고, 남았으면 보내지 않고 규칙판으로 대신 처리한다", "llm/router.py · llm/tool_chat.py(make_guard) · s2/agent_rules.py(mask_for_agent)", "test_s2_agent(에이전트가 받은 글 전체 검사) · test_s1_agent · test_llm_router", OK],
        ["AG-07", "점수·등급은 에이전트가 정하지 않는다: 3번 등급은 코드(도구에 등급 칸 없음, 배정 등급과 q3_grade 불일치는 DB가 거부), 화상 기술 점수는 코드 공식, 3번 배정은 verify_problem 통과 문제 또는 대체 문제뿐", "s1/grade · s2/rules · DB ATTEMPT_NOT_APPROVED", "test_s1_agent · test_s2_agent", OK],
        ["AG-08", "출력 계약은 규칙판과 같다(DB 행 모양, S3·공고 thread 무변경). 에이전트 기록은 새 DB 칸 없이 남긴다 — S2: 문항 meta.agent와 interview_llm_call(purpose agent:interviewer), S1: coding_result.s1_trace.agent(규칙 경로로 끝났으면 fallback_flags에 agent_rule_path)", "s2/graph · s1/graph save_result", "test_s2_agent · test_s1_agent", OK],
        ["AG-09", f"플래그를 켠 판은 graph_version이 다르고({CA['graph_version']} · {IA['graph_version']}) 규칙판과 서로의 thread를 재개할 수 없다(GraphVersionMismatch, 웹 409). 플래그가 꺼져 있으면 노드·엣지·graph_version·recursion_limit이 규칙판과 똑같다", "config/settings.yaml · pipeline.py", "test_s1_agent · test_s2_agent(버전 불일치·꺼짐 동일)", OK],
        ["AG-10", f"에이전트 호출 규격: Anthropic Messages API를 httpx로 직접 호출(max_tokens {IA['max_tokens']}, effort {IA['effort']}, timeout {IA['timeout_s']}초, thinking 미사용). 응답이 max_tokens·refusal이면 LLMError, 401·403은 AuthError, 호출마다 모델·초·입출력 토큰을 기록한다", "llm/tool_chat.py AnthropicToolChat · FakeToolChat(시험)", "test_s1_agent · test_s2_agent", OK],
        ["AG-11", "<b>LangChain 사용 범위</b>: langchain-core 1.7.7만 쓴다 — 메시지(AIMessage·HumanMessage·SystemMessage·ToolMessage), 도구(@tool·InjectedToolCallId·convert_to_openai_tool), 직접 만든 모델 어댑터의 뼈대(BaseChatModel·ChatResult). 도구 실행 루프는 langgraph.prebuilt.ToolNode·InjectedState. 전체 langchain 패키지와 langchain-anthropic·langchain-ollama 같은 연동 패키지는 쓰지 않는다(실제 호출은 httpx). 규칙판과 메인 흐름은 langchain을 쓰지 않는다", "llm/tool_chat.py · llm/ollama_tool_chat.py · s1/agent.py · s2/agent.py · affect_agent.py · requirements(2026-11-20).txt", "import 검색(11-20)", OK],
        ["AG-12", "S2 에이전트판은 interrupt(⏸)를 도구(ask_candidate) 안에서 건다. 재개하면 그 도구가 처음부터 다시 돌므로 interrupt 전에는 부작용이 없고(질문은 이미 State에 있음) 저장은 같은 키(session_id, item)로 덮어써 행이 두 번 생기지 않는다", "s2/agent.py ask_candidate · score_answer", "test_s2_agent(재개) · test_checkpoint_db", OK],
        ["AG-13", "표정 설명 글 affect_agent는 온프레미스 모델만 쓰며(DB CHECK: node ‘affect_agent’는 provider ‘ollama’만) 점수·순위·judge 입력과 무관하다 — 세부는 IV-06b", "affect_agent.py · DB 0031", "test_affect_agent", MID],
        ["AG-14", f"<b>측정 해석</b>: 기술 점수 평균 차이 ±{S['agentify']['score_noise']}점 이내는 판 간 흔들림으로 보고 우열을 가리지 않는다. 에이전트판은 면접당 LLM 호출이 약 2배, 면접 시간이 약 1.3배다. 에이전트판이 더 낫다는 결론은 내지 못했다(표본: S1 10회씩, S2 3시나리오×3판, 11-18 시나리오당 1회)", "tools/baseline_s1.py · baseline_s2.py · baseline_compare.py", "baseline/ · docs/실제모델_실험_결과_2026-11-18.md", MID],
    ])

    d.sec("2. 계정·공고·지원 (ACC · POS · APP)")
    req([
        ["ACC-01", "이메일 가입·로그인. 비밀번호는 8자 이상·영문·숫자·특수문자, scrypt 해시만 저장, 세션 토큰은 해시만 저장(쿠키 HttpOnly·SameSite=Lax)", "web/accounts.py · /api/account/signup·login·logout·me", "test_accounts.py", OK],
        ["ACC-02", "로그인 실패 5회(10분 창)면 잠금", "redis_store.FailCounter(Redis 없으면 메모리)", "test_accounts · test_redis_jobs", OK],
        ["ACC-03", "구글 가입·로그인(PKCE·state·nonce·id_token 검증), 구글 연결(내 정보). 같은 이메일 비밀번호 계정은 자동 합치지 않음", "web/google_auth.py · /api/auth/google/start·callback · DB 0040", "test_google_auth.py(가짜 교환)", MID],
        ["ACC-04", "내 정보 수정·비밀번호 변경·탈퇴(진행 중 지원이 있으면 거절)", "PATCH·POST·DELETE /api/account/me·password", "test_accounts.py", OK],
        ["ACC-05", "알림: 1차 합격·불합격·보류·불참·최종 합격 소식을 알림 버튼에 보인다(읽음은 브라우저). 점수·근거 없음", "accounts.my_notices · /api/account/notices", "브라우저 확인(자동 시험 없음)", OK],
        ["POS-01", "공고 4상태(접수 중·예정·서류 심사 중·지난) 계산, 예정 공고에는 지원 버튼 없음", "applicant.py POSTING_PHASE_SQL · /api/postings?all=1", "test_web_screens.py", OK],
        ["POS-02", "관리자 공고 작성·수정·게시·삭제·마감 연장. 게시 전 검사(요건·JD·제품 코드·필수 칸). 지원자가 생기면 직무·코딩 설정 잠금(DB 트리거). 삭제는 초안·지원자 없음만", "postings.py · /api/postings*", "test_postings · test_web_e2e", OK],
        ["POS-03", "응시 기간: exam_from(시작)·close_at(끝). 기간 있으면 링크 만료 = min(close_at, 재량 마감), 없으면 min(발송+7일, …). 연장은 close_at만, 기록은 exam_window_log", "DB 0035·함수 invite_expiry · POST /postings/{c}/extend", "test_web_e2e · test_batch_jobs", OK],
        ["APP-01", "PDF 업로드 → 온프레미스로 읽어 양식 항목(인적사항·학력·수상·경력·자격증·교육·활동·보유기술·프로젝트·자기소개서)을 채워 돌려준다. 보유기술 표·프로젝트 소개서 표는 모델이 아니라 PDF 표 구조에서 코드가 읽는다(좁은 분야 칸에서 줄이 접힌 글자 결합, 작업과정 및 성과·느낀점/성장점 칸 포함, 11-17). 이 단계는 저장하지 않는다", "s0/pdf_extract.py(read_tables·apply_tables) · POST /api/resume/extract", "test_pdf_extract · test_pdf_fix_layouts · test_pdf_tables(시험 PDF와 옆의 원본 JSON 대조)", OK],
        ["APP-02", "머리글·바닥글 제거, 빈 영역 표시, 알려진 서식 보정(학점·만점, 병합된 프로젝트 칸). 학점 만점이 없거나 초과하면 FORM_GPA_SCALE 오류로 되돌린다", "pdf_extract.strip_repeated_edges·fix_known_layouts · resume_form.py", "test_pdf_extract · test_pdf_fix_layouts(FORM_GPA_SCALE 오류 전용 시험은 없음)", OK],
        ["APP-03", "양식 제출(접수) — 지원 직무 필수, 소개 첫 줄 선택, 행 수·글자 수 상한 서버 재검증, 국외 전송 동의 필수. 같은 공고 중복 지원 불가", "s0/resume_form.py · POST /api/apply/form", "test_web_e2e · test_s0_ingest", OK],
        ["APP-04", "작성 중 임시 저장 목록, 접수 마감 전·1차 평가 전·submitted 상태에서만 수정(DB 함수 resume_editable)", "PUT …/resume/form · DB 0034", "test_s0_flow · test_web_e2e", OK],
        ["APP-05", "입력 검증(V1 자리 채움·V3 반복·V4·V5), 이력서는 개인정보 분리 저장(후보 개인정보 표), 성별·나이·사진은 관리자만", "s0/validate.py · s0/ingest.py", "test_s0_ingest · test_s0_db", OK],
        ["APP-06", "머리말은 지원 직무 · 소개 첫 줄 · 둘째 줄로 나눠 저장하고 불러올 때 합치지 않는다(직무 줄이 ‘지원’으로 끝나지 않아도). 이 칸이 없는 옛 저장분도 그대로 읽힌다(11-17)", "s0/resume_form.py headline_parts", "test_resume_headline_parts", OK],
    ])

    d.sec("3. 1차 서류 S0 · 사람 결정 (S0 · HR1)")
    req([
        ["S0-01", "자격 매칭(기본 자격·직무·우대)은 SQL로만 판정, LLM·검색 없음. 하드 필터는 비고만 남기고 탈락시키지 않음 (원문 FR-61)", "s0/graph.qualify", "test_s0_graph · test_s0_flow", OK],
        ["S0-02", "이력서 항목을 요약해 벡터화하고, 요건마다 BM25+벡터 후보(RRF 60)→ 재정렬 → 근거 3개를 남긴다. 검색에는 application_id 필터가 필수(없으면 오류)", "s0/graph.retrieve · search.py · settings search.*", "test_search · test_s0_graph", OK],
        ["S0-03", "LLM 평가는 요건별 라벨(충족·부분·부족·근거 없음)·이유·이력서 원문 인용과 AI 결론(추천·추가 면접·비추천·보류, 참고). 점수 칸이 없다 (FR-62)", "s0/score.py · s0/lab/evaluate.py · prompt screening_hr_v6", "test_s0_evaluate_rules · test_s0_flow", OK],
        ["S0-04", "결론 검증: 결론 칸 밖의 ‘추천·비추천’ 판정 낱말을 막되 기술 용어(추천 모델·시스템 등)는 오탐하지 않는다. ‘합격 기준·합격률·합격선’ 같은 시험 낱말도 제외", "evaluate.TECH_RECO·EXAM_TERM · clean_for_verdict", "test_s0_evaluate_rules", OK],
        ["S0-05", "평가는 접수 마감 뒤 일괄. 스냅샷(이력서·루브릭·프롬프트·모델 버전)을 남기고 같은 키로 덮어쓴다 (FR-63)", "s0/graph · screening_evaluations", "test_s0_graph · test_s0_db", OK],
        ["HR-01", "담당관이 합격/불합격/보류를 지원자별로 결정(⏸ hr_screen). 사유 필수. 합격 시 screen_passed → coding_waiting, 불합격 screen_rejected, 보류는 submitted 유지, 보류는 hold_days 뒤 자동 불합격", f"s0/decide.py · POST /api/screening/{{id}}/decision · hiring_policy.hold_days={POL['hold_days']}", "test_s0_flow · test_batch_jobs", OK],
        ["HR-02", "1차 서류 화면은 체크박스·일괄 확정 + 상·하단 ‘결정 확인(합격 n·불합격 m·보류 k)’, 건별 호출 결과를 모아 성공·실패(이유)를 보여 주고 실패 건은 선택을 유지한다", "admin.js bulkDecide·showResult", "test_web_screens · 브라우저 확인", OK],
        ["HR-03", "합격 확정 직후 결과 창에서 ‘합격 n명에게 응시 안내 보내기’(확인 창 → 건별 발급·메일, 실패·발신함만이면 링크를 한 번 보여 줌). 자동 발송 없음", "admin.js showResult → POST /api/invite/{id}", "가짜 응시 안내 응답으로 화면 확인(11-17)", OK],
        ["HR-04", "합격자에 대해 면접 확인 목록·결핍 가치(핸드오프)를 만든다. 1번(이력서 경험)·2번(인재상)의 입력이 된다", "s0/handoff.py · DB handoff 표", "test_s0_handoff", OK],
    ])

    d.sec("4. 응시 링크와 응시 관리 (EX)")
    req([
        ["EX-01", "응시 링크는 1회용 토큰이며 해시만 저장한다. 응시 기간 전 접속은 링크를 사용 처리하지 않고 안내만 한다", "s0/invite.py · POST /api/exam/open · coding_invite", "test_s1_exam · test_web_e2e", OK],
        ["EX-02", "응시 도중(화상 면접) 창을 닫으면 같은 링크로 한 번만 재접속해 대기 중 질문부터 이어 간다. 두 번째부터 거절. 답한 문항은 유지, 진행 중 문항은 처음부터. 창이 켜진 채 장치·연결이 끊긴 경우는 EX-09", f"pipeline.open_exam · exam.reenter_max={EX['reenter_max']} · Redis TTL {EX['reenter_window_s']}초", "test_exam_reenter.py", OK],
        ["EX-03", "접속 신호(heartbeat 30초): 5분 없으면 끊김으로 본다. 기간 끝 뒤 응시 중이던 세션은 30분까지 마칠 수 있다. 넘으면 no_show", f"POST /exam/{{id}}/heartbeat · exam.inactive_minutes={EX['inactive_minutes']} · after_deadline_grace_minutes={EX['after_deadline_grace_minutes']} · DB 0036", "test_batch_jobs · test_web_e2e", OK],
        ["EX-04", "마지막 시작 시각 = 기한 − expected_minutes. 기간이 끝나면 no_show(매일 03:00 Celery beat)", f"DB 함수 · batch/jobs.py · tasks.py · expected_minutes={POL['expected_minutes']}(잠정)", "test_batch_jobs · test_redis_jobs", MID],
        ["EX-05", "응시 도중 서버 오류로 끊긴 경우 ‘시스템 장애로 중단’으로 기록해 담당관에게 보인다(승인 단계 없음, 문의로 처리)", "exam_errors.record_exam_error · v_exam_system_failure · DB 0035", "test_web_e2e", OK],
        ["EX-06", "문의하기: 응시 링크 토큰(상태 무관) 또는 로그인(내 건만). 본문 2000자·미처리 5건 상한. 담당관은 ‘처리 완료’만 표시", "inquiries.py · /api/exam/{id}/inquiries · /api/account/inquiries · /api/inquiries*", "test_web_e2e", OK],
        ["EX-07", "장치 점검: 점검마다 기록, 한도(3회) 모두 실패 + 카메라 통과·마이크 실패면 글로 답하기 허용(승인 없음). 업로드 속도 점검(받은 바이트만 세고 저장 안 함)", "device_check.py · POST /exam/{id}/device-check·speed-test", "test_web_e2e", OK],
        ["EX-08", "동의 기록(개인정보·국외 전송·음성·AI 평가·표정). 동작 판단은 세션 스냅샷(consent_api·consent)만 읽고 동의 표는 기록용", "exam_errors.record_consents · DB 0034", "test_affect_rtc · test_web_e2e", OK],
        ["EX-09", "면접 중 마이크·카메라·인터넷이 끊기면 면접 창이 켜진 채 같은 창에서 자동으로 다시 연결한다(장치 다시 잡기 + 서버 응답 확인, 간격 마다 재시도, ‘지금 다시 연결’ 버튼). 끊긴 동안 생각·답변 시계는 멈추고, 멈출 수 있는 시간은 면접 전체에서 합쳐 상한까지. 상한을 넘으면 그 문항은 무응답(nostt)으로 넘기고 다음 문항은 다시 연결된 뒤 시작한다. 끊긴 사이에 한 말은 저장되지 않는다. 창 닫기·새로고침 재접속 1회 제한(EX-02)은 그대로 (계정주 11-19). <b>한계</b>: 상한은 브라우저가 지키며 서버가 검증하지 않는다 · 새로고침하면 그 문항 시간은 처음부터 · 실제 카메라 분리와 서버(aiortc) 재연결은 시험하지 않았다",
         f"static/applicant/app.js live()(nowT·gate·onLost·tryReconnect·forfeit) · interview.reconnect pause_budget_s={IV['reconnect']['pause_budget_s']}(임시값)·retry_s={IV['reconnect']['retry_s']} · /exam/{{id}}/info가 값을 내려줌. 서버 시계·DB 변경 없음",
         "test_affect_rtc(설정·코드 규칙) · test_web_e2e(info 값) · 가짜 장치 크롬 시험 17항목(저장소 밖 스크립트)", MID],
    ])

    d.sec("5. 코딩 S1 · 화면 (S1 · CT)")
    req([
        ["CT-01", f"3문항. 1번은 알고리즘 유형(골드 4, 지원자 간 같은 난이도), 2번은 응용, 허용 유형표 밖 출제 0건. 지원자 응답에 등급·정답·유형·비공개 케이스 없음 (원문 FR-16·18)", "s1/exam.public_problem · problem_leak 시험", "test_s1_exam · problem_leak · test_problem_pool_leak", OK],
        ["CT-02", "채점은 100케이스(그룹 5개) 샌드박스 실행, 검색에 의존하지 않음. 제출은 몇 번이든 되고 마지막 제출이 반영 (FR-12)", "s1/exam.submit · coding_case·coding_submission", "test_s1_exam · test_s1_engine", OK],
        ["CT-03", "3번 등급은 코드로 계산: 1·2번 부분 점수 평균 80/60/40/20 기준 L5~L1, 상향 마진 5, 환산 점수 = 구간 시작 + 40 × 통과율/100 (FR-13·15·17)", "s1/rules.py · settings coding.*", "test_s1_rules", OK],
        ["CT-04", "3번 준비(S1)는 <b>출제 에이전트</b>가 도구 8개로 진행한다: 코드 리뷰(1회) → [HyDE 선택] → 회사 문서 검색(tier 3·0, 최대 2회) → [규칙이 필요하다고 한 경우에만 critic 1회] → 출제(출제 모델, 도구 안) → 교차 검증(verify_problem). 검증 실패 시 fix_problem 1회 또는 use_fallback, 그래도 실패면 코드가 같은 등급 대체 문제를 배정하고 fallback_flags를 기록한다. 최종 3번은 verify_problem을 통과한 문제이거나 대체 문제뿐이다", "s1/agent.py(도구 8개) · s1/graph.py(노드 함수를 도구가 재사용)", "test_s1_agent · test_s1_graph", OK],
        ["CT-04b", f"3번 준비 대기 시간 상한 {CA['wait_cap_s']}초(NFR-CT-06, 계정주 11-12). 닿으면 도구가 거절하고 a_rule로 끝낸다. 진행 중인 호출은 끊지 못해 상한을 넘기는 사례가 있었다(낮은 통과율 시나리오 실측 최대 544초). 작업 LLM 호출은 s1_llm_limit {S['coding']['s1_llm_limit']}회 카운터가 따로 막는다", "s1/agent.py(시간 확인은 호출 사이에서만)", "test_s1_agent", MID],
        ["CT-04c", "규칙판 대체 경로(a_rule): 에이전트가 못 끝낸 준비를 리뷰 → (HyDE) → 검색 → (critic) → 출제·검증 반복 순서로 마저 하고 fallback_flags에 agent_rule_path를 남긴다. 플래그를 끄면 이 순서가 기본 동작이다", "s1/agent.py a_rule · s1/graph.py", "test_s1_agent · test_s1_graph", OK],
        ["CT-05", "코드 리뷰(1·2·3번)·리뷰 품질·코드 설명은 점수·등급에 반영하지 않는다. 코드 설명은 화상 난이도 판정에만 참고한다", "s1/llm.py · coding_review · admin 코딩 상세", "test_s1_graph", OK],
        ["CT-06", "화면: 1·2·3번 탭·단계 막대, 남은 시간(10분 미만 빨강), 예제 실행(Ctrl+Enter, 공개 예제만, 동시 2개), 코드 자동 저장(Redis 초안 6시간), 코드 설명 1500자, 제출 게이지 n/100, 그룹별 통과, 3번 준비 대기 화면, 미제출 확인, 결과 화면. 코딩 시간·언어는 공고 값", "static/applicant/app.js coding() · /api/exam/{id}/*", "test_web_e2e · 브라우저 확인", OK],
        ["CT-07", "타이머: 서버가 기준 시각을 기록한다. 3번 준비 중에는 시험 시간이 멈추고 준비되면 합산해 다시 흐른다", "applicant.py timers · Redis timer_ttl 6시간", "test_web_e2e", OK],
        ["CT-08", "문제 은행(관리자): 문제 미리 풀기(정답 드롭다운), 문제 내리기(사유·담당관 이메일·시각 필수, 쓰인 판본도 가능)", "admin.py /coding-problems*", "test_web_e2e", OK],
        ["CT-09", "관리자 코딩 결과: 목록(3번 환산·도달 등급·출제 경로)과 상세(문항별 지문·예제·코드·리뷰·검색 top3·HyDE·출제 LLM 호출·약점 요약)", "admin.py /coding·/coding/{id} · admin.js codingDetailPage", "test_web_screens · 브라우저 확인", OK],
    ])

    d.sec("6. 화상 면접 S2 (S2 · IV)")
    req([
        ["S2-01", f"질문·답변은 꼬리·재질문을 포함해 {IV['max_items']}개로 끝난다(보충 질문은 세지 않음). 모든 질문·답변을 노드 종료마다 RDB에 기록 (FR-70·30)", "s2/graph.py · interview_turn", "test_s2_graph · test_s2_store", OK],
        ["S2-02", "1번(비기술): 이력서 경험을 본인이 했는지 확인. 이력서에 없는 사실 단정 금지 (FR-71)", "s2 Q1 · prompt q1_verify.md", "test_s2_graph · test_s2_rules", OK],
        ["S2-03", "2번(비기술): 근거가 가장 부족한 인재상 가치의 경험을 묻는다. 개발·기술 용어 없이 일상 직장 상황 질문 (FR-72, 프롬프트 보강, q2_value.md 파일 수정 11-16)", "prompt q2_value.md · corpus TAL-02(변경 없음)", "test_s2_corpus · 실제 호출 확인(5개 가치)", OK],
        ["S2-04", f"3번부터 기술 질문은 <b>면접관 에이전트</b>가 write_question(kind·topic·doc_ids·focus·difficulty)으로 고른다: 종류(본·꼬리1·꼬리2·재질문·보충), 후보 주제 중 하나, 근거 문서, 난이도(하·중·상), 이어받을 부분. 허용 여부는 코드가 판정한다 — 꼬리는 깊이 {IV['followup_max_depth']}까지, 재질문은 주제당 {IV['retry_per_topic']}회·연달아 불가, 무응답·미평가 뒤에는 이어가기 불가, 보충 질문은 코드가 요구할 때만, 후보 밖·이미 쓴 주제와 닫힌 주제는 거절, 기술 문항 {IA['tech_items_max']}개 상한. 근거는 코딩 1·2·3번 약점 요약과 회사 문서(tier 3 본 질문) (FR-73·74)", "s2/agent.py write_question · s2/agent_rules.py plan_write", "test_s2_agent_rules · test_s2_agent · test_s2_rules(규칙판 대체 경로)", OK],
        ["S2-04b", "꼬리 질문은 직전 답변과 회사 문서를 근거로 한다. 에이전트는 search_evidence(scope main·tail1·tail2)로 후보를 보고 doc_ids를 고를 수 있으나 tier 1·2 문서는 ID·주제만 보인다. 질문 생성·방어는 write_question 안에서 규칙판 generate·defend를 그대로 호출하고(기밀 tier 1·2는 온프레미스) 근거 문서 ID를 기록한다 (FR-21)", "s2/agent.py search_evidence·write_question · s2/graph · llm/router.py", "test_llm_router · test_s2_agent · test_s2_graph", OK],
        ["S2-05", "질문 품질 관문: 금지어·중복·몰아붙이기·글자 수(110자), 근거 일치. 꼬리 질문은 NLI로 직전 답변과 모순되는지 검사(모순 0.3 이상 거절, 함의 0.6 이상 통과), 수정 최대 1회 (FR-53·77)", f"s2/rules.py · nli {IV['nli_model']}", "test_s2_rules · test_s2_llm", OK],
        ["S2-06", f"점수·분기: 70점 분기는 설정으로 내렸다 — deep {IV['branch']['deep']} · low {IV['branch']['low']}(계정주 11-16). 기술 답변 관련성은 CE(질문·답변)를 기록하고 {IV['ce_relevance_min']} 미만이면 반영 제한 (FR-81)", "s2/rules · settings interview.branch", "test_stage0 · test_s2_store", OK],
        ["S2-07", "비기술(1·2번) 답변에는 점수를 매기지 않고 이해 근거만 남긴다. 답변 상태 ok·timeout·silent·nostt를 받는다 (FR-75·76)", "s2 evaluate · interview_turn.answer_status", "test_s2_graph", OK],
        ["S2-08", "에이전트가 못 하는 경우(호출 실패·시간·예산·도구 미호출·금지 낱말 가드) 그 문항만 규칙판 방식으로 대신 처리하고(r_decide → … → a_back) 기록한다. 검색 결과 0개·벡터 DB 지연·스키마 오류 등은 대체 경로(기본 질문)로 간다. 면접은 멈추지 않는다 (FT 장애표)", "s2/agent.py r_decide·a_back · s2 fallback 경로 · 카운터", "test_s2_graph · test_s2_agent", OK],
        ["S2-09", "재개: 새로고침·재접속은 start가 기다리는 질문(⏸)을 그대로 돌려준다. 에이전트판은 ask_candidate 도구 안에서 interrupt하므로 재개하면 도구가 처음부터 다시 돌고(부작용 없음) 같은 질문에서 다시 기다린다. 재개 값에 phase를 넣고 pydantic으로 검증, graph_version 검사(에이전트판 ↔ 규칙판 불일치는 거절)", "pipeline.start_interview · g2.resume · s2/agent.py", "test_s2_graph · test_s2_agent · test_checkpoint_db", OK],
        ["S2-10", "면접관 에이전트의 판단 기록: 문항마다 meta.agent(종류·주제·난이도·focus·요청한 문서 ID·쓰인 문서 ID·문항별 도구/LLM 호출 수)를 남기고, 에이전트 LLM 호출은 interview_llm_call(purpose agent:interviewer)에 쌓는다. 면접 전체 호출 수·거절·대체 기록은 체크포인트와 결과 JSON에만 있고 DB 칸에는 저장하지 않는다(AG-08)", "s2/agent.py · interview_llm_call", "test_s2_agent", OK],
        ["IV-01", "음성 답변: WebRTC로 서버가 음성(항상)·영상(표정 동의 시만)을 받고, 답변 구간만 메모리에 모은다(파일 없음). 연결 실패 시 MediaRecorder 업로드로 대신", "rtc.py(aiortc) · /interview/{id}/rtc/*", "test_affect_rtc", OK],
        ["IV-02", "STT(Whisper large-v3-turbo, 서버 안): 말소리 없음 silent, 변환 실패 nostt. 비기술 문항은 말 없이 6초가 지나면 무응답 처리", "stt.py · POST /interview/{id}/answer-audio", "test_stt", OK],
        ["IV-03", "인식 글 확인·수정(60초): 서명 토큰(HMAC)으로 원본 확인, 수정률(공백·문장부호 제외 편집 거리 ÷ 원본) 30% 초과면 거절, 시간이 지나면 원본 확정. 평가는 확정한 글만 읽는다", "POST /interview/{id}/answer-confirm · DB 0037", "test_stt · test_web_e2e", OK],
        ["IV-04", "글로 답하기(마이크 불량 대비): 붙여넣기 금지·입력 시간 기록, 담당관 화면에 ‘글로 답함’ 표시, 점수·순위 미반영. 운영에서 글 답변은 이 경우에만 받는다", "POST /interview/{id}/answer · device_check", "test_web_e2e", OK],
        ["IV-05", "면접관 음성: 질문 글을 서버 안 MeloTTS가 합성(질문 나오면 미리 합성), 실패·꺼짐이면 브라우저 한국어 음성, 둘 다 없으면 글만. 다시 듣기·소리 끄기·글자 크기. 새 질문·답변 시작 때 이전 질문 읽기를 끊는다(11-17)", "tools/tts_server.py(.venv-tts) · POST /exam/{id}/tts · app.js speakGen", "test_web_e2e(프록시) · 실제 청취 확인 남음", MID],
        ["IV-06", "표정 참고 수치: 동의 시 답변 중 프레임(최대 8장/문항)을 분석하고 프레임은 버린다. 7감정 분포·PAD·지표 5개를 끝 일괄로 저장. 점수·순위·judge 입력에 넣지 않는다 (FR-04b, FR-08)", "affect.py · interview_affect* · DB 0025", "test_affect_rtc · test_s3_graph(입력 해시)", MID],
        ["IV-06b", f"표정 수치를 설명하는 글(affect_agent): 끝 일괄에서 표정 값 계산 다음에 한 번, 온프레미스 모델이 읽기 전용 도구 4개(interview_traits·list_shift·pad_traits·get_affect)로 수치를 읽고 4~6문장으로 서술한다. 도구 호출 ≤{S['affect']['agent']['max_tool_calls']}·LLM 호출 ≤{S['affect']['agent']['max_llm_calls']}는 코드 카운터가 막는다. 코드 검사: 글 속 숫자는 도구 결과의 값만 · 금지 낱말({', '.join(S['affect']['banned_words'])}) 없음 · 도구를 한 번은 읽음 · 평소에서 벗어난 문항을 언급. 풀이하는 말(‘의미합니다’ 등)은 프롬프트로만 막는다. 검사를 못 넘으면 글 없이 수치만 남기고(numbers_only) 면접 결과·S3에는 영향이 없다. 점수·순위·judge 입력과 무관 (OPEN-C1 계정주 11-19 (가): 테스트도 온프레미스). <b>현황</b>: 운영 서버를 재시작해야 적용 · 이미 끝난 면접에는 소급하지 않는다",
         "affect_agent.py · llm/ollama_tool_chat.py(새 의존성 없음) · web/applicant.py finalize_affect · runtime.affect_agent_llm · DB 0031 affect_note·interview_affect_run.agent_*",
         f"test_affect_agent(16개) · 실제 {S['llm']['onprem_model']} 호출로 확인(11-19)", MID],
        ["IV-07", "관리자 AI 면접 결과: 문항별 질문·답변·평가·근거, 글로 답함·수정률 높음 배지, 표정 참고(5개 지표·그래프, 감정별 평균 없음), 시스템 장애 표시", "admin.py /ai-reviews* · admin.js", "test_web_screens", OK],
        ["IV-08", "연습 사이트: 코딩 채점·면접 질문 2개(생각 10초·답변 40초), 아무것도 저장하지 않는다", "web/practice.py · static/practice", "test_practice", OK],
    ])

    d.sec("7. 종합 평가 S3 · 순위 · 최종 결정 (S3 · FIN)")
    req([
        ["S3-01", "보고서는 면접 중 기록된 근거만 쓴다. 숫자는 코드가 채우고 글은 LLM이 쓴다. 검증(V1~V10)을 통과해야 저장 (FR-40)", "s3/checks.py · verify.py · report.py", "test_s3_verify · test_s3_graph", OK],
        ["S3-02", "종합 점수는 없다. 코딩 3번 환산 점수와 화상 기술 점수를 따로 보인다. 검색·사례 유사도·감정은 채점·judge 입력에 쓰지 않는다 (FR-41, 감정 값을 바꿔도 judge input_hash 동일)", "s3/judge.py · load.py", "test_s3_graph", OK],
        ["S3-03", f"기준: 코딩 등급별 3번 환산 합격선 {', '.join(f'{g} {float(v):g}' for g, v in GATES)} · 화상 기술 합격선 {POL['gate_tech']:g}(계정주 11-16에 70→40). 값은 DB에서 읽는다", "DB gate_coding_by_grade·hiring_policy · s3/decide.py", "test_s3_graph", OK],
        ["S3-04", "인재상(TAL-02) 항목별 판정(드러남·일부·근거 없음)과 코딩 리뷰 반영을 보고서에 넣는다 (FR-42·43)", "s3/report.py · prompts", "test_s3_graph", OK],
        ["S3-05", "평가 실패 문항이 있으면 결과를 ‘확정 아님’(provisional)으로 표시하고 보고서를 만들지 않는다. 재실행해도 보고서는 하나", "s3/load.py · interview_result.provisional", "S3 전용 시험 없음 · test_s2_store(provisional 저장)", MID],
        ["FIN-01", f"공고 마감 뒤 순위: LLM 비교(양방향), 상위 {S['final']['rank']['finalize_top']}명 확정, 예비 합격자 {POL['preliminary_top']}명, 한 번에 최대 {S['final']['rank']['batch_max']}명", "s3/rank.py · s3/posting.py · llm_ranking*", "test_s3_posting", OK],
        ["FIN-02", "최종 합격 결정(⏸ hr_decide): 사람이 합격/불합격/보류를 결정, 사유 필수. 마감 전에는 열리지 않음, 결정 뒤 공고는 변경 불가(마감 불변)", "s3/posting.py · POST /postings/{c}/decision", "test_s3_posting", OK],
        ["FIN-03", "관리자 최종 결정 화면: 순위·예비·gate 표시, 일괄 결정, 건별 결과 모음(1차 화면과 같은 부품)", "admin.js final", "test_web_screens", OK],
    ])

    d.sec("8. 안내 메일 · 담당관 · 운영 (MAIL · ADM)")
    req([
        ["MAIL-01", "응시 안내 메일(1회용 링크)과 불합격·보류·불참 안내(안내 대상 목록 v_notice_due). 점수·AI 근거 없음. SMTP 설정이 없으면 발신함 폴더에만 저장하고 실제로는 나가지 않는다", "mailer.py · batch/jobs.py · POST /invite·/notices/{id}/send", "test_staff_mail", OK],
        ["MAIL-02", "메일 발송 기록은 수신 주소를 가려서만 남기고 본문·링크·토큰은 남기지 않는다. 실제로 발송된 경우에만 안내 기록(applicant_notice)을 쌓는다", "mail_log · applicant_notice", "test_staff_mail", OK],
        ["ADM-01", "담당관 로그인(이메일·비밀번호, 허용 도메인 설정 가능, 세션 12시간, 실패 5회 잠금). 계정은 명령 도구로만 만든다(가입 화면 없음). 결정자는 로그인 이메일로 기록", "web/staff_auth.py · tools/staff_account.py · DB 0038", "test_staff_mail", OK],
        ["ADM-02", "개발용 헤더 로그인은 설정·환경변수로 켤 때만 통한다. 시험 모드에서만 시험 계정 바로 로그인과 ‘시험 지원자 만들기’가 열린다", "staff.dev_header_login · --test-mode", "test_web_split", OK],
        ["ADM-03", "관리자 화면: 채용 공고 · 지원자 현황 · 1차 서류 결정 · 코딩 결과 · AI 면접 설정(읽기) · AI 면접 결과 · 최종 합격 결정 · 문제 은행 · 문의 · 안내 메일", "static/admin · web/admin.py", "test_web_screens · test_web_split", OK],
        ["ADM-04", "관리자 AI 평가 근거 화면 제목은 ‘이름 #번호 · AI 평가 근거’(‘점수 없음’ 문구 제거, 11-17)", "admin.js", "브라우저 확인", OK],
        ["ADM-05", "오래 걸리는 평가(1차 AI 평가·종합 평가)를 시작한 건을 화면 밖에 기억해, 메뉴·공고를 옮겼다 돌아와도 버튼이 ‘평가 중…’으로 남는다. 결정 사유(공통·행별)는 칠 때마다 이 브라우저에만 임시 저장해 화면을 다시 열어도 채워 두고 ‘사유 비우기’로 지운다(서버에 저장하지 않음, 11-18)", "admin.js BUSY·longJob·사유 임시 저장", "브라우저 확인(자동 시험 없음)", OK],
    ])

    d.sec("9. 불변 규칙 (코드·DB가 강제)")
    d.ul([
        "메인 흐름은 코드 오케스트레이션이다. 순서를 LLM이 정하지 않는다. S0는 고정 흐름이다.",
        "사람 판단 ⏸은 두 곳(hr_screen, hr_decide). 상태 변경은 코드 노드 한 곳에서 결정 저장과 같은 트랜잭션으로, 허용 전이는 DB 트리거가 강제한다.",
        "tier 1·2가 든 프롬프트는 온프레미스로만 간다 — LLM 라우터와 도구 코드 안에서 강제하며 프롬프트로 부탁하지 않는다.",
        "이력서 검색에는 application_id 필터가 필수. 이력서·답변·코드 설명은 신뢰할 수 없는 입력이라 안의 지시문을 따르지 않는다.",
        "체크포인트는 PostgresSaver만(Redis 금지), State 칸은 추가만, 재개 때 graph_version 검사, 모든 상한은 코드 카운터와 서브그래프 recursion_limit.",
        "기준값(40·70·CE·NLI·gate 등)은 설정·DB에서 읽는다. 감정 값은 점수·judge 입력에 넣지 않는다.",
    ])

    d.sec("10. API 목록")
    d.p("지원자 앱(/api, 응시 API는 X-Invite-Token 헤더 필요):", "mute")
    d.tbl(["영역", "엔드포인트"], [
        ["계정", "POST /account/signup·login·logout, GET·PATCH·DELETE /account/me, POST /account/password, GET /account/applications·notices, POST /account/inquiries, GET /auth/google/start·callback"],
        ["공고·지원", "GET /postings, POST /resume/extract·/apply/form·/apply, GET·PUT /account/applications/{id}/resume/form, POST /account/applications/{id}/resume"],
        ["응시", "POST /exam/open · /exam/{id}/consents·heartbeat·inquiries·device-check·speed-test·tts, GET /exam/{id}/info"],
        ["코딩", "GET /exam/{id}/problem/{slot}·draft/{slot}·timer·coding-summary·ct3-status, PUT /exam/{id}/draft/{slot}, POST /exam/{id}/timer/start·submit·submit-stream·run·ct12-done·ct3-done"],
        ["화상", "POST /interview/{id}/start·answer·answer-audio·answer-confirm·rtc/offer·rtc/segment/start"],
        ["시험 모드 전용", "POST /test/login, GET /test/model-answer/{id}/{slot}, POST /test/interview-answer/{id} (운영에는 경로 없음)"],
    ], ["13%", "87%"])
    d.p("관리자 앱(/api, 담당관 세션 쿠키 필요):", "mute")
    d.tbl(["영역", "엔드포인트"], [
        ["인증", "POST /auth/login·logout·dev-login(시험), GET /auth/me, GET /policy"],
        ["공고", "GET /posting-options·posting-admin·posting-admin/{c}·postings, POST·PUT·DELETE /postings, POST /postings/{c}/publish·extend·close·rank·decision, GET /postings/{c}/extensions·ranking·requirements"],
        ["지원자·1차", "GET /applicants·applicants/{id}/resume·documents·applications·names, POST /screening/{id}/start·decision, GET /screening/{id}, POST /invite/{id}"],
        ["코딩", "GET /coding·coding/{id}·coding-problems*, POST /coding-problems/{p}/{v}/retire·practice"],
        ["면접·종합", "GET /ai-reviews·ai-reviews/{id}/turns·affect·ai-settings·report/{id}, POST /evaluate/{id}"],
        ["안내·문의", "GET /notices/due·mail-log·inquiries, POST /notices/{id}/send·inquiries/{id}/answered"],
        ["시험 모드 전용", "GET·POST /test/applicants*(시험 지원자 만들기: 이메일 TEST_MAIL_TO 고정)"],
    ], ["13%", "87%"])

    d.sec("11. 검증")
    d.p("전체 시험 <b>tests/ 535개 통과</b>(11-19; 11-18 전체 실행은 519개·1,903초) + <b>db_lab 74개 통과</b>(11-18, 마이그레이션 0001~0040 올림·내림·제약·트리거·뷰·적재). 11-19 이후 늘어난 시험 1개(재연결 설정·코드 규칙)는 따로 돌려 통과했고 전체를 다시 돌리지는 않았습니다. 11-18 실행은 건너뜀 0건이었습니다. 시험 파일은 tests/ 아래 44개 — 계정·구글·공고·S0(흐름·그래프·평가 규칙·핸드오프·PDF)·S1(규칙·엔진·출제·에이전트)·S2(그래프·규칙·말뭉치·저장·에이전트)·S3(검증·그래프·공고)·검색·라우터·STT·WebRTC·메일·배치·Redis·재접속·웹 화면·분리. "
        "<b>누출 검사 도구 <code>tools/leak_check.py</code> 추가(11-20)</b>: ① <code>db</code> — 호출 기록을 읽기 전용으로 점검(tier 1·2 표시가 있는데 외부로 간 호출, 제공자×tier 분포, affect_agent는 온프레미스만). ② <code>record</code> — 다른 스크립트를 돌리며 api.anthropic.com 으로 나가는 요청을 앱 코드 수정 없이 가로채 가짜 응답으로 대신하고(외부 전송·비용 없음, <code>--passthrough</code>면 실제 전송) 끝나면 검사. ③ <code>scan</code> — 가로챈 글에 tier 1·2 문장·금지 낱말·지원자 이름이 그대로 있는지 검사(문서 ID 글자는 제외, 결과에는 청크 ID만 보이고 본문은 안 찍음). 시험 tests/test_leak_check.py 10개. 한계: 글이 그대로 복사된 경우만 잡고 요약·바꿔 쓴 문장은 못 잡는다. 가짜 응답이라 흐름이 대체 경로로 빠지므로 ‘나가는 글’만 본다. 앞으로 운영 전에 시험·복제 DB 에서 baseline 스크립트를 이 도구로 돌려 확인해야 하며 <b>아직 그렇게 돌려 본 적은 없다</b>(도구 시험만 통과). <code>run_lab3.py check</code>·<code>tools/fake_llm_server.py</code>는 여전히 저장소에 없다(CLAUDE.md §3 기재). "
        "시험은 가짜 LLM이 섞여 있어 <b>LLM 답변 품질을 보증하지 않습니다.</b> 그래서 11-18에 실제 모델로 S0 7회·S2(규칙판·에이전트판 각 3시나리오 1회)를 복제 DB에서 따로 돌렸습니다: 약한 지원자(B07)는 두 판 모두 12~14점으로 분명히 낮았지만 <b>강한 지원자(T01)와 중간 지원자(T02)는 구분되지 않았고</b>, 사람 평가자와의 일치도는 재지 못했습니다(docs/실제모델_실험_결과_2026-11-18.md).")
    d.build(f"TRD 기능 요구사항 — 정돌테크 AI 채용 면접 시스템 ({STAMP})")


# ════════════════════════════════════════════════════════════════════ TRD 비기능
def trd_nonfunc():
    d = Doc("TRD 비기능 요구사항 — 정돌 테크 AI 채용 면접 시스템", f"성능·가용성·보안·개인정보·운영 요구사항 · {BASE}")
    d.note("<b>읽는 법</b> — ‘목표·상한’은 설정·코드가 지키는 값, ‘실측’은 이 저장소에서 실제로 잰 값, ‘미측정’은 아직 재지 않은 값입니다. 기존 메인 TRD의 NFR-01~08에서 {TBD}였던 숫자 중 "
           "재 본 것은 채웠고, 못 잰 것은 숨기지 않고 미측정으로 남겼습니다. 이 문서의 숫자는 시험 PC 한 대(Windows, GTX 1660 SUPER, 외부 Claude API) 기준입니다. "
           "<b>기준 판</b>: S1·S2의 성능·상한·보안·장애 요구사항은 에이전트판(AGENT_LEAD_S1·S2=1)을 기준으로 쓰고 규칙판은 대체 경로·기본 동작으로 함께 적었습니다(11-17판은 규칙판 기준이었음). 기본값은 꺼짐입니다. "
           "<b>11-17판 이후 바뀐 것</b>: 에이전트판 기준 재구성(NFR-P3·P4·A2·A5·S1·S10·L·10장) · S0·S2 실제 모델 실측(NFR-P4·P5) · 끊김 복구(NFR-A8) · 지원자 쿠키 Secure 표시 사실 정정(NFR-S3) · 외부 공개·안전장치·문서(NFR-O7~O9, 11장) · 시험 개수(10장). DB는 그대로(migration 0040).")

    d.sec("1. 성능과 지연 (NFR-P)")
    d.tbl(["ID", "항목", "목표·상한 (설정·코드)", "실측", "상태"], [
        ["NFR-P1", "음성 인식(STT) 지연", f"문항당 녹음 {STT['max_audio_seconds']}초 상한, 동시 {STT['max_concurrent']}건, 대기 {STT['queue_wait_s']}초", "11.8초 음성: GPU int8_float16 1.4초 · float16 5.8초 · CPU int8 11.3초 (beam 3)", OK],
        ["NFR-P2", "면접관 음성(TTS) 합성", f"요청 최대 {S['tts']['server']['timeout_s']}초, 글 {S['tts']['server']['max_chars']}자 이하, 질문 나오면 미리 합성(LRU 64개)", "CPU에서 질문 한 개(약 70자) 9~11초, 첫 합성은 모델 준비 약 20초(서버 시작 때 미리 한 번). 한도 초과·실패면 브라우저 음성", MID],
        ["NFR-P3", "코딩 3번 준비 대기 (S1)", f"상한 {S['coding']['agent']['wait_cap_s']}초(에이전트판), 도달하면 규칙판 경로. LLM 호출 상한 {S['coding']['s1_llm_limit']}회", "에이전트판 p50 156·p95 180초(최대 338), 낮은 통과율 시나리오 p50 127·p95 219·최대 544초(상한 480초를 넘긴 사례: 진행 중 호출은 끊지 못함) / 규칙판(대체 경로·기본) p50 139·p95 454초(최대 461) — 각 10회, 실제 Claude (AGENTIFY_S1_REPORT)", OK],
        ["NFR-P4", "화상 질문 생성·평가 (S2)", f"문항당 에이전트 시간 {IV['agent']['seconds_per_question']}초·LLM {IV['agent']['llm_per_question']}회, 면접 전체 LLM {IV['agent']['llm_total']}회 (에이전트판)", "면접 한 번 LLM 호출: 에이전트판 50~54회 / 규칙판 21~24회, 면접 총 시간(지원자 대기 제외) 에이전트판 193~541초 / 규칙판 140~434초 (AGENTIFY_S2_REPORT). 11-18 재측정(시나리오당 1회, 온프레미스 호출 포함): 에이전트판 51~53회·237~542초 / 규칙판 21~30회·159~479초, 외부 전송 누출 0건(6회)", OK],
        ["NFR-P5", "1차 AI 평가 (S0)", "접수 마감 뒤 일괄. 요약·평가 Claude 호출, recursion_limit " + str(S['screening']['recursion_limit']), "11-18 실측(7건, 실제 Claude): 건당 약 90~118초, 외부 호출 36번 모두 성공. 표본이 작아 p95는 아님", MID],
        ["NFR-P6", "RAG 검색 지연 (원문 NFR-02)", "p95 목표 {TBD}ms → 아직 정하지 않음", "latency_ms 기록은 있으나 p95 집계를 하지 않음", "<span class='no'>미측정</span>"],
        ["NFR-P7", "화상 꼬리 질문 생성 p95 (원문 NFR-01)", "목표 {TBD}초", "문항별 시간은 위 NFR-P4만 있음, p95 집계 없음", "<span class='no'>미측정</span>"],
        ["NFR-P8", "예제 실행·코드 채점", f"예제 실행 동시 {EX['run_max_concurrent']}개(초과 429), 코드 {EX['run_max_code_chars']}자, 연습 채점 동시 {S['practice']['max_concurrent']}개", "채점 100케이스 NDJSON 진행 게이지(제출 중 n/100 표시)", OK],
    ], ["8%", "17%", "29%", "34%", "12%"])

    d.sec("2. 가용성과 복구 (NFR-A)")
    d.tbl(["ID", "요구사항", "구현", "검증"], [
        ["NFR-A1", "연결이 끊겨도 같은 thread_id로 이어진다 (원문 NFR-03)", "PostgresSaver 체크포인트(지원 건 thread = application_id). 서브그래프 첫 노드는 RDB에서 다시 읽는다. 프로세스를 죽였다 살려도 start가 대기 질문을 돌려준다", "test_checkpoint_db · test_s2_graph"],
        ["NFR-A2", "배포 중 그래프가 바뀌어도 진행 중 건이 깨지지 않는다", f"graph_version을 State에 두고 재개 때 검사(S0 s0-1 · S3 s3-1 · 공고 s3p-1 · 에이전트판 S1 {CA['graph_version']} · S2 {IA['graph_version']}; 규칙판 S1 s1-1 · S2 1109r). 에이전트판과 규칙판은 서로의 thread를 재개할 수 없다(웹 409)", "test_checkpoint_db · test_s1_agent · test_s2_agent"],
        ["NFR-A3", "화상 면접 중 창을 닫아도 한 번은 이어 간다", f"재접속 {EX['reenter_max']}회(Redis TTL {EX['reenter_window_s'] // 3600}시간 창)", "test_exam_reenter"],
        ["NFR-A4", "보조 장치가 꺼져도 기능이 멈추지 않는다", "Redis 없으면 프로세스 메모리로 대신(서버 여러 대일 때만 공유 상실). TTS 서버 없으면 브라우저 음성→글만. WebRTC 연결 실패 6초면 업로드 방식. 메일 설정 없으면 발신함 파일", "test_redis_jobs · test_affect_rtc · test_staff_mail"],
        ["NFR-A5", "LLM 실패에 대한 대체 경로 (원문 FT-01~09)", "재시도 2회, 401·403은 재시도 없음(에이전트는 AuthError로 정지). <b>에이전트 호출 실패·시간·예산·도구 미호출(nudge 2회)·금지 낱말 가드 → S2는 그 문항만, S1은 남은 준비를 규칙판 방식으로 대신 처리하고 기록.</b> 검색 약함→기본 질문, 출제 검증 실패→fix_problem 1회 뒤 같은 등급 대체 문제, 맥락 평가 실패→해당 면접만 재실행(진행에 영향 없음), S1 Claude 실패→온프레미스로 재시도(tier 0·3 입력만), 표정 설명 글 검사 실패→수치만(numbers_only)", "test_s1_graph · test_s1_agent · test_s2_agent · test_affect_agent · test_llm_router"],
        ["NFR-A6", "배치 작업이 하루 한 번 안정적으로 돈다", f"Celery beat 매일 {S['jobs']['daily_hour']:02d}:{S['jobs']['daily_minute']:02d}(Asia/Seoul) — 불참·보류 만료, 작업 제한 {S['jobs']['task_time_limit_s']}초. Windows라 solo 풀", "test_batch_jobs · test_redis_jobs"],
        ["NFR-A7", "서버 오류로 끊긴 응시를 구분한다", "서버 예외 때 상태 기록 → 담당관 화면 ‘시스템 장애로 중단’, 지원자는 문의하기", "test_web_e2e"],
        ["NFR-A8", "면접 중 마이크·카메라·인터넷이 끊겨도 창이 켜져 있으면 이어 간다 (계정주 11-19)", f"자동 재연결(장치·서버 응답 확인)과 시계 정지. 멈출 수 있는 시간은 면접 전체 합 {IV['reconnect']['pause_budget_s']}초(임시값), 넘으면 그 문항 무응답. 끊긴 사이 발화는 저장 안 됨. 상한은 브라우저가 지킴(서버 검증 없음). 가짜 장치 크롬 시험만 했고 실제 카메라 분리·서버 WebRTC 재연결은 미시험", "test_affect_rtc(코드 규칙) · 가짜 장치 시험 17항목"],
    ], ["8%", "30%", "44%", "18%"])

    d.sec("3. 보안 (NFR-S)")
    d.tbl(["ID", "요구사항", "구현", "검증"], [
        ["NFR-S1", "기밀 문서(tier 1·2)가 든 호출은 외부로 나가지 않는다 (원문 NFR-07·RAG-17)", "LLM 라우터와 도구 코드 안에서 ‘프롬프트에 tier 1·2가 하나라도 있으면 온프레미스’(≤2 비교 금지, 위반 시 assert). 앞선 대화에 있었어도 온프레미스. <b>에이전트(외부 Claude)는 tier 1·2 원문을 보지 않는다</b> — 자세히는 NFR-S10. affect_agent는 온프레미스 모델만 쓴다", "test_llm_router · test_s2_agent · test_s1_agent · 유출 시험(problem_leak) · tools/leak_check.py(11-20 신설: db 점검 + 외부 요청 가로채기 검사)"],
        ["NFR-S2", "외부 전송은 지원자 동의가 있을 때만", "국외 전송 동의 필수(없으면 지원·응시 불가). 동작 판단은 세션 스냅샷만 읽음", "test_accounts · test_web_e2e"],
        ["NFR-S3", "비밀번호·토큰은 원문을 저장하지 않는다", "비밀번호 scrypt(n=16384·r=8·p=1), 세션·응시 링크 토큰은 해시만. 관리자 쿠키는 HttpOnly·SameSite=Lax·HTTPS면 Secure. <b>지원자 쿠키(ap_session)와 구글 state 쿠키는 Secure를 붙이지 않는다</b>(HttpOnly·SameSite=Lax만, 11-18 확인 — 이전판 문서의 ‘HTTPS면 Secure’는 관리자 쿠키에만 맞는 설명이었음). HTTPS 전용으로 못 박으려면 코드 수정이 필요. 확인 토큰은 HMAC 서명·저장 없음", "test_accounts · test_stt"],
        ["NFR-S4", "무차별 대입을 막는다", f"이메일별 로그인 실패 {S['accounts']['login_max_fails']}회/{S['accounts']['login_fail_window_minutes']}분 잠금(지원자·담당관 각각). 문의 미처리 {S['inquiries']['max_open_per_application']}건 상한, 예제 실행·STT 동시 한도", "test_accounts · test_staff_mail"],
        ["NFR-S5", "입력은 신뢰하지 않는다", "이력서·답변·코드 설명 안의 지시문을 따르지 않음(프롬프트 방어 + 코드 검사). 양식 값은 서버가 행 수·글자 수를 다시 검증. 코드 채점은 샌드박스(공개 예제만 실행). 문제 지문 외 정답·비공개 케이스 응답 없음", "test_s0_ingest · test_s1_exam · problem_leak"],
        ["NFR-S6", "접근 제어", "관리자 API는 담당관 세션 쿠키, 응시 API는 링크 토큰 해시 + 상태(coding·interview) 확인, 계정 API는 세션. 지원자는 내 건만. 개발용 로그인·시험 경로는 시험 모드에서만 존재", "test_web_split · test_staff_mail"],
        ["NFR-S7", "트레이싱에 기밀·개인정보를 올리지 않는다 (원문 NFR-08)", "추적 대상 tier 0·3만, 응시 링크 토큰·금지어는 기록 제외. <b>기본은 꺼짐</b>: .env에는 LANGSMITH_TRACING=false만, 키는 두지 않는다. 켜려면 그 실행의 프로세스 환경변수로만(계정주 예외, 가상 데이터 한정). LangGraph Studio(tools/studio_up.py)는 띄운 그 프로세스에만 추적을 켠다 — 개발 DB·실제 모델을 쓰므로 가상 지원자 건만", "tracing.py · 11-17 점검(시험 중 외부 연결 0건)"],
        ["NFR-S8", "비밀 관리", ".env(API 키·SMTP·구글 비밀)는 사용자가 직접 입력하고 도구·문서에 복사하지 않는다. 키 이름만 읽는다. 운영 전 STAFF_DEV_*·TEST_MAIL_TO·LANGSMITH_* 제거", "운영 전환 체크리스트(PRD 8절)"],
        ["NFR-S10", "에이전트가 보는 것·못 보는 것 (멀티 에이전트의 데이터 경계)", "<b>S2 면접관</b>: 보는 것 = 문서 ID·주제·종류·제목·요약 160자(tier 3), 검사를 통과한 질문 글, 점수·CE·항목별 점수, 가린 답변(최대 600자). 못 보는 것 = tier 1·2 본문(꼬리 검색은 ID·주제만, 이때 tier 1·2 문서 ID는 에이전트가 봄), 이름·학교 등 금지 낱말. <b>S1 출제</b>: 보는 것 = 알고리즘 이름·약점 태그·품질 수준·문서 ID/제목/유형·검증 오류 300자. 못 보는 것 = 지원자 코드·코드 설명·HyDE 원문·출제 원문·정답 풀이. 이력서·답변·코드 설명 안의 지시문은 따르지 않는다(시스템 프롬프트 명시 + 도구가 답변을 데이터 필드로만 돌려줌). 외부로 나가는 글은 가림 + 직전 금지 낱말 재검사. 문서 ID 글자는 설계상 에이전트가 보는 것이라 가림에서 제외", "test_s2_agent · test_s1_agent · test_s2_agent_rules"],
        ["NFR-S9", "응답 캐시", "화면 파일(/, base.css, static)은 no-cache로 내려 새 버전이 바로 적용되게 한다", "web/common.py"],
    ], ["8%", "28%", "46%", "18%"])

    d.sec("4. 개인정보와 법무 (NFR-D)")
    d.tbl(["ID", "요구사항", "구현"], [
        ["NFR-D1", "영상·음성·프레임을 저장하지 않는다", "WebRTC 답변 구간은 메모리에서만 모으고 변환·분석 뒤 버린다. 파일·DB에 영상·녹음 없음. 표정 값(숫자)만 동의 아래 저장"],
        ["NFR-D2", "얼굴로 나이·성별·인종을 추정하지 않는다. 얼굴 대조(본인 확인)는 하지 않는다. 목소리 분석·다른 목소리 의심은 없다", "affect는 7감정만(감정 모델), 얼굴 대조 구현 안 함(11-14 결정), 금지 낱말(거짓·진실·숨김·의도·정직)은 DB CHECK로 설명문에 못 들어옴"],
        ["NFR-D3", "표정·감정 값은 평가에 쓰지 않는다 (원문 NFR-04·FR-08)", "점수·순위·AI 결론·S3 judge 입력에서 제외, 감정 동의 아래 저장(선택 동의), 담당관 보고서에 5개 지표를 참고로만 표시. 감정 값을 바꿔도 judge input_hash가 같음을 시험"],
        ["NFR-D4", "개인정보 분리", "후보(candidates)와 개인정보(candidate_pii)를 표로 분리, 성별·나이·연락처는 관리자만. AI에는 가려서 보냄. 메일 기록은 주소를 가림"],
        ["NFR-D5", "보관 기한과 파기", f"기본 {POL['retain_days']}일(정책 값), 기한 지난 목록은 v_retention_due로 읽음. <b>원본 행을 실제로 지우는 도구는 아직 없음</b>(결정 필요, OPEN-E6). 철회자·최종 합격자 보관 기한 미결"],
        ["NFR-D6", "지원자에게 숨기는 정보", "점수·판정·AI 근거·코딩 등급·정답은 어떤 지원자 응답에도 없다(응답 검사). 알림·메일에도 없음"],
        ["NFR-D7", "법무 확인", "TRD상 법무 검토는 계정주 확인 항목. 이 프로토타입은 가상 회사·가상 지원자 데이터이며 실제 채용 사용 전 개인정보·AI 평가 고지 법무 확인 필요(미완)"],
    ], ["8%", "30%", "62%"])

    d.sec("5. 데이터 무결성 (NFR-I)")
    d.ul([
        "<b>상태 전이</b>는 DB 트리거가 강제한다(status_transitions). 코드가 아닌 곳에서 상태를 바꿀 수 없다.",
        "<b>저장은 같은 키로 덮어쓴다</b>. 재개·재시도로 노드가 다시 돌아도 행이 두 번 생기지 않는다(예: 같은 지원 건의 면접·평가·보고서).",
        "<b>마감 불변</b>: 공고 마감·결정 뒤 변경 불가, 지원자가 생기면 코딩 설정 잠금, 응시 기간은 연장만 되고 기록이 남는다.",
        "<b>고정 제약</b>: 지원 건 (후보, 공고) 유일, 사람 결정에는 결정자·사유·시각, 문제 내리기는 사유·담당관·시각 필수, 마이그레이션은 SQL + 내림 파일 + 왕복 시험.",
        f"규모: 테이블 {N_TAB} · 뷰 {N_VIEW} · 트리거 {N_TRIG}, 벡터 bge-m3 1024차원 HNSW(코사인).",
    ])

    d.sec("6. 용량·동시성 (NFR-C)")
    d.tbl(["항목", "한도", "비고"], [
        ["STT", f"동시 {STT['max_concurrent']}건 (GPU 한 장), 대기 {STT['queue_wait_s']}초 넘으면 429", "여러 지원자가 동시에 면접을 보면 STT가 병목. 동시 응시 규모는 미측정"],
        ["TTS", "합성 한 번에 한 요청(잠금), 캐시 64개", "CPU 합성 9~11초라 동시 면접이 늘면 대기 증가"],
        ["코드 채점·예제 실행", f"예제 동시 {EX['run_max_concurrent']}, 연습 동시 {S['practice']['max_concurrent']}", "넘으면 429, 화면이 잠시 뒤 다시 누르게 안내"],
        ["표정 분석", f"문항당 프레임 {S['affect']['max_frames_per_item']}장, 끝 일괄 대기 {S['affect']['finalize_wait_s']}초", "분석이 늦어도 면접 결과에는 영향 없음"],
        ["공고 순위", f"한 번에 {S['final']['rank']['batch_max']}명까지 순위에 넣고 넘으면 다음 호출이 이어 감", "지원자 수 대비 실측 없음"],
        ["Postgres·Redis", "Docker pg17(pgvector) · redis:7(저장 끔)", "연결 풀·튜닝은 구현 뒤 측정 항목(HNSW 조정·양자화 포함)"],
    ], ["22%", "38%", "40%"])

    d.sec("7. LLM 비용과 호출 상한 (NFR-L)")
    d.p("원문 NFR-06(면접 1건당 비용 ≤ {TBD})은 아직 목표를 정하지 않았습니다. 대신 <b>호출 상한을 코드 카운터로 막아</b> 최악의 경우를 묶었고, 토큰은 호출 로그에 남깁니다.")
    d.tbl(["단계", "모델(설정)", "상한", "실측"], [
        ["S0 1차", "Claude(요약·평가, thinking 단계 설정), PDF 읽기·핸드오프 일부는 온프레미스", f"max_tokens 요약 {S['screening']['max_tokens']['summary']} · 평가 {S['screening']['max_tokens']['eval']}", "지원 한 건 약 1~2분, 토큰 비용 미집계"],
        ["S1 3번 준비", f"HyDE {S['llm']['s1_models']['quick']} · 리뷰·critic {S['llm']['s1_models']['default']} · 출제 {S['llm']['s1_models']['complex']}", f"작업 LLM 호출 {S['coding']['s1_llm_limit']}회, 에이전트 자신 {S['coding']['agent']['llm_total']}회", "작업 LLM 호출/회차 에이전트판 2.0 · 규칙판 3.2, 에이전트 토큰 입력 13.6k·출력 187(회차 평균)"],
        ["S2 화상", f"{S['llm']['external_provider']} 외부 API(tier 3·0), 기밀은 온프레미스 {S['llm']['onprem_model']}", f"문항 {IV['max_items']}개, 재질문 주제당 {IV['retry_per_topic']}회, 꼬리 깊이 {IV['followup_max_depth']}, 에이전트판 면접당 {IV['agent']['llm_total']}회", "면접 한 번 50~54회(에이전트판) / 21~24회(규칙판)"],
        ["affect_agent", f"온프레미스 {S['llm']['onprem_model']} (외부 비용 없음)", f"도구 {AA['max_tool_calls']}회, LLM {AA['max_llm_calls']}회", "실제 모델 호출로 확인(11-19, 호출당 약 2~20초), 면접당 집계 없음"],
        ["S3 종합", "Claude(judge·보고서) + 순위 비교", f"judge {S['final']['judge_max_calls']}회, 순위 재시도 {S['final']['rank']['retry']}회", "미집계"],
    ], ["13%", "37%", "28%", "22%"])
    d.p("면접 1건당 비용 합계는 토큰 단가를 정하지 않아 <b>미측정</b>입니다. 운영 LLM 제공사(Q-04)가 정해지면 호출 로그의 토큰으로 계산합니다.", "mute")

    d.sec("8. 운영과 관측 (NFR-O)")
    d.tbl(["ID", "요구사항", "구현"], [
        ["NFR-O1", "모든 호출·결정에 추적 태그", "태그 application_id·phase·q_index. 질문·답변·근거 doc_id·LLM 호출(llm_call 표)을 RDB에 남김"],
        ["NFR-O2", "메일·결정 이력 확인", "mail_log(상태·백엔드·가린 주소·오류), 결정 표(결정자·사유·시각), status_transitions, 안내 기록"],
        ["NFR-O3", "설정은 한 곳", "config/settings.yaml(+ DB 정책). 임시값(재접속·TTS·초안 TTL 등)은 운영 전 확정 대상"],
        ["NFR-O4", "백업·마이그레이션", "마이그레이션 적용 전 pg_dump 백업 후 성공 확인(backups 폴더), SQL + 내림 파일 + Alembic. 이번 세션 백업: hiring_policy(gate 변경 전), candidate_pii(시험 메일 변경 전)"],
        ["NFR-O5", "서버 실행", "tools/serve.py --site applicant|admin|practice (+ --test-mode는 시험 전용). TTS 서버는 .venv-tts로 수동 실행(자동 시작 없음). Celery worker·beat는 별도"],
        ["NFR-O6", "시험 환경 분리", "시험 DB(interview_test 등)와 개발 DB(postgres)가 분리, 시험 모드·가짜 구글·가짜 LLM 서버 지원"],
        ["NFR-O7", "문서: 운영·배포·인계 안내", "README.md(설치·사이트 띄우기·설정·시험) · docs/배포_가이드.md(운영 전환 체크리스트·HTTPS·구성 요소 순서 — Dockerfile·서비스 등록 스크립트는 없고 Linux·Caddy·nginx 설정은 예시이며 실행해 보지 않음) · docs/LangSmith_Studio_사용법.md · docs/팀원_인계_가이드.md(올릴 것·올리면 안 되는 것, .gitignore 점검) (11-18)"],
        ["NFR-O8", "외부 공개 점검", "11-18 Cloudflare 임시 터널(trycloudflare)로 지원자 사이트를 외부에 시험 공개한 기록이 있다(cache/tunnel.log). 공개 전·후 읽기 전용 점검 절차 public-check(서버 상태·시험 모드 꺼짐·.env 노출·열린 공고·주소 일치)를 둠. 터널 주소는 HTTPS이나 이 터널로 카메라·마이크·면접 음성이 실제로 동작했는지는 확인 기록이 없다"],
        ["NFR-O9", "개발 중 안전장치(Claude Code 훅)", ".claude/hooks/guard.js — .env를 읽거나 고치기 전과 C:\\big21\\myfinal(에이전트판 보관 사본)에 쓰기 전에 확인을 요구, check_js.js — 편집한 화면 JS의 문법 검사 (11-18). 서비스 동작이 아니라 개발 작업용 안전장치"],
    ], ["8%", "28%", "64%"])

    d.sec("9. 사용성과 접근성 (NFR-U)")
    d.ul([
        "지원 브라우저는 Chrome이다(장치 점검 첫 줄). 카메라·마이크는 보안 컨텍스트가 필요해 현재 localhost에서만 시험했다.",
        "면접 질문 글자 크기 4단계(16·18·22·28px), 다시 듣기·소리 끄기, 코딩 화면 15.5px·줄 간격 1.75로 읽기 쉽게 정리(11-17).",
        "응시 전 안내(주의 사항: 재접속 1회·붙여넣기 금지)와 장치 점검 안내를 화면에 낸다. 오류 메시지는 지원자가 할 일을 알려 준다.",
        "화면은 데스크톱 중심이며 좁은 폭(800px 이하)에서 한 열로 바뀐다. 모바일 응시는 목표가 아니다.",
        "회사 이름·디자인은 화면정의서 6.1을 따른다(정돌 테크).",
    ])

    d.sec("10. 시험·품질 (NFR-T)")
    d.tbl(["항목", "내용"], [
        ["단위·통합 시험", "tests/ 535개 통과(11-19). 11-18 전체 실행은 519개 1,903초(건너뜀 0건). 시험 DB 3개(S0·체크포인트·전체)와 가짜 LLM으로 외부 비용 없이 돈다. 이후 시험 1개(재연결 규칙)는 따로 통과, 전체 재실행은 안 함"],
        ["왕복·무결성 시험", "db_lab 74개 통과(11-18, 마이그레이션 0001~0040 올림·내림·제약·트리거·뷰·적재). 반드시 db_lab 폴더 안에서 postgresql+psycopg:// 주소로 실행"],
        ["누출 시험", "problem_leak(지원자 응답에 정답·등급 0건), test_problem_pool_leak, test_s2_agent·test_s1_agent(에이전트가 받은 글 전체에 tier 1·2 본문·금지어 0건). 전용 누출 검사 도구 tools/leak_check.py(11-20 신설, 시험 tests/test_leak_check.py 10개). 실제 흐름(baseline)을 이 도구로 돌려 본 적은 아직 없다"],
        ["브라우저 확인", "Playwright 화면 점검(tools/ui_check.py, 11-17 화면 캡처), 실제 지원자 흐름(live_flow)"],
        ["에이전트 시험", "test_s1_agent 13 · test_s2_agent 10 · test_s2_agent_rules 13 · test_affect_agent 16 — 가짜 도구 모델(FakeToolChat) 대본으로 거절·대체·재개·버전 불일치·누출 0·꺼짐 동일을 확인. 실제 모델에서는 도구 거절이 0건이어서 거절 경로는 대본으로만 확인"],
        ["에이전트판 측정", "baseline/ — S1 규칙판·에이전트판 각 10회, S2 3 시나리오×3판 (AGENTIFY_S1·S2_REPORT)"],
        ["측정 해석 (한계)", f"기술 점수 차이 ±{S['agentify']['score_noise']}점 이내는 판 간 흔들림이라 우열을 가리지 않는다. S1 에이전트는 사실상 한 순서(리뷰 → 검색 → 출제 → 검증)만 썼고(20회 중 18회) HyDE는 한 번도 부르지 않았다(HyDE 생략의 품질 영향은 미측정). 보충 질문(supp) 경로는 한 번도 나오지 않았다. 지원자 답변·코딩 결과는 합성이고 표본이 작다. 결론: 에이전트판이 규칙판보다 낫다는 근거는 아직 없다"],
        ["실제 모델 실험", "11-18 복제 DB에서 S0 7회·S2 규칙판·에이전트판 시나리오별 1회(docs/실제모델_실험_결과_2026-11-18.md). 시험 통과가 LLM 품질을 보증하지 않으므로 따로 확인. 강·중 지원자는 점수로 구분되지 않았고 사람 평가와의 일치도는 못 쟀다"],
        ["표정 설명 글 확인", "affect_agent는 단위 시험 16개와 실제 온프레미스 모델 호출로 확인(11-19). 운영 서버에서는 아직 돌려 보지 않음"],
        ["남은 검사", "tools/leak_check.py는 11-20에 만들었으나 baseline 흐름에 대해 돌려 본 적은 없다(운영 DB 호출 기록 점검 db 는 11-20 실행: 0건). CLAUDE.md §3의 run_lab3.py check · tools/fake_llm_server.py는 저장소에 파일이 없다. 운영 전 실행·작성 필요"],
    ], ["22%", "78%"])

    d.sec("11. 환경·배포")
    d.tbl(["항목", "내용"], [
        ["실행 환경", "Windows 10, Python 3.12(.venv-app) · TTS는 Python 3.10(.venv-tts, MeloTTS 패치·setuptools<81 필요, 가상환경을 새로 만들면 다시 적용). LangGraph Studio: langgraph.json·studio/·tools/studio_up.py(개발용, 규칙판만 등록)"],
        ["컨테이너", "Docker: interview(pgvector/pgvector:pg17, 5432), interview-redis(redis:7-alpine, 6379)"],
        ["하드웨어", "GPU GTX 1660 SUPER(STT int8_float16), 그 외 CPU(임베딩 bge-m3·TTS·표정·NLI)"],
        ["포트", "지원자 8765 · 관리자 8766 · 연습 8767 · TTS 8768(127.0.0.1만)"],
        ["미결", "카메라·마이크용 운영 HTTPS 방식(임시 터널 외 운영 도메인·프록시), 다른 네트워크 접속용 STUN/TURN(rtc.ice_servers가 비어 있어 연결이 안 되면 업로드 방식으로 대신 — 외부망 실제 시험 없음), 운영 리디렉션 URI(구글), 관리자 사이트가 올릴 모델 위치(같은 PC·별도 워커, OPEN-G6), LLM 운영 제공사·온프레미스 모델 크기"],
    ], ["16%", "84%"])

    d.sec("12. 미측정·미결 요약")
    d.ul([
        "RAG 검색 p95, 화상 질문 p95, 동시 응시 한계, 면접 1건 비용: 목표 미정·미측정.",
        "TTS 지연이 사용자 체감에 미치는 영향: 실제 면접에서 듣고 확인하는 단계.",
        "보관 기한 만료 후 원본 파기 도구, 철회자·최종 합격자 보관 기한: 결정 필요.",
        "구글 실제 연결, HTTPS, 운영 LLM 제공사: 운영 전환 전 결정·확인.",
        "표정 PAD 좌표·지표 식은 잠정 값(출처 대조 전). 표정 지표가 면접마다 크게 달라지지 않는 경향은 얼굴 인식·neutral 우세 때문으로 추정(11-19, 검증 안 함).",
        "끊김 복구의 보류 상한 5분은 임시값, 서버 보관 문항 시계 없음, 실제 카메라 분리·서버 WebRTC 재연결 미시험.",
        "지원자 쿠키 Secure 표시(운영 HTTPS 전환 때 코드 수정 필요), 운영 부하 시험(동시 응시 한계) 없음.",
    ])
    d.build(f"TRD 비기능 요구사항 — 정돌테크 AI 채용 면접 시스템 ({STAMP})")


if __name__ == "__main__":
    import sys
    if "--with-prd" in sys.argv:
        prd()
    trd_func()
    trd_nonfunc()
