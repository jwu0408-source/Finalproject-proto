"use strict";
// 정돌 테크 지원자 사이트. 지원자 화면에는 점수·판정·AI 근거·코딩 등급·정답을 한 번도 보이지 않는다.
// 응시 흐름: 안내(guide) → 코딩(coding) → 장치 점검·동의(precheck) → 면접 안내(ready) → 화상면접(live) → 완료(done). 한 번의 접속으로 이어진다.
const $app = document.getElementById("app");
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const sleep = ms => new Promise(r => setTimeout(r, ms));
let TEST = false;
let ex = JSON.parse(sessionStorage.getItem("exam") || "null");   // {app, token, step, slot, ...}: 응시 토큰은 이 탭에만 둔다(주소·로그에 남기지 않음)
const saveEx = () => { if (ex) sessionStorage.setItem("exam", JSON.stringify(ex)); };
let timers = [];                                                  // 화면을 떠나면 멈출 시계
const clearTimers = () => { timers.forEach(clearInterval); timers = []; };
// 접속 신호(heartbeat): 응시 중(안내·코딩·점검·면접)에는 서버가 정한 간격으로 신호를 보낸다. 화면을 닫거나 네트워크가 끊기면 멈춘다. 화면 전환(clearTimers)과 무관하게 유지.
let hb = null;
function stopHeartbeat() { if (hb) { clearInterval(hb); hb = null; } }
async function startHeartbeat() {
  stopHeartbeat();
  if (!ex || ex.step === "done") return;
  const beat = () => fetch(`/api/exam/${ex.app}/heartbeat`, {method: "POST", headers: {"X-Invite-Token": ex.token}}).catch(() => { });
  const sec = (ex.info && ex.info.heartbeat_seconds) || (await api(`/api/exam/${ex.app}/info`, {exam: true}).then(i => (ex.info = i, saveEx(), i.heartbeat_seconds)).catch(() => 30));
  beat(); hb = setInterval(beat, sec * 1000);
}
const RED_MS = 10 * 60 * 1000;                                    // 코딩 남은 시간 표시: 10분 미만은 빨간색(화면정의서 CAN-010)

