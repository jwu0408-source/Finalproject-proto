"use strict";
// 정돌 테크 연습용 사이트: 장치 점검 · 코딩 연습 · 면접 연습. 서버에 저장하는 것이 없다(코드는 채점 때만 보내고 서버는 기록하지 않는다. 면접 답변은 서버로 보내지 않는다).
const $app = document.getElementById("app");
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const sleep = ms => new Promise(r => setTimeout(r, ms));
const mmss = s => `${String(Math.floor(Math.max(0, s) / 60)).padStart(2, "0")}:${String(Math.max(0, s) % 60).padStart(2, "0")}`;
const STARTER = {python: "n = int(input())\nnums = list(map(int, input().split()))\n# 여기에 작성하세요\nprint(0)\n",
  java: "import java.util.*;\n\npublic class Main {\n    public static void main(String[] args) {\n        Scanner sc = new Scanner(System.in);\n        int n = sc.nextInt();\n        // 여기에 작성하세요\n        System.out.println(0);\n    }\n}\n"};
let CFG = null, timers = [], stream = null;
const clear = () => { timers.forEach(clearInterval); timers = []; if (stream) { stream.getTracks().forEach(t => t.stop()); stream = null; } };

async function api(path, body) {
  const r = await fetch(path, body ? {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)} : {});
  let j = null; try { j = await r.json(); } catch (e) { }
  if (!r.ok) throw new Error((j && (j.detail || j.error)) || r.statusText);
  return j;
}

