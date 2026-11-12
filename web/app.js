"use strict";
/* TRIAD AI workspace. Views: home, research (live room), debates, reports, settings.
   Events arrive over /ws (live) or from /api/sessions/<id> (replay) and go through the same handle(). */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const html = h => { const t = document.createElement("template"); t.innerHTML = h.trim(); return t.content.firstElementChild; };
const ul = a => a && a.length ? `<ul>${a.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : "";
const sec = (k, a) => a && a.length ? `<div class="k">${esc(k)}</div>${ul(a)}` : "";
const safeUrl = u => /^https?:\/\//i.test(u || "") ? u : "";
const link = u => safeUrl(u) ? `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(u)}</a>` : `<span>${esc(u || "no source")}</span>`;
const fmtSize = n => n > 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB";
const timeOf = ts => { try { return new Date((ts || Date.now() / 1000) * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); } catch (e) { return ""; } };
const dateOf = c => { try { const n = +c; return new Date(n < 1e12 ? n * 1000 : n).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }); } catch (e) { return ""; } };

/* ---------- icons and brand marks ---------- */
const ICO = {
  home: '<path d="M3 11l9-8 9 8M5 10v10h5v-6h4v6h5V10"/>',
  flask: '<path d="M9 3h6M10 3v6L4.5 19a1.6 1.6 0 0 0 1.4 2.4h12.2a1.6 1.6 0 0 0 1.4-2.4L14 9V3M7.5 15h9"/>',
  chat: '<path d="M4 5h11v8H8l-4 3zM17 9h3v9l-3-2.5h-6"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/>',
  clip: '<path d="M20 11.5l-8.2 8.2a5 5 0 0 1-7.1-7.1l8.5-8.5a3.3 3.3 0 0 1 4.7 4.7l-8.5 8.5a1.7 1.7 0 0 1-2.4-2.4l7.8-7.8"/>',
  doc: '<path d="M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6"/>',
};
const ico = (n, sz = 24) => `<svg viewBox="0 0 24 24" width="${sz}" height="${sz}" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICO[n]}</svg>`;

const RAYS = [9.5, 7, 10, 7.5, 9, 7, 10, 8, 9.5, 7, 10, 7.5].map((len, i) => {
  const a = i * Math.PI / 6, c = Math.cos(a), s = Math.sin(a);
  return `<line x1="${(12 + 2.6 * c).toFixed(2)}" y1="${(12 + 2.6 * s).toFixed(2)}" x2="${(12 + len * c).toFixed(2)}" y2="${(12 + len * s).toFixed(2)}"/>`;
}).join("");
const MARK = {
  claude: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true">${RAYS}</svg>`,
  gemini: `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="url(#gemgrad)" d="M12 1.5c.7 5.6 4.9 9.8 10.5 10.5-5.6.7-9.8 4.9-10.5 10.5C11.3 16.9 7.1 12.7 1.5 12 7.100 11.300 11.300 7.100 12 1.5z"/></svg>`,
  chatgpt: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" aria-hidden="true">${[0, 60, 120].map(r => `<rect x="7.4" y="2.4" width="9.2" height="19.2" rx="4.6" transform="rotate(${r} 12 12)"/>`).join("")}</svg>`,
  triad: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9.5 4.5a3 3 0 0 0-5 2.2 3 3 0 0 0-.6 5.100 3.200 3.200 0 0 0 2 5 3 3 0 0 0 5.600 1.200V6.500A2 2 0 0 0 9.500 4.500zM14.500 4.500a3 3 0 0 1 5 2.200 3 3 0 0 1 .600 5.100 3.200 3.200 0 0 1-2 5 3 3 0 0 1-5.600 1.200V6.500a2 2 0 0 1 2-2zM9 10h1.500M13.500 14H15"/></svg>`,
};
document.body.insertAdjacentHTML("afterbegin",
  `<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs><linearGradient id="gemgrad" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#4285f4"/><stop offset=".55" stop-color="#9b72cb"/><stop offset="1" stop-color="#d96570"/></linearGradient></defs></svg>`);
$("#logo").innerHTML = `<span style="color:var(--accent);display:grid;width:28px">${MARK.triad}</span>`;
$$("[data-ico]").forEach(i => { i.outerHTML = ico(i.dataset.ico); });

/* ---------- who is who ---------- */
const BRAND = { claude: "Claude", gemini: "Gemini", chatgpt: "ChatGPT" };
const ROLE = {
  orchestrator: { brand: "claude", title: "Orchestrator", tag: "Master", desc: "Master. Frames the task and grades every step" },
  researcher: { brand: "gemini", title: "Researcher", desc: "Web research and real-world sources" },
  innovator: { brand: "claude", title: "Innovator", desc: "Turns the findings into new ideas" },
  validator: { brand: "chatgpt", title: "Validator", desc: "Tests feasibility and plans the build" },
};
const STAGE_ROLE = { research: "researcher", innovate: "innovator", validate: "validator" };
const S = { view: "home", mode: "pipeline", atts: [], ws: null, running: false, agents: {}, draft: "", run: null, research: null };

function who(key) {
  if (ROLE[key]) return { ...ROLE[key], key };
  if (BRAND[key]) return { brand: key, title: BRAND[key], key };
  return { brand: "claude", title: key || "System", key };
}
function modelLabel(key) {
  const w = who(key), a = S.agents[key] || {};
  const name = BRAND[w.brand];
  if (a.mock) return `${name} · demo`;
  const m = /claude-(opus|sonnet|haiku)-(\d+)-(\d+)/.exec(a.model || "");
  if (w.brand === "claude") return m ? `${name} ${m[1][0].toUpperCase() + m[1].slice(1)} ${m[2]}.${m[3]}` : name;
  if (w.brand === "gemini") return `${name} · web search`;
  return `${name} · Codex`;
}
const avatar = (key, big) => {
  const w = who(key), master = key === "orchestrator";
  return `<div class="av ${w.brand} ${big ? "lg" : ""} ${master ? "master" : ""}">${master ? `<svg class="crown" viewBox="0 0 20 14" fill="currentColor"><path d="M1 12l1.5-9 4.500 4L10 1l3 6 4.500-4L19 12z"/></svg>` : ""}${MARK[w.brand]}</div>`;
};

