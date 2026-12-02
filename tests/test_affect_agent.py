"""affect_agent(표정 수치 설명 글, FR-04b)와 온프레미스 도구 호출 모델. 모델은 모두 가짜(FakeToolChat·MockTransport) — 실제 Ollama를 부르지 않는다.
DB 시험은 S0_TEST_URL 필요."""
import json
import re
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from conftest import needs_db
from interview_app import affect as AFF
from interview_app import affect_agent as AA
from interview_app.config import load_settings
from interview_app.db import connect
from interview_app.llm.ollama_tool_chat import OllamaToolChat, to_ollama
from interview_app.llm.providers import LLMError
from interview_app.llm.tool_chat import FakeToolChat
from test_affect_rtc import HAPPY, Cfg, _consent, _session

S = load_settings()
ROOT = Path(__file__).resolve().parents[1]
SCARED = {"angry": 0.0, "disgust": 0.0, "fear": 0.7, "happy": 0.0, "sad": 0.2, "surprise": 0.1, "neutral": 0.0}
ITEMS = tuple(range(1, 9))


def call(*names, args=None):
    return AIMessage(content="", tool_calls=[{"name": n, "args": (args or {}).get(n, {}), "id": f"c_{n}_{i}", "type": "tool_call"} for i, n in enumerate(names)])


def tool_results(messages) -> dict:
    out = {}
    for m in messages:
        if isinstance(m, ToolMessage):
            try:
                out[m.name] = json.loads(m.content)
            except ValueError:
                out[m.name] = m.content
    return out


def good_note(messages) -> AIMessage:
    t = tool_results(messages)
    v = t["interview_traits"]["지표"]["자신감"]["평균"]
    shifted = (t.get("list_shift") or {}).get("벗어난 문항") or []
    extra = f" {shifted[0]['문항']}번 문항의 {shifted[0]['지표']} 값은 {shifted[0]['값']}입니다." if shifted else ""
    return AIMessage(content=f"이 면접에서 자신감 평균은 {v}입니다.{extra} 표정 기반 참고 수치이며 평가에는 쓰이지 않습니다.")


def note_without_item(messages) -> AIMessage:
    v = tool_results(messages)["interview_traits"]["지표"]["자신감"]["평균"]
    return AIMessage(content=f"자신감 평균은 {v}입니다. 평소에서 크게 벗어난 문항은 없습니다.")


def scripted(*steps):
    """steps[n] = n번째 LLM 호출의 답(AIMessage 또는 messages→AIMessage). 마지막 것을 반복."""
    n = {"i": 0}

    def script(messages):
        s = steps[min(n["i"], len(steps) - 1)]
        n["i"] += 1
        ai = s(messages) if callable(s) else s
        return AIMessage(content=ai.content, tool_calls=list(ai.tool_calls))             # 실제 모델처럼 호출마다 새 메시지(같은 객체를 재사용하면 LangGraph가 같은 ID로 덮어쓴다)
    return script


@pytest.fixture
def done_session(conn, new_app):
    """동의 + 켜짐 → done 인 면접 하나(문항 8개, 5번만 평소와 다른 표정 → list_shift에 잡힌다)."""
    AFF.seed_pad(conn, S)
    a = new_app("T01_kim"); sid = _session(conn, a, ITEMS); _consent(conn, a, True)
    res = {i: {"frames": 6, "found": 6, "mean": SCARED if i == 5 else HAPPY} for i in ITEMS}
    assert AFF.finalize(conn, S, a, res) == "done"
    return a, sid


def run(s0_db_url, app, llm, settings=S):
    return AA.run_affect_agent(lambda: connect(s0_db_url), settings, app, llm)


def run_row(conn, sid):
    return conn.execute("SELECT agent_status, agent_model, agent_tool_calls, agent_llm_calls FROM interview_affect_run WHERE session_id=%s", (sid,)).fetchone()


# ── 검사(순수 코드) ──
NUMS = {61.2, 5.1, 2.3, 4.0}


def chk(text, items=frozenset({4}), banned=("거짓", "의도"), reads=1):
    return AA.check_note(text, numbers=NUMS | AA._STATIC_OK, items=set(items), banned=list(banned), tool_reads=reads)


