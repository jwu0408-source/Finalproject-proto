"""S1(코딩 3번 준비)의 LLM 호출 어댑터. coding_lab/app/llm.py와 같은 인터페이스(LLMResult·LLMError·call)를 우리 라우터 위에 올렸다.

- 모든 호출은 라우터를 거친다(tier·동의·금지 낱말 검사는 라우터 한 곳). S1 입력은 tier 0·3(지원자 코드는 주석·문자열을 지운 글)이라 외부 경로가 허용된다.
- 단계마다 모델이 다르다(settings llm.s1_models): quick=HyDE, default=리뷰·critic, complex=출제.
- Claude 호출이 실패하거나 JSON이 깨지면 그 단계만 온프레미스로 다시 부른다(계정주 11-05). 401·403(AuthError)은 대체 없이 그대로 멈춘다.
- 어느 쪽이 답했는지는 LLMResult.info()로 남는다(s1_trace.llm_calls).
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

from interview_app.config import Settings
from interview_app.llm.providers import AnthropicProvider, AuthError, LLMError as ProviderError, OllamaProvider
from interview_app.llm.router import LLMRouter

TIERS = ("quick", "default", "complex")


class LLMError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass
class LLMResult:
    text: str = ""
    data: object = None
    provider: str = ""
    model: str = ""
    ms: float = 0
    errors: list = field(default_factory=list)

    def info(self):
        return {"provider": self.provider, "model": self.model, "ms": round(self.ms), "errors": self.errors}


def extract_json(text: str):
    """모델이 ```json 울타리나 앞뒤 문장을 붙여도 JSON 하나만 꺼낸다. 없으면 ValueError."""
    s = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else s
        s = s.rsplit("```", 1)[0]
    i, j = s.find("{"), s.rfind("}")
    if i == -1 or j <= i:
        raise ValueError("JSON 없음")
    return json.loads(s[i:j + 1])


class S1LLM:
    def __init__(self, settings: Settings, *, routers: dict[str, LLMRouter] | None = None, onprem: OllamaProvider | None = None):
        self.settings = settings
        self.fallback = bool(settings.get("llm.s1_ollama_fallback"))
        onprem = onprem or OllamaProvider(settings.get("llm.onprem_model"))
        models, profiles = settings.get("llm.s1_models"), settings.get("llm.s1_profiles")
        self.profiles, self.max_tokens = profiles, settings.get("llm.s1_max_tokens")
        self.routers = routers or {
            t: LLMRouter(settings, external=AnthropicProvider(models[t], version=settings.get("llm.anthropic_version"),
                                                              profiles=settings.get("llm.anthropic_profiles"),
                                                              timeout=settings.get("llm.s1_timeouts")[t]),
                         onprem=onprem)
            for t in TIERS}

    def audit(self) -> list:
        return [r for t in TIERS for r in self.routers[t].audit]

    def call(self, tier: str, prompt: str, as_json: bool = False, step: str = "", *, consent_overseas: bool = True) -> LLMResult:
        res = LLMResult()
        router = self.routers[tier]
        t0 = time.perf_counter()
        order = [("claude", False)] + ([("ollama", True)] if self.fallback else [])
        for name, force_onprem in order:
            consent = consent_overseas and not force_onprem          # 동의 없음·대체 경로는 온프레미스로
            try:
                text = router.call(prompt, (0, 3), node=step or "s1", consent_overseas=consent,
                                   max_tokens=self.max_tokens[tier], profile=self.profiles[tier])
                text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
                if as_json:
                    res.data = extract_json(text)
                p = router.onprem if (force_onprem or not consent_overseas) else router.external
                res.text, res.provider, res.model = text, ("ollama" if p.is_onprem else "claude"), p.model
                res.ms = (time.perf_counter() - t0) * 1000
                return res
            except AuthError:
                raise                                                 # 키 오류는 대체 없이 멈춤
            except ProviderError as e:
                res.errors.append(f"{name}:llm:{str(e)[:200]}")
            except ValueError as e:
                res.errors.append(f"{name}:bad_json:{str(e)[:200]}")
        res.ms = (time.perf_counter() - t0) * 1000
        raise LLMError("all_failed", f"[{step}] Claude·Ollama 모두 실패: " + " / ".join(res.errors))
