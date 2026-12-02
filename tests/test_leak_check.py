"""tools/leak_check.py — 외부로 나가는 글 검사기. 가짜 기준 데이터와 가짜 응답으로 돌아서 DB·네트워크가 필요 없다(db 명령 시험만 S0_TEST_URL 필요)."""
import importlib.util
import os
import sys
from pathlib import Path

import httpx
import pytest

from conftest import needs_db

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("leak_check", ROOT / "tools" / "leak_check.py")
LC = importlib.util.module_from_spec(spec)
spec.loader.exec_module(LC)

SECRET = "정산 서비스는 매일 새벽 원장 분개를 읽어 판매자별 지급 명세를 만들고 지급 배치는 별도로 돈다."
CHUNKS = [("RES-ZZZ-1#s1", 2, SECRET + "\n짧은 줄"), ("PRJ-ZZZ-2#s3", 1, "다른 문서의 아주 긴 기밀 문장이 여기에 한 줄로 들어 있다고 하자 계속 이어진다.")]
FORBID = ["고객사가나다", "RES-ZZZ"]                                 # 뒤의 것은 문서 ID 접두어 모양이라 낱말 검사에서 빠져야 한다


def body(text):
    return {"model": "m", "messages": [{"role": "user", "content": [{"type": "text", "text": text}]}], "system": "고정 시스템 글"}


def scan(texts, names=()):
    idx = LC.make_needles(CHUNKS, 24)
    return LC.scan_requests([{"body": body(t)} for t in texts], idx, FORBID, list(names))


def test_clean_text_and_document_ids_pass():
    assert scan(["지원자는 RES-ZZZ-1#s1 문서와 PRJ-ZZZ-2#s3 문서를 근거로 답했습니다."]) == []      # 문서 ID 글자는 설계상 에이전트가 보는 것


def test_copied_tier_sentence_is_found_even_without_the_final_period_or_with_other_spacing():
    f = scan(["참고: " + SECRET])
    assert [x["chunk_id"] for x in f if x["kind"] == "tier1·2 문장"] == ["RES-ZZZ-1#s1"]
    half = SECRET.rstrip(".")[:60].replace(" ", "  ")                                          # 앞부분만, 공백이 늘어난 복사
    assert any(x["kind"] == "tier1·2 문장" for x in scan([half]))


def test_forbidden_word_and_candidate_name_are_found_but_id_like_forbid_words_are_not_checked():
    f = scan(["고객사가나다 의 요청입니다", "RES-ZZZ 라는 글자만 있다", "면접자 김가명 님"], names=["김가명"])
    assert [(x["req"], x["kind"]) for x in f] == [(0, "금지 낱말"), (2, "지원자 이름")]


def test_findings_never_carry_the_confidential_text():
    f = scan(["참고: " + SECRET])
    assert all(SECRET[:20] not in str(x) for x in f)                                           # 결과에는 청크 ID만, 본문은 담지 않는다


def test_recorder_intercepts_anthropic_requests_without_the_network_and_leaves_other_hosts_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(httpx.Client, "request", httpx.Client.request)                         # 시험이 끝나면 원래대로 되돌린다
    out = tmp_path / "req.jsonl"
    recs = LC.install_recorder(out, passthrough=False)
    with httpx.Client() as c:
        r = c.post("https://api.anthropic.com/v1/messages", headers={"x-api-key": "SECRET-KEY"}, json=body("안녕"))
        assert r.status_code == 200 and r.json()["content"][0]["text"] == "{}"
        r2 = httpx.post("https://api.anthropic.com/v1/messages", json=body("모듈 함수도 같은 길"))   # httpx.post 도 가로챈다(tool_chat 이 쓰는 방식)
        assert r2.status_code == 200
        with pytest.raises(httpx.ConnectError):
            c.get("http://127.0.0.1:9/")                                                       # 다른 주소는 건드리지 않는다
    assert len(recs) == 2 and "SECRET-KEY" not in out.read_text(encoding="utf-8")              # 키·헤더는 파일에 남기지 않는다


def test_real_provider_code_path_is_recorded_without_changing_app_code(tmp_path, monkeypatch):
    from interview_app.llm.providers import AnthropicProvider
    monkeypatch.setattr(httpx.Client, "request", httpx.Client.request)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake")
    recs = LC.install_recorder(tmp_path / "r.jsonl", passthrough=False)
    assert AnthropicProvider(model="m").chat("프롬프트 본문 " + SECRET) == "{}"
    assert len(recs) == 1 and SECRET in recs[0]["body"]["messages"][0]["content"]
    idx = LC.make_needles(CHUNKS, 24)
    assert LC.scan_requests(recs, idx, [], [])[0]["chunk_id"] == "RES-ZZZ-1#s1"                # 앱의 실제 호출 경로로 나간 글도 잡는다


def test_record_refuses_to_run_a_script_that_points_at_the_operating_db(tmp_path):
    assert LC.main(["--db", "postgresql://u:p@h/x", "record", "--out", str(tmp_path / "o.jsonl"), "--", "a.py", "postgresql://u:p@127.0.0.1:5432/postgres"]) == 2


def test_missing_db_url_is_an_error_not_a_default_password(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert LC.main(["db"]) == 2


@needs_db
def test_db_command_on_the_test_db_finds_no_leaks(s0_db_url, capsys):
    assert LC.main(["--db", s0_db_url, "db"]) == 0
    assert "문제 없음" in capsys.readouterr().out


@needs_db
def test_reference_from_the_loaded_corpus_catches_a_copied_tier_2_sentence(s0_db_url):
    con = LC.connect(s0_db_url)
    idx, forbid, names, n_chunks = LC.load_reference(con, 24)
    assert n_chunks > 0 and idx                                                                # 시험 코퍼스에 tier 1·2 청크가 있다
    text = con.execute("SELECT chunk_text FROM v_search_chunks WHERE tier = 2 AND length(chunk_text) > 80 LIMIT 1").fetchone()[0]
    assert LC.scan_requests([{"body": body("참고 " + text[:200])}], idx, [], [])               # 기밀 청크 앞부분을 베끼면 잡는다
    assert LC.scan_requests([{"body": body("정돌 테크는 면접을 본다")}], idx, [], []) == []
