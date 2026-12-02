r"""LangGraph 구조 설명 PDF 생성 (기준일 2026-11-20). 그림은 컴파일된 실제 그래프에서 뽑은 mermaid(graphs_20261120\*.mmd, 11-17판 graphs_0040 은 그대로 둠)를 쓰고, 노드 색(멈춤·LLM)만 덧입힌다.
  C:\big21\interview\.venv-app\Scripts\python.exe -X utf8 C:\big21\interview\tools\extract_graphs.py            (그래프 다시 뽑기, 먼저)
  C:\big21\interview\.venv-app\Scripts\python.exe -X utf8 C:\big21\interview\tools\build_langgraph_guide.py
mermaid 렌더링은 인터넷 없이 assets\mermaid.min.js(로컬)로 하고, PDF는 Edge headless로 만든다. 설정값은 config/settings.yaml 에서 읽는다.
"""
import re
import subprocess
from html import escape as e
from pathlib import Path

import yaml

ROOT = Path(r"C:\big21\interview")
G = ROOT / "graphs_20261120"
S = yaml.safe_load(open(ROOT / "config" / "settings.yaml", encoding="utf-8"))
NAME = "LangGraph 멀티 에이전트 구조 설명 (2026-11-20)"

CSS = """@page{size:A4;margin:14mm 13mm 16mm}*{box-sizing:border-box}body{font-family:'Malgun Gothic',sans-serif;font-size:10.5px;line-height:1.55;color:#1b1b2f;margin:0}
h1{font-size:22px;margin:0 0 2px}.sub{color:#6b6e85;margin-bottom:10px;font-size:10px}h2{font-size:15px;margin:20px 0 7px;padding:3px 0 4px;border-bottom:2px solid #3b3f8f;color:#262a4d;break-after:avoid}
h3{font-size:11.5px;margin:12px 0 4px;color:#3b3f8f;break-after:avoid}p{margin:5px 0}p.mute{color:#5d6075;font-size:10px}ul{margin:4px 0 6px;padding-left:17px}li{margin:2px 0}
table{width:100%;border-collapse:collapse;margin:6px 0 8px;table-layout:fixed;break-inside:auto}tr{break-inside:avoid}th{background:#eceefa;text-align:left;font-weight:700;color:#262a4d}
th,td{border:1px solid #c6c9df;padding:3.5px 6px;vertical-align:top;word-break:keep-all;overflow-wrap:anywhere}code{font-family:Consolas,'Malgun Gothic',monospace;font-size:9.4px;background:#f1f2fa;padding:0 3px;border-radius:3px}
pre{font-family:Consolas,'Malgun Gothic',monospace;font-size:9.4px;background:#f6f6fb;border:1px solid #dcdcee;border-radius:5px;padding:7px 9px;white-space:pre-wrap}
.note{background:#f3f0ff;border:1px solid #cfc8f5;border-radius:6px;padding:7px 11px;margin:8px 0 4px;font-size:10px}.warn{background:#fff6e5;border:1px solid #f0d49a;border-radius:6px;padding:7px 11px;margin:8px 0 4px;font-size:10px}
.fig{border:1px solid #dcdcee;border-radius:6px;padding:6px;margin:6px 0 4px;text-align:center;break-inside:avoid;background:#fff}.fig svg{max-width:100%;height:auto;max-height:165mm}.cap{color:#5d6075;font-size:9.6px;margin:0 0 8px}
.legend span{display:inline-block;padding:1px 8px;border-radius:4px;margin-right:6px;font-size:9.6px;border:1px solid #bbb}"""

H, FIGS = [], []
add = H.append
sec = lambda t: add(f"<h2>{e(t)}</h2>")          # noqa: E731
sub = lambda t: add(f"<h3>{e(t)}</h3>")          # noqa: E731
para = lambda t, cls="": add(f"<p class='{cls}'>{t}</p>")      # noqa: E731
ul = lambda items: add("<ul>" + "".join(f"<li>{t}</li>" for t in items) + "</ul>")     # noqa: E731
note = lambda t, cls="note": add(f"<div class='{cls}'>{t}</div>")                      # noqa: E731
c = lambda s: f"<code>{e(s)}</code>"             # noqa: E731


def tbl(head, rows, widths=None):
    cg = "<colgroup>" + "".join(f"<col style='width:{w}'>" for w in widths) + "</colgroup>" if widths else ""
    add("<table>" + cg + "<tr>" + "".join(f"<th>{t}</th>" for t in head) + "</tr>" + "".join("<tr>" + "".join(f"<td>{x}</td>" for x in r) + "</tr>" for r in rows) + "</table>")


def fix_mmd(src, pause=(), llm=()):
    """LangGraph가 점(.)을 \\2e 로 적은 이름을 그림용으로 고치고, 멈춤(주황)·LLM(파랑) 노드에 색을 입힌다. 노드·엣지는 그대로."""
    out = []
    for line in src.splitlines():
        m = re.match(r"^\t(\S+?)\((.*)\)(:::\w+)?$", line)
        if m and "\\2e" in m.group(1):
            line = f"\t{m.group(1).replace(chr(92) + '2e', '_')}({m.group(2).replace(chr(92) + '2e', '.')}){m.group(3) or ''}"
        else:
            line = line.replace("\\2e", "_")
        out.append(line)
    t = "\n".join(out)
    t += "\n\tclassDef pause fill:#ffe2b0,stroke:#d98a1e,stroke-width:2px\n\tclassDef llm fill:#d5e8ff,stroke:#3b82c4\n"
    if pause:
        t += "\tclass " + ",".join(x.replace(".", "_") for x in pause) + " pause;\n"
    if llm:
        t += "\tclass " + ",".join(x.replace(".", "_") for x in llm) + " llm;\n"
    return t


def fig(key, mmd, caption):
    FIGS.append((key, mmd))
    add(f"<div class='fig'><div class='mm' data-k='{key}'>그림 렌더링 중…</div></div><p class='cap'>{caption}</p>")


def gfile(name, pause=(), llm=()):
    return fix_mmd((G / f"{name}.mmd").read_text(encoding="utf-8"), pause, llm)


