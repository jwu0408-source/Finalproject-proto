"""S2 vendored 모듈이 쓰는 기준값을 config/settings.yaml에서 한 곳으로 읽는다 (코드에 숫자 금지)."""
from interview_app.config import load_settings

S = load_settings()
Q_MAX = S.get("interview.question_max_chars")               # 말로 읽는 질문 (공백 포함)
SIT_MAX = S.get("interview.situation_card_max_chars")       # 본 질문 상황 카드
REPEAT_Q = S.get("interview.regen_overlap")                 # 꼬리 질문 (앞 질문 겹침 + 직전 답변 겹침) 문턱
REPEAT_A = S.get("interview.repeat_cap.ratio")              # 직전 답변과 겹침 문턱
REPEAT_NGRAM = S.get("interview.repeat_cap.ngram")
QUOTE_CHARS = S.get("interview.quote_overlap.chars")
QUOTE_RATIO = S.get("interview.quote_overlap.ratio")
T_CONTRA = S.get("interview.nli.contradiction_reject")
T_ENTAIL = S.get("interview.nli.entail_pass")
PREMISE_COVER = S.get("interview.premise_cover.min")
PREMISE_COVER_NEW = S.get("interview.premise_cover.min_new")
