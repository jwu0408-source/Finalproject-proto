"""음성 인식(IF-03): 녹음 → 글. 실제 모델 시험은 변환된 모델(cache/stt)이 있을 때만 돈다. 디코딩·한도·침묵 판정은 가짜 모델로 확인한다."""
import io
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from interview_app.config import load_settings
from interview_app.stt import ROOT, SttError, Transcriber, decode_audio

S = load_settings()
SAMPLE = Path(__file__).parent / "data" / "stt_ko_sample.wav"
MODEL = ROOT / S.get("stt.model_dir") / "model.bin"


def wav_bytes(seconds: float, tone: bool = False, rate: int = 16000) -> bytes:
    n = int(seconds * rate)
    x = (np.sin(2 * np.pi * 440 * np.arange(n) / rate) * 8000 if tone else np.zeros(n)).astype(np.int16)
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(x.tobytes())
    return b.getvalue()


class FakeModel:
    """faster-whisper 모양: transcribe(audio, **kw) → (조각들, info)."""
    def __init__(self, texts=("안녕하세요",), speech=None, boom=None):
        self.texts, self.speech, self.boom, self.calls = texts, speech, boom, []

    def transcribe(self, audio, **kw):
        self.calls.append((len(audio), kw))
        if self.boom:
            raise self.boom
        return iter(SimpleNamespace(text=t) for t in self.texts), SimpleNamespace(duration_after_vad=len(audio) / 16000 if self.speech is None else self.speech)


def test_decode_resamples_to_16k_mono_float32_and_rejects_bad_input():
    a = decode_audio(wav_bytes(1.0, rate=44100))                       # 다른 표본 속도도 16kHz로 바꾼다
    assert a.dtype == np.float32 and abs(len(a) / 16000 - 1.0) < 0.05 and np.abs(a).max() <= 1.0
    with pytest.raises(SttError) as e:
        decode_audio(b"")
    assert e.value.code == "AUDIO_EMPTY"
    with pytest.raises(SttError) as e:
        decode_audio(b"this is not audio at all" * 50)
    assert e.value.code == "AUDIO_DECODE"


def test_limits_and_silence_rules_with_a_fake_model():
    t = Transcriber(S, model=FakeModel())
    ok = t.transcribe(wav_bytes(2.0, tone=True))
    assert ok.status == "ok" and ok.text == "안녕하세요" and abs(ok.seconds - 2.0) < 0.05
    assert Transcriber(S, model=FakeModel(texts=())).transcribe(wav_bytes(2.0)).status == "silent"                # 글이 없다
    assert Transcriber(S, model=FakeModel(speech=0.1)).transcribe(wav_bytes(2.0)).status == "silent"              # 말소리가 min_speech_seconds 보다 짧다
    with pytest.raises(SttError) as e:
        t.transcribe(wav_bytes(S.get("stt.max_audio_seconds") + 5))
    assert e.value.code == "AUDIO_TOO_LONG"
    with pytest.raises(SttError) as e:
        t.transcribe(b"x" * (S.get("stt.max_audio_bytes") + 1))
    assert e.value.code == "AUDIO_TOO_LARGE"
    with pytest.raises(SttError) as e:
        Transcriber(S, model=FakeModel(boom=RuntimeError("cuda out of memory"))).transcribe(wav_bytes(1.0))
    assert e.value.code == "STT_FAILED" and "cuda" not in e.value.message                                          # 내부 오류 문구는 밖에 내지 않는다
    m = FakeModel(); Transcriber(S, model=m).transcribe(wav_bytes(1.0))
    assert m.calls[0][1]["language"] == "ko" and m.calls[0][1]["vad_filter"] is True and m.calls[0][1]["beam_size"] == S.get("stt.beam_size")


def test_missing_model_is_a_clear_error(monkeypatch):
    class Cfg:
        def get(self, k):
            return "no/such/dir" if k == "stt.model_dir" else S.get(k)
    with pytest.raises(SttError) as e:
        Transcriber(Cfg()).transcribe(wav_bytes(1.0, tone=True))
    assert e.value.code == "STT_MODEL_MISSING"


@pytest.mark.skipif(not (MODEL.exists() and SAMPLE.exists()), reason="변환된 음성 인식 모델(cache/stt) 또는 시험 음성이 없음")
def test_real_model_transcribes_korean_speech_and_calls_silence_silent():
    t = Transcriber(S)
    r = t.transcribe(SAMPLE.read_bytes())                              # Windows 한국어 음성(Heami)으로 만든 12초 문장
    assert r.status == "ok" and "백엔드" in r.text and "인덱스" in r.text and "응답 시간" in r.text
    assert t.transcribe(wav_bytes(6.0)).status == "silent"             # 무음에서 환각 문장을 만들지 않는다(VAD)
