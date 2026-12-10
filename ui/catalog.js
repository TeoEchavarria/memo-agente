/* Catalog: explorer tree + landing + table pages (Overview, Sample Data with SQL, Details, Permissions) + volumes. */
"use strict";

const CAT = "memo_agente";
const VOLUMES = { memoria: "Notes shared with Memo. The worker downloads them before each run.", espacio: "Working folders the worker creates for each task." };
const COMMON = {
  id: "Identifier.", titulo: "Title.", estado: "Current state.", notas: "Free-form notes.", creado: "When it was created.", actualizado: "When it last changed.",
  inicio: "When it started.", fin: "When it ended.", tokens: "Tokens used (input + output + cache creation).", usd: "Cost in US dollars.", ruta: "Path of the note.", version: "Version counter.", bytes: "Size in bytes.",
};
const TABLE_DEFS = {
  "agent.job_runs": { desc: "Every run of every job, as recorded by the worker.", source: "Worker state", external: false, format: "JSON file", origin: "/work/jobs-estado.json", cols: [
    ["run_id", "string", "Unique id of the run."], ["job", "string", "Key of the job that ran."], ["trigger", "string", "Why it started: programada (schedule), manual or job:<key>."], ["status", "string", "Succeeded, Failed, Running…"],
    ["start_time", "timestamp", "When the run started (UTC)."], ["duration_s", "double", "Total run time in seconds."], ["tokens", "bigint", "Tokens used by all Claude calls in the run."], ["cost_usd", "double", "Cost of the run in US dollars."]] },
  "mlflow.runs": { desc: "Every call the worker makes to Claude, from the MLflow tracking server.", source: "MLflow", external: false, format: "MLflow runs", origin: "MLflow tracking server (internal)", cols: [
    ["run_id", "string", "MLflow run id."], ["run_name", "string", "Mode and task title."], ["job", "string", "Job key."], ["job_run", "string", "Run of the job this call belongs to."], ["task_key", "string", "Task of the job."], ["mode", "string", "triaje, preparar, ejecutar or prompt."],
    ["status", "string", "Succeeded or Failed."], ["start_time", "timestamp", "When the call started (UTC)."], ["duration_s", "double", "Seconds the call took."], ["tokens", "bigint", "Tokens used."], ["cost_usd", "double", "Cost in US dollars."], ["turns", "bigint", "Conversation turns."]] },
  "memo.tareas": { desc: "Tasks of the CLAUDE list in Memo (open ones and the latest closed).", source: "Memo API", external: true, format: "JSON over HTTP", origin: "Memo API /api/claude/tareas", cols: [] },
  "memo.corridas": { desc: "Worker runs as reported to Memo, used for the usage limits.", source: "Memo API", external: true, format: "JSON over HTTP", origin: "Memo API /api/claude/corridas", cols: [] },
  "memo.decisiones": { desc: "Triage questionnaires and outcomes, ready to evaluate a triage model.", source: "Memo API", external: true, format: "JSON over HTTP", origin: "Memo API /api/claude/decisiones", cols: [] },
  "memo.memoria": { desc: "Notes shared between the worker and Memo.", source: "Memo API", external: true, format: "JSON over HTTP", origin: "Memo API /api/claude/memoria", cols: [] },
};
const SCHEMAS = { agent: ["job_runs"], mlflow: ["runs"], memo: ["tareas", "corridas", "decisiones", "memoria"] };
const treeOpen = new Set(["org", "cat", "s:agent", "s:mlflow", "s:memo", "t:agent", "t:mlflow", "t:memo", "v:agent"]);
let treeQ = "";

const typeOf = (v) => v === null || v === undefined ? "string" : typeof v === "number" ? (Number.isInteger(v) ? "bigint" : "double") : typeof v === "boolean" ? "boolean" : typeof v === "object" ? "string" : /^\d{4}-\d{2}-\d{2}T/.test(v) ? "timestamp" : "string";
const cell = (v) => { if (v === null || v === undefined) return '<span class="muted">null</span>'; const s = typeof v === "object" ? JSON.stringify(v) : String(v); return esc(s.length > 80 ? s.slice(0, 80) + "…" : s); };
const tblHref = (sc, t) => `#/catalog/table/${sc}/${t}`;

