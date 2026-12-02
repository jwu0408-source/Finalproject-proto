"""표정 참고 수치 (FR-04b, DB 0025·0031). 얼굴 7감정 → PAD(쾌·각성·지배) → 표정 기반 지표 5개(자신감·안정감·긴장·개방성·열정, 0~100).

**규칙(바뀌지 않는 것)**
- **점수·판정·AI 추천·순위·judge 입력에 쓰지 않는다.** 담당관 화면의 참고 표시뿐이다(judge 입력 해시가 감정 값에 따라 바뀌면 안 된다 — 이 모듈은 S3를 읽지도 쓰지도 않는다).
- **동의가 있고 설정 affect.enabled 일 때만** 분석·저장한다. 동의가 없으면 run 행에 no_consent 만 남기고 값은 저장하지 않는다.
- 영상·프레임은 저장하지 않는다: 프레임은 메모리에서 분석하자마자 버리고, DB에는 7감정 확률·PAD·지표 숫자만 남는다. **나이·성별·인종은 추정하지 않는다**(감정 7개 확률만 읽는다).
- 목소리 감정·얼굴↔목소리 대조는 없다(0031). 해석 낱말('거짓·진실·숨김·의도·정직')은 쓰지 않는다(DB가 거부).
- 실패해도 면접 결과와 S3 진행에는 영향이 없다(run 상태 failed + 사유 코드만 남긴다).
- PAD 좌표표·지표 식은 DB(pad_map·trait_formula_version)가 기준이다. 설정(affect.*)의 값은 DB에 처음 넣을 때만 읽는 **잠정 값**이고 실험 후 확정한다(OPEN-G18).
- 얼굴 모델은 설정 affect.model(기본 HuggingFace trpakov/vit-face-expression, 7감정 출력) — 설계의 DeepFace 와 다른 값이다(계정주 확인 필요).
"""
from __future__ import annotations

import json
import threading

import numpy as np
import psycopg

from interview_app.config import Settings

EMOTIONS = ("angry", "disgust", "fear", "happy", "sad", "surprise", "neutral")
TRAITS = ("confidence", "stability", "tension", "openness", "passion")


class EmotionModel:
    """프레임 한 장 → (얼굴을 찾았는지, 7감정 확률). 모델은 처음 쓸 때 올린다(CPU)."""

    def __init__(self, settings: Settings):
        self.S = settings
        self._lock = threading.Lock()
        self._m = None

    def _load(self):
        with self._lock:
            if self._m is None:
                import cv2
                from transformers import AutoImageProcessor, AutoModelForImageClassification
                name = self.S.get("affect.model")
                proc = AutoImageProcessor.from_pretrained(name)
                model = AutoModelForImageClassification.from_pretrained(name).eval()
                labels = {int(k): v.lower() for k, v in model.config.id2label.items()}
                assert set(labels.values()) == set(EMOTIONS), labels
                self._m = (proc, model, labels, cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml"))
            return self._m

    def analyze(self, rgb: np.ndarray) -> dict[str, float] | None:
        import cv2
        import torch
        proc, model, labels, cascade = self._load()
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        px = self.S.get("affect.min_face_px")
        faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(px, px))
        if len(faces) == 0:
            return None
        x, y, w, h = max(faces, key=lambda f: f[2] * f[3])                          # 가장 큰 얼굴 하나만
        m = int(0.1 * max(w, h))
        crop = rgb[max(0, y - m): y + h + m, max(0, x - m): x + w + m]
        with torch.no_grad():
            p = model(**proc(images=crop, return_tensors="pt")).logits.softmax(-1)[0].tolist()
        return {labels[i]: float(p[i]) for i in range(len(p))}


def analyze_frames(model, frames: list) -> dict:
    """한 문항의 프레임들 → {frames: 장수, found: 얼굴을 찾은 장수, mean: 감정별 평균 확률 또는 None}. 프레임은 여기서 쓰고 버린다."""
    probs = []
    for f in frames:
        try:
            r = model.analyze(f)
        except Exception:                                                           # noqa: BLE001  한 장 실패는 건너뛴다
            r = None
        if r:
            probs.append(r)
    mean = {e: float(np.mean([p[e] for p in probs])) for e in EMOTIONS} if probs else None
    return {"frames": len(frames), "found": len(probs), "mean": mean}


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def pad_of(mean: dict[str, float], pad: dict[str, tuple[float, float, float]]) -> tuple[float, float, float]:
    """PAD = Σ 확률 × 감정별 PAD 좌표(DB pad_map). 확률은 합이 1이 되도록 맞춘다."""
    tot = sum(mean.values()) or 1.0
    return tuple(_clamp(sum(mean[e] / tot * pad[e][k] for e in EMOTIONS), -1.0, 1.0) for k in range(3))


def traits_of(p: float, a: float, d: float, weights: dict[str, list[float]]) -> dict[str, float]:
    """지표 = 50 + 50 × (P·wp + A·wa + D·wd), 0~100로 자른다(식의 가중치는 DB trait_formula_version.description)."""
    return {t: round(_clamp(50 + 50 * (p * w[0] + a * w[1] + d * w[2]), 0, 100), 2) for t, w in weights.items()}


