"""S2 화상 면접 서브그래프 (코딩 → 화상, 10_architecture §5, RAG TRD, 면접 시스템 TRD 3.6~3.10).
rag_lab/exp/interview.py(1109p)를 PostgresSaver·DB 0024·라우터 LLM 위로 옮긴 복사본. 원본은 그대로 두고 이 파일만 고친다.

setup → generate → defend → ask(interrupt) ─┬─ q → final
                                            └─ evaluate → save → decide ─┬─ generate (다음 문항)
                                                                         └─ final → END
문항: 1번 이력서 본인 수행 확인(비기술) · 2번 결핍 가치(비기술, handoff) · 3~10번 기술(본 질문 → 꼬리 1 → 꼬리 2, 재질문, 보충 질문)
라우팅: 프롬프트에 들어간 문서·대화의 최소 tier가 1·2면 온프레미스(라우터가 assert), 3이면 외부 API. 국외 전송 동의가 없으면 전부 온프레미스.
규칙 (CLAUDE.md §1): 흐름·점수·분기는 코드, LLM은 글만. interrupt 노드(ask)에는 부작용이 없다(질문 저장은 앞 노드). 재개 값은 pydantic + phase 검사.
저장은 같은 키(session_id, item)로 덮어쓴다. applications.status는 이 그래프가 바꾸지 않는다(화상 → 종합 전이는 메인 그래프의 코드 노드).
11-09~11-11 실험실 결정(A1~P, 1109j~p)은 원본 주석 그대로 유지한다. 1109r(평가 실패 → 점수 4칸 재평가 → 보충 질문 → 미평가, 110자 끝까지)은 이 판에서 새로 더했다.
"""
import hashlib, json, operator, random, re
from typing import Annotated, Literal, TypedDict

from langgraph.graph import StateGraph, START, END
from langgraph.graph.message import add_messages
from langgraph.types import interrupt
from pydantic import BaseModel, ValidationError

from interview_app.s2.lab.text import match_scores, quote_in
from interview_app.s2.lab import fu_rules as FR
from interview_app.s2 import agent_rules as AR, rules as RL, store as ST
from interview_app.s2.lab.cfg import S as SETTINGS

PHASE_S2 = "S2"
VALUE_NAME = {"OWN": "주인의식", "COL": "협업", "INT": "정직", "CUS": "고객 중심", "GRW": "성장"}
CE_RELEVANCE = SETTINGS.get("interview.ce_relevance_min")
TOTAL = SETTINGS.get("interview.max_items")
PASS = SETTINGS.get("interview.branch.deep")
RETRY_BELOW = SETTINGS.get("interview.branch.low")
GRAPH_VERSION = SETTINGS.get("interview.graph_version")
REPEAT_DEPTH_CAP = SETTINGS.get("interview.repeat_depth_cap")
BANDS = RL.BANDS
BAND_UP, BAND_DOWN = RL.BAND_UP, RL.BAND_DOWN
KIND_NAME = RL.KIND_NAME
RETRY_REASON = {
    "low": ("지원자가 앞 질문에 충분히 답하지 못했습니다 (LLM 평가 낮은 기준 미만).",
            "1. 질문 유형을 바꾸세요. 예: 경험을 물었으면 구체적인 상황을 제시하고 어떻게 하겠는지 묻기, 상황을 제시했으면 더 작은 단위의 개념이나 첫 단계만 묻기.\n"
            "2. 범위를 좁히고 더 쉬운 말로 쓰세요. 앞 질문을 그대로 반복하지 마세요."),
    "off_target": ("답변 내용은 좋았지만 앞 질문이 묻는 핵심에 답하지 않았습니다 (질문과 답변의 관련도가 낮음).",
                   "1. 앞 질문의 핵심 하나만 골라 같은 내용을 더 좁고 분명하게 다시 물으세요. 질문 유형은 바꾸지 않아도 됩니다.\n"
                   "2. 지원자가 답변에서 말한 내용 중 질문과 이어지는 부분이 있으면 그 부분을 출발점으로 삼으세요.\n"
                   "3. 지원자를 탓하는 말투(\"질문에 답하지 않으셨는데\")를 쓰지 마세요."),
}
F1_TYPES = {"project": "ongoing", "incident": None, "open_issue": None, "test_result": None}   # 11-09 H: 장애 상세판 상태 무관
EVENT_TYPES = ("incident", "open_issue")       # 11-09 I: '사건' 단위로 한 번만 쓰는 문서 종류
TIER_NAME = {0: "기준 문서", 1: "1급", 2: "2급", 3: "공개"}
DEPTH = {"main": 0, "retry": 0, "f1": 1, "f2": 2}
FU_LEAK_RE = FR.LEAK_RE
HANDOFF_CHECK_KEYS = ("check_in_list",)
STATUS_DB = {"ok": "ok", "silent": "silent", "no_stt": "nostt", "timeout": "timeout", "quit": "quit"}
FALLBACK_Q = {"q1": "이력서에 적은 경험 중 가장 기억에 남는 일을 하나 골라, 본인이 직접 내린 결정과 그 이유를 말씀해 주시겠어요?",
              "q2": "함께 일하던 사람과 생각이 달랐던 경험을 하나 골라, 그때 어떻게 행동했는지 말씀해 주시겠어요?",
              "main": "지원하신 직무에서 직접 해결했던 기술 문제 하나를 골라, 원인을 어떻게 찾았고 어떤 선택을 했는지 말씀해 주시겠어요?",
              "retry": "방금 질문을 조금 좁혀 보겠습니다. 그 상황에서 가장 먼저 무엇을 확인하시겠어요?",
              "f1": "방금 말씀하신 방식을 트래픽이나 데이터가 열 배 많은 환경에 적용한다면 무엇이 먼저 문제가 될까요?",
              "f2": "방금 말씀하신 문제를 아직 아무도 풀지 못했다면, 어떤 실험부터 해 보시겠어요?",
              "supp": "방금 답변에서 한 부분을 조금 더 구체적으로 말씀해 주시겠어요?"}


_NL = chr(10)


def resume_text(cand):
    """LLM과 인용 검사가 보는 이력서 원문 (이름·연락처 등은 가려진 글). cand는 DB 이력서에서 만든 dict(s2/inputs.py)."""
    parts = []
    for e in cand["experiences"]:
        parts.append(f"[{e['exp_id']}] {e['title']} ({e['exp_type']}, {e['role']}, {e['start_date']}~{e['end_date'] or '현재'})" + _NL
                     + f"{e['description']}" + (f"{_NL}성과: {e['metrics']}" if e.get("metrics") else ""))
    parts.append(f"[커리어 요약] {cand['career_summary']}")
    parts.append(f"[협업 경험] {cand['collaboration']}")
    return (_NL + _NL).join(parts)


def rrf_lists(rankings, k=None):
    """순위 목록들을 RRF로 합친 청크 인덱스 목록."""
    from interview_app.s0.lab.cfg import RRF_K                    # RRF_K는 s0 lab cfg에 있다(corpus.py도 거기서 가져옴). s2 lab cfg에는 없다
    k = k or RRF_K
    score = {}
    for r in rankings:
        for pos, i in enumerate(r):
            score[i] = score.get(i, 0.0) + 1.0 / (k + pos + 1)
    return [i for i, _ in sorted(score.items(), key=lambda x: -x[1])]


def evidence_label(t, consent=None):
    """보고서 표시용. 근거 문서의 실제 tier와 LLM 경로(min_tier)를 나눠 적는다."""
    if t["kind"] == "q1":
        src = "이력서 (지원자 개인정보" + ("" if consent is None else f", 국외 전송 동의 {'있음' if consent else '없음'}") + ")"
    else:
        tiers = t.get("evidence_tiers") or {}
        src = ", ".join(f"{i} (tier {tiers.get(i, '?')} {TIER_NAME.get(tiers.get(i), '')})" for i in t["evidence_ids"]) or "-"
    route = "외부 API 가능" if t["min_tier"] >= 3 else f"사내 모델만 (tier {t['min_tier']} 포함)"
    return f"근거 {src} · 경로 {route}"


def value_names(chunks):
    """가치 코드 → 이름. TAL-02 섹션 제목(INT 정직)을 쓰고, 없으면 VALUE_NAME."""
    out = dict(VALUE_NAME)
    for c in chunks:
        if c["doc"] == "TAL-02" and c["sec"] in VALUE_NAME:
            out[c["sec"]] = c["heading"].split(" ", 1)[-1]
    return out


def talent_chunk_id(chunks, value):
    return next((c["id"] for c in chunks if c["doc"] == "TAL-02" and c["sec"] == value), f"TAL-02#{value}")


def followup_query_mode():
    return "answer"                                         # B1: 꼬리 검색 질의 = 답변 원문 (RAG-03)


def fusion_router():
    return "concepts"                                       # A1: 개념 2개 이상일 때만 RAG-Fusion (RAG-20)


def coding_source(rec):
    """C1: 반환 (질의 문장, 출처 이름). 합본 요약이 있으면 그것, 없으면 (None, 'resume')."""
    ws = ((rec or {}).get("weakness_summary") or "").strip()
    return (ws, "weakness_summary") if ws else (None, "resume")


class S(TypedDict, total=False):
    thread_id: str
    cand_id: str
    job: str
    level: str
    ct_band: str
    band_source: str                           # 11-09i: 옵션 | coding_result.interview_band | 기본값
    cur_band: str                              # 11-09j: 지금 난이도 (재질문에서 내리고 꼬리에서 올림)
    seed: int
    topics: list
    topic_i: int
    topic_seq: int
    retried: bool
    retry_of: str
    retry_lowered: bool                        # 11-09j
    retry_reason: str
    used_docs: list
    used_events: list                          # 11-09 I (상태 칸은 추가만, A5)
    graph_version: str                         # 11-09 N
    q1_source: str                             # 11-09 O: handoff | resume
    used_exps: list                            # 11-09b: 질문에 쓴 이력서 경험 ID
    next_kind: str
    cur: dict
    answer: str
    answer_meta: dict                          # 0037(추가만): {source, raw, ratio, input_ms} — 담당관 확인용, 평가는 answer만 읽는다
    status: str
    turns: list
    ended_by: str
    final: dict
    session_id: int                            # DB interview_session
    consent_api: bool                          # 국외 전송 동의(필수). false면 전부 온프레미스
    supp_of: int                               # 1109r: 보충 질문이 대신하는 원래 문항 item
    ask_ok: bool
    event_flags: Annotated[list, operator.add]
    # ---- AGENT_LEAD_S2 (추가만): 플래그가 꺼져 있으면 쓰이지 않는다. 설명은 s2/agent.py
    messages: Annotated[list, add_messages]
    ag: dict
    ag_active: bool
    ag_pending: bool
    ag_asked: bool
    ag_done: bool
    ag_fallback: bool
    ag_rule_once: bool
    ag_closed_seq: int
    ag_qid: str
    ag_docs: list
    ag_focus: str


