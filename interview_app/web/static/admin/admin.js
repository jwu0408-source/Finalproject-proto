"use strict";
// 정돌 테크 관리자(담당관) 사이트. 이 사이트의 API는 이 앱 아래 "/api"다(합쳐 띄우면 "/admin/api").
// 사람 판단은 두 곳뿐이다: 1차 서류 결정(ADM-040)·최종 합격 결정(ADM-042). 나머지 화면은 읽기 전용이거나 기존 실행 트리거다.
const $app = document.getElementById("app");
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const sleep = ms => new Promise(r => setTimeout(r, ms));
const BASE = location.pathname.startsWith("/admin") ? "/admin" : "";
let staff = "";                                        // 로그인한 담당관 이메일(세션 쿠키로 확인, 서버 /api/auth/me)
let TESTMODE = null;                                   // 서버가 시험 모드인지(서버 /api/config). 시험 모드일 때만 '시험용 응시자 만들기'가 보인다
let NAMES = {};                                        // 지원 번호 → 이름(서버 /api/names). 번호만으로는 구별이 어려워 이름을 함께 보인다
const nm = id => NAMES[String(id)] || "";
const who = id => `<span style="white-space:nowrap"><b>${esc(nm(id) || "(이름 없음)")}</b> <span class="mute">#${esc(id)}</span></span>`;
let POLICY = null;                                     // 보류 일수·허용 제품 코드·gate는 서버(DB)에서 읽는다. 화면에 적지 않는다.

async function api(path, {method = "GET", body} = {}) {
  const h = {};
  let b;
  if (body !== undefined) { h["Content-Type"] = "application/json"; b = JSON.stringify(body); }
  const r = await fetch(BASE + path, {method, headers: h, body: b});
  let j = null; try { j = await r.json(); } catch (e) { }
  if (r.status === 401 && !path.startsWith("/api/auth/")) { staff = ""; setTimeout(route, 0); throw new Error("로그인이 필요합니다"); }       // 세션이 끝났으면 로그인 화면으로
  if (!r.ok) throw new Error((j && (j.detail || j.error)) || r.statusText);
  return Array.isArray(j) ? j : Object.assign({_status: r.status}, j);   // 목록 응답은 배열 그대로
}
let _ab = null;                                        // 응시 안내 링크는 지원자 사이트 주소로 만든다(따로 띄웠으면 서버가 알려 주고, 아니면 같은 주소)
async function applicantBase() {
  if (_ab === null) { try { _ab = ((await api("/api/config")).applicant_url || "").replace(/\/$/, ""); } catch (e) { _ab = ""; } }
  return _ab || location.origin;
}
const pill = (t, k = "") => `<span class="pill ${k}">${esc(t)}</span>`;
const CONCL = {recommend: "추천", extra_interview: "추가 면접 필요", not_recommend: "비추천", hold: "보류"};   // AI 결론은 참고용이다
const DEC = {pass: "합격", reject: "불합격", hold: "보류"};
const STATUS = {submitted: "접수", screen_failed: "1차 평가 실패", screen_passed: "1차 통과", screen_rejected: "1차 불합격", coding_waiting: "코딩 대기", scheduled: "예약", invite_sent: "안내 발송",
  coding: "코딩 중", interview: "화상 면접", report_ready: "보고서 완료", final_pass: "최종 합격", final_fail: "최종 불합격", no_show: "불참", withdrawn: "철회"};
const GENDER = {M: "남", F: "여", male: "남", female: "여", 남: "남", 여: "여"};
const fmt = v => (v === null || v === undefined || v === "") ? "-" : esc(v);

// ───────────────── 공통 부품 ─────────────────
const posting = () => localStorage.getItem("adm_posting") || "";
async function postingBar(active) {
  const ps = await api("/api/postings");
  if (!posting() && ps.length) localStorage.setItem("adm_posting", (ps.find(p => !p.closed) || ps[0]).posting_code);
  const cur = posting();
  const opt = p => `<option value="${esc(p.posting_code)}" ${p.posting_code === cur ? "selected" : ""}>${esc(p.posting_code)} · ${esc(p.title)}</option>`;
  const live = ps.filter(p => !p.closed), done = ps.filter(p => p.closed);                 // 진행 중(접수 중)과 마감을 나눠 보여 준다
  const group = (label, list) => list.length ? `<optgroup label="${label} (${list.length})">${list.map(opt).join("")}</optgroup>` : "";
  const curClosed = !!(ps.find(p => p.posting_code === cur) || {}).closed, open = localStorage.getItem("adm_show_closed") === "1" || curClosed;     // 마감은 기본으로 접어 둔다(마감 공고를 고른 상태면 펼쳐 보여 준다)
  const toggle = done.length ? `<optgroup label="마감 공고"><option value="__toggle">${open ? "▾ 마감 공고 접기" : "▸ 마감 공고 펼치기"} (${done.length})</option></optgroup>` : "";
  return {ps, html: `<div class="row" style="margin:6px 0 12px"><b>공고</b><select id="pc" style="width:auto;min-width:260px">${group("접수 중", live)}${toggle}${open ? group("마감", done) : ""}</select>
    <span class="mute">${(ps.find(p => p.posting_code === cur) || {}).closed ? "마감됨" : "접수 중"}</span></div>`};
}
function bindPosting() {
  const s = document.getElementById("pc");
  if (s) s.onchange = () => {
    if (s.value === "__toggle") {                                                // 마감 공고 펼치기·접기: 고른 공고는 그대로 두고 목록만 바꾼다
      const isOpen = s.querySelector("option[value='__toggle']").textContent.includes("접기");
      if (isOpen) {
        localStorage.setItem("adm_show_closed", "0");
        const first = s.querySelector("optgroup[label^='접수 중'] option"), closedNow = !!s.querySelector("optgroup[label^='마감 ('] option[selected]");
        if (closedNow && first) localStorage.setItem("adm_posting", first.value);        // 마감 공고를 보던 중에 접으면 접수 중인 첫 공고로 옮긴다
      } else localStorage.setItem("adm_show_closed", "1");
      route(); return;
    }
    localStorage.setItem("adm_posting", s.value); route();
  };
}
function toast(html, k = "") {                                  // 결과·알림은 화면 오른쪽 아래에 고정해 보여 준다(맨 위로 스크롤하지 않아도 보이고, 닫기 버튼으로 닫는다)
  let t = document.getElementById("toast");
  if (!html) { if (t) t.remove(); return; }
  if (!t) { t = document.createElement("div"); t.id = "toast"; t.className = "toast"; document.body.appendChild(t); }
  t.innerHTML = `<button class="toast-x" aria-label="닫기" title="닫기">×</button><div class="msg ${k}" style="margin:0">${html}</div>`;
  t.querySelector(".toast-x").onclick = () => t.remove();
}
const say = (id, m, k = "") => { if (id === "out") return toast(m, k); const o = document.getElementById(id); if (o) o.innerHTML = m ? `<div class="msg ${k}">${m}</div>` : ""; };

// 오래 걸리는 평가(1차 평가·종합 평가): 진행 중인 건을 화면 밖에 기억해, 다른 공고·메뉴에 갔다 와도 버튼이 '평가 중…'으로 남는다(화면을 다시 그릴 때마다 markBusy)
const BUSY = new Set(), BUSY_TXT = {start: "1차 평가 중…", eval: "종합 평가 중…"};
function markBusy() {
  $app.querySelectorAll("button[data-a]").forEach(b => { if (BUSY.has(`${b.dataset.a}:${b.dataset.id}`) && BUSY_TXT[b.dataset.a]) { b.disabled = true; b.textContent = BUSY_TXT[b.dataset.a]; } });
}
async function longJob(kind, id, msg, call, okMsg) {
  const k = `${kind}:${id}`, at = location.hash;
  if (BUSY.has(k)) return;
  BUSY.add(k); markBusy(); say("out", msg);
  try { const r = await call(); say("out", okMsg(r), "ok"); return r; }
  finally { BUSY.delete(k); if (location.hash === at) { await sleep(600); route(); } }     // 아직 같은 화면이면 새로 그린다. 다른 화면으로 갔으면 그 화면은 건드리지 않고 알림만 남긴다
}

// 결정 사유 자동 저장: 공통 사유·행별 사유를 칠 때마다 이 브라우저에 임시 저장하고, 화면을 다시 열거나 다른 공고에 갔다 와도 채워 둔다. '사유 비우기'로 한 번에 지운다.
// 결정이 반영된 건의 사유는 저장본에서 지운다(done). 실패한 건의 사유는 남아서 다시 시도할 때 그대로 쓴다.
function reasonDrafts(scope, code) {
  const key = k => `adm_reason:${scope}:${code}:${k}`;
  const put = (k, v) => { try { v ? localStorage.setItem(key(k), v) : localStorage.removeItem(key(k)); } catch (e) { } };
  const get = k => { try { return localStorage.getItem(key(k)) || ""; } catch (e) { return ""; } };
  const common = document.getElementById("creason"), rows = [...$app.querySelectorAll("input[data-r]")];
  rows.forEach(i => { i.value = get(i.dataset.r); i.addEventListener("input", () => put(i.dataset.r, i.value)); i.classList.remove("need"); });
  $app.querySelectorAll("select[data-d]").forEach(s => {                              // 합격·불합격·보류 선택도 같이 저장한다('사유 비우기'는 사유만 지운다)
    const v = get("sel" + s.dataset.d); if (v && [...s.options].some(o => o.value === v)) s.value = v;
    s.addEventListener("change", () => put("sel" + s.dataset.d, s.value));
  });
  if (common) {
    common.value = get("common"); common.addEventListener("input", () => put("common", common.value));
    const clr = document.createElement("button"); clr.type = "button"; clr.textContent = "사유 비우기"; clr.title = "공통 사유와 행별 사유를 모두 지웁니다";
    clr.onclick = () => { common.value = ""; put("common", ""); rows.forEach(i => { i.value = ""; i.classList.remove("need"); put(i.dataset.r, ""); }); };
    common.after(clr);
  }
  return {done: (ids, allOk) => { ids.forEach(id => { put(id, ""); put("sel" + id, ""); }); if (allOk) put("common", ""); }};
}

// 일괄 결정: 체크한 건을 건별로 호출하고 결과를 모아 성공·실패(이유)를 구분해 보여 준다. 실패한 건은 선택을 유지한다.
async function bulkDecide(picks, call) {
  const ok = [], bad = [];
  for (const p of picks) {
    try { const r = await call(p); if (r.outcome) ok.push({id: p.id, decision: p.decision, outcome: r.outcome}); else bad.push({id: p.id, decision: p.decision, why: "반영되지 않음: " + ((r.flags || []).join(", ") || "이유 없음")}); }
    catch (e) { bad.push({id: p.id, decision: p.decision, why: e.message}); }
  }
  return {ok, bad};
}
function bulkResult(res) {
  return `<div class="card" style="margin:10px 0"><b>결정 결과: 성공 ${res.ok.length}건 · 실패 ${res.bad.length}건</b>
    ${res.ok.length ? `<div class="mute">성공: ${res.ok.map(x => `${x.id}번(${DEC[x.decision] || x.decision})`).join(", ")}</div>` : ""}
    ${res.bad.length ? `<table><tr><th>지원</th><th>고른 결정</th><th>실패 이유</th></tr>${res.bad.map(x => `<tr><td>${x.id}</td><td>${esc(DEC[x.decision] || x.decision)}</td><td>${esc(x.why)}</td></tr>`).join("")}</table>
    <div class="mute">실패한 건은 체크가 유지됩니다. 이유를 확인한 뒤 다시 '결정 확인'을 누르세요.</div>` : ""}</div>`;
}
function confirmText(picks) {
  const n = k => picks.filter(p => p.decision === k).length;
  return `합격 ${n("pass")} · 불합격 ${n("reject")} · 보류 ${n("hold")}`;
}
function showResult(res) {                                    // 결정 결과: 오른쪽 아래 고정 패널(스크롤 위치와 상관없이 바로 보인다)
  toast(bulkResult(res), res.bad.length ? "bad" : "ok");
  const passed = res.ok.filter(x => x.decision === "pass").map(x => x.id);     // 1차 합격을 확정한 건: 응시 안내(1회용 링크 메일)를 담당관이 확인하고 보낸다(자동으로 보내지 않는다)
  const box = passed.length ? document.querySelector("#toast .msg") : null;
  if (!box) return;
  box.insertAdjacentHTML("beforeend", `<div class="card" style="margin:10px 0"><b>합격 ${passed.length}명 — 응시 안내를 보낼까요?</b>
    <div class="mute">코딩 테스트·AI 화상면접 응시 링크가 든 안내 메일을 보냅니다. 링크는 1회용이고, 보내면 상태가 '안내 발송'으로 바뀝니다. 지금 보내지 않아도 지원자 현황에서 보낼 수 있습니다.</div>
    <p><button class="primary" id="pass-invite">합격 ${passed.length}명에게 응시 안내 보내기</button></p><div id="pass-invite-out"></div></div>`);
  const btn = document.getElementById("pass-invite"), out = document.getElementById("pass-invite-out");
  btn.onclick = async () => {
    if (!confirm(`합격 ${passed.length}명에게 응시 안내 메일을 보냅니다.\n응시 링크는 1회용이며, 보내면 상태가 '안내 발송'으로 바뀝니다.`)) return;
    btn.disabled = true; out.innerHTML = `<div class="mute">보내는 중…</div>`;
    const base = await applicantBase(), rows = [];
    for (const id of passed) {
      try {
        const r = await api(`/api/invite/${id}`, {method: "POST"}), st = r.mail ? r.mail.status : "none";
        rows.push({id, st, err: r.mail && r.mail.error, link: st === "sent" ? "" : `${base}/#/exam?token=${r.token}`});     // 메일이 안 나갔으면 담당관이 직접 전달할 수 있게 링크를 한 번 보여 준다
      } catch (e) { rows.push({id, st: "error", err: e.message}); }
    }
    const TXT = {sent: "메일 발송됨", outbox: "발신함에만 저장(실제 발송 아님)", failed: "메일 실패", none: "메일 기록 없음", error: "발급 실패"};
    const n = k => rows.filter(x => x.st === k).length;
    out.innerHTML = `<div class="msg ${n("sent") === rows.length ? "ok" : "bad"}" style="margin:6px 0"><b>발송 ${n("sent")}건 · 그 밖 ${rows.length - n("sent")}건</b></div>
      <table><tr><th>지원</th><th>결과</th></tr>${rows.map(x => `<tr><td>${who(x.id)}</td><td>${esc(TXT[x.st] || x.st)}${x.err ? ` <span class="mute">(${esc(x.err)})</span>` : ""}${x.link ? `<br><input type="text" readonly value="${esc(x.link)}" onclick="this.select()">` : ""}</td></tr>`).join("")}</table>
      ${rows.some(x => x.link) ? `<div class="mute">링크는 지금 한 번만 표시됩니다. 직접 전달해 주세요.</div>` : ""}`;
  };
}
function missingReasons(picks) {                              // 사유는 필수(스펙 20절 8.4). 비어 있으면 보내기 전에 막고 해당 칸을 표시한다
  const miss = picks.filter(x => !x.reason);
  document.querySelectorAll("input[data-r]").forEach(i => i.classList.remove("need"));
  miss.forEach(x => document.querySelector(`input[data-r="${x.id}"]`)?.classList.add("need"));
  if (miss.length) say("out", `사유를 입력해 주세요 (필수 — 공통 사유 칸에 한 번 적어도 됩니다): ${miss.map(x => x.id + "번").join(", ")}`, "bad");
  return miss.length > 0;
}
const statCards = items => `<div class="stats${items.length === 5 ? " five" : ""}">${items.map(([k, v]) => `<div class="stat"><small>${k}</small><b>${v}</b></div>`).join("")}</div>`;
const avg = a => { const n = a.filter(x => x != null && x !== "" && !isNaN(x)).map(Number); return n.length ? (n.reduce((s, x) => s + x, 0) / n.length).toFixed(1) : "-"; };
const holdNote = () => `보류를 고르면 ${POLICY.hold_days}일 안에 결정하지 않을 경우 자동 불합격으로 처리됩니다.`;

