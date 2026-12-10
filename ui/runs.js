/* Job runs: every run of every job, and the detail of one run (its tasks and the model calls behind them). */
"use strict";

const runsState = { job: "all", status: "all", sort: "start", dir: -1 };

function flattenRuns(state) {
  const rows = [];
  for (const [key, j] of Object.entries(state.jobs || {})) {
    for (const r of j.runs || []) {
      rows.push({ key, job: j.nombre || key, id: r.id, start: Date.parse(r.inicio), status: r.estado, trigger: r.disparador, dur: runDuration(r),
        tokens: r.tokens || 0, usd: r.usd || 0, tasks: r.tareas || [], error: r.error || "" });
    }
  }
  return rows;
}

async function pageRuns() {
  crumbs.innerHTML = "";
  view.innerHTML = `<h1 style="margin-bottom:14px">Jobs &amp; Pipelines</h1>${pageTabs("runs")}
    <div class="toolbar">
      <select id="f-job" aria-label="Job"></select>
      <div class="seg" id="seg-status" role="group" aria-label="Status"></div>
      <button class="btn icon" id="reload" aria-label="Refresh" title="Refresh">${ICON.refresh}</button>
      <span class="muted" id="stamp"></span>
    </div>
    <div class="panel"><div class="table-wrap" id="grid">${loading}</div></div>`;
  let all = [];
  const draw = () => {
    const keys = [...new Set(all.map((r) => r.key))];
    $("#f-job").innerHTML = `<option value="all">All jobs</option>` + keys.map((k) => `<option value="${esc(k)}" ${runsState.job === k ? "selected" : ""}>${esc(all.find((r) => r.key === k).job)}</option>`).join("");
    $("#f-job").onchange = (ev) => { runsState.job = ev.target.value; draw(); };
    const seg = $("#seg-status");
    seg.innerHTML = [["all", "Any status"], ["Succeeded", "Succeeded"], ["Failed", "Failed"], ["Running", "Running"]].map(([v, l]) => `<button type="button" data-v="${v}" aria-pressed="${runsState.status === v}">${l}</button>`).join("");
    seg.onclick = (ev) => { const b = ev.target.closest("button"); if (b) { runsState.status = b.dataset.v; draw(); } };
    const d = runsState.dir, k = runsState.sort;
    const rows = all.filter((r) => (runsState.job === "all" || r.key === runsState.job) && (runsState.status === "all" || r.status === runsState.status))
      .sort((a, b) => ((a[k] ?? 0) - (b[k] ?? 0)) * d);
    const th = (key, label, cls = "") => `<th class="${cls}" aria-sort="${k === key ? (d > 0 ? "ascending" : "descending") : "none"}"><button type="button" data-sort="${key}">${label}${k === key ? (d > 0 ? " ↑" : " ↓") : ""}</button></th>`;
    $("#grid").innerHTML = rows.length
      ? `<table><thead><tr>${th("start", "Start time")}<th>Run</th><th>Job</th><th>Trigger</th><th>Status</th>${th("dur", "Duration", "r")}${th("tokens", "Tokens", "r")}${th("usd", "Cost", "r")}</tr></thead><tbody>${rows.map((r) =>
        `<tr class="click" data-href="#/runs/${esc(r.key)}/${esc(r.id)}"><td class="num">${fmtTime(r.start)}</td><td><a href="#/runs/${esc(r.key)}/${esc(r.id)}" class="mono">${esc(r.id)}</a></td>
         <td><a href="#/jobs/${esc(r.key)}">${esc(r.job)}</a></td><td>${esc(triggerLabel(r.trigger))}</td><td>${runStatus(r.status)}</td>
         <td class="r num">${fmtDur(r.dur)}</td><td class="r num">${fmtInt(r.tokens)}</td><td class="r num">${fmtUsd(r.usd)}</td></tr>`).join("")}</tbody></table>`
      : all.length ? empty("No runs match these filters", "Clear the filters to see all runs.")
        : empty("No runs yet", `Runs appear here when a job starts. Open <a href="#/jobs">Jobs</a> and choose <b>Run now</b>.`);
    $("#grid").onclick = (ev) => {
      const h = ev.target.closest("[data-sort]");
      if (h) { const key = h.dataset.sort; runsState.dir = runsState.sort === key ? -runsState.dir : -1; runsState.sort = key; draw(); return; }
      const tr = ev.target.closest("tr[data-href]");
      if (tr && !ev.target.closest("a")) location.hash = tr.dataset.href;
    };
  };
  const load = async () => { all = flattenRuns(await loadJobState()); draw(); $("#stamp").textContent = stamp(); };
  $("#reload").onclick = load;
  await load();
  schedule(load);
}

