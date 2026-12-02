"""PDF 표 읽기: 보유기술 표·프로젝트 소개서 표를 모델이 아니라 PDF 표 구조에서 코드가 읽는다 (모델이 설명이 두 줄로 접힌 행을 어긋나게 읽고,
작업과정 및 성과·느낀점/성장점을 읽지 못하던 문제). 정답은 시험 PDF 옆의 원본 JSON. 모델은 부르지 않는다."""
import glob
import json
from pathlib import Path

import pytest

from interview_app.s0 import pdf_extract as P

ROOT = Path(__file__).resolve().parent.parent
PDFS = sorted(glob.glob(str(ROOT / "추천_이력서_시험" / "*.pdf")))
SKILL_KEYS = ("field_raw", "skill_text_raw", "description")
PROJECT_KEYS = ("title", "topic", "url", "motivation", "env_raw", "role", "process_result", "reflection", "start_date", "end_date", "team_size")


@pytest.mark.skipif(not PDFS, reason="시험 PDF 없음")
@pytest.mark.parametrize("pdf", PDFS, ids=[Path(p).stem for p in PDFS])
def test_skills_and_projects_match_the_source_data(pdf):
    src = json.loads(Path(pdf[:-4] + ".json").read_text(encoding="utf-8"))
    raw = {"skills": [{"field_raw": "모델이 잘못 읽은 값"}], "projects": [{"result": "옛 칸"} for _ in src["projects"]]}
    done = P.apply_tables(raw, Path(pdf).read_bytes())
    assert "skills" in done
    assert [{k: s.get(k) for k in SKILL_KEYS} for s in raw["skills"]] == [{k: s.get(k) for k in SKILL_KEYS} for s in src["skills"]]
    for got, want in zip(raw["projects"], src["projects"]):
        assert {k: got.get(k) for k in PROJECT_KEYS} == {k: want.get(k) for k in PROJECT_KEYS}
        assert "result" not in got                                       # 옛 읽기 형식의 칸은 없앤다


def test_wrapped_narrow_field_name_is_joined_and_long_text_is_read():
    pdf = ROOT / "이력서_김도윤_v0.3_수정본.pdf"
    if not pdf.exists():
        pytest.skip("시험 PDF 없음")
    raw: dict = {}
    P.apply_tables(raw, pdf.read_bytes())
    fields = [s["field_raw"] for s in raw["skills"]]
    assert "프론트엔드 개발" in fields                                      # 좁은 분야 칸에서 '개 / 발'로 접힌 것
    assert len(raw["skills"]) == 10
    pr = raw["projects"][0]
    assert pr["process_result"].startswith("요청별 중복 키와 주문 상태 전이 규칙")
    assert pr["reflection"].startswith("구현 전에 상태와 데이터 제약을 합의해야")
    assert (pr["topic"], pr["title"]) == ("주문·재고 통합 관리 서비스", "오더노트")


def test_no_tables_leaves_the_model_values_untouched():
    raw = {"skills": [{"field_raw": "그대로"}], "projects": [{"title": "그대로"}]}
    assert P.apply_tables(raw, b"%PDF-1.4 not really") == []
    assert raw["skills"][0]["field_raw"] == "그대로" and raw["projects"][0]["title"] == "그대로"