LEG = "<p class='legend'><span style='background:#ffe2b0'>주황 = 멈춤(⏸ 사람·사건을 기다림)</span><span style='background:#d5e8ff'>파랑 = LLM을 부르는 노드</span><span style='background:#f2f0ff'>보라 = 코드 노드(계산·검사·저장)</span> 점선 = 조건부 엣지(코드 함수가 고름)</p>"
cfg = lambda *k: __import__("functools").reduce(lambda d, x: d[x], k, S)     # noqa: E731

# ───────────────────────────────────────────────────────────── 본문
add(f"<h1>{e('LangGraph 멀티 에이전트 구조 설명')}</h1><div class='sub'>정돌 테크 AI 채용 면접 시스템 · 기준일 2026-11-20 · 그림은 컴파일된 실제 그래프에서 뽑음(graphs_20261120) · 노드·설정 이름은 소스 대조</div>")
note("<b>이 문서는</b> 이 시스템의 LangGraph가 <b>어떤 구도로, 어떤 형태로</b> 돌아가는지를 설명합니다. 먼저 결론: 이 시스템은 <b>하나의 자유로운 에이전트 군집이 아니라, 단계마다 따로 컴파일된 그래프 5개를 코드(Pipeline)가 정해진 순서로 부르는 구조</b>입니다. "
     "LLM은 각 단계 안에서 판단·글쓰기를 맡고, <b>도구를 골라 쓰는 에이전트 루프</b>는 세 곳에 있습니다 — 코딩 3번 준비 S1과 화상 면접 S2의 안쪽(외부 Claude, 플래그로 켬, 기본은 꺼짐), 그리고 면접 끝 일괄의 표정 수치 설명 affect_agent(온프레미스 Ollama, 설정으로 켬, 11-19 추가). "
     "순서·상태 변경·사람 결정·상한은 모두 코드와 DB가 쥡니다.")

sec("0. 11-17판 이후 바뀐 것")
tbl(["날짜", "변경", "어디에"], [
    ["11-19", "<b>affect_agent 추가</b> — 세 번째 에이전트. 면접 끝 일괄에서 표정 값을 계산한 다음, 온프레미스 모델이 그 수치를 글로 설명한다(OPEN-C1 계정주 (가)). S3 judge·점수와는 무관", "1·5절(표·5-4절), 그림 1·9, 7·8절"],
    ["11-19", "면접 중 끊김 복구(같은 창에서 자동 재연결, 끊긴 동안 시계 정지)는 <b>브라우저 동작이라 그래프에는 변화가 없다</b>. 재접속 1회 제한은 그대로", "6절"],
    ["11-20", "LangChain 사용 범위를 정리(langchain-core만, 전체 langchain·연동 패키지는 쓰지 않음)", "1절 표, 10절"],
    ["11-18", "실제 모델 재측정(S2 규칙판·에이전트판 시나리오당 1회)과 해석상의 한계를 추가", "9절"],
    ["11-20", "소스와 대조해 <b>바로잡은 11-17판 문장</b>: ① S2 write_question 의 kind 이름(‘retry’ → retry_narrow·retry_rephrase) ② ‘표정 분석은 에이전트가 아니라 코드 파이프라인’이라는 문장(이제 설명 글만 에이전트) ③ ‘모든 그래프가 PostgresSaver’(affect_agent는 체크포인트 없음)", "5-2절 표, 9절, 1절 표"],
    ["11-20", "그림: 기존 그래프 7개(S0·S1 규칙/에이전트·S2 규칙/에이전트·S3·공고)는 11-17판(graphs_0040)과 노드·엣지가 <b>같음을 파일 대조로 확인</b>했고, affect_agent 그림 1개를 새로 뽑았다(graphs_20261120)", "4·5절 그림"],
], ["9%", "69%", "22%"])

sec("1. 한눈에 보기")
tbl(["질문", "답"], [
    ["멀티 에이전트가 맞나?", "‘서로 다른 일을 맡은 그래프 여럿이 한 파이프라인으로 협업’하는 의미에서 맞고, 그중 도구를 골라 쓰는 <b>에이전트는 셋</b>입니다(S1 출제 · S2 면접관 · affect_agent 표정 수치 설명, 5절). 단, 에이전트끼리 자유롭게 대화하거나 서로를 호출하지 않습니다. 호출 순서는 코드(Pipeline)가 정합니다."],
    ["그래프는 몇 개?", "지원 건 단위 4개(S0 1차 서류 · S1 코딩 3번 준비 · S2 화상 면접 · S3 종합 평가) + 공고 단위 1개(순위·최종 결정) = 5개. 여기에 체크포인트 없이 한 번 도는 작은 그래프 affect_agent가 끝 일괄 안에 있습니다(5-4절). 둘 사이의 ‘안내·접속’ 대기는 그래프가 아니라 DB 쪽 코드(invite.py)."],
    ["누가 다음 단계를 고르나?", "코드. ‘S0 → 1차 결정 → 안내 → 코딩 → S1 → S2 → 끝 일괄 → S3’ 순서를 LLM이 정하게 하지 않습니다."],
    ["사람이 개입하는 곳?", "두 곳뿐 — S0의 <code>hr_screen</code>(1차 서류 결정)과 공고 그래프의 <code>hr_decide</code>(최종 합격 결정). 그래프는 여기서 멈추고(interrupt) 사람의 결정이 들어와야 이어집니다."],
    ["에이전트(도구 루프)는 어디?", "① S1·S2 안쪽의 ‘interviewer ⇄ tools’ 루프(외부 Claude, AGENT_LEAD_S1·S2 플래그를 켰을 때만) ② 면접 끝 일괄 affect_agent의 ‘agent ⇄ tools’ 루프(온프레미스 qwen3.5:4b, 표정 수치 설명 글). 그 밖에 LLM이 판단 주도인 곳: S3 judge(보고서·판정 글), 공고 순위 rank_agent(두 보고서 비교). 나머지 노드는 코드입니다."],
    ["상태는 누가 바꾸나?", "코드 노드 한 곳이, 결정·결과 저장과 같은 트랜잭션으로 바꿉니다. LLM 출력으로 상태를 바꾸지 않고, 허용 전이는 DB 트리거가 강제합니다."],
    ["끊기면?", "위 5개 그래프는 PostgresSaver 체크포인트에 진행 위치를 저장하고, 같은 thread_id로 재개합니다. State에 graph_version을 두고 재개 때 검사합니다. (affect_agent는 체크포인트 없이 한 번에 끝나는 짧은 루프라 저장하지 않습니다.)"],
    ["LangChain을 쓰나?", "<code>langchain-core</code> 1.7.7만 씁니다(메시지·도구 정의·모델 어댑터 뼈대). 전체 langchain이나 연동 패키지는 쓰지 않고, 규칙판과 메인 흐름은 LangGraph와 직접 만든 호출 코드(httpx)로 돕니다. 자세히는 10절."],
], ["22%", "78%"])