async function route() {
  clear();
  if (!CFG) CFG = await api("/api/practice/config");
  document.getElementById("notice").textContent = CFG.notice;
  const path = location.hash.replace(/^#\/?/, "");
  ({"": home, device, coding, interview}[path] || home)();
}
window.addEventListener("hashchange", route);

function home() {
  $app.innerHTML = `<div class="hero"><h1>정돌 테크 연습용</h1><p>실제 응시 전에 장치와 화면 흐름을 미리 익혀 보세요. 연습한 내용은 저장되지 않고, 전형 결과와 아무 관련이 없습니다.</p></div>
    <div class="wrap"><div class="cards">
      <div class="card"><h3>장치 점검</h3><p class="mute">카메라와 마이크가 잘 되는지 확인합니다. 영상·음성은 서버로 보내지 않습니다.</p><a href="#/device"><button class="primary">시작</button></a></div>
      <div class="card"><h3>코딩 연습</h3><p class="mute">연습 문제 하나로 코드 작성, 예제 실행, 제출 채점 화면을 익힙니다. (실제 시험 문제가 아닙니다)</p><a href="#/coding"><button class="primary">시작</button></a></div>
      <div class="card"><h3>면접 연습</h3><p class="mute">질문 ${CFG.interview.questions.length}개를 실제와 같은 순서(생각 ${CFG.interview.think_s}초 → 답변 ${CFG.interview.answer_s}초)로 연습합니다. 평가하지 않습니다.</p><a href="#/interview"><button class="primary">시작</button></a></div>
    </div></div>`;
}

async function device() {
  $app.innerHTML = `<div class="wrap"><div class="card" style="max-width:720px;margin:0 auto"><h2>장치 점검</h2>
    <p class="mute">브라우저가 카메라·마이크 사용을 물으면 허용해 주세요. 스마트폰은 보안 연결(https)에서만 카메라를 쓸 수 있습니다.</p>
    <video id="v" class="selfview" autoplay playsinline muted></video><div class="meter"><div id="lv"></div></div><div class="mute" id="mictxt">마이크에 대고 말해 보세요</div>
    <ul class="checks"><li id="k-cam"><span>·</span>카메라</li><li id="k-mic"><span>·</span>마이크 음량</li></ul>
    <p><button class="primary" id="run">점검 시작</button></p><div id="out"></div></div></div>`;
  const mark = (id, ok) => { const li = document.getElementById(id); li.className = ok ? "ok" : "bad"; li.firstChild.textContent = ok ? "✓" : "✕"; };
  document.getElementById("run").onclick = async () => {
    const out = document.getElementById("out"); out.innerHTML = "";
    try {
      stream = await navigator.mediaDevices.getUserMedia({video: true, audio: true});
      document.getElementById("v").srcObject = stream; mark("k-cam", stream.getVideoTracks().length > 0);
      const ac = new AudioContext(), an = ac.createAnalyser(); ac.createMediaStreamSource(stream).connect(an);
      const buf = new Uint8Array(an.fftSize); let peak = 0; const t0 = Date.now();
      while (Date.now() - t0 < 3000) { an.getByteTimeDomainData(buf); let m = 0; buf.forEach(b => m = Math.max(m, Math.abs(b - 128) / 128)); peak = Math.max(peak, m); document.getElementById("lv").style.width = Math.min(100, m * 400) + "%"; await sleep(60); }
      const mic = peak > 0.02; mark("k-mic", mic); document.getElementById("mictxt").textContent = mic ? "마이크 음량 확인됨" : "소리가 거의 들리지 않습니다";
      ac.close();
      out.innerHTML = `<div class="msg ${mic ? "ok" : "bad"}">${mic ? "장치가 잘 동작합니다." : "마이크 소리가 들리지 않습니다. 마이크 선택과 음량을 확인해 주세요."}</div>`;
    } catch (e) { mark("k-cam", false); mark("k-mic", false); out.innerHTML = `<div class="msg bad">카메라·마이크를 사용할 수 없습니다: ${esc(e.message)}. 주소창에서 권한을 허용해 주세요.</div>`; }
  };
}

function coding() {
  const p = CFG.problem; let lang = "python"; const codes = {python: STARTER.python, java: STARTER.java};
  $app.innerHTML = `<div class="coding"><div class="left"><h2>${esc(p.title)}</h2><div>${esc(p.statement).replace(/\n/g, "<br>")}</div>
      <p><b>입력</b><br>${esc(p.input).replace(/\n/g, "<br>")}</p><p><b>출력</b><br>${esc(p.output)}</p><p class="mute">${esc(p.constraints)}</p>
      <h3>예제</h3>${p.samples.map(s => `<div class="sample"><pre>${esc(s.input)}</pre><pre>${esc(s.output)}</pre></div>`).join("")}</div>
    <div class="right"><div class="row" style="padding:10px 14px;border-bottom:1px solid var(--line);background:#fff"><select id="lang" style="width:auto"><option value="python">Python 3</option><option value="java">Java</option></select>
      <span class="mute">연습용 · 몇 번이든 실행·제출할 수 있습니다</span><span style="flex:1"></span><button id="run">예제 실행</button> <button class="primary" id="submit">제출 채점</button></div>
      <div class="editor"><div class="gutter" id="gut"></div><textarea id="code" spellcheck="false">${esc(codes.python)}</textarea></div>
      <div class="result" id="res"><b>결과</b><div class="mute">아직 실행하지 않았습니다.</div></div></div></div>`;
  const ta = document.getElementById("code"), gut = document.getElementById("gut"), res = document.getElementById("res");
  const lines = () => { gut.textContent = ta.value.split("\n").map((_, i) => i + 1).join("\n"); gut.scrollTop = ta.scrollTop; }; lines();
  ta.oninput = () => { codes[lang] = ta.value; lines(); }; ta.onscroll = () => gut.scrollTop = ta.scrollTop;
  ta.onkeydown = e => { if (e.key === "Tab") { e.preventDefault(); ta.setRangeText("    ", ta.selectionStart, ta.selectionEnd, "end"); ta.oninput(); } };
  document.getElementById("lang").onchange = e => { lang = e.target.value; ta.value = codes[lang]; lines(); };
  const busy = b => { document.getElementById("run").disabled = b; document.getElementById("submit").disabled = b; };
  document.getElementById("run").onclick = async () => {
    busy(true); res.innerHTML = "<b>예제 실행 중…</b>";
    try {
      const r = await api("/api/practice/run", {lang, code: ta.value});
      res.innerHTML = `<b>예제 실행 결과</b>${r.cases.map((c, i) => `<div class="sample"><pre>입력\n${esc(c.input)}\n기대 출력\n${esc(c.expected)}</pre><pre>판정 ${esc(c.verdict)}\n${esc(c.out)}${c.error ? "\n" + esc(c.error) : ""}</pre></div>`).join("")}`;
    } catch (e) { res.innerHTML = `<div class="msg bad">${esc(e.message)}</div>`; }
    busy(false);
  };
  document.getElementById("submit").onclick = async () => {
    busy(true); res.innerHTML = "<b>채점 중…</b>";
    try {
      const r = await api("/api/practice/submit", {lang, code: ta.value});
      const seq = []; ["AC", "WA", "TLE", "RE", "CE"].forEach(k => { for (let i = 0; i < (r.cnt[k] || 0); i++) seq.push(k); });
      res.innerHTML = '<b>채점 중…</b><div class="squares" id="sq"></div>'; const sq = document.getElementById("sq");
      sq.innerHTML = seq.map(() => '<span class="sq"></span>').join("");
      for (let i = 0; i < seq.length; i++) { sq.children[i].className = "sq " + seq[i]; await sleep(60); }
      res.innerHTML = `<b>제출 결과: 채점 케이스 ${r.pass}/${r.total} 통과</b><div class="squares">${seq.map(k => `<span class="sq ${k}"></span>`).join("")}</div>
        <div class="mute">${r.groups.filter(g => g.n).map((g, i) => `${i + 1}단계 ${g.p}/${g.n}`).join(" · ")}</div>${r.error ? `<div class="msg bad">${esc(r.error)}</div>` : ""}<div class="mute">연습용이라 저장되지 않습니다.</div>`;
    } catch (e) { res.innerHTML = `<div class="msg bad">${esc(e.message)}</div>`; }
    busy(false);
  };
}

function interview() {
  const iv = CFG.interview; let i = 0; const heard = []; let rec = null, chunks = [];
  $app.innerHTML = `<div class="live"><div class="box" id="stage"></div><div class="box"><video id="v" class="selfview" autoplay playsinline muted></video><div class="mute">카메라는 내 모습 확인용이고 영상은 저장·전송하지 않습니다. 말씀하신 답변은 이 서버에서 글로 바뀌어 화면에만 보이고 저장되지 않습니다.</div></div></div>`;
  navigator.mediaDevices.getUserMedia({video: true, audio: true}).then(s => { stream = s; document.getElementById("v").srcObject = s; }).catch(() => { document.getElementById("v").style.display = "none"; });
  const startRec = () => { chunks = []; rec = null; if (!stream || !stream.getAudioTracks().length || typeof MediaRecorder === "undefined") return;
    const mt = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : "";
    rec = new MediaRecorder(new MediaStream(stream.getAudioTracks()), mt ? {mimeType: mt} : {}); rec.ondataavailable = e => { if (e.data && e.data.size) chunks.push(e.data); }; rec.start(1000); };
  const stopRec = () => new Promise(res => { if (!rec) return res(null); const fin = () => res(chunks.length ? new Blob(chunks, {type: rec.mimeType || "audio/webm"}) : null); if (rec.state === "inactive") return fin(); rec.onstop = fin; rec.stop(); });
  const stage = document.getElementById("stage");
  const countdown = (sec, el, done) => { let left = sec; el.textContent = mmss(left); const t = setInterval(() => { left--; el.textContent = mmss(left); if (left <= 0) { clearInterval(t); done(); } }, 1000); timers.push(t); return () => { clearInterval(t); done(); }; };
  const ask = () => {
    if (i >= iv.questions.length) {
      stage.innerHTML = `<div style="text-align:center"><div style="font-size:42px">✓</div><h2>면접 연습이 끝났습니다</h2><p class="mute" style="color:#8b90b0">답변은 평가되거나 저장되지 않았습니다. 이 화면을 나가면 사라집니다.</p>
      ${heard.map((h, k) => `<div style="text-align:left;margin:10px 0"><div class="mute" style="color:#8b8ff5">질문 ${k + 1} · 인식된 답변</div><div>${esc(h.text || (h.status === "silent" ? "(말소리가 들리지 않았습니다)" : "(인식하지 못했습니다)"))}</div></div>`).join("")}<a href="#/"><button class="primary">연습 홈으로</button></a></div>`;
      return;
    }
    stage.innerHTML = `<div class="mute" style="color:#8b8ff5">질문 ${i + 1}/${iv.questions.length} · 생각하는 시간</div><div class="q">${esc(iv.questions[i])}</div>
      <p>남은 생각 시간 <span class="timer" id="t">--:--</span></p>`;
    countdown(iv.think_s, document.getElementById("t"), answer);
  };
  const answer = () => {
    stage.innerHTML = `<div class="mute" style="color:#8b8ff5">질문 ${i + 1}/${iv.questions.length} · 답변하는 시간</div><div class="q">${esc(iv.questions[i])}</div>
      <p>남은 답변 시간 <span class="timer" id="t">--:--</span></p><div class="meter"><div id="lv"></div></div><div class="mute" id="st" style="color:#8b90b0">마이크에 대고 말씀하세요</div>
      <p><button class="primary" id="done">답변 마치기</button></p>`;
    startRec();
    const finish = countdown(iv.answer_s, document.getElementById("t"), async () => {
      const st = document.getElementById("st"); if (st) st.textContent = "음성을 글로 바꾸는 중…"; const blob = await stopRec(); let r = {status: "nostt", text: ""};
      if (blob) { const fd = new FormData(); fd.append("audio", blob, "a.webm"); try { r = await (await fetch("/api/practice/stt", {method: "POST", body: fd})).json(); } catch (e) { } }
      heard.push(r); i++; ask();
    });
    document.getElementById("done").onclick = () => finish();
  };
  ask();
}

route();