/* ---------- settings ---------- */
const CFG = (() => {
  let c = { thr: 80, att: 3, cyc: 3, mock: false, theme: "auto" };
  try { c = { ...c, ...JSON.parse(localStorage.getItem("triad.cfg") || "{}") }; } catch (e) { /* storage blocked */ }
  return c;
})();
function saveCfg() { try { localStorage.setItem("triad.cfg", JSON.stringify(CFG)); } catch (e) { /* ignore */ } applyTheme(); }
function applyTheme() { if (CFG.theme === "auto") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = CFG.theme; }
applyTheme();

function setStatus(text, cls = "") { const s = $("#status"); s.textContent = text; s.className = "status " + cls; }

/* ---------- router ---------- */
const VIEWS = ["home", "research", "debates", "reports", "settings"];
function route() {
  const v = VIEWS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "home";
  S.view = v;
  $$("#nav a").forEach(a => a.classList.toggle("on", a.dataset.view === v));
  const main = $("#main");
  main.replaceChildren();
  ({ home: viewHome, research: viewResearch, debates: viewDebates, reports: viewReports, settings: viewSettings })[v](main);
  main.scrollTop = 0;
}
window.addEventListener("hashchange", route);
function go(v) { if (location.hash.slice(1) === v) route(); else location.hash = v; }

/* ---------- attachments ---------- */
const EXT_OK = /\.(pdf|docx|pptx|txt|md|markdown|csv|tsv|json|log|ya?ml|xml|html?|ini|toml|py|js|ts|sql|rst|tex|png|jpe?g|gif|webp)$/i;
function ftype(a) {
  if (a.kind === "image") return ["image", "IMG"];
  if (a.kind === "pdf") return ["pdf", "PDF"];
  if (a.kind === "docx") return ["docx", "DOC"];
  if (a.kind === "pptx") return ["pptx", "PPT"];
  const e = (/\.([a-z0-9]+)$/i.exec(a.name || "") || [, "txt"])[1].toUpperCase().slice(0, 4);
  return ["text", e];
}
function chipHtml(a, removable = true) {
  const [cls, lab] = ftype(a);
  const sub = a.uploading ? `<span class="spin"></span> Reading…` : a.error ? esc(a.error)
    : `${fmtSize(a.size)} · ${esc(a.note || (a.chars ? a.chars.toLocaleString() + " characters" : "ready"))}${a.truncated ? " · shortened" : ""}`;
  return `<div class="chip ${a.error ? "bad" : ""}" data-id="${esc(a.id || a.tmp || "")}"><div class="ft ${cls}">${esc(lab)}</div>
    <div class="t"><b title="${esc(a.name)}">${esc(a.name)}</b><small>${sub}</small></div>
    ${removable ? `<button type="button" aria-label="Remove ${esc(a.name)}" data-rm="${esc(a.id || a.tmp || "")}">×</button>` : ""}</div>`;
}
function renderChips() { const c = $("#chips"); if (c) c.innerHTML = S.atts.map(a => chipHtml(a)).join(""); updateGo(); }
function updateGo() {
  const go_ = $("#go"); if (!go_) return;
  const busy = S.atts.some(a => a.uploading);
  go_.disabled = S.running || busy;
  go_.firstChild.textContent = S.running ? "Running…" : busy ? "Reading files…" : (S.mode === "pipeline" ? "Start research " : "Start debate ");
}
async function addFiles(list) {
  const files = [...list].slice(0, 8 - S.atts.length);
  if (!files.length) return;
  const sendable = [];
  files.forEach((f, i) => {
    const tmp = "t" + Date.now() + i;
    const bad = f.size > 15 * 1048576 ? "Larger than 15 MB" : !EXT_OK.test(f.name) ? "This file type is not supported" : "";
    const rec = { tmp, name: f.name, size: f.size, kind: "", uploading: !bad, error: bad };
    S.atts.push(rec);
    if (!bad) sendable.push([rec, f]);
  });
  renderChips();
  if (!sendable.length) return;
  const fd = new FormData();
  sendable.forEach(([, f]) => fd.append("files", f, f.name));
  try {
    const r = await fetch("/api/attachments", { method: "POST", body: fd });
    if (!r.ok) throw new Error("Upload failed (" + r.status + ")");
    const out = await r.json();
    sendable.forEach(([rec], i) => { const o = out[i] || { error: "No answer from the server" }; Object.assign(rec, o, { uploading: false }); });
  } catch (e) {
    sendable.forEach(([rec]) => Object.assign(rec, { uploading: false, error: String(e.message || e) }));
  }
  renderChips();
}
async function removeAtt(id) {
  const a = S.atts.find(x => (x.id || x.tmp) === id);
  S.atts = S.atts.filter(x => x !== a);
  renderChips();
  if (a && a.id) fetch("/api/attachments/" + encodeURIComponent(a.id), { method: "DELETE" }).catch(() => { });
}
window.addEventListener("dragover", e => e.preventDefault());
window.addEventListener("drop", e => e.preventDefault());
$("#picker").addEventListener("change", e => { addFiles(e.target.files); e.target.value = ""; });

/* ---------- composer (home + debates) ---------- */
function composer(mode) {
  const pipe = mode === "pipeline";
  return `<div class="card composer" id="composer">
    <h3>${pipe ? "Start a new research" : "Start a three-way debate"}</h3>
    <textarea id="problem" rows="3" placeholder="${pipe ? "Describe your complex problem here…\nExample: Design a scalable AI-powered fault detection system." : "Describe the decision the three AIs should debate…"}">${esc(S.draft)}</textarea>
    <div class="chips" id="chips"></div>
    <div class="cbar">
      <button class="btn ghost sm attach" type="button" id="attachBtn">${ico("clip", 16)} Attach files</button>
      <span class="info">${pipe ? "4 AI roles · Research mode" : "3 AI agents · Debate mode"} · PDF, Word, PowerPoint, images, text</span>
      <button class="btn" id="go" type="button">Start research </button>
    </div></div>`;
}
function wireComposer(mode) {
  S.mode = mode;
  const box = $("#composer"), ta = $("#problem");
  ta.addEventListener("input", () => { S.draft = ta.value; });
  $("#attachBtn").onclick = () => $("#picker").click();
  $("#chips").addEventListener("click", e => { const b = e.target.closest("[data-rm]"); if (b) removeAtt(b.dataset.rm); });
  ["dragenter", "dragover"].forEach(t => box.addEventListener(t, e => { e.preventDefault(); box.classList.add("drag"); }));
  ["dragleave", "drop"].forEach(t => box.addEventListener(t, e => { e.preventDefault(); box.classList.remove("drag"); }));
  box.addEventListener("drop", e => addFiles(e.dataTransfer.files));
  ta.addEventListener("keydown", e => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) $("#go").click(); });
  $("#go").onclick = () => startRun(S.draft.trim(), mode);
  renderChips();
}