sec("2. 전체 구도")
fig("overview", """flowchart LR
  WEB["지원자·관리자 사이트(FastAPI)"] -->|사건: 지원·결정·제출·답변| PL
  subgraph PL["Pipeline — 코드 오케스트레이션 (순서를 코드가 정함)"]
    direction LR
    S0["S0 1차 서류<br/>고정 흐름"] --> H1{{"⏸ 1차 결정<br/>(사람)"}}
    H1 -->|합격| INV["안내·접속<br/>(코드, 1회용 링크)"]
    INV --> S1["S1 코딩 3번 준비<br/>규칙판 / 에이전트판"]
    S1 --> S2["S2 화상 면접 10문항<br/>규칙판 / 에이전트판"]
    S2 --> BATCH["끝 일괄<br/>(표정 분석 코드 + affect_agent 설명 글)"]
    BATCH --> S3["S3 종합 평가<br/>LLM judge + 코드 검증"]
  end
  S3 --> POST["공고 그래프<br/>순위 rank_agent"]
  POST --> H2{{"⏸ 최종 결정<br/>(사람)"}}
  DB[("Postgres 17<br/>RDB · pgvector · 체크포인트")]
  PL -.읽고 씀.- DB
  POST -.- DB
  classDef pause fill:#ffe2b0,stroke:#d98a1e,stroke-width:2px
  class H1,H2 pause""", "그림 1. 전체 개념도(손으로 그린 개요). 단계를 잇는 선은 코드가 이벤트를 받아 다음 그래프를 부르는 것이고, 각 상자 안의 노드 그림은 3·4절의 실제 그래프에서 뽑은 것입니다.")
sub("역할 분담 — 누가 무엇을 정하나")
tbl(["맡은 쪽", "하는 일", "하지 않는 일"], [
    ["사람(담당관)", "1차 합격/불합격/보류, 최종 합격/불합격/보류 — 사유와 함께", "—"],
    ["코드(Pipeline·노드·카운터)", "단계 순서, 분기 선택(조건부 엣지 함수), 계산(등급·환산 점수·gate), 검증, 저장, 상태 변경, 호출·시간 상한, 재개", "글을 쓰거나 평가 문장을 만들지 않는다"],
    ["DB(트리거·CHECK·FK)", "허용 상태 전이, 결정자·사유 필수, 마감 불변, 금지 낱말 등 규칙을 한 번 더 막는다", "—"],
    ["LLM", "요건별 평가 글, 코드 리뷰, HyDE, 문제 출제, 면접 질문·평가, 보고서 글, 순위 비교, 표정 수치 설명 글(온프레미스)", "상태를 바꾸지 않는다. 합격·불합격을 정하지 않는다. 상한을 넘지 않는다(도구·카운터가 거절)"],
    ["LLM 라우터", "프롬프트에 기밀(tier 1·2) 문서가 하나라도 있으면 온프레미스(Ollama)로만 보낸다", "프롬프트로 부탁하지 않고 코드에서 강제"],
], ["20%", "52%", "28%"])

sec("3. 그래프 5개의 구성")
tbl(["그래프", "thread_id", "시작 사건", "멈춤(⏸·대기)", "LLM을 쓰는 곳", "재귀 상한"], [
    ["S0 1차 서류", "application_id", "접수 마감 뒤 평가 시작", "hr_screen ⏸", "score(요건별 평가)", str(cfg("screening", "recursion_limit"))],
    ["S1 코딩 3번 준비", "S1-{application_id}", "코딩 1·2번 제출 완료(ct2_done)", "wait_ct2 · wait_ct_end(사건 대기)", "review_12 · hyde · critic · generate · (verify)", f"{cfg('coding', 'recursion_limit')} (에이전트판 {cfg('coding', 'agent', 'recursion_limit')})"],
    ["S2 화상 면접", "S2-{application_id}", "화상 면접 시작", "ask ⏸ (질문마다 지원자 답변 대기)", "generate · defend · evaluate · final", f"{cfg('interview', 'recursion_limit')} (에이전트판 {cfg('interview', 'agent', 'recursion_limit')})"],
    ["S3 종합 평가", "S3-{application_id}", "면접 끝 일괄 완료", "없음(멈춤 없이 끝까지)", "judge_report(judge)", str(cfg("final", "recursion_limit"))],
    ["공고 순위·최종", "posting_code", "공고 마감 + 보고서 준비", "hr_decide ⏸", "rank_next(rank_agent)", str(cfg("final", "posting_recursion_limit"))],
], ["14%", "14%", "16%", "19%", "24%", "13%"])
para("모든 그래프는 서브그래프마다 <code>recursion_limit</code>을 코드에서 명시합니다(무한 루프 방지). 안내·접속(wait_invite·wait_access)은 그래프가 아니라 DB 쪽 코드이며, 응시 링크 발급·접속·기한 만료(no_show)를 처리합니다.", "mute")
para(f"affect_agent는 위 표의 그래프가 아니라 면접 끝 일괄 안에서 한 번 도는 서브 루프입니다(thread_id·체크포인트·graph_version 없음). recursion_limit은 코드가 <code>3 × max_llm_calls + 3</code> = {3 * cfg('affect', 'agent', 'max_llm_calls') + 3}으로 명시합니다.", "mute")

