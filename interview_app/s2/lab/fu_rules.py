"""11-09e 꼬리 질문 공개 정책 (가): 상황·제약·남은 문제는 보여 주고, 사내가 찾은 원인·후속 조치·시도·실험 결과는 숨긴다.

코퍼스는 바꾸지 않는다. 이미 있는 섹션 제목으로 역할을 나눈다. (11-10 1109l: 1110a 제목 목록 SIT_HEADS·HID_HEADS 우선)
  incident(06 상세판)   개요·현상·경과 = 상황          원인·후속(…와 원인, 원인과 후속 포함) = 숨김
  open_issue(07)        현상·남은 문제 = 상황           지금까지 시도 = 숨김
  research(04, tier 1)  가설·막힌 지점 = 상황            진행한 실험·사내 기술 보고서 = 숨김
  project·test_result   상세 설계·시험 결과 = 세부(문장은 써도 되지만 사내 수치는 숨김)
판정은 LLM이 아니라 코드가 한다(4B 판정은 16/16을 다 찍어 거르지 못했음, 11-09 v3d).
"""
import re

from interview_app.s2.lab.text import norm_ws, quote_in

HIDE_HEAD = re.compile(r"^\s*(원인|후속|지금까지|진행한|사내|개요와)")     # 1106n 제목용 (1110a에서 목록에 없는 제목만 이 식으로)
ROLE_TYPES = ("incident", "open_issue", "research")
# 11-10 (1109l): 코퍼스 1110a 섹션 제목 목록 (확장 요청 1110 4·4-2·4-3절). tier 1·2에만 적용.
#   04 연구 · 06 장애 상세판 · 07 과제 · 02 '<제품> 상세 N. <주제> — <역할>' · 03 '… — 지금까지 시도한 것' · 05 테스트 결과
SIT_HEADS = ("개요", "현상", "영향 범위", "탐지 경위", "경과", "남은 위험",                 # 06·07
             "문제 정의", "관련 연구", "가설", "막힌 지점", "한계와 남은 문제",              # 04
             "배경과 요구사항", "제약", "남은 과제",                                       # 02
             "시험 조건", "남은 질문", "남은 문제")                                        # 05 · 07(1106n)
HID_HEADS = ("초록", "방법", "진행한 실험", "실험 결과", "사내 기술 보고서",                 # 04
             "처음 세운 가설과 확인", "원인", "즉시 조치", "후속 조치", "선택하지 않은 대안",   # 06·07
             "지금까지 시도한 것", "지금까지 시도", "버린 방법",                           # 07·03 (버린 방법: 1110 작성명세 07)
             "현재 방식", "결정 이유", "운영 수치",                                         # 02
             "결과", "판단",                                                               # 05
             "개요와 원인", "원인과 후속 조치")                                            # 1106n tier 2 옛 제목
EXCL_HEADS = ("참고 문헌", "참고문헌")
_k = lambda x: re.sub(r"\s+", "", x)
_SIT, _HID, _EXC = ({_k(x) for x in t} for t in (SIT_HEADS, HID_HEADS, EXCL_HEADS))
_NUMHEAD = re.compile(r"^\s*(?:[0-9]+(?:\.[0-9]+)*[.)]?|s[0-9]+[.)]?)\s*")


def head_key(heading):
    """섹션 제목에서 역할 낱말을 꺼낸다. '— <역할>'이 있으면 그 뒤, 없으면 앞 번호를 뗀 제목 전체."""
    h = (heading or "").strip()
    keys = []
    if "—" in h:
        keys.append(_k(h.rsplit("—", 1)[1]))
    keys.append(_k(_NUMHEAD.sub("", h)))
    for k in keys:
        if k in _SIT or k in _HID or k in _EXC:
            return k
    return None
_NUM = r"\d+(?:[.,]\d+)*"
UNITS = (r"%p|%|퍼센트|ms|밀리초|초|분|시간|일|주|건|회|장|대|배|명|개|곳|점|GB|MB|KB|원|만|천|행"   # 11-09g: 하드웨어·물리 단위 추가
         r"|mAh|mA|mV|kV|kW|Wh|V|A|W|℃|°C|도|kHz|MHz|Hz|fps|km|cm|mm|m|kg|g|p")
