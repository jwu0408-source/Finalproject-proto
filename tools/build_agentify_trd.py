r"""AGENTIFY TRD 2026-11-20판을 만든다: tools/agentify_trd_template.html 의 자리표시자를 소스·설정·그래프 추출 결과로 채우고, Edge headless 로 PDF 까지 만든다.
(11-13판 생성기 myfinal\tools\build_trd.py 의 복사본이다 — myfinal 은 읽기만 한다. 앱 소스·설정·DB 는 읽기만 한다.)
  C:\big21\interview\.venv-app\Scripts\python.exe -X utf8 C:\big21\interview\tools\extract_graphs_agentify.py   (그래프를 현재 코드에서 다시 뽑기, 먼저)
  C:\big21\interview\.venv-app\Scripts\python.exe -X utf8 C:\big21\interview\tools\build_agentify_trd.py
자리표시자: {{CFG:a.b.c}} 설정 값 · {{CFGTABLE:a.b}} 설정 블록 표 · {{NODES:name}}/{{NODECOUNT:name}} 그래프 노드 · {{STATE:s1|s2}} State 추가 칸 · {{MMD_SCRIPTS}} mermaid 원문
출력: C:\big21\interview\AGENTIFY_TRD (2026-11-20).html / .pdf
"""
import ast
import html
import json
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(r"C:\big21\interview")
SRC = ROOT
GR = ROOT / "graphs_agentify_20261120"
NAME = "AGENTIFY_TRD (2026-11-20)"
cfg = yaml.safe_load((SRC / "config" / "settings.yaml").read_text(encoding="utf-8"))
ytext = (SRC / "config" / "settings.yaml").read_text(encoding="utf-8").splitlines()


def get(path):
    v = cfg
    for k in path.split("."):
        v = v[k]
    return v


def cfg_table(path):
    top, sub = path.split(".")
    i = next(n for n, l in enumerate(ytext) if l.startswith(top + ":"))
    j = next(n for n in range(i + 1, len(ytext)) if ytext[n].startswith("  " + sub + ":"))
    rows = []
    for l in ytext[j + 1:]:
        if not l.startswith("    ") or not l.strip():
            if l.strip() == "" or l.startswith("    "):
                continue
            break
        m = re.match(r"^    (\w+):\s*(.*?)(?:\s+#\s*(.*))?$", l)
        if m:
            rows.append((f"{path}.{m.group(1)}", m.group(2).strip(), m.group(3) or ""))
    return "\n".join(f"<tr><td><code>{html.escape(k)}</code></td><td><code>{html.escape(v)}</code></td><td>{html.escape(c)}</td></tr>" for k, v, c in rows)


def state_fields(py):
    tree = ast.parse((SRC / py).read_text(encoding="utf-8"))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and any(getattr(b, "id", "") == "TypedDict" for b in node.bases):
            for st in node.body:
                if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
                    n = st.target.id
                    if n == "messages" or n.startswith("ag_") or n == "ag":
                        out.append(n)
    return out


def nodes(name):
    d = json.loads((GR / f"{name}.json").read_text(encoding="utf-8"))
    return [n for n in d["nodes"] if n not in ("__start__", "__end__")]


tpl = (ROOT / "tools" / "agentify_trd_template.html").read_text(encoding="utf-8")


def sub(m):
    kind, arg = m.group(1), m.group(2)
    if kind == "CFG":
        v = get(arg)
        return html.escape(", ".join(map(str, v)) if isinstance(v, list) else str(v))
    if kind == "CFGTABLE":
        return cfg_table(arg)
    if kind == "NODES":
        return ", ".join(f"<code>{html.escape(n)}</code>" for n in nodes(arg))
    if kind == "NODECOUNT":
        return str(len(nodes(arg)))
    if kind == "STATE":
        py = "interview_app/s2/graph.py" if arg == "s2" else "interview_app/s1/graph.py"
        return ", ".join(f"<code>{n}</code>" for n in state_fields(py))
    if kind == "CALC":                                    # 계산이 필요한 값(설정에서 읽어 계산)
        if arg == "affect_recursion":
            return str(3 * int(get("affect.agent.max_llm_calls")) + 3)
    raise KeyError(kind)


out = re.sub(r"\{\{(CFG|CFGTABLE|NODES|NODECOUNT|STATE|CALC):([^}]+)\}\}", sub, tpl)
scripts = "\n".join(
    f'<script type="text/plain" id="mmd-{n}">{(GR / (n + ".mmd")).read_text(encoding="utf-8").replace("</script", "<\\/script")}</script>'
    for n in ("s1_rule", "s1_agent", "s2_rule", "s2_agent", "affect_agent"))
out = out.replace("{{MMD_SCRIPTS}}", scripts)
assert "{{" not in out, re.findall(r"\{\{[^}]*\}\}", out)[:5]
(ROOT / f"{NAME}.html").write_text(out, encoding="utf-8")
print(f"{NAME}.html", len(out), "bytes")
pdf = ROOT / f"{NAME}.pdf"
subprocess.run([r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "--headless", "--disable-gpu", "--no-pdf-header-footer",
                "--virtual-time-budget=40000", f"--print-to-pdf={pdf}", (ROOT / f"{NAME}.html").as_uri()], check=True, capture_output=True, timeout=240)
print(pdf.name, pdf.stat().st_size)
