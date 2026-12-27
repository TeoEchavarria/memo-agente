/* memo-agente workspace — shared helpers: formatting, network, dialogs and data loaders.
   Plain scripts, no build step. Reads go through nginx (Memo read-only, worker state files);
   writes only go to /api/settings and always carry the confirmation header. */
"use strict";

const $ = (sel, el = document) => el.querySelector(sel);
const view = $("#view");
const crumbs = $("#crumbs");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/* ---------- formatting ---------- */
const nf = new Intl.NumberFormat("en-US");
const fmtInt = (n) => nf.format(Math.round(n || 0));
const fmtUsd = (n) => "$" + (n || 0).toFixed((n || 0) < 10 ? 3 : 2);
const fmtDur = (s) => {
  if (s === null || s === undefined || Number.isNaN(s)) return "–";
  if (s < 60) return s.toFixed(s < 10 ? 1 : 0) + "s";
  const m = Math.floor(s / 60);
  return m + "m " + String(Math.round(s % 60)).padStart(2, "0") + "s";
};
const fmtTime = (ms) => (ms ? new Date(ms).toLocaleString("en-US", { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" }) : "–");
/* Fecha del servidor -> milisegundos. Entiende `Z`, `+00:00` y fechas sin zona (los servicios las escriben en UTC); NaN si no se entiende. */
function parseFecha(v) {
  if (v == null || v === "") return NaN;
  if (typeof v === "number") return v;
  const s = String(v).trim();
  return Date.parse(/(Z|[+-]\d\d:?\d\d)$/.test(s) ? s : s + "Z");
}
const fmtAgo = (ms) => {
  if (!Number.isFinite(ms)) return "–";
  const s = Math.max(0, (Date.now() - ms) / 1000);
  if (s < 90) return "just now";
  if (s < 5400) return Math.round(s / 60) + " min ago";
  if (s < 129600) return Math.round(s / 3600) + " h ago";
  return Math.round(s / 86400) + " d ago";
};
const fmtIn = (ms) => {
  const s = (ms - Date.now()) / 1000;
  if (s < 90) return "in a moment";
  if (s < 5400) return "in " + Math.round(s / 60) + " min";
  if (s < 129600) return "in " + Math.round(s / 3600) + " h";
  return "in " + Math.round(s / 86400) + " d";
};
const fmtBytes = (n) => (n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(1) + " KB" : (n / 1048576).toFixed(1) + " MB");
const sum = (xs, k) => xs.reduce((a, x) => a + (x[k] || 0), 0);
const slug = (s) => String(s).toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60);

/* ---------- icons ---------- */
const ICON = {
  ok: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="8" r="6.2"/><path d="M5.2 8.2l2 2 3.6-4"/></svg>',
  bad: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="8" r="6.2"/><path d="M5.8 5.8l4.4 4.4M10.2 5.8l-4.4 4.4"/></svg>',
  warn: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M8 2.2l6.2 11H1.8z"/><path d="M8 6.5v3M8 11.6v.1"/></svg>',
  idle: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="8" cy="8" r="6.2"/></svg>',
  run: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M8 1.8a6.2 6.2 0 106.2 6.2"/></svg>',
  folder: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><path d="M2 4.5A1.5 1.5 0 013.5 3h2.6l1.4 1.6h5A1.5 1.5 0 0114 6.1v5.4a1.5 1.5 0 01-1.5 1.5h-9A1.5 1.5 0 012 11.5z"/></svg>',
  file: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><path d="M4 2.5h5l3 3v8H4z"/><path d="M9 2.5v3h3"/></svg>',
  table: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><rect x="2" y="3" width="12" height="10" rx="1.5"/><path d="M2 6.5h12M6 6.5V13"/></svg>',
  db: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5"><ellipse cx="8" cy="4" rx="5" ry="2"/><path d="M3 4v8c0 1.1 2.2 2 5 2s5-.9 5-2V4M3 8c0 1.1 2.2 2 5 2s5-.9 5-2"/></svg>',
  refresh: '<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M13.5 8a5.5 5.5 0 11-1.6-3.9M13.5 2.5v3h-3"/></svg>',
  plus: '<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><path d="M8 3v10M3 8h10"/></svg>',
  agent: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><rect x="3" y="5" width="10" height="7.5" rx="2"/><path d="M8 5V2.8M6 8.6v.1M10 8.6v.1"/></svg>',
  job: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><rect x="2.5" y="2.5" width="11" height="4" rx="1"/><rect x="2.5" y="9.5" width="11" height="4" rx="1"/><path d="M8 6.5v3"/></svg>',
  cond: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><path d="M8 2l5 6-5 6-5-6z"/></svg>',
  gear: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><path d="M3 4h10M3 8h10M3 12h10"/></svg>',
};
Object.assign(ICON, {
  star: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"><path d="M8 1.9l1.8 3.7 4 .6-2.9 2.8.7 4L8 11.1l-3.6 1.9.7-4L2.2 6.2l4-.6z"/></svg>',
  starOn: '<svg viewBox="0 0 16 16" fill="currentColor" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"><path d="M8 1.9l1.8 3.7 4 .6-2.9 2.8.7 4L8 11.1l-3.6 1.9.7-4L2.2 6.2l4-.6z"/></svg>',
  play: '<svg viewBox="0 0 16 16" fill="currentColor"><path d="M5 3.2v9.6L12.6 8z"/></svg>',
  copy: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"><rect x="5.5" y="5.5" width="8" height="8" rx="1.5"/><path d="M10.5 5.5v-2a1 1 0 00-1-1h-6a1 1 0 00-1 1v6a1 1 0 001 1h2"/></svg>',
  ban: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="8" cy="8" r="5.8"/><path d="M3.9 12.1l8.2-8.2"/></svg>',
  trash: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M2.5 4.5h11M6 4.5V3h4v1.5M4 4.5l.6 8.5h6.8l.6-8.5M6.8 7v4M9.2 7v4"/></svg>',
  pencil: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"><path d="M10.8 2.8l2.4 2.4-7.6 7.6-3.2.8.8-3.2z"/></svg>',
  chev: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M6 3.5L10.5 8 6 12.5"/></svg>',
  caret: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M4 6l4 4 4-4"/></svg>',
  person: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><circle cx="8" cy="5.5" r="2.7"/><path d="M2.8 13.5c.6-2.6 2.6-4 5.2-4s4.6 1.4 5.2 4"/></svg>',
  kebab: '<svg viewBox="0 0 16 16" fill="currentColor"><circle cx="8" cy="3" r="1.3"/><circle cx="8" cy="8" r="1.3"/><circle cx="8" cy="13" r="1.3"/></svg>',
  ext: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M9 2.5h4.5V7M13.5 2.5L7.5 8.5M11.5 9.5v3a1 1 0 01-1 1h-6a1 1 0 01-1-1v-6a1 1 0 011-1h3"/></svg>',
  search: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><circle cx="7" cy="7" r="4.5"/><path d="M10.5 10.5L14 14"/></svg>',
  fit: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M2.5 6V2.5H6M10 2.5h3.5V6M13.5 10v3.5H10M6 13.5H2.5V10"/></svg>',
  zin: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M8 3v10M3 8h10"/></svg>',
  cross: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M4.5 4.5l7 7M11.5 4.5l-7 7"/></svg>',
  flag: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M4 14V2.5M4 3h7.5l-1.8 2.7L11.5 8.5H4"/></svg>',
  cloud: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M4.6 12.5a2.8 2.8 0 01-.3-5.6 3.9 3.9 0 017.5.6 2.5 2.5 0 01-.3 5z"/></svg>',
  step: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="10" height="10" rx="2"/><path d="M6 8h4"/></svg>',
  zout: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M3 8h10"/></svg>',
  script: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M5.5 5L2.5 8l3 3M10.5 5l3 3-3 3M9 3.5L7 12.5"/></svg>',
  check: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 8.5l3 3 6-7"/></svg>',
  send: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M2.5 8l11-5-4 11-2-4.5z"/></svg>',
  jobs: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="4" cy="4" r="1.7"/><circle cx="12" cy="4" r="1.7"/><circle cx="8" cy="12" r="1.7"/><path d="M5.5 5l1.8 5.4M10.5 5L8.7 10.4"/></svg>',
  catalog: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"><rect x="3.5" y="2.5" width="9" height="11" rx="1.5"/><path d="M6 5.5h4"/></svg>',
  schema: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><ellipse cx="8" cy="4" rx="5" ry="2"/><path d="M3 4v8c0 1.1 2.2 2 5 2s5-.9 5-2V4M3 8c0 1.1 2.2 2 5 2s5-.9 5-2"/></svg>',
  volume: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"><path d="M2 4.5A1.5 1.5 0 013.5 3h2.6l1.4 1.6h5A1.5 1.5 0 0114 6.1v5.4a1.5 1.5 0 01-1.5 1.5h-9A1.5 1.5 0 012 11.5z"/><path d="M6 10.5l2-2 2 2"/></svg>',
  bolt: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"><path d="M9 1.8L3.5 9h4l-.5 5.2L12.5 7h-4z"/></svg>',
});
const STATUS_KIND = { Succeeded: "ok", Failed: "bad", "Upstream failed": "bad", Running: "run", Pending: "idle", Skipped: "idle", Excluded: "idle", Canceled: "idle" };
const status = (kind, label) => `<span class="status ${kind}">${ICON[kind]}${esc(label)}</span>`;
const runStatus = (st) => status(STATUS_KIND[st] || "idle", st || "–");

/* ---------- network ---------- */
class HttpError extends Error { constructor(code, detail) { super(detail || "HTTP " + code); this.code = code; this.detail = detail || ""; } }
async function getJson(url, opts) {
  const r = await fetch(url, { cache: "no-store", ...opts });
  if (!r.ok) throw new HttpError(r.status);
  return r.json();
}
async function send(method, path, body) {
  const r = await fetch("/api/settings" + path, {
    method, cache: "no-store",
    headers: { "Content-Type": "application/json", "X-Requested-With": "memo-agente" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data = null;
  try { data = await r.json(); } catch { /* sin cuerpo */ }
  if (!r.ok) throw new HttpError(r.status, (data && data.detail) || "The request failed (" + r.status + ").");
  return data;
}
async function sendRaw(method, path, body, type) {
  const r = await fetch("/api/settings" + path, { method, cache: "no-store", headers: { "Content-Type": type || "application/octet-stream", "X-Requested-With": "memo-agente" }, body });
  let data = null;
  try { data = await r.json(); } catch { /* sin cuerpo */ }
  if (!r.ok) throw new HttpError(r.status, (data && data.detail) || "The request failed (" + r.status + ").");
  return data;
}
const S = {
  putRaw: (p, blob, type) => sendRaw("PUT", p, blob, type),
  patch: (p, b) => send("PATCH", p, b),
  get: (p) => getJson("/api/settings" + p),
  put: (p, b) => send("PUT", p, b),
  post: (p, b) => send("POST", p, b || {}),
  del: (p) => send("DELETE", p),
};
let readOnly = false;
const canWrite = () => !readOnly;
S.get("/connections").then((c) => { readOnly = !!c.read_only; }).catch(() => {});

/* ---------- scope (C3): My work · one per team · All teams. URL → localStorage → mine. The API does the filtering. ---------- */
let ME = { login: null, name: null, scopes: [{ id: "all", label: "All teams" }] };
let SCOPE = "all";
const scopeIds = () => ME.scopes.map((s) => s.id);
const scopeFromUrl = () => new URLSearchParams(location.hash.split("?")[1] || "").get("scope");
const scopeLabel = () => (ME.scopes.find((s) => s.id === SCOPE) || {}).label || SCOPE;
const scoped = () => SCOPE !== "all" && ME.scopes.length > 1;
const withScope = (p) => p + (p.includes("?") ? "&" : "?") + "scope=" + encodeURIComponent(SCOPE);
function pickScope() {
  const ids = scopeIds();
  let saved = null;
  try { saved = localStorage.getItem("memo.scope"); } catch { /* sin storage */ }
  const want = [scopeFromUrl(), saved, "mine"].find((x) => x && ids.includes(x));
  return want || "all";
}
let AGENT = null;   // E1: identidad de esta instancia (AGENTE_ID o nombre de la máquina)
const ME_READY = S.get("/me").then((m) => { if (m && m.agent) AGENT = m.agent; if (m && Array.isArray(m.scopes) && m.scopes.length) ME = m; }).catch(() => {}).then(() => { SCOPE = pickScope(); });

/* ---------- empty states and errors ---------- */
function empty(title, body) { return `<div class="empty"><strong>${esc(title)}</strong>${body || ""}</div>`; }
function errorBox(e, what) {
  if (e instanceof HttpError && (e.code === 401 || e.code === 403)) return empty(`${what} rejected the request`, "Check the token in <a href=\"#/catalog/connections\">Connections</a>.");
  if (e instanceof HttpError && e.code >= 500) return empty(`Can't reach ${what}`, "Check its address and that the service is up. See <a href=\"#/catalog/connections\">Connections</a>.");
  return empty(`Couldn't load ${what}`, esc(e.message || e));
}
const loading = '<div style="padding:16px"><div class="skeleton" style="width:60%"></div></div>';

/* ---------- toasts and dialogs ---------- */
function toast(msg, kind = "ok") {
  let box = $("#toasts");
  if (!box) { box = document.createElement("div"); box.id = "toasts"; box.setAttribute("aria-live", "polite"); document.body.appendChild(box); }
  const t = document.createElement("div");
  t.className = "toast " + kind;
  t.textContent = msg;
  box.appendChild(t);
  setTimeout(() => t.remove(), 4200);
}

/* openForm({title, html, submit, danger, wide, onSubmit(formEl) -> promise, extra:[{label, danger, onClick}]})
   The dialog stays open and shows the server's message when onSubmit throws. */
function openForm({ title, html, submit = "Save", wide = false, xl = false, onSubmit, extra = [] }) {
  const dlg = document.createElement("dialog");
  dlg.className = "modal" + (wide ? " wide" : "") + (xl ? " xl" : "");
  dlg.innerHTML = `<form method="dialog" novalidate><header><h2>${esc(title)}</h2><button type="button" class="btn icon" data-close aria-label="Close">×</button></header>
    <div class="body">${html}</div><div class="form-error" role="alert" hidden></div>
    <footer>${extra.map((x, i) => `<button type="button" class="btn ${x.danger ? "danger" : ""}" data-extra="${i}">${esc(x.label)}</button>`).join("")}<span class="grow"></span>
    <button type="button" class="btn" data-close>Cancel</button>${onSubmit ? `<button type="submit" class="btn primary">${esc(submit)}</button>` : ""}</footer></form>`;
  document.body.appendChild(dlg);
  const form = $("form", dlg), err = $(".form-error", dlg);
  const close = () => { dlg.close(); dlg.remove(); };
  const fail = (e) => { err.textContent = e.message || String(e); err.hidden = false; };
  dlg.addEventListener("cancel", (ev) => { ev.preventDefault(); close(); });
  dlg.addEventListener("click", (ev) => { if (ev.target === dlg) close(); });
  dlg.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", close));
  extra.forEach((x, i) => $(`[data-extra="${i}"]`, dlg).addEventListener("click", async () => { err.hidden = true; try { await x.onClick(form, close); } catch (e) { fail(e); } }));
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const btn = $("button[type=submit]", dlg), etiqueta = btn.innerHTML;
    btn.disabled = true; err.hidden = true;
    btn.innerHTML = `<span class="spin" aria-hidden="true"></span> ${etiqueta.replace(/[.…]+$/, "")}…`;        // se ve que esta trabajando
    try { await onSubmit(form, close); } catch (e) { fail(e); } finally { btn.disabled = false; btn.innerHTML = etiqueta; }
  });
  dlg.showModal();
  const first = $("input:not([type=hidden]):not([disabled]), textarea, select", dlg);
  if (first) first.focus();
  return { close, dlg };
}
const confirmBox = (title, text, label, onYes) => openForm({ title, html: `<p>${text}</p>`, submit: label, onSubmit: async (f, close) => { await onYes(); close(); } });

/* ---------- worker state: job definitions' runs, written by the worker ---------- */
async function loadJobState() {
  try { return await getJson("/files/jobs-estado.json"); } catch { return { jobs: {} }; }
}
const TRIGGER = { programada: "Scheduled", manual: "Manual" };
const triggerLabel = (t) => TRIGGER[t] || (String(t).startsWith("job:") ? "Job" : t || "–");
const runDuration = (r) => (r.inicio && r.fin ? (Date.parse(r.fin) - Date.parse(r.inicio)) / 1000 : null);

/* ---------- auto refresh ---------- */
let timer = null;
function schedule(fn) { clearInterval(timer); timer = setInterval(() => { if (!document.hidden && !document.querySelector("dialog[open]")) fn(); }, 15000); }
const stamp = () => "Updated " + new Date().toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", second: "2-digit" });
