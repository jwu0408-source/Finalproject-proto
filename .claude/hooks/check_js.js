// PostToolUse: admin.js 수정 뒤 node --check 로 문법 검사. 실패하면 오류를 모델에게 돌려준다.
const fs = require("fs"), cp = require("child_process");
let inp = {};
try { inp = JSON.parse(fs.readFileSync(0, "utf8")); } catch { process.exit(0); }
const f = String((inp.tool_input || {}).file_path || (inp.tool_response || {}).filePath || "");
if (!/interview_app[\\/]web[\\/]static[\\/]admin[\\/]admin\.js$/i.test(f)) process.exit(0);
const r = cp.spawnSync("node", ["--check", f], { encoding: "utf8" });
if (r.status !== 0)
  process.stdout.write(JSON.stringify({ decision: "block", reason: "admin.js 문법 오류 (node --check 실패):\n" + (r.stderr || r.stdout || "").slice(0, 1500) }));