sec("4. 그래프별 흐름 (컴파일된 실제 그래프)")
add(LEG)
sub("4-1. S0 — 1차 서류 (고정 흐름, 에이전트화 없음)")
fig("s0", gfile("s0", pause=("hr_screen",), llm=("score",)),
    "그림 2. S0. qualify(SQL 자격 매칭) → retrieve(BM25+벡터 검색·재정렬, application_id 필터 필수) → score(LLM이 요건별 라벨·인용·AI 결론을 씀, 점수 칸 없음) → hr_screen ⏸ → save_decision. "
    "save_decision 뒤: 합격이면 handoff(면접 확인 목록·결핍 가치를 만들고 끝), 불합격이면 끝, 보류면 다시 hr_screen. 상태 변경(screen_passed·screen_rejected)은 save_decision에서만.")
sub("4-2. S1 — 코딩 3번 준비 (규칙판)")
fig("s1r", gfile("s1_rule", pause=("wait_ct2", "S1.wait_ct_end"), llm=("S1.review_12", "S1.hyde", "S1.critic", "S1.generate")),
    "그림 3. S1 규칙판. wait_ct2(1·2번 제출 사건 대기, 제출 전에는 자기 자신으로 되돌아옴) → grade(코드: 1·2번 부분 점수 평균으로 L1~L5 등급) → review_12(LLM 코드 리뷰) → hyde → retrieve(회사 문서 Top 3) → "
    "critic(규칙이 ‘근거 없음’으로 볼 때만, 조건부) → generate(LLM 출제) → cross_verify(샌드박스 검증, 실패하면 generate로 되돌려 1회 수정) → wait_ct_end(3번 제출 대기) → finalize(결과 저장).")
sub("4-3. S2 — 화상 면접 (규칙판)")
fig("s2r", gfile("s2_rule", pause=("ask",), llm=("generate", "defend", "evaluate", "final")),
    "그림 4. S2 규칙판. setup → generate(다음 질문 생성) → defend(금지어·근거 일치·글자 수·NLI 검사 같은 방어) → ask ⏸(지원자 답변 도착까지 멈춤; 새로고침해도 같은 질문에서 재개) → evaluate(평가) → save → decide(코드: 꼬리 질문·다음 주제·종료 분기) → "
    "다시 generate 또는 final. 문항은 보충 질문을 빼고 10개에서 끝납니다.")
sub("4-4. S3 — 종합 평가")
fig("s3", gfile("s3", llm=("judge_report",)),
    "그림 5. S3. load(앞 단계 기록을 RDB에서 읽음) → checks(코드가 숫자·규칙 검사) → judge_report(LLM judge가 글을 쓰고 코드가 검증 V1~V10 뒤 저장). 이 그래프는 멈춤 없이 끝까지 가며 "
    f"judge 호출은 최대 {cfg('final', 'judge_max_calls')}회입니다. 입력에 기밀 본문이 섞였는지 assert로 막고, 감정 값은 judge 입력에 들어가지 않습니다. 보고서가 저장되면 상태가 report_ready가 됩니다.")
sub("4-5. 공고 그래프 — 순위와 최종 결정")
fig("posting", gfile("posting", pause=("hr_decide",), llm=("rank_next",)),
    "그림 6. 공고 그래프(thread_id = posting_code). rank_next(rank_agent: 결론이 recommend인 지원자만 이진 삽입으로 비교, 한 번의 비교는 A·B와 B·A 두 번 호출해 위치 편향을 막음, 자기 자신으로 되돌아와 한 명씩) → "
    "finalize(상위 후보를 인접 쌍으로 다시 비교해 확정) → hr_decide ⏸(담당관 최종 결정) → save_final_decision(상태 final_pass·final_fail). 보류는 hr_decide로 되돌아갑니다.")

sec("5. 에이전트가 되는 곳 — S1·S2 안쪽의 도구 루프, 끝 일괄의 affect_agent")
para("<b>S1·S2 플래그</b>: 환경변수 <code>AGENT_LEAD_S1=1</code>, <code>AGENT_LEAD_S2=1</code>을 켰을 때만 에이전트판이 돌고, 기본은 꺼짐(규칙판)입니다. 켜면 graph_version이 새 이름"
     f"({cfg('coding', 'agent', 'graph_version')} · {cfg('interview', 'agent', 'graph_version')})이 되어 재개 때 옛 판과 섞이지 않습니다. 바깥 순서·⏸ 두 곳·상태 변경·보안 규칙은 플래그와 무관하게 그대로입니다.")
tbl(["에이전트", "어디서 도나", "모델", "켜는 법", "도구", "체크포인트·재개"], [
    ["S1 출제", "코딩 3번 준비(S1) 안쪽", f"{cfg('coding', 'agent', 'model')} — 외부 API(지원자 코드·문서 본문은 보지 않음)", "환경변수 AGENT_LEAD_S1=1(기본 꺼짐)", "8개", f"PostgresSaver, thread S1-{{application_id}}, graph_version {cfg('coding', 'agent', 'graph_version')}"],
    ["S2 면접관", "화상 면접 3~10번(S2 안쪽)", f"{cfg('interview', 'agent', 'model')} — 외부 API(tier 1·2 원문은 보지 않음)", "환경변수 AGENT_LEAD_S2=1(기본 꺼짐)", "6개", f"PostgresSaver, thread S2-{{application_id}}, graph_version {cfg('interview', 'agent', 'graph_version')}"],
    ["affect_agent", "면접 끝 일괄 — 표정 값 계산(affect_compute) 다음", f"{cfg('llm', 'onprem_model')} — Ollama 온프레미스만(외부로 나가는 경로 없음)", f"환경변수 플래그는 없음. 설정 llm.affect_agent_route={cfg('llm', 'affect_agent_route')}일 때만, 표정 값이 저장된 면접에 한해", "4개", "없음(체크포인터 없이 한 번 돌고 끝)"],
], ["11%", "17%", "22%", "20%", "7%", "23%"])
sub("5-1. S1 에이전트판")
fig("s1a", gfile("s1_agent", pause=("wait_ct2", "S1.wait_ct_end"), llm=("interviewer",)),
    "그림 7. S1 에이전트판. grade는 여전히 코드가 정합니다. 그 뒤 a_init → interviewer(LLM, 외부 Claude) ⇄ tools(ToolNode)가 돌며 ‘무엇을 검색하고 언제 출제할지’를 에이전트가 고릅니다. "
    "시간·예산·형식 때문에 못 하면 a_rule이 남은 단계를 규칙판 노드로 대신해 S1.wait_ct_end로 이어 갑니다(대체 경로).")