/* ---------- tree ---------- */
function treeHtml(active) {
  const q = treeQ.trim().toLowerCase();
  const show = (label) => !q || label.toLowerCase().includes(q);
  const node = (id, icon, label, { href, lvl = 0, kids = null, sel = false, open = false } = {}) => {
    const isOpen = open || q || treeOpen.has(id);
    const lead = kids !== null ? `<span class="chev-btn" data-toggle="${id}" role="button" aria-label="Toggle">${ICON.chev.replace("<svg", `<svg class="chev ${isOpen ? "open" : ""}"`)}</span>` : '<span class="sp"></span>';
    const inner = `${lead}${icon}<span>${esc(label)}</span>`;
    const row = href ? `<a class="tnode ${sel ? "sel" : ""}" style="padding-left:${6 + lvl * 16}px" href="${href}">${inner}</a>` : `<div class="tnode" style="padding-left:${6 + lvl * 16}px" data-toggle="${id}">${inner}</div>`;
    return row + (kids !== null && isOpen ? kids : "");
  };
  const schemaNode = (sc) => {
    const tbl = SCHEMAS[sc].filter((t) => show(t)).map((t) => node(`tb:${sc}.${t}`, ICON.table, t, { href: tblHref(sc, t), lvl: 4, sel: active === `table:${sc}.${t}` })).join("");
    const vols = sc === "agent" ? Object.keys(VOLUMES).filter(show).map((v) => node(`vo:${v}`, ICON.volume, v, { href: `#/catalog/volume/${v}`, lvl: 4, sel: active === `volume:${v}` })).join("") : "";
    const kids = (tbl || !q ? node(`t:${sc}`, "", `Tables (${SCHEMAS[sc].length})`, { lvl: 3, kids: tbl }) : "") + (sc === "agent" && (vols || !q) ? node("v:agent", "", `Volumes (${Object.keys(VOLUMES).length})`, { lvl: 3, kids: vols }) : "");
    return node(`s:${sc}`, ICON.schema, sc, { href: `#/catalog/schema/${sc}`, lvl: 2, kids, sel: active === `schema:${sc}` });
  };
  return `<div class="hd"><span>Catalog</span><button class="icon-btn" id="tree-refresh" aria-label="Refresh" title="Refresh">${ICON.refresh}</button></div>
    <div class="search"><input type="search" id="tree-q" placeholder="Type to search" value="${esc(treeQ)}" aria-label="Search the catalog"></div>
    ${node("org", "", "My organization", { lvl: 0, kids: node("cat", ICON.catalog, CAT, { href: "#/catalog/schema/" + "_", lvl: 1, kids: Object.keys(SCHEMAS).map(schemaNode).join(""), sel: active === "catalog" }) })}`;
}

function drawShell(active, contentHtml) {
  view.innerHTML = `<div class="catalog"><aside class="cat-tree" id="tree">${treeHtml(active)}</aside><section class="cat-main" id="cat-main">${contentHtml}</section></div>`;
  const tree = $("#tree");
  tree.onclick = (ev) => {
    const t = ev.target.closest("[data-toggle]");
    if (t && (!ev.target.closest("a") || ev.target.closest(".chev-btn"))) { ev.preventDefault(); const id = t.dataset.toggle; treeOpen.has(id) ? treeOpen.delete(id) : treeOpen.add(id); tree.innerHTML = treeHtml(active); bindTree(); }
  };
  const bindTree = () => {
    const q = $("#tree-q", tree);
    q.oninput = (ev) => { treeQ = ev.target.value; tree.innerHTML = treeHtml(active); bindTree(); const n = $("#tree-q", tree); n.focus(); n.setSelectionRange(treeQ.length, treeQ.length); };
    $("#tree-refresh", tree).onclick = () => route();
  };
  bindTree();
  return $("#cat-main");
}

/* ---------- entries for landing / schema lists ---------- */
function entries() {
  const out = [{ id: "catalog:" + CAT, name: CAT, path: "My organization", type: "Catalog", icon: ICON.catalog, href: "#/catalog/schema/_" }];
  for (const sc of Object.keys(SCHEMAS)) {
    out.push({ id: "schema:" + sc, name: sc, path: CAT, type: "Schema", icon: ICON.schema, href: "#/catalog/schema/" + sc });
    SCHEMAS[sc].forEach((t) => out.push({ id: `table:${sc}.${t}`, name: t, path: `${CAT}.${sc}`, type: "Table", icon: ICON.table, href: tblHref(sc, t) }));
  }
  Object.keys(VOLUMES).forEach((v) => out.push({ id: "volume:" + v, name: v, path: `${CAT}.agent`, type: "Volume", icon: ICON.volume, href: "#/catalog/volume/" + v }));
  return out;
}
const entryTable = (rows, empt) => rows.length ? `<div class="panel flat"><table><thead><tr><th>Name</th><th>Last viewed</th><th>Type</th></tr></thead><tbody>${rows.map((e) => {
  const r = recents.all().find((x) => x.id === e.id);
  return `<tr><td><div class="name-cell"><span class="icon-box">${e.icon}</span><div><a href="${e.href}">${esc(e.name)}</a><small>${esc(e.path)}</small></div></div></td><td class="muted">${r ? esc(fmtAgo(r.t)) : "—"}</td><td>${e.type}</td></tr>`;
}).join("")}</tbody></table></div>` : empty(empt, "");