/* ---------- views ---------- */
function greeting() { const h = new Date().getHours(); return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening"; }
const statusClass = s => /^(RECOMMENDED|consensus|done)$/.test(s) ? "" : /CONDITIONS|reservations/.test(s) ? "warn" : /REJECTED|failed|contested|rejected/.test(s) ? "bad" : "neutral";
const statusLabel = s => String(s || "").replaceAll("_", " ").toLowerCase().replace(/^./, c => c.toUpperCase());

async function agentCards(el) {
  try {
    const r = await fetch("/api/agents?mode=pipeline"), list = await r.json();
    if (!r.ok) throw new Error(list.detail || "Agents unavailable");
    list.forEach(a => { S.agents[a.role] = a; });
    el.innerHTML = list.map(a => {
      const w = who(a.role);
      return `<div class="card mem">${avatar(a.role, true)}<div class="t"><b>${esc(w.title)} · ${esc(BRAND[w.brand])}</b><small class="mute">${esc(w.desc)}</small></div>
        <span class="pill ${a.mock ? "warn" : ""}">${a.mock ? "Demo mode" : "Connected"}</span></div>`;
    }).join("");
  } catch (e) { el.innerHTML = `<div class="empty">${esc(e.message || e)}<br><small>Check that claude, agy and codex are installed and signed in.</small></div>`; }
}
async function recentList(el, limit) {
  try {
    const list = (await (await fetch("/api/sessions")).json()).slice(0, limit);
    el.innerHTML = list.length ? list.map(s => `<button class="row" data-sid="${esc(s.id)}"><span class="ic">${ico("doc", 16)}</span>
      <span class="t"><b>${esc(s.problem)}</b><small class="mute">${esc(dateOf(s.created))}</small></span>
      <span class="pill ${statusClass(s.status)}">${esc(statusLabel(s.status))}</span></button>`).join("")
      : `<div class="empty">No research yet. Your finished reports will appear here.</div>`;
    el.onclick = e => { const b = e.target.closest("[data-sid]"); if (b) openSession(b.dataset.sid); };
  } catch (e) { el.innerHTML = `<div class="empty">Could not load past research.</div>`; }
}
function viewHome(main) {
  main.append(html(`<section class="view"><h2>${greeting()} 👋</h2><p class="sub">What would you like the research team to solve today?</p>
    ${composer("pipeline")}
    <h3 class="sect">Your AI research team</h3><div class="team" id="team"><div class="empty"><span class="spin"></span></div></div>
    <h3 class="sect">Recent research</h3><div id="recent"></div></section>`));
  wireComposer("pipeline");
  agentCards($("#team"));
  recentList($("#recent"), 5);
}
function viewDebates(main) {
  main.append(html(`<section class="view"><h2>Debates</h2><p class="sub">The original panel: ChatGPT, Gemini and Claude propose, challenge each other and ratify one answer.</p>
    ${composer("panel")}<h3 class="sect">Past research</h3><div id="recent"></div></section>`));
  wireComposer("panel");
  recentList($("#recent"), 20);
}
function viewReports(main) {
  main.append(html(`<section class="view"><h2>Reports</h2><p class="sub">Every run is saved. Open one to replay the whole conversation and read the final report.</p><div id="recent"></div></section>`));
  recentList($("#recent"), 100);
}
function viewSettings(main) {
  main.append(html(`<section class="view"><h2>Settings</h2><p class="sub">Saved in this browser.</p>
    <div class="card"><div class="form">
      <label>Pass score <input id="s-thr" type="number" min="50" max="95" value="${CFG.thr}"><small>A step passes at this score (0-100). Higher means stricter gates and more retries.</small></label>
      <label>Attempts per step <input id="s-att" type="number" min="1" max="5" value="${CFG.att}"></label>
      <label>Improvement cycles <input id="s-cyc" type="number" min="1" max="5" value="${CFG.cyc}"><small>How many times rejected ideas go back to the innovator.</small></label>
      <label class="chk"><input id="s-mock" type="checkbox" ${CFG.mock ? "checked" : ""}><span>Use offline demo agents<br><small>Free and instant. The answers are fake, only the flow is real.</small></span></label>
      <label>Theme <select id="s-theme">${["auto", "light", "dark"].map(t => `<option value="${t}" ${CFG.theme === t ? "selected" : ""}>${t}</option>`).join("")}</select></label>
    </div></div><h3 class="sect">Connections</h3><div class="team" id="team"></div>
    <p class="sub" style="margin-top:10px">Models and sign-ins are set in the <code>.env</code> file (TRIAD_*_MODE) and in the claude, agy and codex command line tools.</p></section>`));
  const bind = (id, key, num) => $(id).addEventListener("change", e => { CFG[key] = num ? Math.max(+e.target.min, Math.min(+e.target.max, +e.target.value || +e.target.min)) : e.target.type === "checkbox" ? e.target.checked : e.target.value; saveCfg(); });
  bind("#s-thr", "thr", 1); bind("#s-att", "att", 1); bind("#s-cyc", "cyc", 1); bind("#s-mock", "mock"); bind("#s-theme", "theme");
  agentCards($("#team"));
}

/* ---------- research room ---------- */
const STEP_DEFS = [["attachments", "Attachments"], ["brief", "Brief"], ["research", "Research"], ["innovate", "Innovation"], ["validate", "Validation"], ["final", "Final report"]];

function buildRoom(mode, title) {
  const pipe = mode === "pipeline";
  const el = html(`<section class="view"><div class="rw-head"><h2 id="rwTitle"></h2><span class="pill neutral" id="rwPill">Starting</span>
      <button class="btn danger sm" id="stop" type="button" hidden>Stop</button></div>
    <div class="rw"><div class="card room"><div class="room-h"><span class="live" id="live"></span>Research room <small id="rwSub" class="mute"></small></div>
      <div class="feed" id="feed" aria-live="polite"></div><button class="btn sm latest" id="latest" hidden>↓ Latest</button></div>
    <aside class="side-col">
      <div class="card hubc"><h3>${pipe ? "Agent hub" : "The panel"}</h3><div class="hub" id="hub" style="${pipe ? "" : "height:200px"}"></div></div>
      ${pipe ? `<div class="card rest"><h3>Progress</h3><ol class="steps" id="steps"></ol></div>` : ""}
      <div class="card rest" id="filesCard" hidden><h3>Attached files</h3><div class="files" id="rwFiles"></div></div></aside></div></section>`);
  $("#rwTitle", el).textContent = title;
  const nodes = pipe ? [["orchestrator", "top"], ["researcher", "bot"], ["innovator", "bot"], ["validator", "bot"]].map(([k, c]) => nodeHtml(k, c))
    : ["chatgpt", "gemini", "claude"].map(k => nodeHtml(k, "bot"));
  $("#hub", el).innerHTML = `<svg class="lines" id="lines"></svg><div class="nodes">${nodes.join("")}</div>`;
  if (pipe) $("#steps", el).innerHTML = STEP_DEFS.map(([id, l], i) => `<li data-step="${id}" ${id === "attachments" ? "hidden" : ""}><span class="n">${id === "attachments" ? "+" : i}</span>${l}<span class="s"></span></li>`).join("");
  if (window.ResizeObserver) new ResizeObserver(() => layoutHub()).observe($("#hub", el));
  const feed = $("#feed", el);
  feed.addEventListener("scroll", () => { $("#latest", el).hidden = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 80; });
  $("#latest", el).onclick = () => { feed.scrollTop = feed.scrollHeight; };
  $("#stop", el).onclick = stopRun;
  el.addEventListener("click", roomClick);
  return el;
}
function nodeHtml(key, pos) {
  const w = who(key);
  return `<div class="node ${pos}" data-node="${key}">${avatar(key, true)}<b>${esc(w.title)}</b><small class="mute" data-mdl>${esc(modelLabel(key))}</small><span class="act" data-act></span></div>`;
}
function viewResearch(main) {
  if (!S.research) {
    main.append(html(`<section class="view"><h2>Research</h2><p class="sub">The live room shows the models working together.</p>
      <div class="empty">Nothing is running. Start a research from Home, or open an old one from Reports.<br><br><button class="btn" id="toHome" type="button">Go to Home</button></div></section>`));
    $("#toHome").onclick = () => go("home");
    return;
  }
  main.append(S.research);
  requestAnimationFrame(layoutHub);
}
function layoutHub() {
  const hub = $("#hub", S.research || document), svg = hub && $("#lines", hub);
  if (!svg || !$('[data-node="orchestrator"]', hub) || !hub.isConnected) return;
  const hr = hub.getBoundingClientRect();
  if (!hr.width) return;
  const top = $('[data-node="orchestrator"]', hub).getBoundingClientRect();
  const x0 = top.left + top.width / 2 - hr.left, y0 = top.bottom - hr.top + 2;
  svg.innerHTML = ["researcher", "innovator", "validator"].map(k => {
    const r = $(`[data-node="${k}"] .av`, hub).getBoundingClientRect();
    return `<line x1="${x0}" y1="${y0}" x2="${r.left + r.width / 2 - hr.left}" y2="${r.top - hr.top - 3}"/>`;
  }).join("");
}
window.addEventListener("resize", layoutHub);

function fly(from, to) {
  const hub = $("#hub", S.research || document);
  if (!hub || S.run?.replay || !$(`[data-node="${from}"]`, hub) || !$(`[data-node="${to}"]`, hub) || !hub.isConnected) return;
  const hr = hub.getBoundingClientRect(), c = k => { const r = $(`[data-node="${k}"] .av`, hub).getBoundingClientRect(); return [r.left + r.width / 2 - hr.left, r.top + r.height / 2 - hr.top]; };
  const [a, b] = [c(from), c(to)], d = html(`<span class="dot-fly"></span>`);
  hub.append(d);
  d.animate([{ transform: `translate(${a[0]}px,${a[1]}px)` }, { transform: `translate(${b[0]}px,${b[1]}px)` }], { duration: 850, easing: "ease-in-out" }).onfinish = () => d.remove();
}
const busy = {};
function setBusy(role, activity) {
  const n = $(`[data-node="${role}"]`, S.research || document); if (!n) return;
  n.classList.toggle("busy", !!activity); $("[data-act]", n).textContent = activity || "";
}

/* feed helpers */
function feedEl() { return $("#feed", S.research); }
function stick(fn) {
  const f = feedEl(), near = f.scrollHeight - f.scrollTop - f.clientHeight < 140;
  fn(f);
  if (near || S.run?.replay === false) f.scrollTo({ top: f.scrollHeight, behavior: "auto" });
}
function addMsg(role, inner, o = {}) {
  const w = who(role), ev = o.ev;
  const m = html(`<div class="msg b-${w.brand}" data-role="${esc(role)}">${avatar(role)}<div class="body">
    <div class="meta"><b class="nm">${esc(w.title)}</b>${w.tag ? `<span class="tag master">${esc(w.tag)}</span>` : ""}<span class="mdl">${esc(modelLabel(role))}</span>
    ${o.to ? `<span class="to">→ ${esc(who(o.to).title)}</span>` : ""}<time>${timeOf(ev && ev.ts)}</time></div><div class="bub">${inner}</div></div></div>`);
  stick(f => f.append(m));
  return m;
}
const addDivider = t => stick(f => f.append(html(`<div class="divider">${esc(t)}</div>`)));
const addSys = (t, bad) => stick(f => f.append(html(`<div class="sysline ${bad ? "bad" : ""}">${esc(t)}</div>`)));
function typing(role, activity) {
  untype(role);
  const w = who(role);
  const m = html(`<div class="msg b-${w.brand}" data-typing="${esc(role)}">${avatar(role)}<div class="body"><div class="meta"><b class="nm">${esc(w.title)}</b><span class="mdl">${esc(modelLabel(role))}</span></div>
    <div class="bub"><span class="dots"><i></i><i></i><i></i></span>${esc(activity || "Working")}…</div></div></div>`);
  stick(f => f.append(m));
}
function untype(role) { $$(`[data-typing="${role}"]`, S.research).forEach(x => x.remove()); }

function step(id, state, score) {
  const li = $(`[data-step="${id}"]`, S.research); if (!li) return;
  li.hidden = false;
  li.className = state;
  if (score != null) $(".s", li).textContent = score;
}

/* ---------- starting / stopping / replay ---------- */
function newRun(mode, title, replay) {
  S.run = { mode, replay, result: null, title };
  S.calls = {};
  S.research = buildRoom(mode, title);
  S.agents = mode === "pipeline" ? S.agents : {};
}
function startRun(problem, mode) {
  if (!problem) { const t = $("#problem"); t.focus(); t.placeholder = "Write the problem first"; return; }
  if (S.atts.some(a => a.uploading)) return;
  const atts = S.atts.filter(a => a.id && !a.error);
  newRun(mode, problem, false);
  S.running = true; busyReset();
  const files = $("#filesCard", S.research);
  if (atts.length) { files.hidden = false; $("#rwFiles", S.research).innerHTML = atts.map(a => chipHtml(a, false)).join(""); }
  setStatus("Research running", "busy");
  setPill("Running", "warn"); $("#stop", S.research).hidden = false; $("#live", S.research).classList.add("on");
  go("research");
  const ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws");
  S.ws = ws;
  ws.onopen = () => ws.send(JSON.stringify({
    type: "start", mode, problem, mock: CFG.mock, threshold: CFG.thr, max_attempts: CFG.att, max_cycles: CFG.cyc,
    max_rounds: 2, attachments: atts.map(a => a.id),
  }));
  ws.onmessage = m => {
    const x = JSON.parse(m.data);
    if (x.type === "event") handle(x.event, true);
    else if (x.type === "error") { addSys(x.message, true); finish("failed", "bad"); }
    else if (x.type === "done") { ws.close(); }
  };
  ws.onclose = () => { if (S.running) finish("stopped", "neutral"); };
  S.atts = []; S.draft = ""; renderChips();
}
function busyReset() { Object.keys(busy).forEach(k => delete busy[k]); }
function stopRun() { if (S.ws) { S.running = false; S.ws.close(); } finish("stopped", "neutral"); addSys("Stopped. The models are no longer being asked anything."); }
function finish(label, cls) {
  S.running = false;
  ["orchestrator", "researcher", "innovator", "validator"].forEach(r => { untype(r); setBusy(r, ""); });
  const st = $("#stop", S.research); if (st) st.hidden = true;
  const lv = $("#live", S.research); if (lv) lv.classList.remove("on");
  if (!S.run.result) setPill(statusLabel(label), cls);
  setStatus(cls === "bad" ? "Run failed" : "Workspace ready", cls === "bad" ? "err" : "");
  updateGo();
}
function setPill(t, cls) { const p = $("#rwPill", S.research); if (p) { p.textContent = t; p.className = "pill " + (cls || ""); } }

async function openSession(sid) {
  try {
    const r = await fetch("/api/sessions/" + encodeURIComponent(sid)), s = await r.json();
    if (!r.ok) throw new Error(s.detail || "Not found");
    newRun(/^(RECOMMENDED|REJECTED)/.test(s.status) || (s.messages[0]?.data?.mode === "pipeline") ? "pipeline" : "panel", s.problem, true);
    S.running = false; S.run.replay = true;
    go("research");
    S.run.replay = true;
    S.research.dataset.replaying = "1";
    for (const ev of s.messages) handle(ev, false);
    const lv = $("#live", S.research); if (lv) lv.classList.remove("on");
    if (!S.run.result) setPill(statusLabel(s.status), statusClass(s.status));
    requestAnimationFrame(() => { layoutHub(); const f = feedEl(); f.scrollTop = 0; });
  } catch (e) { setStatus("Could not open that report", "err"); }
}

/* ---------- event handling ---------- */
const STOP = { passed: "passed the gate", near_threshold: "close enough to the pass score", no_progress: "stopped improving", max_attempts: "ran out of attempts",
  satisfied: "solution accepted", max_cycles: "ran out of cycles" };
const STAGE_NAME = { research: "Research", innovate: "Innovation", validate: "Validation" };

function handle(ev, live) {
  const d = ev.data || {}, k = ev.kind, st = ev.stage;
  if (S.run) S.run.replay = !live;
  const pipe = S.run.mode === "pipeline";
  switch (k) {
    case "session_start": {
      S.run.mode = d.mode === "pipeline" ? "pipeline" : "panel";
      (d.agents || []).forEach(a => { S.agents[a.role || a.key] = a; });
      $$("[data-mdl]", S.research).forEach(m => { m.textContent = modelLabel(m.closest("[data-node]").dataset.node); });
      if (d.attachments && d.attachments.length) {
        $("#filesCard", S.research).hidden = false;
        $("#rwFiles", S.research).innerHTML = d.attachments.map(a => chipHtml({ ...a, chars: a.chars }, false)).join("");
        if (pipe) step("attachments", "act");
      }
      if (d.lessons && d.lessons.length) addSys(`${d.lessons.length} lesson(s) from earlier runs will be applied so the same mistakes are not repeated.`);
      $("#rwSub", S.research).textContent = "· " + (pipe ? "live conversation" : "panel debate");
      requestAnimationFrame(layoutHub);
      break;
    }
    case "working":
      if (!live) break;
      // several calls of one role can overlap (parallel research shards): keep the bubble until the last one ends
      S.calls = S.calls || {};
      if (d.state === "start") { S.calls[ev.agent] = (S.calls[ev.agent] || 0) + 1; typing(ev.agent, d.activity); setBusy(ev.agent, d.activity); }
      else { S.calls[ev.agent] = Math.max(0, (S.calls[ev.agent] || 1) - 1); if (!S.calls[ev.agent]) { untype(ev.agent); setBusy(ev.agent, ""); } }
      break;
    case "stage_start":
      addDivider(d.title);
      if (pipe) { if (st === "attachments") step("attachments", "act"); else step(st, "act"); }
      break;
    case "dispatch": {
      const w = who(d.to);
      let body = `<p><b>@${esc(w.title)}</b> ${esc(d.text)}</p>`;
      if (d.retry) {
        body += `<div class="fix">Attempt ${d.attempt}. Your last answer scored <b>${d.previous_score}</b>/100.${d.fix_instruction ? ` <b>Fix:</b> ${esc(d.fix_instruction)}` : ""}</div>`
          + (d.root_causes && d.root_causes.length ? `<div class="k">Root causes</div>${ul(d.root_causes.map(r => `${r.type.replaceAll("_", " ")}: ${r.explanation}`))}` : "");
      }
      addMsg("orchestrator", body, { to: d.to, ev });
      if (live) fly("orchestrator", d.to);
      break;
    }
    case "agent_output": output(ev, d, live); break;
    case "attempt": grade(ev, d, live); break;
    case "stop":
      addSys(`${STAGE_NAME[d.stage] || d.stage}: ${STOP[d.reason] || d.reason} after ${d.attempts} attempt${d.attempts > 1 ? "s" : ""}. Using the ${d.returned} (score ${d.best_score}).`);
      step(d.stage, d.passed ? "done" : "fail", d.best_score);
      break;
    case "cycle_summary":
      addMsg("orchestrator", `<p>Cycle ${d.cycle}: <span class="vd ${d.verdict}">${esc(String(d.verdict).replaceAll("_", " "))}</span>, solution score <b>${d.solution_score}</b>/100.</p>
        <p>Decision: <b>${esc(STOP[d.decision] || d.decision)}</b></p>${sec("Sent back to the innovator", d.improve_next)}${sec("Extra research requested", d.research_questions)}`, { ev });
      break;
    case "lessons": if (d.lessons && d.lessons.length) addSys(`Saved ${d.saved} new lesson(s) for future runs: ${d.lessons.map(l => l.text).join(" · ")}`); break;
    case "info": addSys(`${ev.agent ? who(ev.agent).title + ": " : ""}${d.message}`); break;
    case "fatal": addSys(d.message, true); if (live) finish("failed", "bad"); break;
    case "result": result(ev, d, live); break;
    default: if (!pipe) panelEvent(ev, d, live);
  }
}

function output(ev, d, live) {
  const o = d.output || d, a = ev.agent, st = ev.stage;
  if (S.run.mode !== "pipeline") return panelEvent(ev, d, live);
  untype(a);
  if (live) fly(a, "orchestrator");
  if (st === "brief") {
    addMsg(a, `<p>${esc(o.restated_problem)}</p>${sec("Questions to answer", o.sub_questions)}${sec("Constraints", o.constraints)}${sec("Success criteria", o.success_criteria)}${sec("From your documents", o.source_material)}`, { ev, to: null });
    step("brief", "done");
  } else if (st === "research") {
    const top = o.findings.slice(0, 3);
    addMsg(a, `<p>${esc(o.summary || "Research finished.")}</p><p><b>${o.findings.length}</b> findings. Top sources:</p>${ul(top.map(f => `${f.id}: ${f.claim}`))}
      <details><summary>All findings and sources</summary><div class="scroll-x"><table><tr><th>Id</th><th>Finding</th><th>Source</th><th>Quote check</th></tr>${o.findings.map(f =>
        `<tr><td><b>${esc(f.id)}</b></td><td>${esc(f.claim)}<br><small>${esc(f.evidence)}</small>${f.quote ? `<br><small class="quote">“${esc(f.quote)}”</small>` : ""}</td><td>${link(f.source_url)}<br><small>${esc(f.confidence)} confidence</small></td><td>${vbadge(f.verification)}</td></tr>`).join("")}</table></div></details>
      ${o.dropped && o.dropped.length ? sec("Dropped: the quote is not on the cited page", o.dropped.map(f => `${f.id}: ${f.claim}`)) : ""}
      ${sec("Could not verify", o.gaps)}`, { ev, to: "orchestrator" });
  } else if (st === "innovate") {
    addMsg(a, `<p>${o.ideas.length} idea${o.ideas.length > 1 ? "s" : ""}, each built on the research:</p>${o.ideas.map(i => `<div class="idea"><b>${esc(i.id)} · ${esc(i.title)}</b>${esc(i.concept)}
      <small>Built on ${esc(i.based_on.join(", ") || "nothing")}</small><details><summary>How it works and how it could fail</summary>${sec("How it works", i.how_it_works)}${sec("Assumptions", i.key_assumptions)}${sec("Would fail if", i.what_would_make_it_fail)}</details></div>`).join("")}`, { ev, to: "orchestrator" });
  } else if (st === "validate") {
    addMsg(a, o.validations.map(x => `<div class="idea"><b>${esc(x.idea_id)} · <span class="vd ${x.verdict}">${esc(x.verdict.replaceAll("_", " "))}</span></b>
      ${x.failing_assumptions.length ? `<div class="k">Failing assumption</div>${ul(x.failing_assumptions.map(f => f.assumption + (f.why ? " - " + f.why : "")))}` : ""}${sec("Required changes", x.required_changes)}
      <details><summary>Red team${x.plan ? " and plan" : ""}</summary>${sec("How it could break", x.red_team)}${x.plan ? sec("Plan", (x.plan.milestones || []).map(m => `${m.name} (${m.duration}): ${m.deliverable}`)) : ""}</details></div>`).join(""), { ev, to: "orchestrator" });
  }
}
const VLABEL = { verified: "Quote found", partial: "Partly found", not_found: "Not on page", unreachable: "Page not readable", no_quote: "No quote" };
function vbadge(v) { return v ? `<span class="vb ${esc(v)}" title="${esc(VLABEL[v] || v)}">${esc(VLABEL[v] || v)}</span>` : ""; }
function evidenceLine(e) {
  if (!e) return "";
  const parts = ["verified", "partial", "not_found", "unreachable", "no_quote"].filter(k => e[k]).map(k => `${e[k]} ${VLABEL[k].toLowerCase()}`);
  return `<div class="k">Evidence check · ${e.score}/100</div><p class="evl">${esc(parts.join(" · ") || "nothing to check")}${e.uncovered && e.uncovered.length ? `<br>No usable finding for: ${esc(e.uncovered.join(", "))}` : ""}</p>`;
}
function grade(ev, d, live) {
  const role = STAGE_ROLE[d.stage] || "researcher", near = !d.passed && d.score >= d.threshold - 5;
  const crit = Object.entries(d.criteria || {}).map(([k, c]) => `<span title="${esc(c.reason)}">${esc(k.replaceAll("_", " "))} ${c.score}</span>`).join("");
  const body = `<div class="grade"><div class="ring ${d.passed ? "pass" : near ? "near" : ""}" style="--p:${Math.max(2, d.score)}"><span>${Math.round(d.score)}</span></div>
    <div><b>${esc(STAGE_NAME[d.stage] || d.stage)}, attempt ${d.attempt}</b><br>${d.passed ? "Passed the gate" : near ? "Close to the pass mark" : "Below the pass mark"} (${d.threshold} needed)</div></div>
    <div class="crit">${crit}</div>
    ${evidenceLine(d.evidence)}
    ${d.root_causes.length ? `<div class="k">Root causes found</div>${ul(d.root_causes.map(r => `${r.type.replaceAll("_", " ")} (${r.where}): ${r.explanation}`))}` : ""}
    ${d.urls ? sec("Sources that did not check out", Object.entries(d.urls).map(([u, s]) => `${s}: ${u}`)) : ""}
    ${d.passed ? "" : d.stop ? `<div class="fix">This is the end of the retries for this step.</div>` : `<div class="fix"><b>Sent back to ${esc(who(role).title)}:</b> ${esc(d.fix_instruction || "fix the root causes above")}</div>`}`;
  addMsg("orchestrator", body, { ev, to: role });
  if (live) fly("orchestrator", role);
  step(d.stage, d.passed ? "done" : "act", Math.round(d.score));
}

/* panel (three-way debate) events */
function panelEvent(ev, d, live) {
  const a = ev.agent, st = ev.stage, k = ev.kind;
  if (k === "stage_start") return;
  if (k === "agent_output") {
    const L = d.label ? `[${d.label}] ` : "";
    if (st === "propose") addMsg(a, `<p><b>${esc(L + d.title)}</b></p><p>${esc(d.approach)}</p><small>confidence ${esc(d.confidence)}</small>`, { ev });
    else if (st === "cross_exam") addMsg(a, d.critiques.map(c => { const f = c.flaws.find(x => x.severity === "high") || c.flaws[0]; return `<p><b>On ${esc(c.target)}:</b> ${esc(f ? f.issue : "no major flaw")}</p>`; }).join(""), { ev });
    else if (st === "debate") addMsg(a, `<p>Prefers <b>${esc(d.preferred_outcome)}</b>. Position: ${esc(d.updated_position.title)}</p>${sec("Still disagrees about", d.open_disagreements)}`, { ev });
    else if (st === "score") addMsg(a, `<p>Scored proposals ${esc(Object.keys(d.scores).join(", "))}.</p>`, { ev });
    else if (st === "ratify") addMsg(a, `<p><b class="vd ${d.verdict === "endorse" ? "FEASIBLE" : d.verdict === "reject" ? "NOT_FEASIBLE" : "FEASIBLE_WITH_CHANGES"}">${esc(d.verdict)}</b></p>${sec("Reservations", d.reservations)}${sec("Blocking", d.blocking_issues)}`, { ev });
  } else if (k === "draft") addMsg(a, `<p><b>${esc(d.recommended_solution.title)}</b></p><p>${esc(d.recommended_solution.summary)}</p>`, { ev });
  else if (k === "agent_error") addSys(`${who(a).title}: ${d.error}`, true);
  else if (k === "roles") addSys("Roles assigned: " + Object.entries(d.roles).map(([x, r]) => `${who(x).title} is the ${r.role}`).join(" · "));
  else if (k === "round_summary") addSys(`Round ${ev.round}: ${d.converged ? "the panel converged" : "still disagreeing"}`);
  else if (k === "ranking") addSys("Ranking: " + d.ranking.map(r => `${r.label} ${r.title} (${r.adjusted})`).join(" · "));
}

/* ---------- final report ---------- */
function result(ev, d, live) {
  S.run.result = d;
  if (S.run.mode !== "pipeline") return panelResult(d, live);
  const n = d.narrative, i = d.recommended_idea, v = d.validation, p = d.implementation_plan, s = d.scores;
  step("final", "done");
  const el = html(`<div class="card final" data-final><div class="bar"><span class="pill ${statusClass(d.verdict)}">${esc(statusLabel(d.verdict))}</span>
    <span class="pill neutral">confidence ${d.confidence}/100</span><span class="pill neutral">stopped: ${esc(STOP[d.stop_reason] || d.stop_reason)}</span><span class="pill neutral">${d.cycles.length} cycle${d.cycles.length > 1 ? "s" : ""}</span></div>
    <h2>${esc(n.headline || (i && i.title) || "No idea survived validation")}</h2>
    <div class="kpis"><div><b>${s.research}</b><small>Research</small></div><div><b>${s.innovate}</b><small>Innovation</small></div><div><b>${s.validate}</b><small>Validation</small></div><div><b>${s.solution}</b><small>Solution</small></div></div>
    ${i ? `<div class="k">Recommended idea ${esc(i.id)}</div><p><b>${esc(i.title)}</b></p><p>${esc(i.concept)}</p>` : ""}
    ${n.recommendation_summary ? `<p>${esc(n.recommendation_summary)}</p>` : ""}${n.why ? `<div class="k">Why</div><p>${esc(n.why)}</p>` : ""}${sec("How it fits your project", n.how_it_fits_the_project)}
    ${v ? `<div class="k">Validator verdict</div><p><b class="vd ${v.verdict}">${esc(v.verdict.replaceAll("_", " "))}</b></p>${sec("Required changes", v.required_changes)}${v.failing_assumptions.length ? sec("Failing assumptions", v.failing_assumptions.map(f => f.assumption + (f.why ? " - " + f.why : ""))) : ""}` : ""}
    ${p ? `<div class="k">Implementation plan</div><div class="scroll-x"><table><tr><th>Milestone</th><th>Deliverable</th><th>Duration</th><th>Depends on</th></tr>${(p.milestones || []).map(m => `<tr><td>${esc(m.name)}</td><td>${esc(m.deliverable)}</td><td>${esc(m.duration)}</td><td>${esc(m.depends_on)}</td></tr>`).join("")}</table></div>
      ${sec("Tech stack", p.tech_stack)}${sec("Data needed", p.data_needed)}${sec("Success metrics", (p.validation_metrics || []).map(m => `${m.metric} → ${m.target}`))}${sec("Plan risks", (p.risks || []).map(m => `${m.risk} → ${m.mitigation}`))}` : ""}
    ${sec("Open risks", n.open_risks)}${sec("What changed across cycles", n.what_changed_across_cycles)}${sec("Next actions", n.next_actions)}
    ${n.confidence_notes ? `<div class="k">Confidence notes</div><p>${esc(n.confidence_notes)}</p>` : ""}
    ${d.evidence.length ? `<div class="k">Evidence</div><ul>${d.evidence.map(f => `<li><b>${esc(f.id)}</b> ${esc(f.claim)} ${vbadge(f.verification)}<br>${link(f.source_url)}</li>`).join("")}</ul>` : ""}
    <div class="acts"><button class="btn sm" data-act="copy" type="button">Copy as Markdown</button><button class="btn ghost sm" data-act="md" type="button">Download .md</button><button class="btn ghost sm" data-act="json" type="button">Download .json</button></div></div>`);
  stick(f => f.append(el));
  setPill(statusLabel(d.verdict), statusClass(d.verdict));
  if (live) { finish("done", ""); setStatus("Research complete"); }
}
function panelResult(d, live) {
  const f = d.final, s = f.recommended_solution;
  const el = html(`<div class="card final" data-final><div class="bar"><span class="pill ${statusClass(d.status)}">${esc(statusLabel(d.status))}</span><span class="pill neutral">rounds ${d.rounds_run}</span></div>
    <h2>${esc(s.title)}</h2><p>${esc(s.summary)}</p>${sec("Design", s.design)}${sec("Steps", s.steps)}<div class="k">Why it was selected</div><p>${esc(f.why_selected)}</p>
    ${f.remaining_disagreements.length ? `<div class="k">Unresolved disagreements</div><ul>${f.remaining_disagreements.map(x => `<li><b>${esc(x.topic)}</b>: ${esc(x.positions)}</li>`).join("")}</ul>` : ""}
    ${f.risks.length ? `<div class="k">Risks</div><ul>${f.risks.map(x => `<li>${esc(x.risk)} → ${esc(x.mitigation)}</li>`).join("")}</ul>` : ""}${sec("Next steps", f.next_steps)}
    <div class="acts"><button class="btn ghost sm" data-act="json" type="button">Download .json</button></div></div>`);
  stick(fe => fe.append(el));
  setPill(statusLabel(d.status), statusClass(d.status));
  if (live) { finish("done", ""); setStatus("Debate complete"); }
}

function toMarkdown(r) {
  const n = r.narrative, i = r.recommended_idea, v = r.validation, p = r.implementation_plan, L = [];
  const list = (t, a) => { if (a && a.length) { L.push(`\n**${t}**`); a.forEach(x => L.push(`- ${x}`)); } };
  L.push(`# ${n.headline || (i && i.title) || "Research report"}`, `\n**Problem:** ${r.problem}`, `\n**Verdict:** ${r.verdict.replaceAll("_", " ")} · confidence ${r.confidence}/100 · stopped: ${STOP[r.stop_reason] || r.stop_reason}`);
  L.push(`\nScores: research ${r.scores.research}, innovation ${r.scores.innovate}, validation ${r.scores.validate}, solution ${r.scores.solution}`);
  if (i) L.push(`\n## Recommended idea: ${i.title}\n\n${i.concept}`);
  if (n.recommendation_summary) L.push(`\n${n.recommendation_summary}`);
  if (n.why) L.push(`\n**Why:** ${n.why}`);
  list("How it fits the project", n.how_it_fits_the_project);
  if (v) { L.push(`\n## Validator verdict: ${v.verdict.replaceAll("_", " ")}`); list("Required changes", v.required_changes); list("Failing assumptions", v.failing_assumptions.map(f => f.assumption + (f.why ? " - " + f.why : ""))); }
  if (p) {
    L.push("\n## Implementation plan", "\n| Milestone | Deliverable | Duration | Depends on |", "|---|---|---|---|");
    (p.milestones || []).forEach(m => L.push(`| ${m.name} | ${m.deliverable} | ${m.duration} | ${m.depends_on || ""} |`));
    list("Tech stack", p.tech_stack); list("Data needed", p.data_needed); list("Success metrics", (p.validation_metrics || []).map(m => `${m.metric} → ${m.target}`));
    list("Plan risks", (p.risks || []).map(m => `${m.risk} → ${m.mitigation}`));
  }
  list("Open risks", n.open_risks); list("Next actions", n.next_actions);
  if (r.evidence.length) { L.push("\n## Evidence"); r.evidence.forEach(f => L.push(`- **${f.id}** ${f.claim} (${f.source_url})`)); }
  return L.join("\n");
}
function download(name, text, type) {
  const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([text], { type })); a.download = name; document.body.append(a); a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
}
function roomClick(e) {
  const b = e.target.closest("[data-act]"); if (!b || !b.dataset.act || !S.run || !S.run.result) return;
  const r = S.run.result, slug = (r.problem || "report").toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 40) || "report";
  if (b.dataset.act === "json") download(slug + ".json", JSON.stringify(r, null, 2), "application/json");
  else if (b.dataset.act === "md") download(slug + ".md", toMarkdown(r), "text/markdown");
  else if (b.dataset.act === "copy") {
    const md = toMarkdown(r), done = () => { b.textContent = "Copied"; setTimeout(() => { b.textContent = "Copy as Markdown"; }, 1500); };
    (navigator.clipboard ? navigator.clipboard.writeText(md) : Promise.reject()).then(done, () => { download(slug + ".md", md, "text/markdown"); });
  }
}

route();