tbl(["도구(8)", "하는 일 (규칙판 노드를 그대로 부름)", "코드가 막는 선"], [
    ["review_code", "1·2번 코드 리뷰", "LLM 호출 상한 카운터(coding.s1_llm_limit)"],
    ["make_hyde", "HyDE 가상 문서 만들기", "리뷰 뒤에만"],
    ["search_units", "회사 문서 검색(Top 3)", f"검색 최대 {cfg('coding', 'agent', 'search_max')}회, 문서는 tier 3·0만"],
    ["run_critic", "critic(문서 근거 점검)", "규칙이 ‘근거 없음’일 때 1회만, 이때 critic 없이 출제 불가(CT-18)"],
    ["write_problem", "3번 문제 출제", "출제 1회 + 수정 1회, 근거는 Top 3 안, 출제 프롬프트는 tier 3"],
    ["fix_problem", "검증 실패한 문제 수정", "검증 실패 뒤에만, 수정 1회"],
    ["verify_problem", "샌드박스·정답·오답 검증", "통과한 문제만 배정(DB ATTEMPT_NOT_APPROVED)"],
    ["use_fallback", "같은 등급 수집 대체 문제로 전환", "사유 필수, fallback_flags에 기록"],
], ["16%", "38%", "46%"])
sub("5-2. S2 에이전트판")
fig("s2a", gfile("s2_agent", pause=("ask",), llm=("interviewer", "generate", "defend", "evaluate", "final")),
    "그림 8. S2 에이전트판. decide 뒤 a_init → interviewer ⇄ tools 루프가 돌고, 예산·시간·형식 문제면 r_decide(규칙 결정)가 규칙판의 generate·ask·evaluate·final 경로로 넘깁니다. "
    "save 뒤 a_back이 루프로 되돌아가거나 끝냅니다. 규칙판의 노드(generate·defend·ask·evaluate·save)는 도구가 그대로 재사용하므로 DB에 남는 행의 모양이 같습니다.")
tbl(["도구(6)", "하는 일", "코드가 막는 선"], [
    ["search_evidence", "회사 문서 검색", "tier 1·2는 에이전트에게 원문을 주지 않음(문서 ID·검사 통과 글·점수만)"],
    ["write_question", "다음 질문 만들기(kind: main·f1·f2·retry_narrow·retry_rephrase·supp)", "규칙판 generate+defend 전체 방어를 통과해야 함(금지어·NLI·110자·코드 점검), 기술 문항 상한 " + str(cfg("interview", "agent", "tech_items_max"))],
    ["ask_candidate", "지원자에게 묻고 답을 받음(<b>이 도구 안에서 interrupt</b>)", "interrupt 앞에 아무것도 쓰지 않음, 재개 값은 규칙판 AnswerEvent(pydantic + phase)"],
    ["score_answer", "평가 + 저장", "점수 계산은 코드(분기 점수 deep/low는 설정)"],
    ["end_topic", "지금 주제를 닫기(더 파고들 것이 없을 때)", "답을 받지 않은 질문이 있으면 거절, 닫은 주제는 꼬리·재질문 불가. (꼬리 깊이 상한 " + str(cfg("interview", "followup_max_depth")) + "은 write_question 쪽 규칙)"],
    ["end_interview", "면접 끝내기", "문항 수를 모두 채우고 보충 질문이 필요 없을 때만 수락(check_end), 아니면 거절"],
], ["16%", "38%", "46%"])
sub("5-3. 규칙판과 에이전트판 — 누가 정하나")
tbl(["결정", "규칙판", "에이전트판", "항상 코드"], [
    ["다음 질문 종류·주제", "코드(decide·generate 규칙)", "에이전트가 도구로 고름", ""],
    ["꼬리 질문으로 갈지", "코드(점수 분기 deep/low)", "에이전트가 제안, 도구가 규칙 확인", ""],
    ["언제 끝낼지", "코드(10문항)", "에이전트가 end_interview 호출", "문항 수·깊이 상한은 도구·카운터가 강제"],
    ["검색·출제·검증 순서(S1)", "코드(고정 순서)", "에이전트가 순서를 고름", "등급·검증 통과·tier 3 근거·호출 상한"],
    ["상태 변경·저장·결정", "코드", "코드", "항상 코드"],
    ["tier 1·2 처리", "온프레미스", "에이전트는 원문을 못 봄(도구 안에서 온프레미스 처리)", "라우터가 강제"],
], ["24%", "24%", "28%", "24%"])
tbl(["상한", "S1 에이전트판", "S2 에이전트판"], [
    ["에이전트 LLM 호출", f"전체 {cfg('coding', 'agent', 'llm_total')}회", f"문항당 {cfg('interview', 'agent', 'llm_per_question')}회 · 전체 {cfg('interview', 'agent', 'llm_total')}회"],
    ["시간", f"3번 대기 상한 {cfg('coding', 'agent', 'wait_cap_s')}초(닿으면 규칙판 경로)", f"문항당 {cfg('interview', 'agent', 'seconds_per_question')}초(지원자 대기 제외)"],
    ["도구를 안 쓰고 글만 낼 때", f"다시 시킴 {cfg('coding', 'agent', 'nudge_max')}회, 넘으면 규칙판", f"다시 시킴 {cfg('interview', 'agent', 'nudge_max')}회, 넘으면 그 문항은 규칙판 방식"],
    ["recursion_limit", str(cfg("coding", "agent", "recursion_limit")), str(cfg("interview", "agent", "recursion_limit"))],
], ["26%", "37%", "37%"])
para("에이전트가 한 일은 기존 JSON 칸(coding_result.s1_trace.agent, interview_result·turn의 meta.agent)에만 남기고 새 DB 칸은 없습니다. 상세 도구 계약·예산은 「AGENTIFY_TRD.pdf」에 있습니다.", "mute")
sub("5-4. affect_agent — 표정 수치 설명 글 (면접 끝 일괄, 온프레미스)")
fig("aff", gfile("affect_agent", llm=("agent",)),
    "그림 9. affect_agent. agent(LLM, 온프레미스) ⇄ tools(ToolNode, 읽기 전용 도구 4개) → check(코드가 글을 검사). 분기 route·after_check는 모델을 부르지 않는 코드 함수입니다: 도구 호출이 있고 LLM 한도가 남았으면 tools, 아니면 check로 가고, "
    "check가 검사 실패를 알리면(사람 메시지가 붙음) 한도 안에서 agent로 되돌아가 다시 쓰게 하며 아니면 끝납니다. 이 그래프는 체크포인터 없이 컴파일되어 한 번 돌고 끝납니다(thread_id·graph_version·interrupt 없음).")