def test_check_note_accepts_only_tool_numbers_and_listed_items():
    assert chk("자신감 평균은 61.2이고 표준편차는 5.1입니다. 4번 문항에서 z가 2.3입니다. 지표 5개를 봤습니다.") is None
    assert chk("자신감 평균은 61입니다.") is None                         # 도구 값의 정수 반올림은 같은 값으로 본다
    assert chk("자신감 평균은 63.0입니다.") == "NUMBER_NOT_FROM_TOOL"
    assert chk("7번 문항이 눈에 띕니다.") == "NUMBER_NOT_FROM_TOOL"      # 도구가 돌려주지 않은 문항
    assert chk("문항 4에서 달랐습니다.") is None
    assert chk("0~100 눈금에서 61.2입니다.") is None
    # 평소에서 벗어난 문항이 있으면 글에 그 번호가 나와야 한다(있는 것을 '없다'고 쓰는 오류)
    assert AA.check_note("자신감 평균은 61.2입니다.", numbers=NUMS, items={4}, banned=[], tool_reads=1, shifted={4}) == "SHIFT_NOT_MENTIONED"
    assert AA.check_note("4번 문항이 벗어났고 평균은 61.2입니다.", numbers=NUMS, items={4}, banned=[], tool_reads=1, shifted={4}) is None
    assert AA.check_note("자신감 평균은 61.2입니다.", numbers=NUMS, items=set(), banned=[], tool_reads=1, shifted=set()) is None


def test_check_note_rejects_empty_banned_words_and_unread_notes():
    assert chk("") == "EMPTY" and chk("   ") == "EMPTY"
    assert chk("자신감 61.2", reads=0) == "NO_TOOL_READ"
    assert chk("상대의 의도가 느껴집니다. 61.2") == "BANNED_WORD"
    assert chk("거짓 같지 않습니다") == "BANNED_WORD"


def test_numbers_in_collects_nested_numbers_but_not_booleans():
    assert AA.numbers_in({"a": 1, "b": {"c": [2.5, True]}, "d": "x"}) == {1.0, 2.5}


# ── 온프레미스 도구 호출 모델 ──
def test_ollama_tool_chat_sends_tools_and_parses_tool_calls_without_network():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"], seen["body"] = str(req.url), json.loads(req.content)
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "",
                                                       "tool_calls": [{"function": {"name": "interview_traits", "arguments": {}}}]},
                                         "prompt_eval_count": 11, "eval_count": 3})
    llm = OllamaToolChat(model="qwen3.5:4b", host="http://ollama.test", client=httpx.Client(transport=httpx.MockTransport(handler)))
    ag = AA.AffectAgent(lambda: None, S, 1, llm)
    ai = ag.llm.bind_tools(ag.tools).invoke([SystemMessage(content="s"), HumanMessage(content="u")])
    assert seen["url"] == "http://ollama.test/api/chat"                                 # 온프레미스 주소로만 간다
    assert seen["body"]["think"] is False and seen["body"]["options"]["temperature"] == 0 and seen["body"]["stream"] is False
    assert {t["function"]["name"] for t in seen["body"]["tools"]} == {"interview_traits", "list_shift", "pad_traits", "get_affect"}
    assert ai.tool_calls[0]["name"] == "interview_traits" and ai.tool_calls[0]["args"] == {} and ai.tool_calls[0]["id"]
    assert ai.usage_metadata["input_tokens"] == 11 and ai.usage_metadata["output_tokens"] == 3


def test_ollama_tool_chat_turns_http_failures_into_llm_error():
    def boom(req):
        raise httpx.ConnectError("down")
    with pytest.raises(LLMError):
        OllamaToolChat(model="m", client=httpx.Client(transport=httpx.MockTransport(boom))).invoke([HumanMessage(content="x")])
    with pytest.raises(LLMError):
        OllamaToolChat(model="m", client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))).invoke([HumanMessage(content="x")])


def test_to_ollama_keeps_tool_call_and_tool_result_pairs():
    ai = AIMessage(content="", tool_calls=[{"name": "list_shift", "args": {}, "id": "1", "type": "tool_call"}])
    out = to_ollama([SystemMessage(content="s"), HumanMessage(content="u"), ai, ToolMessage(content="{}", name="list_shift", tool_call_id="1")])
    assert [m["role"] for m in out] == ["system", "user", "assistant", "tool"]
    assert out[2]["tool_calls"][0]["function"]["name"] == "list_shift" and out[3]["tool_name"] == "list_shift"


