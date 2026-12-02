"""음성 인식(STT, IF-03). 지원자 답변 녹음 → 글. faster-whisper(large-v3-turbo를 CTranslate2로 바꾼 로컬 모델)를 이 서버 안에서 돌린다.

- **음성은 외부로 나가지 않는다**(지원자 음성은 개인정보): 변환은 온프레미스 서버 안에서만, 녹음 원본은 저장하지 않는다(메모리에서 변환하고 버린다).
  DB에 남는 것은 인식된 글(답변)뿐이고, 기존 답변 입력(AnswerEvent)과 같은 길을 탄다 → DB 변경 없음.
- 결과 상태는 FR-76과 맞춘다: 말이 있으면 ok, 말소리가 없으면 silent, 변환이 안 되면 SttError(→ 호출한 쪽이 nostt로 넘긴다).
- 디코딩은 PyAV로 직접 한다(브라우저 MediaRecorder의 webm/opus 포함, ffmpeg 실행 파일 불필요). faster-whisper 파일 열기와 PyAV 19가 맞지 않아 배열로 넘긴다.
- 모델은 처음 쓸 때 올린다. GPU(CUDA)가 되면 쓰고(GTX 1660은 float16이 느려 int8_float16), 안 되면 CPU int8로 내려간다. 올릴 때 짧은 시험 추론으로 확인한다.
- 값(모델 경로·길이 한도·동시 처리 수 등)은 settings stt 한 곳.
"""
from __future__ import annotations

import glob
import io
import os
import site
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from interview_app.config import Settings

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_RATE = 16000


class SttError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(code)
        self.code, self.message = code, message or code


@dataclass
class SttResult:
    text: str
    status: str                  # "ok" | "silent"
    seconds: float               # 녹음 길이
    speech_seconds: float        # 말소리로 잡힌 길이


_dll_ready = False


def _prepare_cuda_dlls() -> None:
    """pip로 설치한 NVIDIA 라이브러리(cuBLAS·cuDNN) 폴더를 Windows DLL 검색 경로에 추가한다(한 번)."""
    global _dll_ready
    if _dll_ready:
        return
    _dll_ready = True
    for base in {*site.getsitepackages(), site.getusersitepackages()}:
        for d in glob.glob(os.path.join(base, "nvidia", "*", "bin")):
            if hasattr(os, "add_dll_directory"):
                os.add_dll_directory(d)
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


def decode_audio(data: bytes) -> np.ndarray:
    """녹음 바이트(webm/opus, wav, ogg 등) → 16kHz 모노 float32."""
    import av
    if not data:
        raise SttError("AUDIO_EMPTY", "녹음이 비어 있습니다")
    parts: list[np.ndarray] = []
    try:
        with av.open(io.BytesIO(data), mode="r") as c:
            if not c.streams.audio:
                raise SttError("AUDIO_DECODE", "소리 데이터가 없는 파일입니다")
            rs = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
            for fr in c.decode(c.streams.audio[0]):
                for r in rs.resample(fr):
                    parts.append(r.to_ndarray().reshape(-1))
            for r in rs.resample(None) or []:
                parts.append(r.to_ndarray().reshape(-1))
    except SttError:
        raise
    except Exception as e:                                                          # noqa: BLE001  손상된 파일·지원하지 않는 형식
        raise SttError("AUDIO_DECODE", f"녹음을 읽지 못했습니다({type(e).__name__})") from None
    if not parts:
        raise SttError("AUDIO_EMPTY", "녹음에 소리가 없습니다")
    return np.concatenate(parts).astype(np.float32) / 32768.0


