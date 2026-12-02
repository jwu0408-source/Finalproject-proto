"""S3 judge 출력 스키마 (S3 종합 평가 TRD v0.2 4.2). judge는 새로 채점하지 않고, 기록된 답변과 문항별 의견을 모아 묶으며 모든 문장에 근거(refs)를 붙인다.
숫자는 쓰지 않는다(보고서에서 코드가 채움)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Src = Literal["turn", "coding", "screening", "resume_skill", "resume_essay"]
Match = Literal["일치", "이력서보다 낮음", "이력서에 없음", "해당 없음"]
Conclusion = Literal["recommend", "extra_interview", "not_recommend"]
TalentLabel = Literal["드러남", "일부", "근거 없음"]


class Ref(BaseModel):
    src: Src
    id: str                                    # 화상 item · 코딩 문항(1·2·3) · 1차 요건 ID · resume_skill_id · '기술수행경험'
    quote: str | None = None                   # 원문 인용 (이력서는 가린 글)


class Point(BaseModel):
    text: str                                  # 숫자·점수·합불 낱말 없음
    refs: list[Ref] = Field(min_length=1)      # 1개 이상
    repeated: bool = False                     # 약점: 2개 문항 이상 반복
    algo_types: list[str] = []                 # 코딩 근거면 필수, algo_type 키
    resume_match: Match = "해당 없음"


class TalentItem(BaseModel):
    talent_id: str                             # TAL-02 항목 ID (OWN·COL·INT·CUS·GRW)
    label: TalentLabel
    text: str
    refs: list[Ref] = []                       # 드러남·일부면 1개 이상 (검사는 verify)


class FinalJudge(BaseModel):
    tech_strengths: list[Point] = []
    tech_weaknesses: list[Point] = []
    nontech: list[TalentItem] = []
    contradictions: list[Point] = []           # → 확인 필요 칸
    overall: str = ""
    conclusion: Conclusion
    conclusion_reason: str
    conclusion_refs: list[Ref] = []            # 2개 이상 (검사는 verify V5)
    followup_questions: list[str] = []         # extra_interview일 때 2~3개