NUM_RE = re.compile(_NUM + r"(?:\s*[~～\-–]\s*" + _NUM + r")?\s*(?:" + UNITS + r")(?![A-Za-z])")   # 11-09g: 14~17V 같은 범위
CLAUSE_RE = re.compile(r"([^.?!]{4,}?)(?:을|를|이|가|은|는)?\s*(도입|제안|제시|선택|택|사용|적용|언급|말씀|설명|고려|확인|판단|계획|구현|설계|분석|생각|보|못하|못)(?:하|해|했)?\s*"
                       r"(?:셨는데|셨지만|셨으나|셨습니다만|셨다면|신|셨던|셨고|셨을\s*때)")   # 11-09g: 보셨는데·못하셨는데
NEW_VERBS = {"확인", "판단", "계획", "구현", "설계", "분석", "생각", "보", "못하", "못"}   # 11-09g: 바꿔 말하기가 잦아 문턱을 낮춤(0.15)
WHO_RE = re.compile(r"^\s*(?:지원자(?:님)?(?:은|는|이|가|께서)?\s*)")
HEDGE_RE = re.compile(r"(?:해|다뤄|만들어|운영해)\s*본\s*적(?:은|이)?\s*없|말씀드리겠습니다|먼저\s*말씀드리|밝힙니다|추정입니다|확인이\s*필요|말씀드리기\s*어렵")
HAN_RE = re.compile(r"[一-鿿]")
WH_RE = re.compile(r"무엇|무슨|어떻게|어떤|어떠|왜|어디|언제|누구|얼마|몇|어느|방법|순서|기준|이유|설명|말씀")   # 1109o: 열린 질문 표지 (예/아니오 질문 판별)
QEND_RE = re.compile(r"(?:\?|까요|니까|나요|가요|세요|어요|아요|해요|지요|죠|ㄴ가|는가|을까|ㄹ까|십시오|주세요|궁금합니다|싶습니다|질문드립니다|부탁드립니다)\s*[.!]?\s*$")   # 11-10 1109n: 물음으로 끝나는지
EVAL_CO_RE = re.compile(r"사내\s*(?:문서|자료|사례)|회사의|회사가\s*(?:선택|택한|찾은|정한)|회사\s*(?:사례|후속|조치|문서|연구|핵심)|근거\s*문서|문서에\s*따르면|버린\s*방법|실제\s*원인은")   # 1109o: 약점(weakness) 문장에만 적용   # '선택하지 않은 대안'만은 일반 지적(대안 비교 없음)이라 제외   # 1109n: 회사 기준 감점 표현
LEAK_RE = re.compile(r"(?:사내|회사\s*내부|내부)\s*(?:의\s*)?(?:사례|연구|문서|기록|자료|과제|프로젝트|실험|경험|회고|설계|보고서|에서)"
                     r"|(?:저희|우리)\s*(?:회사|팀|사내)\s*(?:에서는|에서도|에서|의 사례)"
                     r"|사내|근거\s*문서|참고\s*상황|문서의\s*사례|문서\s*속|문서(?:에|에서)\s*(?:제시된|따르면|나온|명시된|적힌|있는|언급된|말한|다룬)|(?:원칙|설계)에\s*따라|(?:보고서|문서)에서\s*(?:언급|제시)")


from interview_app.s2.lab.cfg import Q_MAX, REPEAT_A, REPEAT_Q, SIT_MAX   # 설정 한 곳 (질문 길이·상황 카드·반복 문턱)


def grams3(x):
    x = re.sub(r"\s+", "", x or "")
    return {x[i:i + 3] for i in range(len(x) - 2)}


def overlap(a, b):
    """a의 3글자 조각 중 b에도 있는 비율 (0~1)."""
    A = grams3(a)
    return round(len(A & grams3(b)) / len(A), 3) if A else 0.0


def repeat_score(q, prev_questions, last_answer):
    """꼬리 질문 반복 점수 = 같은 주제 앞 질문들과의 겹침 최대 + 직전 답변과의 겹침."""
    pq = max([overlap(q, x) for x in prev_questions] or [0.0])
    pa = overlap(q, last_answer)
    return {"prev_q": pq, "prev_a": pa, "score": round(pq + pa, 3)}


