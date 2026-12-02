"""WebRTC 수신(필수요청사항: 음성·영상은 WebRTC). aiortc 로 브라우저의 음성·영상 트랙을 서버가 직접 받는다.

- 브라우저가 offer 를 보내면(`POST /interview/{id}/rtc/offer`) 서버가 answer 를 돌려주고, 이후 음성(Opus)·영상(VP8/H264) 트랙이 이 서버로 들어온다. 서버는 **구간(segment)** 안의 것만 모은다:
  구간 = 지원자가 '답변'을 시작한 때부터 답변을 끝낼 때까지. 생각 시간·질문 시간의 소리·영상은 버린다.
- 음성은 16kHz 모노로 바꿔 메모리에만 모은다(상한 `rtc.max_segment_s`). 끝나면 STT(음성 인식)가 쓰고 버린다. **녹음·영상 파일은 만들지 않는다.**
- 영상은 **감정 분석 동의가 있고 기능이 켜졌을 때만** 받고, `affect.frame_interval_s` 마다 한 장씩 줄여 메모리에 모은다(문항당 `affect.max_frames_per_item` 장). 분석(affect.py)이 끝나면 프레임은 버린다.
- 한 지원 건에 연결은 하나(다시 연결하면 이전 연결을 닫는다). 연결이 안 되면 화면은 기존 방식(MediaRecorder 업로드)으로 대신한다.
- 값(ICE 서버·시간·장수)은 settings rtc·affect 한 곳.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

import numpy as np

from interview_app.config import Settings

SAMPLE_RATE = 16000


@dataclass
class Segment:
    """답변 구간 하나에 모은 것(메모리)."""
    max_samples: int
    audio: list = field(default_factory=list)
    samples: int = 0
    frames: list = field(default_factory=list)                 # RGB uint8 배열(줄인 것)
    frames_seen: int = 0
    last_frame_t: float = 0.0
    started: float = field(default_factory=time.time)

    def add_audio(self, a: np.ndarray) -> None:
        if self.samples < self.max_samples:
            self.audio.append(a)
            self.samples += len(a)

    def audio_float(self) -> np.ndarray:
        if not self.audio:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(self.audio).astype(np.float32) / 32768.0

    @property
    def seconds(self) -> float:
        return self.samples / SAMPLE_RATE


@dataclass
class Peer:
    pc: object
    allow_video: bool
    seg: Segment | None = None
    tasks: list = field(default_factory=list)
    audio_in: bool = False
    video_in: bool = False


class RtcHub:
    def __init__(self, settings: Settings):
        self.S = settings
        self.peers: dict[int, Peer] = {}

    # ── 연결 ──
    async def offer(self, app_id: int, sdp: str, typ: str, *, allow_video: bool) -> dict:
        from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
        await self.close(app_id)                                                  # 이전 연결은 닫는다
        ice = [RTCIceServer(urls=s["urls"], username=s.get("username"), credential=s.get("credential")) for s in (self.S.get("rtc.ice_servers") or [])]
        pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=ice))
        peer = Peer(pc=pc, allow_video=allow_video)
        self.peers[app_id] = peer

        @pc.on("track")
        def on_track(track):
            if track.kind == "audio":
                peer.audio_in = True
                peer.tasks.append(asyncio.ensure_future(self._pump_audio(peer, track)))
            elif track.kind == "video" and peer.allow_video:                      # 동의가 없으면 영상 트랙은 받지 않는다(읽지 않고 버린다)
                peer.video_in = True
                peer.tasks.append(asyncio.ensure_future(self._pump_video(peer, track)))

        @pc.on("connectionstatechange")
        async def on_state():
            if pc.connectionState in ("failed", "closed") and self.peers.get(app_id) is peer:
                await self.close(app_id)

        await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type=typ))
        await pc.setLocalDescription(await pc.createAnswer())
        return {"sdp": pc.localDescription.sdp, "type": pc.localDescription.type}

    async def close(self, app_id: int) -> None:
        peer = self.peers.pop(app_id, None)
        if peer is None:
            return
        for t in peer.tasks:
            t.cancel()
        try:
            await peer.pc.close()
        except Exception:                                                         # noqa: BLE001
            pass

    def connected(self, app_id: int) -> bool:
        p = self.peers.get(app_id)
        return bool(p and p.pc.connectionState == "connected")

    # ── 구간 ──
    def start_segment(self, app_id: int) -> bool:
        p = self.peers.get(app_id)
        if p is None:
            return False
        p.seg = Segment(max_samples=int(self.S.get("rtc.max_segment_s") * SAMPLE_RATE))
        return True

    def take_segment(self, app_id: int) -> Segment | None:
        """답변 구간을 끝내고 모은 것을 넘겨 준다(이후 모으지 않음). 구간이 없으면 None."""
        p = self.peers.get(app_id)
        if p is None or p.seg is None:
            return None
        seg, p.seg = p.seg, None
        return seg

    # ── 트랙 읽기 ──
    async def _pump_audio(self, peer: Peer, track) -> None:
        import av
        from aiortc.mediastreams import MediaStreamError
        rs = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
        try:
            while True:
                frame = await track.recv()
                seg = peer.seg
                if seg is None:
                    continue                                                       # 구간 밖의 소리는 버린다
                for f in rs.resample(frame):
                    seg.add_audio(f.to_ndarray().reshape(-1))
        except (MediaStreamError, asyncio.CancelledError):
            pass

    async def _pump_video(self, peer: Peer, track) -> None:
        import cv2
        from aiortc.mediastreams import MediaStreamError
        interval, cap, width = self.S.get("affect.frame_interval_s"), self.S.get("affect.max_frames_per_item"), self.S.get("affect.frame_max_width")
        try:
            while True:
                frame = await track.recv()
                seg = peer.seg
                now = time.time()
                if seg is None or len(seg.frames) >= cap or now - seg.last_frame_t < interval:
                    continue                                                       # 구간 밖이거나 간격 안이면 변환하지 않고 버린다
                seg.last_frame_t = now
                seg.frames_seen += 1
                img = frame.to_ndarray(format="rgb24")
                if img.shape[1] > width:
                    img = cv2.resize(img, (width, int(img.shape[0] * width / img.shape[1])))
                seg.frames.append(img)
        except (MediaStreamError, asyncio.CancelledError):
            pass
