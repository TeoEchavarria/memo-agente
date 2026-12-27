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
  let tab = null, sel = null, zoom = 0, z = 1, last = "", tasks = null;
  /* the arrows come from the job as it is today; a task that is no longer there still shows, without arrows */
  const shape = async (r) => {
    let job = [];
    try { job = (await S.get("/jobs/" + encodeURIComponent(key))).tasks; } catch { /* the job may be gone: its runs stay */ }
    return (r.tareas || []).map((t) => job.find((x) => x.key === t.key) || { key: t.key, kind: { notebook_task: "agent", spark_python_task: "script", run_job_task: "run_job", condition_task: "condition", python_wheel_task: "wheel" }[t.tipo] || "unsupported", type: t.tipo || "", level: 0, depends_on: [] });
  };
  const draw = async (force) => {
    const state = await loadJobState();
    const j = (state.jobs || {})[key];
    const r = j && (j.runs || []).find((x) => x.id === id);
    if (!r) { view.innerHTML = empty("Run not found", `It may be older than the history the worker keeps (50 runs per job). <a href="#/runs">Back to Job runs</a>`); return; }
    const now = JSON.stringify(r);
    if (!force && now === last) return;                      // nothing new: do not move what the person is reading
    if (now !== last) tasks = await shape(r);
    last = now;
    const ts = r.tareas || [], ran = byKey(r);
    if (!tab) tab = ts.length > 1 ? "graph" : (r.eventos || []).length ? "timeline" : "graph";
    view.innerHTML = `<div id="run-page"><div class="page-head"><span class="icon-box">${ICON.jobs}</span><h1>${esc(j.nombre || key)}</h1><span class="muted mono">run ${esc(r.id)}</span>${runStatus(r.estado)}</div>
      ${r.error ? `<div class="errbox">${esc(r.error)}</div>` : ""}
      <div class="tabs" role="tablist">${[["graph", "Graph"], ["timeline", "Timeline"], ["list", "List"]].map(([v, l]) => `<button type="button" role="tab" data-tab="${v}" aria-selected="${tab === v}">${l}</button>`).join("")}</div>
      <div class="job-layout"><div>${!ts.length ? empty("No tasks recorded", "") : tab === "graph" ? `<div class="cv-panel">${cvFrame("canvas")}</div>` : tab === "timeline" ? runBars(r, sel) + runEvents(r) : runList(ts, sel)}</div>${cvSplitBar("job-split")}<aside class="side" id="side">${sel && ran[sel] ? taskResult(ran[sel], tasks.find((t) => t.key === sel)) : ""}${runFacts(r, j, key)}</aside></div></div>`;
    const canvas = $("#canvas"), paint = () => { z = cvPaint(canvas, taskGraph(tasks, { sel, ran }), zoom); };
    cvSplit($("#job-split"), { key: "memo.job.side", start: 360 }, () => { if (canvas) paint(); });
    if (canvas) paint();
    $("#run-page").onclick = (ev) => {                       // on the page itself, not on `view`: that one outlives it
      const b = ev.target.closest("[data-tab],[data-task],[data-z],[data-unsel]");
      if (!b || ev.target.closest("a")) return;
      if ("z" in b.dataset) { zoom = cvStep(z, b.dataset.z); paint(); return; }
      if ("tab" in b.dataset) tab = b.dataset.tab; else sel = "task" in b.dataset && b.dataset.task !== sel ? b.dataset.task : null;
      draw(true).catch(() => {});
    };
  };
  try { await draw(true); } catch (e) { view.innerHTML = errorBox(e, "the worker state"); }
  schedule(() => draw().catch(() => {}));
}
const runFacts = (r, j, key) => { const res = r.recursos || {}, row = (k, v) => (v ? `<div class="row"><span>${k}</span><span>${v}</span></div>` : "");
  const chips = (list, one) => (list && list.length ? list.slice(0, 12).map(one || ((x) => `<span class="chip">${esc(x)}</span>`)).join(" ") + (list.length > 12 ? ` <span class="muted">+${list.length - 12} more</span>` : "") : "");
  return `<details class="sec" open><summary>${ICON.caret}Run details</summary>${row("Job", `<a href="#/jobs/${esc(key)}">${esc(j.nombre || key)}</a>`)}${row("Started", esc(fmtTime(Date.parse(r.inicio))))}${row("Duration", `<span class="num">${fmtDur(runDuration(r))}</span>`)}${row("Launched", esc(triggerLabel(r.disparador)))}${row("Cost", `<span class="num">${fmtUsd(r.usd)}</span>`)}${row("Tokens", `<span class="num">${fmtInt(r.tokens)}</span>`)}
    ${row("Parameters", chips(Object.entries(r.parametros || {}).map(([k, v]) => `${k}: ${v}`)))}</details>
    ${Object.values(res).some((x) => x && x.length) ? `<details class="sec" open><summary>${ICON.caret}What it touched</summary>${row("Projects", chips(res.proyectos, (x) => `<a class="chip" href="#/projects/${encodeURIComponent(x)}">${esc(x)}</a>`))}${row("Agents", chips(res.agentes))}${row("Branches", chips(res.ramas))}${row("Pull requests", chips(res.prs, (x) => (/^https:\/\/github\.com\//.test(x) ? `<a class="chip" href="${esc(x)}" target="_blank" rel="noopener">#${esc(x.split("/").pop())}</a>` : `<span class="chip">${esc(x)}</span>`)))}${row("Environments", chips(res.ambientes))}${row("Files", chips(res.archivos))}</details>` : ""}`; };
const taskResult = (t, def) => { const [tone, icon] = TASK_LOOK[(def || {}).kind] || TASK_LOOK.unsupported;
  return `<div class="side-card task-panel"><div class="fl-head">${cvIcon(tone, icon)}<span><strong>${esc(t.key)}</strong><small>${esc(KIND_LABEL[(def || {}).kind] || t.tipo || "")}</small></span><button type="button" class="icon-btn" data-unsel aria-label="Close">${ICON.cross}</button></div>
    <div class="task-res"><p>${runStatus(t.estado)} <span class="muted num">${fmtDur(taskSecs(t))} · ${fmtInt(t.tokens)} tokens · ${fmtUsd(t.usd)}</span></p>${t.error ? `<h4>Error</h4><div class="errbox">${esc(t.error)}</div>` : ""}${t.salida ? `<h4>Output</h4><pre class="preview">${esc(t.salida)}</pre>` : t.error ? "" : '<p class="muted">This task left no output.</p>'}</div></div>`; };
/* Timeline view: one bar per task on the run's clock */
function runBars(r, sel) {
  const ts = r.tareas || [], a = Date.parse(r.inicio), end = Math.max(...ts.map((t) => Date.parse(t.fin || "") || 0), Date.parse(r.fin || "") || Date.now()), all = Math.max(end - a, 1000);
  return `<div class="panel tb"><div class="tb-row tb-head"><span></span><span class="tb-lane">${[0, 0.25, 0.5, 0.75].map((f) => `<i style="left:${f * 100}%">+${fmtDur((all * f) / 1000)}</i>`).join("")}</span></div>
    ${ts.map((t) => { const s = Date.parse(t.inicio || "") || a, w = Math.max(0, (Date.parse(t.fin || "") || (t.estado === "Running" ? Date.now() : s)) - s);
      return `<button type="button" class="tb-row ${t.key === sel ? "sel" : ""}" data-task="${esc(t.key)}"><span class="tb-name ${STATUS_KIND[t.estado] || "idle"}">${ICON[STATUS_KIND[t.estado] || "idle"]}<span>${esc(t.key)}</span></span><span class="tb-lane"><b class="${STATUS_KIND[t.estado] || "idle"}" style="left:${((s - a) / all) * 82}%;width:max(4px,${(w / all) * 82}%)"></b><small class="num" style="left:calc(max(4px,${(w / all) * 82}%) + ${((s - a) / all) * 82}% + 8px)">${t.inicio ? fmtDur(w / 1000) : esc(t.estado)}</small></span></button>`; }).join("")}</div>`;
}
const runList = (ts, sel) => `<div class="panel"><div class="table-wrap"><table><thead><tr><th>Status</th><th>Task</th><th>Type</th><th class="r">Duration</th><th class="r">Tokens</th><th class="r">Cost</th></tr></thead><tbody>
  ${ts.map((t) => `<tr class="click ${t.key === sel ? "sel" : ""}" data-task="${esc(t.key)}"><td>${runStatus(t.estado)}</td><td><button type="button" class="linkish">${esc(t.key)}</button></td><td class="muted">${esc(t.tipo || "–")}</td><td class="r num">${fmtDur(taskSecs(t))}</td><td class="r num">${fmtInt(t.tokens)}</td><td class="r num">${fmtUsd(t.usd)}</td></tr>`).join("")}</tbody></table></div></div>`;

/* Timeline: only the important steps of a run (project, size, assessment, branch, files changed, result), not every tool call. */
const EVENT_LABEL = { proyecto: "Project", talla: "Size", valoracion: "Assessment", pregunta: "Question", plan: "Plan", agente_inicia: "Agent", rama: "Branch",
  archivo_modificado: "File", pr: "Pull request", despliegue: "Deploy", validacion: "Validation", resultado: "Result", error: "Error" };

function runEvents(r) {
  const ev = r.eventos || [];
  if (!ev.length) return "";
  const t0 = Date.parse(ev[0].t);
  return `<h2 class="after">What happened</h2><div class="panel"><ul class="timeline">${ev.map((e) => `<li class="tl ${e.tipo === "error" ? "bad" : ""}"><span class="tl-t num">+${fmtDur(Math.max(0, (Date.parse(e.t) - t0) / 1000))}</span>
    <span class="chip">${esc(EVENT_LABEL[e.tipo] || e.tipo)}</span><span class="tl-x">${esc(e.texto)}${e.tarea ? ` <span class="muted">· ${esc(e.tarea)}</span>` : ""}</span></li>`).join("")}</ul></div>`;
}