// ───────────────── 라우터 ─────────────────
const TABS = [["", "채용 공고"], ["applicants", "지원자 현황"], ["documents", "1차 서류 결정"], ["coding", "코딩 결과"], ["settings", "AI 면접 설정"], ["ai", "AI 면접 결과"], ["final", "최종 합격 결정"], ["|"], ["problems", "문제 은행"], ["inquiries", "문의"], ["notices", "안내 메일"]];
async function route() {
  const path = location.hash.replace(/^#/, "").split("?")[0];
  if (path === "/logout") { try { await fetch(BASE + "/api/auth/logout", {method: "POST"}); } catch (e) { } staff = ""; location.hash = "#/"; return; }
  if (!staff) { try { const me = await (await fetch(BASE + "/api/auth/me")).json(); staff = me.logged_in ? me.email : ""; } catch (e) { } }
  document.getElementById("who").textContent = staff;
  document.getElementById("out").style.display = staff ? "" : "none";
  document.body.classList.toggle("nologin", !staff);                     // 로그인 전에는 왼쪽 메뉴를 감춘다
  if (!staff) return login();
  const page = path.split("/")[1] || "";
  document.getElementById("nav").innerHTML = TABS.map(([k, n]) => k === "|" ? '<div class="sep"></div>' : `<a href="#/${k}" class="${k === page || (k === "" && page === "postings") ? "on" : ""}">${n}</a>`).join("");
  try {
    if (!POLICY) POLICY = await api("/api/policy");
    if (TESTMODE === null) { try { TESTMODE = !!(await api("/api/config")).test_mode; } catch (e) { TESTMODE = false; } }
    try { NAMES = (await api("/api/names")).items || {}; } catch (e) { NAMES = {}; }
    const fn = {"": postingsPage, applicants: applicantsPage, documents: documentsPage, coding: codingPage, ai: aiPage, final: finalPage, inquiries: inquiriesPage, notices: noticesPage, problems: problemsPage, resume: resumePage, settings: settingsPage, postings: postingDetailPage}[page] || postingsPage;
    await fn();
  } catch (e) { $app.innerHTML = `<div class="wrap"><div class="msg bad">${esc(e.message)}</div></div>`; }
}
window.addEventListener("hashchange", route); route();
new MutationObserver(() => {                                           // '상세'가 열리면 닫기 버튼을 붙인다
  const d = document.getElementById("detail");
  if (d && d.innerHTML.trim() && !d.querySelector(":scope > .dclose")) { const x = document.createElement("button"); x.className = "dclose"; x.textContent = "× 닫기 (Esc)"; x.onclick = () => { d.innerHTML = ""; }; d.prepend(x); }
}).observe(document.getElementById("app"), {childList: true, subtree: true});
document.addEventListener("keydown", e => { if (e.key === "Escape") { const d = document.getElementById("detail"); if (d) d.innerHTML = ""; } });

function login() {
  document.getElementById("nav").innerHTML = "";
  $app.innerHTML = `<div class="card logincard"><h2>관리자 로그인</h2>
    <input type="email" id="em" placeholder="아이디 (회사 이메일)" autocomplete="username"><input type="password" id="pw" placeholder="비밀번호" autocomplete="current-password">
    <button class="primary" id="go" style="width:100%">로그인</button><div id="lo"></div>
    <div class="mute" style="margin-top:12px;font-size:13px">계정은 회사 내부 아이디·비밀번호입니다. 계정이 없거나 비밀번호를 잊으셨다면 채용 시스템 관리자에게 요청하세요.</div><div id="devbox"></div></div>`;
  fetch(BASE + "/api/config").then(r => r.json()).then(c => {                 // 시험 모드(서버를 --test-mode로 띄운 경우)에만 바로 로그인 버튼이 나온다
    if (!c.test_mode) return;
    document.getElementById("devbox").innerHTML = '<div class="devbox"><small>개발용 · 시험 계정으로 바로 로그인 (시험 모드에서만 보입니다)</small><button id="dev" style="width:100%">채용 담당 · 개발 점검 담당관</button></div>';
    document.getElementById("dev").onclick = async () => {
      const r = await rawApi("/api/auth/dev-login", "POST", {});
      if (r.ok) { staff = ""; route(); return; }
      document.getElementById("lo").innerHTML = `<div class="msg bad">${esc(r.json.detail || r.json.error || "로그인하지 못했습니다")}</div>`;
    };
  }).catch(() => { });
  const go = async () => {
    const r = await rawApi("/api/auth/login", "POST", {email: document.getElementById("em").value, password: document.getElementById("pw").value});
    if (r.ok) { staff = ""; route(); return; }
    document.getElementById("lo").innerHTML = `<div class="msg bad">${esc(r.json.detail || r.json.error || "로그인하지 못했습니다")}</div>`;
  };
  document.getElementById("go").onclick = go; document.getElementById("pw").onkeydown = e => { if (e.key === "Enter") go(); };
}

// ───────────────── ADM-020 공고 관리 (목록 · 상세: 만들기·고치기·게시·마감·기간 연장) — 참고 화면 3번 구성, 우리 필드만 쓴다 ─────────────────
const PSTATUS = {draft: ["초안", ""], open: ["게시됨", "ok"], closed: ["마감", "bad"]};
const dt = v => v ? String(v).slice(0, 16).replace("T", " ") : "-";
const toLocal = v => v ? String(v).slice(0, 16) : "";                         // datetime-local 입력값(브라우저 시간대)
const toIso = v => v ? new Date(v).toISOString() : null;
const pstate = r => r.closed_at ? "closed" : (r.status === "open" ? "open" : (r.status === "draft" ? "draft" : "closed"));
async function postingsPage() {
  const [ps, rows] = await Promise.all([api("/api/postings"), api("/api/posting-admin")]);
  const stat = Object.fromEntries(ps.map(p => [p.posting_code, p]));
  const cnt = k => rows.filter(r => pstate(r) === k).length;
  const F = localStorage.getItem("adm_post_filter") || "all", lim = +(sessionStorage.getItem("adm_post_lim") || 30);
  const list = rows.filter(r => F === "all" || pstate(r) === F), shown = list.slice(0, lim);
  $app.innerHTML = `<div class="wrap"><div class="titlebar"><h2>채용 공고</h2><span style="flex:1"></span><button class="primary" id="new">새 공고 만들기</button></div>
    <div class="stats"><div class="stat"><small>전체 공고</small><b>${rows.length}</b></div><div class="stat"><small>접수 중(게시됨)</small><b>${cnt("open")}</b></div><div class="stat"><small>초안</small><b>${cnt("draft")}</b></div><div class="stat"><small>마감 · 지원자 합계</small><b>${cnt("closed")} · ${rows.reduce((n, r) => n + (+r.applicants || 0), 0)}</b></div></div>
    <div id="out"></div><div class="summary"><span style="flex:1"></span><label class="mute">보기 <select id="pflt" style="width:auto"><option value="all">전체</option><option value="open">접수 중</option><option value="draft">초안</option><option value="closed">마감</option></select></label></div>
    <div class="card"><table><tr><th>공고</th><th class="nw">상태</th><th class="nw">직군 · 레벨</th><th class="nw">모집 인원</th><th class="nw">접수 마감</th><th class="nw">응시 기간</th><th class="nw">지원자</th><th class="nw">응시 중 · 보고서</th><th></th></tr>
    ${shown.map(r => { const st = stat[r.posting_code] || {}; const [lbl, cls] = r.closed_at ? PSTATUS.closed : (PSTATUS[r.status] || [r.status, ""]);
      return `<tr><td><a href="#/postings/${esc(r.posting_code)}"><b>${esc(r.title)}</b></a><div class="mute">${esc(r.posting_code)}${r.source === "doc_agent" ? " · 문서 편입" : ""}</div></td><td class="nw">${pill(lbl, cls)}</td><td class="nw">${esc(r.job_family)} · ${esc(r.career_level)}</td>
        <td class="nw">${fmt(r.headcount)}</td><td class="nw">${dt(r.apply_until)}</td><td class="nw">${r.exam_from ? dt(r.exam_from) + " ~ " : "~ "}${dt(r.close_at)}</td><td class="nw">${r.applicants}</td><td class="nw">${fmt(st.in_progress)} · ${fmt(st.report_ready)}</td>
        <td class="nw"><a href="#/postings/${esc(r.posting_code)}"><button>상세</button></a> <button data-s="${esc(r.posting_code)}">지원자</button></td></tr>`; }).join("") || '<tr><td colspan="9" class="mute">해당하는 공고가 없습니다.</td></tr>'}</table>
    ${list.length > lim ? `<p style="text-align:center"><button id="pmore">더보기 (${list.length - lim}개 남음)</button></p>` : ""}
    <div class="mute">공고는 초안으로 만들어지고, 게시 전 검사를 모두 통과해야 접수 중이 됩니다. 마감은 담당관이 직접 닫으며 되돌릴 수 없습니다. 요건(HRQ)은 코퍼스에 이미 있는 문서만 고를 수 있습니다.</div></div></div>`;
  document.getElementById("pflt").value = F;
  document.getElementById("pflt").onchange = e => { localStorage.setItem("adm_post_filter", e.target.value); sessionStorage.setItem("adm_post_lim", 30); postingsPage(); };
  const more = document.getElementById("pmore"); if (more) more.onclick = () => { sessionStorage.setItem("adm_post_lim", lim + 30); postingsPage(); };
  $app.querySelectorAll("button[data-s]").forEach(b => b.onclick = () => { localStorage.setItem("adm_posting", b.dataset.s); location.hash = "#/applicants"; });
  document.getElementById("new").onclick = () => { location.hash = "#/postings/new"; };
}
async function rawApi(path, method, body) {                                    // 오류 본문(이유 목록)을 그대로 보려고 상태 코드와 JSON을 돌려준다
  const h = {}; if (body !== undefined) h["Content-Type"] = "application/json";
  const r = await fetch(BASE + path, {method, headers: h, body: body === undefined ? undefined : JSON.stringify(body)});
  let j = {}; try { j = await r.json(); } catch (e) { }
  return {ok: r.ok, status: r.status, json: j};
}
async function postingDetailPage() {
  const code0 = decodeURIComponent(location.hash.replace(/^#/, "").split("?")[0].split("/")[2] || ""), code = code0 === "new" ? null : code0;
  const [opt, cur, rows, reqs, log] = await Promise.all([api("/api/posting-options"), code ? api(`/api/posting-admin/${encodeURIComponent(code)}`) : Promise.resolve(null), api("/api/posting-admin"),
    code ? api(`/api/postings/${encodeURIComponent(code)}/requirements`).catch(() => []) : Promise.resolve([]), code ? api(`/api/postings/${encodeURIComponent(code)}/extensions`).catch(() => []) : Promise.resolve([])]);
  const row = code ? rows.find(r => r.posting_code === code) || {} : {};
  const locked = new Set((cur && cur.locked_fields) || []), v = k => cur && cur[k] != null ? cur[k] : "";
  const state = cur ? pstate(cur) : "new", [lbl, cls] = state === "new" ? ["새 공고", ""] : (cur.closed_at ? PSTATUS.closed : (PSTATUS[cur.status] || [cur.status, ""]));
  const langs = new Set((cur && cur.required_langs) || []), cl = new Set((cur && cur.coding_langs) || []);
  const sel = (id, label, items, val, lockKey, full) => `<label class="pf${full ? " full" : ""}"><span>${label}</span><select id="${id}" ${locked.has(lockKey) ? "disabled" : ""}>${items.map(([k, n]) => `<option value="${esc(k)}" ${k === val ? "selected" : ""}>${esc(n)}</option>`).join("")}</select></label>`;
  const reqName = q => (q.heading || "").replace(q.requirement_id, "").trim();
  const msg = state === "new" ? "새 공고는 초안으로 만들어집니다. 게시 전 검사를 통과하면 게시할 수 있습니다." : state === "draft" ? "초안입니다. 게시 전 검사를 통과하면 게시할 수 있고, 게시하면 채용 홈에 보입니다." : state === "open" ? "게시했습니다. 채용 홈에 보입니다." : "마감되었습니다. 마감은 되돌릴 수 없습니다.";
  const editable = state !== "closed";
  $app.innerHTML = `<div class="wrap"><div class="titlebar"><a href="#/">← 공고 목록</a><h2>${esc(code ? v("title") : "새 공고")}</h2>${pill(lbl, cls)}<span style="flex:1"></span>
      ${state === "draft" ? '<button class="primary" id="pub">게시</button>' : ""}${state === "open" ? '<button id="close">마감</button>' : ""}${state === "draft" && !row.applicants ? '<button id="del">삭제</button>' : ""}</div>
    <div class="mute" style="margin:8px 0">${esc(msg)}</div><div id="out"></div>
    <div class="card">${locked.size ? `<div class="msg warn">지원자가 있어 직군·경력 레벨·경력 개월·필수 언어·제품 코드·HRQ 문서·코딩 언어·코딩 시간은 고칠 수 없습니다.</div>` : ""}
      <div class="pf-grid"><label class="pf full"><span>제목</span><input type="text" id="f-title" value="${esc(v("title"))}" ${editable ? "" : "disabled"}></label>
        ${sel("f-family", "직군", opt.job_families.map(f => [f.code, `${f.name} (${f.code})`]), v("job_family") || opt.job_families[0].code, "job_family")}
        ${sel("f-level", "경력 레벨", opt.levels.map(x => [x, x]), v("career_level") || opt.levels[0], "career_level")}
        <label class="pf"><span>경력 개월 (최소 / 최대, 시니어는 최대 비움)</span><span class="row"><input type="text" id="f-min" style="width:90px" value="${esc(v("min_relevant_months"))}" ${locked.has("min_relevant_months") ? "disabled" : ""}> <input type="text" id="f-max" style="width:90px" value="${esc(v("max_relevant_months"))}" ${locked.has("max_relevant_months") ? "disabled" : ""}></span></label>
        <label class="pf"><span>모집 인원</span><input type="text" id="f-head" value="${esc(v("headcount"))}" ${editable ? "" : "disabled"}></label>
        <div class="pf"><span>필수 언어</span><span class="row">${opt.langs.map(l => `<label><input type="checkbox" class="f-lang" value="${esc(l)}" ${langs.has(l) || (!cur && l === opt.langs[0]) ? "checked" : ""} ${locked.has("required_langs") ? "disabled" : ""}> ${esc(l)}</label>`).join("")}</span></div>
        ${sel("f-topic", "제품 코드 (허용 목록은 DB)", [["", "(선택 안 함)"], ...opt.topics.map(t => [t, t])], v("topic"), "topic")}
        ${sel("f-hrq", "인력 요청서(HRQ) 요건 문서 — 기존 문서에서만 선택", opt.hrq_docs.map(d => [d.doc_id, `${d.doc_id} · ${d.title} (요건 ${d.requirements}개)`]), v("hrq_doc") || (opt.hrq_docs[0] || {}).doc_id, "hrq_doc", true)}
        ${code ? `<div class="pf full"><span>이 공고의 평가 기준 (요건 문서는 이 화면에서 바꾸지 않습니다)</span><div style="font-size:14px;line-height:1.8">${reqs.filter(q => q.kind === "required").length ? `<b>필수</b> ${reqs.filter(q => q.kind === "required").map(q => esc(reqName(q))).join(" · ")}` : ""}${reqs.filter(q => q.kind !== "required").length ? `<br><b>우대</b> ${reqs.filter(q => q.kind !== "required").map(q => esc(reqName(q))).join(" · ")}` : ""}${reqs.length ? "" : '<span class="mute">연결된 요건이 없습니다.</span>'}</div></div>` : ""}
        <label class="pf"><span>접수 마감</span><input type="datetime-local" id="f-apply" value="${toLocal(v("apply_until"))}" ${editable ? "" : "disabled"}></label>
        <label class="pf"><span>결과 발표일 (선택, 응시 완료 화면에 표시)</span><input type="date" id="f-announce" value="${esc(String(v("announce_on")).slice(0, 10))}" ${editable ? "" : "disabled"}></label>
        <label class="pf"><span>응시 시작 (선택 — 있으면 응시 기간이 정해집니다)</span><input type="datetime-local" id="f-from" value="${toLocal(v("exam_from"))}" ${editable ? "" : "disabled"}></label>
        <label class="pf"><span>전형 마감 (응시 기간 끝)</span><input type="datetime-local" id="f-close" value="${toLocal(v("close_at"))}" ${editable ? "" : "disabled"}></label>
        <label class="pf"><span>코딩 테스트 시간 (분, 10~300)</span><input type="text" id="f-cmin" style="width:90px" value="${esc(cur ? cur.coding_minutes : 90)}" ${locked.has("coding_minutes") ? "disabled" : ""}></label>
        <div class="pf"><span>코딩 테스트 언어</span><span class="row">${opt.langs.map(l => `<label><input type="checkbox" class="f-clang" value="${esc(l)}" ${cl.has(l) || !cur ? "checked" : ""} ${locked.has("coding_langs") ? "disabled" : ""}> ${esc(l === "java" ? "Java 17" : "Python 3")}</label>`).join("")}</span></div></div>
      <p class="mute" style="margin-top:10px">응시 기간이 있으면 지원 건의 응시 기한은 전형 마감(·재량 마감)이고, 없으면 안내 발송 + ${esc(POLICY.invite_days)}일 규칙이 적용됩니다.</p>
      ${editable ? `<button class="primary" id="save">${code ? "저장" : "초안으로 만들기"}</button>` : ""}</div>
    ${code ? `<div class="pf-2"><div class="card"><h3 style="margin-top:0">설정 · 담당</h3><div class="kv"><span>출처</span><b>${esc(v("source") === "doc_agent" ? "문서 편입" : "담당관 작성")}</b></div><div class="kv"><span>지원자</span><b>${row.applicants ?? 0}명</b></div>
        <div class="kv"><span>HRQ</span><b>${esc(v("hrq_doc") || "-")}</b></div><div class="kv"><span>제품 코드</span><b>${esc(v("topic") || "-")}</b></div>
        <p style="margin-bottom:0"><a href="#/settings">AI 면접 설정</a> &nbsp; <a href="#/documents" data-pick="${esc(code)}">1차 서류 결정</a> &nbsp; <a href="#/applicants" data-pick="${esc(code)}">지원자 현황</a></p></div>
      <div class="card"><h3 style="margin-top:0">기록</h3>${cur.closed_at ? `<div class="mute" style="font-size:13px">${esc(dt(cur.closed_at))} ${esc(cur.closed_by || "")} 마감${cur.close_reason ? " · " + esc(cur.close_reason) : ""}</div>` : ""}
        ${log.length ? log.map(l => `<div class="mute" style="font-size:13px">${esc(dt(l.at))} ${esc(l.changed_by)} 응시 기간 연장 ${esc(dt(l.old_close_at))} → ${esc(dt(l.new_close_at))} · ${esc(l.reason)}</div>`).join("") : '<div class="mute" style="font-size:13px">연장 기록이 없습니다.</div>'}
        ${cur.close_at && !cur.closed_at ? `<div style="margin-top:10px"><b style="font-size:13px">응시 기간 연장</b> <span class="mute" style="font-size:12px">끝(전형 마감)을 늘리는 것만 가능하고 사유가 기록됩니다.</span>
          <div class="row" style="margin-top:6px"><input type="datetime-local" id="x-close" style="width:auto"><input type="text" id="x-reason" placeholder="사유 (필수)" style="flex:1;min-width:140px"><button id="x-save">연장</button></div></div>` : ""}</div></div>` : ""}</div>`;
  $app.querySelectorAll("[data-pick]").forEach(a => a.onclick = () => localStorage.setItem("adm_posting", a.dataset.pick));
  const done = (m, k = "ok") => say("out", m, k);
  if (document.getElementById("save")) document.getElementById("save").onclick = async () => {
    const num = id => { const x = document.getElementById(id).value.trim(); return x === "" ? null : +x; };
    const body = {title: document.getElementById("f-title").value, apply_until: toIso(document.getElementById("f-apply").value), close_at: toIso(document.getElementById("f-close").value),
      exam_from: toIso(document.getElementById("f-from").value), headcount: num("f-head"), announce_on: document.getElementById("f-announce").value || null};
    if (!locked.has("coding_minutes")) { body.coding_minutes = num("f-cmin"); body.coding_langs = [...document.querySelectorAll(".f-clang:checked")].map(x => x.value); }
    if (!locked.has("job_family")) {
      body.job_family = document.getElementById("f-family").value; body.career_level = document.getElementById("f-level").value;
      body.min_relevant_months = num("f-min"); body.max_relevant_months = num("f-max");
      body.required_langs = [...document.querySelectorAll(".f-lang:checked")].map(x => x.value); body.topic = document.getElementById("f-topic").value || null; body.hrq_doc = document.getElementById("f-hrq").value;
    }
    const r = await rawApi(code ? `/api/postings/${encodeURIComponent(code)}` : "/api/postings", code ? "PUT" : "POST", body);
    if (r.ok) { if (!code) { location.hash = "#/postings/" + encodeURIComponent(r.json.posting_code); return; } done("저장했습니다."); setTimeout(() => postingDetailPage(), 500); return; }
    done(esc(r.json.detail || r.json.error || "저장하지 못했습니다") + (r.json.reasons && r.json.reasons.length ? `<ul>${r.json.reasons.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : ""), "bad");
  };
  if (document.getElementById("pub")) document.getElementById("pub").onclick = async () => {
    const r = await rawApi(`/api/postings/${encodeURIComponent(code)}/publish`, "POST");
    if (r.ok) { postingDetailPage(); return; }
    done(`<b>게시 전 검사를 통과하지 못했습니다.</b><ul>${(r.json.reasons || [r.json.detail]).map(x => `<li>${esc(x)}</li>`).join("")}</ul>`, "bad");
  };
  if (document.getElementById("close")) document.getElementById("close").onclick = async () => {
    if (!confirm(`${code} 공고를 마감합니다. 되돌릴 수 없습니다.`)) return;
    try { await api(`/api/postings/${encodeURIComponent(code)}/close`, {method: "POST", body: {reason: "담당관 마감"}}); postingDetailPage(); } catch (e) { done(esc(e.message), "bad"); }
  };
  if (document.getElementById("del")) document.getElementById("del").onclick = async () => {
    if (!confirm(`초안 공고 ${code} 를 삭제합니다. 되돌릴 수 없습니다.`)) return;
    const r = await rawApi(`/api/postings/${encodeURIComponent(code)}`, "DELETE");
    if (r.ok) { location.hash = "#/"; } else done(esc(r.json.detail || r.json.error || "삭제하지 못했습니다"), "bad");
  };
  if (document.getElementById("x-save")) document.getElementById("x-save").onclick = async () => {
    const r = await rawApi(`/api/postings/${encodeURIComponent(code)}/extend`, "POST", {close_at: toIso(document.getElementById("x-close").value), reason: document.getElementById("x-reason").value});
    if (r.ok) { done("응시 기간을 연장했습니다."); setTimeout(() => postingDetailPage(), 500); return; }
    done(esc(r.json.detail || r.json.error || "연장하지 못했습니다"), "bad");
  };
}

// ───────────────── 시험용 응시자 만들기 (시험 모드 전용) ─────────────────
const testApplicantCard = () => `<div class="card" style="margin:10px 0;border:1px dashed var(--warn)"><b>시험용 응시자 만들기</b> <span class="pill warn">시험 모드</span>
  <div class="mute" style="margin-top:4px">위에서 고른 공고에 <b>지원자1</b> 또는 <b>지원자2</b>로 지원서를 만들고, AI 1차 평가와 합격 기록(시험용 자동 합격)을 거쳐 <b>응시 링크를 <span id="tmail">…</span> 로 메일</b>로 보냅니다. 약 2분 걸립니다.
  계정(아이디·비밀번호)은 만들지 않고, 링크만으로 바로 응시합니다. 받는 주소는 서버 설정(TEST_MAIL_TO)에 고정되어 있습니다.</div>
  <div class="row" style="margin-top:8px"><button class="primary" data-tn="1">지원자1 만들고 메일 보내기</button><button class="primary" data-tn="2">지원자2 만들고 메일 보내기</button></div><div id="tstat" style="margin-top:8px"></div></div>`;
async function bindTestApplicants(code) {
  const cfg = await api("/api/test/applicants/config").catch(() => ({ready: false, mail_to: ""}));
  const mail = document.getElementById("tmail"); if (mail) mail.textContent = cfg.ready ? cfg.mail_to : "(주소 미설정)";
  const stat = document.getElementById("tstat");
  document.querySelectorAll("button[data-tn]").forEach(b => { b.disabled = !cfg.ready || !code; b.onclick = async () => {
    document.querySelectorAll("button[data-tn]").forEach(x => x.disabled = true);
    stat.innerHTML = `<div class="msg">요청하는 중…</div>`;
    try {
      const {job} = await api("/api/test/applicants", {method: "POST", body: {n: +b.dataset.tn, posting_code: code}});
      for (;;) {
        await sleep(3000);
        const j = await api(`/api/test/applicants/${job}`);
        if (!j.done) { stat.innerHTML = `<div class="msg">${esc(j.message)}${j.application_id ? ` <span class="mute">(지원 #${j.application_id})</span>` : ""}…</div>`; continue; }
        if (j.error) { stat.innerHTML = `<div class="msg bad">실패: ${esc(j.error)}</div>`; break; }
        const m = (j.result.mail || {}).status;
        const txt = m === "sent" ? `${esc(cfg.mail_to)} 으로 응시 안내 메일을 보냈습니다. 받은 편지함(스팸함 포함)을 확인하세요.` : m === "outbox" ? "메일은 발신함에만 저장됐습니다(실제 발송 아님). 아래 링크를 쓰세요." : `메일을 보내지 못했습니다(${esc((j.result.mail || {}).error || "")}). 아래 링크를 쓰세요.`;
        stat.innerHTML = `<div class="msg ${m === "sent" ? "ok" : "warn"}"><b>${esc(j.result.name)}</b> 준비 완료 (지원 #${j.result.application_id}). ${txt}<br>응시 링크(한 번만 표시됩니다): <input type="text" readonly value="${esc(j.result.link)}" onclick="this.select()"></div>`;
        break;
      }
    } catch (e) { stat.innerHTML = `<div class="msg bad">${esc(e.message)}</div>`; }
    document.querySelectorAll("button[data-tn]").forEach(x => x.disabled = !cfg.ready || !code);
  }; });
}

// ───────────────── ADM-030 지원자 현황 ─────────────────
const VALUE_KO = {OWN: "주인의식", COL: "함께 일하기", INT: "정직", CUS: "고객 먼저", GRW: "성장"};           // 결핍 가치(인재상 5개)
const COARSE = st => ({submitted: ["서류 접수", ""], screen_failed: ["서류 접수", ""], screen_rejected: ["서류 불합격", "bad"], screen_passed: ["2차 대상", "ok"], coding_waiting: ["2차 대상", "ok"], scheduled: ["2차 대상", "ok"], invite_sent: ["2차 진행", "ok"],
  coding: ["2차 진행", "ok"], interview: ["2차 진행", "ok"], report_ready: ["2차 완료", "ok"], final_pass: ["최종 합격", "ok"], final_fail: ["최종 불합격", "bad"], no_show: ["불참", "warn"], withdrawn: ["철회", "warn"]})[st] || [st, ""];
function resumePanelHtml(r) {                                                // 지원자 현황 오른쪽 패널: 이력서 요약(인적사항은 담당자에게만 보인다)
  const a = r.application, pi = r.pii || {}, S = r.sections || {}, kv = (k, v) => `<div class="kv"><span>${k}</span><b>${fmt(v)}</b></div>`;
  const age = pi.birth_date ? Math.floor((Date.now() - new Date(pi.birth_date)) / 31557600000) : null;
  const list = (arr, f) => (arr || []).map(f).filter(Boolean);
  const edu = list(S.educations, e => [e.school, e.major, e.status].filter(Boolean).join(" ")), car = list(S.careers, c => [c.company, c.role, c.total_text].filter(Boolean).join(" "));
  const sk = list(S.skills, s => s.skill_text_raw && s.skill_text_raw !== "기재사항 없음" ? s.skill_text_raw : "");
  const lines = String(a.headline || "").trim();
  return `<div class="card"><div class="rp-h"><h3>${esc(pi.name || "")} 이력서</h3><span style="flex:1"></span><a href="#/resume/${a.application_id}"><button>이력서 전체 보기</button></a><button id="rpclose">닫기</button></div>
    ${kv("이름", pi.name)}${kv("성별", GENDER[pi.gender] || pi.gender)}${kv("생년월일", pi.birth_date)}${kv("나이", age)}${kv("연락처", pi.phone)}${kv("이메일", pi.email)}${kv("주소", pi.address)}${kv("지원 직무", (lines.match(/^(.+?지원)(\s|$)/) || [])[1] || "-")}
    ${kv("학력", edu.join(" · "))}${kv("경력", car.join(" · "))}${kv("기술", sk.join(", "))}
    ${lines ? `<h4 style="margin:12px 0 4px">소개</h4><div class="mute" style="white-space:pre-wrap">${esc(lines)}</div>` : ""}
    ${(S.skills || []).length ? `<h4 style="margin:12px 0 4px">보유기술</h4>${list(S.skills, s => `<div style="font-size:13px"><b>${esc(s.field_raw || "")}</b> <span class="mute">${esc(s.skill_text_raw || "")}</span>${s.description ? `<div class="mute">${esc(s.description)}</div>` : ""}</div>`).join("")}` : ""}
    ${(S.projects || []).length ? `<h4 style="margin:12px 0 4px">프로젝트 소개서</h4>${list(S.projects, p => `<div style="font-size:13px;margin-bottom:8px"><b>${esc(p.title || "")}</b> <span class="mute">${esc(p.start_date || "")} ~ ${esc(p.end_date || "")} · ${esc(p.team_size || "")}명</span><div class="mute">${esc(p.env_raw || "")}</div><div>${esc(String(p.role || "").slice(0, 160))}</div></div>`).join("")}` : ""}</div>`;
}
async function bindResumePanel() {
  const apl = document.getElementById("apl"), panel = document.getElementById("rpanel"); if (!apl) return;
  const open = async id => {
    apl.classList.add("open"); panel.innerHTML = '<div class="card"><div class="mute">이력서를 불러오는 중…</div></div>';
    $app.querySelectorAll("tr[data-row]").forEach(tr => tr.classList.toggle("sel", tr.dataset.row === String(id)));
    try { panel.innerHTML = resumePanelHtml(await api(`/api/applicants/${id}/resume`)); document.getElementById("rpclose").onclick = () => { apl.classList.remove("open"); panel.innerHTML = ""; $app.querySelectorAll("tr.sel").forEach(tr => tr.classList.remove("sel")); }; }
    catch (e) { panel.innerHTML = `<div class="card"><div class="msg bad">${esc(e.message)}</div></div>`; }
  };
  $app.querySelectorAll("[data-open]").forEach(el => el.onclick = e => { e.preventDefault(); open(el.dataset.open); });
}

async function applicantsPage() {
  const bar = await postingBar(); const code = posting();
  const rows = code ? await api(`/api/applicants?posting_code=${encodeURIComponent(code)}`) : [];
  const gen = a => GENDER[a.gender] || a.gender, ages = rows.map(a => a.age).filter(x => x != null);
  const stats = `<div class="stats"><div class="stat"><small>지원자</small><b>${rows.length}명</b></div>
    <div class="stat"><small>성별</small><b>남 ${rows.filter(a => gen(a) === "남").length} · 여 ${rows.filter(a => gen(a) === "여").length}</b></div>
    <div class="stat"><small>나이</small><b>${ages.length ? `${Math.min(...ages)} ~ ${Math.max(...ages)}세` : "-"}</b></div>
    <div class="stat"><small>2차 대상</small><b>${rows.filter(a => a.first_decision === "pass").length}명</b></div></div>`;
  $app.innerHTML = `<div class="wrap"><div class="titlebar"><h2>지원자 현황</h2>${bar.html}</div>${stats}${TESTMODE ? testApplicantCard() : ""}<div id="out"></div>
    <div class="apl" id="apl"><div class="card apl-l"><table><tr><th>이름</th><th class="nw">성별·나이</th><th class="nw">지원 상태</th><th class="nw">상세 단계</th><th class="nw">AI 결론(참고)</th><th class="nw">1차 결정</th><th class="nw">결핍 가치</th><th class="nw">코딩</th><th class="nw">면접</th><th class="nw">면접 시작 난이도</th><th class="nw">조치</th><th class="nw">이력서</th></tr>
    ${rows.map(a => `<tr data-row="${a.application_id}"><td class="nw"><a href="#" data-open="${a.application_id}">${who(a.application_id)}</a><div class="mute">공고 내 ${esc(a.posting_no)}번</div></td><td class="nw">${fmt(gen(a))} · ${fmt(a.age)}</td>
      <td class="nw">${pill(COARSE(a.status)[0], COARSE(a.status)[1])}</td><td class="nw">${pill(STATUS[a.status] || a.status)}</td>
      <td class="nw">${a.conclusion ? pill(CONCL[a.conclusion] || a.conclusion, a.conclusion === "recommend" ? "ok" : (a.conclusion === "not_recommend" ? "" : "warn")) : "-"}</td><td class="nw">${a.first_decision ? pill(DEC[a.first_decision] || a.first_decision, a.first_decision === "pass" ? "ok" : a.first_decision === "reject" ? "bad" : "warn") : "-"}</td>
      <td class="nw">${a.weak_value ? `<span title="${esc(VALUE_KO[a.weak_value] || "")}">${esc(a.weak_value)}</span>` : "-"}</td>
      <td class="nw">${a.q3_scaled == null ? "-" : `${Number(a.q3_scaled).toFixed(1)} <span class="mute">${esc(a.q3_grade || "")}</span>`}</td><td class="nw">${a.tech_score == null ? "-" : Number(a.tech_score).toFixed(1)}${a.provisional ? " " + pill("확정 아님", "warn") : ""}</td>
      <td class="nw">${esc(a.interview_band || "-")}</td>
      <td class="nw">${a.system_failure ? pill("시스템 장애로 중단", "warn") + " " : ""}${a.status === "coding_waiting" ? `<button class="primary" data-a="invite" data-id="${a.application_id}">응시 안내 발송</button>` : ""}${a.status === "interview" ? `<button data-a="eval" data-id="${a.application_id}">종합 평가 실행</button>` : ""}</td>
      <td class="nw"><button data-open="${a.application_id}">열기</button></td></tr>`).join("") || `<tr><td colspan="12" class="mute">지원자가 없습니다.</td></tr>`}</table>
    <div class="mute" style="margin-top:8px">종합 점수는 없습니다. 코딩 3번 환산 점수(도달 등급)와 화상 기술 점수를 따로 봅니다. 성별·나이·이력서 인적사항은 담당자만 볼 수 있습니다.</div></div><aside class="apl-r" id="rpanel"></aside></div></div>`;
  bindPosting(); if (TESTMODE) bindTestApplicants(code); bindResumePanel();
  $app.querySelectorAll("button[data-a]").forEach(b => b.onclick = async () => {
    const id = b.dataset.id; b.disabled = true;
    try {
      if (b.dataset.a === "invite") { const r = await api(`/api/invite/${id}`, {method: "POST"}); window.__mailNote = r.mail ? (r.mail.status === "sent" ? "응시 안내 메일을 보냈습니다." : r.mail.status === "outbox" ? "메일은 발신함에만 저장됐습니다(실제 발송 아님). 링크를 직접 전달해 주세요." : `메일을 보내지 못했습니다(${r.mail.error}). 링크를 직접 전달해 주세요.`) : ""; const link = `${await applicantBase()}/#/exam?token=${r.token}`;
        say("out", `${esc(window.__mailNote || "")}<br>응시 링크(한 번만 표시됩니다): <input type="text" readonly value="${esc(link)}" onclick="this.select()">`, "ok"); }
      else await longJob("eval", id, "종합 평가 중입니다…", () => api(`/api/evaluate/${id}`, {method: "POST"}), r => `${who(id)} 보고서 ${esc(r.report_status)}`);
    } catch (e) { say("out", esc(e.message), "bad"); b.disabled = false; }
  });
  markBusy();
}

// ───────────────── ADM-040 1차 서류 결정 ─────────────────
async function documentsPage() {
  const bar = await postingBar(); const code = posting();
  const rows = code ? await api(`/api/documents?posting_code=${encodeURIComponent(code)}`) : [];
  const reqs = code ? await api(`/api/postings/${encodeURIComponent(code)}/requirements`).catch(() => []) : [];
  const confirmBtn = () => `<button class="primary" data-act="confirm">결정 확인 (합격 <span class="n-pass">0</span> · 불합격 <span class="n-reject">0</span> · 보류 <span class="n-hold">0</span>)</button>`;
  const post = (bar.ps || []).find(p => p.posting_code === code) || {};
  const nRec = rows.filter(r => r.conclusion === "recommend").length, nNot = rows.filter(r => r.conclusion === "not_recommend").length, nBlank = rows.filter(r => r.evaluation_id && r.conclusion !== "recommend" && r.conclusion !== "not_recommend").length;
  const dcount = k => rows.filter(r => r.latest_decision === k).length;
  const d10 = v => v ? String(v).slice(0, 10) : "";
  const sched = [post.apply_until ? `접수 마감 ${d10(post.apply_until)}` : "", post.announce_on ? `발표 ${d10(post.announce_on)}` : "", (post.exam_from || post.close_at) ? `2차 응시 ${d10(post.exam_from)} ~ ${d10(post.close_at)}` : ""].filter(Boolean);
  const stats = `<div class="stats"><div class="stat"><small>지원자</small><b>${rows.length}명${post.headcount ? ` · 모집 ${esc(post.headcount)}명` : ""}</b></div>
    <div class="stat"><small>AI 결론(참고) · 추천·비추천·빈칸</small><b>${nRec} · ${nNot} · ${nBlank}</b></div>
    <div class="stat"><small>합격·불합격·보류</small><b>${dcount("pass")} · ${dcount("reject")} · ${dcount("hold")}</b></div>
    <div class="stat"><small>일정</small><b style="font-size:14px;line-height:1.6">${sched.length ? sched.map(esc).join("<br>") : "일정 미정"}</b></div></div>`;
  const reqName = q => (q.heading || "").replace(q.requirement_id, "").trim();
  const reqReq = reqs.filter(q => q.kind === "required"), reqPref = reqs.filter(q => q.kind !== "required");
  const critHtml = `<div class="card" style="margin:12px 0"><b>1차 평가 기준</b> <span class="mute">(인력 요청서 요건 · 필수 ${reqReq.length}개 · 우대 ${reqPref.length}개)</span>
    <div style="margin:8px 0;line-height:1.8;font-size:14px">${reqReq.length ? `<b>필수</b> ${reqReq.map(q => esc(reqName(q))).join(" · ")}` : ""}${reqPref.length ? `<br><b>우대</b> ${reqPref.map(q => esc(reqName(q))).join(" · ")}` : ""}${reqs.length ? "" : '<span class="mute">이 공고에 연결된 요건이 없습니다.</span>'}</div>
    <div class="mute" style="font-size:13px">AI는 이 항목과 이력서의 실제 경험을 보고 항목마다 충족·부분·부족·근거 없음을 붙여 추천합니다. 요건을 채우지 못해도 자동 탈락은 없고, 요건 문서는 이 화면에서 바꾸지 않습니다.</div></div>`;
  const decidable = r => r.status === "submitted" && r.evaluation_id;
  const stage = r => decidable(r) ? "wait" : (r.status === "submitted" ? "before" : "done");        // 결정 대기 · 평가 전(AI 평가를 먼저 시작해야 함) · 결정 완료
  const cnt = k => rows.filter(r => stage(r) === k).length;
  const FILTER = localStorage.getItem("adm_doc_filter") || "all";
  const shown = rows.filter(r => FILTER === "all" || stage(r) === FILTER);
  const summary = `<div class="summary">${pill("전체 " + rows.length)}${pill("결정 대기 " + cnt("wait"), "warn")}${pill("평가 전 " + cnt("before"))}${pill("결정 완료 " + cnt("done"), "ok")}<span style="flex:1"></span>
    <label class="mute">보기 <select id="flt" style="width:auto"><option value="all">전체</option><option value="wait">결정 대기만</option><option value="before">평가 전만</option><option value="done">결정 완료만</option></select></label></div>`;
  const aiCell = r => r.evaluation_id ? `<div>${pill(CONCL[r.conclusion] || "빈칸", r.conclusion === "recommend" ? "ok" : (r.conclusion === "not_recommend" ? "" : "warn"))}</div>`
    : (r.status === "submitted" ? `<button data-a="start" data-id="${r.application_id}">1차 평가 시작</button><div class="mute" style="font-size:12px">AI 평가를 먼저 해야 결정할 수 있습니다</div>` : "-");
  const basisCell = r => r.evaluation_id ? `${reqChecklist(r.labels)}<div style="margin-top:6px"><button data-a="view" data-id="${r.application_id}">상세</button></div>` : "";
  const opinionCell = r => r.evaluation_id && r.conclusion_reason ? `<div class="mute cut2" style="cursor:pointer" title="눌러서 전체 보기">${esc(r.conclusion_reason)}</div>` : '<span class="mute">-</span>';
  const decCell = r => {
    if (stage(r) === "wait") return `<select class="dec" data-d="${r.application_id}" data-ev="${r.evaluation_id}"><option value="">선택 안 함</option><option value="pass">합격</option><option value="reject">불합격</option><option value="hold">보류</option></select>
      <div style="margin-top:6px"><input type="text" data-r="${r.application_id}" placeholder="사유 (비우면 공통 사유)" style="width:190px"></div>`;
    if (stage(r) === "before") return `<select class="dec" disabled title="먼저 1차 평가를 시작하세요"><option>1차 평가 후 선택</option></select>`;
    return r.latest_decision ? pill(DEC[r.latest_decision] || r.latest_decision, r.latest_decision === "pass" ? "ok" : r.latest_decision === "reject" ? "bad" : "warn") + `<div class="mute">${esc(r.decided_by || "")}</div>` : "-";
  };
  $app.innerHTML = `<div class="wrap"><div class="titlebar"><h2>1차 서류 결정</h2>${bar.html}<span style="flex:1"></span>${confirmBtn()}</div>${stats}
    <div class="mute" style="font-size:13px;line-height:1.7;margin:10px 0">1차 점수는 없습니다. AI 결론(추천·비추천·빈칸)은 참고용이고 결정은 담당관이 합니다. AI 결론과 상관없이 누구든 합격·불합격·보류를 고를 수 있습니다. ${holdNote()}<br>요건 미충족은 비고로만 표시하며 자동 탈락은 없습니다. 목록 위·아래의 '결정 확인'으로 확정하고, 검색 수치는 '상세'에서만 보입니다. 발표 전까지 지원자에게는 아무것도 보이지 않습니다.</div>
    ${critHtml}${summary}<div id="out"></div>
    <div class="card"><table><tr><th class="nw">지원자</th><th class="nw">AI 결론(참고)</th><th>근거 (요건별 판정)</th><th>의견</th><th class="nw">결정 · 사유</th><th class="nw">단계</th></tr>
    ${shown.map(r => `<tr><td class="nw">${who(r.application_id)}<div class="mute">공고 내 ${esc(r.posting_no)}번</div></td><td class="nw">${aiCell(r)}</td>
      <td style="min-width:300px;max-width:520px">${basisCell(r)}</td><td style="min-width:240px;max-width:380px">${opinionCell(r)}</td>
      <td class="nw">${decCell(r)}</td><td class="nw">${pill(STATUS[r.status] || r.status)}${stage(r) === "done" ? '<div class="mute" style="font-size:12px">발표 전 비공개</div>' : ""}</td></tr>`).join("") || `<tr><td colspan="6" class="mute">${rows.length ? "이 보기에 해당하는 지원자가 없습니다." : "지원자가 없습니다."}</td></tr>`}</table></div>
    <div class="row sticky-bar"><input type="text" id="creason" placeholder="공통 사유 — 행별 사유가 비어 있는 결정에 쓰입니다 (사유는 필수)" style="flex:1;min-width:260px">${confirmBtn()}</div><div id="result"></div><div id="detail"></div></div>`;
  document.getElementById("flt").value = FILTER;
  document.getElementById("flt").onchange = e => { localStorage.setItem("adm_doc_filter", e.target.value); documentsPage(); };
  bindCut();                                                                                                    // AI 의견은 2줄까지 보이고, 눌러서 전체를 본다
  bindPosting(); markBusy();
  const drafts = reasonDrafts("doc", code);
  const picks = () => [...$app.querySelectorAll("select[data-d]")].filter(s => s.value).map(s => ({id: +s.dataset.d, ev: +s.dataset.ev, decision: s.value,
    reason: ($app.querySelector(`input[data-r="${s.dataset.d}"]`)?.value || "").trim() || (document.getElementById("creason")?.value || "").trim()}));
  const refresh = () => { const p = picks(); ["pass", "reject", "hold"].forEach(k => $app.querySelectorAll(".n-" + k).forEach(e => e.textContent = p.filter(x => x.decision === k).length)); };
  $app.querySelectorAll("select[data-d]").forEach(s => s.onchange = refresh); refresh();      // 저장돼 있던 선택이 채워졌으면 합격·불합격·보류 개수도 맞춘다
  $app.querySelectorAll("button[data-act=confirm]").forEach(b => b.onclick = async () => {
    const p = picks(); if (!p.length) return say("out", "선택한 지원자가 없습니다.", "bad");
    if (missingReasons(p)) return;
    if (!confirm(`결정을 확정합니다: ${confirmText(p)}\n${p.some(x => x.decision === "hold") ? holdNote() + "\n" : ""}확정하면 되돌릴 수 없습니다.`)) return;
    $app.querySelectorAll("button").forEach(x => x.disabled = true);
    const res = await bulkDecide(p, x => api(`/api/screening/${x.id}/decision`, {method: "POST", body: {decision: x.decision, reason: x.reason, evaluation_id: x.ev}}));
    const failed = new Set(res.bad.map(x => x.id));
    drafts.done(res.ok.map(x => x.id), !res.bad.length);
    await sleep(300); await documentsPage();                                // 목록을 다시 읽는다(성공한 건은 결정이 표시됨)
    showResult(res);
    failed.forEach(id => { const s = $app.querySelector(`select[data-d="${id}"]`); const f = p.find(x => x.id === id); if (s && f) { s.value = f.decision; } });
    refresh();
  });
  $app.querySelectorAll("button[data-a]").forEach(b => b.onclick = async () => {
    const id = b.dataset.id; b.disabled = true;
    try {
      if (b.dataset.a === "start") { await longJob("start", id, "AI 1차 평가 중입니다… (몇 분 걸릴 수 있습니다)", () => api(`/api/screening/${id}/start`, {method: "POST"}), () => `${who(id)} 1차 평가가 끝났습니다`); return; }
      const v = (await api(`/api/screening/${id}`))[0] || {};
      const row = rows.find(x => String(x.application_id) === String(id)) || {};
      const lbls = row.labels || [];
      const evTable = lbls.length ? `<table><tr><th class="nw">요건</th><th class="nw">구분</th><th class="nw">판정</th><th>이 지원자에 대한 이유</th><th>이력서 원문 인용</th></tr>${lbls.map(l => `<tr><td><b>${esc(shortId(l.requirement_id))}</b><div class="mute">${esc(reqTitle(l.requirement))}</div></td>
        <td class="nw">${l.kind === "required" ? pill("필수", "ok") : pill("우대")}</td><td class="nw">${pill(l.label, LBL[l.label] || "")}</td><td>${esc(l.reason || "-")}</td>
        <td>${l.quote ? `“${esc(l.quote)}”` : '<span class="mute">인용할 근거 없음(자동 탈락 아님)</span>'}</td></tr>`).join("")}</table>`
        : `<div class="mute">요건별 판정 기록이 없습니다(옛 평가이거나 평가 실패).</div>`;
      const checkIn = lstOf(row.check_in).length ? `<p><b>면접에서 확인할 점</b></p><ul>${lstOf(row.check_in).map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : "";
      const li = (arr, f) => lstOf(arr).map(f).join("") || "<li>-</li>";
      const strengths = li(v.strength_summary, x => x && x.note ? `<li>${esc(x.note)}${x.jdc_id ? ` <span class="mute">(${esc(x.jdc_id)})</span>` : ""}</li>` : `<li>${esc(typeof x === "string" ? x : JSON.stringify(x))}</li>`);
      const pfv = v.project_fit, pf = pfv && typeof pfv === "object" ? `<b>${esc(pfv.judgement || "")}</b> ${esc(pfv.summary || pfv.reason || "")}${pfv.candidate_quote ? `<div class="mute">“${esc(pfv.candidate_quote)}”</div>` : ""}` : esc(pfv || "-");
      const awards = li(v.award_cert_opinion, x => x && x.item ? `<li><b>${esc(x.item)}</b> <span class="mute">(${esc(x.level || "")}${x.wanted ? " · 반기는 종류" : ""})</span> ${esc(x.opinion || "")}</li>` : `<li>${esc(typeof x === "string" ? x : JSON.stringify(x))}</li>`);
      document.getElementById("detail").innerHTML = `<div class="card"><h3>${who(id)} · AI 평가 근거</h3>
        <p><b>AI 결론</b> ${esc(v.conclusion_display || "-")}</p><p>${esc(row.conclusion_reason || "")}</p>${reqChecklist(lbls, true)}<p><b>기술 강점 요약</b></p><ul>${strengths}</ul>
        <p><b>필수·우대 요건별 판정과 이력서 인용</b></p>${evTable}${checkIn}
        <p><b>프로젝트 적합성</b> ${pf}</p>
        <p><b>수상·자격 의견</b></p><ul>${awards}</ul>
        <div class="mute">요건 미충족은 비고로만 표시하며 자동 탈락은 없습니다. 검색 수치는 점수·순위에 쓰지 않습니다.</div></div>`;
      b.disabled = false;
    } catch (e) { say("out", esc(e.message), "bad"); b.disabled = false; }
  });
}

// ───────────────── ADM-034 코딩 결과 ─────────────────
async function codingPage() {
  const did = location.hash.replace(/^#/, "").split("?")[0].split("/")[2];
  if (did) return codingDetailPage(+did);
  const bar = await postingBar(); const code = posting();
  const rows = code ? await api(`/api/coding?posting_code=${encodeURIComponent(code)}`) : [];
  $app.innerHTML = `<div class="wrap"><div class="titlebar"><h2>코딩 결과</h2>${bar.html}</div>${statCards([["응시 완료", rows.length + "명"], ["3번 환산 점수 평균", avg(rows.map(r => r.q3_scaled))],
    ["도달 등급 (L1~L5)", ["L5", "L4", "L3", "L2", "L1"].map(g => [g, rows.filter(r => r.q3_grade === g).length]).filter(x => x[1]).map(x => x.join(" ")).join(" · ") || "-"], ["대체 문제로 출제", rows.filter(r => (r.fallback_flags || []).includes("llm_verify_failed")).length + "건"]])}<div class="card"><table><tr><th>지원</th><th>응시 시각</th><th>상태</th><th>통과 수 (1·2·3번)</th><th>1·2번 부분 점수</th><th>3번 통과율</th><th>3번 환산 점수 · 도달 등급</th><th>면접 시작 난이도</th><th>3번 출제 경로</th><th></th></tr>
    ${rows.map(r => `<tr><td>${who(r.application_id)}</td><td class="mute">${r.started_at ? esc(dt(r.started_at)) : "-"}</td><td>${pill(STATUS[r.status] || r.status)}</td><td>${[1, 2, 3].map(n => { const x = (r.passes || {})[n]; return x && x.total != null ? `${x.pass}/${x.total}` : "-"; }).join(" · ")}</td><td>${fmt(r.q1_partial)} · ${fmt(r.q2_partial)}</td><td>${fmt(r.q3_partial)}</td>
      <td>${r.q3_scaled == null ? "-" : Number(r.q3_scaled).toFixed(1)} · ${esc(r.q3_grade || "-")}${r.q3_base_grade && r.q3_grade && r.q3_base_grade !== r.q3_grade ? " " + `<span class="pill ok" title="${esc(r.upgrade_reason || "")}">상향 ${esc(r.q3_base_grade)}→${esc(r.q3_grade)}</span>` : ""}</td><td>${esc(r.interview_band || "-")}</td>
      <td>${(r.fallback_flags || []).includes("llm_verify_failed") ? pill("대체 문제", "warn") : pill("즉석 출제", "ok")}${r.critic_ran ? " " + pill("critic") : ""}</td><td><a href="#/coding/${r.application_id}"><button>상세</button></a></td></tr>`).join("") || `<tr><td colspan="10" class="mute">코딩을 마친 지원자가 없습니다.</td></tr>`}</table>
    <div class="mute">코드 리뷰와 코드 설명은 점수에 반영하지 않습니다. 이 화면은 관리자만 봅니다.</div></div></div>`;
  bindPosting();
}

const LBL = {"충족": "ok", "부분": "warn", "부족": "bad", "근거 없음": "bad"};
const shortId = id => String(id || "").split("-").pop();                                             // HRQ-AI-MED-R1 → R1
const reqTitle = q => String(q || "").split(" / ")[0];                                                // '제목 / 상세 설명' 중 제목
function reqChecklist(labels, full) {                                                                       // 1차 서류 결정 표: 필수 요건별 판정과, 빠진 요건이 무엇인지(이유 포함)
  const req = (labels || []).filter(l => l.kind === "required");
  if (!req.length) return "";
  const n = k => req.filter(l => l.label === k).length, miss = req.filter(l => l.label === "부족" || l.label === "근거 없음"), part = req.filter(l => l.label === "부분");
  const chips = req.map(l => `<span class="pill ${LBL[l.label] || ""}" title="${esc(reqTitle(l.requirement))} — ${esc(l.reason || "")}">${esc(shortId(l.requirement_id))} ${esc(l.label)}</span>`).join(" ");
  const line = l => `<li><b>${esc(shortId(l.requirement_id))} ${esc(reqTitle(l.requirement))}</b> <span class="mute">— ${esc(l.label)}: ${esc(l.reason || "")}</span></li>`;
  return `<div style="margin-top:6px"><div class="mute">필수 요건 ${req.length}개 중 충족 ${n("충족")} · 부분 ${n("부분")} · 부족 ${n("부족")} · 근거 없음 ${n("근거 없음")}</div><div style="margin:4px 0;line-height:2">${chips}</div>
    ${full && miss.length ? `<div style="font-size:13px"><b style="color:var(--bad)">빠진 필수 요건</b><ul style="margin:2px 0 0;padding-left:18px">${miss.map(line).join("")}</ul></div>` : ""}
    ${full && part.length ? `<div style="font-size:13px"><b style="color:var(--warn)">일부만 확인된 요건</b><ul style="margin:2px 0 0;padding-left:18px">${part.map(line).join("")}</ul></div>` : ""}</div>`;
}
function aiConclusion(label, reason) {                                // 표에는 AI 결론 라벨과 이유 2줄만. 부족한 점 등 자세한 것은 '상세'에서 본다
  return `<b>${esc(label || "AI 의견 없음")}</b>${reason ? `<div class="mute cut2" style="cursor:pointer" title="눌러서 전체 보기">${esc(reason)}</div>` : ""}`;
}
const bindCut = () => $app.querySelectorAll(".cut,.cut2").forEach(e => e.onclick = () => e.classList.toggle("open"));
const lstOf = x => Array.isArray(x) ? x : (x ? [x] : []);
const SRC = {coding: "코딩", resume: "이력서", interview: "면접", turn: "면접"};
function itemText(x) {                                      // 잘한 점·부족한 점 한 줄: 글이면 그대로, {text, refs}면 글 + 근거 표시
  if (typeof x === "string") return esc(x);
  if (x && typeof x === "object" && x.text) { const refs = lstOf(x.refs).map(r => r && r.id != null ? `${esc(SRC[r.src] || r.src || "")} ${esc(r.id)}번` : "").filter(Boolean);
    return esc(x.text) + (refs.length ? ` <span class="mute">(근거: ${refs.join(", ")})</span>` : ""); }
  return esc(JSON.stringify(x));
}
function flagText(f) {                                      // 보고서 표시(flags): 배열 · {flags: [...], excluded_tail: [...]} · 글 어느 모양이든 글로
  if (!f) return "-";
  if (typeof f === "string") return esc(f);
  if (Array.isArray(f)) return esc(f.join(", ")) || "-";
  const a = lstOf(f.flags).join(", "), t = lstOf(f.excluded_tail).length;
  return esc([a, t ? `제외된 꼬리 질문 ${t}건` : ""].filter(Boolean).join(" · ")) || "-";
}
function reportHtml(id, r0) {                                // 최종 결정 화면의 '보고서': 읽기 쉬운 요약(점수 합산 없음). 문항별 상세는 'AI 면접 결과'에 있다
  if (!r0 || !r0.report_id) return `<div class="card"><h3>${who(id)} · 보고서</h3><p class="mute">종합 보고서가 아직 없습니다.</p></div>`;
  const li = a => lstOf(a).map(x => `<li>${itemText(x)}</li>`).join("") || "<li>-</li>";
  return `<div class="card"><h3>${who(id)} · 종합 보고서</h3>
    <p><b>AI 결론(참고)</b> ${esc(r0.conclusion_display || "-")}</p><p class="mute">${esc(r0.conclusion_reason || "")}</p>
    <p><b>코딩 3번 환산</b> ${fmt(r0.coding_q3_score)} · <b>화상 기술</b> ${fmt(r0.tech_score)} <span class="mute">(따로 표시, 종합 점수 없음)</span></p>
    <div class="row" style="align-items:flex-start"><div style="flex:1;min-width:240px"><b>잘한 점</b><ul>${li(r0.tech_strengths)}</ul></div><div style="flex:1;min-width:240px"><b>부족한 점</b><ul>${li(r0.tech_weaknesses)}</ul></div></div>
    <p class="mute">표시: ${flagText(r0.flags)} · 문항별 질문·답변은 'AI 면접 결과' 탭에서 확인합니다.</p></div>`;
}
// ───────────────── ADM-033 AI 면접 결과·종합 보고서 (읽기 전용, 상태를 바꾸는 버튼 없음) ─────────────────
async function aiPage() {
  const bar = await postingBar(); const code = posting();
  const rows = code ? await api(`/api/ai-reviews?posting_code=${encodeURIComponent(code)}`) : [];
  $app.innerHTML = `<div class="wrap"><div class="titlebar"><h2>AI 면접 결과</h2>${bar.html}</div>${statCards([["면접 완료", rows.length + "명"], ["화상 기술 점수 평균", avg(rows.map(r => r.tech_score))],
    ["AI 결론 · 추천·비추천·기타", `${rows.filter(r => r.recommendation === "recommend").length} · ${rows.filter(r => r.recommendation === "not_recommend").length} · ${rows.filter(r => r.recommendation !== "recommend" && r.recommendation !== "not_recommend").length}`], ["확정 아님(평가 실패 문항)", rows.filter(r => r.provisional).length + "명"]])}<div id="out"></div><div class="card"><table><tr><th>지원</th><th>상태</th><th>화상 기술 점수</th><th>AI 결론(참고)</th><th>보고서</th><th></th></tr>
    ${rows.map(r => `<tr><td class="nw">${who(r.application_id)}</td><td class="nw">${pill(STATUS[r.status] || r.status)}</td><td class="nw">${r.tech_score == null ? "-" : Number(r.tech_score).toFixed(1)}${r.provisional ? " " + pill("확정 아님", "warn") : ""}${r.system_failure ? " " + pill("시스템 장애로 중단", "warn") : ""}${r.text_mode_real ? " " + pill("글로 답함(마이크 불량)", "warn") : r.text_mode ? " " + pill("글로 입력(시험 모드)") : ""}${r.high_edit ? " " + pill("수정률 높음", "warn") : ""}</td>
      <td style="min-width:320px;max-width:560px">${r.report_id ? aiConclusion(r.conclusion_display, r.conclusion_reason) : '<span class="mute">보고서 전</span>'}</td><td class="nw">${esc(r.report_status || "-")}</td>
      <td><button data-a="view" data-id="${r.application_id}">상세</button>${r.status === "interview" ? ` <button data-a="eval" data-id="${r.application_id}">종합 평가 실행</button>` : ""}</td></tr>`).join("") || `<tr><td colspan="6" class="mute">면접을 마친 지원자가 없습니다.</td></tr>`}</table>
    <div class="mute">종합 점수는 없습니다. 평가하지 못한 문항이 있으면 '확정 아님'으로 표시되고 S3가 보류합니다. 표정 수치는 점수·AI 결론·순위에 넣지 않고 참고로만 표시합니다.</div></div><div id="detail"></div></div>`;
  bindPosting(); bindCut(); markBusy();
  $app.querySelectorAll("button[data-a]").forEach(b => b.onclick = async () => {
    const id = b.dataset.id; b.disabled = true;
    try {
      if (b.dataset.a === "eval") { await longJob("eval", id, "종합 평가 중입니다…", () => api(`/api/evaluate/${id}`, {method: "POST"}), r => `${who(id)} 보고서 ${esc(r.report_status)}`); return; }
      const [turns, rep, aff] = await Promise.all([api(`/api/ai-reviews/${id}/turns`), api(`/api/report/${id}`), api(`/api/ai-reviews/${id}/affect`)]);
      const TRAIT = {confidence: "자신감", stability: "안정감", tension: "긴장", openness: "개방성", passion: "열정"};
      const AFFST = {no_consent: "동의하지 않아 분석하지 않았습니다", disabled: "표정 분석 기능이 꺼져 있었습니다", failed: "분석하지 못했습니다", none: "분석 기록이 없습니다"};
      const radar = ts => {                                   // 방사형 그래프(0~100). 표시만 하며 점수·순위에 쓰지 않는다
        const n = ts.length, cx = 120, cy = 110, R = 80, pt = (i, f) => [cx + R * f * Math.sin(2 * Math.PI * i / n), cy - R * f * Math.cos(2 * Math.PI * i / n)];
        const ring = f => `<polygon points="${ts.map((_, i) => pt(i, f).join(",")).join(" ")}" fill="none" stroke="var(--line)"/>`;
        const poly = ts.map((x, i) => pt(i, Math.max(0, Math.min(100, Number(x.value))) / 100).join(",")).join(" ");
        return `<svg viewBox="0 0 240 220" width="260" role="img" aria-label="표정 참고 수치 방사형 그래프">${[0.25, 0.5, 0.75, 1].map(ring).join("")}${ts.map((_, i) => `<line x1="${cx}" y1="${cy}" x2="${pt(i, 1)[0]}" y2="${pt(i, 1)[1]}" stroke="var(--line)"/>`).join("")}
          <polygon points="${poly}" fill="var(--accent-soft)" stroke="var(--accent)" stroke-width="2"/>${ts.map((x, i) => { const [px, py] = pt(i, 1.18); return `<text x="${px}" y="${py}" font-size="11" text-anchor="middle" fill="currentColor">${esc(TRAIT[x.trait] || x.trait)} ${Number(x.value).toFixed(0)}</text>`; }).join("")}</svg>`;
      };
      const affHtml = `<h4>표정 참고 수치</h4>${aff.status === "done" ? `${radar(aff.traits)}<table><tr>${aff.traits.map(x => `<th>${esc(TRAIT[x.trait] || x.trait)}</th>`).join("")}</tr><tr>${aff.traits.map(x => `<td>${Number(x.value).toFixed(0)}</td>`).join("")}</tr></table>`
        : `<div class="mute">${esc(AFFST[aff.status] || aff.status)}</div>`}<div class="mute">영상의 얼굴 표정을 숫자로 바꾼 참고 수치입니다(0~100). 점수·AI 결론·순위에 반영되지 않으며 사람의 상태나 의도를 뜻하지 않습니다. 영상은 저장되지 않습니다.</div>`;
      const r0 = rep[0] || {};
      const lst = x => Array.isArray(x) ? x : (x ? [x] : []);
      document.getElementById("detail").innerHTML = `<div class="card" style="margin-top:14px"><h3>${who(id)} · 면접 리포트</h3>
        ${r0.report_id ? `<p><b>AI 결론(참고)</b> ${esc(r0.conclusion_display || "-")} <span class="mute">${esc(r0.conclusion_reason || "")}</span></p>
        <p><b>잘한 점</b></p><ul>${lst(r0.tech_strengths).map(x => `<li>${itemText(x)}</li>`).join("") || "<li>-</li>"}</ul>
        <p><b>부족한 점</b></p><ul>${lst(r0.tech_weaknesses).map(x => `<li>${itemText(x)}</li>`).join("") || "<li>-</li>"}</ul>
        <p class="mute">코딩 3번 환산 ${fmt(r0.coding_q3_score)} · 화상 기술 ${fmt(r0.tech_score)} (따로 표시, 종합 점수 없음) · 표시: ${flagText(r0.flags)}</p>` : `<p class="mute">종합 보고서가 아직 없습니다(‘종합 평가 실행’).</p>`}
        ${affHtml}<h4>문항별 질문·답변</h4><table><tr><th>번호</th><th>종류·흐름</th><th>질문</th><th>답변(확정한 글 — 평가에 쓰인 글)</th><th>점수</th><th>출처·기록</th><th>상태</th></tr>
        ${turns.map(t => `<tr><td>${t.item}</td><td>${esc(t.kind)}${t.supp_of ? `<div class="mute">꼬리 질문(${esc(t.supp_of)}번에서 이어짐)</div>` : ""}${t.retry_of ? `<div class="mute">재질문(${esc(t.retry_of)}번 다시)${t.retry_reason ? " · " + esc(t.retry_reason) : ""}</div>` : ""}</td><td>${esc(t.question)}</td><td>${esc(t.answer || "")}</td>
          <td>${t.score_q == null ? '<span class="mute">-</span>' : `${Number(t.score_q).toFixed(0)}<div class="mute">난이도 반영 ${Number(t.score_qv).toFixed(1)}</div>`}</td>
          <td>${t.answer_source === "text" ? (t.text_mode_real ? pill("글로 답함(마이크 불량)", "warn") : pill("글로 입력(시험 모드)")) + `<div class="mute">입력 시간 ${t.answer_input_ms == null ? "-" : Math.round(t.answer_input_ms / 1000) + "초"}</div>`
            : t.answer_raw == null ? '<span class="mute">-</span>' : `${t.high_edit ? pill("수정률 높음", "warn") + " " : ""}<span class="mute">수정률 ${Math.round(Number(t.answer_edit_ratio) * 100)}%</span>${Number(t.answer_edit_ratio) > 0 ? `<details><summary class="mute">인식 원본</summary><div class="mute">${esc(t.answer_raw)}</div></details>` : ""}`}</td>
          <td>${esc(t.answer_status || "")}</td></tr>`).join("")}</table>
        <div class="mute">1·2번 문항은 점수가 없습니다. 점수는 문항별 평가값이며 종합 점수는 없습니다. 인식 원본·수정률·'글로 답함' 표시는 확인용이며 점수·AI 결론·순위에 반영되지 않습니다.</div></div>`;
      b.disabled = false;
    } catch (e) { say("out", esc(e.message), "bad"); b.disabled = false; }
  });
}

// ───────────────── ADM-042 최종 합격 결정 ─────────────────
async function finalPage() {
  const bar = await postingBar(); const code = posting();
  const rank = code ? await api(`/api/postings/${encodeURIComponent(code)}/ranking`) : [];
  const apps = code ? await api(`/api/applicants?posting_code=${encodeURIComponent(code)}`) : [];
  const post = (bar.ps || []).find(p => p.posting_code === code) || {};
  const stage = r => r.status === "report_ready" ? "wait" : (r.status === "final_pass" || r.status === "final_fail" ? "done" : "before");   // 결정 대기 · 보고서 전(면접·평가 중) · 결정 완료
  const cnt = k => rank.filter(r => stage(r) === k).length;
  const FILTER = localStorage.getItem("adm_final_filter") || "all";
  const shown = rank.filter(r => FILTER === "all" || stage(r) === FILTER);
  const decOf = r => r.latest_decision || (r.status === "final_pass" ? "pass" : r.status === "final_fail" ? "reject" : "");
  const dcount = k => rank.filter(r => decOf(r) === k).length;
  const confirmBtn = () => `<button class="primary" data-act="confirm">결과 확정 (합격 <span class="n-pass">0</span> · 불합격 <span class="n-reject">0</span> · 보류 <span class="n-hold">0</span>)</button>`;
  const stats = `<div class="stats five"><div class="stat"><small>지원자</small><b>${apps.length}</b></div><div class="stat"><small>1차 합격</small><b>${apps.filter(a => a.first_decision === "pass").length}</b></div>
    <div class="stat"><small>보고서 준비</small><b>${rank.length}</b></div><div class="stat"><small>모집 인원</small><b>${post.headcount ?? "-"}</b></div>
    <div class="stat"><small>결정 (합격·불합격·보류)</small><b>${dcount("pass")} · ${dcount("reject")} · ${dcount("hold")}</b></div></div>`;
  const summary = `<div class="summary">${pill("전체 " + rank.length)}${pill("결정 대기 " + cnt("wait"), "warn")}${pill("보고서 전 " + cnt("before"))}${pill("결정 완료 " + cnt("done"), "ok")}<span style="flex:1"></span>
    <label class="mute">보기 <select id="flt" style="width:auto"><option value="all">전체</option><option value="wait">결정 대기만</option><option value="before">보고서 전만</option><option value="done">결정 완료만</option></select></label></div>`;
  const decCell = r => {
    if (stage(r) === "wait") return `<select class="dec" data-d="${r.application_id}" data-rep="${r.report_id}"><option value="">선택 안 함</option><option value="pass">합격</option><option value="reject">불합격</option><option value="hold">보류</option></select>
      <div style="margin-top:6px"><input type="text" data-r="${r.application_id}" placeholder="사유 (비우면 공통 사유)" style="width:190px"></div>`;
    if (stage(r) === "before") return `<select class="dec" disabled title="면접 보고서가 완료된 뒤 선택할 수 있습니다"><option>보고서 완료 후 선택</option></select>`;
    const d = decOf(r) || "reject";
    return pill(DEC[d] || d, d === "pass" ? "ok" : d === "reject" ? "bad" : "warn") + `<div class="mute">${esc(r.decided_by || "")}</div>`;
  };
  const codingCell = r => r.coding_q3_score == null ? "-" : `${Number(r.coding_q3_score).toFixed(1)} <span class="mute">${esc(r.coding_q3_grade || "")}</span>`;       // 종합 결과에는 L 등급만(골드·실버 이름은 쓰지 않는다)
  const techCell = r => r.tech_score == null ? "-" : `<span ${POLICY.gate_tech != null && Number(r.tech_score) < Number(POLICY.gate_tech) ? 'style="color:var(--bad);font-weight:700" title="화상 기술 추천 기준 미만"' : ""}>${Number(r.tech_score).toFixed(1)}</span>`;
  const FLIGHT = {screen_passed: "코딩 테스트 전", coding_waiting: "코딩 테스트 전", scheduled: "코딩 테스트 전", invite_sent: "코딩 테스트 전", coding: "코딩 중", interview: "화상 면접"};
  const inFlight = apps.filter(a => FLIGHT[a.status] && !rank.some(r => r.application_id === a.application_id));
  const flightHtml = inFlight.length ? `<div class="card" style="margin-top:14px"><b>2차 진행 중 (${inFlight.length}명)</b> · 점수가 확정되면 위 순위에 들어갑니다<div style="margin-top:6px;line-height:2">${inFlight.map(a => `<a href="#/resume/${a.application_id}">${esc(nm(a.application_id) || "#" + a.application_id)}</a> <span class="mute">${FLIGHT[a.status]}</span>`).join(" · ")}</div></div>` : "";
  $app.innerHTML = `<div class="wrap"><div class="titlebar"><h2>최종 합격 결정</h2>${bar.html}<span style="flex:1"></span>${confirmBtn()}</div>${stats}<div id="out"></div>
    <div class="mute" style="font-size:13px;line-height:1.7;margin:10px 0">종합 점수와 과락은 없습니다. 코딩 3번 환산 점수와 화상 기술 점수를 따로 봅니다. AI 순위는 추천 지원자만 LLM 비교로 매기고, 상위 ${POLICY.preliminary_top ?? 5}명이 예비 합격자입니다.<br>결정은 담당관이 합니다. 예비 밖도 누구든 고를 수 있고, 결정은 합격·불합격·보류입니다(${holdNote().replace("보류를 고르면 ", "보류는 ").replace("안에 결정하지 않을 경우 자동 불합격으로 처리됩니다.", "뒤 자동 불합격입니다.")}) 목록 위·아래의 '결과 확정'으로 확정합니다. 공고가 닫히고 응시 중인 사람이 없으며 순위가 확정된 뒤에만 열립니다.
      <button data-act="rank" style="margin-left:8px">순위 처리 · 최종 결정 열기</button></div>${summary}
    <div class="card"><table><tr><th class="nw">순위</th><th class="nw">지원자</th><th class="nw">면접 (화상 기술)</th><th class="nw">코딩 (3번 환산 · 등급)</th><th>AI 결론(참고)</th><th class="nw">추천 기준</th><th class="nw">결정 · 사유</th><th class="nw">결과 보기</th></tr>
    ${shown.map(r => `<tr><td class="nw" title="순위 방식: ${esc(r.rank_source || "-")}">${fmt(r.rank_in_posting)}</td><td class="nw">${who(r.application_id)}<div>${r.preliminary ? pill("예비 " + (r.preliminary_order ?? ""), "ok") + " " : ""}${pill(STATUS[r.status] || r.status)}</div></td>
      <td class="nw">${techCell(r)}</td><td class="nw">${codingCell(r)}</td><td style="min-width:260px;max-width:460px">${aiConclusion(CONCL[r.conclusion] || r.conclusion_display, r.conclusion_reason)}</td>
      <td class="nw">${r.gate_pass ? pill("충족", "ok") : pill("미충족", "warn")}</td><td class="nw">${decCell(r)}</td>
      <td class="nw"><button data-a="report" data-id="${r.application_id}">상세</button> <a href="#/resume/${r.application_id}">이력서</a></td></tr>`).join("") || `<tr><td colspan="8" class="mute">${rank.length ? "이 보기에 해당하는 지원자가 없습니다." : "평가 목록이 없습니다."}</td></tr>`}</table>
    <div class="mute" style="margin-top:6px">종합 점수·과락 열은 없습니다. 결정 당시 순위와 예비 명단 사본은 시스템이 저장합니다.</div></div>${flightHtml}
    <div class="row sticky-bar"><input type="text" id="creason" placeholder="공통 사유 — 행별 사유가 비어 있는 결정에 쓰입니다 (사유는 필수)" style="flex:1;min-width:260px">${confirmBtn()}</div><div id="result"></div><div id="detail"></div></div>`;
  document.getElementById("flt").value = FILTER;
  document.getElementById("flt").onchange = e => { localStorage.setItem("adm_final_filter", e.target.value); finalPage(); };
  bindCut();
  bindPosting();
  const drafts = reasonDrafts("final", code);
  const picks = () => [...$app.querySelectorAll("select[data-d]")].filter(s => s.value).map(s => ({id: +s.dataset.d, rep: +s.dataset.rep, decision: s.value,
    reason: ($app.querySelector(`input[data-r="${s.dataset.d}"]`)?.value || "").trim() || (document.getElementById("creason")?.value || "").trim()}));
  const refresh = () => { const p = picks(); ["pass", "reject", "hold"].forEach(k => $app.querySelectorAll(".n-" + k).forEach(e => e.textContent = p.filter(x => x.decision === k).length)); };
  $app.querySelectorAll("select[data-d]").forEach(s => s.onchange = refresh); refresh();      // 저장돼 있던 선택이 채워졌으면 합격·불합격·보류 개수도 맞춘다
  $app.querySelectorAll("button[data-act=confirm]").forEach(b => b.onclick = async () => {
    const p = picks(); if (!p.length) return say("out", "선택한 지원자가 없습니다.", "bad");
    if (missingReasons(p)) return;
    if (!confirm(`최종 결정을 확정합니다: ${confirmText(p)}\n${p.some(x => x.decision === "hold") ? holdNote() + "\n" : ""}확정하면 되돌릴 수 없습니다.`)) return;
    $app.querySelectorAll("button").forEach(x => x.disabled = true);
    const res = await bulkDecide(p, x => api(`/api/postings/${encodeURIComponent(code)}/decision`, {method: "POST", body: {decision: x.decision, reason: x.reason, report_id: x.rep}}));
    drafts.done(res.ok.map(x => x.id), !res.bad.length);
    await sleep(300); await finalPage();
    showResult(res);
    new Set(res.bad.map(x => x.id)).forEach(id => { const s = $app.querySelector(`select[data-d="${id}"]`); const f = p.find(x => x.id === id); if (s && f) s.value = f.decision; });
    refresh();
  });
  $app.querySelectorAll("button[data-act=rank]").forEach(b => b.onclick = async () => {
    b.disabled = true; say("out", "순위를 처리하는 중입니다…");
    try { const r = await api(`/api/postings/${encodeURIComponent(code)}/rank`, {method: "POST"}); say("out", r.waiting ? "순위 확정. 최종 결정을 선택하세요." : "아직 마감·응시 중 지원자가 있어 최종 결정을 열 수 없습니다.", r.waiting ? "ok" : ""); }
    catch (e) { say("out", esc(e.message), "bad"); }
    b.disabled = false;
  });
  $app.querySelectorAll("button[data-a=report]").forEach(b => b.onclick = async () => {
    const rep = await api(`/api/report/${b.dataset.id}`);
    document.getElementById("detail").innerHTML = reportHtml(b.dataset.id, rep[0]);
  });
}

// ───────────────── ADM-025 AI 화상면접 설정 (읽기 전용) ─────────────────
const IQ_KIND = {device: "장치 문제", system: "시스템 오류", other: "기타"};
async function inquiriesPage() {
  const all = /[?&]all=1/.test(location.hash);
  const rows = await api(`/api/inquiries?open_only=${all ? "false" : "true"}`);
  $app.innerHTML = `<div class="wrap"><div class="titlebar"><h2>문의</h2></div>${statCards([["표시 중 문의", rows.length], ["처리 전", rows.filter(q => !q.answered_at).length],
    ["장치 · 시스템 · 기타", ["device", "system", "other"].map(k => rows.filter(q => q.kind === k).length).join(" · ")], ["보기", all ? "처리 완료 포함" : "처리 전만"]])}<p class="mute" style="margin-top:10px">지원자 문의입니다. 문의는 상태·점수에 영향이 없고, 연락은 회사가 직접 합니다. '처리 완료'는 처리했다는 표시일 뿐입니다.
    <a href="#/inquiries${all ? "" : "?all=1"}">${all ? "처리 전만 보기" : "처리 완료 포함 보기"}</a></p><div id="out"></div>
    ${rows.length ? `<table><tr><th>접수</th><th>지원 건</th><th>종류</th><th>내용</th><th>지원자</th><th>처리</th></tr>${rows.map(q => `<tr>
      <td>${esc(dt(q.created_at))}</td><td>${q.application_id ? who(q.application_id) : "-"}<div class="mute">${esc(q.posting_code)} · ${esc(STATUS[q.status] || q.status)}</div></td><td>${esc(IQ_KIND[q.kind] || q.kind)}</td>
      <td style="white-space:pre-wrap;max-width:360px">${esc(q.body)}</td><td>${esc(q.name || "")}<div class="mute">${esc(q.email || "")} ${esc(q.phone || "")}</div></td>
      <td>${q.answered_at ? `${pill("처리 완료", "ok")}<div class="mute">${esc(q.answered_by)} · ${esc(dt(q.answered_at))}</div>` : `<button data-q="${q.inquiry_id}">처리 완료</button>`}</td></tr>`).join("")}</table>` : '<p class="mute">문의가 없습니다.</p>'}</div>`;
  $app.querySelectorAll("button[data-q]").forEach(b => b.onclick = async () => {
    try { await api(`/api/inquiries/${b.dataset.q}/answered`, {method: "POST"}); inquiriesPage(); } catch (e) { say("out", esc(e.message), "bad"); }
  });
}
const NOTICE_KIND = {reject: "불합격 안내", hold: "보류(심사 중) 안내", no_show: "불참 안내"}, NOTICE_STAGE = {screening: "1차", final: "최종", coding: "응시"};
const MAIL_STATUS = {sent: ["발송됨", "ok"], outbox: ["발신함에만 저장(실제 발송 아님)", "warn"], failed: ["실패", "bad"]};
async function noticesPage() {
  const [due, log] = await Promise.all([api("/api/notices/due"), api("/api/mail-log")]);
  $app.innerHTML = `<div class="wrap"><div class="titlebar"><h2>안내 메일</h2></div>${statCards([["안내 대상", due.length + "건"], ["기한 지남", due.filter(d => d.overdue).length + "건"],
    ["발송 기록 · 발송됨·발신함만·실패", `${log.length} · ${["sent", "outbox", "failed"].map(k => log.filter(m => m.status === k).length).join("·")}`], ["보낸 방식", log.some(m => m.backend === "smtp") ? "실제 발송(SMTP)" : (log.length ? "발신함 저장" : "-")]])}<p class="mute" style="margin-top:10px">불합격·보류·불참 안내 대상입니다. 응시 안내 메일은 지원자 현황에서 응시 안내를 보낼 때 함께 나갑니다. 메일에는 점수·AI 의견을 넣지 않습니다.
    메일 설정이 없으면 발신함 폴더에만 저장되고 실제로 나가지 않으며, 이 경우 안내 기록은 쌓이지 않습니다.</p><div id="out"></div>
    <div class="card"><h3>안내 대상 (${due.length}건)</h3>${due.length ? `<table><tr><th>지원 건</th><th>종류</th><th>단계</th><th>안내 기한</th><th></th></tr>${due.map(d => `<tr><td>${who(d.application_id)}</td><td>${esc(NOTICE_KIND[d.kind] || d.kind)}</td><td>${esc(NOTICE_STAGE[d.stage] || d.stage)}</td>
      <td>${esc(dt(d.due_at))} ${d.overdue ? pill("기한 지남", "warn") : ""}</td><td><button data-n="${d.application_id}">메일 보내기</button></td></tr>`).join("")}</table>` : '<p class="mute">안내할 지원 건이 없습니다.</p>'}</div>
    <div class="card" style="margin-top:14px"><h3>메일 발송 기록</h3>${log.length ? `<table><tr><th>시각</th><th>지원 건</th><th>종류</th><th>결과</th><th>받는 주소</th><th>보낸 사람</th></tr>${log.map(m => `<tr><td>${esc(dt(m.created_at))}</td><td>${m.application_id ? who(m.application_id) : "-"}</td>
      <td>${esc(m.kind === "invite" ? "응시 안내" : NOTICE_KIND[m.kind] || m.kind)}</td><td>${pill(...(MAIL_STATUS[m.status] || [m.status, ""]))}${m.error ? ` <span class="mute">${esc(m.error)}</span>` : ""}</td><td class="mute">${esc(m.to_masked)}</td><td class="mute">${esc(m.sent_by)}</td></tr>`).join("")}</table>` : '<p class="mute">아직 발송 기록이 없습니다.</p>'}</div></div>`;
  $app.querySelectorAll("button[data-n]").forEach(b => b.onclick = async () => {
    b.disabled = true;
    try {
      const r = await api(`/api/notices/${b.dataset.n}/send`, {method: "POST"});
      say("out", r.recorded ? "메일을 보냈고 안내 기록을 남겼습니다." : r.status === "outbox" ? "발신함에만 저장했습니다(실제 발송 아님, 안내 기록 안 남김)." : `메일을 보내지 못했습니다(${esc(r.error)}). 나중에 다시 보내세요.`, r.recorded ? "ok" : "bad");
      await sleep(900); noticesPage();
    } catch (e) { say("out", esc(e.message), "bad"); b.disabled = false; }
  });
}
// ───────────────── ADM-030 이력서 원본 ─────────────────
const SEC_KO = {educations: "학력", awards: "수상경력", careers: "경력", certs: "자격증", trainings: "교육·활동", skills: "보유기술", projects: "프로젝트", essays: "자기소개서"};
const cell = v => v === null || v === undefined || v === "" ? '<span class="mute">-</span>' : typeof v === "object" ? esc(JSON.stringify(v)) : esc(v);
const objTable = arr => {
  const long = arr.some(o => Object.values(o || {}).some(v => typeof v === "string" && v.length > 60));                          // 긴 글이 든 항목(프로젝트·경력 상세)은 항목별 세로 표로
  if (long) return arr.map((o, i) => `<table style="margin-bottom:10px">${Object.entries(o || {}).map(([k, v]) => `<tr><th style="width:150px">${esc(k)}</th><td style="white-space:pre-wrap">${cell(v)}</td></tr>`).join("")}</table>`).join("");
  const keys = [...new Set(arr.flatMap(o => Object.keys(o || {})))]; return `<div style="overflow-x:auto"><table><tr>${keys.map(k => `<th>${esc(k)}</th>`).join("")}</tr>${arr.map(o => `<tr>${keys.map(k => `<td style="white-space:pre-wrap">${cell(o[k])}</td>`).join("")}</tr>`).join("")}</table></div>`; };
async function resumePage() {
  const id = location.hash.replace(/^#/, "").split("?")[0].split("/")[2];
  const r = await api(`/api/applicants/${id}/resume`);
  const a = r.application, pi = r.pii;
  $app.innerHTML = `<div class="wrap"><p><a href="#/applicants">← 지원자 현황</a></p><h2>이력서 원본 · ${who(a.application_id)}</h2>
    <div class="msg warn">인적사항(이름·성별·나이·연락처·주소)은 담당자만 볼 수 있습니다. AI에는 이름·학교·연락처·주소·성별·나이를 가려서 보내며, 성별·나이는 평가·순위에 쓰지 않습니다.</div>
    <div class="card"><h3>인적사항</h3><table>${[["이름", pi.name], ["성별", GENDER[pi.gender] || pi.gender], ["생년월일", pi.birth_date], ["휴대전화", pi.phone], ["이메일", pi.email], ["주소", pi.address], ["Github", pi.github_url]].map(([k, v]) => `<tr><th style="width:140px">${k}</th><td>${cell(v)}</td></tr>`).join("")}</table>
      <p class="mute">공고 ${esc(a.posting_code)} · 상태 ${esc(STATUS[a.status] || a.status)} · 파일 ${esc(a.file_name || "-")} · ${a.headline ? "한 줄 소개: " + esc(a.headline) : ""}</p>
      ${(r.warnings || []).length ? `<div class="msg warn"><b>기재 없음·확인 필요:</b> ${r.warnings.map(w => esc(String(w).replace("SECTION_EMPTY:", "기재 없음: "))).join(" · ")}</div>` : ""}</div>
    ${Object.entries(r.sections).map(([k, v]) => `<div class="card" style="margin-top:12px"><h3>${esc(SEC_KO[k] || k)}</h3>${k === "essays" ? (Object.entries(v || {}).map(([q, t]) => `<p><b>${esc(q)}</b><br><span style="white-space:pre-wrap">${cell(t)}</span></p>`).join("") || '<p class="mute">기재 없음</p>')
      : (Array.isArray(v) && v.length ? objTable(v) : '<p class="mute">기재 없음</p>')}</div>`).join("")}</div>`;
}

// ───────────────── ADM-034 코딩 결과 상세 ─────────────────
// 위에서부터: 요약(3번 환산 점수) → 3번(우선) → 1번 → 2번 → 리뷰 요약·검색·검색 질의·HyDE·출제. 코드 리뷰·코드 설명은 점수·등급에 반영하지 않는다(관리자만 본다).
const CD_GROUPS = ["최소·경계", "작음", "중간", "큼", "최대"], CD_VERDICT = {A: "맞음", W: "오답", T: "시간 초과", R: "런타임 오류", C: "컴파일 오류"};
const CD_RUBRIC = [["readability", "가독성"], ["complexity", "복잡도"], ["edge", "경계 처리"], ["idiom", "언어 관용법"]];
const cdNum = v => v == null ? null : Number(v);
const cdMs = v => v == null ? "-" : esc(String(v));
function cdProblem(it, r) {
  const part = cdNum(it.slot === 1 ? r.q1_partial : it.slot === 2 ? r.q2_partial : r.q3_partial), L = it.last;
  const verdicts = L && L.verdicts ? String(L.verdicts) : "", cnt = {};
  [...verdicts].forEach(ch => { cnt[ch] = (cnt[ch] || 0) + 1; });
  const lang = L ? (L.language === "java" ? "Java 17" : "Python 3") : "";
  const rv = it.review, op = (rv && rv.rubric_opinions) || {}, q = (rv && rv.quality_eval) || {}, pt = it.parts || {};
  const open = it.slot === 3 ? " open" : "";
  return `<div class="card cd-prob"><h3>${it.slot}번 · ${esc(it.title || it.problem_id)}</h3>
    <div><span class="cd-chip">${esc(it.grade)}</span><span class="cd-chip n">${esc(it.type)}</span>${L ? `<span class="cd-chip n">${esc(lang)}</span>` : ""}<span class="cd-chip n">제출 ${it.submissions}회</span>
      <span class="cd-chip ${it.origin === "ai_live" ? "" : "n"}">${it.origin === "ai_live" ? "3번 즉석 출제" : "문제 풀"}</span>${!it.submissions ? pill("미제출 (0점)", "warn") : ""}</div>
    <div style="margin-top:8px"><span class="cd-sc">${L ? `${fmt(L.pass)} / ${fmt(L.total)}` : "0 / 0"}</span> <span class="mute">부분 점수 ${part == null ? "-" : esc(part.toFixed(0))} / 100</span></div>
    ${L && (L.groups || []).length ? `<div class="cd-groups">${L.groups.map((g, i) => `<div class="cd-g ${g.p < g.n ? "bad" : ""}"><div class="t">그룹 ${i + 1} · ${esc(CD_GROUPS[i] || "")}</div><div class="v">${esc(g.p)}/${esc(g.n)}</div><div class="bar"><i style="width:${g.n ? Math.round(100 * g.p / g.n) : 0}%"></i></div></div>`).join("")}</div>` : ""}
    ${verdicts ? `<div class="cd-dots">${[...verdicts].map(ch => `<i class="vd ${ch === "A" ? "" : "bad"}" title="${esc(CD_VERDICT[ch] || ch)}"></i>`).join("")}</div>
      <div class="cd-leg">${Object.entries(cnt).map(([k, n]) => `${esc(CD_VERDICT[k] || k)} ${n}`).join(" · ")}</div>` : ""}
    ${L ? `<details><summary>지원자 코드</summary><pre class="cd-code">${esc(L.code)}</pre></details>
      <details${open}><summary>지원자 코드 설명 ${L.note_suspect ? pill("평가 지시 의심 문장 있음", "bad") : ""}</summary><pre class="cd-code">${esc(L.note || "(없음)")}</pre></details>` : ""}
    ${rv ? `<details${open}><summary>코드 리뷰 의견 (점수 없음) ${rv.q3_status && rv.q3_status !== "done" ? pill(rv.q3_status, "warn") : ""}</summary><div class="cd-rv">
        ${CD_RUBRIC.filter(([k]) => op[k]).map(([k, n]) => `<b>${n}</b><span>${esc(op[k])}</span>`).join("")}
        ${rv.explain_opinion ? `<b>설명과 코드 일치</b><span>${esc(rv.explain_opinion)}</span>` : ""}
        ${q.level ? `<b>실력 수준</b><span><span class="cd-chip">${esc(q.level)}</span> ${esc(q.reason || "")} <span class="mute">(LLM, 잠정 척도)</span></span>` : ""}</div></details>`
      : (it.slot === 3 ? '<div class="mute" style="margin:8px 0">3번 리뷰는 응시가 끝난 뒤 만들어집니다.</div>' : "")}
    <details open><summary>문제 지문</summary><div style="white-space:pre-wrap">${esc(it.statement || "")}</div>
      ${pt.input ? `<h4>입력</h4><div style="white-space:pre-wrap">${esc(pt.input)}</div>` : ""}${pt.output ? `<h4>출력</h4><div style="white-space:pre-wrap">${esc(pt.output)}</div>` : ""}
      ${(pt.constraints || []).length ? `<h4>제약</h4><ul>${pt.constraints.map(c => `<li>${esc(c)}</li>`).join("")}</ul>` : ""}
      ${(pt.samples || []).length ? `<h4>예제</h4>${pt.samples.map((s, i) => `<div class="cd-ex"><div><div class="t">예제 입력 ${i + 1}</div><pre class="cd-code">${esc(s.input)}</pre></div><div><div class="t">예제 출력 ${i + 1}</div><pre class="cd-code">${esc(s.output)}</pre></div></div>`).join("")}` : ""}</details>
    <details><summary>정답 코드 보기</summary><p><select class="cd-lang"><option value="py">Python</option><option value="java">Java</option></select> <span class="mute">${it.origin === "ai_live" ? "AI 출제 문제" : "문제 풀"} (유형: ${esc(it.type)})</span></p>
      <pre class="cd-code cd-ans" data-py="${esc(it.answer_python || "")}" data-java="${esc(it.answer_java || "")}">${esc(it.answer_python || "")}</pre></details></div>`;
}
async function codingDetailPage(id) {
  const d = await api(`/api/coding/${id}`), r = d.result;
  const q1 = cdNum(r.q1_partial), q2 = cdNum(r.q2_partial), avg12 = q1 == null || q2 == null ? null : (q1 + q2) / 2;
  const q3p = cdNum(r.q3_partial), q3s = cdNum(r.q3_scaled), start = q3p == null || q3s == null ? null : q3s - 0.4 * q3p;       // 3번 환산 = 그 등급의 시작값 + 40 × 통과율
  const T = r.s1_trace && !Array.isArray(r.s1_trace) ? r.s1_trace : {}, ws = r.weakness_summary && typeof r.weakness_summary === "object" ? r.weakness_summary : null;
  const byslot = n => d.items.filter(i => i.slot === n);
  const li = a => (a || []).length ? (a || []).map(x => `<div>${esc(x)}</div>`).join("") : '<span class="mute">없음</span>';
  const steps = Array.isArray(T.steps) ? T.steps : [], calls = Array.isArray(T.llm_calls) ? T.llm_calls : [];
  $app.innerHTML = `<div class="wrap"><p><a href="#/coding">← 코딩 결과</a></p><h2>코딩 결과 상세 · ${who(id)}</h2>
    <div class="card cd-head"><div class="cd-big"><div class="mute">3번 환산 점수</div><div class="n">${q3s == null ? "-" : esc(q3s.toFixed(q3s % 1 ? 1 : 0))}</div></div>
      <dl class="cd-meta">
        <dt>지원자</dt><dd>${who(id)} · ${esc((d.meta && d.meta.job_family) || "-")} 직무 · ${d.meta ? `<span class="cd-chip n">${esc(d.meta.ended_at ? "응시 완료" : "응시 중")}</span>` : ""}<span class="mute">${esc((d.meta && d.meta.posting_title) || "")}</span></dd>
        <dt>도달 등급</dt><dd><b>${esc(r.q3_grade || "-")}</b> ${(r.fallback_flags || []).includes("llm_verify_failed") ? '<span class="cd-chip w">대체 문제</span>' : '<span class="cd-chip">AI 출제</span>'} ${r.q3_base_grade && r.q3_base_grade !== r.q3_grade ? pill("상향 (기본 " + r.q3_base_grade + ")", "warn") : ""} · 면접 난이도 밴드 <b>${esc(r.interview_band || "-")}</b></dd>
        <dt>1·2번 부분 점수</dt><dd class="mono">${fmt(q1)} · ${fmt(q2)} → 평균 ${avg12 == null ? "-" : esc(avg12.toFixed(avg12 % 1 ? 1 : 0))}</dd>
        <dt>3번 부분 점수</dt><dd class="mono">${fmt(q3p)}${start == null ? "" : ` (시작 ${esc(start.toFixed(0))} + 40 × ${esc(q3p.toFixed(0))}%)`}</dd>
        <dt>코딩 추천 기준</dt><dd>${r.gate_min == null ? "-" : esc(Number(r.gate_min).toFixed(0))} → ${r.gate_met == null ? "-" : r.gate_met ? pill("충족", "ok") : pill("미충족", "warn")} <span class="mute">그 등급의 최소값 · DB(gate_coding_by_grade)</span></dd>
        ${r.upgrade_reason ? `<dt>상향 이유</dt><dd class="mute">${esc(JSON.stringify(r.upgrade_reason))}</dd>` : ""}</dl></div>
    <div class="mute" style="margin:6px 2px">3번 환산 점수와 화상 점수는 합치지 않습니다(종합 점수 없음). 코드 리뷰·리뷰 품질·코드 설명은 점수·등급에 반영하지 않고, 코드 설명은 화상 난이도 판정에만 참고됩니다.</div>
    ${byslot(3).map(it => cdProblem(it, r)).join("")}${byslot(1).map(it => cdProblem(it, r)).join("")}${byslot(2).map(it => cdProblem(it, r)).join("")}
    <div class="card cd-sec"><h3>리뷰 요약 <span class="mute" style="font-size:13px;font-weight:400">(3번 검색 질의 · 화상 면접 weakness_summary)</span></h3>${ws ? `<dl class="cd-dl">
        <dt>사용 알고리즘</dt><dd>${esc((ws.algorithms || []).join(", ")) || '<span class="mute">없음</span>'}</dd>
        <dt>실패 그룹</dt><dd>${esc(ws.failed_groups || "") || '<span class="mute">없음</span>'}</dd>
        <dt>약점 태그</dt><dd>${(ws.weakness_tags || []).length ? esc(ws.weakness_tags.join(", ")) : '<span class="mute">없음</span>'}</dd>
        <dt>잘한 점</dt><dd>${li(ws.strengths)}</dd></dl>` : '<div class="mute">없음</div>'}
      ${r.band_source ? `<p class="mute" style="margin-bottom:0">화상 난이도 판정 · 출처 ${esc(r.band_source)} · 100점 환산 ${fmt(r.band_score)} · 비교용 규칙 밴드 ${esc(r.rule_band || "-")} ${esc(r.band_reason || "")}</p>` : ""}</div>
    <div class="card cd-sec"><h3>검색 (S1.retrieve) <span class="mute" style="font-size:13px;font-weight:400">위 ${(T.top3 || []).length}개가 출제 근거입니다</span></h3>${(T.top3 || []).length ? `<table><tr><th>문서</th><th>종류</th><th>유형</th><th>벡터</th><th>BM25</th><th>RRF</th></tr>${T.top3.map(t => `<tr><td><b>${esc(t.id)}</b></td><td>${esc(t.kind)}</td><td>${esc((t.types || []).join(", "))}</td><td class="mono">${fmt(t.dense_rank)}</td><td class="mono">${fmt(t.bm25_rank)}</td><td class="mono">${fmt(t.rrf)}</td></tr>`).join("")}</table>` : '<div class="mute">검색 기록이 없습니다.</div>'}
      <p class="mute" style="margin-bottom:0">검색에 쓴 문서: ${esc((r.related_doc_ids || []).join(", ") || "-")}</p></div>
    <div class="card cd-sec"><details><summary>검색 질의</summary><div class="mute" style="margin:8px 0 4px">필요 알고리즘 (틀린 문제의 유형)</div><div>${(T.query && (T.query.need || []).length) ? esc(T.query.need.join(", ")) : "없음 (1·2번 모두 100점 또는 꺼짐)"}</div>
        <div class="mute" style="margin:8px 0 4px">벡터 (HyDE + 요약 + 필요 알고리즘)</div><pre class="cd-code">${esc((T.query && T.query.dense) || "")}</pre>
        <div class="mute" style="margin:8px 0 4px">BM25 (약점 태그 + 알고리즘 + 실패 패턴 + 필요 알고리즘)</div><pre class="cd-code">${esc((T.query && T.query.bm25) || "")}</pre></details>
      <details><summary>HyDE 가상 설명서 <span class="mute" style="font-weight:400">(검색에만 사용, 출제 프롬프트에 넣지 않음)</span></summary><pre class="cd-code">${esc(T.hyde || "")}</pre></details></div>
    <div class="card cd-sec"><h3>출제</h3><dl class="cd-dl"><dt>출처</dt><dd>${(r.fallback_flags || []).includes("llm_verify_failed") ? pill("대체 문제 — 회사 맥락 없는 문제", "warn") : `AI 출제 (${fmt(T.gen_attempts)}회 시도)`} ${r.critic_ran ? pill("critic 실행") : pill("critic 안 함")} <span class="mute">${esc(r.critic_reason || "")}</span></dd>
        <dt>유형</dt><dd>${esc(T.type_reason || "-")} ${r.no_doc_evidence ? pill("문서 근거 없음", "warn") : ""}</dd></dl>
      <h4 style="margin:12px 0 6px">LLM 호출 <span class="mute" style="font-weight:400">${fmt(r.s1_llm_calls)}회</span></h4>
      ${calls.length ? `<table><tr><th>단계</th><th>응답</th><th>모델</th><th>ms</th><th>실패 이력</th></tr>${calls.map(c => `<tr><td>${esc(c.step)}</td><td>${esc(c.provider)}</td><td>${esc(c.model)}</td><td class="mono">${cdMs(c.ms)}</td><td>${esc((c.errors || []).join(", "))}</td></tr>`).join("")}</table>` : '<div class="mute">기록 없음</div>'}
      ${steps.length ? `<details><summary>단계별 기록 (${steps.length})</summary><table><tr><th>단계</th><th>상태</th><th>내용</th></tr>${steps.map(s => `<tr><td>${esc(s.step)}</td><td>${esc(s.status)}</td><td>${esc(s.detail)}</td></tr>`).join("")}</table></details>` : ""}
      ${r.nli_check ? `<details><summary>지문↔문서 모순 검사</summary><pre class="cd-code">${esc(JSON.stringify(r.nli_check, null, 1))}</pre></details>` : ""}
      ${r.weakness_summary ? `<details><summary>화상 면접으로 넘기는 weakness_summary</summary><pre class="cd-code">${esc(JSON.stringify(r.weakness_summary, null, 1))}</pre></details>` : ""}</div></div>`;
  $app.querySelectorAll(".cd-lang").forEach(sel => sel.onchange = () => { const pre = sel.closest("details").querySelector(".cd-ans"); pre.textContent = pre.dataset[sel.value] || ""; });
}

// ───────────────── ADM-035 문제 은행·미리 풀기 ─────────────────
async function problemsPage() {
  const parts = location.hash.replace(/^#/, "").split("?")[0].split("/");
  if (parts[2]) return problemDetailPage(decodeURIComponent(parts[2]), +parts[3]);
  const rows = await api("/api/coding-problems");
  $app.innerHTML = `<div class="wrap"><div class="titlebar"><h2>문제 은행</h2></div>${statCards([["문제·판본", rows.length], ["승인", rows.filter(p => p.status === "approved").length], ["내림", rows.filter(p => p.retired_at).length], ["오답 코드 합계", rows.reduce((n, p) => n + (+p.wrong_codes || 0), 0)]])}<p class="mute" style="margin-top:10px">API가 만들고 자동 승인한 문제를 사후 확인합니다(승인 버튼 없음). 3번 즉석 출제 문제는 응시마다 새로 만들어져 여기 없고 '코딩 결과' 상세에서 봅니다.</p>
    <div class="card"><table><tr><th>문제·판본</th><th>문항</th><th>등급</th><th>유형</th><th>출처</th><th>상태</th><th>승인</th><th>오답 코드</th><th>사용</th><th>내림</th><th></th></tr>
    ${rows.map(p => `<tr><td>${esc(p.problem_id)} v${p.version}</td><td>${p.slot}번${p.slot === 3 ? " (대체)" : ""}</td><td>${esc(p.grade)}</td><td>${esc(p.type)}</td><td>${esc(p.origin)}</td><td>${pill(p.status, p.status === "approved" ? "ok" : "warn")}</td>
      <td class="mute">${esc(p.approved_by || "-")}<br>${esc(dt(p.approved_at))}</td><td>${p.wrong_codes}</td><td>${p.used}</td><td class="mute">${p.retired_at ? esc(dt(p.retired_at)) + "<br>" + esc(p.retired_by || "") + "<br>" + esc(p.retire_reason || "") : "-"}</td><td><a href="#/problems/${encodeURIComponent(p.problem_id)}/${p.version}"><button>상세·미리 풀기</button></a></td></tr>`).join("") || '<tr><td colspan="11" class="mute">문제가 없습니다.</td></tr>'}</table></div></div>`;
}
async function problemDetailPage(pid, ver) {
  const d = await api(`/api/coding-problems/${encodeURIComponent(pid)}/${ver}`); const pr = d.problem || {};
  $app.innerHTML = `<div class="wrap"><p><a href="#/problems">← 문제 은행</a></p><h2>${esc(pr.title || pid)} <span class="mute">${esc(pid)} v${ver} · ${esc(d.grade)} · ${esc(d.type)} · ${esc(d.status)}</span></h2>
    <div class="card"><div style="white-space:pre-wrap">${esc(pr.statement || "")}</div>${pr["입력"] ? `<p><b>입력</b><br>${esc(pr["입력"])}</p>` : ""}${pr["출력"] ? `<p><b>출력</b><br>${esc(pr["출력"])}</p>` : ""}
      <details><summary>정답 코드 (Python · Java)</summary><pre style="white-space:pre-wrap">${esc(d.answer_python || "")}</pre><pre style="white-space:pre-wrap">${esc(d.answer_java || "")}</pre></details>
      <details><summary>오답 코드 ${d.wrong_codes.length}개 · 분류</summary>${d.wrong_codes.map(w => `<div class="mute">${esc(w.kind)} · ${esc(w.language)}</div><pre style="white-space:pre-wrap">${esc(w.code)}</pre>`).join("")}</details>
      ${d.status === "retired" ? `<div class="msg warn">내린 문제입니다 · ${esc(dt(d.retired_at))} · ${esc(d.retired_by || "")} · 사유: ${esc(d.retire_reason || "")}</div>` : (d.status === "approved" || d.status === "validated") ? `<p><button id="retire">이 문제 내리기</button> <span class="mute">사유를 입력해야 하고 되돌릴 수 없습니다(고치려면 새 판본). 이미 배정된 응시에는 영향이 없고, 이후 배정에서 빠집니다.</span></p>` : ""}
      <p class="mute">검증: 채점 표본 ${d.grading_cases.n}개(입력 크기 ${d.grading_cases.groups}그룹) · 승인 ${esc(d.approved_by || "-")} ${esc(dt(d.approved_at))}</p></div>
    <div class="card" style="margin-top:12px"><h3>관리자 미리 풀기 <span class="pill warn">기록되지 않음</span></h3><p class="mute">지원자가 받는 문제를 같은 채점으로 풀어 봅니다. 응시 기록·통계에 들어가지 않습니다. 제출하면 틀린 케이스 최대 3개(입력·기대·내 출력)를 보여 줍니다.</p>
      <p><select id="pl" style="width:auto"><option value="python">Python 3</option><option value="java">Java 17</option></select></p><textarea id="pc" style="min-height:180px;font-family:Consolas,monospace" placeholder="코드를 입력하세요"></textarea>
      <p><button id="prun">예제 실행</button> <button class="primary" id="psub">제출 (채점 표본 전체)</button></p><div id="pres"></div></div></div>`;
  const rt = document.getElementById("retire");
  if (rt) rt.onclick = async () => {
    const reason = (prompt("이 문제를 내리는 사유를 입력하세요 (필수)") || "").trim(); if (!reason) return;
    if (!confirm("내린 문제는 되돌릴 수 없습니다. 내릴까요?")) return;
    const r = await rawApi(`/api/coding-problems/${encodeURIComponent(pid)}/${ver}/retire`, "POST", {reason});
    if (r.ok) problemDetailPage(pid, ver); else alert(r.json.detail || r.json.error || "내리지 못했습니다");
  };
  const go = async grading => {
    const box = document.getElementById("pres"); box.innerHTML = '<div class="mute">실행 중…</div>';
    try {
      const r = await api(`/api/coding-problems/${encodeURIComponent(pid)}/${ver}/practice`, {method: "POST", body: {lang: document.getElementById("pl").value, code: document.getElementById("pc").value, grading}});
      box.innerHTML = `<b>${grading ? "제출" : "예제 실행"}: 통과 ${r.pass}/${r.total}</b> ${(r.groups || []).filter(g => g.n).map((g, i) => `그룹 ${i + 1} ${g.p}/${g.n}`).join(" · ")}${r.error ? `<div class="msg bad">${esc(String(r.error).split("\n")[0])}</div>` : ""}
        ${(r.wrong || []).map(w => `<div class="mute" style="margin-top:6px">케이스 ${w.case_no} · ${esc(w.verdict)}</div><div class="sample"><pre>입력\n${esc(w.input)}</pre><pre>기대 ${esc(w.expected)}\n내 출력 ${esc(w.output)}${w.error ? "\n" + esc(w.error) : ""}</pre></div>`).join("")}`;
    } catch (e) { box.innerHTML = `<div class="msg bad">${esc(e.message)}</div>`; }
  };
  document.getElementById("prun").onclick = () => go(false); document.getElementById("psub").onclick = () => go(true);
}

async function settingsPage() {
  const bar = await postingBar(); const code = posting();
  const s = await api(`/api/ai-settings${code ? "?posting_code=" + encodeURIComponent(code) : ""}`);
  const kv = (k, v) => `<tr><td>${k}</td><td>${v == null ? "-" : esc(typeof v === "object" ? JSON.stringify(v) : v)}</td></tr>`;
  $app.innerHTML = `<div class="wrap"><div class="titlebar"><h2>AI 면접 설정</h2>${bar.html}</div>${statCards([["문항 수(보충 제외)", s.max_items], ["꼬리 질문 최대 깊이", s.followup_max_depth], ["재질문(주제당)", s.retry_per_topic], ["상태", s.locked ? "🔒 잠김" : "읽기 전용"]])}
    <div class="msg ${s.locked ? "warn" : ""}">${s.locked ? "🔒 첫 응시가 시작되어 설정이 잠겼습니다." : "아직 응시가 시작되지 않았습니다. (이 화면의 값은 읽기 전용입니다: 값 변경은 설정 파일·승인된 절차로만 합니다.)"}</div>
    <div class="card"><table><tr><th>항목</th><th>값</th></tr>
    ${kv("문항 수(보충 질문 제외)", s.max_items)}${kv("시간표", s.timing ? `생각 시간 1·2번 ${s.timing.prep_nontech_s}초 · 3번부터 ${s.timing.prep_tech_s}초 / 답변 최대 ${s.timing.record_max_s}초 / 1·2번 침묵 ${s.timing.silent_nontech_s}초면 넘김` : null)}${kv("꼬리 질문 최대 깊이", s.followup_max_depth)}${kv("재질문(주제당)", s.retry_per_topic)}
    ${kv("질문 최대 글자 수", s.question_max_chars)}${kv("분기 기준", s.branch ? `점수 ${s.branch.deep}점 이상이면 꼬리 질문 · ${s.branch.low}점 미만이면 재질문` : null)}${kv("답변·질문 관련도 문턱(CE)", s.ce_relevance_min)}${kv("시작 난이도 기본값", s.start_band_default)}
    ${kv("난이도 가중치 B", s.band_weight_B ? Object.entries(s.band_weight_B).map(([k, v]) => `${k} ${v}`).join(" · ") : null)}${kv("깊이 가중치 D", s.depth_weight_D ? Object.entries(s.depth_weight_D).map(([k, v]) => `${({main: "본 질문", retry: "재질문", f1: "꼬리 1", f2: "꼬리 2"})[k] || k} ${v}`).join(" · ") : null)}${kv("최대 경로 합계", s.max_path_sum)}${kv("모델 경로", s.model_routing)}</table>
    <div class="mute">기술 점수 = Σ(답변 점수 × 난이도 B × 깊이 D) ÷ 최대 경로 합계 × 100. 코드가 계산합니다.</div></div></div>`;
  bindPosting();
}
