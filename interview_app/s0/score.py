"""S0 score 노드 (10_architecture §3 노드 5). screening_hr_v6 평가는 lab/evaluate.py(복사본)가 하고,
이 파일은 그 평가가 쓰는 LLM 호출을 우리 라우터로 연결한다.

- 외부 경로는 라우터가 tier·금지 낱말을 마지막으로 다시 검사한다(evaluate의 preflight와 이중).
- LLM이 실패하면 evaluate가 verify_status='failed'(결론 NULL)로 저장한다 = '자동 정리 실패'. 그래프는 멈추지 않는다.
- 401·403(AuthError)만 멈춘다: evaluate의 `except LLMError`에 잡히지 않게 AuthStop으로 바꿔 던진다.
- 이 노드는 applications.status를 바꾸지 않는다(상태 변경은 save_decision 한 곳).
"""
from __future__ import annotations

import psycopg

from interview_app.llm.providers import AuthError
from interview_app.llm.router import LLMRouter
from interview_app.s0.lab.cfg import MAX_TOKENS_EVAL
from interview_app.s0.lab.evaluate import evaluate
from interview_app.s0.lab.retrieve import app_context


class AuthStop(Exception):
    """LLM 인증 오류(401·403). 재시도 없이 그래프를 멈춘다."""


def extract_json(text: str) -> str:
    """모델이 ```json 울타리나 앞뒤 문장을 붙여도 JSON 객체 하나만 꺼낸다. 없으면 원문 그대로 (검증기가 JSON_ERROR로 잡음)."""
    s = text.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else s
        s = s.rsplit("```", 1)[0]
    i, j = s.find("{"), s.rfind("}")
    return s[i:j + 1] if i != -1 and j > i else text


class RouterChat:
    """evaluate가 부르는 llm(system, user, code) → JSON 글. 호출은 라우터 한 곳으로 간다."""

    def __init__(self, router: LLMRouter, *, consent_overseas: bool = True):
        self.router, self.consent = router, consent_overseas
        self._tiers: tuple[int, ...] = ()
        self._banned: list[str] = []

    @property
    def name(self) -> str:
        p = self.router.external if self.consent else self.router.onprem
        return f"{p.name}:{p.model}"

    def bind(self, *, tiers, banned) -> None:
        self._tiers, self._banned = tuple(sorted(tiers)), list(banned)

    def __call__(self, system: str, user: str, code: str) -> str:
        try:
            text = self.router.call(user, self._tiers, node="score", system=system, max_tokens=MAX_TOKENS_EVAL,
                                    consent_overseas=self.consent, banned_words=self._banned, profile="eval")
        except AuthError as e:
            raise AuthStop(str(e)) from None
        return extract_json(text)


def score_node(conn: psycopg.Connection, router: LLMRouter, application_id: int, *, consent_overseas: bool = True) -> dict:
    """평가 1건 실행·저장. 돌려주는 값은 State에 넣을 키와 flags뿐(원문·프롬프트는 돌려주지 않는다)."""
    with conn.cursor() as cur:
        ctx = app_context(cur, application_id)
    res = evaluate(conn, application_id, ctx, RouterChat(router, consent_overseas=consent_overseas))
    row = conn.execute("""SELECT evaluation_id FROM screening_evaluations WHERE application_id=%s
                          ORDER BY evaluation_id DESC LIMIT 1""", (application_id,)).fetchone()
    flags = [i.split(":", 1)[0] for i in res["issues"]]
    out = res.get("out") if res["status"] == "passed" else None
    return {"status": res["status"],                     # passed | failed | blocked(보내지 않음)
            "screening_id": str(row[0]) if row and res["status"] in ("passed", "failed") else None,
            "conclusion": (out or {}).get("conclusion"),
            "flags": flags}
