// PreToolUse 안전장치: (1) .env 접근 (2) C:\big21\myfinal 쓰기 → 사용자 확인(ask)
const fs = require("fs");
let inp = {};
try { inp = JSON.parse(fs.readFileSync(0, "utf8")); } catch { process.exit(0); }
const t = inp.tool_name || "", ti = inp.tool_input || {};
const norm = s => String(s || "").split("\\").join("/");
const ask = reason => {
  process.stdout.write(JSON.stringify({ hookSpecificOutput: { hookEventName: "PreToolUse", permissionDecision: "ask", permissionDecisionReason: reason } }));
  process.exit(0);
};
const isShell = t === "Bash" || t === "PowerShell";
const paths = [ti.file_path, ti.path, ti.notebook_path].filter(Boolean).map(norm);
const cmd = isShell ? norm(ti.command) : "";

// (1) .env — .env.example 은 통과. 'process.env', '.venv', 'os.environ' 같은 것은 걸리지 않게 앞뒤를 본다
const envFile = p => /(^|\/)\.env(\.(?!example$)[^/]*)?$/.test(p);
const envInCmd = /(?<![\w.])\.env(?![\w])(?!\.example)/.test(cmd);
if (paths.some(envFile) || envInCmd)
  ask(".env 에는 API 키·DB 비밀번호가 있습니다. 읽거나 고치기 전에 확인이 필요합니다.");

// (2) C:\big21\myfinal — 읽기는 통과, 쓰기·복사·삭제는 확인
const inFinal = s => /(^|\/)big21\/myfinal(\/|$)/i.test(s);
const writers = ["Edit", "Write", "NotebookEdit"];
if (writers.includes(t) && paths.some(inFinal))
  ask("C:\\big21\\myfinal 은 에이전트판 시점 그대로 두는 보관 폴더입니다. 파일을 쓰기 전에 확인이 필요합니다.");
if (isShell && inFinal(cmd) &&
    /(\b(cp|mv|rm|rmdir|robocopy|xcopy|copy|move|del|tee|truncate|rd|ren|rename)\b|sed\s+-i|Copy-Item|Move-Item|Remove-Item|Set-Content|Add-Content|Out-File|New-Item|>)/i.test(cmd))
  ask("C:\\big21\\myfinal 안을 바꾸는 명령일 수 있습니다(복사·이동·삭제·덮어쓰기). 실행 전에 확인이 필요합니다.");