async function api(path, {method = "GET", body, form, exam} = {}) {
  const h = {};
  if (exam && ex) h["X-Invite-Token"] = ex.token;
  let b;
  if (form) b = form; else if (body !== undefined) { h["Content-Type"] = "application/json"; b = JSON.stringify(body); }
  const r = await fetch(path, {method, headers: h, body: b});
  let j = null; try { j = await r.json(); } catch (e) { }
  if (!r.ok && !(j && (j.issues || j.error))) throw new Error((j && (j.detail || j.error)) || r.statusText);
  return Array.isArray(j) ? j : Object.assign({_status: r.status}, j);   // 목록 응답은 배열 그대로
}
const mmss = ms => { const s = Math.max(0, Math.ceil(ms / 1000)); return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`; };

// ───────────────── 라우터 ─────────────────
async function route() {
  clearTimers();
  const [path, q] = location.hash.replace(/^#/, "").split("?");
  const params = new URLSearchParams(q || "");
  try {
    if (!TEST) { try { TEST = (await (await fetch("/healthz")).json()).test_mode; } catch (e) { } }
    await refreshAccount();
    if (path.startsWith("/apply/")) return apply(path.split("/")[2]);
    if (path === "/exam") return examPage(params.get("token"));
    if (path === "/signup") return signupPage();
    if (path === "/login") return loginPage(params.get("next"), params.get("err"));
    if (path === "/phone") return phonePage(params.get("next"));
    if (path === "/me") return mePage(params);
    if (path === "/status") return statusPage();
    if (path === "/notices") return noticesPage();
    if (path.startsWith("/notice/")) return noticePage(path.split("/")[2]);
    if (path.startsWith("/edit/")) return editPage(+path.split("/")[2]);
    return home();
  } catch (e) { $app.innerHTML = `<div class="wrap"><div class="msg bad">${esc(e.message)}</div></div>`; }
}
const goSec = id => {                                        // 상단 메뉴: 홈의 구역으로 이동(다른 화면이면 홈으로 먼저 간다)
  const scroll = () => { const e = document.getElementById(id); if (e) e.scrollIntoView({behavior: "smooth", block: "start"}); };
  const onHome = (location.hash.replace(/^#/, "").split("?")[0] || "/") === "/";
  if (onHome && document.getElementById(id)) scroll(); else { location.hash = "#/"; setTimeout(scroll, 700); }
};
document.addEventListener("click", e => { const a = e.target.closest("a[data-sec],button[data-sec]"); if (a)   // 지원서 양식의 구역 상자(div.rf-card[data-sec])는 제외: 그 안을 누를 때마다 홈으로 튕기던 버그
   { e.preventDefault(); goSec(a.dataset.sec); } });
window.addEventListener("hashchange", route); route();

// ───────────────── 지원자 계정 (E-01): 가입 · 로그인 · 내 정보 ─────────────────
let ACC = {logged_in: false};
async function refreshAccount() {
  try { ACC = await api("/api/account/me"); } catch (e) { ACC = {logged_in: false}; }
  const el = document.getElementById("acct");
  if (el) el.innerHTML = ACC.logged_in ? `<span class="acts"><a class="btn bell" href="#/notices" id="bell">알림<span class="badge" id="bellN" hidden></span></a><a class="btn" href="#/me">내 정보</a><a class="btn" href="#/status">지원 현황</a><button class="btn" id="lo" type="button">로그아웃</button></span>`
    : `<span class="acts"><a class="btn" href="#/login">로그인</a><a class="btn p" href="#/signup">회원가입</a></span>`;
  if (ACC.logged_in) refreshBell();
  const lo = document.getElementById("lo"); if (lo) lo.onclick = async () => { await api("/api/account/logout", {method: "POST"}); await refreshAccount(); location.hash = "#/"; };
}
// ── 알림(합격 소식 등): 담당관이 보낸 안내(applicant_notice). 읽음 표시는 이 브라우저에만 남긴다 ──
const seenKey = () => `ntc_seen:${ACC.email || ""}`;
const getSeen = () => { try { return +(localStorage.getItem(seenKey()) || 0); } catch (e) { return 0; } };
const setSeen = n => { try { localStorage.setItem(seenKey(), String(n)); } catch (e) { } };
const NOTICE_TEXT = {   // [제목, 본문] — 점수·판정 근거는 없다
  "screening:pass": ["서류 전형에 합격하셨습니다.", "2차 전형(코딩 테스트 + AI 화상면접)은 담당관이 응시 안내를 보내면 그때부터 안내된 기간 안에 응시해 주세요. 응시 안내는 가입하신 이메일로 발송됩니다. 카메라·마이크가 있는 PC와 조용한 곳이 필요합니다."],
  "screening:reject": ["이번 서류 전형에는 합격하지 못했습니다.", "지원해 주셔서 감사합니다. 다음 채용에서 다시 만나 뵙기를 바랍니다."],
  "screening:hold": ["서류 전형 결과는 보류되었습니다.", "추가 검토 후 다시 안내드립니다."],
  "coding:no_show": ["응시 기간이 끝나 미응시로 처리되었습니다.", "안내된 응시 기간 안에 응시하지 않아 이 지원은 종료되었습니다. 문의가 있으면 지원 현황의 문의하기를 이용해 주세요."],
  "final:pass": ["최종 합격하셨습니다.", "축하드립니다. 이후 절차는 채용 담당자가 별도로 안내드립니다."],
  "final:reject": ["이번 채용에는 최종 합격하지 못했습니다.", "지원해 주셔서 감사합니다."],
  "final:hold": ["최종 결과는 보류되었습니다.", "추가 검토 후 다시 안내드립니다."]};
const noticeText = n => NOTICE_TEXT[`${n.stage}:${n.kind}`] || ["새 안내가 도착했습니다.", "지원 현황을 확인해 주세요."];
const fmtKo = t => { try { return new Date(t).toLocaleString("ko-KR"); } catch (e) { return ""; } };
async function refreshBell() {
  let items = []; try { items = (await api("/api/account/notices")).items || []; } catch (e) { }
  const n = items.filter(i => i.ts > getSeen()).length, b = document.getElementById("bellN");
  if (b) { b.textContent = n; b.hidden = !n; }
}
async function noticesPage() {
  if (!ACC.logged_in) { location.hash = "#/login?next=" + encodeURIComponent("#/notices"); return; }
  const items = (await api("/api/account/notices")).items || [], seen = getSeen();
  $app.innerHTML = `<div class="wrap narrow wide"><div class="me-head"><h2>알림</h2><a href="#/status">지원 현황 →</a></div><div class="card">${items.length
    ? items.map(i => { const [t] = noticeText(i); return `<a class="ntc ${i.ts > seen ? "new" : ""}" href="#/notice/${i.nid}"><div><b>${esc(t)}</b>${i.ts > seen ? ' <span class="badge inl">NEW</span>' : ""}<div class="mute">${esc(i.title)}</div></div><span class="mute">${esc(fmtKo(i.sent_at))}</span></a>`; }).join("")
    : '<div class="mute">아직 받은 알림이 없습니다. 서류 전형 결과 등 담당관이 보낸 안내가 여기에 나타납니다.</div>'}</div></div>`;
  if (items.length) { setSeen(Math.max(...items.map(i => i.ts))); refreshBell(); }
}
async function noticePage(id) {
  if (!ACC.logged_in) { location.hash = "#/login?next=" + encodeURIComponent("#/notice/" + id); return; }
  const n = ((await api("/api/account/notices")).items || []).find(i => i.nid === id);
  if (!n) { $app.innerHTML = '<div class="wrap"><div class="msg bad">알림을 찾을 수 없습니다.</div><p><a href="#/notices">알림 목록</a></p></div>'; return; }
  const [t, body] = noticeText(n), pass = n.kind === "pass";
  $app.innerHTML = `<div class="wrap narrow"><div class="eyebrow">${esc(fmtKo(n.sent_at))} 발송</div><h1 class="ap-title">${esc(n.title)}</h1>
    <div class="card ${pass ? "ntc-ok" : ""}"><h2 style="margin-top:0;color:${pass ? "var(--ok)" : "inherit"}">${esc(t)}</h2><p>${esc(body)}</p>
    <p><a href="#/status"><button class="primary">지원 현황으로</button></a> <a href="#/notices"><button>알림 목록</button></a></p></div></div>`;
  setSeen(Math.max(getSeen(), n.ts)); refreshBell();
}
const STATUS_TEXT = {submitted: "서류 심사 중", screen_failed: "서류 심사 중", screen_passed: "1차 합격 · 응시 안내를 기다려 주세요", screen_rejected: "서류 불합격", coding_waiting: "응시 안내를 기다려 주세요",
  scheduled: "응시 예약", invite_sent: "응시 안내가 발송되었습니다 (받으신 링크로 응시)", coding: "응시 중", interview: "응시 중", report_ready: "결과 심사 중", final_pass: "최종 합격", final_fail: "최종 불합격", no_show: "응시 기간 종료(미응시)", withdrawn: "지원 철회"};   // 점수·판정·AI 근거는 지원자에게 보이지 않는다
function field(id, label, type = "text", ph = "") { return `<p><label class="mute">${label}</label><input type="${type}" id="${id}" placeholder="${esc(ph)}" autocomplete="${type === "password" ? "new-password" : "off"}"></p>`; }
const val = id => document.getElementById(id).value;
const GERR = {GOOGLE_DISABLED: "구글 로그인을 사용할 수 없습니다.", GOOGLE_STATE: "인증 시간이 지났거나 요청이 맞지 않습니다. 다시 시도해 주세요.", GOOGLE_DENIED: "구글 인증을 취소했거나 거절했습니다.",
  GOOGLE_CLAIMS_INVALID: "메일이 인증된 구글 계정으로 다시 시도해 주세요.", GOOGLE_EXCHANGE_FAILED: "구글 인증을 마치지 못했습니다. 잠시 뒤 다시 시도해 주세요.", GOOGLE_ALREADY_LINKED: "이 구글 계정은 이미 연결되어 있습니다.",
  EMAIL_EXISTS: "이미 같은 이메일로 가입한 계정이 있습니다. 그 계정으로 로그인한 뒤 '내 정보'에서 구글을 연결해 주세요.", LOGIN_REQUIRED: "로그인이 필요합니다.", BAD_MODE: "잘못된 요청입니다."};
const googleBtn = (mode, next, label) => ACC.google_enabled ? `<p><a href="/api/auth/google/start?mode=${mode}&next=${encodeURIComponent(next || "#/")}"><button type="button" style="width:100%">${label}</button></a></p>` : "";
const GOOGLE_G = '<svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true"><path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/><path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/><path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/><path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/></svg>';
const snsBlock = (next, label, orText) => ACC.google_enabled ? `<a class="sns google" href="/api/auth/google/start?mode=login&next=${encodeURIComponent(next || "#/")}">${GOOGLE_G}<span>${label}</span></a><div class="or">${orText}</div>` : "";   // 구글 설정이 없으면 버튼도 구분선도 나오지 않는다
function phonePage(next) {                                          // 구글로 가입한 뒤 휴대폰을 입력한다(입력 전에는 지원할 수 없다)
  if (!ACC.logged_in) { location.hash = "#/login"; return; }
  if (!ACC.needs_phone) { location.hash = next ? decodeURIComponent(next) : "#/"; return; }
  $app.innerHTML = `<div class="wrap"><div class="card" style="max-width:420px;margin:0 auto"><h2>휴대폰 번호 입력</h2><p class="mute">${esc(ACC.email)} 계정으로 가입되었습니다. 지원하려면 휴대폰 번호가 필요합니다.</p>
    ${field("n", "이름")}${field("ph", "휴대폰 (010-1234-5678)", "text", "010-1234-5678")}<p><button class="primary" id="go">저장</button></p><div id="out"></div></div></div>`;
  document.getElementById("n").value = ACC.name;
  document.getElementById("go").onclick = async () => {
    const r = await api("/api/account/me", {method: "PATCH", body: {name: val("n"), phone: val("ph")}});
    if (r.ok) { await refreshAccount(); location.hash = next ? decodeURIComponent(next) : "#/"; return; }
    document.getElementById("out").innerHTML = `<div class="msg bad">${esc(r.detail || r.error)}</div>`;
  };
}
function signupPage() {
  $app.innerHTML = `<div class="wrap"><div class="card authcard"><h2>회원가입</h2>
    ${snsBlock("#/", "Google로 시작하기", "또는 이메일로 가입")}
    ${field("n", "이름")}${field("e", "이메일 (실제 사용하는 메일)", "text", "name@example.com")}${field("ph", "휴대폰 번호", "text", "010-1234-5678")}
    ${field("pw", "비밀번호 (8자 이상, 영문·숫자·특수문자 포함)", "password")}
    <p style="margin:10px 0"><label><input type="checkbox" id="agree"> <b>(필수)</b> 이용약관과 개인정보 처리에 동의합니다</label></p>
    <button class="primary full" id="go">가입하기</button><div id="out"></div>
    <p class="authfoot">이미 가입했나요? <a href="#/login">로그인</a></p></div></div>`;
  document.getElementById("go").onclick = async () => {
    const out = document.getElementById("out");
    const r = await api("/api/account/signup", {method: "POST", body: {email: val("e"), password: val("pw"), name: val("n"), phone: val("ph"), agree: document.getElementById("agree").checked}});
    if (r.ok) { location.hash = "#/login?next=" + encodeURIComponent("#/"); return; }
    out.innerHTML = `<div class="msg bad">${esc(r.detail || r.error)}</div>`;
  };
}
function loginPage(next, err) {
  const nx = next ? decodeURIComponent(next) : "#/";
  $app.innerHTML = `<div class="wrap"><div class="card authcard"><h2>로그인</h2>
    ${snsBlock(nx, "Google로 시작하기", "또는 이메일로 로그인")}
    ${field("e", "이메일")}${field("pw", "비밀번호", "password")}
    <button class="primary full" id="go">로그인</button>
    ${TEST ? '<button class="full" id="tl" type="button">시험 계정으로 바로 로그인 (시험 모드)</button>' : ""}
    <div id="out">${err ? `<div class="msg bad">${esc(GERR[err] || err)}</div>` : ""}</div>
    <p class="authfoot">아직 계정이 없나요? <a href="#/signup">회원가입</a></p></div></div>`;
  if (TEST) document.getElementById("tl").onclick = async () => { const r = await api("/api/test/login", {method: "POST"}); if (r.ok) { await refreshAccount(); location.hash = next ? decodeURIComponent(next) : "#/"; } };
  const go = async () => {
    const r = await api("/api/account/login", {method: "POST", body: {email: val("e"), password: val("pw")}});
    if (r.ok) { await refreshAccount(); location.hash = next ? decodeURIComponent(next) : "#/"; return; }
    document.getElementById("out").innerHTML = `<div class="msg bad">${esc(r.detail || r.error)}</div>`;
  };
  document.getElementById("go").onclick = go; document.getElementById("pw").onkeydown = e => { if (e.key === "Enter") go(); };
}
const STATUS_TABLE = apps => apps.length ? `<table><tr><th>공고</th><th>상태</th><th>접수일</th><th></th></tr>${apps.map(a => `<tr><td>${esc(a.title)}<div class="mute">${esc(a.posting_code)}</div></td><td>${a.status === "submitted" && a.editable ? "접수 완료 · 서류 심사 전 (수정 가능)" : esc(STATUS_TEXT[a.status] || a.status)}</td><td>${esc(String(a.submitted_at || "").slice(0, 10))}</td><td>${a.editable ? `<a href="#/edit/${a.application_id}"><button style="white-space:nowrap">지원서 수정</button></a>` : ""}</td></tr>`).join("")}</table>` : '<div class="mute">지원한 공고가 없습니다.</div>';
async function mePage(params) {                       // 내 정보 (참고 화면: 테스트 화면 6.1 · 5/40)
  if (!ACC.logged_in) { location.hash = "#/login?next=" + encodeURIComponent("#/me"); return; }
  if (ACC.needs_phone) { location.hash = "#/phone?next=" + encodeURIComponent("#/me"); return; }
  const gmsg = (params && params.get("err")) ? `<div class="msg bad">${esc(GERR[params.get("err")] || params.get("err"))}</div>` : (params && params.get("ok") === "GOOGLE_LINKED" ? '<div class="msg ok">구글 계정을 연결했습니다.</div>' : "");
  $app.innerHTML = `<div class="wrap narrow"><div class="me-head"><h2>내 정보</h2><a href="#/status">지원 현황 보기 →</a></div>
    <div class="card"><h3>기본 정보</h3><p style="margin:8px 0">이메일 <b>${esc(ACC.email)}</b> <span class="mute">이메일은 바꿀 수 없습니다</span></p>
      ${field("n", "이름")}${field("ph", "휴대폰 번호")}
      <p class="mute" style="font-size:13px">이미 낸 지원서에는 제출할 때의 정보가 남습니다. 접수 중인 공고라면 지원서 수정에서 다시 저장해 주세요.</p>
      <div id="o1"></div><div class="me-right"><button class="primary" id="save">저장</button></div></div>
    <div class="card"><h3>간편 로그인 연결</h3>${gmsg}${ACC.google_linked ? '<p class="mute">Google 계정이 연결되어 있습니다.</p>' : '<p class="mute">연결된 간편 로그인이 없습니다.</p>'}
      ${ACC.google_enabled && !ACC.google_linked ? `<a class="sns google" href="/api/auth/google/start?mode=link&next=${encodeURIComponent("#/me")}">${GOOGLE_G}<span>Google 연결하기</span></a>` : ""}</div>
    ${ACC.has_password ? `<div class="card"><h3>비밀번호 바꾸기</h3>${field("old", "지금 비밀번호", "password")}${field("new", "새 비밀번호 (영문·숫자·특수문자 포함 8자 이상)", "password")}${field("new2", "새 비밀번호 다시", "password")}
      <div id="o2"></div><div class="me-right"><button id="pw" disabled>비밀번호 바꾸기</button></div></div>` : '<div class="card"><h3>로그인 방법</h3><p class="mute">구글 계정으로 로그인하는 계정입니다(비밀번호 없음).</p></div>'}
    <div class="card danger"><h3>회원 탈퇴</h3><ul class="bl">
        <li>탈퇴하면 계정 정보가 삭제되어 로그인할 수 없습니다. 같은 이메일로 다시 가입할 수 있습니다.</li>
        <li>진행 중인 지원이 있으면 탈퇴할 수 없습니다. 지원 철회가 필요하면 문의하기로 알려 주세요.</li>
        <li>지원 기록은 보관 기간이 지난 뒤 파기됩니다.</li><li>AI 화상면접 응시 중에는 탈퇴할 수 없습니다.</li></ul>
      ${ACC.in_progress ? '<p class="mute">지금은 진행 중인 지원이 있어 탈퇴할 수 없습니다.</p>' : ""}<div id="o3"></div><button class="dangerbtn" id="del" ${ACC.in_progress ? "disabled" : ""}>탈퇴하기</button></div></div>`;
  document.getElementById("n").value = ACC.name; document.getElementById("ph").value = ACC.phone;
  const show = (id, r, okMsg) => document.getElementById(id).innerHTML = `<div class="msg ${r.ok ? "ok" : "bad"}">${esc(r.ok ? okMsg : (r.detail || r.error))}</div>`;
  document.getElementById("save").onclick = async () => { const r = await api("/api/account/me", {method: "PATCH", body: {name: val("n"), phone: val("ph")}}); show("o1", r, "저장했습니다"); if (r.ok) refreshAccount(); };
  if (document.getElementById("pw")) {
    const pwb = document.getElementById("pw"), chk = () => { pwb.disabled = !(val("old") && val("new") && val("new2")); pwb.classList.toggle("primary", !pwb.disabled); };
    ["old", "new", "new2"].forEach(i => document.getElementById(i).oninput = chk);
    pwb.onclick = async () => {
      if (val("new") !== val("new2")) { document.getElementById("o2").innerHTML = '<div class="msg bad">새 비밀번호가 서로 다릅니다</div>'; return; }
      const r = await api("/api/account/password", {method: "POST", body: {old: val("old"), new: val("new")}}); show("o2", r, "비밀번호를 바꿨습니다");
      if (r.ok) ["old", "new", "new2"].forEach(i => document.getElementById(i).value = "");
    };
  }
  document.getElementById("del").onclick = async () => {
    if (!confirm("정말 탈퇴하시겠습니까? 되돌릴 수 없습니다.")) return;
    const r = await api("/api/account/me", {method: "DELETE"}); if (r.ok) { await refreshAccount(); location.hash = "#/"; } else show("o3", r, "");
  };
}

// 지원 현황 카드: 서류 전형 → 2차(코딩·AI 면접) → 최종 발표. 지금 단계만 강조한다. 점수·판정·AI 근거는 없다.
const STEP_OF = {submitted: 0, screen_failed: 0, screen_rejected: 0, screen_passed: 1, coding_waiting: 1, scheduled: 1, invite_sent: 1, coding: 1, interview: 1, no_show: 1, report_ready: 2, final_pass: 2, final_fail: 2, withdrawn: 0};
const STATUS_CARDS = apps => apps.length ? apps.map(a => { const st = STEP_OF[a.status] ?? 0;
  return `<div class="card st-card"><div class="st-top"><div><h3 style="margin:0">${esc(a.title)}</h3><div class="mute">${a.status === "submitted" && a.editable ? "접수 완료 · 서류 심사 전 (수정 가능)" : esc(STATUS_TEXT[a.status] || a.status)} · 접수 ${esc(String(a.submitted_at || "").slice(0, 10))}</div></div>
    ${a.editable ? `<a href="#/edit/${a.application_id}"><button style="white-space:nowrap">지원서 수정</button></a>` : ""}</div>
    <div class="st-steps">${["서류 전형", "2차 (코딩·AI 면접)", "최종 발표"].map((t, i) => `<div class="${i === st ? "on" : i < st ? "done" : ""}">${t}</div>`).join("")}</div></div>`; }).join("") : '<div class="card mute">지원한 공고가 없습니다.</div>';
// 임시저장한 지원서 찾기: 이 브라우저(localStorage)에 남은 것만 보인다. 같은 주소·같은 계정으로 들어와야 한다.
function myDrafts() {
  const out = [], pre = `rf_draft:${ACC.email || "guest"}:`;
  try { for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); if (k && k.startsWith(pre)) { let d = null; try { d = JSON.parse(localStorage.getItem(k)); } catch (e) { } if (d && d.form) out.push({code: k.slice(pre.length), at: d.at || ""}); } } } catch (e) { }
  return out;
}
async function statusPage() {                      // 내 지원 현황 · 문의하기 (내 정보에서 분리)
  if (!ACC.logged_in) { location.hash = "#/login?next=" + encodeURIComponent("#/status"); return; }
  const apps = (await api("/api/account/applications")).items || [];
  $app.innerHTML = `<div class="wrap narrow wide"><div class="me-head"><h2>지원 현황</h2><a href="#/me">← 내 정보</a></div>
    __CARDS__<p class="mute">점수와 AI의 판단은 지원자에게 공개되지 않습니다. 응시 링크는 담당관이 보낸 안내 메일로만 받습니다. 합격 소식은 상단 <a href="#/notices">알림</a>에서 확인하세요.</p><div id="drafts"></div><div id="iqwrap"></div></div>`.replace("__CARDS__", STATUS_CARDS(apps));
  const ds = myDrafts();
  if (ds.length) {
    const ps = (await api("/api/postings?all=1")).items || [], title = c => (ps.find(x => x.posting_code === c) || {}).title || c;
    document.getElementById("drafts").innerHTML = `<div class="card" style="margin-bottom:12px"><h3 style="margin-top:0">임시저장한 지원서</h3><p class="mute" style="margin-top:0">이 브라우저에 저장된 작성 중인 지원서입니다. 제출하기 전까지 접수되지 않습니다.</p>${ds.map(d => `<div class="ntc"><div><b>${esc(title(d.code))}</b><div class="mute">${esc(d.at)} 저장</div></div><a href="#/apply/${encodeURIComponent(d.code)}"><button class="primary">이어서 작성</button></a></div>`).join("")}</div>`;
  }
  if (apps.length) {                                                                              // 지원 건 문의(로그인 본인 건)
    const box = document.getElementById("iqwrap");
    const sel = apps.length > 1 ? `<p><select id="iq-app">${apps.map(a => `<option value="${a.application_id}">${esc(a.title)}</option>`).join("")}</select></p>` : "";
    box.innerHTML = `<div id="iq-sel">${sel}</div><div id="iq"></div>`;
    const draw = () => inquiryBox(document.getElementById("iq"), {kind: "other", path: "/api/account/inquiries", extra: {application_id: +(document.getElementById("iq-app")?.value || apps[0].application_id)}});
    draw(); if (document.getElementById("iq-app")) document.getElementById("iq-app").onchange = draw;
  }
}

const INQ_KINDS = {device: "장치(카메라·마이크) 문제", system: "시스템 오류·접속 끊김", other: "기타"};
// 문의 상자: 응시 중/뒤에는 응시 링크 토큰(exam)으로, 내 정보에서는 로그인으로 보낸다. 문의는 점수·상태에 영향이 없다.
function inquiryBox(el, {kind = "other", kinds = ["device", "system", "other"], path, exam = false, extra = {}}) {
  el.innerHTML = `<div class="card" style="margin-top:12px"><h3>문의하기</h3><p class="mute">접수된 문의는 담당자가 확인하고 안내해 드립니다. 점수·결과에는 영향이 없습니다.</p>
    <p><select class="iq-kind">${kinds.map(k => `<option value="${k}" ${k === kind ? "selected" : ""}>${esc(INQ_KINDS[k])}</option>`).join("")}</select></p>
    <p><textarea class="iq-body" rows="4" style="width:100%" placeholder="무슨 일이 있었는지 적어 주세요"></textarea></p>
    <p><button class="primary iq-send">문의 보내기</button></p><div class="iq-out"></div></div>`;
  el.querySelector(".iq-send").onclick = async () => {
    const out = el.querySelector(".iq-out"), btn = el.querySelector(".iq-send");
    btn.disabled = true;
    let r;
    try { r = await api(path, {method: "POST", exam, body: {kind: el.querySelector(".iq-kind").value, body: el.querySelector(".iq-body").value, ...extra}}); }
    catch (e) { r = {detail: e.message}; }
    btn.disabled = false;
    if (r.inquiry_id) { out.innerHTML = '<div class="msg ok">문의를 접수했습니다. 담당자가 확인 후 연락드립니다.</div>'; el.querySelector(".iq-body").value = ""; return; }
    out.innerHTML = `<div class="msg bad">${esc(r.detail || r.error || "문의를 보내지 못했습니다")}</div>`;
  };
}

// ───────────────── 지원서 양식(이력서 v0.3, 4쪽) 입력·수정 — CAN-005 ─────────────────
// PDF를 올리면 서버가 내용을 읽어 이 양식을 채워 준다(저장하지 않음). 지원자가 고친 뒤 '접수' 하면 양식 값이 접수된다. 직접 입력도 된다.
const RF_STATUS = ["졸업", "재학", "휴학", "중퇴", "수료"];
// ── 날짜·기간·학점 입력을 참고 화면처럼 글로 받고(2022.03 - 2026.02 · 3.72/4.5), 서버로 보낼 때 원래 형식으로 바꾼다 ──
const ymText = v => { const m = String(v || "").match(/^(\d{4})-(\d{2})/); return m ? `${m[1]}.${m[2]}` : ""; };
const periodText = (a, b) => a ? (b ? `${ymText(a)} - ${ymText(b)}` : `${ymText(a)} -`) : "";
const parseYm = s => { const m = String(s || "").trim().replace(/(\d{4})-(\d{1,2})/g, "$1.$2").match(/^(\d{4})[./](\d{1,2})$/); return m && +m[2] >= 1 && +m[2] <= 12 ? `${m[1]}-${String(m[2]).padStart(2, "0")}` : null; };
function parsePeriod(s) {                                                       // "2022.03 - 2026.02" · "2023.03 -"(재직 중) · "2023.03" → {a, b} (YYYY-MM). 틀린 형식이면 null
  s = String(s || "").trim(); if (!s) return {a: "", b: ""};
  const m = s.replace(/(\d{4})-(\d{1,2})/g, "$1.$2").match(/^(\d{4}[./]\d{1,2})\s*(?:[~\-–—]\s*(\d{4}[./]\d{1,2})?)?$/);
  if (!m) return null; const a = parseYm(m[1]), b = m[2] ? parseYm(m[2]) : ""; return a && b !== null ? {a, b} : null;
}
const gpaText = (g, sc) => g == null || g === "" ? "" : (sc == null || sc === "" ? String(g) : `${g}/${sc}`);
function parseGpa(s) { s = String(s || "").trim(); if (!s) return {g: "", sc: ""}; const m = s.match(/^(\d+(?:\.\d+)?)\s*(?:[\/\-]\s*(\d+(?:\.\d+)?))?$/); return m ? {g: m[1], sc: m[2] || ""} : null; }
const monthsText = (a, b) => { if (!a) return ""; const [y1, m1] = a.split("-").map(Number), now = new Date(), [y2, m2] = b ? b.split("-").map(Number) : [now.getFullYear(), now.getMonth() + 1]; const n = (y2 - y1) * 12 + (m2 - m1) + 1; if (n < 1) return ""; return `${n >= 12 ? Math.floor(n / 12) + "년 " : ""}${n % 12 ? n % 12 + "개월" : ""}`.trim() || "1개월"; };
const splitHeadline = h => {                                                    // 한 줄 소개 → 지원 직무 · 소개 첫 줄 · 소개 둘째 줄(이력서 머리말 양식)
  h = String(h || "").trim(); if (!h) return {job: "", l1: "", l2: ""};
  if (/지원$/.test(h) && h.length <= 60) return {job: h, l1: "", l2: ""};                // '… 지원' 한 줄뿐이면 지원 직무
  let job = "", rest = h; const m = h.match(/^(.+?지원)\s+(.+)$/s); if (m) { job = m[1]; rest = m[2]; }
  const s = rest.match(/^(.+?[.!?。])\s+(.+)$/s); return s ? {job, l1: s[1], l2: s[2]} : {job, l1: rest, l2: ""};
};
const splitHeadlineLines = hl => {                                           // PDF 머리말 줄 → 지원 직무 · 소개. 첫 줄이 '… 지원'으로 끝날 때만 지원 직무로 본다(직무 줄이 없는 이력서는 첫 줄이 소개)
  const a = hl.map(x => String(x || "").trim()).filter(Boolean);
  return a.length && /지원$/.test(a[0]) && a[0].length <= 60 ? {job: a[0], l1: a[1] || "", l2: a[2] || ""} : {job: "", l1: a[0] || "", l2: a[1] || ""};
};
const joinHeadline = (job, l1, l2) => [job, l1, l2].map(x => String(x || "").trim()).filter(Boolean).join(" ");

const RF_ESSAY_META = [["지원동기", "지원동기", "정돌 테크와 이 직무에 지원한 이유를 적어 주세요."], ["기술수행경험", "기술수행경험 및 문제해결경험", "기술을 써서 문제를 해결한 경험을 원인·과정·결과 순서로 구체적으로 적어 주세요."],
  ["입사후포부", "입사후포부", "입사 후 이루고 싶은 목표와 그 방법을 적어 주세요."], ["성격장단점", "성격의 장/단점", "성격의 장점과 단점. 단점을 보완하려는 노력을 경험과 함께 적어 주세요."]];
// 칸 종류: text · area(가로 전체) · ym(년.월) · period(기간) · gpa(학점/만점) · status · auto(자동 계산, 보내지 않음)
const RF_SEC = [
  {sec: "educations", title: "학력사항", hint: "대학·고등학교 (첫 줄 필수)", cols: [{t: "period", k: ["start_ym", "end_ym"], l: "기간", ph: "2022.03 - 2026.02"}, {t: "text", k: "school", l: "학교", req: 1}, {t: "text", k: "major", l: "학과"}, {t: "gpa", k: ["gpa", "gpa_scale"], l: "학점", ph: "3.72/4.5"}, {t: "status", k: "status", l: "졸업 여부"}]},
  {sec: "awards", title: "수상경력", hint: "", cols: [{t: "ym", k: "award_ym", l: "수상일", ph: "2025.11"}, {t: "text", k: "name", l: "수상명"}, {t: "text", k: "issuer", l: "수여기관"}, {t: "area", k: "description", l: "수상 내용"}]},
  {sec: "careers", title: "경력사항", hint: "없으면 비워 두세요", cols: [{t: "period", k: ["start_ym", "end_ym"], l: "기간", ph: "2023.03 - (재직 중이면 끝을 비우세요)"}, {t: "text", k: "company", l: "회사"}, {t: "text", k: "role", l: "직무"}, {t: "auto", k: "total", l: "총 기간", ph: "자동 계산"}, {t: "area", k: "summary_line", l: "한 일 요약", rows: 2}, {t: "area", k: "duty_detail", l: "수행 직무 (회사에서 맡은 일을 구체적으로)", rows: 4}]},
  {sec: "certs", title: "보유자격증", hint: "", cols: [{t: "ym", k: "acquired_ym", l: "취득일", ph: "2022.06"}, {t: "text", k: "name", l: "자격증명"}, {t: "text", k: "issuer", l: "발급기관"}]},
  {sec: "trainings", title: "교육사항 & 활동사항", hint: "부트캠프·강의·동아리·오픈소스", cols: [{t: "period", k: ["start_ym", "end_ym"], l: "기간", ph: "2026.05 - 2026.10"}, {t: "text", k: "institution", l: "기관"}, {t: "text", k: "course", l: "교육과정·활동"}, {t: "area", k: "detail", l: "내용"}]},
  {sec: "skills", title: "보유기술", hint: "경험이 없는 분야는 기술내역에 '기재사항 없음'", cols: [{t: "text", k: "field_raw", l: "분야"}, {t: "text", k: "skill_text_raw", l: "기술내역 (쉼표로 구분)"}, {t: "area", k: "description", l: "설명", rows: 2}]},
  {sec: "projects", title: "프로젝트 소개서", hint: "대표 프로젝트", cols: [{t: "text", k: "topic", l: "프로젝트 주제"}, {t: "text", k: "title", l: "프로젝트명"}, {t: "period", k: ["start_date", "end_date"], l: "수행기간", ph: "2026.07 - 2026.08", date: 1}, {t: "num", k: "team_size", l: "인원"},
    {t: "text", k: "url", l: "프로젝트 주소", wide: 1}, {t: "text", k: "env_raw", l: "개발환경", wide: 1}, {t: "area", k: "motivation", l: "동기 / 목표"}, {t: "area", k: "role", l: "담당역할"}, {t: "area", k: "process_result", l: "작업과정 및 성과"}, {t: "area", k: "reflection", l: "느낀점 / 성장점"}]},
];
const rfCell = (c, row) => {
  const v = row[Array.isArray(c.k) ? c.k[0] : c.k], cls = `rf-f${c.t === "area" || c.wide ? " full" : ""}`, lab = `<span>${esc(c.l)}${c.req ? ' <i class="rq">*</i>' : ""}</span>`;
  if (c.t === "area") return `<label class="${cls}">${lab}<textarea data-k="${c.k}" rows="${c.rows || 3}">${esc(v == null ? "" : v)}</textarea></label>`;
  if (c.t === "status") return `<label class="${cls}">${lab}<select data-k="${c.k}"><option value=""></option>${(RF_STATUS.includes(v) || !v ? RF_STATUS : [...RF_STATUS, v]).map(o => `<option ${o === v ? "selected" : ""}>${esc(o)}</option>`).join("")}</select></label>`;
  if (c.t === "period") { const a = row[c.k[0]], b = row[c.k[1]]; return `<label class="${cls}">${lab}<input data-p="${c.k.join(",")}" data-oa="${esc(a || "")}" data-ob="${esc(b || "")}" data-date="${c.date ? 1 : ""}" placeholder="${esc(c.ph || "")}" value="${esc(periodText(a, b))}"></label>`; }
  if (c.t === "gpa") return `<label class="${cls}">${lab}<input data-g="${c.k.join(",")}" placeholder="${esc(c.ph || "")}" value="${esc(gpaText(row[c.k[0]], row[c.k[1]]))}"></label>`;
  if (c.t === "ym") return `<label class="${cls}">${lab}<input data-ym="${c.k}" placeholder="${esc(c.ph || "")}" value="${esc(ymText(v))}"></label>`;
  if (c.t === "auto") return `<label class="${cls}">${lab}<input data-auto="1" placeholder="${esc(c.ph || "")}" value="${esc(monthsText(row.start_ym ? String(row.start_ym).slice(0, 7) : "", row.end_ym ? String(row.end_ym).slice(0, 7) : ""))}" readonly></label>`;
  return `<label class="${cls}">${lab}<input data-k="${c.k}" ${c.t === "num" ? 'type="number" step="any"' : ""} value="${esc(v == null ? "" : v)}"></label>`;
};
const rfRow = (s, row) => `<div class="rf-row"><div class="rf-grid4">${s.cols.map(c => rfCell(c, row || {})).join("")}</div><div class="rf-delw"><button type="button" class="rf-del">삭제</button></div></div>`;
const BD_YEARS = Array.from({length: 70}, (_, i) => new Date().getFullYear() - 14 - i);

// 양식을 el 안에 그리고, 지금 입력된 값을 돌려주는 함수를 반환한다. 반환 함수의 .errors() 는 형식이 틀린 칸의 안내를 준다.
function resumeForm(el, form, opts = {}) {
  form = form || {}; const pii = form.pii || {}, hl = form.headline_lines, hd = form.headline_parts ? {job: form.headline_parts.job || "", l1: form.headline_parts.l1 || "", l2: form.headline_parts.l2 || ""} : hl && hl.length ? splitHeadlineLines(hl) : splitHeadline(form.headline), bd = String(pii.birth_date || "").match(/^(\d{4})-(\d{2})-(\d{2})/) || [];
  const sel = (id, arr, cur, ph) => `<select data-bd="${id}"><option value="">${ph}</option>${arr.map(x => `<option value="${x}" ${String(+cur) === String(x) ? "selected" : ""}>${x}</option>`).join("")}</select>`;
  const secHtml = s => `<div class="rf-card" data-sec="${s.sec}"><div class="rf-h"><b>${s.title}</b><span class="mute">${s.hint}</span><span style="flex:1"></span><button type="button" class="rf-add">+ 추가</button></div>
    <div class="rf-rows">${((form[s.sec] && form[s.sec].length) ? form[s.sec] : [{}]).map(r => rfRow(s, r)).join("")}</div></div>`;
  el.innerHTML = `<div class="rf-card"><div class="rf-h"><b>머리말</b><span class="mute">이력서 맨 위에 보이는 지원 직무와 소개 두 줄</span></div>
      <label class="rf-f"><span>지원 직무 <i class="rq">*</i></span><input data-h="job" value="${esc(hd.job)}" placeholder="예: Python 데이터 백엔드 개발자 지원"></label>
      <label class="rf-f"><span>소개 첫 줄 <span class="mute">(선택)</span></span><input data-h="l1" value="${esc(hd.l1)}" placeholder="예: 데이터가 믿을 수 있게 흐르도록 만드는 일을 하고 싶습니다."></label>
      <label class="rf-f"><span>소개 둘째 줄</span><input data-h="l2" value="${esc(hd.l2)}" placeholder="예: 운영 경험을 바탕으로 백엔드 역량을 넓히겠습니다."></label></div>
    <div class="rf-card"><div class="rf-h"><b>인적사항</b></div><div class="rf-grid4" id="rf-pii">
      <label class="rf-f"><span>성별</span><select data-pii="gender"><option value=""></option>${["남", "여"].map(o => `<option ${o === pii.gender ? "selected" : ""}>${o}</option>`).join("")}</select></label>
      <div class="rf-f span2"><span>생년월일</span><div class="rf-bd">${sel("y", BD_YEARS, bd[1], "년")}${sel("m", Array.from({length: 12}, (_, i) => i + 1), bd[2], "월")}${sel("d", Array.from({length: 31}, (_, i) => i + 1), bd[3], "일")}</div></div>
      <label class="rf-f full"><span>주소 (시·구까지)</span><input data-pii="address" value="${esc(pii.address || "")}" placeholder="예: 경기도 성남시 분당구"></label>
      <label class="rf-f full"><span>Github (없으면 비워 두세요)</span><input data-pii="github_url" value="${esc(pii.github_url || "")}" placeholder="https://github.com/아이디"></label></div>
      <div class="mute" style="font-size:12px;margin-top:6px">인적사항은 담당자에게만 보이고, AI 평가에는 가린 내용만 들어갑니다.</div></div>
    ${RF_SEC.map(secHtml).join("")}
    <div class="rf-card"><div class="rf-h"><b>자기소개서</b><span class="mute">네 문항 모두 필수</span></div>${RF_ESSAY_META.map(([k, t, g], i) => { const v = (form.essays || {})[k] || ""; return `<label class="rf-f"><span>${i + 1}. ${t} <i class="rq">*</i> <em class="mute">— ${g}</em></span>
      <textarea data-essay="${k}" rows="5">${esc(v)}</textarea><small class="rf-cnt" data-cnt="${k}">${v.length} / 1000</small></label>`; }).join("")}</div>`;
  const cnt = k => { const t = el.querySelector(`[data-essay="${k}"]`), c = el.querySelector(`[data-cnt="${k}"]`); c.textContent = `${t.value.length} / 1000`; c.classList.toggle("over", t.value.length > 1000); };
  el.querySelectorAll("[data-essay]").forEach(t => t.addEventListener("input", () => cnt(t.dataset.essay)));
  const autoTotal = row => { const a = row.querySelector("[data-p]"); const t = row.querySelector("[data-auto]"); if (a && t) { const p = parsePeriod(a.value); t.value = p ? monthsText(p.a, p.b) : ""; } };
  el.querySelectorAll(".rf-card[data-sec]").forEach(box => {
    const s = RF_SEC.find(x => x.sec === box.dataset.sec);
    box.querySelector(".rf-add").onclick = () => box.querySelector(".rf-rows").insertAdjacentHTML("beforeend", rfRow(s, {}));
    box.addEventListener("input", e => { if (e.target.dataset.p) autoTotal(e.target.closest(".rf-row")); });
  });
  el.addEventListener("click", e => { if (e.target.classList.contains("rf-del")) { const rows = e.target.closest(".rf-rows"); e.target.closest(".rf-row").remove(); if (!rows.children.length) rows.insertAdjacentHTML("beforeend", rfRow(RF_SEC.find(x => x.sec === rows.parentElement.dataset.sec), {})); } });
  let errs = [];
  const readRow = (s, row) => {
    const o = {};
    row.querySelectorAll("[data-k]").forEach(i => { o[i.dataset.k] = i.value; });
    row.querySelectorAll("[data-p]").forEach(i => {
      const [ka, kb] = i.dataset.p.split(","), p = parsePeriod(i.value);
      if (!p) { errs.push(`${s.title}: 기간은 '2022.03 - 2026.02' 처럼 적어 주세요 (${i.value})`); return; }
      const keep = (cur, orig) => cur && orig && String(orig).slice(0, 7) === cur ? orig : (cur || "");     // 일까지 있던 원래 값은 같은 달이면 그대로 둔다
      o[ka] = keep(p.a, i.dataset.oa); o[kb] = keep(p.b, i.dataset.ob);
    });
    row.querySelectorAll("[data-g]").forEach(i => { const [kg, ks] = i.dataset.g.split(","), g = parseGpa(i.value); if (!g) errs.push(`${s.title}: 학점은 '3.72/4.5' 처럼 적어 주세요 (${i.value})`); else { o[kg] = g.g; o[ks] = g.sc; } });
    row.querySelectorAll("[data-ym]").forEach(i => { const v = i.value.trim(); if (!v) o[i.dataset.ym] = ""; else { const y = parseYm(v); if (!y) errs.push(`${s.title}: 날짜는 '2025.11' 처럼 적어 주세요 (${v})`); else o[i.dataset.ym] = y; } });
    if (s.sec === "skills") o.is_empty = String(o.skill_text_raw || "").trim() === "기재사항 없음";
    return o;
  };
  const get = () => {
    errs = [];
    const hv = ["job", "l1", "l2"].map(k => el.querySelector(`[data-h="${k}"]`).value);
    const out = {pii: {...pii}, headline: joinHeadline(...hv), headline_parts: {job: hv[0].trim(), l1: hv[1].trim(), l2: hv[2].trim()}, essays: {}};     // 합친 한 줄과 별도로 칸 구분(직무·소개)을 함께 보낸다
    el.querySelectorAll("[data-pii]").forEach(i => { out.pii[i.dataset.pii] = i.value; });
    const [y, m, d] = ["y", "m", "d"].map(k => el.querySelector(`[data-bd="${k}"]`).value);
    out.pii.birth_date = y && m && d ? `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}` : "";
    el.querySelectorAll(".rf-card[data-sec]").forEach(box => { const s = RF_SEC.find(x => x.sec === box.dataset.sec); out[s.sec] = [...box.querySelectorAll(".rf-row")].map(r => readRow(s, r)).filter(r => Object.values(r).some(v => v !== "" && v !== false && v != null)); });
    el.querySelectorAll("[data-essay]").forEach(t => { out.essays[t.dataset.essay] = t.value; });
    return out;
  };
  get.errors = () => { get(); return errs.slice(); };
  get.required = () => {                                                       // 필수 칸이 비었는지(화면에서 먼저 알려 준다)
    const f = get(), miss = [];
    if (!String(el.querySelector('[data-h="job"]').value).trim()) miss.push("지원 직무");
    if (!(f.educations[0] && String(f.educations[0].school || "").trim())) miss.push("학력사항의 학교");
    RF_ESSAY_META.forEach(([k, t]) => { if (!String(f.essays[k] || "").trim()) miss.push(`자기소개서 ${t}`); });
    return miss;
  };
  return get;
}
const RF_ERR = {FORM_TOO_LONG: "글자 수가 너무 많은 칸이 있습니다.", FORM_TOO_MANY_ROWS: "입력한 행이 너무 많습니다.", FORM_BAD_VALUE: "입력값 형식이 맞지 않는 칸이 있습니다."};

// PDF 올리기 → 양식 채우기. onForm(form)으로 양식을 돌려준다. (서버가 PDF를 읽어 온프레미스 모델로 양식 항목에 나눠 담는다. 저장하지 않는다)
function pdfPrefill(el, onForm) {
  el.innerHTML = `<div class="rf-card pdfbox"><div class="rf-h"><b>이력서 PDF로 채우기</b><span class="mute">선택 · PDF 없이 직접 입력해도 됩니다</span></div>
    <p class="mute" style="margin:6px 0 10px">이력서 PDF를 올리면 내용을 읽어 아래 양식 칸에 나눠 채웁니다. 읽은 내용은 그대로 접수되지 않으니 <b>직접 확인하고 고친 뒤</b> 제출해 주세요. PDF는 저장하지 않고, 읽는 일은 이 서버 안에서만 합니다.</p>
    <div class="row"><input type="file" id="rf-pdf" accept="application/pdf"><button type="button" class="primary" id="rf-read">PDF 읽어서 채우기</button></div><div id="rf-msg"></div></div>`;
  document.getElementById("rf-read").onclick = async () => {
    const f = document.getElementById("rf-pdf").files[0], msg = document.getElementById("rf-msg"), btn = document.getElementById("rf-read");
    if (!f) { msg.innerHTML = '<div class="msg bad">PDF 파일을 고르세요</div>'; return; }
    const fd = new FormData(); fd.append("file", f); msg.innerHTML = '<div class="msg">이력서를 읽는 중입니다…(1~2분 걸릴 수 있습니다)</div>'; btn.disabled = true;
    try {
      const r = await api("/api/resume/extract", {method: "POST", form: fd});
      if (r.form) { onForm(r.form); msg.innerHTML = '<div class="msg ok">내용을 불러왔습니다. 빠진 곳과 틀린 곳을 아래 양식에서 고쳐 주세요.</div>'; }
      else msg.innerHTML = `<div class="msg bad">${esc(r.detail || r.error || "이력서를 읽지 못했습니다. 직접 입력해 주세요")}</div>`;
    } catch (e) { msg.innerHTML = `<div class="msg bad">${esc(e.message)}</div>`; }
    btn.disabled = false;
  };
}

async function editPage(appId) {
  if (!ACC.logged_in) { location.hash = "#/login?next=" + encodeURIComponent("#/edit/" + appId); return; }
  $app.innerHTML = `<div class="wrap apply"><div class="eyebrow">지원서 수정</div><h1 class="ap-title">내 지원서</h1>
    <div class="mute">접수 마감 전, 1차 심사가 시작되기 전까지만 고칠 수 있습니다. 항목을 고친 뒤 '수정 저장'을 누르면 기존 접수본이 바뀝니다. 새 PDF를 올려 내용을 다시 불러올 수도 있습니다.</div>
    <div id="pf"></div><div id="rf"></div>
    <div class="rf-card"><div class="rf-h"><b>외부 AI 처리 동의</b><span class="mute">필수</span></div><div class="rf-radio" id="consent"><label><input type="radio" name="c" value="1"> 동의합니다</label> <label><input type="radio" name="c" value="0"> 동의하지 않습니다</label></div><div id="cerr"></div></div>
    <div id="out"></div><div class="rf-actions"><a href="#/status"><button type="button">취소</button></a><button type="button" class="primary" id="go">수정 저장</button></div></div>`;
  const cur = await api(`/api/account/applications/${appId}/resume/form`), out = document.getElementById("out");
  if (!cur.form) { document.getElementById("rf").innerHTML = `<div class="msg bad">${esc(cur.detail || cur.error || "지원서를 불러오지 못했습니다")}</div>`; return; }
  if (!cur.editable) out.innerHTML = '<div class="msg bad">서류 심사가 시작되었거나 접수가 마감되어 더 고칠 수 없습니다. 내용만 볼 수 있습니다. 꼭 고쳐야 하면 문의하기로 알려 주세요.</div>';
  let get = resumeForm(document.getElementById("rf"), cur.form);
  pdfPrefill(document.getElementById("pf"), f => { get = resumeForm(document.getElementById("rf"), {...f, pii: {...(f.pii || {}), name: cur.form.pii.name, phone: cur.form.pii.phone, email: cur.form.pii.email}}); });
  if (!cur.editable) document.getElementById("go").disabled = true;
  document.getElementById("go").onclick = async () => {
    const c = document.querySelector('input[name=c]:checked'), cerr = document.getElementById("cerr"); cerr.innerHTML = "";
    const miss = get.required(), bad = get.errors();
    if (miss.length || bad.length) { out.innerHTML = `<div class="msg bad">${miss.length ? `필수 항목을 입력해 주세요: ${esc(miss.join(", "))}.` : ""}${bad.length ? `<br>${bad.map(esc).join("<br>")}` : ""}</div>`; return; }
    if (!c || c.value !== "1") { cerr.innerHTML = '<div class="msg bad">외부 AI 처리에 동의하지 않으면 저장할 수 없습니다.</div>'; return; }
    out.innerHTML = '<div class="msg">저장하는 중입니다…</div>'; document.getElementById("go").disabled = true;
    try {
      const r = await api(`/api/account/applications/${appId}/resume/form`, {method: "PUT", body: {form: get(), consent_overseas: true}});
      if (r.application_id && !r.blocked) { out.innerHTML = '<div class="msg ok">지원서를 수정했습니다.</div>'; setTimeout(() => location.hash = "#/status", 1200); return; }
      out.innerHTML = `<div class="msg bad">${esc(RF_ERR[r.error] || r.detail || r.error || "보완이 필요한 항목이 있습니다. 확인 후 다시 저장해 주세요.")}</div>${issues(r.issues)}`;
    } catch (e) { out.innerHTML = `<div class="msg bad">${esc(e.message)}</div>`; }
    document.getElementById("go").disabled = false;
  };
}

// ───────────────── CAN-001 채용 홈 ─────────────────
// ───────────────── CAN-001 채용 홈 (참고 화면: 테스트 화면 6.1 · 1/40. 회사 이름은 정돌 테크) ─────────────────
const DOW = ["일", "월", "화", "수", "목", "금", "토"];
const fmtD = v => { if (!v) return ""; const d = new Date(v); return isNaN(d) ? "" : `${d.getMonth() + 1}월 ${d.getDate()}일 (${DOW[d.getDay()]})`; };
const rangeD = (a, b, none) => (a || b) ? `${fmtD(a)} ~ ${fmtD(b)}` : none;
const ddayOf = v => { if (!v) return null; const n = Math.ceil((new Date(v) - Date.now()) / 86400000); return n >= 0 ? "D-" + n : null; };
const HOME_STEP = 6; let homeShown = HOME_STEP, pastOpen = false;
const JOB_NOTE = {upcoming: "접수 시작 전입니다", screening: "접수가 끝나 서류를 심사하고 있습니다", past: "마감된 공고입니다"};
const jobCard = p => {
  const k = p.phase, dd = k === "open" ? ddayOf(p.apply_until) : null;
  const badge = k === "open" ? `<span class="dday${dd ? "" : " calm"}">${dd || "상시"}</span>` : `<span class="dday soft">${k === "upcoming" ? "접수 예정" : k === "screening" ? "서류 심사 중" : "마감"}</span>`;
  const req = (p.req_titles || []).join(", "), pref = (p.pref_titles || []).join(", ");
  return `<div class="job"><div class="job-top"><div><span class="tag">${esc(p.job_family_name || p.job_family)}</span><span class="tag">${esc(p.level || "")}</span>${p.headcount ? `<span class="tag">${esc(p.headcount)}명</span>` : ""}</div>${badge}</div>
    <h3>${esc(p.title)}</h3><p class="jd">${req ? `필수: ${esc(req)}.` : ""}${pref ? ` 우대: ${esc(pref)}.` : ""}</p>
    <div class="jinfo"><span>접수</span><span>${esc(rangeD(p.opens_at, p.apply_until, "상시 접수"))}</span><span>2차 (코딩·AI 면접)</span><span>${esc(rangeD(p.exam_from, p.close_at, "서류 합격자에게 개별 안내"))}</span><span>최종 발표</span><span>${esc(p.announce_on ? fmtD(p.announce_on) : "추후 안내")}</span></div>
    <div class="job-act">${k === "open" ? `<a href="#/apply/${esc(p.posting_code)}"><button class="primary">지원하기</button></a>` : `<span class="mute">${JOB_NOTE[k] || ""}</span>`}</div></div>`;
};
const GOALS = [["2027 목표", "하루 1억 건 처리", "결제·정산 플랫폼을 다시 설계해 지금의 3배를 받습니다."], ["2028 목표", "가용성 99.99%", "모든 서비스를 다중 리전으로 옮기고 장애 복구 시간을 5분 안으로 줄입니다."], ["2030 목표", "아시아 3개국", "일본·베트남 가맹점에 같은 결제 경험을 제공합니다."]];
const WAYS = [["주인의식", "맡은 서비스는 끝까지 책임지고, 장애도 숨기지 않고 공유합니다."], ["함께 일하기", "설계 문서와 회고를 모두가 읽고 고칩니다. 혼자 잘하는 것보다 같이 잘하는 것."], ["정직", "모르는 것은 모른다고 말하고, 숫자로 확인한 뒤 결정합니다."], ["고객 먼저", "가맹점과 이용자가 겪는 1초의 지연도 우리 문제로 봅니다."], ["성장", "새로운 기술을 써 볼 시간과 실패해도 되는 환경을 만듭니다."]];
const HISTORY = [["2018", "설립 · 결제 게이트웨이 페이토킷 출시"], ["2020", "정산온·톡허브 출시, 가맹점 1만 곳"], ["2022", "시리즈 B 투자 유치, 사내 플랫폼팀 신설"], ["2024", "운영 서비스 20개, 하루 요청 3천만 건 돌파"], ["2026", "AI 추천(필터)·이상거래 탐지(가디언) 정식 출시"]];
const BENEFITS = [["🕘", "일하는 방식", ["8~11시 자율 출근, 코어 타임 11~16시", "주 2회 재택 근무", "3년마다 2주 리프레시 휴가 + 휴가비 100만 원"]], ["🏅", "보상", ["연 1회 연봉 협상, 반기 성과금", "입사 시 스톡옵션 부여", "추천 입사 시 보상금 300만 원"]], ["📚", "성장", ["교육·도서·컨퍼런스 연 200만 원", "사내 기술 세미나·스터디 지원", "해외 컨퍼런스 연 1회 참가 지원"]],
  ["🩺", "건강", ["본인·가족 종합 검진", "단체 상해·실손 보험", "전문 심리 상담 연 6회"]], ["🍱", "생활", ["점심 식대 지원, 간식·커피 무제한", "원하는 노트북과 모니터 2대", "통신비 월 5만 원"]], ["👨‍👩‍👧", "가족", ["경조사 휴가·경조금", "출산 축하금, 육아기 단축 근무", "자녀 학자금 지원"]]];
const STEPS = [["서류 전형", "이력서로 직무 적합도를 봅니다. 결과는 서류 발표일에 안내합니다."], ["코딩 테스트", "알고리즘 3문제. 결과의 약점 요약이 면접 질문에 쓰입니다."], ["AI 화상면접", "10문항, 약 30분. 답변에 따라 더 깊이 묻거나 한 번 더 묻습니다."], ["최종 발표", "2차 결과를 담당관이 확인한 뒤 채용 사이트에서 안내합니다."]];
const FAQS = [["AI 화상면접 영상이 저장되나요?", "영상과 얼굴 사진은 저장하지 않습니다. 답변 음성은 글로 바꾼 직후 삭제하고, 얼굴로 나이·성별·인종을 추정하지 않습니다."],
  ["면접 점수를 볼 수 있나요?", "점수와 AI의 판단 내용은 지원자에게 공개되지 않습니다. 전형 단계마다 담당관이 결정한 뒤 결과를 안내합니다."],
  ["응시 중 문제가 생기면요?", "응시 화면의 '문의하기'로 알려 주세요. 마이크 점검에 정해진 횟수만큼 실패하면 글로 답할 수 있습니다."],
  ["준비물이 있나요?", "크롬 브라우저, 카메라와 마이크가 있는 PC, 조용한 환경이 필요합니다. 응시 링크는 1차 합격 후 메일로 보내 드립니다."],
  ["여러 공고에 동시에 지원할 수 있나요?", "같은 공고에는 한 번만 지원할 수 있습니다. 접수 마감 전까지는 지원서를 수정할 수 있습니다."]];
async function home() {
  const ps = (await api("/api/postings?all=1")).items || [];
  const order = {open: 0, upcoming: 1, screening: 2};
  const cur = ps.filter(p => p.phase in order).sort((a, b) => order[a.phase] - order[b.phase] || String(a.apply_until || "9").localeCompare(String(b.apply_until || "9")));
  const past = ps.filter(p => p.phase === "past"), shown = cur.slice(0, homeShown), left = cur.length - shown.length;
  $app.innerHTML = `<section class="hm-hero"><div class="hm-in"><div class="hm-hero-l"><span class="hm-chip">정돌 테크 채용 · 2026 하반기</span>
      <h1>매일의 거래가 멈추지 않도록,<br>새벽에도 깨어 있는<br>소프트웨어를 만듭니다</h1><p>결제·정산·검색·인증까지 하루 3,200만 건의 요청을 받는 서비스를 함께 키울 동료를 찾습니다.</p>
      <div class="hm-cta"><button class="white" data-sec="careers">채용 공고 보기</button><button class="ghost" data-sec="about">회사 알아보기</button></div></div>
      <div class="hm-stats">${[["2018", "설립"], ["184명", "구성원 · 개발 112명"], ["3,200만 건", "하루 처리 요청"], ["99.98%", "결제 서비스 가용성"]].map(([a, b]) => `<div><b>${a}</b><span>${b}</span></div>`).join("")}</div></div></section>
    <section class="hm-sec" id="about"><div class="hm-in"><div class="eyebrow">ABOUT</div><h2>모든 거래가 멈추지 않는 세상</h2>
      <p class="lead">정돌 테크는 커머스·핀테크 회사가 쓰는 결제·정산·검색·인증 서비스 20개를 직접 만들고 운영합니다. 가맹점 3만 곳, 이용자 1,200만 명이 매일 우리 서비스를 거쳐 갑니다.</p>
      <div class="hm-3">${GOALS.map(([a, b, c]) => `<div class="hm-card"><small>${a}</small><h4>${b}</h4><p>${c}</p></div>`).join("")}</div>
      <div class="hm-2" style="margin-top:34px"><div><h4 class="hm-h4">우리가 일하는 방식</h4><ul class="ways">${WAYS.map(([a, b]) => `<li><b>${a}</b><span>${b}</span></li>`).join("")}</ul></div>
        <div><h4 class="hm-h4">걸어온 길</h4><ul class="hist">${HISTORY.map(([a, b]) => `<li><b>${a}</b><span>${b}</span></li>`).join("")}</ul></div></div></div></section>
    <section class="hm-sec alt" id="benefits"><div class="hm-in"><div class="eyebrow">BENEFITS</div><h2>일에 집중할 수 있도록</h2><p class="lead">좋은 소프트웨어는 충분히 쉬고 배우는 사람이 만든다고 믿습니다.</p>
      <div class="hm-3">${BENEFITS.map(([i, t, l]) => `<div class="hm-card"><div class="ico">${i}</div><h4>${t}</h4><ul class="bl">${l.map(x => `<li>${x}</li>`).join("")}</ul></div>`).join("")}</div></div></section>
    <section class="hm-sec" id="careers"><div class="hm-in"><div class="eyebrow">CAREERS</div><h2>채용 공고</h2><p class="lead">지금 진행 중인 공고입니다. 같은 공고에는 한 번만 지원할 수 있고, 접수 마감 전까지 지원서를 수정할 수 있습니다.</p>
      <div class="hm-2 jobs">${shown.map(jobCard).join("") || '<div class="mute">진행 중인 공고가 없습니다.</div>'}</div>
      ${left > 0 ? `<p style="text-align:center;margin-top:18px"><button id="more">더보기 (${left}개 남음)</button></p>` : ""}
      ${past.length ? `<div class="pastbar"><a href="#" id="pasttog">지난 공고 ${past.length}개 ${pastOpen ? "접기 ▲" : "보기 ▼"}</a></div>${pastOpen ? `<div class="hm-2 jobs">${past.slice(0, 20).map(jobCard).join("")}</div>${past.length > 20 ? `<div class="mute" style="text-align:center">최근 20개만 보여 드립니다.</div>` : ""}` : ""}` : ""}</div></section>
    <section class="hm-sec alt" id="process"><div class="hm-in"><div class="eyebrow">PROCESS</div><h2>채용 절차</h2>
      <div class="hm-4">${STEPS.map(([a, b], i) => `<div class="hm-card"><div class="num">${i + 1}</div><h4>${a}</h4><p>${b}</p></div>`).join("")}</div>
      <div class="hm-note">🔒 AI 화상면접은 영상을 저장하지 않습니다. 답변 음성은 텍스트로 바꾼 뒤 바로 지우고, 평가에는 이름·학교·연락처 같은 개인정보를 가린 내용만 씁니다.</div></div></section>
    <section class="hm-sec" id="faq"><div class="hm-in"><div class="eyebrow">FAQ</div><h2>자주 묻는 질문</h2>
      <div class="faqbox">${FAQS.map(([q, a]) => `<details><summary>${q}</summary><p>${a}</p></details>`).join("")}</div></div></section>
    <section class="hm-band"><div class="hm-in row"><div><h3>정돌 테크와 함께 열 동료를 기다립니다</h3><span>지금 지원하고, 지원 현황에서 진행 상황을 확인하세요.</span></div><span style="flex:1"></span>
      ${ACC.logged_in ? '<a href="#/status"><button class="orange">내 지원 현황</button></a>' : '<a href="#/signup"><button class="orange">회원가입</button></a><a href="#/login"><button class="ghost">내 지원 현황</button></a>'}</div></section>
    <footer class="hm-foot"><div class="hm-in"><div>© 2026 정돌 테크 (가상 회사 · 개발 시험용) &nbsp;·&nbsp; 채용 담당 정돌 테크 채용팀 · 02-000-0000 · recruit@jeongdol.example (평일 09:00~18:00)</div>
      <div class="mute">AI 화상면접은 영상을 저장하지 않고, 답변 음성은 텍스트로 바꾼 뒤 지웁니다.</div></div></footer>`;
  const more = document.getElementById("more"); if (more) more.onclick = () => { homeShown += HOME_STEP; home(); };
  const pt = document.getElementById("pasttog"); if (pt) pt.onclick = e => { e.preventDefault(); pastOpen = !pastOpen; home(); };
}

// ───────────────── CAN-005 지원서 · 제출 완료 ─────────────────
const nowKo = () => new Date().toLocaleString("ko-KR");
const storeGet = k => { try { return localStorage.getItem(k); } catch (e) { return null; } }, storeSet = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { } }, storeDel = k => { try { localStorage.removeItem(k); } catch (e) { } };
const MEMBER_PII = f => ({...f, pii: {...(f.pii || {}), name: ACC.name, phone: ACC.phone, email: ACC.email}});          // 이름·연락처·이메일은 회원 정보를 쓴다
async function apply(code) {
  if (ACC.apply_requires_login && !ACC.logged_in) { location.hash = "#/login?next=" + encodeURIComponent("#/apply/" + code); return; }
  if (ACC.logged_in && ACC.needs_phone) { location.hash = "#/phone?next=" + encodeURIComponent("#/apply/" + code); return; }
  const ps = (await api("/api/postings?all=1")).items || [], p = ps.find(x => x.posting_code === code) || {};
  const draftKey = `rf_draft:${ACC.email || "guest"}:${code}`, draft = (() => { try { return JSON.parse(storeGet(draftKey) || "null"); } catch (e) { return null; } })();
  const first = MEMBER_PII(draft && draft.form ? draft.form : {educations: [{}], careers: [{}], skills: [{}], projects: [{}]});
  const dl = p.apply_until ? new Date(p.apply_until).toLocaleString("ko-KR") : "";
  $app.innerHTML = `<div class="wrap apply"><div class="eyebrow">지원서 작성</div><h1 class="ap-title">${esc(p.title || code)}</h1>
    <div class="mute">${dl ? `접수 마감 ${esc(dl)} · ` : ""}이름·연락처·이메일은 회원 정보가 들어갑니다${ACC.logged_in ? ` (${esc(ACC.name)} · ${esc(ACC.email)})` : ""}</div>
    <div class="mute" style="font-size:13px"><span class="rq">*</span> 표시는 필수 항목입니다. 다 쓰지 못했으면 아래 임시저장으로 남겨 두고 나중에 이어 쓸 수 있습니다.</div>
    ${(p.req_titles || []).length ? `<div class="mute" style="font-size:13px;margin:6px 0">필수: ${esc(p.req_titles.join(", "))}.${(p.pref_titles || []).length ? " 우대: " + esc(p.pref_titles.join(", ")) + "." : ""}</div>` : ""}
    <div id="pf"></div><div id="rf"></div>
    <div class="rf-card"><div class="rf-h"><b>외부 AI 처리 동의</b><span class="mute">필수 · 거부하면 제출·응시할 수 없습니다</span></div>
      <p class="mute" style="margin:6px 0">서류 평가와 2차 AI 면접은 이름·학교·연락처 등을 가린 내용을 국외 AI 서비스(Anthropic 등)로 보내 처리합니다. 사내 보안 문서가 들어간 처리는 국외로 보내지 않습니다. <span class="rq">*</span></p>
      <div class="rf-radio" id="consent"><label><input type="radio" name="c" value="1"> 동의합니다</label> <label><input type="radio" name="c" value="0"> 동의하지 않습니다</label></div><div id="cerr"></div></div>
    <div id="out"></div>
    <div class="rf-actions"><span class="mute" id="draftst">${draft && draft.at ? "임시저장 " + esc(draft.at) : ""}</span><a href="#/"><button type="button">취소</button></a><button type="button" id="draft">임시저장</button><button type="button" class="primary" id="go">지원서 제출</button></div></div>`;
  let get = resumeForm(document.getElementById("rf"), first);
  pdfPrefill(document.getElementById("pf"), f => { get = resumeForm(document.getElementById("rf"), MEMBER_PII(f)); });
  let autoT = null;                                                       // 입력이 멈추고 1.5초 뒤 자동 임시저장(창을 나갔다 와도 내용이 남게)
  const autoSave = () => { clearTimeout(autoT); autoT = setTimeout(() => { try { const at = nowKo(); storeSet(draftKey, JSON.stringify({form: get(), at})); const el = document.getElementById("draftst"); if (el) el.textContent = "자동 저장 " + at; } catch (e) { } }, 1500); };
  const rfBox = document.getElementById("rf"); rfBox.addEventListener("input", autoSave); rfBox.addEventListener("change", autoSave);
  document.getElementById("draft").onclick = () => {
    const at = nowKo(); storeSet(draftKey, JSON.stringify({form: get(), at}));
    document.getElementById("draftst").textContent = "임시저장 " + at;
    document.getElementById("out").innerHTML = '<div class="msg ok">임시저장했습니다. 이 브라우저에서 같은 계정으로 다시 열면 이어서 쓸 수 있습니다.</div>';
  };
  document.getElementById("go").onclick = async () => {
    const out = document.getElementById("out"), btn = document.getElementById("go"), c = document.querySelector('input[name=c]:checked'), cerr = document.getElementById("cerr");
    cerr.innerHTML = "";
    const miss = get.required(), bad = get.errors();
    if (miss.length || bad.length) { out.innerHTML = `<div class="msg bad">${miss.length ? `필수 항목을 입력해 주세요: ${esc(miss.join(", "))}.` : ""}${bad.length ? `<br>${bad.map(esc).join("<br>")}` : ""}</div>`; out.scrollIntoView({behavior: "smooth", block: "center"}); return; }
    if (!c || c.value !== "1") { document.getElementById("consent").classList.add("bad"); cerr.innerHTML = '<div class="msg bad">외부 AI 처리에 동의하지 않으면 지원서를 제출할 수 없습니다.</div>'; cerr.scrollIntoView({behavior: "smooth", block: "center"}); return; }
    document.getElementById("consent").classList.remove("bad");
    out.innerHTML = '<div class="msg">제출하는 중입니다…</div>'; btn.disabled = true;
    try {
      const r = await api("/api/apply/form", {method: "POST", body: {posting_code: code, form: get(), consent_overseas: true}});
      if (r.application_id && !r.blocked) { storeDel(draftKey); applyDone(); return; }
      const E = {POSTING_NOT_OPEN: "접수 중인 공고가 아닙니다.", DUPLICATE_APPLICATION: "이미 이 공고에 지원하셨습니다. 같은 공고에는 한 번만 지원할 수 있습니다.", LOGIN_REQUIRED: "로그인이 필요합니다.", PHONE_REQUIRED: "휴대폰 번호를 먼저 입력해 주세요.", ...RF_ERR};
      out.innerHTML = `<div class="msg bad">${r.error ? esc(E[r.error] || r.detail || r.error) : "보완이 필요한 항목이 있습니다. 확인 후 다시 제출해 주세요."}</div>${issues(r.issues)}`;
    } catch (e) { out.innerHTML = `<div class="msg bad">${esc(e.message)}</div>`; }
    btn.disabled = false;
  };
}
function applyDone() {
  $app.innerHTML = `<div class="wrap"><div class="card" style="text-align:center;padding:40px"><div style="font-size:42px">✓</div><h2>지원서가 접수되었습니다</h2>
    <p class="mute">서류 심사 중입니다. 접수 마감 후 담당관이 서류를 확인하고 결과를 안내합니다. 1차 합격자에게는 응시 링크가 발송됩니다.<br>점수와 AI의 판단은 지원자에게 공개되지 않습니다.</p><p><a href="#/"><button class="primary">채용 홈으로</button></a></p></div></div>`;
}
const issues = l => (l && l.length) ? `<table><tr><th>항목</th><th>코드</th><th>구분</th></tr>${l.map(i => `<tr><td>${esc(i.field)}</td><td>${esc(i.code)}</td><td>${esc(i.level)}</td></tr>`).join("")}</table>` : "";

// ───────────────── 응시: 안내 → 코딩 → 점검 → 면접 안내 → 면접 → 완료 ─────────────────
async function examPage(token) {
  if (token) { history.replaceState(null, "", "#/exam"); await openExam(token); return; }
  if (ex) return step();
  $app.innerHTML = `<div class="wrap"><div class="card"><h2>응시</h2><p class="mute">1차 합격 후 받으신 응시 링크로 들어오면 자동으로 시작됩니다. 링크가 없으면 토큰을 붙여 넣으세요.</p>
    <p><input type="password" id="t" placeholder="응시 토큰"></p><p><button class="primary" id="go">시작</button></p><div id="out"></div></div></div>`;
  document.getElementById("go").onclick = () => openExam(document.getElementById("t").value.trim());
}
async function openExam(token) {
  try {
    const r = await api("/api/exam/open", {method: "POST", body: {token}});
    if (r.error === "EXAM_NOT_YET" || r.error === "EXAM_TOO_LATE") {                // 링크는 사용 처리되지 않았다. 같은 링크로 나중에 다시 들어오면 된다
      const t = iso => iso ? new Date(iso).toLocaleString("ko-KR") : "-";
      $app.innerHTML = `<div class="wrap"><div class="card"><h2>${r.error === "EXAM_NOT_YET" ? "지금은 응시 기간이 아닙니다" : "응시를 시작할 수 있는 시간이 지났습니다"}</h2>
        ${r.error === "EXAM_NOT_YET" ? `<p>응시 시작 시각: <b>${esc(t(r.start_at))}</b></p><p class="mute">받으신 링크는 그대로 유효합니다. 시작 시각 이후에 같은 링크로 다시 접속해 주세요.</p>`
          : `<p>마지막 시작 시각: <b>${esc(t(r.last_start_at))}</b></p><p class="mute">남은 시간 안에 응시를 끝낼 수 없어 시작할 수 없습니다. 문의가 있으면 담당자에게 연락해 주세요.</p>`}
        <p><a href="#/"><button>채용 홈으로</button></a></p></div></div>`; return;
    }
    ex = {app: r.application_id, token, step: r.resumed === "interview" ? "precheck" : "guide", slot: 1, maxSlot: 2, codes: {}, notes: {}, tries: 0};   // 면접 중 창을 닫고 다시 온 경우: 장치 점검부터 다시, 면접은 대기 중인 질문부터 이어진다
    saveEx(); step();
  } catch (e) { $app.innerHTML = `<div class="wrap"><div class="msg bad">응시 링크가 맞지 않거나 기한이 지났습니다. (${esc(e.message)})</div></div>`; }
}
function step() { clearTimers(); if (ex.step === "done") stopHeartbeat(); else if (!hb) startHeartbeat(); ({guide, coding: () => coding(ex.slot), codesum: codingResult, precheck, ready, live, done}[ex.step] || guide)(); }
const goStep = s => { ex.step = s; saveEx(); step(); };
const NAV = cur => `<div class="stepper">${[["guide", "안내"], ["coding", "코딩"], ["precheck", "장치 점검"], ["ready", "면접 안내"], ["live", "화상면접"]].map(([k, n]) => `<span class="${k === cur ? "on" : ""}">${n}</span>`).join("<i>›</i>")}</div>`;

// ── CAN-008 응시 안내
async function guide() {
  ex.info = await api(`/api/exam/${ex.app}/info`, {exam: true}); saveEx();
  const i = ex.info;
  $app.innerHTML = `<div class="wrap">${NAV("guide")}<div class="card"><h2>응시 안내</h2>
    <p>한 번의 접속으로 <b>코딩 테스트 → 장치 점검 → 면접 안내 → AI 화상면접 → 완료</b>가 이어집니다. 응시는 지원 건당 1회이고, 안내된 응시 기간 안에서만 응시할 수 있습니다.</p>
    <h3>코딩 테스트</h3><ul>
      <li>3문항, 제한 시간 <b>${esc(i.coding_minutes)}분</b>. 1번은 알고리즘, 2번은 응용 문제입니다. 3번은 1·2번 결과로 즉석 출제되며, 준비(1~3분)하는 동안 시간은 줄지 않습니다.</li>
      <li>언어는 <b>${(i.coding_langs || ["python", "java"]).map(l => l === "java" ? "Java 17" : "Python 3").join(" 또는 ")}</b>입니다. Java는 <code>Main</code> 클래스(표준 입출력) 또는 <code>Solution</code> 클래스(함수형 문제)를 사용하고, Python은 재귀 한도가 넉넉히 열려 있습니다.</li>
      <li><b>예제 실행은 채점에 반영되지 않습니다.</b> 제출하면 테스트 케이스 100개(입력 크기별 5그룹)로 채점하며, 다시 제출할 수 있고 <b>마지막 제출이 반영</b>됩니다. 비공개 케이스의 입력과 정답은 보여 드리지 않고, 통과 수와 그룹별 통과만 보여 드립니다(등급·점수·정답은 공개하지 않습니다).</li>
      <li>코드 설명(선택): 화상 면접 난이도 판정에 참고되며, 쓰지 않으면 코드만으로 판단합니다. 점수에는 반영되지 않습니다.</li>
      <li>시간이 끝나면 마지막으로 저장된 코드가 자동 제출되고 화면이 잠깁니다. 새로고침해도 같은 문제와 남은 시간으로 이어집니다.</li></ul>
    <h3>AI 활용 안내</h3><ul>
      <li>AI는 질문을 만들고 답변을 정리합니다. <b>합격 결정은 담당관이 합니다.</b> 주요 평가 기준은 코딩 통과 수와 화상 면접 기술 답변입니다.</li>
      <li>AI에는 이름·학교·연락처·주소 등 개인정보를 가려서 보냅니다. 불합격·불참 기록은 ${esc(i.retain_days)}일 뒤 파기됩니다.</li></ul>
    <h3>AI 화상면접</h3><ul>
      <li class="warn-li"><b>주의:</b> 면접 도중 창을 닫았다면 같은 응시 링크로 <b>${esc(i.reenter_max ?? 1)}번만</b> 다시 들어올 수 있습니다. 하던 질문은 처음부터 다시 시작합니다.</li>
      <li>질문은 ${esc(i.max_items)}개입니다. 질문마다 생각 시간(1·2번 ${esc(i.timing.prep_nontech_s)}초, 3번부터 ${esc(i.timing.prep_tech_s)}초)이 있고, 답변은 최대 ${esc(i.timing.record_max_s)}초입니다.</li>
      <li>카메라와 마이크를 사용합니다. 영상과 얼굴 사진은 저장하지 않고, 음성은 글로 바꾼 직후 삭제합니다. 인식된 글은 확인하고 오인식을 고칠 수 있습니다.</li>
      <li>장치 점검에서 카메라는 정상인데 마이크만 3회 실패하면 <b>글로 답하기</b>로 진행할 수 있습니다(승인은 필요하지 않습니다).</li></ul>
    <p><button class="primary" id="go">코딩 테스트 시작</button></p></div></div>`;
  document.getElementById("go").onclick = async () => { await syncTimer(true); goStep("coding"); };
}

// ── CAN-010 코딩 테스트
const STARTER = {python: "import sys\n\n\ndef main():\n    data = sys.stdin.read().split()\n    # 여기에 풀이를 작성하세요\n\n\nmain()\n",
  java: "import java.util.*;\n\npublic class Main {\n    public static void main(String[] args) {\n        Scanner sc = new Scanner(System.in);\n        // 여기에 풀이를 작성하세요\n    }\n}\n"};
const nowS = () => Date.now() + (ex.srvOffset || 0);                                   // 서버 시계로 보정한 현재 시각(내 PC 시계가 틀려도 같은 남은 시간)
async function syncTimer(start) {                                                    // 코딩 타이머는 서버가 기준이다(탭을 닫았다 다시 들어와도 처음부터 다시 시작하지 않는다)
  const t = await api(`/api/exam/${ex.app}/timer${start ? "/start" : ""}`, {method: start ? "POST" : "GET", exam: true});
  ex.srvOffset = t.now_ms - Date.now(); ex.codingStart = t.start_ms; ex.paused = t.paused_ms || 0; ex.pauseStart = t.pause_ms || null; saveEx();
}
const codingLeft = () => ex.info.coding_minutes * 60000 - (nowS() - ex.codingStart - (ex.paused || 0) - (ex.pauseStart ? nowS() - ex.pauseStart : 0));
const MODE_KO = {stdin: "표준 입출력", func: "solution 함수"};
const NOTE_GUIDE = "코드 설명(선택): 화상 면접 난이도 판정에 참고되며, 쓰지 않으면 코드만으로 판단합니다. 점수에는 반영되지 않습니다.";      // 화면정의서 CAN-008 고정 문구
const VERDICT_KO = {AC: "통과", WA: "오답", TLE: "시간 초과", RE: "실행 오류", CE: "컴파일 오류"};
const limitText = l => !l ? "-" : typeof l === "number" ? `${l / 1000}초` : Object.entries(l).map(([k, v]) => `${k === "java" ? "Java" : "Python"} ${v / 1000}초`).join(" · ");   // 제한 시간은 언어별 값
const sampleText = (s, mode) => s.input ?? (s.args ? JSON.stringify(s.args) : "");
const rich = t => String(t || "").trim().split(/\n{2,}/).filter(Boolean).map(par => {                      // 빈 줄은 문단, "- " 로 시작하는 줄 묶음은 목록으로 보여 준다(지문 글은 그대로, 모양만 바꾼다)
  const ls = par.split("\n");
  return ls.every(l => /^\s*[-•]\s+/.test(l)) ? `<ul>${ls.map(l => `<li>${esc(l.replace(/^\s*[-•]\s+/, ""))}</li>`).join("")}</ul>` : `<p>${ls.map(l => esc(l)).join("<br>")}</p>`;
}).join("");
async function coding(slot) {
  slot = slot || ex.slot || 1; ex.slot = slot; ex.codes = ex.codes || {}; ex.maxSlot = ex.maxSlot || 2; ex.submitted = ex.submitted || {};
  if (!ex.info) ex.info = await api(`/api/exam/${ex.app}/info`, {exam: true});
  await syncTimer(true);                                                                 // 이미 시작했으면 서버의 시작 시각 그대로(처음 한 번만 기록)
  const p = await api(`/api/exam/${ex.app}/problem/${slot}`, {exam: true});
  let restored = false;
  if (ex.codes[slot] === undefined) {                                  // 탭을 닫았다 다시 들어온 경우: 서버에 임시 보관된 초안으로 되살린다
    const d = await api(`/api/exam/${ex.app}/draft/${slot}`, {exam: true}).catch(() => null);
    if (d && d.code != null) { ex.codes[slot] = d.code; if (d.lang) ex.lang = d.lang; ex.notes = ex.notes || {}; if (d.note) ex.notes[slot] = d.note; saveEx(); restored = true; }
  }
  const allowed = ex.info.coding_langs || ["python", "java"];
  const lang = allowed.includes(ex.lang) ? ex.lang : allowed[0]; ex.lang = lang; const code = ex.codes[slot] ?? STARTER[lang];            // 공고가 허용한 언어만(0039)
  const steps = ["안내", "1번", "2번", "3번", "결과"], now = slot;                                  // 상단 단계(안내·1번·2번·3번·결과)
  $app.innerHTML = `<div class="coding"><div class="left"><div class="tabs row"><span class="logo"></span><b>코딩 테스트</b>
      ${[1, 2, 3].map(n => `<button class="${n === slot ? "on" : (n > ex.maxSlot ? "lock" : "")}" data-s="${n}" ${n > ex.maxSlot ? "disabled" : ""}>${n}번</button>`).join("")}
      <span style="flex:1"></span><span class="timer" id="timer">--:--</span></div>
    <div class="stepper">${steps.map((n, i) => `<span class="${i === now ? "on" : ""}" style="${i < now ? "opacity:.5" : ""}">${n}</span>`).join("›")}</div>
    <div class="prob"><h2 class="prob-title">${esc(p.title || slot + "번")}</h2>
      <div class="prob-meta"><span>${esc(MODE_KO[p.mode] || p.mode || "")}</span><span>케이스당 제한 시간 ${limitText(p.limit_ms)}</span></div>
      <section class="prob-sec"><h3>문제</h3><div class="prob-body">${rich(p.statement)}</div></section>
      ${p["입력"] ? `<section class="prob-sec"><h3>입력</h3><div class="prob-body">${rich(p["입력"])}</div></section>` : ""}
      ${p["출력"] ? `<section class="prob-sec"><h3>출력</h3><div class="prob-body">${rich(p["출력"])}</div></section>` : ""}
      ${p["제약"] ? `<section class="prob-sec"><h3>제약</h3><div class="prob-body">${rich(Array.isArray(p["제약"]) ? p["제약"].map(x => "- " + x).join("\n") : p["제약"])}</div></section>` : ""}
      <section class="prob-sec"><h3>예제</h3>${(p["예시"] || []).map((s, i) => `<div class="ex"><div class="ex-h">예제 ${i + 1}</div><div class="ex-grid"><div><div class="ex-l">입력</div><pre>${esc(sampleText(s))}</pre></div><div><div class="ex-l">출력</div><pre>${esc(s.output)}</pre></div></div></div>`).join("")}</section></div></div>
    <div class="right"><div class="row" style="padding:10px 14px;border-bottom:1px solid var(--line);background:#fff;flex-wrap:wrap"><select id="lang" style="width:auto">${(ex.info.coding_langs || ["python", "java"]).map(l => `<option value="${l}">${l === "java" ? "Java 17" : "Python 3"}</option>`).join("")}</select>
      <button id="reset">코드 초기화</button><span class="mute">제출은 몇 번이든 가능 · 마지막 제출이 반영 · 코드는 자동 저장</span><span id="draftst" class="mute"></span><span style="flex:1"></span>${TEST ? '<button id="model">모범 답안 채우기</button>' : ""}<button id="run">예제 실행 (Ctrl+Enter)</button><button class="primary" id="submit">제출</button></div>
      <div class="editor"><div class="gutter" id="gut"></div><textarea id="code" spellcheck="false">${esc(code)}</textarea></div>
      <div class="result" id="runres" style="display:none"></div>
      <div class="result" id="res"><b>제출 결과</b><div class="mute">아직 제출하지 않았습니다.</div></div>
      <div class="note"><div class="mute">${esc(NOTE_GUIDE)} <span id="notecnt" style="float:right"></span></div><textarea id="note" maxlength="1500" placeholder="어떻게 풀었는지 적어 주세요 (최대 1500자)">${esc(ex.notes?.[slot] || "")}</textarea></div>
      <div class="row" style="padding:10px 14px;background:#fff;justify-content:flex-end"><button class="primary" id="next">${slot < 3 ? "다음 문제 (1·2번 끝내고 3번으로)" : "제출 마치고 결과 보기"}</button></div></div></div>`;
  document.getElementById("lang").value = lang;
  const ta = document.getElementById("code"), gut = document.getElementById("gut"), note = document.getElementById("note"), cnt = document.getElementById("notecnt");
  const lines = () => { gut.textContent = ta.value.split("\n").map((_, i) => i + 1).join("\n"); gut.scrollTop = ta.scrollTop; }; lines();
  const counter = () => cnt.textContent = `${note.value.length}/1500`; counter();
  let dt = null; const draftSt = m => { const e = document.getElementById("draftst"); if (e) e.textContent = m; };
  const saveDraft = () => { clearTimeout(dt); dt = setTimeout(async () => { try { await api(`/api/exam/${ex.app}/draft/${slot}`, {method: "PUT", exam: true, body: {code: ta.value, lang: document.getElementById("lang")?.value || ex.lang || "", note: note.value}}); draftSt(" · 저장됨 " + new Date().toLocaleTimeString("ko-KR", {hour: "2-digit", minute: "2-digit", second: "2-digit"})); } catch (e) { draftSt(" · 저장 실패(다시 시도합니다)"); } }, 1500); };
  if (restored) draftSt(" · 이전에 작성하던 코드를 불러왔습니다");
  ta.oninput = () => { ex.codes[slot] = ta.value; saveEx(); lines(); saveDraft(); }; ta.onscroll = () => gut.scrollTop = ta.scrollTop;
  note.oninput = () => { ex.notes = ex.notes || {}; ex.notes[slot] = note.value; saveEx(); counter(); saveDraft(); };
  ta.onkeydown = e => {
    if (e.key === "Tab") { e.preventDefault(); const s = ta.selectionStart; ta.setRangeText("    ", s, ta.selectionEnd, "end"); ta.oninput(); }
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); runSamples(); }                  // 예제 실행 단축키
  };
  document.getElementById("lang").onchange = e => { ex.lang = e.target.value; if (!ex.codes[slot]) ta.value = STARTER[ex.lang]; saveEx(); lines(); };
  document.getElementById("reset").onclick = () => { if (!confirm("작성한 코드를 지우고 처음 상태로 되돌립니다.")) return; ta.value = STARTER[document.getElementById("lang").value]; ex.codes[slot] = ta.value; saveEx(); lines(); };
  document.querySelectorAll(".tabs button[data-s]").forEach(b => b.onclick = () => { ex.slot = +b.dataset.s; saveEx(); coding(+b.dataset.s); });
  if (TEST) document.getElementById("model").onclick = async () => { const m = await api(`/api/test/model-answer/${ex.app}/${slot}`, {exam: true}); if (m.code) { ta.value = m.code; ex.codes[slot] = m.code; document.getElementById("lang").value = "python"; ex.lang = "python"; saveEx(); lines(); } };
  const busy = b => { ["run", "submit", "next"].forEach(id => { const el = document.getElementById(id); if (el) el.disabled = b; }); };
  const runSamples = async () => {                                                                           // 예제 실행: 채점에 반영되지 않는다
    const box = document.getElementById("runres"); box.style.display = ""; box.innerHTML = "<b>예제 실행 중…</b>"; busy(true);
    try {
      const r = await api(`/api/exam/${ex.app}/run`, {method: "POST", exam: true, body: {slot, lang: document.getElementById("lang").value, code: ta.value}});
      if (r.error) { box.innerHTML = `<div class="msg bad">${esc(r.detail || r.error)}</div>`; }
      else box.innerHTML = `<b>예제 실행 결과</b> <span class="mute">(채점에 반영되지 않습니다)</span>${r.cases.map((c, i) => `<div class="mute" style="margin-top:6px">예제 ${i + 1} · <b style="color:${c.verdict === "AC" ? "var(--ok)" : "var(--bad)"}">${esc(VERDICT_KO[c.verdict] || c.verdict)}</b></div>
        <div class="sample"><pre>입력\n${esc(c.input)}</pre><pre>기대 출력\n${esc(c.expected)}\n\n내 출력\n${esc(c.output)}${c.error ? "\n\n" + esc(c.error) : ""}</pre></div>`).join("")}`;
    } catch (e) { box.innerHTML = `<div class="msg bad">${esc(e.message)}</div>`; }
    busy(false);
    box.scrollIntoView({behavior: "smooth", block: "nearest"});                                               // 결과가 아래에 나오면 보이는 자리로 내려가 준다(코드 칸은 줄어들지 않는다)
  };
  document.getElementById("run").onclick = runSamples;
  const submit = async () => {                                                                               // 제출: 케이스가 끝날 때마다 네모 칸이 판정 색으로 채워진다(n/100)
    const res = document.getElementById("res"); busy(true);
    ex.notes = ex.notes || {}; ex.notes[slot] = note.value; saveEx();
    res.innerHTML = '<b>채점 중…</b> <span id="gc" class="mute"></span><div class="meter"><div id="gbar" style="width:0"></div></div><div class="squares" id="sq"></div>';
    let total = 0, doneN = 0, fin = null;
    try {
      const resp = await fetch(`/api/exam/${ex.app}/submit-stream`, {method: "POST", headers: {"Content-Type": "application/json", "X-Invite-Token": ex.token},
        body: JSON.stringify({slot, lang: document.getElementById("lang").value, code: ta.value, note: ex.notes[slot]})});
      if (!resp.ok && !resp.body) throw new Error("채점하지 못했습니다");
      const reader = resp.body.getReader(), dec = new TextDecoder(); let buf = "";
      const sq = () => document.getElementById("sq");
      const onLine = o => {
        if (o.total != null) { total = o.total; sq().innerHTML = Array.from({length: total}, () => '<span class="sq"></span>').join(""); }
        else if (o.k != null) { const el = sq()?.children[o.k]; if (el) el.className = "sq " + o.v; doneN++; const gc = document.getElementById("gc"), gb = document.getElementById("gbar"); if (gc) gc.textContent = `${doneN}/${total}`; if (gb) gb.style.width = (100 * doneN / (total || 1)) + "%"; }
        else if (o.done) fin = o.done;
        else if (o.error) throw new Error(o.detail || o.error);
      };
      for (;;) {
        const {value, done} = await reader.read(); if (done) break;
        buf += dec.decode(value, {stream: true}); let i;
        while ((i = buf.indexOf("\n")) >= 0) { const ln = buf.slice(0, i).trim(); buf = buf.slice(i + 1); if (ln) onLine(JSON.parse(ln)); }
      }
      if (buf.trim()) onLine(JSON.parse(buf));
      if (!fin) throw new Error("채점 결과를 받지 못했습니다");
      ex.submitted[slot] = true; saveEx();
      const seq = []; fin.verdicts && [...fin.verdicts].forEach(ch => seq.push({A: "AC", W: "WA", T: "TLE", R: "RE", C: "CE"}[ch] || "WA"));
      res.innerHTML = `<b>제출 결과: 통과 ${fin.pass}/${fin.total}</b><div class="squares">${seq.map(k => `<span class="sq ${k}"></span>`).join("")}</div>
        <div class="mute">${(fin.groups || []).map((g, i) => `그룹 ${i + 1} ${esc(g.p ?? "")}/${esc(g.n ?? "")}`).join(" · ")}</div>${fin.error ? `<div class="msg bad">컴파일·실행 오류: ${esc(String(fin.error).split("\n")[0])}</div>` : ""}`;
    } catch (e) { res.innerHTML = `<div class="msg bad">${esc(e.message)}</div>`; }
    busy(false);
  };
  document.getElementById("submit").onclick = submit;
  document.getElementById("next").onclick = async () => {
    const miss = (slot < 3 ? [1, 2] : [3]).filter(n => !ex.submitted[n]);                                     // 미제출로 넘어가면 0점, 돌아올 수 없다는 확인
    const warn = miss.length ? `${miss.join("·")}번을 제출하지 않았습니다. 미제출은 0점이며 돌아올 수 없습니다. ` : "";
    if (slot < 3) { if (!confirm(warn + "1·2번을 끝내고 3번으로 넘어갑니다. 되돌릴 수 없습니다.")) return; }
    else if (!confirm(warn + "코딩 테스트를 끝내고 결과를 확인합니다.")) return;
    await finishCoding(slot);
  };
  const tick = async () => {                                                                                  // 남은 시간(10분 미만 빨강). 끝나면 마지막 저장 코드를 자동 제출하고 마무리
    const left = codingLeft(), el = document.getElementById("timer"); if (!el) return;
    el.textContent = "남은 시간 " + mmss(left); el.classList.toggle("red", left < RED_MS);
    if (left <= 0 && !ex.timeUp) { ex.timeUp = true; saveEx(); clearTimers(); el.textContent = "시간 종료"; await submit(); await finishCoding(slot, true); }
  };
  tick(); timers.push(setInterval(tick, 1000));
}
async function codingResult() {                                                                              // 코딩을 마친 뒤 결과 화면(CAN-010): 통과 수·그룹별·언어·제출 횟수. 등급·환산 점수·정답은 보이지 않는다
  const r = await api(`/api/exam/${ex.app}/coding-summary`, {exam: true});
  $app.innerHTML = `<div class="wrap">${NAV("coding")}<div class="card"><h2>코딩 테스트 결과</h2><p class="mute">코딩이 끝났습니다. 점수와 판정은 공개되지 않으며, 아래는 마지막 제출의 채점 케이스 통과 수입니다.</p>
    <table><tr><th>문항</th><th>언어</th><th>제출 횟수</th><th>통과 수</th><th>그룹별 통과</th></tr>${(r.items || []).map(x => `<tr><td>${x.slot}번</td><td>${x.submissions ? esc(x.language === "java" ? "Java 17" : "Python 3") : "-"}</td><td>${x.submissions}</td>
      <td>${x.submissions ? `${x.pass}/${x.total}` : "미제출 (0)"}</td><td>${x.submissions ? x.groups.map((g, i) => `그룹 ${i + 1} ${g.p}/${g.n}`).join(" · ") : "-"}</td></tr>`).join("")}</table>
    <p><button class="primary" id="go">장치 점검으로</button></p></div></div>`;
  document.getElementById("go").onclick = () => goStep("precheck");
}
async function finishCoding(slot, auto) {
  clearTimers();
  if (slot < 3 && (ex.maxSlot || 2) < 3) {
    await api(`/api/exam/${ex.app}/ct12-done`, {method: "POST", exam: true});
    await syncTimer();                                                          // 3번을 준비하는 동안 시간은 멈춘다(정지는 서버가 ct12-done 때 기록)
    $app.innerHTML = `<div class="wrap wait"><div class="spin"></div><h2>${auto ? "시간이 끝났습니다. 마무리하고 있습니다" : "3번 문제를 준비하고 있습니다"}</h2><div class="mute">1·2번 풀이를 바탕으로 문제를 만들고 검증합니다. 이 시간은 제한 시간에 포함되지 않습니다. 잠시만 기다려 주세요.</div></div>`;
    while (!(await api(`/api/exam/${ex.app}/ct3-status`, {exam: true})).ready) await sleep(2000);
    await syncTimer(); ex.maxSlot = 3; saveEx();                                  // 준비가 끝나면 서버가 멈춘 시간을 합산해 둔다
    if (!auto) return coding(3);
  }
  await api(`/api/exam/${ex.app}/ct3-done`, {method: "POST", exam: true});
  goStep("codesum");                                                                  // 결과 화면 → 장치 점검
}

// ── CAN-009 장치 점검·동의·본인 확인
const TEXT_MODE_MSG = `<div class="msg ok"><b>마이크만 사용할 수 없습니다.</b> 카메라는 정상이라 <b>글로 답하기</b>로 면접을 진행할 수 있습니다(승인은 필요하지 않습니다). 글 입력 칸에서는 붙여넣기를 할 수 없고 입력 시간이 기록됩니다. 담당관 화면에는 '글로 답함(마이크 불량)'으로 표시되며 점수·순위에는 반영되지 않습니다. 동의 항목을 확인하고 이어서 진행해 주세요.</div><div id="iq2"></div>`;
async function precheck() {
  ex.info = await api(`/api/exam/${ex.app}/info`, {exam: true});                  // 점검 상태(글로 답하기 허용 여부)는 서버 기록으로 판정되므로 매번 새로 읽는다
  const max = ex.info.device_tries, tries = ex.tries || 0;
  $app.innerHTML = `<div class="wrap">${NAV("precheck")}<div class="card"><h2>장치 점검 · 동의</h2>
    <p class="mute">코딩이 끝났습니다. 화상면접 직전에 한 번만 점검합니다(최대 ${esc(max)}회).</p>
    <div class="grid2"><div><video id="v" autoplay muted playsinline class="selfview"></video><div class="meter"><div id="lv"></div></div><div class="mute" id="mictxt">마이크 음량</div></div>
      <div><ul class="checks"><li id="k-chrome"><span>·</span> 브라우저 (Chrome)</li><li id="k-cam"><span>·</span> 카메라</li><li id="k-mic"><span>·</span> 마이크 음량 (3초간 말씀해 보세요)</li>
<li id="k-net"><span>·</span> 업로드 속도 <span class="mute" id="nettxt">점검 때 함께 확인합니다</span></li></ul>
        <p><button class="primary" id="run">${tries ? "다시 점검" : "점검 시작"}</button> <span class="mute" id="tries">${tries ? `실패 ${esc(tries)}/${esc(max)}회` : ""}</span></p><div id="chk"></div></div></div>
    <h3>동의</h3><div class="consents">
      <label><input type="checkbox" class="req" id="c-audio"> <b>(필수)</b> 답변 음성 녹음에 동의합니다 (글로 바꾼 직후 삭제)</label>
      <label><input type="checkbox" class="req" id="c-ai"> <b>(필수)</b> AI가 평가에 활용되는 것에 동의합니다 (최종 결정은 사람이 합니다)</label>
      <label><input type="checkbox" class="req" id="c-api"> <b>(필수)</b> 질문·답변을 가려서 국외(외부 API)로 전송하는 데 동의합니다</label>
      <label><input type="checkbox" id="c-affect"> (선택) 표정 참고 수치 분석에 동의합니다 (참고용, 점수·순위에 반영하지 않음)</label></div>
    <p><button class="primary" id="next" disabled>면접 안내로</button></p></div></div>`;
  let passed = !!ex.info.text_mode, stream = null;
  const mark = (id, ok, msg) => { const li = document.getElementById(id); li.className = ok ? "ok" : "bad"; li.firstElementChild.textContent = ok ? "✓" : "✗"; if (msg) li.title = msg; };
  const gate = () => { const reqs = [...document.querySelectorAll(".consents .req")].every(c => c.checked); document.getElementById("next").disabled = !(passed && reqs); };
  document.querySelectorAll(".consents input").forEach(c => c.onchange = gate);
  if (ex.info.text_mode) { document.getElementById("chk").innerHTML = TEXT_MODE_MSG; inquiryBox(document.getElementById("iq2"), {kind: "device", kinds: ["device", "other"], path: `/api/exam/${ex.app}/inquiries`, exam: true}); gate(); }
  document.getElementById("run").onclick = async () => {
    const run = document.getElementById("run"), chk = document.getElementById("chk"); run.disabled = true; chk.innerHTML = ""; passed = false; gate();
    const isChrome = /Chrome\//.test(navigator.userAgent); mark("k-chrome", isChrome);
    let cam = false, mic = false;
    try {
      stream = await navigator.mediaDevices.getUserMedia({video: true, audio: true});
      cam = stream.getVideoTracks().length > 0; document.getElementById("v").srcObject = stream; mark("k-cam", cam);
      const ac = new (window.AudioContext || window.webkitAudioContext)(), src = ac.createMediaStreamSource(stream), an = ac.createAnalyser(); an.fftSize = 512; src.connect(an);
      const buf = new Uint8Array(an.fftSize); let peak = 0; const t0 = Date.now();
      while (Date.now() - t0 < 3000) { an.getByteTimeDomainData(buf); let m = 0; buf.forEach(b => m = Math.max(m, Math.abs(b - 128) / 128)); peak = Math.max(peak, m); document.getElementById("lv").style.width = Math.min(100, m * 400) + "%"; await sleep(60); }
      mic = peak > 0.02; mark("k-mic", mic); document.getElementById("mictxt").textContent = mic ? "마이크 음량 확인됨" : "소리가 거의 들리지 않습니다";
      ac.close();
    } catch (e) { mark("k-cam", false, e.message); mark("k-mic", false, e.message); chk.innerHTML = `<div class="msg bad">카메라·마이크를 사용할 수 없습니다: ${esc(e.message)}. 브라우저 주소창에서 권한을 허용해 주세요. (스마트폰은 보안 연결(https)에서만 카메라를 쓸 수 있습니다.)</div>`; }
    try {                                                                              // 업로드 속도: 정해진 크기를 보내 걸린 시간으로 잰다(참고 표시, 합격·불합격 기준은 아님)
      const nb = ex.info.speed_test_bytes || 262144, t0 = performance.now();
      const nr = await fetch(`/api/exam/${ex.app}/speed-test`, {method: "POST", headers: {"X-Invite-Token": ex.token, "Content-Type": "application/octet-stream"}, body: new Uint8Array(nb)});
      if (!nr.ok) throw new Error(); const mbps = (nb * 8 / 1e6) / Math.max((performance.now() - t0) / 1000, 0.001);
      document.getElementById("nettxt").textContent = `약 ${mbps.toFixed(1)} Mbps`; mark("k-net", true);
    } catch (e) { document.getElementById("nettxt").textContent = "측정하지 못했습니다"; mark("k-net", false); }
    passed = isChrome && cam && mic;
    let dc = null; try { dc = await api(`/api/exam/${ex.app}/device-check`, {method: "POST", exam: true, body: {camera: cam, mic}}); } catch (e) { }   // 서버가 점검을 기록하고 판정한다
    if (!passed) {
      ex.tries = (ex.tries || 0) + 1; saveEx(); document.getElementById("tries").textContent = `실패 ${ex.tries}/${max}회`;
      if (ex.tries >= max) { chk.innerHTML = `<div class="msg bad"><b>점검에 ${esc(max)}회 실패했습니다.</b> 담당자에게 문의해 주세요. 장애가 해결되지 않으면 방문 면접 등 대체 방법을 안내합니다. 아래 문의하기로 상황을 알려 주세요.</div><div id="iq"></div>`; inquiryBox(document.getElementById("iq"), {kind: "device", kinds: ["device"], path: `/api/exam/${ex.app}/inquiries`, exam: true}); return; }
      chk.innerHTML += `<div class="msg bad">점검에 실패했습니다. 문제를 해결한 뒤 다시 점검해 주세요.</div>`;
    } else chk.innerHTML = '<div class="msg ok">점검을 통과했습니다. 동의 항목을 확인해 주세요.</div>';
    if (!passed && dc && dc.text_mode) { passed = true; chk.innerHTML = TEXT_MODE_MSG; inquiryBox(document.getElementById("iq2"), {kind: "device", kinds: ["device", "other"], path: `/api/exam/${ex.app}/inquiries`, exam: true}); }
    run.disabled = false; gate();
  };
  document.getElementById("next").onclick = async () => {
    const body = {audio: document.getElementById("c-audio").checked, ai_eval: document.getElementById("c-ai").checked, overseas: document.getElementById("c-api").checked,
      face_match: false, affect: document.getElementById("c-affect").checked};
    const r = await api(`/api/exam/${ex.app}/consents`, {method: "POST", exam: true, body});           // 동의는 서버에 기록되고, 면접 시작 때 세션 스냅샷으로 복사된다
    if (r.error) { document.getElementById("chk").innerHTML = `<div class="msg bad">${esc(r.detail || r.error)}</div>`; return; }
    ex.consent_api = body.overseas; if (stream) stream.getTracks().forEach(t => t.stop());
    try { ex.info = await api(`/api/exam/${ex.app}/info`, {exam: true}); } catch (e) { }                            // 글로 답하기 허용 여부를 면접 화면이 쓰도록 갱신
    goStep("ready");
  };
}

// ── CAN-011 면접 안내
async function ready() {
  const t = ex.info.timing, tmode = !!ex.info.text_mode, voice = !!ex.info.stt && !tmode;
  $app.innerHTML = `<div class="wrap">${NAV("ready")}<div class="card"><h2>면접 안내</h2>
    <ul><li>질문은 ${esc(ex.info.max_items)}개입니다. 질문이 나오면 <b>생각 시간</b>(1·2번 ${esc(t.prep_nontech_s)}초, 3번부터 ${esc(t.prep_tech_s)}초) 뒤에 답변합니다. 답변은 최대 ${esc(t.record_max_s)}초이고 '답변 끝'을 누르면 다음 질문으로 넘어갑니다.</li>
      <li>${tmode ? "마이크 점검에 실패해 <b>글로 답하기</b>로 진행합니다. 글 입력 칸에서는 붙여넣기를 할 수 없고 입력 시간이 기록됩니다." : voice ? "마이크에 대고 <b>말로 답합니다</b>. 음성은 이 서버 안에서 글로 바뀌고 녹음은 저장되지 않으며, 인식된 글을 확인하고 오인식을 고칠 수 있습니다." : "답변은 글로 입력합니다."} 카메라는 화면 확인용이며 영상은 저장되지 않습니다.</li>
      <li>같은 질문을 다시 듣거나 이전 질문으로 돌아갈 수 없습니다. 새로고침해도 같은 질문에서 이어집니다.</li>
      <li>면접 도중 마이크·카메라·인터넷이 끊기면 시계가 멈추고 이 창에서 자동으로 다시 연결합니다(멈추는 시간은 면접 전체에서 합쳐 최대 ${esc(Math.round(((ex.info.reconnect || {}).pause_budget_s || 300) / 60))}분). 끊긴 사이에 말한 내용은 저장되지 않으니, 답변 중이었다면 다시 이어서 말씀해 주세요.</li>
      <li>조용한 곳에서 시작해 주세요. 시작하면 중간에 멈출 수 없습니다.</li>
      <li class="warn-li"><b>주의:</b> 면접 도중 창을 닫았다면 받으신 응시 링크로 <b>${esc(ex.info.reenter_max ?? 1)}번만</b> 다시 들어올 수 있습니다. 다시 들어오면 장치 점검부터 하고, 답을 마친 질문은 그대로 두고 아직 답하지 않은 질문부터 이어집니다. 하던 질문의 답변과 남은 시간은 처음부터 다시 시작합니다.</li></ul>
    <p><button class="primary" id="go" disabled>질문을 준비하는 중…</button> <span class="mute" id="prep"></span></p></div></div>`;
  document.getElementById("go").onclick = () => goStep("live");
  const prepare = async () => {                                                      // 이 화면이 열리면 서버가 첫 질문을 미리 만든다. 준비되면 시작 버튼이 켜진다(다시 열어도 같은 질문)
    const go = document.getElementById("go"), pr = document.getElementById("prep");
    try { await api(`/api/interview/${ex.app}/start`, {method: "POST", exam: true, body: {consent_api: ex.consent_api !== false}}); go.disabled = false; go.textContent = "AI 화상면접 시작"; pr.textContent = ""; }
    catch (e) { pr.innerHTML = `질문을 준비하지 못했습니다(${esc(e.message)}) <button id="retry">다시 시도</button>`; document.getElementById("retry").onclick = prepare; }
  };
  prepare();
}

// ── CAN-012 AI 화상면접
let liveStream = null;
let liveRun = 0, liveCleanup = () => { };                                       // 면접 화면 한 번의 실행 번호(화면을 떠나면 올라가 옛 재시도를 멈춘다) · 끊김 복구가 단 이벤트 정리
let ttsAudioStop = () => { };
const stopLive = () => { liveRun++; liveCleanup(); liveCleanup = () => { }; const ov = document.getElementById("lostov"); if (ov) ov.remove(); ttsAudioStop(); if (window.speechSynthesis) speechSynthesis.cancel(); if (liveStream) { liveStream.getTracks().forEach(t => t.stop()); liveStream = null; } };
async function live() {
  stopLive();
  const dots = Array.from({length: ex.info.max_items}, (_, i) => i + 1), tm = ex.info.timing, TMODE = !!ex.info.text_mode, VOICE = !!ex.info.stt && !TMODE, TEXT = !!ex.info.text_answers;   // 글로 답하기(E-06) · 음성 인식 · 글 입력(시험 모드 또는 글로 답하기)
  $app.innerHTML = `<div class="live"><header><b>정돌 테크 · AI 화상면접</b><span class="chip" id="prog">준비</span><span class="chip" id="kind"></span><span style="flex:1"></span><span class="chip" id="clock"></span></header>
    <div class="main"><div><div class="box"><div class="orb"></div></div><div class="box" style="margin-top:14px"><div class="who">AI 면접관</div><div class="situ hidden" id="situ"></div><div class="q" id="q">준비 중입니다…</div><div class="mute" id="ttsbar" style="margin-top:8px;display:flex;gap:6px;align-items:center"><button id="ttsagain" type="button" disabled>다시 듣기</button><button id="ttsmute" type="button">소리 끄기</button><button id="fsm" type="button" aria-label="글자 작게">가-</button><button id="fbig" type="button" aria-label="글자 크게">가+</button><span id="ttsnote"></span></div></div>
      ${TEST ? '<div class="sampleans hidden" id="sample"><b>시험용 모범 답안</b> — 아래 글을 <b>소리 내어 읽으면</b> 마이크·음성 인식을 그대로 시험할 수 있습니다<div id="sampletxt" style="margin-top:6px;white-space:pre-wrap"></div></div>' : ""}</div>
      <div><div class="box"><video id="me" autoplay muted playsinline class="selfview small"></video><div style="color:#f6a05a" id="phase">● 질문을 읽어 주세요</div><div class="meter" id="meter" ${VOICE ? "" : "hidden"}><div id="lv"></div></div>
        <p class="mute" style="color:#8b90b0" id="how">${TMODE ? "마이크 점검에 실패해 글로 답합니다. 붙여넣기는 할 수 없고 입력 시간이 기록됩니다. 영상은 저장되지 않습니다." : VOICE ? "마이크에 대고 말씀하세요. 음성은 이 서버 안에서 글로 바뀌고 녹음은 저장되지 않습니다. 영상도 저장되지 않습니다." : TEXT ? "글로 입력합니다(시험 모드). 영상은 저장되지 않습니다." : "음성 인식을 사용할 수 없어 답변할 수 없습니다. 담당자에게 문의해 주세요."}</p>
        <div class="mute" style="color:#8b90b0" id="heard"></div><div id="confirm"></div>
        <textarea id="ans" placeholder="생각 시간이 끝나면 답변을 입력하세요" disabled ${TEXT ? "" : "hidden"}></textarea>
        <p><button id="skip" style="width:100%">바로 답하기 (생각 시간 건너뛰기)</button></p><p><button class="primary" id="send" style="width:100%" disabled>답변 끝</button></p>${TEST ? '<p><button id="sugshow" style="width:100%">모범 답안 보기 (읽어서 답하기)</button></p><p><button id="sugpaste" style="width:100%">모범 답안 글로 붙여 넣기 (시험용)</button></p>' : ""}</div>
        <div class="box" style="margin-top:14px"><div class="mute">진행</div><div class="dots">${dots.map(n => `<span class="dot" id="d${n}">${n}</span>`).join("")}</div></div></div></div></div>`;
  let cur = null, phase = "idle", left = 0, sending = false, rec = null, chunks = [], voiced = false, an = null, lvBuf = null, firstInput = 0, rtcOK = false, pc = null;
  const AFF = !!(ex.info.affect && ex.info.affect.consent), RTC = ex.info.rtc || {}, TTS = ex.info.tts || {max_wait_s: 15, font_sizes: [16, 18, 22, 28], default_size_index: 1};
  // WebRTC(필수요청사항): 음성(항상)·영상(표정 참고 수치 동의가 있을 때만) 트랙을 서버로 보낸다. 시간 안에 연결이 안 되면 기존 업로드 방식으로 대신한다.
  const connectRtc = async s => {
    if (!VOICE || typeof RTCPeerConnection === "undefined" || !s.getAudioTracks().length) return;
    try {
      pc = new RTCPeerConnection({iceServers: RTC.ice_servers || []});
      s.getAudioTracks().forEach(t => pc.addTrack(t, s)); if (AFF) s.getVideoTracks().forEach(t => pc.addTrack(t, s));
      await pc.setLocalDescription(await pc.createOffer());
      await new Promise(res => { if (pc.iceGatheringState === "complete") return res(); const f = () => { if (pc.iceGatheringState === "complete") { pc.removeEventListener("icegatheringstatechange", f); res(); } }; pc.addEventListener("icegatheringstatechange", f); setTimeout(res, 3000); });
      const ans = await api(`/api/interview/${ex.app}/rtc/offer`, {method: "POST", exam: true, body: {sdp: pc.localDescription.sdp, type: pc.localDescription.type}});
      await pc.setRemoteDescription({sdp: ans.sdp, type: ans.type});
      const t0 = Date.now(); while (pc.connectionState !== "connected" && Date.now() - t0 < (RTC.connect_timeout_s || 8) * 1000) await new Promise(r => setTimeout(r, 200));
      rtcOK = pc.connectionState === "connected"; if (rtcOK) watchPc(pc);
    } catch (e) { rtcOK = false; }
    if (!rtcOK && pc) { try { pc.close(); } catch (e) {} pc = null; }
  };
  // TTS(E-11): 브라우저 안에서 소리를 만든다(서버로 문장을 보내지 않음). 이 기기에 든 한국어 목소리만 쓰고, 없거나 늦으면 글로만 보여 준다.
  const store = { get: k => { try { return localStorage.getItem(k); } catch (e) { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} } };
  let muted = store.get("tts_muted") === "1", fsz = Math.min(TTS.font_sizes.length - 1, Math.max(0, parseInt(store.get("tts_size") ?? TTS.default_size_index, 10) || 0));
  const spoken = c => (c.situation ? c.situation + " " : "") + c.question;                          // 화면과 같은 순서로 읽는다: 상황 → 질문
  const qEl = () => document.getElementById("q"), note = t => { const n = document.getElementById("ttsnote"); if (n) n.textContent = t; };
  const applySize = () => { const e = qEl(); if (e) e.style.fontSize = TTS.font_sizes[fsz] + "px"; };
  const koVoice = () => (window.speechSynthesis ? speechSynthesis.getVoices() : []).find(v => v.localService && /^ko/i.test(v.lang));
  // 서버가 만든 소리(MeloTTS)를 먼저 쓰고, 안 되면(서버 꺼짐·시간 초과·재생 거부) 브라우저 음성으로 돌아간다. 질문 글은 이 서버 안에서만 오간다.
  let ttsAudio = null, ttsAc = null, speakGen = 0;                                                  // speakGen: 새 질문·답변 시작마다 올린다 — 이전 질문의 읽기가 뒤늦게 이어지지 않게 한다
  ttsAudioStop = () => { if (ttsAc) { ttsAc.abort(); ttsAc = null; } if (ttsAudio) { ttsAudio.onended = ttsAudio.onerror = null; ttsAudio.pause(); ttsAudio = null; } };
  const stopSpeech = () => { speakGen++; ttsAudioStop(); if (window.speechSynthesis) speechSynthesis.cancel(); note(""); };
  const serverSpeak = text => new Promise(res => {
    const waitS = Math.min(TTS.max_wait_cap_s || 120, Math.max(TTS.max_wait_s, Math.ceil(text.length / (TTS.chars_per_s || 4)) + 5)) + 10;     // 합성 시간까지 넉넉히
    const ac = new AbortController(), myGen = speakGen; let fin = false, url = null, timer = null, a = null; ttsAc = ac;
    const done = ok => { if (fin) return; fin = true; clearTimeout(timer); ac.abort(); if (a) { a.onended = a.onerror = null; a.pause(); if (ttsAudio === a) ttsAudio = null; } if (url) URL.revokeObjectURL(url); if (myGen === speakGen) note(""); res(ok); };
    note("🔊 음성 준비 중"); timer = setTimeout(() => done(false), waitS * 1000);
    fetch(`/api/exam/${ex.app}/tts`, {method: "POST", headers: {"Content-Type": "application/json", "X-Invite-Token": ex.token}, body: JSON.stringify({text}), signal: ac.signal})
      .then(r => { if (!r.ok) throw new Error("tts"); return r.blob(); })
      .then(b => { if (fin || myGen !== speakGen) { done(false); return; } url = URL.createObjectURL(b); a = new Audio(url); ttsAudio = a; a.onended = () => done(true); a.onerror = () => done(false); note("🔊 읽는 중"); return a.play(); })
      .catch(() => done(false));
  });
  const speak = async text => {
    const g = speakGen;
    if (muted) { note(""); return; }
    if (TTS.server && await serverSpeak(text)) return;
    if (g !== speakGen) return;                                                                     // 그 사이 다음 질문이 나왔으면 이전 질문을 브라우저 음성으로 다시 읽지 않는다
    return browserSpeak(text);
  };
  const readCur = () => { stopSpeech(); const g = speakGen; return speak(spoken(cur)).then(() => { if (g === speakGen && phase === "reading") startThink(); }); };   // 읽기가 끝난 뒤에 생각 시간이 시작된다(이 질문의 읽기일 때만)
  const browserSpeak = text => new Promise(res => {
    if (muted || !window.speechSynthesis || !koVoice()) { note(muted ? "" : "음성 안내를 쓸 수 없어 글로만 보여 드립니다"); return res(); }
    speechSynthesis.cancel(); const u = new SpeechSynthesisUtterance(text); u.voice = koVoice(); u.lang = "ko-KR"; note("🔊 읽는 중");
    let fin = false; const end = () => { if (fin) return; fin = true; note(""); res(); };
    const waitS = Math.min(TTS.max_wait_cap_s || 120, Math.max(TTS.max_wait_s, Math.ceil(text.length / (TTS.chars_per_s || 4)) + 5));      // 긴 글은 읽는 시간만큼 기다린다(안 끝나는 경우만 강제로 넘어간다)
    u.onend = end; u.onerror = end; setTimeout(() => { if (!fin) { speechSynthesis.cancel(); end(); } }, waitS * 1000); speechSynthesis.speak(u);
  });
  navigator.mediaDevices?.getUserMedia?.({video: true, audio: VOICE}).then(s => {
    wireStream(s);
  }).catch(() => { const v = document.getElementById("me"); if (v) v.style.display = "none"; document.getElementById("how").textContent = "카메라·마이크를 사용할 수 없습니다. 권한을 허용한 뒤 새로고침해 주세요."; });
  const level = () => { if (!an) return 0; an.getByteTimeDomainData(lvBuf); let m = 0; lvBuf.forEach(b => m = Math.max(m, Math.abs(b - 128) / 128)); return m; };
  // 끊김 복구(E-13, 계정주 11-19): 이 창이 켜져 있는 동안 마이크·카메라·연결이 끊기면 시계를 멈추고 같은 창에서 다시 잡는다.
  // 멈추는 시간은 면접 전체에서 합쳐 pause_budget_s 까지이고, 넘으면 그 문항은 무응답(nostt)으로 넘긴다. 끊긴 사이의 말은 저장되지 않는다(답변 구간을 새로 시작).
  const RC = ex.info.reconnect || {pause_budget_s: 300, retry_s: 3}, myRun = liveRun, alive = () => myRun === liveRun;
  let lostAt = 0, paused = 0, streamGen = 0, streamReady = false, deferred = null, forfeited = false, retrying = false, actx = null, lostTimer = null, lostRetry = null, muteTimer = null;
  const nowT = () => Date.now() - paused - (lostAt ? Date.now() - lostAt : 0);                       // 끊긴 동안 멈추는 시계
  const budgetLeft = () => RC.pause_budget_s * 1000 - paused - (lostAt ? Date.now() - lostAt : 0);
  const streamDead = () => streamReady && (!liveStream || liveStream.getTracks().some(t => t.readyState === "ended"));
  const overlay = on => {
    let o = document.getElementById("lostov");
    if (!on) { if (o) o.remove(); return; }
    if (o) return;
    o = document.createElement("div"); o.id = "lostov"; o.setAttribute("role", "alert");
    o.style.cssText = "position:fixed;inset:0;background:rgba(10,12,30,.9);color:#fff;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:12px;z-index:50;text-align:center;padding:24px";
    o.innerHTML = `<div style="font-size:40px">⚠</div><h2 style="margin:0">연결이 끊겼습니다</h2><div>마이크와 카메라가 켜져 있는지 확인해 주세요. 자동으로 다시 연결하고 있습니다.</div>
      <div id="lostinfo">시계는 멈춰 있습니다. 남은 보류 시간 <b id="lostleft">${mmss(budgetLeft())}</b></div><button id="lostretry" class="primary">지금 다시 연결</button><div id="lostmsg" style="opacity:.8"></div>`;
    document.body.appendChild(o); document.getElementById("lostretry").onclick = () => { clearTimeout(lostRetry); tryReconnect(); };
  };
  const lostMsg = t => { const m = document.getElementById("lostmsg"); if (m) m.textContent = t; };
  const killRec = () => { if (rec) { rec.onstop = null; try { if (rec.state !== "inactive") rec.stop(); } catch (e) { } } rec = null; chunks = []; };
  const dropRtc = () => { if (pc) { try { pc.close(); } catch (e) { } } pc = null; rtcOK = false; };
  const gate = fn => { if (!lostAt && streamDead()) onLost("device"); if (lostAt) { deferred = fn; return true; } return false; };      // 끊긴 채로는 시계를 시작하지 않고, 다시 연결되면 시작한다
  const watchPc = p => p.addEventListener("connectionstatechange", () => {
    if (pc !== p || !rtcOK) return;
    if (p.connectionState === "failed" || p.connectionState === "closed") onLost("rtc");
    else if (p.connectionState === "disconnected") setTimeout(() => { if (pc === p && rtcOK && p.connectionState !== "connected") onLost("rtc"); }, 4000);
  });
  const wireStream = async s => {                                                                // 처음 잡을 때와 다시 잡을 때 같은 길
    const v = document.getElementById("me"); if (!v) { s.getTracks().forEach(t => t.stop()); return; }
    const gen = ++streamGen;
    if (liveStream && liveStream !== s) liveStream.getTracks().forEach(t => t.stop());
    liveStream = s; v.srcObject = s;
    s.getTracks().forEach(t => {
      t.addEventListener("ended", () => { if (gen === streamGen) onLost("device"); });
      t.addEventListener("mute", () => { clearTimeout(muteTimer); muteTimer = setTimeout(() => { if (gen === streamGen && t.muted) onLost("muted"); }, 4000); });
      t.addEventListener("unmute", () => clearTimeout(muteTimer));
    });
    if (VOICE && s.getAudioTracks().length) { if (actx) { try { actx.close(); } catch (e) { } } actx = new AudioContext(); an = actx.createAnalyser(); actx.createMediaStreamSource(new MediaStream(s.getAudioTracks())).connect(an); lvBuf = new Uint8Array(an.fftSize); }
    streamReady = true;
    await connectRtc(s);
  };
  const onLost = reason => {
    if (!alive() || lostAt || sending || !["reading", "think", "answer"].includes(phase)) return;
    lostAt = Date.now(); killRec(); dropRtc(); overlay(true);
    clearInterval(lostTimer); lostTimer = setInterval(() => {
      if (!alive() || !lostAt) { clearInterval(lostTimer); return; }
      const l = document.getElementById("lostleft"); if (l) l.textContent = mmss(budgetLeft());
      if (budgetLeft() <= 0 && !forfeited) forfeit();
    }, 500);
    clearTimeout(lostRetry); lostRetry = setTimeout(tryReconnect, 1000);
  };
  const tryReconnect = async () => {
    if (!alive() || !lostAt || retrying) return;
    retrying = true; lostMsg("다시 연결하는 중…");
    try {
      if (navigator.onLine === false) throw new Error("offline");
      await fetch(`/api/exam/${ex.app}/heartbeat`, {method: "POST", headers: {"X-Invite-Token": ex.token}});         // 서버에 닿는지 확인(접속 신호이기도 하다)
      const s = await navigator.mediaDevices.getUserMedia({video: true, audio: VOICE});
      if (s.getTracks().some(t => t.readyState !== "live")) { s.getTracks().forEach(t => t.stop()); throw new Error("dead"); }
      await wireStream(s);
      if (!alive() || !lostAt) return;
      if (streamDead()) throw new Error("dead");
      resume();
    } catch (e) { lostMsg("아직 연결되지 않았습니다. 장치가 켜져 있는지 확인해 주세요. 계속 시도합니다."); }
    finally { retrying = false; }
    if (alive() && lostAt) { clearTimeout(lostRetry); lostRetry = setTimeout(tryReconnect, RC.retry_s * 1000); }
  };
  const resume = () => {
    paused += Date.now() - lostAt; lostAt = 0; forfeited = false; clearInterval(lostTimer); clearTimeout(lostRetry); overlay(false);
    const fn = deferred; deferred = null;
    if (fn) { fn(); return; }
    if (phase === "answer") { startRec(); const hd = document.getElementById("heard"); if (hd) hd.textContent = "끊긴 사이의 말은 저장되지 않았습니다. 이어서 말씀해 주세요."; }
  };
  const forfeit = async () => {                                                                  // 보류 시간을 다 썼다 → 지금 문항은 무응답으로 넘기고, 다음 문항은 다시 연결된 뒤에 시작한다
    if (forfeited || !cur) return; forfeited = true;
    const li = document.getElementById("lostinfo"); if (li) li.textContent = "연결이 오래 끊겨 이 문항은 무응답으로 처리합니다. 다시 연결되면 다음 문항부터 이어집니다.";
    clearTimers(); stopSpeech(); phase = "idle"; sending = true; send.disabled = true; skip.disabled = true;
    try {
      for (;;) {
        if (!alive()) return;
        try { const r = await api(`/api/interview/${ex.app}/answer`, {method: "POST", exam: true, body: {text: "", kind: "nostt"}}); show(r); return; }
        catch (e) { await new Promise(r => setTimeout(r, RC.retry_s * 1000)); }
      }
    } finally { sending = false; }
  };
  const offH = () => onLost("offline"), onH = () => { if (lostAt) { clearTimeout(lostRetry); tryReconnect(); } };
  window.addEventListener("offline", offH); window.addEventListener("online", onH);
  liveCleanup = () => { window.removeEventListener("offline", offH); window.removeEventListener("online", onH); clearInterval(lostTimer); clearTimeout(lostRetry); clearTimeout(muteTimer); if (actx) { try { actx.close(); } catch (e) { } actx = null; } };
  const startRec = () => {                                                       // 답변 시간에만 녹음한다(생각 시간에는 하지 않음). 서버로 보내고 나면 버린다
    chunks = []; voiced = false; rec = null;
    if (rtcOK) { api(`/api/interview/${ex.app}/rtc/segment/start`, {method: "POST", exam: true}).catch(() => { rtcOK = false; startRec(); }); return; }   // WebRTC: 서버가 이 시각부터 모은다(업로드 없음)
    if (!VOICE || !liveStream || !liveStream.getAudioTracks().length || typeof MediaRecorder === "undefined") return;
    const mt = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : "";
    rec = new MediaRecorder(new MediaStream(liveStream.getAudioTracks()), mt ? {mimeType: mt} : {});
    rec.ondataavailable = e => { if (e.data && e.data.size) chunks.push(e.data); }; rec.start(1000);
  };
  const stopRec = () => new Promise(res => {
    if (!rec) return res(null);
    const fin = () => res(chunks.length ? new Blob(chunks, {type: rec.mimeType || "audio/webm"}) : null);
    if (rec.state === "inactive") return fin(); rec.onstop = fin; rec.stop();
  });
  const ans = document.getElementById("ans"), send = document.getElementById("send"), clock = document.getElementById("clock"), skip = document.getElementById("skip"), phaseEl = document.getElementById("phase");
  if (TMODE) {                                                                    // E-06: 붙여넣기·끌어놓기 금지(화면에서 막는다. 서버는 입력 시간·글자 수를 기록한다)
    ["paste", "drop", "cut"].forEach(ev => ans.addEventListener(ev, e => e.preventDefault()));
    ans.addEventListener("keydown", e => { if ((e.ctrlKey || e.metaKey) && ["v", "insert"].includes(e.key.toLowerCase())) e.preventDefault(); if (e.shiftKey && e.key === "Insert") e.preventDefault(); });
  }
  ans.addEventListener("input", () => { if (!firstInput) firstInput = Date.now(); });
  // E-07: 인식 글 확인·수정. 확인 시간(서버 설정)이 지나면 원본 그대로 확정한다. 서버가 토큰으로 원본을 확인하고 수정률을 계산한다.
  const confirmStep = r0 => new Promise(resolve => {
    const orig = r0.stt.text, token = r0.confirm.token, secs = r0.confirm.seconds, lim = Math.round((r0.confirm.max_edit_ratio || 0) * 100), box = document.getElementById("confirm");
    phaseEl.textContent = "● 인식된 글을 확인해 주세요"; clock.textContent = "확인 " + mmss(secs * 1000);
    box.innerHTML = `<div class="msg" style="color:#222">잘못 알아들은 부분만 고쳐 주세요(공백·문장부호를 뺀 ${lim}%까지). 고치지 않으면 그대로 확정됩니다.</div>
      <textarea id="cf" style="min-height:110px">${esc(orig)}</textarea><p><button class="primary" id="cfok" style="width:100%">확정</button></p><div id="cfmsg" class="mute"></div>`;
    const cf = document.getElementById("cf"), msg = document.getElementById("cfmsg"); let done = false;
    const finish = async text => {
      if (done) return;
      try {
        const r = await api(`/api/interview/${ex.app}/answer-confirm`, {method: "POST", exam: true, body: {token, text}});
        if (r.error === "EDIT_TOO_LARGE") { msg.innerHTML = `<span style="color:#e55">${esc(r.detail)} (수정률 ${Math.round(r.ratio * 100)}% · 상한 ${Math.round(r.max * 100)}%)</span>`; return; }
        if (r.error) { msg.textContent = r.detail || r.error; return; }
        done = true; clearTimers(); box.innerHTML = ""; resolve(r);
      } catch (e) { msg.textContent = "오류: " + e.message; }
    };
    document.getElementById("cfok").onclick = () => finish(cf.value);
    const t0 = Date.now(), tick = () => { const r = secs * 1000 - (Date.now() - t0); clock.textContent = "확인 " + mmss(r); if (r <= 0 && !done) { clearInterval(iv); finish(orig); } };      // 시간이 지나면 원본 그대로
    const iv = setInterval(tick, 250); timers.push(iv); tick();
  });
  const submitNow = async kind => {
    if (sending || !cur) return; sending = true; stopSpeech(); clearTimers(); send.disabled = true; skip.disabled = true; phase = "idle";
    const t = TEXT ? ans.value.trim() : "";
    try {
      let r;
      if (kind === "silent") {                                                   // 비기술 문항에서 말이 없었다(FR-76)
        if (rec) await stopRec();
        r = await api(`/api/interview/${ex.app}/answer`, {method: "POST", exam: true, body: {text: "", kind: "silent"}});
      } else if (TEXT && t) {                                                    // 시험 모드: 글로 입력한 답
        if (rec) await stopRec();
        r = await api(`/api/interview/${ex.app}/answer`, {method: "POST", exam: true, body: {text: t, kind: kind === "timeout" ? "timeout" : "answer", input_ms: TMODE && firstInput ? Date.now() - firstInput : null}});
      } else if (VOICE) {
        phaseEl.textContent = "● 음성을 글로 바꾸는 중…"; const blob = rtcOK ? null : await stopRec();
        if (rtcOK) { const fd = new FormData(); fd.append("rtc", "true"); fd.append("kind", kind === "timeout" ? "timeout" : "answer");
          r = await api(`/api/interview/${ex.app}/answer-audio`, {method: "POST", exam: true, form: fd});
          if (r.confirm) r = await confirmStep(r); }
        else if (!blob) r = await api(`/api/interview/${ex.app}/answer`, {method: "POST", exam: true, body: {text: "", kind: "nostt"}});     // 녹음 실패 → 음성 인식 실패로 다음 문항
        else { const fd = new FormData(); fd.append("audio", blob, "answer.webm"); fd.append("kind", kind === "timeout" ? "timeout" : "answer");
          r = await api(`/api/interview/${ex.app}/answer-audio`, {method: "POST", exam: true, form: fd});
          if (r.confirm) r = await confirmStep(r); }                                                  // E-07: 인식 글 확인·수정 뒤에 확정
      } else { r = await api(`/api/interview/${ex.app}/answer`, {method: "POST", exam: true, body: {text: "", kind: "silent"}}); }
      const hd = document.getElementById("heard"); if (hd) hd.textContent = r.stt ? (r.stt.status === "ok" ? "인식된 답변: " + r.stt.text : r.stt.status === "silent" ? "말소리가 들리지 않아 다음 질문으로 넘어갑니다." : "음성을 인식하지 못해 다음 질문으로 넘어갑니다.") : "";
      show(r);
    } catch (e) { phaseEl.textContent = "오류: " + e.message; send.disabled = false; } finally { sending = false; }
  };
  const startAnswer = () => {
    stopSpeech(); clearTimers(); phase = "answer"; left = tm.record_max_s * 1000; ans.disabled = false; send.disabled = false; skip.disabled = true; if (TEXT) ans.focus(); phaseEl.textContent = VOICE ? "● 녹음 중 — 말씀하세요" : "● 답변 중";
    if (gate(startAnswer)) return;
    startRec();
    const t0 = nowT(); const upd = () => {
      const r = left - (nowT() - t0); clock.textContent = "답변 " + mmss(r); if (r <= 0) { submitNow("timeout"); return; }
      if (VOICE && cur.item <= 2 && !voiced && !(TEXT && ans.value.trim()) && nowT() - t0 >= tm.silent_nontech_s * 1000) submitNow("silent");      // 비기술(1·2번) 문항: 말이 없는 채로 silent_nontech_s 가 지나면 무응답(FR-76)
    };
    const lv = () => { const m = level(); if (m > 0.04) voiced = true; const e = document.getElementById("lv"); if (e) e.style.width = Math.min(100, m * 300) + "%"; };
    upd(); timers.push(setInterval(upd, 500)); timers.push(setInterval(lv, 80));
  };
  const startThink = () => {
    clearTimers(); phase = "think"; const sec = cur.item <= 2 ? tm.prep_nontech_s : tm.prep_tech_s; ans.disabled = true; send.disabled = true; skip.disabled = false; phaseEl.textContent = "● 생각 시간";
    if (gate(startThink)) return;
    const t0 = nowT(); const upd = () => { const r = sec * 1000 - (nowT() - t0); clock.textContent = "생각 " + mmss(r); if (r <= 0) startAnswer(); };
    upd(); timers.push(setInterval(upd, 250));
  };
  const show = r => {
    if (!r.question) { done(); return false; }
    cur = r.question; document.getElementById("prog").textContent = `${cur.item} / ${cur.total}`; document.getElementById("kind").textContent = cur.kind_name || "";
    document.getElementById("q").textContent = cur.question; const sit = document.getElementById("situ");
    sit.classList.toggle("hidden", !cur.situation); sit.textContent = cur.situation || "";
    dots.forEach(n => document.getElementById("d" + n).className = "dot" + (n < cur.item ? " done" : n === cur.item ? " now" : ""));
    ans.value = ""; firstInput = 0; if (TEST) document.getElementById("sample").classList.add("hidden");
    document.getElementById("ttsagain").disabled = false; applySize(); phase = "reading"; phaseEl.textContent = "● 질문을 읽어 주세요";
    readCur();                                                                           // 읽기가 끝난 뒤(최대 TTS.max_wait_s)에 생각 시간이 시작된다
    return true;
  };
  document.getElementById("ttsagain").onclick = () => { if (cur && !muted) { if (phase === "reading") readCur(); else { stopSpeech(); speak(spoken(cur)); } } };
  document.getElementById("ttsmute").onclick = e => { muted = !muted; store.set("tts_muted", muted ? "1" : "0"); e.target.textContent = muted ? "소리 켜기" : "소리 끄기"; if (muted) { stopSpeech(); if (phase === "reading") startThink(); } };
  document.getElementById("ttsmute").textContent = muted ? "소리 켜기" : "소리 끄기";
  document.getElementById("fsm").onclick = () => { fsz = Math.max(0, fsz - 1); store.set("tts_size", fsz); applySize(); };
  document.getElementById("fbig").onclick = () => { fsz = Math.min(TTS.font_sizes.length - 1, fsz + 1); store.set("tts_size", fsz); applySize(); };
  skip.onclick = startAnswer; send.onclick = () => { if (VOICE || (TEXT && ans.value.trim())) submitNow("answer"); };
  const sampleCache = {};                                                                                  // 문항마다 한 번만 만든다(두 버튼이 같은 글을 쓴다)
  const modelAnswer = async () => {
    if (sampleCache[cur.item]) return sampleCache[cur.item];
    const r = await api(`/api/test/interview-answer/${ex.app}`, {method: "POST", exam: true, body: {question: cur.question, situation: cur.situation || "", item: cur.item}});
    return (sampleCache[cur.item] = r.text);
  };
  const showSample = async (btn, label, after) => {
    btn.disabled = true; btn.textContent = "모범 답안 만드는 중…";
    try { const text = await modelAnswer(); document.getElementById("sampletxt").textContent = text; document.getElementById("sample").classList.remove("hidden"); if (phase !== "answer") startAnswer(); after && after(text); }
    catch (e) { note("모범 답안을 만들지 못했습니다: " + e.message); } finally { btn.disabled = false; btn.textContent = label; }
  };
  if (TEST) {
    const bs = document.getElementById("sugshow"), bp = document.getElementById("sugpaste");
    bs.onclick = () => showSample(bs, "모범 답안 보기 (읽어서 답하기)");                                                // 띄워 주기만: 글칸은 건드리지 않고, 소리 내어 읽으면 음성 답변으로 인식된다
    bp.onclick = () => showSample(bp, "모범 답안 글로 붙여 넣기 (시험용)", text => { if (TEXT) ans.value = text; });     // 글칸에 넣는 것은 이 버튼만
  }
  try { show(await api(`/api/interview/${ex.app}/start`, {method: "POST", exam: true, body: {consent_api: ex.consent_api !== false}})); }   // 새로고침이면 기다리던 질문에서 이어진다
  catch (e) { document.getElementById("q").textContent = "면접을 시작할 수 없습니다: " + e.message; }
}

// ── CAN-013 응시 완료
function done() {
  clearTimers(); stopLive(); ex.step = "done"; saveEx();
  $app.innerHTML = `<div class="live"><div class="wrap wait"><div style="font-size:42px">✓</div><h2>응시가 완료되었습니다</h2><div>수고하셨습니다. 결과는 서류·코딩·면접을 종합해 담당관이 결정한 뒤 발표일에 안내드립니다.</div>
    ${ex.info && ex.info.announce_on ? `<div>결과 발표 예정일: <b>${esc(ex.info.announce_on)}</b></div>` : ""}<div class="mute" style="color:#8b90b0">점수와 AI의 판단은 지원자에게 공개되지 않습니다. 시스템 오류로 끊겼거나 문의가 있으면 아래 문의하기로 알려 주세요.</div><div id="iq" style="width:min(520px,100%);color:#222"></div><a href="#/"><button class="primary">채용 홈으로</button></a></div></div>`;
  inquiryBox(document.getElementById("iq"), {kind: "system", kinds: ["system", "other"], path: `/api/exam/${ex.app}/inquiries`, exam: true});
}