def role(c):
    """public(tier 0·3) | situation(질문 생성에 씀) | hidden(평가에만) | exclude(참고 문헌: 검색·질문·평가 제외) | detail(목록 밖 제목)."""
    if c["tier"] not in (1, 2):
        return "public"
    k = head_key(c["heading"])
    if k in _EXC:
        return "exclude"
    if k in _HID:
        return "hidden"
    if k in _SIT:
        return "situation"
    if c["doc_type"] in ROLE_TYPES:                             # 목록 밖 제목: 1106n 규칙 그대로
        return "hidden" if HIDE_HEAD.match(c["heading"]) else "situation"
    return "detail"


def split_view(chunks_by_doc, by_id, ev_ids):
    """질문 생성용(상황만)과 평가용(전부) 근거 ID. 숨김 섹션이 뽑히면 같은 문서의 상황 섹션으로 바꾼다."""
    gen, full = [], []
    for i in ev_ids:
        c = by_id.get(i)
        if c is None:
            continue
        secs = chunks_by_doc.get(c["doc"], [c])
        if role(c) == "exclude":
            continue
        if role(c) == "hidden":
            gen += [s["id"] for s in secs if role(s) == "situation"]
        else:
            gen.append(i)
        full += [i] + [s["id"] for s in secs if role(s) == "hidden"]
    dd = lambda xs: list(dict.fromkeys(xs))
    return dd(gen), dd(full)


def hint_spans(q, answer, hidden_text, allowed_text, n=8):
    """질문에 숨김 섹션 문장이 그대로 들어갔는지. 답변이나 공개해도 되는 부분에 있는 말은 제외."""
    qn, hn, an, al = (norm_ws(x or "") for x in (q, hidden_text, answer, allowed_text))
    out, i = [], 0
    while i + n <= len(qn):
        g = qn[i:i + n]
        if g in hn and g not in an and g not in al:
            j = i + n
            while j < len(qn) and qn[i:j + 1] in hn and qn[i:j + 1] not in al:
                j += 1
            out.append(qn[i:j].strip())
            i = j
        else:
            i += 1
    return [s for s in out if len(s.replace(" ", "")) >= 7]


def secret_numbers(q, answer, evidence_text, public_text):
    ns = lambda x: re.sub(r"\s+", "", x or "")                 # 11-09h: "3,000 명"과 "3,000명"을 같게 봄
    an, ev, pub = (ns(x) for x in (answer, evidence_text, public_text))
    return [m.group(0) for m in NUM_RE.finditer(q or "")
            if ns(m.group(0)) in ev and ns(m.group(0)) not in an and ns(m.group(0)) not in pub]


def premise_clauses(q, answer, min_cover=None, min_cover_new=None):
    from interview_app.s2.lab.cfg import PREMISE_COVER, PREMISE_COVER_NEW
    min_cover = PREMISE_COVER if min_cover is None else min_cover
    min_cover_new = PREMISE_COVER_NEW if min_cover_new is None else min_cover_new
    """'지원자는 ~을 도입하셨는데'처럼 지원자에게 돌린 말이 답변에 실제로 있는지 (3글자 조각 겹침)."""
    a = re.sub(r"\s+", "", answer or "")
    bad = []
    for m in CLAUSE_RE.finditer(q or ""):
        key = WHO_RE.sub("", m.group(1)).strip(" ,")
        key = re.split(r"(?:는데|지만|으나|고|며),\s*", key)[-1]
        k = re.sub(r"\s+", "", key)
        if len(k) < 4:
            continue
        grams = [k[x:x + 3] for x in range(len(k) - 2)]
        cover = sum(g in a for g in grams) / len(grams)
        if cover < (min_cover_new if m.group(2) in NEW_VERBS else min_cover):
            bad.append((key[:60], round(cover, 2)))
    return bad


def check_question(q, answer, hidden_text, allowed_text, evidence_text, public_text):
    issues = {}
    lp = LEAK_RE.findall(q or "")
    if lp:
        issues["leak_phrase"] = lp
    hs = hint_spans(q, answer, hidden_text, allowed_text)
    if hs:
        issues["hint_spans"] = hs
    sn = secret_numbers(q, answer, evidence_text, public_text)
    if sn:
        issues["secret_numbers"] = sn
    pc = premise_clauses(q, answer)
    if pc:
        issues["premise"] = pc
    if HAN_RE.search(q or ""):
        issues["han"] = True
    if q and not QEND_RE.search(q.strip()):                    # 11-10 1109n: v3m A01 10번 "…해결되지 않은 문제입니다."
        issues["not_question"] = True
    return issues