tbl(["도구(4)", "돌려주는 것 (숫자만)", "코드가 막는 선"], [
    ["interview_traits", "면접 전체 지표 5개(자신감·안정감·긴장·개방성·열정)의 평균·표준편차(0~100)", "표본 부족(low_sample) 문항은 평균에서 제외"],
    ["list_shift", f"평소(이 면접의 평균)에서 크게 벗어난 문항 — 번호·지표·값·평균·z. |z| ≥ {cfg('affect', 'list_shift_z')}(잠정값), 큰 것부터 최대 5개", "표본 부족 문항 제외. 이 도구가 돌려준 문항은 글에서 반드시 언급해야 함"],
    ["pad_traits", "면접 전체 PAD 평균(쾌·각성·지배, -1~1)", "표본 부족 문항 제외"],
    ["get_affect", "한 문항의 얼굴 7감정 평균 확률(0~1)과 지표 5개", "없는 문항이면 ITEM_NOT_FOUND 오류를 돌려줌"],
], ["16%", "52%", "32%"])
tbl(["구분", "내용"], [
    ["상한(코드 카운터)", f"도구 호출 ≤ {cfg('affect', 'agent', 'max_tool_calls')}회(병렬 호출도 합산, 넘으면 TOOL_BUDGET 오류를 에이전트에게 돌려줌) · LLM 호출 ≤ {cfg('affect', 'agent', 'max_llm_calls')}회 · recursion_limit {3 * cfg('affect', 'agent', 'max_llm_calls') + 3}. 프롬프트가 아니라 affect_agent.py 의 카운터가 막는다"],
    ["글 검사(코드, check_note)", "① 글 속 숫자는 도구가 돌려준 값만(눈금 0·100 제외) ② 금지 낱말(affect.banned_words 6개, DB CHECK와 같음) 없음 ③ 도구를 한 번은 읽음 ④ list_shift 가 돌려준 ‘벗어난 문항’을 언급. 풀이하는 말(‘의미합니다’ 등)은 프롬프트로만 막고 코드는 검사하지 않는다"],
    ["실패하면", "검사에 떨어지면 LLM 한도 안에서 사유를 알려 다시 쓰게 하고, 그래도 안 되면 글 없이 수치만 남긴다(agent_status = numbers_only). 모델 오류는 failed, 설명할 수치가 없거나 경로 설정이 onprem 이 아니면 skipped. 예외를 밖으로 내지 않는다"],
    ["어디서 부르나", "web/applicant.py finalize_affect 가 표정 값 저장(affect.finalize) 뒤에 한 번 부른다(마지막 문항 답변 뒤 백그라운드 스레드). 이미 agent_status 가 있으면 다시 돌지 않는다(행이 늘지 않음)"],
    ["무엇을 남기나(새 DB 변경 없음)", "affect_note(글·모델·prompt_version affect_agent_v1), interview_affect_run.agent_status·agent_model·agent_tool_calls·agent_llm_calls, final_report_llm_call(node affect_agent, provider ollama) — 모두 DB 0031의 칸"],
    ["다른 에이전트와 다른 점", "모델이 온프레미스뿐이고(DB CHECK: node affect_agent 는 provider ollama만), interrupt·체크포인트·graph_version이 없으며, 도구는 숫자만 돌려준다(이력서·답변·질문 글 없음). S1·S2 에이전트는 도구를 한 번에 하나만 쓰지만 affect_agent는 병렬 호출을 허용하고 합산해서 센다"],
    ["점수와의 관계", "S3 judge 입력·점수·순위·AI 결론과 무관하고 실패해도 면접 결과·S3 진행에 영향이 없다(계정주 11-19 OPEN-C1 (가): 테스트도 온프레미스). 연결: runtime.affect_agent_llm = OllamaToolChat(model=llm.onprem_model)"],
], ["22%", "78%"])