# ── 도구와 실행 ──
@needs_db
def test_tools_return_only_numbers_and_flag_the_odd_item(conn, s0_db_url, done_session):
    app, sid = done_session
    def fresh():                                                                          # 도구 호출 한도(2회)가 에이전트마다 따로 있으므로 도구마다 새로 만든다
        ag = AA.AffectAgent(lambda: connect(s0_db_url), S, sid, FakeToolChat(script=scripted(AIMessage(content=""))))
        return ag, {t.name: t for t in ag.tools}
    traits = fresh()[1]["interview_traits"].invoke({})
    assert set(traits["지표"]) == {"자신감", "안정감", "긴장", "개방성", "열정"} and traits["쓴 문항 수"] == 8
    shift = fresh()[1]["list_shift"].invoke({})
    assert [r["문항"] for r in shift["벗어난 문항"]] and {r["문항"] for r in shift["벗어난 문항"]} == {5}
    ag, by = fresh()
    one = by["get_affect"].invoke({"item": 5})
    assert one["문항"] == 5 and one["감정"]["두려움"] == 0.7 and one["표본 부족"] is False
    assert ag.items == {5}
    assert "ITEM_NOT_FOUND" in fresh()[1]["get_affect"].invoke({"item": 99})["error"]
    pad = fresh()[1]["pad_traits"].invoke({})
    assert set(pad) == {"쾌", "각성", "지배", "쓴 문항 수"}

    labels = {n for (n,) in conn.execute("SELECT name FROM affect_axis").fetchall()}

    def only_numbers(x):                                                                # 문자열은 지표·감정 이름 라벨뿐(질문·답변·이력서 글 없음)
        if isinstance(x, dict):
            return all(isinstance(k, str) and only_numbers(v) for k, v in x.items())
        if isinstance(x, list):
            return all(only_numbers(v) for v in x)
        return isinstance(x, (int, float, bool)) or x in labels
    assert only_numbers(traits) and only_numbers(shift) and only_numbers(one)


@needs_db
def test_agent_writes_the_note_and_audit_rows_when_numbers_come_from_tools(conn, s0_db_url, done_session):
    app, sid = done_session
    llm = FakeToolChat(script=scripted(call("interview_traits", "list_shift"), good_note), model="qwen3.5:4b")        # 병렬 도구 2개
    assert run(s0_db_url, app, llm) == "done"
    assert run_row(conn, sid) == ("done", "qwen3.5:4b", 2, 2)
    body, model, pv = conn.execute("SELECT body, model, prompt_version FROM affect_note WHERE session_id=%s AND item IS NULL", (sid,)).fetchone()
    assert "자신감 평균은" in body and model == "qwen3.5:4b" and pv == AA.PROMPT_VERSION
    rows = conn.execute("SELECT attempt, provider, model, min_tier FROM final_report_llm_call WHERE application_id=%s AND node='affect_agent' ORDER BY attempt", (app,)).fetchall()
    assert rows == [(1, "ollama", "qwen3.5:4b", 0), (2, "ollama", "qwen3.5:4b", 0)]
    # 다시 불러도 아무것도 늘지 않고, 모델도 부르지 않는다
    again = FakeToolChat(script=lambda m: (_ for _ in ()).throw(AssertionError("두 번 부르면 안 된다")))
    assert run(s0_db_url, app, again) == "done"
    assert conn.execute("SELECT count(*) FROM affect_note WHERE session_id=%s", (sid,)).fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM final_report_llm_call WHERE application_id=%s AND node='affect_agent'", (app,)).fetchone()[0] == 2


@needs_db
def test_a_note_with_a_number_not_from_tools_is_dropped_and_only_numbers_remain(conn, s0_db_url, done_session):
    app, sid = done_session
    llm = FakeToolChat(script=scripted(call("interview_traits"), AIMessage(content="자신감은 99.9입니다.")))
    assert run(s0_db_url, app, llm) == "numbers_only"
    assert run_row(conn, sid)[0] == "numbers_only"
    assert conn.execute("SELECT count(*) FROM affect_note WHERE session_id=%s", (sid,)).fetchone()[0] == 0
    assert conn.execute("SELECT fail_reason FROM final_report_llm_call WHERE application_id=%s AND node='affect_agent' ORDER BY attempt DESC LIMIT 1", (app,)).fetchone()[0] == "NUMBER_NOT_FROM_TOOL"


@needs_db
def test_note_that_misses_a_shifted_item_is_sent_back_once_with_the_reason_then_saved(conn, s0_db_url, done_session):
    app, sid = done_session
    llm = FakeToolChat(script=scripted(call("interview_traits", "list_shift"), note_without_item, good_note))
    assert run(s0_db_url, app, llm) == "done"
    assert run_row(conn, sid)[2:] == (2, 3)                                              # 도구 2 · LLM 3(첫 글 실패 → 다시 쓰기)
    assert "5번 문항" in conn.execute("SELECT body FROM affect_note WHERE session_id=%s", (sid,)).fetchone()[0]
    assert any("검사에 실패했습니다" in t and "5번" in t for t in llm.seen)                  # 모델이 받은 피드백에 사유와 문항 번호가 있다


@needs_db
def test_a_note_with_a_banned_word_never_reaches_the_db(conn, s0_db_url, done_session):
    app, sid = done_session
    llm = FakeToolChat(script=scripted(call("interview_traits"), AIMessage(content="자신감이 높아 의도가 보입니다.")))
    assert run(s0_db_url, app, llm) == "numbers_only"                                    # DB CHECK가 먼저 터지지 않게 코드가 막는다
    assert conn.execute("SELECT count(*) FROM affect_note WHERE session_id=%s", (sid,)).fetchone()[0] == 0


