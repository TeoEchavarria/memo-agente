/* memo-agente workspace: Job runs, Usage y Catalog (Tables, Volumes, Connections).
   Solo lee. Todo pasa por nginx (ver nginx/default.conf.template): MLflow por lista blanca, Memo con el
   token puesto por el servidor, y los archivos del agente en solo lectura. Sin dependencias ni build. */
"use strict";

const EXPERIMENT = "memo-agente";
const $ = (sel, el = document) => el.querySelector(sel);
const view = $("#view");
const crumbs = $("#crumbs");

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/* ---------- formato ---------- */
const nf = new Intl.NumberFormat("en-US");
const fmtInt = (n) => nf.format(Math.round(n || 0));
const fmtUsd = (n) => "$" + (n || 0).toFixed((n || 0) < 10 ? 3 : 2);
const fmtDur = (s) => {
  if (!s && s !== 0) return "–";
  if (s < 60) return s.toFixed(s < 10 ? 1 : 0) + "s";
  const m = Math.floor(s / 60);
  return m + "m " + String(Math.round(s % 60)).padStart(2, "0") + "s";
};
const fmtTime = (ms) => (ms ? new Date(ms).toLocaleString("en-US", { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" }) : "–");
const fmtAgo = (ms) => {
  const s = Math.max(0, (Date.now() - ms) / 1000);
  if (s < 90) return "just now";
  if (s < 5400) return Math.round(s / 60) + " min ago";
  if (s < 129600) return Math.round(s / 3600) + " h ago";
  return Math.round(s / 86400) + " d ago";
};
const fmtBytes = (n) => (n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(1) + " KB" : (n / 1048576).toFixed(1) + " MB");

/* ---------- iconos de estado ---------- */
const ICON = {
  ok: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="8" r="6.2"/><path d="M5.2 8.2l2 2 3.6-4"/></svg>',
  bad: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="8" r="6.2"/><path d="M5.8 5.8l4.4 4.4M10.2 5.8l-4.4 4.4"/></svg>',
  warn: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M8 2.2l6.2 11H1.8z"/><path d="M8 6.5v3M8 11.6v.1"/></svg>',
  idle: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="8" cy="8" r="6.2"/></svg>',
  folder: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><path d="M2 4.5A1.5 1.5 0 013.5 3h2.6l1.4 1.6h5A1.5 1.5 0 0114 6.1v5.4a1.5 1.5 0 01-1.5 1.5h-9A1.5 1.5 0 012 11.5z"/></svg>',
  file: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><path d="M4 2.5h5l3 3v8H4z"/><path d="M9 2.5v3h3"/></svg>',
  table: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><rect x="2" y="3" width="12" height="10" rx="1.5"/><path d="M2 6.5h12M6 6.5V13"/></svg>',
  db: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5"><ellipse cx="8" cy="4" rx="5" ry="2"/><path d="M3 4v8c0 1.1 2.2 2 5 2s5-.9 5-2V4M3 8c0 1.1 2.2 2 5 2s5-.9 5-2"/></svg>',
  refresh: '<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M13.5 8a5.5 5.5 0 11-1.6-3.9M13.5 2.5v3h-3"/></svg>',
};
const status = (kind, label) => `<span class="status ${kind}">${ICON[kind]}${esc(label)}</span>`;

/* ---------- red ---------- */
class HttpError extends Error { constructor(code) { super("HTTP " + code); this.code = code; } }
async function getJson(url, opts) {
  const r = await fetch(url, opts);
  if (!r.ok) throw new HttpError(r.status);
  return r.json();
}

/* ---------- MLflow (corridas del agente) ---------- */
let runsCache = null;
async function loadRuns(force = false) {
  if (runsCache && !force && Date.now() - runsCache.at < 8000) return runsCache.runs;
  let exp;
  try {
    exp = await getJson("/api/mlflow/experiments/get-by-name?experiment_name=" + encodeURIComponent(EXPERIMENT));
  } catch (e) {
    if (e.code === 404) { runsCache = { at: Date.now(), runs: [] }; return []; }   // aun no hay experimento
    throw e;
  }
  const out = [];
  let token;
  for (let i = 0; i < 5; i++) {
    const body = { experiment_ids: [exp.experiment.experiment_id], max_results: 500, order_by: ["attributes.start_time DESC"] };
    if (token) body.page_token = token;
    const page = await getJson("/api/mlflow/runs/search", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    out.push(...(page.runs || []).map(normRun));
    token = page.next_page_token;
    if (!token) break;
  }
  runsCache = { at: Date.now(), runs: out };
  return out;
}
function normRun(r) {
  const m = Object.fromEntries((r.data.metrics || []).map((x) => [x.key, x.value]));
  const t = Object.fromEntries((r.data.tags || []).map((x) => [x.key, x.value]));
  return {
    id: r.info.run_id, name: r.info.run_name || r.info.run_id.slice(0, 8), start: Number(r.info.start_time),
    job: t.modo || "–", task: t.tarea_id || "", ok: t.resultado !== "error", error: t.error || "", session: t.sesion || "",
    tokens: m.tokens || 0, cache: m.tokens_cache_lectura || 0, usd: m.usd || 0, dur: m.duracion_s ?? null, turns: m.turnos || 0,
  };
}

/* ---------- estados vacios y errores ---------- */
function empty(title, body) { return `<div class="empty"><strong>${esc(title)}</strong>${body}</div>`; }
function errorBox(e, what) {
  if (e instanceof HttpError && (e.code === 401 || e.code === 403)) return empty(`${what} rejected the request`, "Check <code>MEMO_TOKEN</code> in <code>.env</code> and restart the <code>ui</code> container.");
  if (e instanceof HttpError && e.code >= 500) return empty(`Can't reach ${what}`, "Check the address in <code>.env</code> (<code>MEMO_URL</code>) and that the service is up. See Connections.");
  return empty(`Couldn't load ${what}`, esc(e.message || e));
}

/* ---------- Job runs ---------- */
const runsState = { job: "all", status: "all", q: "", sort: "start", dir: -1 };

async function pageRuns() {
  view.innerHTML = `<h1>Job runs</h1><p class="sub">Every call the worker makes to Claude, with its cost and result.</p>
    <div class="toolbar">
      <div class="seg" id="seg-job" role="group" aria-label="Job"></div>
      <div class="seg" id="seg-status" role="group" aria-label="Status"></div>
      <input type="search" id="q" placeholder="Filter by run or task id" aria-label="Filter runs">
      <button class="btn icon" id="reload" aria-label="Refresh" title="Refresh">${ICON.refresh}</button>
      <span class="muted" id="stamp"></span>
    </div>
    <div class="panel"><div class="table-wrap" id="grid"><div style="padding:16px"><div class="skeleton" style="width:60%"></div></div></div></div>`;
  const draw = (runs) => {
    const seg = (el, key, opts) => {
      el.innerHTML = opts.map(([v, l]) => `<button type="button" data-v="${v}" aria-pressed="${runsState[key] === v}">${l}</button>`).join("");
      el.onclick = (ev) => { const b = ev.target.closest("button"); if (b) { runsState[key] = b.dataset.v; draw(runs); } };
    };
    seg($("#seg-job"), "job", [["all", "All jobs"], ["triaje", "triaje"], ["preparar", "preparar"], ["ejecutar", "ejecutar"]]);
    seg($("#seg-status"), "status", [["all", "Any status"], ["ok", "Succeeded"], ["bad", "Failed"]]);
    $("#q").value = runsState.q;
    $("#q").oninput = (ev) => { runsState.q = ev.target.value; drawGrid(runs); };
    drawGrid(runs);
  };
  const drawGrid = (runs) => {
    const q = runsState.q.trim().toLowerCase();
    let rows = runs.filter((r) => (runsState.job === "all" || r.job === runsState.job) && (runsState.status === "all" || (runsState.status === "ok") === r.ok)
      && (!q || r.name.toLowerCase().includes(q) || r.task.toLowerCase().includes(q)));
    const k = runsState.sort, d = runsState.dir;
    rows = rows.slice().sort((a, b) => ((a[k] ?? 0) - (b[k] ?? 0)) * d);
    const th = (key, label, cls = "") => `<th class="${cls}" aria-sort="${runsState.sort === key ? (d > 0 ? "ascending" : "descending") : "none"}"><button type="button" data-sort="${key}">${label}${runsState.sort === key ? (d > 0 ? " ↑" : " ↓") : ""}</button></th>`;
    $("#grid").innerHTML = rows.length
      ? `<table><thead><tr>${th("start", "Start time")}<th>Run</th><th>Job</th><th>Status</th>${th("dur", "Duration", "r")}${th("tokens", "Tokens", "r")}${th("usd", "Cost", "r")}</tr></thead><tbody>${rows.map((r) =>
        `<tr class="click" data-id="${esc(r.id)}"><td class="num">${fmtTime(r.start)}</td><td class="trunc"><a href="#/runs/${esc(r.id)}">${esc(r.name)}</a></td><td>${esc(r.job)}</td>
         <td>${r.ok ? status("ok", "Succeeded") : status("bad", "Failed")}</td><td class="r num">${fmtDur(r.dur)}</td><td class="r num">${fmtInt(r.tokens)}</td><td class="r num">${fmtUsd(r.usd)}</td></tr>`).join("")}</tbody></table>`
      : runs.length ? empty("No runs match these filters", "Clear the filters to see all runs.")
        : empty("No runs yet", "Runs show up here after the worker calls Claude. Turn on tracking with <code>OBS=1</code> and <code>MLFLOW_TRACKING_URI=http://mlflow:5000</code> in <code>.env</code>.");
    $("#grid").onclick = (ev) => {
      const h = ev.target.closest("[data-sort]");
      if (h) { const key = h.dataset.sort; runsState.dir = runsState.sort === key ? -runsState.dir : -1; runsState.sort = key; drawGrid(runs); return; }
      const tr = ev.target.closest("tr[data-id]");
      if (tr && !ev.target.closest("a")) location.hash = "#/runs/" + tr.dataset.id;
    };
  };
  const load = async (force) => {
    try {
      const runs = await loadRuns(force);
      draw(runs);
      $("#stamp").textContent = "Updated " + new Date().toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", second: "2-digit" });
    } catch (e) { $("#grid").innerHTML = errorBox(e, "MLflow"); }
  };
  $("#reload").onclick = () => load(true);
  await load(false);
  schedule(() => load(true));
}

async function pageRun(id) {
  crumbs.innerHTML = `<a href="#/runs">Job runs</a> / ${esc(id.slice(0, 8))}`;
  view.innerHTML = `<div class="skeleton" style="width:40%"></div>`;
  try {
    const run = (await loadRuns()).find((r) => r.id === id);
    if (!run) { view.innerHTML = empty("Run not found", `It may be older than the list shows. <a href="#/runs">Back to Job runs</a>`); return; }
    view.innerHTML = `<h1>${esc(run.name)}</h1><p class="sub">${run.ok ? status("ok", "Succeeded") : status("bad", "Failed")} &nbsp; ${esc(fmtTime(run.start))}</p>
      <div class="detail">
        <div class="panel"><div class="kv">
          <div class="k">Job</div><div>${esc(run.job)}</div>
          <div class="k">Task id</div><div class="mono">${esc(run.task || "–")}</div>
          <div class="k">Claude session</div><div class="mono">${esc(run.session || "–")}</div>
          <div class="k">Run id</div><div class="mono">${esc(run.id)}</div>
          <div class="k">Started</div><div>${esc(fmtTime(run.start))}</div>
        </div>${run.error ? `<div class="errbox">${esc(run.error)}</div>` : ""}</div>
        <div class="panel"><div class="kv">
          <div class="k">Duration</div><div class="num">${fmtDur(run.dur)}</div>
          <div class="k">Cost</div><div class="num">${fmtUsd(run.usd)}</div>
          <div class="k">Tokens</div><div class="num">${fmtInt(run.tokens)}</div>
          <div class="k">Cached reads</div><div class="num">${fmtInt(run.cache)}</div>
          <div class="k">Turns</div><div class="num">${fmtInt(run.turns)}</div>
        </div></div>
      </div>`;
  } catch (e) { view.innerHTML = errorBox(e, "MLflow"); }
}

/* ---------- Usage ---------- */
const usageState = { days: 30 };
const JOB_COLORS = { triaje: "var(--bar-1)", preparar: "var(--bar-2)", ejecutar: "var(--bar-3)" };

async function pageUsage() {
  view.innerHTML = `<h1>Usage</h1><p class="sub">What the worker spends on Claude, by day and by job.</p>
    <div class="toolbar"><div class="seg" id="seg-days" role="group" aria-label="Period"></div></div>
    <div class="panel" id="usage"><div style="padding:16px"><div class="skeleton" style="width:50%"></div></div></div>
    <div id="budget"></div>`;
  const seg = $("#seg-days");
  const draw = async () => {
    seg.innerHTML = [7, 30, 90].map((d) => `<button type="button" data-d="${d}" aria-pressed="${usageState.days === d}">Last ${d} days</button>`).join("");
    seg.onclick = (ev) => { const b = ev.target.closest("button"); if (b) { usageState.days = Number(b.dataset.d); draw(); } };
    let runs;
    try { runs = await loadRuns(); } catch (e) { $("#usage").innerHTML = errorBox(e, "MLflow"); return; }
    const since = Date.now() - usageState.days * 86400000;
    const rs = runs.filter((r) => r.start >= since);
    if (!rs.length) { $("#usage").innerHTML = empty("No usage in this period", "Costs appear after the worker's first run with tracking on."); return; }
    const tot = rs.reduce((a, r) => ({ usd: a.usd + r.usd, tok: a.tok + r.tokens, dur: a.dur + (r.dur || 0) }), { usd: 0, tok: 0, dur: 0 });
    const jobs = [...new Set(rs.map((r) => r.job))].sort();
    const byJob = jobs.map((j) => { const x = rs.filter((r) => r.job === j); return { j, n: x.length, tok: sum(x, "tokens"), usd: sum(x, "usd"), dur: sum(x, "dur") / x.length }; });
    $("#usage").innerHTML = `<div class="totals">
        <div class="t"><b class="num">${fmtUsd(tot.usd)}</b><span>Cost</span></div>
        <div class="t"><b class="num">${fmtInt(tot.tok)}</b><span>Tokens</span></div>
        <div class="t"><b class="num">${fmtInt(rs.length)}</b><span>Runs</span></div>
        <div class="t"><b class="num">${fmtDur(tot.dur / rs.length)}</b><span>Average duration</span></div></div>
      <div class="chart">${chart(rs, jobs, usageState.days)}</div>
      <div class="legend">${jobs.map((j) => `<span><i style="background:${JOB_COLORS[j] || "var(--muted)"}"></i>${esc(j)}</span>`).join("")}</div>
      <div class="table-wrap" style="border-top:1px solid var(--line-soft)"><table><thead><tr><th>Job</th><th class="r">Runs</th><th class="r">Tokens</th><th class="r">Cost</th><th class="r">Avg duration</th></tr></thead><tbody>
        ${byJob.map((x) => `<tr><td>${esc(x.j)}</td><td class="r num">${fmtInt(x.n)}</td><td class="r num">${fmtInt(x.tok)}</td><td class="r num">${fmtUsd(x.usd)}</td><td class="r num">${fmtDur(x.dur)}</td></tr>`).join("")}
      </tbody></table></div>`;
  };
  await draw();
  // tope de consumo (lo impone el servidor de Memo)
  try {
    const c = await getJson("/api/memo/config");
    const meter = (label, used, cap) => cap ? `<div class="row"><span>${label}</span><div class="meter ${used / cap > 0.8 ? "hot" : ""}"><span style="width:${Math.min(100, (used / cap) * 100).toFixed(1)}%"></span></div><span class="num muted">${fmtInt(used)} / ${fmtInt(cap)} tokens</span></div>` : "";
    $("#budget").innerHTML = `<h2 style="margin-top:22px">Token limits</h2><div class="panel budget" style="border-top:1px solid var(--line)">
      ${meter("Last hour", c.ultima_hora?.tokens || 0, c.config?.tokens_hora)}${meter("Last 24 hours", c.ultimas_24h?.tokens || 0, c.config?.tokens_dia)}
      <p class="hint" style="margin:10px 0 0">${c.permitido ? "The worker is allowed to run." : "The worker is blocked: " + esc(c.motivo || "limit reached")}. Limits are set in Memo (Claude → Settings).</p></div>`;
  } catch (e) {
    $("#budget").innerHTML = `<p class="hint" style="margin-top:18px">Token limits are not shown: the Memo API isn't connected. See <a href="#/catalog/connections">Connections</a>.</p>`;
  }
}
const sum = (xs, k) => xs.reduce((a, x) => a + (x[k] || 0), 0);

function chart(rs, jobs, days) {
  const W = 760, H = 220, L = 46, B = 24, T = 8, R = 6;
  const day = (ms) => { const d = new Date(ms); return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime(); };
  const today = day(Date.now());
  const buckets = [];
  for (let i = days - 1; i >= 0; i--) buckets.push({ t: today - i * 86400000, by: Object.fromEntries(jobs.map((j) => [j, 0])) });
  const idx = new Map(buckets.map((b, i) => [b.t, i]));
  for (const r of rs) { const i = idx.get(day(r.start)); if (i !== undefined) buckets[i].by[r.job] += r.usd; }
  const totals = buckets.map((b) => Object.values(b.by).reduce((a, v) => a + v, 0));
  const max = niceMax(Math.max(...totals, 0.001));
  const bw = (W - L - R) / buckets.length, gap = Math.min(4, bw * 0.25);
  const y = (v) => T + (H - T - B) * (1 - v / max);
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Cost per day, stacked by job">`;
  for (let i = 0; i <= 4; i++) { const v = (max / 4) * i; svg += `<line class="axis" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${fmtUsd(v).replace(/0+$/, "").replace(/\.$/, "")}</text>`; }
  buckets.forEach((b, i) => {
    let acc = 0;
    jobs.forEach((j) => { const v = b.by[j]; if (!v) return; const h = y(acc) - y(acc + v); svg += `<rect x="${(L + i * bw + gap / 2).toFixed(1)}" y="${y(acc + v).toFixed(1)}" width="${Math.max(1, bw - gap).toFixed(1)}" height="${Math.max(0.5, h).toFixed(1)}" rx="1.5" fill="${JOB_COLORS[j] || "var(--muted)"}"><title>${esc(new Date(b.t).toLocaleDateString("en-US", { month: "short", day: "numeric" }))} · ${esc(j)} · ${fmtUsd(v)}</title></rect>`; acc += v; });
    const every = Math.ceil(buckets.length / 8);
    if (i % every === 0) svg += `<text x="${(L + i * bw + bw / 2).toFixed(1)}" y="${H - 6}" text-anchor="middle">${new Date(b.t).toLocaleDateString("en-US", { month: "short", day: "numeric" })}</text>`;
  });
  return svg + "</svg>";
}
function niceMax(v) { const p = Math.pow(10, Math.floor(Math.log10(v))); const n = v / p; return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p; }

/* ---------- Catalog: Tables ---------- */
const CATALOG = "memo_agente";
const TABLES = {
  "mlflow.runs": { desc: "Every call to Claude, from the MLflow tracking server.", load: async () => (await loadRuns(true)).map((r) => ({ run_id: r.id, run_name: r.name, job: r.job, task_id: r.task, status: r.ok ? "Succeeded" : "Failed", start_time: new Date(r.start).toISOString(), duration_s: r.dur, tokens: r.tokens, cost_usd: r.usd, turns: r.turns })) },
  "memo.tareas": { desc: "Tasks in the CLAUDE list (open ones and the latest closed).", load: async () => (await getJson("/api/memo/tareas?sincronizar=false&cerradas=50")).items },
  "memo.corridas": { desc: "Worker runs as reported to Memo.", load: async () => (await getJson("/api/memo/corridas?limite=50")).items },
  "memo.decisiones": { desc: "Triage questionnaires and outcomes, ready to evaluate a triage model.", load: async () => (await getJson("/api/memo/decisiones?limite=50")).items },
  "memo.memoria": { desc: "Notes shared between the worker and Memo.", load: async () => (await getJson("/api/memo/memoria")).items },
};
const typeOf = (v) => v === null || v === undefined ? "null" : Array.isArray(v) ? "array" : typeof v === "object" ? "struct" : typeof v === "number" ? (Number.isInteger(v) ? "bigint" : "double") : typeof v === "boolean" ? "boolean" : /^\d{4}-\d{2}-\d{2}T/.test(v) ? "timestamp" : "string";
const cell = (v) => { if (v === null || v === undefined) return '<span class="muted">null</span>'; const s = typeof v === "object" ? JSON.stringify(v) : String(v); return esc(s.length > 70 ? s.slice(0, 70) + "…" : s); };

function catalogTree(active) {
  const tbl = (key) => `<a class="node lvl2" href="#/catalog/tables/${key}" ${active === key ? 'aria-current="page"' : ""}>${ICON.table}${esc(key.split(".")[1])}</a>`;
  return `<div class="panel tree"><div class="node head">${ICON.db}${CATALOG}</div>
    <div class="node lvl1 head">${ICON.folder}mlflow</div>${tbl("mlflow.runs")}
    <div class="node lvl1 head">${ICON.folder}memo</div>${["memo.tareas", "memo.corridas", "memo.decisiones", "memo.memoria"].map(tbl).join("")}</div>`;
}

async function pageTables(key) {
  key = TABLES[key] ? key : "mlflow.runs";
  crumbs.innerHTML = `Catalog / ${CATALOG} / ${esc(key.replace(".", " / "))}`;
  view.innerHTML = `<h1>Catalog</h1><p class="sub">Read-only tables behind the worker.</p>
    <div class="explorer">${catalogTree(key)}<div><div class="tabs" role="tablist"><a aria-current="page" href="#/catalog/tables/${key}">Sample data</a></div><div class="panel" id="tbl"><div style="padding:16px"><div class="skeleton" style="width:50%"></div></div></div></div></div>`;
  try {
    const rows = await TABLES[key].load();
    const cols = [];
    for (const r of rows.slice(0, 50)) for (const k of Object.keys(r)) if (!cols.includes(k)) cols.push(k);
    const types = Object.fromEntries(cols.map((c) => [c, typeOf((rows.find((r) => r[c] !== null && r[c] !== undefined) || {})[c])]));
    $("#tbl").innerHTML = `<div style="padding:12px 14px;border-bottom:1px solid var(--line-soft)"><b class="mono">${CATALOG}.${esc(key)}</b><div class="hint">${esc(TABLES[key].desc)}</div></div>` + (rows.length
      ? `<div class="cols">${cols.map((c) => `<span class="c">${esc(c)}<em>${types[c]}</em></span>`).join("")}</div>
         <div class="table-wrap"><table><thead><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${rows.slice(0, 50).map((r) => `<tr>${cols.map((c) => `<td class="trunc">${cell(r[c])}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
         <div class="hint" style="padding:10px 14px">Showing ${Math.min(50, rows.length)} of ${fmtInt(rows.length)} rows.</div>`
      : empty("This table is empty", "Nothing has been written here yet."));
  } catch (e) { $("#tbl").innerHTML = errorBox(e, key.startsWith("mlflow") ? "MLflow" : "the Memo API"); }
}

/* ---------- Catalog: Volumes ---------- */
const VOLUMES = { memoria: "Notes shared with Memo. The worker downloads them before each run.", espacio: "Working folders the worker creates for each task." };

async function pageVolumes(parts, isFile) {
  const vol = VOLUMES[parts[0]] ? parts[0] : null;
  const path = vol ? parts.slice(1) : [];
  crumbs.innerHTML = `Catalog / ${CATALOG} / agent` + (vol ? " / " + esc(vol) : "");
  const vnode = (v) => `<a class="node lvl2" href="#/catalog/volumes/${v}" ${vol === v ? 'aria-current="page"' : ""}>${ICON.folder}${v}</a>`;
  const tree = `<div class="panel tree"><div class="node head">${ICON.db}${CATALOG}</div><div class="node lvl1 head">${ICON.folder}agent</div>${vnode("memoria")}${vnode("espacio")}</div>`;
  view.innerHTML = `<h1>Volumes</h1><p class="sub">Files the worker reads and writes. Text files only; nothing here can be edited.</p><div class="explorer">${tree}<div class="panel" id="vol"></div></div>`;
  const box = $("#vol");
  if (!vol) { box.innerHTML = empty("Pick a volume", "Choose <code>memoria</code> or <code>espacio</code> on the left."); return; }
  const enc = (ps) => ps.map(encodeURIComponent).join("/");
  const pathBar = `<div style="padding:10px 14px;border-bottom:1px solid var(--line-soft)" class="mono"><a href="#/catalog/volumes/${vol}">${vol}</a>${path.map((p, i) => ` / <a href="#/catalog/volumes/${vol}/${enc(path.slice(0, i + 1))}${i === path.length - 1 && isFile ? "?file" : ""}">${esc(p)}</a>`).join("")}</div>`;
  try {
    if (isFile) {
      const r = await fetch(`/files/${vol}/${enc(path)}`);
      if (!r.ok) throw new HttpError(r.status);
      const len = Number(r.headers.get("Content-Length") || 0);
      const text = len > 300000 ? null : await r.text();
      box.innerHTML = pathBar + (text === null ? empty("File too large to preview", `${fmtBytes(len)}. Open it from the worker's volume instead.`) : `<pre class="preview">${esc(text)}</pre>`);
      return;
    }
    const r = await fetch(`/files/${vol}/${path.length ? enc(path) + "/" : ""}`);
    if (r.status === 404) { box.innerHTML = pathBar + empty("Nothing here yet", `${esc(VOLUMES[vol])} It fills after the worker's first run.`); return; }
    if (!r.ok) throw new HttpError(r.status);
    const items = (await r.json()).filter((x) => !x.name.startsWith(".")).sort((a, b) => (a.type === b.type ? a.name.localeCompare(b.name) : a.type === "directory" ? -1 : 1));
    box.innerHTML = pathBar + (items.length ? `<div class="files">${items.map((x) => {
      const dir = x.type === "directory";
      return `<a class="row" href="#/catalog/volumes/${vol}/${enc([...path, x.name])}${dir ? "" : "?file"}">${dir ? ICON.folder : ICON.file}<span>${esc(x.name)}</span><span class="meta num">${dir ? "" : fmtBytes(x.size || 0) + " · "}${esc(fmtAgo(Date.parse(x.mtime)))}</span></a>`;
    }).join("")}</div>` : empty("This folder is empty", esc(VOLUMES[vol])));
  } catch (e) { box.innerHTML = pathBar + errorBox(e, "the volume"); }
}

/* ---------- Catalog: Connections ---------- */
async function pageConnections() {
  crumbs.innerHTML = "Catalog / Connections";
  view.innerHTML = `<h1>Connections</h1><p class="sub">What the worker needs to do its job, and whether each piece is working.</p>
    <div class="toolbar"><button class="btn icon" id="reload" aria-label="Refresh" title="Refresh">${ICON.refresh}</button><span class="muted" id="stamp"></span></div>
    <div class="panel"><div class="table-wrap" id="conn"><div style="padding:16px"><div class="skeleton" style="width:60%"></div></div></div></div>`;
  const probe = async (url) => { try { const r = await fetch(url, { cache: "no-store" }); return { ok: r.ok, code: r.status, r }; } catch { return { ok: false, code: 0 }; } };
  const load = async () => {
    const [memo, ml, beat, flags] = await Promise.all([probe("/api/memo/config"), probe("/api/mlflow/health"), probe("/files/latido"), probe("/files/conexiones.json")]);
    let memoDetail = "Reachable.", memoKind = "ok", memoLabel = "Connected";
    if (memo.ok) { const c = await memo.r.json(); memoDetail = c.permitido ? "Reachable. The worker is allowed to run." : "Reachable, but the worker is blocked: " + (c.motivo || "limit reached"); if (!c.permitido) memoKind = "warn"; }
    else { memoKind = "bad"; memoLabel = "Unreachable"; memoDetail = memo.code === 401 || memo.code === 403 ? "Memo rejected the token. Check <code>MEMO_TOKEN</code> in <code>.env</code>." : "Check <code>MEMO_URL</code> and <code>MEMO_TOKEN</code> in <code>.env</code>, then restart the <code>ui</code> container."; }
    const beatMs = beat.ok ? Date.parse(beat.r.headers.get("Last-Modified")) : NaN;
    const fresh = beatMs && Date.now() - beatMs < 15 * 60000;
    const f = flags.ok ? await flags.r.json() : null;
    const flag = (v, onLabel, offLabel, fix) => f === null ? [status("idle", "Unknown"), "The worker hasn't reported yet. It does on start and on every run."] : v ? [status("ok", onLabel), ""] : [status("warn", offLabel), fix];
    const rows = [
      ["Memo API", "HTTP API", status(memoKind, memoLabel), memoDetail],
      ["MLflow", "Tracking server", ml.ok ? status("ok", "Connected") : status("bad", "Unreachable"), ml.ok ? "Stores every run." : "Start it with <code>make obs</code>."],
      ["Worker", "Docker container", fresh ? status("ok", "Running") : beat.ok ? status("warn", "No heartbeat") : status("idle", "Not started"), beat.ok ? "Last heartbeat " + esc(fmtAgo(beatMs)) + "." : "Start it with <code>make up</code>."],
      ["Claude session", "Subscription login", ...flag(f?.claude_sesion, "Signed in", "Not signed in", "Run <code>docker compose run --rm -it agente claude</code> once and sign in.")],
      ["GitHub", "Access token", ...flag(f?.github_token, "Configured", "Missing", "Optional. Add <code>GITHUB_TOKEN</code> to <code>.env</code> so the worker can open pull requests.")],
      ["MCP servers", "Config file", ...flag(f?.mcp_config, "Present", "Missing", "Optional. Copy <code>config/mcp.ejemplo.json</code> to <code>config/mcp.json</code> for Gmail, Drive or Zernio.")],
    ];
    $("#conn").innerHTML = `<table><thead><tr><th>Name</th><th>Type</th><th>Status</th><th>Details</th></tr></thead><tbody>${rows.map((r) => `<tr><td><b>${r[0]}</b></td><td class="muted">${r[1]}</td><td>${r[2]}</td><td style="white-space:normal">${r[3]}</td></tr>`).join("")}</tbody></table>`;
    $("#stamp").textContent = "Checked " + new Date().toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", second: "2-digit" });
  };
  $("#reload").onclick = load;
  await load();
  schedule(load);
}

/* ---------- router ---------- */
let timer = null;
function schedule(fn) { clearInterval(timer); timer = setInterval(() => { if (!document.hidden) fn(); }, 30000); }

function route() {
  clearInterval(timer);
  const [path, query] = (location.hash.slice(1) || "/runs").split("?");
  const p = path.split("/").filter(Boolean).map(decodeURIComponent);
  let active = "runs";
  crumbs.innerHTML = "";
  if (p[0] === "runs" && p[1]) { active = "runs"; pageRun(p[1]); }
  else if (p[0] === "usage") { active = "usage"; crumbs.innerHTML = "Account / Usage"; pageUsage(); }
  else if (p[0] === "catalog" && p[1] === "volumes") { active = "volumes"; pageVolumes(p.slice(2), query === "file"); }
  else if (p[0] === "catalog" && p[1] === "connections") { active = "connections"; pageConnections(); }
  else if (p[0] === "catalog") { active = "tables"; pageTables(p[2]); }
  else { crumbs.innerHTML = "Jobs &amp; Pipelines / Job runs"; pageRuns(); }
  document.querySelectorAll(".nav a.item").forEach((a) => (a.dataset.route === active ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  $("#nav").classList.remove("open");
  $("#menu").setAttribute("aria-expanded", "false");
  document.title = "memo-agente workspace";
  window.scrollTo(0, 0);
}
$("#menu").addEventListener("click", () => { const open = $("#nav").classList.toggle("open"); $("#menu").setAttribute("aria-expanded", String(open)); });
window.addEventListener("hashchange", route);
route();
