"""표정 참고 수치(affect.py)와 WebRTC 수신(rtc.py). 가짜 감정 모델을 쓰고, WebRTC 는 같은 프로세스 안의 aiortc 클라이언트와 맞붙여 시험한다. DB 시험은 S0_TEST_URL 필요."""
import asyncio
import json
import re
from pathlib import Path

import numpy as np
import pytest

from interview_app import affect as AFF
from interview_app.config import load_settings
from interview_app.rtc import RtcHub
from conftest import needs_db

S = load_settings()
ROOT = Path(__file__).resolve().parents[1]


class Cfg:
    def __init__(self, **over):
        self.over = over

    def get(self, k):
        return self.over[k] if k in self.over else S.get(k)


class FakeEmotion:
    """프레임 모양과 상관없이 정해진 확률을 돌려준다(None 이면 얼굴 없음)."""
    def __init__(self, probs):
        self.probs, self.calls = probs, 0

    def analyze(self, rgb):
        self.calls += 1
        return self.probs


HAPPY = {"angry": 0.0, "disgust": 0.0, "fear": 0.0, "happy": 0.8, "sad": 0.0, "surprise": 0.05, "neutral": 0.15}


def test_analyze_frames_means_only_frames_with_a_face_and_counts_all():
    m = FakeEmotion(HAPPY)
    r = AFF.analyze_frames(m, [np.zeros((4, 4, 3), np.uint8)] * 3)
    assert r["frames"] == 3 and r["found"] == 3 and abs(r["mean"]["happy"] - 0.8) < 1e-9
    none = AFF.analyze_frames(FakeEmotion(None), [np.zeros((4, 4, 3), np.uint8)] * 2)
    assert none == {"frames": 2, "found": 0, "mean": None}


def test_pad_and_traits_stay_in_range_and_come_from_given_tables():
    pad = {k: tuple(v) for k, v in S.get("affect.pad_map").items()}
    p, a, d = AFF.pad_of(HAPPY, pad)
    assert all(-1 <= x <= 1 for x in (p, a, d)) and p > 0                                              # 기쁨이 크면 쾌(P)가 양수
    t = AFF.traits_of(p, a, d, S.get("affect.trait_weights"))
    assert set(t) == set(AFF.TRAITS) and all(0 <= v <= 100 for v in t.values())
    assert AFF.pad_of({e: 1 / 7 for e in AFF.EMOTIONS}, pad) == AFF.pad_of({e: 5 for e in AFF.EMOTIONS}, pad)   # 합이 1이 아니어도 맞춘다


def test_affect_module_does_not_touch_scoring_or_judge():
    """감정 값은 S3·점수·judge 입력에 들어가지 않는다 — 이 모듈은 S3를 가져오지도 쓰지도 않는다."""
    src = (ROOT / "interview_app" / "affect.py").read_text(encoding="utf-8")
    assert not re.search(r"^\s*(from|import)\s+interview_app\.s3", src, re.M)
    for tbl in ("interview_result", "final_report", "applications", "interview_score"):
        assert not re.search(rf"(INSERT INTO|UPDATE)\s+{tbl}\b", src)


def _session(conn, app, items=(1, 2)):
    from interview_app.s0.decide import save_decision
    from interview_app.s0.invite import issue_invite, start_with_token
    from interview_app.s0.schemas import HrDecision
    assert save_decision(conn, app, HrDecision(phase="HR1", decision="pass", decided_by="담당관A", reason="확인")).flag is None
    conn.execute("UPDATE applications SET status='coding_waiting' WHERE application_id=%s", (app,))
    tok = issue_invite(conn, app, "담당관A")
    start_with_token(conn, tok, f"S1-{app}", "t")
    conn.execute("UPDATE coding_session SET ended_at = now() WHERE application_id=%s", (app,))
    conn.execute("UPDATE applications SET status='interview' WHERE application_id=%s", (app,))       # 화상 세션은 상태 interview 에서만 만들 수 있다(DB 가드)
    sid = conn.execute("""INSERT INTO interview_session (application_id, graph_version, corpus_version, start_band, band_source, consent_api)
                          SELECT %s, 't', corpus_version, '중', 'default', true FROM corpus_versions WHERE is_active RETURNING session_id""", (app,)).fetchone()[0]
    for i in items:
        conn.execute("INSERT INTO interview_turn (session_id, item, kind, track, depth, question, min_tier) VALUES (%s,%s,'q1','nontech',NULL,'질문',0)", (sid, i))
    return sid