AXES = ("이해", "설명", "역량")   # 11-11 1109p: 질문 이해 · 문제 해결 설명 · 회사·프로젝트에 필요한 역량


def eval_points(d, key):
    """평가 출력의 strengths / weaknesses 목록을 [{axis, point, quote}]로 맞춘다. 문자열·빈 값도 받는다."""
    out = []
    for x in (d or {}).get(key) or []:
        if isinstance(x, str):
            x = {"point": x}
        if not isinstance(x, dict) or not str(x.get("point") or "").strip():
            continue
        ax = str(x.get("axis") or "").strip()
        out.append({"axis": ax if ax in AXES else "기타", "point": str(x["point"]).strip(),
                    "quote": str(x.get("quote") or "").strip()})
    return out[:5]


def point_issues(text, answer, hidden_text, allowed_text, evidence_text, public_text, forbid, doc_ids):
    """D10 (11-11 계정주): 꼬리(tier 1·2) 평가 문장을 S3 judge(외부 API)에 넘기기 전 방어 검사.
    공개 제품명은 허용, 내부 시스템·고객사 이름(forbid)과 tier 1·2에만 있는 내용(숨김 문장·사내 수치)·출처 표현은 뺀다."""
    iss = {}
    fw = [w for w in forbid if w and w in (text or "")]
    if fw:
        iss["forbid"] = fw
    if doc_ids:
        iss["doc_id"] = doc_ids
    hs = hint_spans(text, answer, hidden_text, allowed_text)
    if hs:
        iss["hint_spans"] = hs
    sn = secret_numbers(text, answer, evidence_text, public_text)
    if sn:
        iss["secret_numbers"] = sn
    co = EVAL_CO_RE.search(text or "") or LEAK_RE.search(text or "")
    if co:
        iss["source_ref"] = co.group(0)
    return iss


def safe_template(depth, based_on, answer):
    """고쳐도 안 되면 답변 문장을 인용하는 안전한 꼬리 질문 (사내 문서 내용 없음)."""
    if based_on and quote_in(based_on, answer):
        quote = based_on
    else:                                                      # 11-09h: "해 본 적이 없어서…" 같은 머리말은 인용하지 않음
        sents = [x for x in re.split(r"(?<=[.?!])\s+", (answer or "").strip()) if x]
        good = [x for x in sents if len(x) >= 15 and not HEDGE_RE.search(x)]
        quote = (good or sents or [""])[0]
    quote = quote.strip().rstrip(".")
    if len(quote) > 45:
        quote = quote[:45].rsplit(" ", 1)[0] + "…"
    if depth == 1:                                             # 11-10 1109m: 다음 꼬리 영역(실패 대응)을 미리 묻지 않음, 110자 이내
        return f"방금 \"{quote}\"라고 하셨는데, 그렇게 판단한 근거와 그것을 확인할 방법은 무엇인가요?"
    return f"방금 \"{quote}\"라고 하셨는데, 그 판단이 맞는지 어떤 실험으로 확인하시겠습니까?"


def issue_text(issues):
    parts = []
    if issues.get("leak_phrase"):
        parts.append(f"사내 문서를 가리키는 표현 {issues['leak_phrase']}")
    if issues.get("hint_spans"):
        parts.append("사내가 찾은 원인·조치를 알려 주는 표현: " + " / ".join(f"\"{s}\"" for s in issues["hint_spans"][:4]))
    if issues.get("secret_numbers"):
        parts.append(f"사내 수치 {issues['secret_numbers'][:5]}")
    if issues.get("premise"):
        parts.append("지원자가 답변에서 하지 않은 말을 한 것처럼 씀: " + " / ".join(f"\"{k}\"" for k, _ in issues["premise"][:3]))
    if issues.get("han"):
        parts.append("한자(중국어)가 섞임")
    if issues.get("not_question"):
        parts.append("물음으로 끝나지 않음(평서문)")
    if issues.get("weak_anchor"):
        parts.append("직전 답변 문장에서 출발하지 않음(근거 인용 없음을 LLM 판정이 통과시킴)")
    return "; ".join(parts)