sec("6. 멈춤·재개·체크포인트")
ul([
    "<b>멈춤 = interrupt</b>. 멈추는 곳: S0 <code>hr_screen</code>(1차 결정), S1 <code>wait_ct2</code>·<code>wait_ct_end</code>(제출 사건 대기), S2 <code>ask</code>(규칙판) 또는 <code>ask_candidate</code> 도구 안(에이전트판), 공고 <code>hr_decide</code>(최종 결정). interrupt 노드에는 부작용을 두지 않습니다(생성·저장은 앞 노드).",
    "<b>재개 값에는 phase를 넣고 검사</b>합니다(HR1·CT·S2·S3 등). 재개 값은 pydantic으로 검증합니다. 엉뚱한 단계의 값은 거절됩니다.",
    "<b>체크포인트는 PostgresSaver만</b> 씁니다(Redis 금지). Redis는 로그인 실패 횟수·코드 초안·재접속 횟수 같은 보조에만 쓰고 모든 키에 TTL이 있으며, 체크포인트·State에는 쓰지 않습니다.",
    "<b>graph_version</b>을 State에 두고 재개 때 검사합니다(S0 s0-1 · S1 s1-1 · S2 1109r · S3 s3-1 · 공고 s3p-1, 에이전트판은 새 이름).",
    "<b>State 칸은 추가만</b> 합니다(이름 변경·삭제 금지). 서브그래프의 첫 노드는 RDB에서 다시 읽고, 공고 버전이 State와 다르면 flags에 남깁니다.",
    "<b>새로고침·재접속</b>: 화상 면접 start는 이미 State가 있으면 다시 시작하지 않고 기다리는 질문(⏸)을 그대로 돌려줍니다. 응시 링크는 화상 면접 중 한 번 재접속할 수 있습니다.",
    "<b>저장은 같은 키로 덮어쓰기</b>라서 재개·재시도로 노드가 다시 돌아도 행이 두 번 생기지 않습니다.",
    "<b>affect_agent는 재개 대상이 아닙니다</b>. 체크포인트가 없어 도중에 서버가 죽으면 그 면접의 설명 글만 비고(표정 수치는 먼저 저장돼 있음), 코드에서 확인한 범위에서는 자동으로 다시 돌리는 경로가 없습니다.",
    f"<b>면접 중 끊김 복구(11-19)는 그래프와 무관</b>합니다. 마이크·카메라·인터넷이 끊기면 면접 창이 켜진 채 같은 창에서 자동으로 다시 연결하고 끊긴 동안 생각·답변 시계를 멈춥니다(면접 전체에서 합쳐 {cfg('interview', 'reconnect', 'pause_budget_s')}초까지 — 임시값, 넘으면 그 문항은 기존 무응답 값(nostt)으로 제출). 브라우저(app.js)만의 동작이라 그래프·체크포인트·graph_version·재개 값 형식은 그대로이고 서버는 /exam/{{id}}/info 로 설정값만 내려줍니다. 새로고침·창 닫기 재접속 1회 제한(exam.reenter_max = {cfg('exam', 'reenter_max')})도 그대로입니다.",
])

sec("7. 안전장치")
tbl(["장치", "어디서 강제하나"], [
    ["기밀(tier 1·2)은 온프레미스로만", "LLM 라우터·도구 코드(프롬프트 속 tier를 보고 라우팅, 앞선 대화에 있었어도 온프레미스). 에이전트는 tier 1·2 원문을 보지 않음"],
    ["상한(호출·횟수·시간)", "프롬프트가 아니라 코드 카운터와 도구 안. 도구가 거절하면 거절 사유를 에이전트에게 돌려줌"],
    ["이력서·답변·코드 설명은 신뢰하지 않는 입력", "그 안의 지시문을 따르지 않음. 에이전트에게는 가린 글만 전달(답변은 " + str(cfg("interview", "agent", "answer_to_agent_chars")) + "자 이내)"],
    ["사람 결정만이 합격·불합격", "LLM 출력으로 상태 변경 불가, 상태 전이는 DB 트리거, 두 ⏸는 위치·의미 변경 금지"],
    ["감정·표정 값 분리", "점수·순위·judge 입력에서 제외(감정 값을 바꿔도 judge input_hash 동일)"],
    ["표정 설명 글(affect_agent)은 온프레미스로만", "DB CHECK(node affect_agent 는 provider ollama만) + 설정 llm.affect_agent_route + 모델 어댑터가 OLLAMA_HOST로만 호출. 도구는 숫자만 돌려주고 글은 코드가 검사(숫자 출처·금지 낱말)"],
    ["이력서 검색", "application_id 필터 없으면 오류로 멈춤. 검색은 search(질의, 필터) 하나만 사용"],
    ["기준값", "40·70, CE, NLI, gate 등은 코드에 박지 않고 설정·DB에서 읽음"],
], ["30%", "70%"])

sec("8. 지원자 한 명이 지나가는 길 (타임라인)")
tbl(["단계", "그래프·코드", "멈춤/대기", "상태(applications.status)"], [
    ["지원 제출", "Pipeline.apply(적재)", "—", "submitted"],
    ["1차 평가", "S0 qualify → retrieve → score", "hr_screen ⏸(사람)", "submitted → screen_passed / screen_rejected / (보류)"],
    ["핸드오프", "S0 handoff(합격 시)", "—", "coding_waiting"],
    ["응시 안내", "invite.py(코드): 1회용 링크 발급·메일", "wait_invite → wait_access", "invite_sent"],
    ["코딩 1·2번", "그래프 밖 채점 서버(샌드박스)", "wait_ct2(사건)", "coding"],
    ["3번 준비", "S1 grade → … → wait_ct_end → finalize", "wait_ct_end(사건)", "coding"],
    ["화상 면접", "S2 setup → … ⟲ 10문항 → final", "ask ⏸(질문마다)", "interview"],
    ["끝 일괄", "코드: 표정 분석 저장 → affect_agent(온프레미스 설명 글, 실패 시 수치만)", "—", "interview"],
    ["종합 평가", "S3 load → checks → judge_report", "—", "report_ready"],
    ["순위·최종", "공고 그래프 rank_next → finalize → hr_decide", "hr_decide ⏸(사람)", "final_pass / final_fail"],
], ["15%", "36%", "22%", "27%"])
para("기한이 지나면 invite_sent → no_show, 철회는 withdrawn으로 갑니다(배치 작업, 매일 " + f"{cfg('jobs', 'daily_hour'):02d}:{cfg('jobs', 'daily_minute'):02d}" + " Asia/Seoul).", "mute")