def _consent(conn, app, agreed):
    conn.execute("""INSERT INTO applicant_consents (application_id, kind, agreed) VALUES (%s,'affect',%s)
                    ON CONFLICT (application_id, kind) DO UPDATE SET agreed = EXCLUDED.agreed""", (app, agreed))


@needs_db
def test_finalize_stores_values_only_when_consented_and_enabled(conn, new_app):
    AFF.seed_pad(conn, S)
    res = {1: {"frames": 6, "found": 6, "mean": HAPPY}, 2: {"frames": 6, "found": 2, "mean": HAPPY}}            # 2번은 얼굴 장수가 적어 low_sample
    # 동의 없음 → run 행에 no_consent 만, 값은 없음
    a = new_app("T01_kim"); sid = _session(conn, a)
    assert AFF.finalize(conn, S, a, res) == "no_consent"
    assert conn.execute("SELECT count(*) FROM interview_affect WHERE session_id=%s", (sid,)).fetchone()[0] == 0
    # 기능 꺼짐 → disabled
    b = new_app("T01_kim"); sb = _session(conn, b); _consent(conn, b, True)
    assert AFF.finalize(conn, Cfg(**{"affect.enabled": False}), b, res) == "disabled"
    assert conn.execute("SELECT count(*) FROM interview_affect WHERE session_id=%s", (sb,)).fetchone()[0] == 0
    # 동의 + 켜짐 → done, 문항별 값·PAD·지표 저장
    c = new_app("T01_kim"); sc = _session(conn, c); _consent(conn, c, True)
    assert AFF.finalize(conn, S, c, res) == "done"
    assert conn.execute("SELECT count(*) FROM interview_affect WHERE session_id=%s", (sc,)).fetchone()[0] == 2
    assert conn.execute("SELECT count(*) FROM interview_affect_trait WHERE session_id=%s", (sc,)).fetchone()[0] == 10
    assert conn.execute("SELECT count(*) FROM interview_affect_value WHERE session_id=%s AND modality='face'", (sc,)).fetchone()[0] == 14
    assert conn.execute("SELECT low_sample FROM interview_affect WHERE session_id=%s AND item=2", (sc,)).fetchone()[0] is True
    # 다시 불러도 행이 늘지 않는다(재시도·재개)
    assert AFF.finalize(conn, S, c, res) == "done"
    assert conn.execute("SELECT count(*) FROM interview_affect WHERE session_id=%s", (sc,)).fetchone()[0] == 2
    # 방사형 뷰는 low_sample 문항을 뺀다 → 1번 문항 값만 평균에 든다
    assert conn.execute("SELECT max(items) FROM v_interview_affect_avg WHERE session_id=%s", (sc,)).fetchone()[0] == 1


@needs_db
def test_finalize_without_frames_is_failed_with_reason_and_no_values(conn, new_app):
    AFF.seed_pad(conn, S)
    a = new_app("T01_kim"); sid = _session(conn, a); _consent(conn, a, True)
    assert AFF.finalize(conn, S, a, {}) == "failed"
    assert conn.execute("SELECT fail_reason FROM interview_affect_run WHERE session_id=%s", (sid,)).fetchone()[0] == "NO_FRAMES"
    assert conn.execute("SELECT count(*) FROM interview_affect_value WHERE session_id=%s", (sid,)).fetchone()[0] == 0