/* ---------- router ---------- */
async function pageCatalog(parts, query) {
  const [kind, a, b, c] = parts;
  crumbs.innerHTML = "";
  if (kind === "table" && a && b) return pageTable(a, b, c, query);
  if (kind === "volume" && VOLUMES[a]) return pageVolume(a, parts.slice(2), query === "file");
  if (kind === "schema") return pageSchema(a);
  return pageLanding();
}

function pageLanding() {
  const state = { tab: store.get("memo.catTab", "suggested"), q: "" };
  const main = drawShell("catalog", `<div class="page-head"><span class="icon-box">${ICON.catalog}</span><h1>Catalog</h1></div>
    <div class="toolbar" style="justify-content:space-between"><div class="seg pill-seg" id="cat-seg"></div><input type="search" id="cat-q" placeholder="Filter" aria-label="Filter" style="min-width:260px"></div><div id="cat-list"></div>`);
  const draw = () => {
    $("#cat-seg", main).innerHTML = [["suggested", ICON.bolt, "Suggested"], ["favs", ICON.star, "Favorites"], ["recents", ICON.refresh, "Recents"]].map(([v, ic, l]) => `<button type="button" data-v="${v}" aria-pressed="${state.tab === v}">${ic}${l}</button>`).join("");
    const q = state.q.trim().toLowerCase();
    let rows = entries();
    if (state.tab === "favs") rows = rows.filter((e) => favs.has(e.id));
    if (state.tab === "recents") { const ids = recents.all().map((r) => r.id); rows = ids.map((id) => rows.find((e) => e.id === id)).filter(Boolean); }
    if (q) rows = rows.filter((e) => e.name.toLowerCase().includes(q) || e.path.toLowerCase().includes(q));
    $("#cat-list", main).innerHTML = entryTable(rows, state.tab === "favs" ? "No favorites yet. Star a table or volume to find it here." : state.tab === "recents" ? "Nothing viewed yet." : "Nothing matches.");
  };
  $("#cat-seg", main).onclick = (ev) => { const b = ev.target.closest("button"); if (b) { state.tab = b.dataset.v; store.set("memo.catTab", state.tab); draw(); } };
  $("#cat-q", main).oninput = (ev) => { state.q = ev.target.value; draw(); };
  draw();
}

function pageSchema(sc) {
  if (!SCHEMAS[sc]) { sc = null; }
  const name = sc || CAT, active = sc ? "schema:" + sc : "catalog";
  const rows = entries().filter((e) => sc ? e.path === `${CAT}.${sc}` || (sc === "agent" && e.type === "Volume") && e.path === `${CAT}.agent` : e.type === "Schema");
  const main = drawShell(active, `<div class="crumbs">${crumb(["<a href=\"#/catalog\">Catalog Explorer</a>", ...(sc ? [`<a href="#/catalog/schema/_">${CAT}</a>`] : [])])}</div>
    <div class="page-head"><span class="icon-box">${sc ? ICON.schema : ICON.catalog}</span><h1>${esc(name)}</h1>${starBtn(active)}</div>${entryTable(rows, "Nothing here.")}`);
  recents.add(active);
}