async function pageRun(key, id) {
  crumbs.innerHTML = crumb([`<a href="#/jobs">Jobs &amp; Pipelines</a>`, `<a href="#/jobs/${esc(key)}">${esc(key)}</a>`, "Run " + esc(id)]);
  view.innerHTML = loading;
  const draw = async () => {
    const state = await loadJobState();
    const j = (state.jobs || {})[key];
    const r = j && (j.runs || []).find((x) => x.id === id);
    if (!r) { view.innerHTML = empty("Run not found", `It may be older than the history the worker keeps (50 runs per job). <a href="#/runs">Back to Job runs</a>`); return; }
    const dur = runDuration(r);
    view.innerHTML = `<div class="page-head"><span class="icon-box">${ICON.jobs}</span><h1>${esc(j.nombre || key)}</h1><span class="muted mono">run ${esc(r.id)}</span></div>
      <p class="sub">${runStatus(r.estado)} &nbsp; ${esc(fmtTime(Date.parse(r.inicio)))} &nbsp;·&nbsp; ${esc(triggerLabel(r.disparador))}</p>
      <div class="detail"><div class="panel"><div class="kv">
        <div class="k">Job</div><div><a href="#/jobs/${esc(key)}">${esc(j.nombre || key)}</a></div>
        <div class="k">Started</div><div>${esc(fmtTime(Date.parse(r.inicio)))}</div>
        <div class="k">Duration</div><div class="num">${fmtDur(dur)}</div>
        <div class="k">Trigger</div><div>${esc(triggerLabel(r.disparador))}</div></div>${r.error ? `<div class="errbox">${esc(r.error)}</div>` : ""}</div>
        <div class="panel"><div class="kv"><div class="k">Cost</div><div class="num">${fmtUsd(r.usd)}</div><div class="k">Tokens</div><div class="num">${fmtInt(r.tokens)}</div></div></div></div>
      <h2 style="margin-top:22px">Tasks</h2>
      <div class="panel"><div class="table-wrap"><table><thead><tr><th>Task</th><th>Type</th><th>Status</th><th class="r">Duration</th><th class="r">Tokens</th><th class="r">Cost</th><th>Details</th></tr></thead><tbody>
      ${(r.tareas || []).map((t) => `<tr><td><b>${esc(t.key)}</b></td><td class="muted">${esc(t.tipo || "–")}</td><td>${runStatus(t.estado)}</td>
        <td class="r num">${fmtDur(t.inicio && t.fin ? (Date.parse(t.fin) - Date.parse(t.inicio)) / 1000 : null)}</td><td class="r num">${fmtInt(t.tokens)}</td><td class="r num">${fmtUsd(t.usd)}</td>
        <td style="white-space:normal;color:var(--bad)">${esc(t.error || "")}</td></tr>${t.salida ? `<tr><td colspan="7" style="white-space:normal"><div class="hint">Output of ${esc(t.key)}</div><pre class="preview" style="padding:8px 0;max-height:200px">${esc(t.salida)}</pre></td></tr>` : ""}`).join("") || `<tr><td colspan="7">${empty("No tasks recorded", "")}</td></tr>`}</tbody></table></div></div>
      <h2 style="margin-top:22px">Model calls</h2><div class="panel" id="calls">${loading}</div>`;
    try {
      const calls = (await loadRuns()).filter((c) => c.jobRun === id).sort((a, b) => a.start - b.start);
      $("#calls").innerHTML = calls.length ? `<div class="table-wrap"><table><thead><tr><th>Start time</th><th>Call</th><th>Task</th><th>Status</th><th class="r">Duration</th><th class="r">Tokens</th><th class="r">Cost</th></tr></thead><tbody>${calls.map((c) =>
        `<tr><td class="num">${fmtTime(c.start)}</td><td class="trunc">${esc(c.name)}</td><td>${esc(c.taskKey || "–")}</td><td>${c.ok ? status("ok", "Succeeded") : status("bad", "Failed")}</td><td class="r num">${fmtDur(c.dur)}</td><td class="r num">${fmtInt(c.tokens)}</td><td class="r num">${fmtUsd(c.usd)}</td></tr>`).join("")}</tbody></table></div>`
        : empty("No model calls recorded", "Calls appear here when tracking is on (<code>MLFLOW_TRACKING_URI</code>) and the run used Claude.");
    } catch (e) { $("#calls").innerHTML = errorBox(e, "MLflow"); }
  };
  try { await draw(); } catch (e) { view.innerHTML = errorBox(e, "the worker state"); }
  schedule(() => draw().catch(() => {}));
}