def _loopback(allow_video: bool, secs: float = 2.5):
    """aiortc 클라이언트(소리 무음 + 색 영상)가 허브에 연결해 구간 안의 소리·프레임이 모이는지."""
    from aiortc import RTCPeerConnection
    from aiortc.mediastreams import AudioStreamTrack, VideoStreamTrack

    async def go():
        hub = RtcHub(S)
        cli = RTCPeerConnection()
        cli.addTrack(AudioStreamTrack()); cli.addTrack(VideoStreamTrack())
        await cli.setLocalDescription(await cli.createOffer())
        ans = await hub.offer(7, cli.localDescription.sdp, cli.localDescription.type, allow_video=allow_video)
        await cli.setRemoteDescription(type(cli.localDescription)(sdp=ans["sdp"], type=ans["type"]))
        for _ in range(100):
            if hub.connected(7):
                break
            await asyncio.sleep(0.1)
        ok = hub.connected(7)
        outside = hub.take_segment(7)                                                                      # 구간을 시작하기 전에는 아무것도 모으지 않는다
        hub.start_segment(7)
        await asyncio.sleep(secs)
        seg = hub.take_segment(7)
        await asyncio.sleep(0.5)
        after = hub.peers[7].seg
        video_in = hub.peers[7].video_in
        await hub.close(7); await cli.close()
        return ok, outside, seg, after, video_in
    return asyncio.run(go())


def test_rtc_collects_audio_and_video_only_inside_a_segment_and_only_with_consent():
    ok, outside, seg, after, video_in = _loopback(allow_video=True)
    assert ok and outside is None and after is None
    assert seg.seconds > 1.0 and seg.audio_float().dtype == np.float32                                    # 16kHz 소리가 메모리에 모인다
    assert len(seg.frames) >= 1 and seg.frames[0].shape[1] <= S.get("affect.frame_max_width") and seg.frames[0].dtype == np.uint8
    assert len(seg.frames) <= S.get("affect.max_frames_per_item") and video_in
    # 동의가 없으면 영상 트랙을 읽지 않는다
    ok2, _, seg2, _, video_in2 = _loopback(allow_video=False)
    assert ok2 and seg2.seconds > 1.0 and seg2.frames == [] and not video_in2


def test_rtc_segment_calls_without_connection_are_harmless():
    hub = RtcHub(S)
    assert hub.start_segment(1) is False and hub.take_segment(1) is None and not hub.connected(1)
    asyncio.run(hub.close(1))


def test_tts_and_rtc_client_code_keeps_the_rules():
    js = (ROOT / "interview_app" / "web" / "static" / "applicant" / "app.js").read_text(encoding="utf-8")
    assert "localService" in js and "speechSynthesis" in js                                               # 이 기기의 목소리만(문장을 서버로 보내지 않음)
    assert "RTCPeerConnection" in js and "/rtc/offer" in js and "/rtc/segment/start" in js
    assert "if (AFF) s.getVideoTracks()" in js                                                            # 영상은 동의가 있을 때만 보낸다
    assert "tts_muted" in js and "tts_size" in js and "try { return localStorage" in js                   # 환경설정은 try/catch 안에서


def test_reconnect_settings_and_client_hooks_exist_and_clocks_can_pause():
    """면접 중 끊김 복구(E-13): 값은 설정에서, 시계는 멈출 수 있는 시각(nowT)으로 계산하고, 끊긴 채로는 시계를 시작하지 않으며, 보류 시간을 다 쓰면 무응답(nostt)으로 넘긴다."""
    rc = S.get("interview.reconnect")
    assert rc["pause_budget_s"] > 0 and rc["retry_s"] > 0
    js = (ROOT / "interview_app" / "web" / "static" / "applicant" / "app.js").read_text(encoding="utf-8")
    for needle in ("const nowT", "gate(startThink)", "gate(startAnswer)", "const t0 = nowT()", 'kind: "nostt"', "liveCleanup", 'addEventListener("offline"', "reconnect"):
        assert needle in js, needle
    assert "sec * 1000 - (Date.now() - t0)" not in js and "left - (Date.now() - t0)" not in js              # 생각·답변 시계는 멈출 수 있는 시각만 쓴다


def test_info_screens_values_come_from_settings():
    assert S.get("tts.max_wait_s") > 0 and S.get("tts.font_sizes") and 0 <= S.get("tts.default_size_index") < len(S.get("tts.font_sizes"))
    assert S.get("rtc.connect_timeout_s") > 0 and isinstance(S.get("rtc.ice_servers"), list)