def seed_pad(conn: psycopg.Connection, settings: Settings) -> None:
    """설정의 잠정 PAD 좌표표·지표 식을 DB에 넣는다(이미 있으면 그대로 둔다 — 한번 넣은 판은 고치지 않는다)."""
    ver, tv = settings.get("affect.pad_map_version"), settings.get("affect.trait_formula_version")
    with conn.transaction():
        if not conn.execute("SELECT 1 FROM pad_map_version WHERE version=%s", (ver,)).fetchone():
            conn.execute("INSERT INTO pad_map_version (version, source, note) VALUES (%s,%s,%s)", (ver, settings.get("affect.pad_source"), "잠정 값: 실험 후 확정"))
            for emo, (p, a, d) in settings.get("affect.pad_map").items():
                conn.execute("INSERT INTO pad_map (version, emotion, p, a, d) VALUES (%s,%s,%s,%s,%s)", (ver, emo, p, a, d))
        if not conn.execute("SELECT 1 FROM trait_formula_version WHERE version=%s", (tv,)).fetchone():
            conn.execute("INSERT INTO trait_formula_version (version, description) VALUES (%s,%s)", (tv, json.dumps(settings.get("affect.trait_weights"), ensure_ascii=False)))


def finalize(conn: psycopg.Connection, settings: Settings, application_id: int, results: dict[int, dict], *, model_name: str | None = None) -> str | None:
    """면접이 끝난 뒤 한 번: run 행과(분석된 경우) 문항별 값을 저장한다. 반환 = run 상태(done·failed·no_consent·disabled), 세션이 없으면 None.
    이미 run 행이 있으면 아무것도 하지 않는다(재호출·재시도로 행이 늘지 않음)."""
    sess = conn.execute("SELECT session_id FROM interview_session WHERE application_id=%s", (application_id,)).fetchone()
    if sess is None:
        return None
    sid = sess[0]
    have = conn.execute("SELECT status FROM interview_affect_run WHERE session_id=%s", (sid,)).fetchone()
    if have:
        return have[0]
    consent = bool((conn.execute("SELECT agreed FROM applicant_consents WHERE application_id=%s AND kind='affect'", (application_id,)).fetchone() or (False,))[0])
    enabled = bool(settings.get("affect.enabled"))
    ver, tv = settings.get("affect.pad_map_version"), settings.get("affect.trait_formula_version")
    with conn.transaction():
        if not enabled or not consent:
            st = "disabled" if not enabled else "no_consent"
            conn.execute("INSERT INTO interview_affect_run (session_id, consent, enabled, status) VALUES (%s,%s,%s,%s)", (sid, consent, enabled, st))
            return st
        pad_rows = {r[0]: (r[1], r[2], r[3]) for r in conn.execute("SELECT emotion, p, a, d FROM pad_map WHERE version=%s", (ver,)).fetchall()}
        tf = conn.execute("SELECT description FROM trait_formula_version WHERE version=%s", (tv,)).fetchone()
        good = {i: r for i, r in results.items() if r and r["frames"] > 0}
        reason = "NO_PAD_MAP" if set(pad_rows) != set(EMOTIONS) or tf is None else ("NO_FRAMES" if not good else None)
        if reason:
            conn.execute("INSERT INTO interview_affect_run (session_id, consent, enabled, status, fail_reason, face_model, face_backend) VALUES (%s,true,true,'failed',%s,%s,%s)",
                         (sid, reason, model_name, settings.get("affect.face_backend")))
            return "failed"
        weights = json.loads(tf[0])
        conn.execute("""INSERT INTO interview_affect_run (session_id, consent, enabled, status, face_model, face_backend, pad_map_version, trait_formula_version)
                        VALUES (%s,true,true,'done',%s,%s,%s,%s)""", (sid, model_name, settings.get("affect.face_backend"), ver, tv))
        turns = {r[0] for r in conn.execute("SELECT item FROM interview_turn WHERE session_id=%s", (sid,)).fetchall()}
        for item, r in sorted(good.items()):
            if item not in turns:
                continue
            low = r["found"] < settings.get("affect.min_face_frames")
            conn.execute("INSERT INTO interview_affect (session_id, item, face_frames, face_found, low_sample) VALUES (%s,%s,%s,%s,%s)", (sid, item, r["frames"], r["found"], low))
            if r["mean"] is None:
                continue
            for emo, v in r["mean"].items():
                conn.execute("INSERT INTO interview_affect_value (session_id, item, modality, axis, value) VALUES (%s,%s,'face',%s,%s)", (sid, item, emo, v))
            p, a, d = pad_of(r["mean"], pad_rows)
            conn.execute("INSERT INTO interview_affect_pad (session_id, item, p, a, d) VALUES (%s,%s,%s,%s,%s)", (sid, item, p, a, d))
            for t, v in traits_of(p, a, d, weights).items():
                conn.execute("INSERT INTO interview_affect_trait (session_id, item, trait, value) VALUES (%s,%s,%s,%s)", (sid, item, t, v))
        return "done"
