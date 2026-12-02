"""시험 모드 전용: '시험용 응시자'를 만드는 이력서 생성과 작업 실행기.

- 이력서는 가상 데이터다(직군마다 그 공고의 필수 요건에 맞춘 한 명). 이름은 호출한 쪽이 정한다(지원자1·지원자2).
- 이력서의 이메일 칸 = 응시 안내 메일을 받는 주소다. 서버는 환경변수 TEST_MAIL_TO 로 고정해서 쓴다(화면에서 임의 주소를 받지 않는다).
- 실제 지원과 같은 경로를 탄다: 접수 → AI 1차 평가 → 합격 기록(담당관 이름으로) → 응시 링크 발급 → 메일. 상태는 그래프 노드가 바꾼다.
"""
from __future__ import annotations

import copy
import json
import secrets
import threading
import time
from pathlib import Path

FX = Path(__file__).resolve().parents[2] / "db_lab" / "fixtures"
FAMILIES = ("BE", "FE", "DATA", "AI", "EMB")


def pii(name, g, birth, phone, mail):
    return {"name": name, "gender": g, "birth_date": birth, "phone": phone, "email": mail, "address": "서울특별시 (가상 주소)", "github_url": "https://github.com/example"}


def proj(title, topic, start, end, n, motivation, env, role, process, reflection):
    return {"title": title, "topic": topic, "url": "https://example.com/p", "start_date": start, "end_date": end, "team_size": n, "motivation": motivation,
            "env_raw": env, "role": role, "process_result": process, "reflection": reflection}


def base(code, posting, headline, p, edu, careers, skills, projects, essays, awards=None, certs=None, trainings=None):
    return {"candidate_code": code, "posting_code": posting, "as_of": "2026-11-15", "form_version": "v0.3", "file_name": f"{code}.pdf", "file_sha256": (code.encode().hex() * 8)[:64],
            "headline": headline, "pii": p, "educations": edu, "awards": awards or [], "careers": careers, "certs": certs or [], "trainings": trainings or [],
            "skills": skills, "projects": projects, "essays": essays, "warnings": []}


def sk(field, text, desc):
    return {"field_raw": field, "skill_text_raw": text, "description": desc, "is_empty": False}


def career(co, role, s, e, months, total, summary, detail):
    return {"company": co, "role": role, "start_ym": s, "end_ym": e, "months": months, "total_text": total, "summary_line": summary, "duty_detail": detail, "is_relevant": True}