def _q_ok(d):
    q = d.get("question")
    if not (isinstance(q, str) and len(q.strip()) >= 5):
        return "question이 비어 있음"
    return "한자(중국어)가 섞임. 한국어로만 쓰세요" if FR.HAN_RE.search(q) else None   # 11-09e


def _strip_han(x):
    if isinstance(x, str):
        return re.sub(r"\s{2,}", " ", FR.HAN_RE.sub("", x)).strip()
    if isinstance(x, dict):
        return {k: _strip_han(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_strip_han(v) for v in x]
    return x


def _has_han(x):
    return bool(FR.HAN_RE.search(json.dumps(x, ensure_ascii=False))) if x else False


class _ByApp:
    """D.cands[...]·D.handoff.get(...)·D.coding.get(...) 호출 모양을 DB 조회로 바꾸는 지연 로더(지원 건마다 한 번만 읽음)."""

    def __init__(self, fn):
        self.fn, self.cache = fn, {}

    def get(self, key, default=None):
        k = int(key)
        if k not in self.cache:
            self.cache[k] = self.fn(k)
        v = self.cache[k]
        return default if v is None else v

    def __getitem__(self, key):
        v = self.get(key)
        if v is None:
            raise KeyError(key)
        return v


class Deps:
    def __init__(self, settings, connect, chunks, searcher, router, *, cand_loader, handoff_loader, coding_loader, rubric_tech,
                 indicators, jobs, corpus_version, guard=None, cards="all"):
        self.settings, self.connect, self.corpus_version = settings, connect, corpus_version
        self.chunks, self.S, self.router = chunks, searcher, router
        self.value_name = value_names(chunks)                       # 11-09 J: TAL-02 제목의 가치 이름
        self.jdc = [c for c in chunks if c["doc"].startswith("CRT-JDC-")]         # 11-09 M: JD 요구역량 (형식 B 섹션)
        allc = [c for c in chunks if c["doc"].startswith("CRT-CARD-")]
        self.cards_mode = cards
        self.cards = [] if cards == "off" else [c for c in allc if cards == "all" or str(c.get("reviewed_by", "")).strip() not in ("", "0")]
        self.cards_total = len(allc)
        self.by_doc = {}                                            # 11-09e: 문서별 섹션 (상황/숨김 나누기)
        for c in chunks:
            self.by_doc.setdefault(c["doc"], []).append(c)
        self.public_text = " ".join(c["text"] for c in chunks if c["tier"] in (0, 3))
        self.coding = _ByApp(coding_loader)
        self.guard = guard                                          # 꼬리 질문 적합성 서브그래프 (lab/guard.py). None이면 검사 생략을 기록
        self.by_id = {c["id"]: c for c in chunks}
        self.cands = _ByApp(cand_loader)
        self.handoff = _ByApp(handoff_loader)
        self.rubric, self.indicators, self.jobs = rubric_tech, indicators, jobs

    # ---- 문서·라우팅 도우미
    def tier_of(self, ids):
        """라우팅용 최소 tier. tier 0(기준 문서)은 공개라서 3으로 본다 (11-07: '≤ 2' 비교에 0이 걸리면 안 됨)."""
        return min([self.by_id[i]["tier"] or 3 for i in ids if i in self.by_id] or [3])

    # ---- 11-09 도우미
    @staticmethod
    def stage_ok(c):
        return "2차" in (c.get("stages") or ["2차"])               # G: stages가 없는 예전 문서는 통과

    def event_of(self, cid):
        c = self.by_id.get(cid)
        if c is None or c["doc_type"] not in EVENT_TYPES:
            return None
        return c.get("paired_doc") or c["doc"]                     # 공개판(-P)과 상세판은 같은 사건

    def events_of(self, ids):
        return [e for e in (self.event_of(i) for i in ids) if e]

    def one_per_event(self, idxs, blocked=()):
        """순위를 지키며 사건마다 한 청크만 남긴다. blocked 사건은 뺀다. 빈 자리는 다음 후보가 채운다."""
        seen, out, skipped = set(blocked), [], []
        for i in idxs:
            e = self.event_of(self.chunks[i]["id"])
            if e and e in seen:
                skipped.append(self.chunks[i]["id"])
                continue
            if e:
                seen.add(e)
            out.append(i)
        return out, skipped

    def doc_id_re(self):
        """11-09b: 질문에 섞인 문서 ID(INC-TKT-08#s2, PRJ-MED-3, JDC-BE-28 …)를 찾는 식. 코퍼스의 문서 접두어로 만든다."""
        if getattr(self, "_docid", None) is None:
            pre = sorted({c["doc"].split("-")[0] for c in self.chunks} | {c["sec"].split("-")[0] for c in self.chunks if c.get("format") == "B"}
                         - {""}, key=len, reverse=True)
            pre = [p for p in pre if p.isupper() and p.isalpha() and len(p) >= 2]
            self._docid = re.compile(r"\(?(?<![A-Za-z0-9])(?:" + "|".join(map(re.escape, pre)) + r")-[A-Z0-9][A-Z0-9\-]*(?:#[A-Za-z0-9]+)?\)?")
        return self._docid

    def strip_doc_ids(self, q):
        found = self.doc_id_re().findall(q)
        if not found:
            return q, []
        out = q
        for f in found:
            out = out.replace(f, "" if f.startswith("(") and f.endswith(")") else "회사 사례")
        out = re.sub(r"\s{2,}", " ", out).replace(" ,", ",").replace(" .", ".").replace("회사 사례 의 ", "회사 사례의 ").strip()
        return out, [f.strip("()") for f in found]

    def jd_items(self, dept, level, scope=None):
        scope = scope or "trim"                              # 공고 레벨에 맞는 JD 역량만
        return [c for c in self.jdc if dept in c.get("dept", []) and (scope == "all" or not c.get("level") or level in c["level"])]

    def jd_list_text(self, dept, level):
        items = self.jd_items(dept, level)
        return "\n".join(f"- {c['sec']} {c['heading'][len(c['sec']):].strip()} (주제 {c['topic']})" for c in items) or "(없음)"

    def card_for(self, jdc_id, dept):
        """M: 카드 related에 jdc_id가 있는 카드. 같은 직군 카드를 먼저."""
        if not jdc_id:
            return [], "카드 없음"
        hit = [c for c in self.cards if jdc_id in c.get("related", [])]
        hit.sort(key=lambda c: dept not in c.get("dept", []))
        hit = hit[:2]
        if not hit:
            return [], "카드 없음"
        return [c["doc"] for c in hit], "\n\n".join(f"(card={c['doc']}) [{c['heading']}]\n{c['text']}" for c in hit)

    def evidence_text(self, ids, gen=False):
        """gen=True: 꼬리 질문 생성용(11-09e). 사내 문서 제목은 원인을 드러내므로 가리고, 출처를 말하지 말라는 표시를 붙인다."""
        out = []
        for i in ids:
            c = self.by_id.get(i)
            if c is None or c.get("disclosure") == "internal":
                continue                                            # RAG-19
            if gen and c["tier"] in (1, 2):
                out.append(f"(doc_id={i}) [비공개 자료: 질문에 '사내', '문서에 따르면' 같은 출처를 말하지 말고 상황만 일반화해서 쓸 것. "
                           f"이름·수치 금지] [{c['heading']}]\n{c['text']}")
                continue
            note = " [사내 문서: 상황만 일반화해서 쓰고 이름·수치는 쓰지 말 것]" if c.get("disclosure") == "abstract" else ""
            out.append(f"(doc_id={i}){note} [{c['title']} > {c['heading']}]\n{c['text']}")
        return "\n\n".join(out) or "(없음)"

    def views(self, ev_ids):
        return FR.split_view(self.by_doc, self.by_id, ev_ids)

    def answer_sim(self, answer, cid):
        """11-09f: 답변 ↔ 근거 청크 임베딩 코사인 (bge-m3, 정규화 벡터). 실패하면 None."""
        try:
            if not hasattr(self, "_idx"):
                self._idx = {c["id"]: i for i, c in enumerate(self.chunks)}
            v = self.S.enc.encode([answer], cache=False)[0]
            return round(float(self.S.mat[self._idx[cid]] @ v), 3)
        except Exception:
            return None

    def forbid_words(self, ids):
        return sorted({w for i in ids if i in self.by_id for w in self.by_id[i]["forbid"]})

    def flush_trace(self, thread_id):
        """호출 기록은 문항 저장 때 interview_llm_call로 쌓는다(save·final 노드). 여기서는 하지 않는다."""
        return None

    def persist_trace(self, session_id, item=None):
        """아직 저장하지 않은 LLM 호출 기록을 감사 표에 남긴다(프롬프트·답변 원문은 없음)."""
        recs = [r for r in self.router.trace if not r.get("_saved")]
        if recs:
            for r in recs:
                r.setdefault("item", item)
            with self.connect() as conn:
                ST.log_llm_calls(conn, session_id, recs)
            for r in recs:
                r["_saved"] = True

    # ---- 검색 + RAG 검증 (FR-79·80)
    def retrieve_valid(self, query, mask, n=10, blocked=()):  # 11-05f: 메타 필터 + Hybrid 상위 k (Q-27). CE 안 씀
        h = self.S.hybrid(query, mask, n=n)
        idxs, skipped = self.one_per_event(h["hybrid"], blocked)   # 11-09 I
        kept, checked = self.validate_ids(idxs[:5], mask)
        if skipped:
            checked.append({"id": "(같은 사건 제외)", "rank": 0, "kept": True, "dup_skipped": skipped})
        return kept, checked

    def validate_ids(self, idxs, mask):
        """RRF 순위 그대로. 근거가 메타 필터 조건(주제·tier·internal 제외·부서·등급·중복)을 지키는지 다시 확인한다."""
        checked = [{"id": self.chunks[i]["id"], "rank": r + 1, "kept": bool(mask[i])} for r, i in enumerate(idxs)]
        return [x["id"] for x in checked if x["kept"] and not x.get("dup_skipped")], checked


class AnswerEvent(BaseModel):
    """⏸ ask 재개 값 (지원자 답변). phase 검사 + pydantic. kind: 답변 | 무응답(silent) | 음성 인식 실패(nostt) | 시간 초과(timeout, text=말한 부분) | 중단(quit)."""
    phase: Literal["S2"]
    kind: Literal["answer", "silent", "nostt", "timeout", "quit"]
    text: str = ""
    # 0037(E-06·E-07, 추가만): 답변 출처와 확인용 기록. 평가·CE·NLI·judge는 text(확정한 글)만 읽고 아래는 읽지 않는다.
    source: Literal["voice", "text"] = "voice"                  # text = 글로 답하기(마이크 불량)
    raw_text: str | None = None                                 # 음성 인식 원본(수정했다면 text와 다름)
    edit_ratio: float | None = None                             # 수정률(공백·문장부호 제외 편집 거리 ÷ 원본 길이)
    input_ms: int | None = None                                 # 글 입력 시간(첫 입력~제출)


def build_graph(D: Deps, checkpointer=None, agent_llm=None):
    R = D.router

    def topic_turns(st):
        return [t for t in st.get("turns", []) if t.get("topic_seq") == st.get("topic_seq") and t["track"] == "tech"]

    def qtext(t):
        """11-10 1109m: 본 질문은 상황 카드(화면) + 질문(말). 평가·대화 기록·가상 지원자에는 둘을 합쳐 넘긴다."""
        return (f"[상황] {t['situation']}\n" if t.get("situation") else "") + t["question"]

    def chain_text(turns):
        return "\n".join(f"[{KIND_NAME[t['kind']]}] Q: {qtext(t)}\nA: {t['answer'] or '(무응답)'}" for t in turns) or "(없음)"

    def asked_api(st):
        """API로 보내는 프롬프트에는 tier 3 출처 질문만 넣는다 (RAG-17)."""
        return "\n".join(f"- {t['question']}" for t in st.get("turns", []) if t["min_tier"] >= 3) or "(없음)"

    # ------------------------------------------------ setup
    def setup(st: S):
        seed = int(hashlib.sha256(st["thread_id"].encode()).hexdigest(), 16) % (2 ** 31)
        cand = D.cands[st["cand_id"]]
        job = cand["job_role"]
        dept = D.jobs[job]["dept"]
        exp_q = "\n".join(e["title"] + " " + e["description"] for e in cand["experiences"])
        pool = lambda c: (c["tier"] == 3 and D.stage_ok(c) and c["doc_type"] in ("project", "incident") and c.get("disclosure") != "internal"
                          and (not c.get("dept") or dept in c["dept"]))
        rng = random.Random(seed)
        order = "rrf"                                              # F(#13): 주제 순서 = 한 번 검색해 주제별 첫 등장 순위

        def rank_topics(q, tps):
            """F(#13): 주제 구분 없이 한 번 검색 → 각 주제 문서가 처음 나온 순위. ce = 이전 방식(주제마다 CE 1위 점수, 실험 C)."""
            if order == "ce":
                sc = {}
                for tp in tps:
                    m = D.S.mask(lambda c, tp=tp: pool(c) and c["topic"] == tp)
                    hh = D.S.hybrid(q, m, n=5)
                    rr = D.S.rerank(q, hh["hybrid"][:5])
                    sc[tp] = rr[0][1] if rr and rr[0][1] is not None else 0.0
                return sorted(tps, key=lambda t: (-sc[t], rng.random()))
            hh = D.S.hybrid(q, D.S.mask(pool), n=len(D.chunks))
            first = {}
            for r, i in enumerate(hh["hybrid"]):
                first.setdefault(D.chunks[i]["topic"], r)
            return sorted(tps, key=lambda t: (first.get(t, 10 ** 6), rng.random()))

        tps = sorted({c["topic"] for c in D.chunks if pool(c)})
        if not tps:
            raise SystemExit(f"{dept} 직군에 쓸 수 있는 tier 3 본 질문 문서가 없습니다 (stages 2차, project·incident). 코퍼스를 확인하세요.")
        topics = rank_topics(exp_q, tps)
        wq, wsrc = coding_source(D.coding.get(st["cand_id"]))
        if wq and topics:                                           # C1: 3번 주제는 코딩 약점과 가장 가까운 주제
            first = rank_topics(wq, topics)[0]
            topics = [first] + [t for t in topics if t != first]
        with D.connect() as conn:                                   # 세션 1개(지원 건당), 재개하면 같은 세션
            sid = ST.create_session(conn, D.settings, int(st["cand_id"]), thread_id=st["thread_id"], corpus_version=D.corpus_version,
                                    start_band=st["ct_band"], band_source=st.get("band_source", "default"), topic_order=topics,
                                    consent_api=st.get("consent_api", True), q1_source=None)
        return {"seed": seed, "job": job, "level": cand["applied_level"], "topics": topics, "topic_i": 0, "topic_seq": 0,
                "retried": False, "used_docs": [], "used_events": [], "used_exps": [], "graph_version": AR.graph_version(D.settings), "next_kind": "q1",
                "session_id": sid,
                "cur_band": st["ct_band"],
                "turns": []}

    # ------------------------------------------------ generate
    def handoff_checks(cid):
        """O(#12): handoff '면접 확인 필요 목록'. 키 이름은 이력서 세션과 확정 전이라 몇 가지를 받는다."""
        ho = D.handoff.get(cid) or {}
        items = next((ho[k] for k in HANDOFF_CHECK_KEYS if ho.get(k)), [])
        out = []
        for x in items if isinstance(items, list) else [items]:
            if isinstance(x, str):
                out.append(x.strip())
            elif isinstance(x, dict):
                t = x.get("text") or x.get("item") or x.get("claim") or x.get("check") or ""
                ref = x.get("exp_id") or x.get("source") or ""
                out.append(f"{t} ({ref})" if ref else t)
        return [x for x in out if x]

    def gen_q1(st, cand):
        checks = handoff_checks(st["cand_id"])
        src = "handoff" if checks else "resume"
        resume = resume_text(cand)
        if checks:                                                  # 목록을 먼저 주고, 경험 ID·원문 확인용으로 이력서도 같이 준다
            resume = ("[1차 서류 평가에서 넘어온 면접 확인 필요 목록] 이 중 하나를 골라 질문하세요.\n" +
                      "\n".join(f"- {x}" for x in checks) + "\n\n" + resume)
        d, _ = R.call("q1_verify", 3, "gen:q1", validate=_q_ok, job=D.jobs[st["job"]]["name"], level=st["level"],
                      resume=resume)
        exp = next((e for e in cand["experiences"] if d and e["exp_id"] == d.get("target_exp_id")), cand["experiences"][0])
        return {"kind": "q1", "track": "nontech", "question": (d or {}).get("question") or FALLBACK_Q["q1"],
                "evidence_ids": [], "anchor": exp["description"], "min_tier": 3, "fallback": d is None,
                "meta": {"claim": (d or {}).get("claim"), "exp_id": exp["exp_id"], "q1_source": src, "checks": checks}}

    def gen_q2(st, cand):
        h = D.handoff.get(st["cand_id"]) or {}
        v = h.get("deficit_value")
        if v not in D.indicators:                                   # P: 인계 없음 → 기본 질문(협업 상황), '결핍 가치 없음' 기록
            inds = D.indicators.get("COL", [])
            return {"kind": "q2", "track": "nontech", "question": FALLBACK_Q["q2"], "evidence_ids": [], "anchor": " ".join(inds),
                    "min_tier": 3, "fallback": True, "meta": {"value": None, "deficit": "결핍 가치 없음 (1차 인계 없음)", "ref_value": "COL"}}
        inds = D.indicators[v]
        d, _ = R.call("q2_value", 3, "gen:q2", validate=_q_ok, value=v, value_name=D.value_name.get(v, VALUE_NAME.get(v, v)),
                      indicators="\n".join(f"- {x}" for x in inds), reason=h.get("deficit_reason", ""), collaboration=cand["collaboration"])
        return {"kind": "q2", "track": "nontech", "question": (d or {}).get("question") or FALLBACK_Q["q2"],
                "evidence_ids": [talent_chunk_id(D.chunks, v)], "anchor": " ".join(inds), "min_tier": 3, "fallback": d is None,
                "meta": {"value": v, "ref_value": v}}

    def gen_main(st, cand):
        topics = st["topics"]
        tp = topics[st["topic_i"] % len(topics)]
        reused = st["topic_i"] >= len(topics)
        dept, used = D.jobs[st["job"]]["dept"], set(st.get("used_docs", []))
        want_band = st.get("cur_band") or st["ct_band"]
        band = want_band
        uev = set(st.get("used_events", []))
        base_ok = lambda c: (c["tier"] == 3 and c["topic"] == tp and c.get("disclosure") != "internal" and D.stage_ok(c)
                             and c["id"] not in used and c["sec"] != "ov" and D.event_of(c["id"]) not in uev)
        is_prj = lambda c: c["doc_type"] == "project" and dept in c.get("dept", []) and band in c.get("ct_band", [])
        is_inc = lambda c: (c["doc_type"] == "incident" and c.get("status") == "resolved" and (not c.get("dept") or dept in c["dept"]))
        is_inc_b = lambda c: is_inc(c) and band in c.get("ct_band", [band])
        uexp = list(st.get("used_exps", []))
        exps = cand["experiences"]
        exp_text = "\n".join(f"[{e['exp_id']}] {e['title']} {e['description']}" for e in exps)
        wq, qsrc = coding_source(D.coding.get(st["cand_id"])) if st.get("topic_seq", 0) == 0 else (None, "resume")
        fresh = [e for e in exps if e["exp_id"] not in uexp] or exps
        query = wq or "\n".join(e["title"] + " " + e["description"] for e in fresh)   # C1 + 11-09b: 아직 안 쓴 경험으로 검색
        mains = [t for t in st.get("turns", []) if t["kind"] == "main" and t.get("evidence_ids")]
        n_inc = sum(1 for t in mains if D.by_id.get(t["evidence_ids"][0], {}).get("doc_type") == "incident")
        n_prj = len(mains) - n_inc
        if False:                                                   # 11-09b 유형 교대는 항상 켬
            plan = [("mixed", lambda c: is_prj(c) or is_inc(c))]
        else:                                                       # 11-09b: 적게 쓴 유형 먼저, 장애는 난이도 맞는 섹션 먼저
            want = "incident" if n_inc < n_prj else "project"
            prj_steps = [("project", is_prj)]
            inc_steps = [("incident", is_inc_b), ("incident_any_band", is_inc)]
            plan = prj_steps + inc_steps if want == "project" else inc_steps + prj_steps
        kept, checked, picked = [], [], None
        order = [want_band] + [b for b in (BAND_DOWN[want_band], BAND_UP[want_band], "하", "중", "상") if b != want_band]
        ag_kept = [i for i in st.get("ag_docs", []) if i in D.by_id and base_ok(D.by_id[i]) and (is_prj(D.by_id[i]) or is_inc(D.by_id[i]))]
        if ag_kept:                                                 # AGENT_LEAD_S2: 에이전트가 고른 문서가 규칙판 후보 조건(주제·공개·직군·난이도·미사용)을 지키면 그것을 씀
            kept, checked, picked, order = ag_kept[:1], [{"id": ag_kept[0], "rank": 1, "kept": True, "agent_doc": True}], "agent_doc", []
        for band in dict.fromkeys(order):                          # 11-09j: 그 난이도 문서가 없으면 아래 → 위 순서로 대체
            for name, f in plan:
                mask = D.S.mask(lambda c, f=f: base_ok(c) and f(c))
                if not mask.any():
                    continue
                kept, checked = D.retrieve_valid(query, mask, blocked=uev)
                if kept:
                    picked = name
                    break
            if kept:
                break
        if not kept:
            band = want_band
        fallback = not kept
        if fallback:                                                # PR-02: 메타데이터로 고른 개요 문서로 기본 질문
            ov = [c["id"] for c in D.chunks if c["tier"] == 3 and c["topic"] == tp and c["sec"] == "ov" and band in c.get("ct_band", [])
                  and D.stage_ok(c)]
            ev_ids = ov[:1]
        else:
            ev_ids = kept[:1]
        doc = D.by_id[ev_ids[0]] if ev_ids else None
        qtype = "company" if doc and doc["doc_type"] == "incident" else "experience"
        jd_ids = {c["sec"] for c in D.jd_items(dept, st["level"])}
        used_txt = "\n".join(f"- [{e['exp_id']}] {e['title']}" for e in exps if e["exp_id"] in uexp) or "(없음)"
        ujdc = list(dict.fromkeys((t.get("meta") or {}).get("jdc_id") for t in mains if (t.get("meta") or {}).get("jdc_id")))
        jd_name = {c["sec"]: c["heading"][len(c["sec"]):].strip() for c in D.jdc}
        used_jdc_txt = "\n".join(f"- {j} {jd_name.get(j, '')}" for j in ujdc) or "(없음)"
        d, _ = R.call("tech_main", D.tier_of(ev_ids), "gen:main", validate=_q_ok, job=D.jobs[st["job"]]["name"],
                      level=st["level"], ct_band=band, qtype=qtype, evidence=D.evidence_text(ev_ids),
                      experience=(f"[코딩 테스트에서 드러난 점] {wq}\n\n" if wq else "") + exp_text[:1800], asked=asked_api(st),
                      jd_list=D.jd_list_text(dept, st["level"]), used_exps=used_txt, used_jdcs=used_jdc_txt)
        ids_ok = {e["exp_id"] for e in exps}
        ux = [x for x in ((d or {}).get("used_exp_ids") or []) if isinstance(x, str) and x in ids_ok]
        raw = (d or {}).get("jdc_id")
        raw = raw.strip() if isinstance(raw, str) else ""
        jdc = raw if raw in jd_ids else ""                          # M: 목록 밖 ID는 버림
        sit = (d or {}).get("situation")
        sit = sit.strip() if isinstance(sit, str) and d else ""
        return {"kind": "main", "track": "tech", "topic": tp, "question": (d or {}).get("question") or FALLBACK_Q["main"], "situation": sit,
                "evidence_ids": ev_ids, "anchor": doc["text"] if doc else query[:600], "min_tier": D.tier_of(ev_ids),
                "fallback": fallback or d is None, "rag_check": checked,
                "band": band, "band_wanted": want_band,
                "meta": {"qtype": qtype, "topic_reused": reused, "query_source": qsrc, "jdc_id": jdc, "band_fallback": band != want_band,
                         "jdc_dropped": raw if raw and not jdc else "", "used_exp_ids": ux,
                         "type_pick": picked, "type_counts_before": {"project": n_prj, "incident": n_inc},
                         "reused_exp": [x for x in ux if x in uexp], "reused_jdc": jdc if jdc and jdc in ujdc else ""}}

    def gen_retry(st, cand):
        of = st.get("retry_of", "main")
        why = st.get("retry_reason", "low")
        if of == "main" and why == "low" and st.get("retry_lowered"):   # 11-09j: 낮춘 난이도의 같은 주제 새 문서로 다시 묻기
            cur = gen_main(st, cand)
            cur["kind"] = "retry"
            cur["meta"] = {**cur["meta"], "qtype_main": cur["meta"].get("qtype"), "retry_of": "main", "retry_reason": "low",
                           "retry_mode": "lower_band"}
            return cur
        base = [t for t in topic_turns(st) if t["kind"] == of][-1]          # 재질문할 대상 (본 질문 또는 꼬리 1)
        tier = min([D.tier_of(base["evidence_ids"]), base["min_tier"]] + [t["min_tier"] for t in topic_turns(st)])
        reason, method = RETRY_REASON[why]
        d, _ = R.call("tech_retry", tier, f"gen:retry:{why}", validate=_q_ok, reason=reason, method=method, question=base["question"],
                      answer=base["answer"] or "(무응답)", qtype=base["meta"].get("qtype", "followup"),
                      evidence=D.evidence_text(base["evidence_ids"]))
        return {"kind": "retry", "track": "tech", "topic": base["topic"], "question": (d or {}).get("question") or FALLBACK_Q["retry"],
                "situation": base.get("situation", "") if of == "main" else "",   # 11-10 1109m: 같은 문서로 다시 물으니 상황 카드도 그대로
                "band": st.get("cur_band") or st["ct_band"],
                "evidence_ids": base["evidence_ids"], "anchor": base["answer"] or base["question"], "min_tier": tier,
                "fallback": d is None, "meta": {"qtype": "retry", "retry_of": of, "retry_reason": why,
                                                "jdc_id": base["meta"].get("jdc_id", "")}}

    def gen_followup(st, cand, depth):
        chain = topic_turns(st)
        last = chain[-1]
        tp = last["topic"]
        a, _ = R.call("analyze_v2", last["min_tier"], f"analyze:f{depth}",
                      validate=lambda x: None if isinstance(x.get("analysis_summary"), str) and x["analysis_summary"].strip() else "analysis_summary 없음",
                      question=last["question"], answer=last["answer"])
        summary = (a or {}).get("analysis_summary") or last["answer"][:400]
        if st.get("ag_focus"):                                      # AGENT_LEAD_S2: 면접관이 짚은 초점을 분석에 덧붙임(검색 질의는 답변 원문이라 영향 없음)
            summary = f"{summary}\n[면접관이 짚은 초점] {st['ag_focus']}"
        concepts = [x.strip() for x in (a or {}).get("concepts", []) if isinstance(x, str) and x.strip()][:4]
        qmode = followup_query_mode()
        query = summary if qmode == "summary" else last["answer"]   # B1: 답변 원문 (RAG-03)
        used = set(st.get("used_docs", []))
        own = set(D.events_of([i for t in chain if t["kind"] in ("main", "retry") for i in t["evidence_ids"]]))
        blocked = set(st.get("used_events", [])) - own              # I: 이 주제 본 질문의 사건(상세판)만 다시 쓸 수 있음
        blocked |= set(D.events_of([i for t in chain if t["kind"] in ("f1", "f2") for i in t["evidence_ids"]]))   # 꼬리 체인에서 쓴 사건은 다시 안 씀
        linked = None
        if depth == 1:
            base = lambda c: (c["tier"] == 2 and c["topic"] == tp and c["doc_type"] in F1_TYPES and
                              (F1_TYPES[c["doc_type"]] is None or c.get("status") == F1_TYPES[c["doc_type"]]))
        else:
            f1docs = {D.by_id[i]["doc"] for t in chain if t["kind"] == "f1" for i in t["evidence_ids"][:1] if i in D.by_id}   # 11-09c: 첫 근거 문서
            rel = {r for c in D.chunks if c["doc"] in f1docs for r in (c.get("related") or [])}   # 11-10 1109m: 문서 전체 섹션의 연결 (1110a는 섹션별 related, 연구 연결은 주로 '남은 위험')
            base0 = lambda c: c["tier"] == 1 and c["topic"] == tp and c["doc_type"] in ("research", "project") and D.stage_ok(c)
            linked = any(base0(c) and c["doc"] in rel for c in D.chunks)
            base = (lambda c: base0(c) and c["doc"] in rel) if linked else base0
        mask = D.S.mask(lambda c: base(c) and c.get("disclosure") != "internal" and c["id"] not in used and D.stage_ok(c)
                        and D.event_of(c["id"]) not in blocked)
        dept = D.jobs[st["job"]]["dept"]                            # 11-09j: 꼬리도 지원 직무 섹션 먼저 (v3i F01 7번: FE에 임베디드 장애)
        mask_d = D.S.mask(lambda c: base(c) and c.get("disclosure") != "internal" and c["id"] not in used and D.stage_ok(c)
                          and D.event_of(c["id"]) not in blocked and (not c.get("dept") or dept in c["dept"]))
        dept_fallback = not mask_d.any()
        if not dept_fallback:
            mask = mask_d
        router = fusion_router()
        multi = False                                               # A1: 다개념 답변만 RAG-Fusion (RAG-20)
        if router == "concepts":
            multi = len(concepts) >= 2
        elif router == "top1diff" and len(concepts) >= 2:
            tops = {r[0] for r in (D.S.hybrid(cq, mask, n=1)["hybrid"] for cq in concepts) if r}
            multi = len(tops) >= 2                                  # 개념마다 1위 섹션이 다르면 다개념
        if multi:
            rrf = rrf_lists
            lists = [D.S.hybrid(q, mask, n=10)["hybrid"] for q in [query] + concepts]
            idxs, skipped = D.one_per_event(rrf(lists), blocked)   # 11-09 I
            kept, checked = D.validate_ids(idxs[:5], mask)         # 11-05f: RRF로 합친 순위 그대로
            for x in checked:
                x["fusion"] = True
            if skipped:
                checked.append({"id": "(같은 사건 제외)", "rank": 0, "kept": True, "dup_skipped": skipped})
        else:
            kept, checked = D.retrieve_valid(query, mask, blocked=blocked)
        fusion_qs = concepts if multi else []
        eval_mode = "top2"        # 11-09i: top2(지금) | gen(질문 만든 1위 문서만)
        sim_ids = kept[:2]
        cands2 = kept[:1] if eval_mode == "gen" else kept[:2]      # 평가 근거
        ev_ids = kept[:1]                                           # 11-09f: 질문에 쓰는 근거는 1위 하나
        tier = min([D.tier_of(cands2) if cands2 else 3] + [t["min_tier"] for t in chain])
        desc = ("꼬리 1 — 회사가 지금 진행 중인 프로젝트나 아직 해결하지 못한 장애 상황에 지원자의 방식을 적용해 보게 합니다." if depth == 1
                else "꼬리 2 — 회사가 연구 중인 난제에 대해 지원자가 어떻게 접근할지 묻습니다.")
        note = ("근거 문서가 없습니다. 회사 상황을 지어내지 말고 답변만 보고 한 단계 깊은 질문을 하세요." if not ev_ids
                else "근거 문서의 상황을 일반화해서 질문에 담으세요.")
        gen_ids, _ = D.views(ev_ids) if ev_ids else ([], [])     # 11-09e: 생성엔 상황만 / 11-09f: 1위 문서만
        _, full_ids = D.views(cands2) if cands2 else ([], [])      # 평가엔 1·2위 전부
        sims = {i: D.answer_sim(last["answer"], i) for i in sim_ids}
        ev_txt = D.evidence_text(gen_ids, gen=True) if ev_ids else "(없음)"
        d, _ = R.call("tech_followup", tier, f"gen:f{depth}", validate=_q_ok, depth_desc=desc, chain=chain_text(chain),
                      analysis=summary, evidence=ev_txt, fallback_note=note)
        prev_qs = [t["question"] for t in chain]
        rep = FR.repeat_score((d or {}).get("question") or "", prev_qs, last["answer"] or "") if d else None
        if rep and rep["score"] >= FR.REPEAT_Q:                     # 11-10 1109m: 앞 질문·답변을 되풀이하면 새 각도로 1회 다시 만듦 (v3l A01 5번, B01 10번)
            d2, _ = R.call("tech_followup", tier, f"gen:f{depth}:repeat", validate=_q_ok, depth_desc=desc, chain=chain_text(chain),
                           analysis=summary, evidence=ev_txt,
                           fallback_note=note + " 방금 만든 질문은 이 주제에서 이미 한 질문이나 직전 답변을 되풀이했습니다: \""
                                         + (d or {}).get("question", "")[:120] + "\". 참고 상황의 막힌 지점·가설·남은 위험에서 아직 묻지 않은 새 각도로 물으세요.")
            rep2 = FR.repeat_score((d2 or {}).get("question") or "", prev_qs, last["answer"] or "") if d2 else None
            rep = {**rep, "regenerated": True, "after": rep2}
            if d2 and rep2 and rep2["score"] < rep["score"]:
                d = d2
        fu = {"based_on": (d or {}).get("based_on", "") if isinstance((d or {}).get("based_on"), str) else "",
              "premise": (d or {}).get("premise", "") if isinstance((d or {}).get("premise"), str) else ""}
        return {"kind": f"f{depth}", "track": "tech", "topic": tp, "question": (d or {}).get("question") or FALLBACK_Q[f"f{depth}"],
                "band": st.get("cur_band") or st["ct_band"],
                "followup": fu,
                "evidence_ids": ev_ids, "anchor": last["answer"], "min_tier": tier, "fallback": not ev_ids or d is None,
                "rag_check": checked, "meta": {"analysis": summary, "concepts": concepts, "fusion": multi, "router": router,
                                             "query_mode": qmode, "fusion_queries": fusion_qs,
                                             "gen_evidence_ids": gen_ids, "eval_evidence_ids": full_ids,
                                             "answer_sim": sims, "eval_extra_ids": cands2[1:], "eval_docs": eval_mode, "dept_fallback": dept_fallback,
                                             "repeat": rep, "f2_linked": (linked if depth == 2 else None),
                                             "jdc_id": next((t["meta"].get("jdc_id", "") for t in chain if t["kind"] == "main"), "")}}

    def gen_supp(st, cand):
        """1109r: 평가 실패 문항의 보충 질문. 같은 주제·근거·난이도·깊이에서 답변 한 부분을 인용해 '조금 더 구체적으로' 묻는 코드 틀 질문(LLM 없음).
        10문항에 세지 않는다. 처음 답 + 보충 답으로 원래 문항을 평가하고, 분기도 원래 문항처럼 이어간다."""
        base = next(t for t in st["turns"] if t["item"] == st["supp_of"])
        sents = [x for x in re.split(r"(?<=[.?!])\s+", (base["answer"] or "").strip()) if x]
        good = [x for x in sents if len(x) >= 15 and not FR.HEDGE_RE.search(x)]
        quote = ((good or sents or [""])[0]).strip().rstrip(".")
        if len(quote) > 45:
            quote = quote[:45].rsplit(" ", 1)[0] + "…"
        q = (f"방금 \"{quote}\"라고 하셨는데, 그 부분을 조금 더 구체적으로 말씀해 주시겠어요?" if quote else FALLBACK_Q["supp"])
        bm = base.get("meta") or {}
        return {"kind": "supp", "track": "tech", "topic": base["topic"], "question": q, "situation": "", "band": base.get("band"),
                "band_wanted": base.get("band_wanted"), "evidence_ids": base["evidence_ids"], "anchor": base["answer"] or "",
                "min_tier": base["min_tier"], "fallback": False, "rag_check": [],
                "meta": {"qtype": "supp", "supp_of": base["item"], "jdc_id": bm.get("jdc_id", ""), "gen_evidence_ids": bm.get("gen_evidence_ids"),
                         "eval_evidence_ids": bm.get("eval_evidence_ids")}}

    def generate(st: S):
        cand = D.cands[st["cand_id"]]
        k = st["next_kind"]
        cur = {"q1": gen_q1, "q2": gen_q2, "main": gen_main, "retry": gen_retry, "supp": gen_supp}[k](st, cand) if k in ("q1", "q2", "main", "retry", "supp") \
            else gen_followup(st, cand, 1 if k == "f1" else 2)
        upd = {"cur": cur, "used_docs": list(dict.fromkeys(st.get("used_docs", []) + cur["evidence_ids"])),
               "used_events": list(dict.fromkeys(st.get("used_events", []) + D.events_of(cur["evidence_ids"])))}
        if k == "q1":
            upd["q1_source"] = cur["meta"]["q1_source"]
        new_exps = ([cur["meta"]["exp_id"]] if k == "q1" and cur["meta"].get("exp_id") else []) + \
                   (cur["meta"].get("used_exp_ids", []) if k == "main" or cur["meta"].get("retry_mode") == "lower_band" else [])
        upd["used_exps"] = list(dict.fromkeys(st.get("used_exps", []) + new_exps))
        if k == "main":
            upd["topic_seq"] = st.get("topic_seq", 0) + 1
            cur["topic_seq"] = upd["topic_seq"]
        else:
            cur["topic_seq"] = st.get("topic_seq", 0)
        D.flush_trace(st["thread_id"])
        return upd

    # ------------------------------------------------ defend (FR-77·78, RAG-18)
    def fix_forbid(cur, forbid, anchor, rec):
        """금지어가 있으면 LLM 수정 1회 → 그래도 남으면 코드로 가린다. 11-09b: 꼬리 질문도 같은 길."""
        hit0 = [w for w in forbid if w in cur["question"]]
        if hit0:
            d, _ = R.call("defend_fix", cur["min_tier"], f"defend:{cur['kind']}", validate=_q_ok,
                          issue=f"넣으면 안 되는 단어 포함: {hit0}",
                          anchor=anchor[:1200], question=cur["question"], forbid=", ".join(forbid) or "(없음)")
            q1 = (d or {}).get("question")
            if q1:
                q1, _ = D.strip_doc_ids(q1)
                rec["fixed"] = True
                if not [w for w in forbid if w in q1]:
                    cur["question"] = q1
                rec["chosen"] = "fixed" if cur["question"] == q1 else "original"
        hits = [w for w in forbid if w in cur["question"]]
        if hits:
            for w in hits:
                cur["question"] = cur["question"].replace(w, "해당 시스템")   # 11-09k: '사내'가 질문에 들어가지 않게
            rec["redacted"] = hits

    def shorten(cur, rec):
        """11-10 계정주: 말로 읽는 질문 110자 이내. 넘으면 같은 경로(tier)의 모델로 1회 줄여 쓰기, 그래도 넘으면 자르지 않고 기록만."""
        lim = FR.Q_MAX
        n0 = len(cur["question"])
        if n0 > lim:
            d, _ = R.call("q_shorten", cur["min_tier"], f"shorten:{cur['kind']}", validate=_q_ok, question=cur["question"], limit=lim)
            q1 = (d or {}).get("question")
            if q1:
                q1, _ = D.strip_doc_ids(q1)
                yn = bool(FR.WH_RE.search(cur["question"])) and not FR.WH_RE.search(q1)   # 1109o: 열린 질문이 예/아니오 질문으로 바뀜 (v3n E01 9번)
                if len(q1) < n0 and not yn:
                    cur["question"] = q1
                if yn:
                    rec["shorten_rejected"] = "예/아니오 질문으로 바뀌어 원래 질문 유지"
            rec["shortened"] = {"from": n0, "to": len(cur["question"])}

    def force_len(cur, rec, answer):
        """1109r: 110자를 끝까지 지킨다. 그래도 넘으면 꼬리는 답변 인용 안전 틀 질문, 본 질문 등은 한도를 낮춰 한 번 더 줄이고, 그래도면 기본 질문."""
        lim = FR.Q_MAX
        if len(cur["question"]) <= lim:
            return
        if cur["kind"] in ("f1", "f2"):
            cur["question"] = FR.safe_template(1 if cur["kind"] == "f1" else 2, (cur.get("followup") or {}).get("based_on", ""), answer or "")
            rec["len_forced"] = "safe_template"
            return
        lim2 = int(lim * D.settings.get("interview.shorten_second_ratio"))
        d, _ = R.call("q_shorten", cur["min_tier"], f"shorten2:{cur['kind']}", validate=_q_ok, question=cur["question"], limit=lim2)
        q1 = ((d or {}).get("question") or "").strip()
        if q1:
            q1, _ = D.strip_doc_ids(q1)
        if q1 and len(q1) <= lim:
            cur["question"], rec["len_forced"] = q1, "shorten_lower_limit"
        else:
            cur["question"], rec["len_forced"] = FALLBACK_Q.get(cur["kind"], FALLBACK_Q["main"]), "fallback_question"

    def finish_len(cur, rec, forbid, answer=""):
        force_len(cur, rec, answer)
        lim = FR.Q_MAX
        rec["q_len"] = len(cur["question"])
        rec["over_len"] = rec["q_len"] > lim
        if cur.get("situation"):                                   # 상황 카드도 문서 ID·금지어는 지움 (tier 3라 보통 없음)
            sit, _ = D.strip_doc_ids(cur["situation"])
            for w in forbid:
                sit = sit.replace(w, "해당 시스템")
            cur["situation"] = sit
            rec["sit_len"] = len(sit)
            rec["sit_over"] = len(sit) > FR.SIT_MAX

    def redact_only(cur, forbid, rec):
        """fu_check가 질문을 바꾼 뒤에도 금지어가 남지 않게 코드로만 가림 (LLM 호출 없음)."""
        hits = [w for w in forbid if w in cur["question"]]
        for w in hits:
            cur["question"] = cur["question"].replace(w, "해당 시스템")
        if hits:
            rec["redacted"] = list(dict.fromkeys((rec.get("redacted") or []) + hits))

    def defend(st: S):
        cur = dict(st["cur"])
        anchor = cur["anchor"] if cur["kind"] in ("q1", "q2", "main") else (st.get("answer") or cur["anchor"])
        forbid = D.forbid_words(cur["evidence_ids"])
        cur["question"], ids0 = D.strip_doc_ids(cur["question"])    # 11-09b: 질문 속 문서 ID는 먼저 지움
        if cur["kind"] in ("f1", "f2") and D.guard is not None and st.get("answer"):
            return guard_followup(st, cur, forbid, ids0, anchor)    # 11-05: 꼬리 질문은 NLI + 서브그래프 LLM
        q0 = cur["question"]                                     # 11-05c: CE 질문 방어 폐기 (FR-78). 금지어 검사만
        hit0 = [w for w in forbid if w in q0]
        rec = {"by": "forbid", "forbid_hits": hit0, "fixed": False}
        if ids0:
            rec["doc_ids_removed"] = ids0
        if cur["kind"] in ("f1", "f2") and D.guard is None:         # 11-09 K: NLI가 없으면 꼬리 질문 검사 생략을 기록
            fu = cur.get("followup") or {}
            rec["guard_skipped"] = "꼬리 질문 검사 생략 (NLI 없음)"
            rec["based_on_in_answer"] = quote_in(fu.get("based_on", ""), st.get("answer") or "") if fu.get("based_on") else None
        fix_forbid(cur, forbid, anchor, rec)
        shorten(cur, rec)                                           # 11-10 1109m: 줄인 뒤의 최종 문장을 점검
        if cur["kind"] in ("f1", "f2") and st.get("answer"):
            fu_check(st, cur, rec)                                  # 11-09k: 금지어 수정 뒤의 최종 문장을 점검
        redact_only(cur, forbid, rec)
        finish_len(cur, rec, forbid, st.get("answer") or "")
        cur["defense"] = rec
        D.flush_trace(st["thread_id"])
        return {"cur": cur}

    def _judge_ok(d):
        return None if isinstance(d.get("false_premise"), bool) and isinstance(d.get("reveals_doc"), bool) else "판정 값이 true/false가 아님"

    def fu_check(st, cur, rec):
        """11-09e 공개 정책 (가): 코드로 점검 → 걸리면 4B로 1회 고쳐 쓰기 → 그래도 남거나 안 바뀌면 답변 인용 틀 질문."""
        m = cur.get("meta") or {}
        gen_ids = m.get("gen_evidence_ids") or cur["evidence_ids"]
        full_ids = m.get("eval_evidence_ids") or cur["evidence_ids"]
        hidden = " ".join(D.by_id[i]["text"] for i in full_ids if i in D.by_id and FR.role(D.by_id[i]) == "hidden")
        allowed = " ".join(D.by_id[i]["text"] for i in gen_ids if i in D.by_id)
        evt = " ".join(D.by_id[i]["text"] for i in full_ids if i in D.by_id)
        ans = st.get("answer") or ""
        chk = lambda q: FR.check_question(q, ans, hidden, allowed, evt, D.public_text)
        q0 = cur["question"]
        iss = chk(q0)
        gch = (cur.get("guard") or {}).get("checks") or []
        if gch and any(c.get("verdict") == "근거 인용 없음" for c in gch) and gch[-1].get("by") == "llm":
            iss["weak_anchor"] = True                              # 11-10 1109n: 인용 확인 실패를 4B 판정이 통과시킨 꼬리 (v3m D01 6번)
        info = {"issues": iss, "by": "code"}
        if False and not iss:                                       # 비교용 4B 판정은 쓰지 않음(11-09e)   # 비교용: 예전 4B 판정
            d, _ = R.call("fu_judge", cur["min_tier"], f"fu_judge:{cur['kind']}", validate=_judge_ok,
                          answer=ans[:1500], question=q0, evidence=D.evidence_text(gen_ids, gen=True)[:1500])
            if d and (d["false_premise"] or d["reveals_doc"]):
                iss = {"llm_judge": d.get("reason", "")}
                info.update({"issues": iss, "by": "code+llm"})
        guard_bad = bool(cur.get("guard")) and not cur["guard"].get("ok", True)
        depth = 1 if cur["kind"] == "f1" else 2
        use_template = False
        if iss:
            info["q_before"] = q0
            banned = (iss.get("leak_phrase") or []) + (iss.get("hint_spans") or []) + (iss.get("secret_numbers") or [])
            d, _ = R.call("defend_fix", cur["min_tier"], f"fu_fix:{cur['kind']}", validate=_q_ok,
                          issue=(FR.issue_text(iss) or "사내 판정에서 걸림") + ". 지원자의 직전 답변에 실제로 있는 말에서 출발하고, "
                                "회사가 이미 찾은 원인·조치·수치는 알려 주지 말고 상황만 일반화해서 물으세요.",
                          anchor=ans[:1200], question=q0, forbid=", ".join(banned) or "사내, 문서에 따르면")
            q2 = (d or {}).get("question")
            if q2:
                q2, _ = D.strip_doc_ids(q2)
                iss2 = chk(q2)
                info["after_fix"] = iss2
                if q2.strip() != q0.strip() and not iss2:
                    cur["question"] = q2
                    info["fixed"] = True
                else:
                    use_template = True
            else:
                use_template = True
        elif guard_bad:
            info["guard_failed"] = True                            # NLI 2회 실패한 질문은 그대로 내보내지 않음
            use_template = True
        if use_template:
            cur["question"] = FR.safe_template(depth, (cur.get("followup") or {}).get("based_on", ""), ans)
            info["template"] = True
        rec["fu_check"] = info

    def guard_followup(st, cur, forbid, ids0=(), anchor=""):
        fu = cur.get("followup") or {}
        gids = (cur.get("meta") or {}).get("gen_evidence_ids") or cur["evidence_ids"]
        out = D.guard.invoke({"answer": st["answer"], "evidence": D.evidence_text(gids, gen=True), "tier": cur["min_tier"],
                              "cands": [{"question": cur["question"], "based_on": fu.get("based_on", ""), "premise": fu.get("premise", "")}],
                              "attempt": 0})
        res = out["result"]
        cur["question"] = res["question"]
        cur["guard"] = {"ok": res["ok"], "comment": res["comment"], "chosen": res["chosen"],
                        "checks": [{"verdict": c["check"]["verdict"], "by": c["check"]["by"], "nli": c["check"].get("nli"),
                                    "revised": c.get("revised", False)} for c in out["cands"]]}
        cur["question"], ids1 = D.strip_doc_ids(cur["question"])   # 서브그래프가 고친 질문에도 문서 ID가 있을 수 있음
        rec = {"by": "guard", "forbid_hits": [w for w in forbid if w in cur["question"]], "fixed": False}
        if list(ids0) + ids1:
            rec["doc_ids_removed"] = list(ids0) + ids1
        fix_forbid(cur, forbid, anchor or st.get("answer") or "", rec)   # 11-09b: 꼬리도 LLM 수정 1회 → 코드로 가림
        shorten(cur, rec)                                           # 11-10 1109m
        fu_check(st, cur, rec)                                      # 11-09k: 금지어 수정 뒤의 최종 문장을 점검 (전에는 순서가 반대라
        redact_only(cur, forbid, rec)                               #          가림 단어 '사내 시스템'이 점검 없이 나갔음, v3j A01 9번)
        finish_len(cur, rec, forbid, st.get("answer") or "")
        cur["defense"] = rec
        D.flush_trace(st["thread_id"])
        return {"cur": cur}

    # ------------------------------------------------ ask (interrupt, 부작용 없음)
    def ask(st: S):
        cur = st["cur"]
        raw = interrupt({"phase": PHASE_S2, "item": RL.count_items(st.get("turns", [])) + (0 if cur["kind"] == "supp" else 1), "total": TOTAL, "kind": cur["kind"],   # 보충 질문은 10문항에 세지 않는다 (item 그대로)
                         "kind_name": KIND_NAME[cur["kind"]], "track": cur["track"], "topic": cur.get("topic"),
                         "question": cur["question"], "situation": cur.get("situation", ""), "min_tier": cur["min_tier"]})
        try:
            ev = AnswerEvent.model_validate(raw)
        except ValidationError:                                     # 다른 단계 사건·틀린 형식: 무시하고 기록, 같은 질문에서 다시 대기
            phase = raw.get("phase") if isinstance(raw, dict) else None
            return {"ask_ok": False, "event_flags": [f"ask:ignored_event(phase={phase})"]}
        if ev.kind == "quit":
            return {"ask_ok": True, "ended_by": "candidate", "status": "quit"}
        if ev.kind in ("silent", "nostt"):                          # FR-76
            return {"ask_ok": True, "answer": "", "answer_meta": {}, "status": "silent" if ev.kind == "silent" else "no_stt"}
        meta = {"source": ev.source, "raw": ev.raw_text if ev.source == "voice" else None, "ratio": ev.edit_ratio if ev.source == "voice" else None,
                "input_ms": ev.input_ms if ev.source == "text" else None}
        if ev.kind == "timeout":
            return {"ask_ok": True, "answer": ev.text.strip(), "answer_meta": meta, "status": "timeout"}
        return {"ask_ok": True, "answer": ev.text.strip(), "answer_meta": meta, "status": "ok"}

    # ------------------------------------------------ evaluate
    def evaluate(st: S):
        cur, ans = st["cur"], st.get("answer", "")
        orig_cur = cur
        if cur["kind"] == "supp":                                   # 1109r: 처음 답 + 보충 답으로 원래 문항을 평가한다
            base = next(t for t in st["turns"] if t["item"] == st["supp_of"])
            ans = (base["answer"] or "") + (_NL + "[보충 질문] " + cur["question"] + _NL + "[보충 답변] " + ans if ans else "")
            cur = {**cur, "question": base["question"], "situation": base.get("situation", ""), "evidence_ids": base["evidence_ids"],
                   "meta": {**(base.get("meta") or {}), **(cur.get("meta") or {})}}
        ce_qa = D.S.pair_score(qtext(cur), ans) if ans else None
        if not ans:
            ev = {"skipped": True, "total": 0 if cur["track"] == "tech" else None, "opinion": "무응답"}
        elif cur["track"] == "nontech":
            rv = cur["meta"].get("ref_value") or cur["meta"].get("value")
            purpose = ("1번: 이력서에 적힌 경험을 본인이 직접 했는지 확인" if cur["kind"] == "q1"
                       else f"2번: 회사 가치 {rv}({D.value_name.get(rv, rv)})의 행동을 실제로 해 봤는지 확인"
                       + (" (1차 인계가 없어 기본 질문)" if not cur["meta"].get("value") else ""))
            ref = cur["anchor"] if cur["kind"] == "q1" else "\n".join(D.indicators.get(rv, []))
            d, _ = R.call("opinion", 3, f"opinion:{cur['kind']}",
                          validate=lambda x: None if isinstance(x.get("opinion"), str) and x["opinion"].strip() else "opinion 없음",
                          item_purpose=purpose, question=cur["question"], reference=ref[:1500], answer=ans)
            d = d or {"opinion": "(의견 생성 실패)", "evidence_quotes": [], "consistency": "판단 불가", "follow_check": ""}
            d["quotes_valid"] = [quote_in(q, ans) for q in d.get("evidence_quotes", []) if isinstance(q, str)]
            ev = {**d, "total": None}
        else:
            chain = [t for t in topic_turns(st)]
            tier = min([cur["min_tier"]] + [t["min_tier"] for t in chain])
            ex = "{" + ", ".join(f'"{r["key"]}": <0~{r["max"]} 정수>' for r in D.rubric) + "}"
            rub = "\n".join(f"- {r['key']} | {r['name']} ({r['max']}점): {r['desc']}" for r in D.rubric)
            card_ids, card_text = D.card_for(cur["meta"].get("jdc_id", ""), D.jobs[st["job"]]["dept"])   # M: 카드는 evaluate에서만
            prev_a = chain[-1]["answer"] if chain and cur["kind"] in ("f1", "f2", "retry") else ""
            a_rep = FR.overlap(ans, prev_a) if prev_a else None     # 11-10 1109m: 직전 답변 되풀이 (v3l A01 5번 0.78)
            sig = ([f"질문 관련성(CE) {ce_qa:.2f}"] if ce_qa is not None else []) + ([f"직전 답변과 겹침 {a_rep:.2f}"] if a_rep is not None else []) or ["측정한 신호 없음"]
            d, _ = R.call("tech_eval", tier, f"eval:{cur['kind']}",
                          validate=lambda x: None if len(match_scores(x, D.rubric)) == len(D.rubric) else "scores 키가 맞지 않음",
                          question=qtext(cur), chain=chain_text(chain), answer=ans, signals=" · ".join(sig),
                          evidence=D.evidence_text((cur.get("meta") or {}).get("eval_evidence_ids") or cur["evidence_ids"]),   # 11-09e: 평가엔 숨긴 섹션까지
                          rubric=rub, scores_example=ex, card=card_text)
            rescored = False
            if d is None:                                           # 1109r: 같은 답변을 '점수 4칸만' 짧은 프롬프트로 한 번 더 평가(지원자는 모름)
                d, _ = R.call("tech_eval_scores", tier, f"eval_scores:{cur['kind']}",
                              validate=lambda x: None if len(match_scores(x, D.rubric)) == len(D.rubric) else "scores 키가 맞지 않음",
                              question=qtext(cur), answer=ans, signals=" · ".join(sig),
                              evidence=D.evidence_text((cur.get("meta") or {}).get("eval_evidence_ids") or cur["evidence_ids"]),
                              rubric=rub, scores_example=ex)
                rescored = d is not None
            d = _strip_han(d) if d else d                           # 11-09e: 평가 문장의 한자 제거
            strengths, weaknesses = FR.eval_points(d, "strengths"), FR.eval_points(d, "weaknesses")   # 11-11 1109p (D9)
            if d and not weaknesses and d.get("weakness"):          # 예전 출력 형식도 받음
                weaknesses = [{"axis": "기타", "point": d["weakness"], "quote": ""}]
            if d and not strengths and d.get("strength"):
                strengths = [{"axis": "기타", "point": d["strength"], "quote": d.get("good_quote", "")}]
            for s in strengths:
                s["quote_ok"] = len(s["quote"].replace(" ", "")) >= 10 and quote_in(s["quote"], ans)
            m_ = cur.get("meta") or {}
            full_ids = m_.get("eval_evidence_ids") or cur["evidence_ids"]
            conf = tier <= 2                                        # D10: 꼬리 등 tier 1·2 근거로 평가한 문장만 방어 검사
            if conf:
                gen_ids = m_.get("gen_evidence_ids") or cur["evidence_ids"]
                hidden = " ".join(D.by_id[i]["text"] for i in full_ids if i in D.by_id and FR.role(D.by_id[i]) == "hidden")
                allowed = " ".join(D.by_id[i]["text"] for i in gen_ids if i in D.by_id)
                evt = " ".join(D.by_id[i]["text"] for i in full_ids if i in D.by_id)
                forbid = sorted({w for i in full_ids if i in D.by_id for w in D.by_id[i].get("forbid", [])})
            for p_ in strengths + weaknesses:
                iss = FR.point_issues(p_["point"], ans, hidden, allowed, evt, D.public_text, forbid,
                                      D.strip_doc_ids(p_["point"])[1]) if conf else {}
                if iss:
                    p_["issues"] = iss
                p_["judge_ok"] = not iss and p_.get("quote_ok", True)   # S3 judge(외부 API)로 넘겨도 되는 문장
            hit = FR.EVAL_CO_RE.search(" ".join(w["point"] for w in weaknesses)) if d else None
            co_flag = hit.group(0) if hit else None                # 11-10 1109o: 다시 평가는 끔(4B가 따르지 않음, v3n 11/11 남음) → 표시만. 약점 문장만 검사
            got = match_scores(d or {}, D.rubric)
            scores = {r["key"]: int(round(max(0, min(r["max"], got.get(r["key"], 0))))) for r in D.rubric}
            capped = None
            if a_rep is not None and a_rep >= FR.REPEAT_A and "depth" in scores:   # 11-10 1109n: 직전 답변 되풀이 → 깊이 점수 상한 (4B가 신호를 무시함, v3m F01 5번·A01 10번)
                dmax = next(r["max"] for r in D.rubric if r["key"] == "depth")
                cap = int(round(dmax * REPEAT_DEPTH_CAP))
                if scores["depth"] > cap:
                    capped = {"from": scores["depth"], "to": cap}
                    scores["depth"] = cap
            ev = {"scores": scores, "total": sum(scores.values()) if d else None, "parse_error": d is None,
                  "strengths": strengths, "weaknesses": weaknesses, "points_checked": conf,
                  "strength": strengths[0]["point"] if strengths else "", "weakness": weaknesses[0]["point"] if weaknesses else "",
                  "comment": (d or {}).get("comment", ""),
                  "good_quote": next((s["quote"] for s in strengths if s.get("quote_ok")), ""),
                  "good_quote_valid": any(s.get("quote_ok") for s in strengths) if strengths else None,
                  "jdc_id": cur["meta"].get("jdc_id", ""), "card_ids": card_ids,
                  "card_signal_met": bool(card_ids) and (d or {}).get("card_signal_met") is True
                                     and isinstance((d or {}).get("card_signal_quote"), str) and len((d or {})["card_signal_quote"].strip()) >= 10
                                     and quote_in((d or {})["card_signal_quote"], ans),   # 11-09k: 답변 인용이 실제로 있어야 인정
                  "card_signal_quote": ((d or {}).get("card_signal_quote") or "") if card_ids else "",
                  "card_signal_reason": ((d or {}).get("card_signal_reason") or "") if card_ids else "",
                  "answer_repeat": a_rep, "answer_repeat_flag": a_rep is not None and a_rep >= FR.REPEAT_A, "rescored": rescored,
                  "repeat_capped": capped, "eval_co_flag": co_flag}
        ev["ce_answer_relevance"] = None if ce_qa is None else round(ce_qa, 3)          # 참고값, 채점에 안 씀 (FR-41)
        D.flush_trace(st["thread_id"])
        return {"cur": {**orig_cur, "eval": ev}}

    # ------------------------------------------------ save
    def save(st: S):
        cur = st["cur"]
        turns = st.get("turns", [])
        item = len(turns) + 1
        turn = {**{k: v for k, v in cur.items() if k != "anchor"}, "item": item, "answer": st.get("answer", ""),
                "answer_meta": st.get("answer_meta") or {}, "status": st.get("status"), "status_db": STATUS_DB.get(st.get("status") or "ok", "ok"),
                "routes": [r["provider"] for r in R.trace if r.get("item") is None and not str(r.get("purpose", "")).startswith("agent:")],
                "evidence_tiers": {i: D.by_id[i]["tier"] for i in cur["evidence_ids"] if i in D.by_id}}   # 11-09d
        if cur["kind"] == "retry":                                  # 재질문이 다시 묻는 문항 item (DB retry_of)
            of = (cur.get("meta") or {}).get("retry_of", "main")
            base = [t for t in topic_turns(st) if t["kind"] == of]
            turn["retry_of_item"] = base[-1]["item"] if base else None
        if cur["kind"] == "supp":
            turn["supp_of"] = st["supp_of"]
        for r in R.trace:
            r.setdefault("item", item)
        by_item = {t["item"]: t for t in turns}
        with D.connect() as conn:
            ST.save_turn(conn, st["session_id"], D.corpus_version, turn, by_item=by_item)
            if cur["kind"] == "q1":
                conn.execute("UPDATE interview_session SET q1_source=%s WHERE session_id=%s", (cur["meta"].get("q1_source"), st["session_id"]))
        D.persist_trace(st["session_id"], item)
        return {"turns": turns + [turn]}

    # ------------------------------------------------ decide (3.7)
    def decide(st: S):
        return RL.decide(st, st["turns"], D.settings)               # 순수 규칙(코드): 모델 호출 없음

    # ------------------------------------------------ final (3.9)
    def final(st: S):
        turns = st.get("turns", [])
        tech = [t for t in turns if t["track"] == "tech"]
        score = RL.tech_score(turns, D.settings)                    # 점수는 코드가 계산 (보충 질문 반영, 미평가 → provisional)
        opinions = [{"item": t["item"], "kind": t["kind"], "opinion": t["eval"].get("opinion"),
                     "consistency": t["eval"].get("consistency"), "follow_check": t["eval"].get("follow_check")}
                    for t in turns if t["track"] == "nontech"]
        summary = (f"기술 점수 {score['score']}/100 (난이도·깊이 가중 {score['base']} + 카드 가산 {score['card_bonus']})"
                   + (f" · 확정 아님: 평가하지 못한 문항 {score['unmeasured']}" if score["provisional"] else "")
                   + " · 문항별 [난이도·깊이·점수]: " + ", ".join(f"{r['item']}번 {r['band']}·{r['depth']}·{r['q']}" for r in score["rows"])
                   + f" | 질문·답변 {RL.count_items(turns)}개" + (" | 지원자가 면접을 중단함" if st.get("ended_by") else ""))
        safe = True                                                # 11-09j: 총평은 API로, 사내 내용이 든 문항은 점수만 넘김

        def tr(t):
            head = f"[{t['item']}. {KIND_NAME[t['kind']]}{' ' + t['topic'] if t.get('topic') else ''}{' · 난이도 ' + t['band'] if t.get('band') else ''}]"
            if safe and t["track"] == "tech" and t["min_tier"] < 3:
                ev = t["eval"]
                return f"{head} (사내 자료 기반 문항: 질문·답변·평가 문장은 넘기지 않음) 평가: {ev.get('total')}점 {ev.get('scores', '')}"
            return (head + f"{' (질문 신뢰도 낮음: 꼬리 질문 검사 실패)' if t.get('guard') and not t['guard']['ok'] else ''} Q: {qtext(t)}\n"
                    f"A: {t['answer'] or '(무응답)'}\n평가: " +
                    (f"{t['eval'].get('total')}점, {t['eval'].get('weakness', '')}" if t["track"] == "tech" else f"의견 {t['eval'].get('opinion')}"))
        transcript = "\n\n".join(tr(t) for t in turns)
        tier = 3 if safe else min([t["min_tier"] for t in turns] or [3])   # 동의 없으면 라우터가 온프레미스로 보냄
        v_basic = lambda x: None if x.get("recommendation") in ("합격 추천", "추가 면접 필요", "불합격") else "recommendation 값 오류"
        v_full = lambda x: v_basic(x) or ("한자(중국어)가 섞임. 한국어로만 쓰세요" if _has_han(x) else None)   # 11-09e
        rep, rrec = R.call("final_v2", tier, "final", validate=v_full, score_summary=summary, transcript=transcript) if turns else (None, None)
        if turns and rep is None:
            rep, rrec = R.call("final_v2", tier, "final:retry", validate=v_basic, score_summary=summary, transcript=transcript)
        if rep and _has_han(rep):
            rep = {**_strip_han(rep), "han_removed": True}
        rag = [x for t in turns for x in (t.get("rag_check") or []) if not x.get("dup_skipped")]
        fin = {"summary": summary, "score": score, "tech_score": score["score"], "provisional": score["provisional"],
               "final_route": "safe" if safe else "min_tier", "opinions": opinions, "report": rep or {},
               "report_model": (rrec or {}).get("model"), "report_prompt_version": (rrec or {}).get("prompt_version"),
               "rag_validation": {"checked": len(rag), "kept_ratio": round(sum(x["kept"] for x in rag) / len(rag), 3) if rag else None,
                                  "method": "메타 필터 + Hybrid 상위 k (11-05, Q-27)", "note": "kept_ratio = 필터 조건 준수율 (FR-79)"},
               "routes": {p: sum(1 for r in R.trace if r["provider"] == p) for p in {r["provider"] for r in R.trace}},
               "graph_version": st.get("graph_version"), "q1_source": st.get("q1_source"), "used_events": st.get("used_events", []),
               "used_exps": st.get("used_exps", []),
               "main_types": [(t.get("meta") or {}).get("type_pick") for t in tech if t["kind"] == "main"],
               "cards": {"mode": D.cards_mode, "used": len(D.cards), "total": D.cards_total},
               "jdc": {"set": sum(1 for t in tech if (t.get("meta") or {}).get("jdc_id")), "tech_turns": len(tech),
                       "dropped": [t["meta"]["jdc_dropped"] for t in tech if (t.get("meta") or {}).get("jdc_dropped")]}}
        if st.get("ag"):                                            # AGENT_LEAD_S2: 에이전트가 한 일(결정·거절·대체 처리)은 결과 JSON에만 남음
            from interview_app.s2.agent import summary as agent_summary
            fin["agent"] = agent_summary(st)
        with D.connect() as conn:
            with conn.transaction():
                ST.save_result(conn, st["session_id"], fin)
                ST.finish_session(conn, st["session_id"], "quit" if st.get("ended_by") else "done")
        D.persist_trace(st["session_id"])
        return {"final": fin}

    g = StateGraph(S)
    for name, fn in [("setup", setup), ("generate", generate), ("defend", defend), ("ask", ask), ("evaluate", evaluate),
                     ("save", save), ("decide", decide), ("final", final)]:
        g.add_node(name, fn)
    g.add_edge(START, "setup")
    g.add_edge("setup", "generate")
    g.add_edge("generate", "defend")
    g.add_edge("defend", "ask")
    g.add_conditional_edges("ask", lambda st: "ask" if not st.get("ask_ok") else ("final" if st.get("status") == "quit" else "evaluate"),
                            ["ask", "final", "evaluate"])
    g.add_edge("evaluate", "save")
    if agent_llm is not None and AR.agent_on(D.settings):          # AGENT_LEAD_S2: 3~10번을 면접관 에이전트가 끈다. 꺼져 있으면 아래 규칙판 엣지 그대로
        from interview_app.s2.agent import Agent, make_guard
        banned_ref: list[str] = []
        A = Agent(D, D.settings, {"generate": generate, "defend": defend, "ask": ask, "evaluate": evaluate, "save": save},
                  agent_llm.model_copy(update={"guard": make_guard(banned_ref)}), banned_ref)
        for name, fn in [("a_init", A.a_init), ("interviewer", A.interviewer), ("tools", A.tool_node), ("r_decide", A.r_decide), ("a_back", A.a_back)]:
            g.add_node(name, fn)
        g.add_conditional_edges("save", A.after_save, ["a_back", "decide"])
        g.add_conditional_edges("decide", lambda st: "final" if st["next_kind"] == "end" else (
            "a_init" if (st.get("consent_api", True) and not st.get("ag_active") and RL.count_items(st["turns"]) >= 2) else "generate"),
            ["final", "a_init", "generate"])
        g.add_edge("a_init", "interviewer")
        g.add_conditional_edges("interviewer", A.route_interviewer, ["tools", "interviewer", "r_decide"])
        g.add_conditional_edges("tools", A.route_tools, ["final", "interviewer"])
        g.add_conditional_edges("r_decide", A.route_r_decide, ["generate", "final", "ask", "evaluate"])
        g.add_conditional_edges("a_back", A.route_a_back, ["final", "interviewer"])
    else:
        g.add_edge("save", "decide")
        g.add_conditional_edges("decide", lambda st: "final" if st["next_kind"] == "end" else "generate", ["final", "generate"])
    g.add_edge("final", END)
    return g.compile(checkpointer=checkpointer)


# ---------------------------------------------------------------- 조립: 입력 로드 → Deps → 그래프, 시작·재개
class GraphVersionMismatch(RuntimeError):
    pass


def build_s2_graph(settings, *, connect, router, embedder=None, reranker=None, nli=None, checkpointer=None, cards="all", agent_llm=None):
    """DB에서 코퍼스·루브릭·직무·인재상 지표를 읽어 면접 그래프를 만든다. 반환: (그래프, Deps).
    embedder=None이면 벡터 대신 대체 순위, reranker=None이면 답변 관련도(CE) 검사 없음, nli=None이면 꼬리 질문 NLI 검사 생략을 기록한다."""
    from interview_app.s0.handoff import indicators as talent_indicators
    from interview_app.s2 import inputs
    from interview_app.s2.corpus import Searcher, load_chunks
    from interview_app.s2.lab.guard import build_guard_graph
    with connect() as conn:
        chunks, mat, _model = load_chunks(conn)
        rubric = inputs.load_rubric(conn)
        job_map = inputs.jobs(conn)
        with conn.cursor() as cur:
            ind = talent_indicators(cur)
        row = conn.execute("SELECT corpus_version FROM corpus_versions WHERE is_active").fetchone()
        if row is None:
            raise RuntimeError("활성 코퍼스 판이 없습니다(corpus_versions.is_active)")
        corpus_version = row[0]
    searcher = Searcher(chunks, mat, embedder, reranker)
    guard = build_guard_graph(nli, router) if nli is not None else None

    def conn_scope(loader):
        def fn(app_id):
            with connect() as conn:
                return loader(conn, app_id)
        return fn

    D = Deps(settings, connect, chunks, searcher, router, cand_loader=conn_scope(inputs.candidate_from_db),
             handoff_loader=conn_scope(inputs.handoff_from_db), coding_loader=conn_scope(inputs.coding_from_db),
             rubric_tech=rubric, indicators=ind, jobs=job_map, corpus_version=corpus_version, guard=guard, cards=cards)
    return build_graph(D, checkpointer, agent_llm), D


def run_config(settings, application_id):
    from interview_app.graph.checkpoint import thread_config
    cfg = thread_config(f"S2-{application_id}")
    cfg["recursion_limit"] = settings.get("interview.agent.recursion_limit") if AR.agent_on(settings) else settings.get("interview.recursion_limit")
    return cfg


def start(graph, settings, D, application_id, *, consent_api=True):
    """시작 난이도 = coding_result.interview_band, 없으면 기본값(코딩 결과 없음 → 이력서로 진행)."""
    coding = D.coding.get(application_id)
    band = (coding or {}).get("interview_band")
    if band is not None and band not in BANDS:
        raise ValueError(f"interview_band 값이 상·중·하가 아닙니다: {band!r} (코딩 결과를 확인하세요)")
    init = {"thread_id": f"S2-{application_id}", "cand_id": str(application_id), "ct_band": band or settings.get("interview.start_band_default"),
            "band_source": "coding_result" if band else "default", "consent_api": consent_api,
            "graph_version": AR.graph_version(settings), "event_flags": []}
    D.router.consent = consent_api
    D.router.thread = str(application_id)
    return graph.invoke(init, run_config(settings, application_id))


def resume(graph, settings, application_id, value):
    """재개 전에 체크포인트의 graph_version을 검사한다. value는 AnswerEvent 모양(dict)."""
    from langgraph.types import Command
    cfg = run_config(settings, application_id)
    saved = graph.get_state(cfg).values.get("graph_version")
    if saved != AR.graph_version(settings):
        raise GraphVersionMismatch(f"저장된 graph_version={saved!r} ≠ 코드 {AR.graph_version(settings)!r}")
    return graph.invoke(Command(resume=value), cfg)