@needs_db
def test_a_note_without_reading_any_tool_is_dropped(conn, s0_db_url, done_session):
    app, sid = done_session
    assert run(s0_db_url, app, FakeToolChat(script=scripted(AIMessage(content="표정이 편안해 보입니다.")))) == "numbers_only"
    assert run_row(conn, sid)[2:] == (0, 3)                                              # 검사 실패 → 사유를 알려 다시 쓰게 하지만 LLM은 3번까지


@needs_db
def test_tool_and_llm_limits_are_counters_in_code_not_the_prompt(conn, s0_db_url, done_session):
    app, sid = done_session
    # 모델이 도구만 계속 부르려 해도: 도구 2번까지, LLM 3번까지, 그다음은 멈춘다
    llm = FakeToolChat(script=scripted(call("interview_traits"), call("list_shift"), call("pad_traits", "interview_traits")))
    assert run(s0_db_url, app, llm) == "numbers_only"
    st, _, tools, llms = run_row(conn, sid)
    assert tools <= 2 and llms <= 3 and (tools, llms) == (2, 3)
    # 한도를 넘은 도구 호출은 거절 사유가 돌아간다
    ag = AA.AffectAgent(lambda: connect(s0_db_url), S, sid, FakeToolChat(script=scripted(AIMessage(content=""))))
    t = {x.name: x for x in ag.tools}
    t["interview_traits"].invoke({}); t["pad_traits"].invoke({})
    assert "TOOL_BUDGET" in t["list_shift"].invoke({})["error"] and ag.tool_calls == 2


@needs_db
def test_llm_failure_leaves_numbers_only_and_records_it(conn, s0_db_url, done_session):
    app, sid = done_session
    def down(messages):
        raise LLMError("Ollama 연결 실패")
    assert run(s0_db_url, app, FakeToolChat(script=down)) == "numbers_only"
    assert run_row(conn, sid)[0] == "numbers_only"
    assert conn.execute("SELECT count(*) FROM affect_note WHERE session_id=%s", (sid,)).fetchone()[0] == 0
    assert conn.execute("SELECT fail_reason FROM final_report_llm_call WHERE application_id=%s AND node='affect_agent'", (app,)).fetchone()[0] == "LLM_ERROR"


@needs_db
def test_not_run_without_consent_disabled_or_non_onprem_route(conn, s0_db_url, new_app):
    AFF.seed_pad(conn, S)
    boom = FakeToolChat(script=lambda m: (_ for _ in ()).throw(AssertionError("모델을 부르면 안 된다")))
    a = new_app("T01_kim"); sid = _session(conn, a, ITEMS)                               # 동의 없음 → run 상태 no_consent
    assert AFF.finalize(conn, S, a, {}) == "no_consent"
    assert run(s0_db_url, a, boom) is None and run_row(conn, sid)[0] is None
    b = new_app("T01_kim"); sb = _session(conn, b, ITEMS); _consent(conn, b, True)       # 동의 + 켜짐이지만 경로가 onprem 이 아님 → skipped
    assert AFF.finalize(conn, S, b, {i: {"frames": 6, "found": 6, "mean": HAPPY} for i in ITEMS}) == "done"
    assert run(s0_db_url, b, boom, Cfg(**{"llm.affect_agent_route": "api"})) == "skipped"
    assert run_row(conn, sb) == ("skipped", None, None, None)
    c = new_app("T01_kim"); sc = _session(conn, c, ITEMS); _consent(conn, c, True)       # 얼굴이 거의 안 잡혀 모두 low_sample → 설명할 수치가 없음
    assert AFF.finalize(conn, S, c, {i: {"frames": 6, "found": 1, "mean": HAPPY} for i in ITEMS}) == "done"
    assert run(s0_db_url, c, boom) == "skipped"


@needs_db
def test_agent_values_never_enter_judge_input_or_scoring(conn, s0_db_url, done_session):
    """감정 설명 글·호출 기록을 만들어도 S3 judge 입력(해시)에 쓰는 표에는 감정 칸이 없다."""
    app, sid = done_session
    cols = {r[0] for r in conn.execute("""SELECT table_name || '.' || column_name FROM information_schema.columns
                                          WHERE table_schema='public' AND table_name IN ('interview_result','final_report','interview_score')""").fetchall()}
    assert not any(re.search(r"affect|emotion|trait", c) for c in cols)
    src = (ROOT / "interview_app" / "affect_agent.py").read_text(encoding="utf-8")
    assert not re.search(r"^\s*(from|import)\s+interview_app\.s3", src, re.M)
    for tbl in ("interview_result", "final_report", "applications", "interview_score"):
        assert not re.search(rf"(INSERT INTO|UPDATE)\s+{tbl}\b", src)
