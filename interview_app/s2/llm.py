"""S2 LLM 호출 어댑터: rag_lab/exp/llm.py의 Router.call(이름, min_tier, 목적, validate, **채울 값)과 같은 모양을 우리 LLMRouter 위에 올렸다.

- tier 판단·동의·금지 낱말 검사는 LLMRouter 한 곳이 한다(tier 1·2 → 온프레미스 assert). 여기서는 하지 않는다.
- 출력은 JSON. 형식이 틀리거나 validate가 걸리면 이유를 붙여 한 번만 다시 요청한다(FT-05).
- 호출마다 추적 기록(trace)을 남긴다: 프롬프트 원문·답변은 남기지 않는다(개인정보·tier 1·2). 6단계 이후 interview_llm_call에 쌓는다.
- 401·403(AuthError)은 그대로 던져 멈춘다. 그 밖의 호출 실패는 (None, 기록)을 돌려주고 호출한 쪽이 대체 경로로 간다.
"""
from __future__ import annotations

import time
from typing import Callable

from interview_app.config import Settings
from interview_app.llm.providers import AuthError, LLMError
from interview_app.llm.router import LLMRouter
from interview_app.s2.lab.text import parse_json, prompt_version, render


class LabRouter:
    def __init__(self, settings: Settings, router: LLMRouter, *, consent_api: bool = True, thread: str | None = None):
        self.router, self.consent, self.thread = router, consent_api, thread
        self.max_tokens, self.profile = settings.get("llm.s2_max_tokens"), settings.get("llm.s2_profile")
        self.trace: list[dict] = []
        self.banned: list[str] = []                       # 외부로 나가는 글에 남으면 안 되는 낱말(보내기 직전 재검사)

    def call(self, name: str, min_tier: int, purpose: str, validate: Callable[[dict], str | None] | None = None, **fill):
        """반환: (dict 또는 None, 기록). validate(dict) → None(통과) 또는 오류 설명."""
        prompt = render(name, **fill)
        tier = min_tier if min_tier in (1, 2) else 3      # tier 0(기준 문서)은 공개와 같게 본다(11-07)
        out, last_err = None, ""
        for attempt in (1, 2):
            p = prompt if attempt == 1 else prompt + f"\n\n앞의 출력이 규칙에 맞지 않았습니다 ({last_err}). 예시의 키를 그대로 쓴 JSON만 다시 출력하세요."
            t0 = time.time()
            call_err, text = "", ""
            try:
                text = self.router.call(p, (tier,), node=purpose, consent_overseas=self.consent, banned_words=self.banned,
                                        max_tokens=self.max_tokens, profile=self.profile)
            except AuthError:
                raise
            except LLMError as e:
                call_err = str(e)[:300]
            a = self.router.audit[-1]
            rec = {"thread": self.thread, "ts": t0, "purpose": purpose, "prompt": name, "prompt_version": prompt_version(name),
                   "provider": a.provider, "model": a.model, "min_tier": min_tier, "tokens_in": None, "tokens_out": None,
                   "seconds": round(time.time() - t0, 2), "attempt": attempt, "ok": False}
            data = parse_json(text)
            last_err = call_err or ("JSON이 아님" if data is None else (validate(data) if validate else None))
            rec["ok"] = data is not None and not last_err
            rec["error"] = last_err or ""
            self.trace.append(rec)
            if rec["ok"]:
                return data, rec
            if call_err:                                  # 연결 오류는 다시 시도하지 않음
                break
            out = data
        return None, {"error": last_err, "raw": out}