sec("9. 측정과 한계")
tbl(["항목", "규칙판", "에이전트판", "출처"], [
    ["S1 3번 대기 p50 / p95 (일반, 10회)", "139 / 454초", "156 / 180초", "AGENTIFY_S1_REPORT"],
    ["S1 3번 대기 p50 / p95 (낮은 통과율, 10회)", "123 / 150초", "127 / 219초 (최대 544초, 1회 상한 초과 뒤 규칙판 전환)", "AGENTIFY_S1_REPORT"],
    ["S2 면접 LLM 호출/회 (3 시나리오)", "21~26회", "50~54회", "AGENTIFY_S2_REPORT"],
    ["S2 면접 총 시간(지원자 대기 제외)", "140~434초", "193~541초", "AGENTIFY_S2_REPORT"],
    ["S2 면접 LLM 호출/회 (11-18 실제 모델 재측정, 시나리오당 1회, 온프레미스 호출 포함)", "21~30회", "51~53회", "docs/실제모델_실험_결과_2026-11-18.md"],
    ["S2 면접 총 시간 (같은 재측정)", "159~479초", "237~542초", "docs/실제모델_실험_결과_2026-11-18.md"],
    ["누출(지원자 코드·문서 본문·출제 원문이 에이전트 맥락에)", "—", "0건(시험)", "두 보고서"],
], ["38%", "20%", "26%", "16%"])
ul([
    "에이전트판은 <b>실험 플래그</b>이며 기본은 규칙판입니다. 표본이 작아(S1 10회, S2 3시나리오×3판) 기술 점수 차이는 판 사이 흔들림 범위로 보았습니다. 기본 판으로 승격할지는 정해지지 않았습니다.",
    "에이전트판은 호출 수·시간이 늘어나는 대신 ‘무엇을 물을지’의 유연성을 얻는 구조입니다. 비용 총액은 아직 집계하지 않았습니다.",
    "표정 값 계산(affect_batch·affect_compute)은 코드 파이프라인이고, 그 수치를 글로 설명하는 affect_agent만 에이전트입니다(11-19 구현). 단위 시험 16개와 실제 온프레미스 모델 호출로 확인했으나 <b>운영 서버에서 실제 면접으로는 아직 돌려 보지 않았고</b>, 이미 끝난 면접에는 소급하지 않았습니다.",
    "11-18 실제 모델 재측정에서 약한 지원자(B07)는 두 판 모두 12~14점으로 분명히 낮았지만 <b>강한 지원자(T01)와 중간 지원자(T02)는 구분되지 않았고</b>, 사람 평가자와의 일치도는 재지 못했습니다(시나리오당 1회).",
    "이 문서의 그림 2~9는 <code>tools/extract_graphs.py</code>·<code>extract_overview_graphs.py</code>가 컴파일된 실제 그래프에서 뽑은 것입니다(graphs_20261120). 그림 1은 손으로 그린 개요입니다. 그림 2~8의 그래프 7개는 11-17판(graphs_0040)과 노드·엣지가 같습니다.",
])

sec("10. LangChain 사용 범위")
para("설치돼 있고 쓰는 것은 <code>langchain-core</code> 1.7.7(그 의존 langchain-protocol 포함)뿐입니다. 전체 <code>langchain</code> 패키지와 langchain-anthropic·langchain-ollama·langchain-community 같은 연동 패키지는 설치돼 있지 않고 코드에서도 쓰지 않습니다(interview_app·tools·studio·tests의 import 를 검색해 확인, 11-20).")
tbl(["가져다 쓰는 것", "쓰는 곳", "용도"], [
    ["langchain_core.messages (AIMessage·HumanMessage·SystemMessage·ToolMessage·BaseMessage)", "s1/agent.py · s2/agent.py · affect_agent.py · llm/tool_chat.py · llm/ollama_tool_chat.py", "에이전트 대화 메시지"],
    ["langchain_core.tools (tool, InjectedToolCallId)", "s1/agent.py · s2/agent.py · affect_agent.py", "도구 정의"],
    ["langchain_core.language_models.chat_models.BaseChatModel · langchain_core.outputs (ChatResult·ChatGeneration)", "llm/tool_chat.py(AnthropicToolChat, 시험용 FakeToolChat) · llm/ollama_tool_chat.py(OllamaToolChat)", "직접 만든 모델 어댑터의 뼈대. 실제 호출은 httpx(Claude Messages API, Ollama /api/chat)"],
    ["langchain_core.utils.function_calling.convert_to_openai_tool", "두 어댑터", "도구 정의를 API가 받는 형식으로 변환"],
    ["langgraph.prebuilt (ToolNode · InjectedState)", "s1/agent.py · s2/agent.py(ToolNode·InjectedState) · affect_agent.py(ToolNode)", "도구 실행 노드·주입 인자. LangChain이 아니라 LangGraph 소속"],
], ["38%", "34%", "28%"])
ul([
    "<b>규칙판과 메인 흐름</b>(S0·S3·공고, S1·S2 규칙판)은 langchain 을 쓰지 않습니다. 다만 S1 그래프 모듈이 에이전트 모듈을 import 하므로 플래그가 꺼져 있어도 langchain-core 는 불러와집니다(규칙판 경로에서 그 코드를 쓰지는 않음).",
    "에이전트 호출 코드는 <code>BaseChatModel</code> 을 상속한 직접 만든 어댑터이며 SDK(anthropic·ollama 파이썬 패키지)는 쓰지 않습니다 — httpx 로 직접 부릅니다.",
])

# ───────────────────────────────────────────────────────────── 출력
import json as _json     # noqa: E402

html = (f"<!doctype html><html lang='ko'><head><meta charset='utf-8'><title>{e(NAME)}</title><style>{CSS}</style></head><body>" + "".join(H)
        + "<script type='application/json' id='figs'>" + _json.dumps(dict(FIGS), ensure_ascii=False).replace("</", "<\\/") + "</script>"
        + "<script src='assets/mermaid.min.js'></script><script>(async () => { const figs = JSON.parse(document.getElementById('figs').textContent);"
          "mermaid.initialize({startOnLoad: false, securityLevel: 'loose', flowchart: {useMaxWidth: true, curve: 'linear'}}); let n = 0;"
          "for (const el of document.querySelectorAll('.mm')) { try { const {svg} = await mermaid.render('g' + (n++), figs[el.dataset.k]); el.innerHTML = svg; } catch (err) { el.textContent = '그림 렌더링 실패: ' + err.message; } } document.body.dataset.done = '1'; })();</script></body></html>")
h = ROOT / f"{NAME}.html"
h.write_text(html, encoding="utf-8")
pdf = ROOT / f"{NAME}.pdf"
subprocess.run([r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "--headless", "--disable-gpu", "--no-pdf-header-footer", "--virtual-time-budget=40000", f"--print-to-pdf={pdf}", h.as_uri()],
               check=True, capture_output=True, timeout=240)
print(pdf.name, pdf.stat().st_size)