/* ---------- table page ---------- */
const sqlDefault = (sc, t) => `SELECT * FROM ${CAT}.${sc}.${t} LIMIT 100`;
async function runSql(sql) { return S.post("/query", { sql }); }
function resultTable(r) {
  return r.columns.length ? `<div class="res-wrap table-wrap"><table><thead><tr>${r.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${r.rows.map((row) => `<tr>${row.map((v) => `<td class="trunc">${cell(v)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
    <div class="res-foot">${fmtInt(r.rows.length)} row${r.rows.length === 1 ? "" : "s"}${r.truncated ? " (limited to 1,000)" : ""} · ${r.ms} ms</div>` : empty("The query returned no columns", "");
}

async function pageTable(sc, t, tab, query) {
  const key = `${sc}.${t}`, def = TABLE_DEFS[key];
  if (!def) return pageLanding();
  tab = ["overview", "sample", "details", "permissions"].includes(tab) ? tab : "overview";
  recents.add(`table:${key}`);
  const tabs = [["overview", "Overview"], ["sample", "Sample Data"], ["details", "Details"], ["permissions", "Permissions"]];
  const main = drawShell(`table:${key}`, `<div class="crumbs">${crumb([`<a href="#/catalog">Catalog Explorer</a>`, `<a href="#/catalog/schema/_">${CAT}</a>`, `<a href="#/catalog/schema/${sc}">${sc}</a>`])}</div>
    <div class="page-head"><span class="icon-box">${ICON.table}</span><h1>${esc(t)}</h1><button class="icon-btn" data-copy="${CAT}.${key}" aria-label="Copy full name" title="Copy full name">${ICON.copy}</button>${starBtn(`table:${key}`)}</div>
    <div class="tabs" role="tablist">${tabs.map(([v, l]) => `<a href="#/catalog/table/${sc}/${t}/${v}" ${v === tab ? 'aria-current="page"' : ""}>${l}</a>`).join("")}</div><div id="tbody">${loading}</div>`);
  const body = $("#tbody", main);
  const fail = (e) => { body.innerHTML = e.code === 400 || e.code === 404 ? empty("Can't read this table", esc(e.message)) : errorBox(e, def.source); };
  if (tab === "sample") {
    body.innerHTML = `<div class="sql"><textarea id="sql" spellcheck="false" aria-label="SQL query">${esc(sqlDefault(sc, t))}</textarea>
      <div class="bar"><span class="hint">Read-only SQL (SQLite dialect) over the tables in the tree.</span><button class="btn primary" id="run-sql">${ICON.play} Run <span class="muted" style="color:inherit;opacity:.7">⌘↵</span></button></div></div><div class="panel" id="result"></div>`;
    const run = async () => {
      const box = $("#result", body); box.innerHTML = loading; $("#run-sql").disabled = true;
      try { box.innerHTML = resultTable(await runSql($("#sql").value)); } catch (e) { box.innerHTML = e.code === 400 ? `<div class="errbox">${esc(e.message)}</div>` : errorBox(e, def.source); }
      $("#run-sql").disabled = false;
    };
    $("#run-sql").onclick = run;
    $("#sql").addEventListener("keydown", (ev) => { if ((ev.metaKey || ev.ctrlKey) && ev.key === "Enter") { ev.preventDefault(); run(); } });
    return run();
  }
  if (tab === "permissions") {
    body.innerHTML = `<div class="panel"><div class="table-wrap"><table><thead><tr><th>Principal</th><th>Privileges</th><th>Inherited from</th></tr></thead><tbody>
      <tr><td><span class="status idle" style="color:var(--text)">${ICON.person}memo-agente (workspace owner)</span></td><td><span class="chip">ALL PRIVILEGES</span></td><td>${CAT}</td></tr>
      <tr><td><span class="status idle" style="color:var(--text)">${ICON.person}This browser</span></td><td><span class="chip">SELECT</span></td><td>—</td></tr></tbody></table></div></div>
      <p class="hint" style="margin-top:12px">This workspace has no users or roles: whoever can open it can read these tables with SELECT. Permissions can't be edited here.</p>`;
    return;
  }
  let r = null;
  try { r = await runSql(sqlDefault(sc, t)); } catch (e) { if (tab === "overview" && def.cols.length) r = null; else return fail(e); }
  const cols = def.cols.length ? def.cols : (r ? r.columns.map((c, i) => [c, typeOf((r.rows.find((row) => row[i] !== null) || [])[i]), COMMON[c] || ""]) : []);
  if (tab === "details") {
    body.innerHTML = `<div class="panel"><div class="kv"><div class="k">Full name</div><div class="mono">${CAT}.${key}</div><div class="k">Catalog</div><div>${CAT}</div><div class="k">Schema</div><div>${sc}</div><div class="k">Table</div><div>${t}</div>
      <div class="k">Data source</div><div>${esc(def.source)}</div><div class="k">Origin</div><div class="mono">${esc(def.origin)}</div><div class="k">Format</div><div>${esc(def.format)}</div>
      <div class="k">Columns</div><div class="num">${cols.length}</div><div class="k">Rows (first 100 read)</div><div class="num">${r ? fmtInt(r.rows.length) : "—"}</div><div class="k">Last read</div><div>${esc(new Date().toLocaleString("en-US"))}</div></div></div>`;
    return;
  }
  body.innerHTML = `<h2 style="margin-top:4px">Description</h2><p>${esc(def.desc)}</p>
    <div class="panel"><div class="col-filter"><input type="search" id="col-q" placeholder="Filter columns…" aria-label="Filter columns" style="width:100%"></div>
      <div class="table-wrap"><table><thead><tr><th>Column</th><th>Type</th><th>Comment</th></tr></thead><tbody id="cols"></tbody></table></div></div>
    <h2 style="margin-top:26px">About this table</h2>
    <div class="about"><span>Owner</span><span>memo-agente</span><span>Type</span><span><span class="badge ok">${ICON.bolt}${def.external ? "External" : "Managed"}</span></span>
      <span>Data source</span><span><span class="badge blue">${esc(def.source)}</span></span><span>Format</span><span>${esc(def.format)}</span></div>
    ${r ? "" : `<p class="hint" style="margin-top:16px">Columns come from the table definition; the source isn't reachable right now.</p>`}`;
  const drawCols = () => { const q = $("#col-q", body).value.trim().toLowerCase(); $("#cols", body).innerHTML = cols.filter(([c]) => c.toLowerCase().includes(q)).map(([c, ty, cm]) => `<tr><td>${esc(c)}</td><td class="muted">${esc(ty)}</td><td style="white-space:normal">${esc(cm)}</td></tr>`).join("") || `<tr><td colspan="3" class="muted">No columns match.</td></tr>`; };
  $("#col-q", body).oninput = drawCols;
  drawCols();
}

/* ---------- volume page ---------- */
async function pageVolume(vol, path, isFile) {
  recents.add("volume:" + vol);
  const enc = (ps) => ps.map(encodeURIComponent).join("/");
  const tabs = `<div class="tabs"><a aria-current="page" href="#/catalog/volume/${vol}">Overview</a></div>`;
  const main = drawShell("volume:" + vol, `<div class="crumbs">${crumb([`<a href="#/catalog">Catalog Explorer</a>`, `<a href="#/catalog/schema/_">${CAT}</a>`, `<a href="#/catalog/schema/agent">agent</a>`])}</div>
    <div class="page-head"><span class="icon-box">${ICON.volume}</span><h1>${esc(vol)}</h1>${starBtn("volume:" + vol)}</div>${tabs}<p class="hint" style="margin-top:0">${esc(VOLUMES[vol])} Text files only; nothing here can be edited.</p><div class="panel" id="vol"></div>`);
  const box = $("#vol", main);
  const pathBar = `<div style="padding:10px 14px;border-bottom:1px solid var(--line-soft)" class="mono"><a href="#/catalog/volume/${vol}">${vol}</a>${path.map((p, i) => ` / <a href="#/catalog/volume/${vol}/${enc(path.slice(0, i + 1))}${i === path.length - 1 && isFile ? "?file" : ""}">${esc(p)}</a>`).join("")}</div>`;
  try {
    if (isFile) {
      const r = await fetch(`/files/${vol}/${enc(path)}`);
      if (!r.ok) throw new HttpError(r.status);
      const len = Number(r.headers.get("Content-Length") || 0);
      const text = len > 300000 ? null : await r.text();
      box.innerHTML = pathBar + (text === null ? empty("File too large to preview", `${fmtBytes(len)}.`) : `<pre class="preview">${esc(text)}</pre>`);
      return;
    }
    const r = await fetch(`/files/${vol}/${path.length ? enc(path) + "/" : ""}`);
    if (r.status === 404) { box.innerHTML = pathBar + empty("Nothing here yet", "It fills after the worker's first run."); return; }
    if (!r.ok) throw new HttpError(r.status);
    const items = (await r.json()).filter((x) => !x.name.startsWith(".")).sort((a, b) => (a.type === b.type ? a.name.localeCompare(b.name) : a.type === "directory" ? -1 : 1));
    box.innerHTML = pathBar + (items.length ? `<div class="files">${items.map((x) => { const dir = x.type === "directory";
      return `<a class="row" href="#/catalog/volume/${vol}/${enc([...path, x.name])}${dir ? "" : "?file"}">${dir ? ICON.folder : ICON.file}<span>${esc(x.name)}</span><span class="meta num">${dir ? "" : fmtBytes(x.size || 0) + " · "}${esc(fmtAgo(Date.parse(x.mtime)))}</span></a>`; }).join("")}</div>` : empty("This folder is empty", ""));
  } catch (e) { box.innerHTML = pathBar + errorBox(e, "the volume"); }
}