def build():
    out = {}
    out["BE"] = json.loads(open(str(FX / "T01_kim.json"), encoding="utf-8").read())               # 백엔드는 기존 시험 이력서(요건 충족)
    out["BE"].update(candidate_code="CHK5_BE", posting_code="JP-BE-01", file_sha256="b" * 64, file_name="CHK5_BE.pdf")

    out["FE"] = base("CHK5_FE", "JP-FE-01", "React와 TypeScript로 실제 사용자가 쓰는 예매 화면을 만든 프론트엔드 신입입니다.",
        pii("정하윤", "여", "2002-05-09", "010-0000-2001", "hayun.jung@example.com"),
        [{"start_ym": "2020-03-01", "end_ym": "2025-02-01", "school": "가온대학교", "major": "소프트웨어학과", "gpa": 3.8, "gpa_scale": 4.5, "status": "졸업"}],
        [career("나루소프트", "프론트엔드 인턴", "2025-03-01", "2025-08-01", 6, "총 6개월", "React·TypeScript 예매 화면 개발, 좌석 선택 UI 개선",
                "React와 TypeScript로 공연 예매 서비스의 좌석 선택 화면과 결제 확인 화면을 구현했습니다. 서버 응답 상태에 따라 로딩·실패·재시도 화면을 나누고, 컴포넌트 단위 테스트를 작성했습니다. 실제 운영 서비스에 배포되어 하루 수백 명이 사용했습니다.")],
        [sk("프론트엔드", "TypeScript, React", "좌석 선택·결제 확인 화면, 상태 관리와 폼 검증 구현"), sk("테스트", "Jest, React Testing Library", "컴포넌트·사용자 흐름 테스트 작성"),
         sk("도구", "Vite, Git", "빌드와 코드 리뷰 협업")],
        [proj("축제 좌석 예매 화면", "학교 축제 공연 좌석 예매 웹", "2024-09-01", "2024-11-30", 4, "줄 서서 예매하던 방식을 웹 화면으로 바꿔 대기 시간을 줄이는 팀 프로젝트입니다.",
              "TypeScript, React 18, Vite, Jest, GitHub Actions", "프론트엔드 담당. 좌석 지도 화면, 선택 상태 관리, 결제 확인 화면과 오류 화면을 TypeScript와 React로 구현했습니다.",
              "좌석 선택 상태를 한 곳에서 관리하고 서버가 알려 주는 선점 실패를 화면에 즉시 반영했습니다. 실제 축제 기간에 약 800명이 사용했고, 사용자 피드백으로 좌석 확대 동작을 고쳤습니다. 화면 테스트 42개를 작성해 배포 전에 실행했습니다.",
              "실제 사용자의 화면 사용 기록을 보고 고치는 과정에서 예외 상태를 먼저 설계해야 한다는 점을 배웠습니다.")],
        {"지원동기": "사용자가 직접 보는 화면에서 문제를 줄이는 일에 관심이 있습니다. 소프트웨어학과에서 웹 화면을 배우고, 인턴과 프로젝트에서 React와 TypeScript로 실제 사용자가 쓰는 예매 화면을 만들었습니다. 이 경험을 예매 화면 개발에 이어 가고 싶어 지원했습니다.",
         "기술수행경험": "축제 예매 화면에서 두 사람이 같은 좌석을 동시에 고르는 문제가 있었습니다. 서버 응답의 선점 실패 코드를 화면 상태에 연결해 선택이 취소되었음을 바로 알려 주도록 TypeScript 타입으로 응답을 정리하고 React 상태로 반영했습니다. 테스트로 재현하고 고친 뒤 실제 운영에서 같은 문의가 사라졌습니다.",
         "입사후포부": "먼저 담당 화면의 사용 흐름과 오류 상태를 익히고, 작은 개선부터 테스트와 함께 배포하겠습니다. 사용자 문의와 오류 기록을 보며 화면을 개선하고 근거를 팀에 공유하겠습니다.",
         "성격장단점": "장점은 사용자의 입장에서 화면을 확인하는 습관입니다. 단점은 세부 화면에 오래 머무는 편이라, 지금은 화면 단위로 시간을 정해 팀과 먼저 공유합니다."})

    out["DATA"] = base("CHK5_DATA", "JP-DATA-01", "SQL로 정산 데이터를 집계하고 형식이 다른 파일을 정리해 원본과 대조해 온 데이터 분석가입니다.",
        pii("오세준", "남", "1997-02-11", "010-0000-2002", "sejun.oh@example.com"),
        [{"start_ym": "2016-03-01", "end_ym": "2022-02-01", "school": "한결대학교", "major": "통계학과", "gpa": 3.6, "gpa_scale": 4.5, "status": "졸업"}],
        [career("다온페이", "데이터 분석", "2022-03-01", "2026-02-01", 48, "총 4년", "PostgreSQL 정산 집계, 파일 정리 자동화, 중복 이벤트 제거와 원본 대조",
                "PostgreSQL에서 SQL로 일·월 정산을 집계했고, 가맹점마다 형식이 다른 CSV·엑셀 파일을 하나의 표로 정리하는 Python 스크립트를 만들었습니다. 이벤트 ID로 같은 이벤트가 두 번 집계되지 않게 중복을 제거하고, 집계 결과를 원본 거래 건수·금액과 대조하는 검증 쿼리를 매 배치마다 실행했습니다.")],
        [sk("데이터", "SQL, PostgreSQL", "정산 집계·윈도 함수·중복 제거 쿼리 작성"), sk("데이터 정리", "Python, Pandas", "형식이 다른 CSV·엑셀 파일 정리"), sk("검증", "dbt, pytest", "집계 결과 대조 검증 자동화")],
        [proj("정산 집계 검증 배치", "정산 집계 자동화와 원본 대조", "2024-03-01", "2024-09-30", 3, "수작업 집계의 중복과 누락을 줄이는 프로젝트입니다.",
              "PostgreSQL, Python, Pandas, pytest", "집계 SQL과 검증 쿼리 담당.",
              "이벤트 ID 기준으로 같은 이벤트가 두 번 집계되지 않게 고유 키와 중복 제거 쿼리를 적용했습니다. 집계 결과를 원본 거래와 건수·금액 기준으로 대조해 불일치 17건을 찾아 원인을 고쳤습니다. 이후 6개월 동안 정산 정정 요청이 월 12건에서 2건으로 줄었습니다.",
              "집계 결과는 반드시 원본과 대조해야 신뢰할 수 있음을 배웠습니다.")],
        {"지원동기": "숫자가 정확해야 사람들이 안심하고 쓰는 정산 데이터에 관심이 있습니다. 4년간 SQL로 정산을 집계하고 파일을 정리하며 중복과 누락을 줄여 왔고, 그 경험을 정산 데이터 정리 업무에 쓰고 싶어 지원했습니다.",
         "기술수행경험": "가맹점 파일이 재전송되면 같은 이벤트가 두 번 집계되는 문제가 있었습니다. 이벤트 ID에 고유 제약을 두고 중복 제거 쿼리를 만들었으며, 집계 결과를 원본 건수·금액과 대조하는 검증을 배치마다 실행하게 했습니다. 적용 뒤 중복 집계가 사라졌습니다.",
         "입사후포부": "먼저 정산 데이터의 흐름과 기준을 익히고, 집계와 원본 대조를 자동화해 정정 요청을 줄이겠습니다. 검증 결과와 근거를 팀에 공유하겠습니다.",
         "성격장단점": "장점은 숫자를 끝까지 대조하는 꼼꼼함입니다. 단점은 확인이 길어지는 점이라, 대조 기준을 문서로 정해 시간을 줄였습니다."})

    out["AI"] = base("CHK5_AI", "JP-AI-01", "딥러닝으로 흉부 영상 모델을 학습하고 환자 단위 분할과 소견별 지표로 평가해 온 AI 개발자입니다.",
        pii("한지우", "여", "1996-08-23", "010-0000-2003", "jiwoo.han@example.com"),
        [{"start_ym": "2015-03-01", "end_ym": "2021-02-01", "school": "하늘대학교", "major": "전기정보공학과", "gpa": 3.9, "gpa_scale": 4.5, "status": "졸업"}],
        [career("루미헬스", "AI 모델 개발", "2021-03-01", "2025-12-01", 57, "총 4년 9개월", "PyTorch 흉부 영상 분류 모델 학습, 환자 단위 분할, 소견별 민감도·특이도 평가",
                "PyTorch로 흉부 영상 소견 분류 모델을 학습하고 소견별 AUROC와 민감도·특이도로 평가했습니다. 같은 환자의 영상이 학습과 검증에 섞이지 않도록 환자 단위로 분할을 직접 설계하고 점검했으며, 드문 소견은 가중 손실과 오버샘플링으로 클래스 불균형을 다뤘습니다.")],
        [sk("딥러닝", "Python, PyTorch", "영상 분류 모델 학습·평가 파이프라인 구현"), sk("평가", "scikit-learn", "소견별 AUROC·민감도·특이도 계산"), sk("데이터", "Pandas, DICOM", "환자 단위 분할과 라벨 정리")],
        [proj("흉부 영상 소견 분류", "다중 소견 분류 모델", "2023-03-01", "2023-12-31", 5, "판독 보조를 위해 여러 소견을 분류하는 모델을 만드는 프로젝트입니다.",
              "Python, PyTorch, scikit-learn, DICOM", "모델 학습과 평가 담당.",
              "환자 ID 기준으로 학습·검증·시험 분할을 설계해 같은 환자가 섞이지 않는지 점검 스크립트로 확인했습니다. 환자 수가 적은 소견은 가중 손실과 오버샘플링으로 불균형을 처리하고, 민감도와 특이도를 함께 보며 임계값을 정했습니다. 희귀 소견 민감도가 0.41에서 0.68로 올랐습니다.",
              "분할 단계의 누수를 막지 않으면 지표가 과대평가된다는 점을 배웠습니다.")],
        {"지원동기": "의료 영상 판독을 돕는 모델에 관심이 있습니다. 4년 넘게 PyTorch로 흉부 영상 모델을 학습하고 소견별 지표로 평가해 왔고, 이 경험을 판독 보조 모델 개발에 쓰고 싶어 지원했습니다.",
         "기술수행경험": "같은 환자의 영상이 학습과 검증에 섞여 지표가 높게 나오는 문제를 발견해 환자 ID 기준 분할을 설계하고 점검 스크립트로 확인했습니다. 드문 소견은 가중 손실과 오버샘플링으로 다루고 민감도와 특이도를 함께 평가해 임계값을 정했습니다.",
         "입사후포부": "먼저 판독 보조 모델의 데이터와 평가 기준을 익히고, 분할과 평가 점검을 자동화하겠습니다. 근거와 한계를 함께 공유하겠습니다.",
         "성격장단점": "장점은 지표를 의심하고 검증하는 습관입니다. 단점은 실험을 오래 붙잡는 점이라 실험 단위로 기한을 정해 공유합니다."})

    out["EMB"] = base("CHK5_EMB", "JP-EMB-01", "드론 비행 제어 소프트웨어의 상태 머신·통신 단절 대응·시뮬레이터 시험 체계를 설계해 온 시니어 임베디드 개발자입니다.",
        pii("문태양", "남", "1990-12-02", "010-0000-2004", "taeyang.moon@example.com"),
        [{"start_ym": "2009-03-01", "end_ym": "2015-02-01", "school": "바다대학교", "major": "전자공학과", "gpa": 3.5, "gpa_scale": 4.5, "status": "졸업"}],
        [career("스카이모션", "임베디드 소프트웨어", "2015-03-01", "2026-02-01", 132, "총 11년", "드론 센서 처리, 상태 머신, 통신 단절 대응, 시뮬레이터·실기 시험 체계 설계",
                "자이로·가속도·거리 센서를 읽어 기체 자세를 계산하는 C++ 프로그램을 만들었습니다. 비행 모드를 상태 머신으로 정리하고, 통신이 끊기면 정해진 시간 뒤 제자리 대기 후 복귀하는 동작을 설계했습니다. 모든 변경은 시뮬레이터에서 먼저 시험한 뒤 실기에 올렸고, 안전 기능의 구조와 시험 체계를 설계해 시뮬레이터와 실기 시험을 짝으로 관리했습니다.")],
        [sk("임베디드", "C++, C, RTOS", "센서 처리와 제어 루프 구현"), sk("드론", "PX4, ROS 2, MQTT", "비행 제어·통신 연동"), sk("시험", "Python, 시뮬레이터", "시뮬레이터 시나리오와 실기 시험 자동화")],
        [proj("통신 단절 안전 복귀", "드론 통신 끊김 대응", "2022-03-01", "2022-12-31", 6, "통신이 끊긴 기체가 안전하게 복귀하도록 동작을 설계하는 프로젝트입니다.",
              "C++, PX4, ROS 2, MQTT, 시뮬레이터", "설계와 시험 체계 담당.",
              "통신 단절 시 대기·복귀·착륙으로 이어지는 상태 머신을 설계하고 시뮬레이터에서 120개 단절 시나리오를 먼저 시험한 뒤 실기 18회로 짝을 맞춰 검증했습니다. 안전 기능별 시험 항목과 통과 기준을 문서화해 시뮬레이터와 실기 결과를 한 표로 관리했습니다.",
              "실기 전에 시뮬레이터에서 먼저 시험해야 위험을 줄일 수 있음을 배웠습니다.")],
        {"지원동기": "기체가 스스로 안전하게 동작하도록 만드는 일에 관심이 있습니다. 11년간 드론 센서 처리와 상태 머신, 통신 단절 대응을 설계했고, 그 경험을 드론 기체 소프트웨어에 쓰고 싶어 지원했습니다.",
         "기술수행경험": "통신이 끊긴 기체가 제어를 잃는 문제를 상태 머신으로 정리해 단절 시 동작을 설계했습니다. 시뮬레이터에서 120개 시나리오를 먼저 시험하고 실기 18회로 확인했으며, 시험 항목을 한 표로 관리했습니다.",
         "입사후포부": "먼저 기체 소프트웨어의 구조와 시험 체계를 익히고, 안전 기능의 시험을 시뮬레이터와 실기 짝으로 정리하겠습니다. 후배가 같은 방식으로 시험하도록 기준을 공유하겠습니다.",
         "성격장단점": "장점은 위험을 먼저 가정해 보는 습관입니다. 단점은 보수적인 판단이 길어지는 점이라 시험 기준을 정해 판단 시간을 줄였습니다."})
    return out