class Transcriber:
    def __init__(self, settings: Settings, model=None):
        self.S = settings
        self._model = model                                     # 시험은 가짜 모델을 넣는다
        self._lock = threading.Lock()                           # 모델 올리기
        self._gate = threading.BoundedSemaphore(settings.get("stt.max_concurrent"))
        self.device = "injected" if model is not None else None

    # ── 모델 ──
    def _load(self):
        with self._lock:
            if self._model is not None:
                return self._model
            from faster_whisper import WhisperModel
            path = Path(self.S.get("stt.model_dir"))
            path = path if path.is_absolute() else ROOT / path
            if not (path / "model.bin").exists():
                raise SttError("STT_MODEL_MISSING", f"음성 인식 모델이 없습니다({path})")
            want = self.S.get("stt.device")
            tries = []
            if want in ("auto", "cuda"):
                _prepare_cuda_dlls()
                try:
                    import ctranslate2
                    if ctranslate2.get_cuda_device_count() > 0:
                        tries.append(("cuda", self.S.get("stt.compute_type")))
                except Exception:                                                  # noqa: BLE001
                    pass
            if want in ("auto", "cpu") or not tries:
                tries.append(("cpu", self.S.get("stt.cpu_compute_type")))
            last = None
            for dev, ct in tries:
                try:
                    m = WhisperModel(str(path), device=dev, compute_type=ct)
                    list(m.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32), language=self.S.get("stt.language"), beam_size=1)[0])   # CUDA 라이브러리가 없으면 여기서 드러난다
                    self._model, self.device = m, f"{dev}:{ct}"
                    return m
                except Exception as e:                                             # noqa: BLE001  GPU 실패 → CPU로
                    last = e
            raise SttError("STT_LOAD_FAILED", f"음성 인식 모델을 올리지 못했습니다({type(last).__name__})")

    def warm_up(self) -> str:
        self._load()
        return self.device or ""

    # ── 변환 ──
    def transcribe(self, data: bytes) -> SttResult:
        if len(data) > self.S.get("stt.max_audio_bytes"):
            raise SttError("AUDIO_TOO_LARGE", "녹음 파일이 너무 큽니다")
        return self.transcribe_array(decode_audio(data))

    def transcribe_array(self, audio: np.ndarray) -> SttResult:
        """16kHz 모노 float32 소리 → 글. 업로드한 녹음(transcribe)과 WebRTC로 받은 소리가 같은 길을 쓴다."""
        seconds = len(audio) / SAMPLE_RATE
        if seconds > self.S.get("stt.max_audio_seconds"):
            raise SttError("AUDIO_TOO_LONG", "녹음이 너무 깁니다")
        model = self._load()
        if not self._gate.acquire(timeout=self.S.get("stt.queue_wait_s")):
            raise SttError("STT_BUSY", "음성 인식이 몰려 있습니다")
        try:
            segs, info = model.transcribe(audio, language=self.S.get("stt.language"), beam_size=self.S.get("stt.beam_size"), vad_filter=True,
                                          condition_on_previous_text=False)
            text = " ".join(s.text.strip() for s in segs).strip()
        except SttError:
            raise
        except Exception as e:                                                      # noqa: BLE001
            raise SttError("STT_FAILED", f"음성 인식에 실패했습니다({type(e).__name__})") from None
        finally:
            self._gate.release()
        speech = float(getattr(info, "duration_after_vad", seconds))
        if not text or speech < self.S.get("stt.min_speech_seconds"):
            return SttResult("", "silent", seconds, speech)
        return SttResult(text, "ok", seconds, speech)


# ───────── E-07 인식 글 확인·수정: 수정률과 확인 토큰 (PROPOSAL_0037) ─────────
import base64
import hashlib
import hmac
import json
import re
import secrets
import time

_STRIP = re.compile(r"[\W_]+", re.UNICODE)                               # 공백·문장부호(글자·숫자 아닌 것)


def comparable(s: str) -> str:
    """수정률 비교용: 공백·문장부호를 뺀 글자만 남긴다(글자·숫자는 유지)."""
    return _STRIP.sub("", s or "")


def edit_distance(a: str, b: str) -> int:
    """글자 단위 Levenshtein 편집 거리(삽입·삭제·바꾸기 각 1). 두 줄 DP."""
    if a == b:
        return 0
    if not a or not b:
        return len(a) or len(b)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def edit_ratio(raw: str, edited: str) -> float:
    """수정률 = 공백·문장부호를 뺀 편집 거리 ÷ 원본 길이(원본 길이도 공백·문장부호 제외). 원본이 비어 있으면 수정한 글이 있으면 1, 없으면 0. 정해진 코드 규칙이다."""
    a, b = comparable(raw), comparable(edited)
    if not a:
        return 0.0 if not b else 1.0
    return min(1.0, edit_distance(a, b) / len(a))


class DraftSigner:
    """인식 원본 확인 토큰(저장 없음): 응시 건·문항·종류·원본 글·발급 시각을 서명한다. 서버만 알고 있는 키로 HMAC. 화면이 원본을 바꿔 보내는 것을 막는다."""
    def __init__(self, key: bytes | None = None):
        self._key = key or secrets.token_bytes(32)                       # 프로세스마다 새 키(토큰 유효 시간이 1분 남짓이라 재시작하면 무효가 되어도 된다)

    def sign(self, app_id: int, item: str, kind: str, raw: str, now: float | None = None) -> str:
        body = base64.urlsafe_b64encode(json.dumps({"a": app_id, "i": item, "k": kind, "r": raw, "t": now or time.time()}, ensure_ascii=False).encode("utf-8")).decode("ascii")
        return body + "." + hmac.new(self._key, body.encode("ascii"), hashlib.sha256).hexdigest()

    def verify(self, token: str, app_id: int, item: str) -> dict:
        """맞으면 {"k": kind, "r": raw, "t": 발급 시각}. 서명이 틀리거나 다른 응시 건·문항이면 SttError."""
        try:
            body, sig = token.rsplit(".", 1)
            if not hmac.compare_digest(sig, hmac.new(self._key, body.encode("ascii"), hashlib.sha256).hexdigest()):
                raise ValueError
            d = json.loads(base64.urlsafe_b64decode(body.encode("ascii")).decode("utf-8"))
        except Exception:                                                # noqa: BLE001  형식 오류·서명 불일치
            raise SttError("DRAFT_INVALID", "확인 토큰이 올바르지 않습니다") from None
        if d.get("a") != app_id or d.get("i") != item:
            raise SttError("DRAFT_INVALID", "이 문항의 확인 토큰이 아닙니다")
        return d
