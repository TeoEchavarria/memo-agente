/* Catalog: Tables (read-only views of the data behind the worker) and Volumes (its files). */
"use strict";

const CATALOG = "memo_agente";
const TABLES = {
  "agent.job_runs": { desc: "Every run of every job, from the worker's state.", load: async () => flattenRuns(await loadJobState()).map((r) => ({ run_id: r.id, job: r.key, trigger: r.trigger, status: r.status, start_time: new Date(r.start).toISOString(), duration_s: r.dur, tokens: r.tokens, cost_usd: r.usd })) },
  "mlflow.runs": { desc: "Every call to Claude, from the MLflow tracking server.", load: async () => (await loadRuns(true)).map((r) => ({ run_id: r.id, run_name: r.name, job: r.job, job_run: r.jobRun, task_key: r.taskKey, mode: r.mode, status: r.ok ? "Succeeded" : "Failed", start_time: new Date(r.start).toISOString(), duration_s: r.dur, tokens: r.tokens, cost_usd: r.usd, turns: r.turns })) },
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
    <div class="node lvl1 head">${ICON.folder}agent</div>${tbl("agent.job_runs")}
    <div class="node lvl1 head">${ICON.folder}mlflow</div>${tbl("mlflow.runs")}
    <div class="node lvl1 head">${ICON.folder}memo</div>${["memo.tareas", "memo.corridas", "memo.decisiones", "memo.memoria"].map(tbl).join("")}</div>`;
}

async function pageTables(key) {
  key = TABLES[key] ? key : "agent.job_runs";
  crumbs.innerHTML = `Catalog / ${CATALOG} / ${esc(key.replace(".", " / "))}`;
  view.innerHTML = `<h1>Tables</h1><p class="sub">Read-only tables behind the worker.</p>
    <div class="explorer">${catalogTree(key)}<div><div class="tabs" role="tablist"><a aria-current="page" href="#/catalog/tables/${key}">Sample data</a></div><div class="panel" id="tbl">${loading}</div></div></div>`;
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
  } catch (e) { $("#tbl").innerHTML = errorBox(e, key.startsWith("mlflow") ? "MLflow" : key.startsWith("agent") ? "the worker state" : "the Memo API"); }
}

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
