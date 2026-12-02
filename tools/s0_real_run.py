"""S0 실제 구성 점검 (실제 Anthropic·bge-m3·bge-reranker·PostgresSaver, 운영 DB와 같은 0031 DB).
  python tools/s0_real_run.py --db postgresql://postgres:1234@127.0.0.1:5432/postgres [--decide]
- 코퍼스가 비어 있으면 db_lab/corpus를 bge-m3 벡터까지 적재(판 1110b).
- fixtures T01·T02·B07: ingest → split_store(가린 글 요약 + 벡터) → S0 그래프 → hr_screen 대기.
- --decide: 담당관 역할을 흉내 내 pass·reject·hold를 넣는다(시험용 데이터).
키 값은 출력하지 않는다. 이름·연락처·링크 토큰도 출력하지 않는다.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "db_lab")]

from interview_app.config import load_env, load_settings          # noqa: E402
from interview_app.db import connect                               # noqa: E402
from interview_app.graph.checkpoint import open_checkpointer       # noqa: E402
from interview_app.llm.providers import AnthropicProvider, OllamaProvider  # noqa: E402
from interview_app.llm.router import LLMRouter                     # noqa: E402
from interview_app.s0.graph import build_s0_graph, resume, run_config, start  # noqa: E402
from interview_app.s0.ingest import ingest, split_store            # noqa: E402
from interview_app.s0.lab.common import BgeM3Embedder, RouterSummarizer  # noqa: E402
from interview_app.s0.lab.rerank import BgeReranker                # noqa: E402

DECISIONS = {"T01": "pass", "T02": "reject", "B07": "pass"}   # B07은 hold 뒤 pass 경로도 아래에서 확인


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--decide", action="store_true")
    ap.add_argument("--codes", default="T01,T02,B07")
    a = ap.parse_args()
    load_env()
    S = load_settings()
    router = LLMRouter(S, external=AnthropicProvider(version=S.get("llm.anthropic_version"),
                                                     profiles=S.get("llm.anthropic_profiles")),
                       onprem=OllamaProvider(S.get("llm.onprem_model")))
    embedder, reranker = BgeM3Embedder("cpu"), BgeReranker("cpu")
    url = a.db

    with connect(url) as c:
        n = c.execute("SELECT count(*) FROM doc_chunks").fetchone()[0]
        if n == 0:
            from load import load_docs
            t = time.time()
            for f in sorted((ROOT / "db_lab" / "corpus").glob("*.md")):
                load_docs.load_file(c, f, load_docs.parse_file(f), False, embedder)
            c.execute("SELECT snapshot_corpus(%s, %s)", (S.get("versions.corpus_version"), "s0 real run"))
            c.commit()
            print(f"코퍼스 적재 + 벡터: {time.time() - t:.0f}s")

    with open_checkpointer(url) as saver:
        graph = build_s0_graph(S, connect=lambda: connect(url), router=router, checkpointer=saver, reranker=reranker,
                               embedder=embedder)
        for code in a.codes.split(","):
            raw = json.loads(next((ROOT / "db_lab" / "fixtures").glob(f"{code}_*.json")).read_text(encoding="utf-8"))
            t = time.time()
            with connect(url) as c:
                checked = ingest(c, S, raw)
                print(f"\n[{code}] 입력 검증: {[i.as_dict() for i in checked.issues] or '문제 없음'}")
                if checked.blocked:
                    continue
                summ = RouterSummarizer(router, max_tokens=S.get("screening.max_tokens.summary"))
                res = split_store(c, checked, summarizer=summ, embedder=embedder)
            app, rep = res["application_id"], res["report"]
            print(f"[{code}] 저장 app={app} · 벡터 단위 {len(rep['units'])} · 원문 대체 {len(rep['summary_fallback'])} · "
                  f"요약 검증 실패 {len(rep['summary_rejected'])} · 가린 곳 {rep['masked']}  ({time.time() - t:.0f}s)")
            t = time.time()
            out = start(graph, S, app, consent_overseas=True)
            print(f"[{code}] 평가 완료 ({time.time() - t:.0f}s): 평가 id={out.get('screening_id')} 비고={out.get('note')}")
            print(f"[{code}] flags: {out.get('flags')}")
            with connect(url) as c:
                row = c.execute("""SELECT conclusion, verify_status, llm_model, prompt_version FROM screening_evaluations
                                   WHERE application_id=%s ORDER BY evaluation_id DESC LIMIT 1""", (app,)).fetchone()
                labels = c.execute("""SELECT label, count(*) FROM screening_labels l JOIN screening_evaluations e USING (evaluation_id)
                                      WHERE e.application_id=%s AND e.evaluation_id=%s GROUP BY 1""",
                                   (app, out.get("screening_id"))).fetchall() if out.get("screening_id") else []
            print(f"[{code}] 결과: AI 추천={row[0]} · 검사={row[1]} · {row[2]} · {row[3]} · 라벨={dict(labels)}")
            if a.decide and code in DECISIONS:
                d = {"phase": "HR1", "decision": DECISIONS[code], "decided_by": "시험담당관", "reason": "시험 실행"}
                o = resume(graph, S, app, d)
                with connect(url) as c:
                    st = c.execute("SELECT status FROM applications WHERE application_id=%s", (app,)).fetchone()[0]
                print(f"[{code}] 결정 {DECISIONS[code]} → 상태 {st} · 그래프 대기 {graph.get_state(run_config(S, app)).next}")
                if o.get("handoff_id"):
                    with connect(url) as c:
                        h = c.execute("SELECT weak_value, weak_basis, flags, jsonb_array_length(check_in_list), "
                                      "coverage FROM handoff WHERE application_id=%s", (app,)).fetchone()
                    print(f"[{code}] handoff: 결핍 가치={h[0]}({h[1]}) · flags={h[2]} · 확인 목록 {h[3]}개 · 커버리지={h[4]}")
    print("\n호출 기록(노드·경로·모델·시도):")
    for r in router.audit:
        print(f"  {r.node} {r.route} {r.model} tier>={r.min_tier} attempts={r.attempts} ok={r.ok}")


if __name__ == "__main__":
    main()