def build_resume(family: str, code: str, posting_code: str, name: str, email: str, phone: str = "010-0000-9000") -> dict:
    """직군에 맞는 가상 이력서 한 장. 알 수 없는 직군은 백엔드 이력서를 쓴다."""
    raw = copy.deepcopy(build().get(family) or build()["BE"])
    raw.update(candidate_code=code, posting_code=posting_code, file_name=f"{code}.pdf", file_sha256=(code.encode().hex() * 8)[:64])
    raw["pii"] = {**raw["pii"], "name": name, "email": email, "phone": phone}
    return raw


class Jobs:
    """시험용 응시자 만들기 작업의 진행 상황(서버 메모리). 오래 걸려서(약 2분) 뒤에서 돌리고 화면이 물어본다."""

    def __init__(self):
        self._j: dict[str, dict] = {}
        self._lock = threading.Lock()

    def create(self, **info) -> str:
        jid = secrets.token_hex(4)
        with self._lock:
            self._j[jid] = {"step": "queued", "message": "준비 중", "done": False, "error": None, "result": None, "at": time.time(), **info}
            if len(self._j) > 50:                                          # 오래된 것부터 버린다
                for k in sorted(self._j, key=lambda k: self._j[k]["at"])[:-50]:
                    self._j.pop(k, None)
        return jid

    def set(self, jid: str, **kw) -> None:
        with self._lock:
            if jid in self._j:
                self._j[jid].update(kw)

    def get(self, jid: str) -> dict | None:
        with self._lock:
            return dict(self._j[jid]) if jid in self._j else None
