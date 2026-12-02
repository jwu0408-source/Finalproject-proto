"""면접관 음성 합성 서버 (MeloTTS 한국어, CPU). 지원자 서버(8765)가 안에서만 부른다 — 127.0.0.1에만 열고 음성은 저장하지 않는다.

별도 가상환경(.venv-tts, Python 3.10)으로 띄운다(MeloTTS가 앱 환경과 패키지가 맞지 않아 분리):
  .venv-tts\\Scripts\\python.exe tools/tts_server.py [--port 8768]

- POST /synthesize {"text": "...", "speed": 1.0} → audio/wav
- GET  /healthz → {"ok": true}
- 같은 문장은 메모리에 담아 둔 소리를 바로 돌려준다(최근 64개, 디스크에 쓰지 않는다). 질문 글은 tier 3 내용이다.
"""
import argparse
import hashlib
import io
import threading
import time
import types
from collections import OrderedDict

import g2pkk.g2pkk as _g2pkk

_g2pkk.platform = types.SimpleNamespace(system=lambda: "Linux")    # g2pkk의 Windows 경로(eunjeon)는 설치가 안 되어 python-mecab-ko 경로를 쓴다

import soundfile as sf  # noqa: E402
import uvicorn  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.responses import Response  # noqa: E402
from pydantic import BaseModel  # noqa: E402

MAX_CHARS = 600
CACHE_MAX = 64


class Req(BaseModel):
    text: str
    speed: float = 1.0


def build_app() -> FastAPI:
    from melo.api import TTS
    t0 = time.time()
    tts = TTS(language="KR", device="cpu")
    spk = tts.hps.data.spk2id["KR"]
    lock = threading.Lock()                                         # 모델 하나를 한 번에 한 요청만 쓴다
    cache: "OrderedDict[str, bytes]" = OrderedDict()

    def synth(text: str, speed: float) -> bytes:
        key = hashlib.sha256(f"{speed}|{text}".encode("utf-8")).hexdigest()
        if key in cache:
            cache.move_to_end(key)
            return cache[key]
        with lock:
            if key in cache:
                return cache[key]
            audio = tts.tts_to_file(text, spk, None, speed=speed, quiet=True)
            buf = io.BytesIO()
            sf.write(buf, audio, tts.hps.data.sampling_rate, format="WAV")
            cache[key] = buf.getvalue()
            while len(cache) > CACHE_MAX:
                cache.popitem(last=False)
            return cache[key]

    synth("안녕하세요.", 1.0)                                         # 첫 합성이 느리므로(약 20초) 시작할 때 한 번 돌려 둔다
    print(f"TTS 준비 완료 ({time.time() - t0:.0f}s)", flush=True)

    app = FastAPI()

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "cached": len(cache)}

    @app.post("/synthesize")
    def synthesize(b: Req):
        text = " ".join(b.text.split())
        if not text or len(text) > MAX_CHARS:
            raise HTTPException(400, f"글은 1~{MAX_CHARS}자여야 합니다")
        if not 0.5 <= b.speed <= 2.0:
            raise HTTPException(400, "speed는 0.5~2.0이어야 합니다")
        return Response(content=synth(text, b.speed), media_type="audio/wav")

    return app


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8768)
    a = ap.parse_args()
    uvicorn.run(build_app(), host="127.0.0.1", port=a.port, log_level="warning")
