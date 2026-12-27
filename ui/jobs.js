/* Jobs & Pipelines: list, job detail (Runs, Tasks), side panel and task editor.
   Jobs are declarative YAML in the Databricks Asset Bundle format; every form here edits that YAML. */
"use strict";

const SUB = (s) => (s || "").replace(/^\/Workspace\//, "");
const jobTrigger = (j) => (j.schedule.source === "memo" ? "Memo schedule" : j.schedule.source === "cron" ? (j.paused ? "Paused · " : "") + cronText(j.schedule.cron) : "None");
const KIND_LABEL = { agent: "Agent prompt", script: "Python script", run_job: "Run job", condition: "If/else condition", wheel: "Google Tasks pipeline", unsupported: "Not supported" };
const RUN_IF_TEXT = { ALL_DONE: "If all dependencies finished", AT_LEAST_ONE_SUCCESS: "If at least one succeeded", NONE_FAILED: "If none failed", AT_LEAST_ONE_FAILED: "If at least one failed", ALL_FAILED: "If all failed" };
const OPS = { EQUAL_TO: "==", NOT_EQUAL: "!=", GREATER_THAN: ">", GREATER_THAN_OR_EQUAL: ">=", LESS_THAN: "<", LESS_THAN_OR_EQUAL: "<=" };

function cronText(c) {
  let m = /^0 (\d+) (\d+) \* \* \?$/.exec(c || "");
  const hhmm = (h, mi) => String(h).padStart(2, "0") + ":" + String(mi).padStart(2, "0");
  if (m) return "Every day at " + hhmm(m[2], m[1]);
  m = /^0 (\d+) (\d+) \? \* MON-FRI$/.exec(c || "");
  if (m) return "Every weekday at " + hhmm(m[2], m[1]);
  m = /^0 (\d+) (\d+) \? \* ([A-Z]{3})$/.exec(c || "");
  if (m) return "Every week on " + m[3] + " at " + hhmm(m[2], m[1]);
  if (c === "0 0 * * * ?") return "Every hour";
  return c || "None";
}
const recentIcons = (runs) => {
  const last = (runs || []).slice(0, 5).reverse();
  return last.length ? `<span class="runs-dots">${last.map((r) => `<span class="${STATUS_KIND[r.estado] || "idle"}" title="${esc(r.estado)}">${ICON[STATUS_KIND[r.estado] || "idle"]}</span>`).join("")}</span>` : '<span class="muted">—</span>';
};
const pageTabs = (active) => `<div class="tabs" role="tablist"><a href="#/jobs" ${active === "jobs" ? 'aria-current="page"' : ""}>Jobs &amp; pipelines</a><a href="#/runs" ${active === "runs" ? 'aria-current="page"' : ""}>Runs</a></div>`;

/* ================= list ================= */
const listState = { q: "", type: "jobs", who: "accessible" };
async function pageJobs(query) {
  crumbs.innerHTML = "";
  view.innerHTML = `<h1 style="margin-bottom:14px">Jobs &amp; Pipelines</h1>${pageTabs("jobs")}
    <details class="create-new" open><summary>${ICON.caret}Create new</summary>
      <div class="cards">${canWrite() ? `<button class="card" id="c-job" type="button"><span class="icon-box">${ICON.jobs}</span><span><b>Job</b><span>Orchestrate agent prompts, Python scripts and other jobs</span></span></button>
      <button class="card" id="c-agent" type="button"><span class="icon-box">${ICON.agent}</span><span><b>Agent job</b><span>A job that starts with one Claude prompt task</span></span></button>` : '<span class="hint">The workspace is read-only.</span>'}</div></details>
    <div class="toolbar"><input type="search" id="q" placeholder="Filter by name or ID substring" aria-label="Filter jobs" value="${esc(listState.q)}">
      <div class="seg" id="seg-type"></div><div class="seg" id="seg-who"></div>
      <span class="grow"></span><span class="muted" id="stamp"></span>
      ${canWrite() ? `<button class="btn primary" id="create">Create ${ICON.caret}</button>` : ""}</div>
    <div class="panel"><div class="table-wrap" id="grid">${loading}</div></div>`;
  let jobs = [], broken = {}, state = {};
  const draw = () => {
    const seg = (id, key, opts) => { const el = $(id); el.innerHTML = opts.map(([v, l]) => `<button type="button" data-v="${v}" aria-pressed="${listState[key] === v}">${l}</button>`).join(""); el.onclick = (ev) => { const b = ev.target.closest("button"); if (b) { listState[key] = b.dataset.v; draw(); } }; };
    seg("#seg-type", "type", [["all", "All"], ["jobs", "Jobs"]]);
    seg("#seg-who", "who", [["owned", "Owned by me"], ["accessible", "Accessible by me"], ["favs", "Favorites"]]);
    const q = listState.q.trim().toLowerCase();
    const rows = jobs.filter((j) => (!q || j.name.toLowerCase().includes(q) || j.key.toLowerCase().includes(q)) && (listState.who !== "favs" || favs.has("job:" + j.key)));
    $("#grid").innerHTML = (rows.length ? `<table><thead><tr><th style="width:34%">Name</th><th>Type</th><th>Tags</th><th>Run as</th><th>Trigger</th><th>Recent runs</th><th></th></tr></thead><tbody>${rows.map((j) =>
      `<tr><td><a href="#/jobs/${esc(j.key)}">${esc(j.name)}</a>${j.errors.length ? ' <span class="pill bad">Invalid</span>' : ""}</td>
        <td><span class="status idle" style="color:var(--text)">${ICON.jobs}Job</span></td>
        <td>${Object.entries(j.tags).map(([k, v]) => `<span class="chip">${esc(k)}${v ? ": " + esc(v) : ""}</span>`).join("") || ""}</td>
        <td><span class="status idle" style="color:var(--text)">${ICON.person}memo-agente</span></td><td>${esc(jobTrigger(j))}</td>
        <td>${recentIcons((state.jobs?.[j.key] || {}).runs)}</td>
        <td class="act">${canWrite() ? `<button class="icon-btn" data-run="${esc(j.key)}" aria-label="Run now" title="Run now" ${j.errors.length ? "disabled" : ""}>${ICON.play}</button><a class="icon-btn" href="#/jobs/${esc(j.key)}/tasks" aria-label="Edit" title="Edit">${ICON.pencil}</a>` : ""}<button class="icon-btn" data-more="${esc(j.key)}" aria-label="More" title="More">${ICON.kebab}</button></td></tr>`).join("")}</tbody></table>` : empty(jobs.length ? "No jobs match" : "No jobs yet", jobs.length ? "Clear the filter." : "Create one to start.")) +
      Object.entries(broken).map(([f, m]) => `<div class="errbox"><b>${esc(f)}</b>: ${esc(m)}</div>`).join("");
    $("#q").oninput = (ev) => { listState.q = ev.target.value; draw(); $("#q").focus(); };
    $("#grid").onclick = async (ev) => {
      const run = ev.target.closest("[data-run]");
      if (run) { try { await S.post(`/jobs/${encodeURIComponent(run.dataset.run)}/run`); toast("Run requested. The worker starts it within seconds."); } catch (e) { toast(e.message, "bad"); } return; }
      const more = ev.target.closest("[data-more]");
      if (more) jobMenu(more, jobs.find((j) => j.key === more.dataset.more), load);
    };
  };
  const load = async () => {
    try {
      const [r, st] = await Promise.all([S.get("/jobs"), loadJobState()]);
      jobs = r.jobs; broken = r.broken_files || {}; state = st;
      draw();
      $("#stamp").textContent = stamp();
    } catch (e) { $("#grid").innerHTML = errorBox(e, "the workspace service"); }
  };
  const c = $("#create"), cj = $("#c-job"), ca = $("#c-agent");
  if (c) c.onclick = () => createJobDialog(false);
  if (cj) cj.onclick = () => createJobDialog(false);
  if (ca) ca.onclick = () => createJobDialog(true);
  await load();
  if (query === "new" && canWrite()) createJobDialog(false);
  schedule(load);
}

function jobMenu(anchor, j, done) {
  openMenu(anchor, [
    { label: "Open", icon: ICON.chev, onClick: () => { location.hash = "#/jobs/" + j.key; } },
    ...(canWrite() ? [
      { label: "Clone", icon: ICON.copy, onClick: async () => { try { const n = await S.post(`/jobs/${encodeURIComponent(j.key)}/clone`); toast("Job cloned (paused)"); location.hash = "#/jobs/" + n.key; } catch (e) { toast(e.message, "bad"); } } },
      { label: "Edit as YAML", icon: ICON.script, onClick: () => yamlDialog(j.key, done) }, "-",
      { label: "Delete", icon: ICON.trash, danger: true, onClick: () => confirmBox("Delete job", `This removes <b>${esc(j.name)}</b> and its YAML file. Its run history stays.`, "Delete", async () => { await S.del("/jobs/" + encodeURIComponent(j.key)); toast("Job deleted"); location.hash = "#/jobs"; if (done) await done(); }) },
    ] : []),
  ]);
}

function createJobDialog(agent) {
  const dlg = openForm({
    title: agent ? "Create agent job" : "Create job", submit: "Create",
    html: `<label class="field">Name<input name="name" required maxlength="80" placeholder="Weekly digest" autocomplete="off"></label>
      <label class="field">Job key<input name="key" required maxlength="60" pattern="[A-Za-z0-9_\\-]+" placeholder="weekly-digest" autocomplete="off"><span class="hint">Used in file names and in <code>run_job_task</code>. Letters, digits, <code>-</code> and <code>_</code>.</span></label>`,
    onSubmit: async (f, close) => {
      const name = f.elements.name.value.trim(), key = (f.elements.key.value.trim() || slug(name));
      if (!name || !/^[A-Za-z0-9_\-]{1,60}$/.test(key)) throw new Error("Give the job a name and a key with letters, digits, '-' or '_'.");
      await S.put("/jobs/" + encodeURIComponent(key), { name });
      close(); toast("Job created");
      location.hash = "#/jobs/" + encodeURIComponent(key) + "/tasks";
    },
  });
  const f = $("form", dlg.dlg);
  f.elements.name.addEventListener("input", () => { if (!f.elements.key.dataset.touched) f.elements.key.value = slug(f.elements.name.value); });
  f.elements.key.addEventListener("input", () => { f.elements.key.dataset.touched = "1"; });
}

async function yamlDialog(key, done) {
  const job = await S.get("/jobs/" + encodeURIComponent(key));
  openForm({
    title: `Edit as YAML — ${job.name}`, wide: true, submit: "Save",
    html: `<p class="hint" style="margin-top:0">The job's file, in the <a href="https://learn.microsoft.com/azure/databricks/dev-tools/bundles/resources" target="_blank" rel="noopener">Databricks Asset Bundle</a> format. Anything Databricks supports but this worker can't run is kept and marked as not supported.</p>
      <textarea name="yaml" class="code" spellcheck="false" rows="22" ${canWrite() ? "" : "readonly"}>${esc(job.yaml)}</textarea>`,
    onSubmit: canWrite() ? async (f, close) => { await S.put("/jobs/" + encodeURIComponent(key), { yaml: f.elements.yaml.value }); close(); toast("Job saved"); if (done) await done(); } : undefined,
  });
}

/* ================= detail ================= */
async function pageJob(key, tab, query) {
  tab = tab === "tasks" ? "tasks" : "runs";
  let job, state, sel = null;
  crumbs.innerHTML = crumb([`<a href="#/jobs">Jobs &amp; Pipelines</a>`]);
  view.innerHTML = loading;
  const load = async () => { [job, state] = await Promise.all([S.get("/jobs/" + encodeURIComponent(key)), loadJobState()]); };
  try { await load(); } catch (e) {
    view.innerHTML = e.code === 404 ? empty("Job not found", `<a href="#/jobs">Back to Jobs &amp; Pipelines</a>`) : errorBox(e, "the workspace service");
    return;
  }
  recents.add("job:" + key);
  const reload = async () => { await load(); draw(); };
  const runNow = async (params) => { try { await S.post(`/jobs/${encodeURIComponent(key)}/run`, params ? { parameters: params } : {}); toast("Run requested. The worker starts it within seconds."); } catch (e) { toast(e.message, "bad"); } };

  const draw = () => {
    const st = (state.jobs || {})[key] || {};
    const w = canWrite();
    view.innerHTML = `<div class="page-head"><span class="icon-box">${ICON.jobs}</span><h1>${esc(job.name)}</h1>${starBtn("job:" + key)}
        ${job.errors.length ? '<span class="pill bad">Invalid</span>' : job.paused ? '<span class="pill warn">Paused</span>' : ""}
        <div class="tools"><button class="icon-btn" id="more" aria-label="More">${ICON.kebab}</button>
        ${w ? `<span class="split"><button class="btn primary" id="run" ${job.errors.length ? "disabled" : ""}>Run now</button><button class="btn primary" id="run-more" aria-label="More run options" ${job.errors.length ? "disabled" : ""}>${ICON.caret}</button></span>` : ""}</div></div>
      ${job.errors.map((m) => `<div class="errbox">${esc(m)}</div>`).join("")}${job.warnings.map((m) => `<div class="warnbox">${esc(m)}</div>`).join("")}
      <div class="tabs" role="tablist"><a href="#/jobs/${esc(key)}" ${tab === "runs" ? 'aria-current="page"' : ""}>Runs</a><a href="#/jobs/${esc(key)}/tasks" ${tab === "tasks" ? 'aria-current="page"' : ""}>Tasks</a></div>
      <div class="job-layout"><div id="tab"></div>${cvSplitBar("job-split")}<aside class="side" id="side"></aside></div>`;
    cvSplit($("#job-split"), { key: "memo.job.side", start: 360 }, () => fit());                 // before the drawing, so it already fits the saved width
    drawSide($("#side"), st);
    (tab === "runs" ? drawRuns : drawTasks)($("#tab"));
    $("#more").onclick = (ev) => openMenu(ev.currentTarget, [
      ...(w ? [{ label: "Clone", icon: ICON.copy, onClick: async () => { try { const n = await S.post(`/jobs/${encodeURIComponent(key)}/clone`); toast("Job cloned (paused)"); location.hash = "#/jobs/" + n.key; } catch (e) { toast(e.message, "bad"); } } }] : []),
      { label: w ? "Edit as YAML" : "View YAML", icon: ICON.script, onClick: () => yamlDialog(key, reload) },
      ...(w ? ["-", { label: "Delete", icon: ICON.trash, danger: true, onClick: () => confirmBox("Delete job", `This removes <b>${esc(job.name)}</b> and its YAML file. Its run history stays.`, "Delete", async () => { await S.del("/jobs/" + encodeURIComponent(key)); toast("Job deleted"); location.hash = "#/jobs"; }) }] : []),
    ]);
    if (w) {
      $("#run").onclick = () => runNow();
      $("#run-more").onclick = (ev) => openMenu(ev.currentTarget, [{ label: "Run now with different parameters", icon: ICON.play, onClick: () => runWithParams() }]);
    }
  };

  /* ----- Runs tab ----- */
  const drawRuns = (box) => {
    const runs = ((state.jobs || {})[key] || {}).runs || [];
    const last = runs.slice(0, 20).reverse();
    const keys = [...new Set([...job.tasks.map((t) => t.key), ...last.flatMap((r) => (r.tareas || []).map((t) => t.key))])];
    const durs = last.map((r) => runDuration(r) || 0), max = Math.max(...durs, 1);
    const cls = (st) => STATUS_KIND[st] || "idle", every = Math.ceil(last.length / 6);
    const tell = (r, i) => `<b>${esc(fmtTime(Date.parse(r.inicio)))}</b>${runStatus(r.estado)}<span>${fmtDur(durs[i])}</span><span>${fmtUsd(r.usd)}</span>${(r.tareas || []).filter((t) => cls(t.estado) !== "ok").slice(0, 3).map((t) => `<span class="muted">${esc(t.key)}: ${esc(t.estado)}</span>`).join("")}`;
    const key0 = '<span class="muted">Point at a run to see its detail; choose it to open it.</span>';
    box.innerHTML = `<h2 class="section-title">Runs</h2>
      ${last.length ? `<div class="rc"><div class="rc-tip" id="rc-tip" aria-live="polite">${key0}</div><div class="rc-body">
        <div class="rc-labels"><div class="rc-axis"><span class="num">${fmtDur(max)}</span><span class="num">${fmtDur(max / 2)}</span></div>${keys.map((k) => `<div class="rc-label" title="${esc(k)}">${esc(k)}</div>`).join("")}</div>
        <div class="rc-cols">${last.map((r, i) => `<a class="rc-col" data-i="${i}" href="#/runs/${esc(key)}/${esc(r.id)}" aria-label="Run of ${esc(fmtTime(Date.parse(r.inicio)))}: ${esc(r.estado)}, ${fmtDur(durs[i])}">
          <span class="rc-bar"><i class="${cls(r.estado)}" style="height:${Math.max(4, (durs[i] / max) * 100)}%"></i></span>${keys.map((k) => { const t = (r.tareas || []).find((x) => x.key === k); return `<span class="rc-sq ${t ? cls(t.estado) : "none"}"></span>`; }).join("")}
          <span class="rc-day">${i % every === 0 ? esc(new Date(r.inicio).toLocaleDateString("en-US", { month: "short", day: "numeric" })) : ""}</span></a>`).join("")}</div></div>
        <div class="rc-key">${[["ok", "Succeeded"], ["bad", "Failed"], ["run", "Running"], ["idle", "Skipped or canceled"]].map(([c, l]) => `<span><i class="rc-sq ${c}"></i>${l}</span>`).join("")}</div></div>` : ""}
      <div class="panel runs-table">${runs.length ? `<div class="table-wrap"><table><thead><tr><th>Start time</th><th>Run ID</th><th>Launched</th><th class="r">Duration</th><th>Status</th><th>Error code</th><th>Run parameters</th></tr></thead><tbody>${runs.map((r) =>
        `<tr class="click" data-href="#/runs/${esc(key)}/${esc(r.id)}"><td class="num"><a href="#/runs/${esc(key)}/${esc(r.id)}">${esc(fmtTime(Date.parse(r.inicio)))}</a></td><td class="mono">${esc(r.id)}</td><td>${esc(triggerLabel(r.disparador))}</td>
         <td class="r num">${fmtDur(runDuration(r))}</td><td>${runStatus(r.estado)}</td><td class="muted">${r.estado === "Failed" ? "FAILED" : ""}</td>
         <td>${Object.entries(r.parametros || {}).map(([k, v]) => `<span class="chip">${esc(k)}: ${esc(v)}</span>`).join("") || '<span class="muted">—</span>'}</td></tr>`).join("")}</tbody></table></div>`
        : empty("No runs yet", job.errors.length ? "Fix the job's errors, then run it." : w() ? "Choose <b>Run now</b> to start the first one." : "Runs appear here when the job starts.")}</div>`;
    const tip = $("#rc-tip"), show = (ev) => { const c = ev.target.closest(".rc-col"); tip.innerHTML = c ? tell(last[c.dataset.i], c.dataset.i) : key0; };
    if (tip) { const cols = $(".rc-cols", box); cols.onmouseover = show; cols.addEventListener("focusin", show); cols.onmouseleave = show; }
    box.onclick = (ev) => { const tr = ev.target.closest("tr[data-href]"); if (tr && !ev.target.closest("a")) location.hash = tr.dataset.href; };
  };
  const w = canWrite;

  /* ----- Tasks tab ----- */
  let zoom = 0, z = 1, fit = () => {};                    // zoom 0 = fit; `fit` paints the drawing again when the panel changes width
  const drawTasks = (box) => {
    const fresh = sel === "__new__", t = job.tasks.find((x) => x.key === sel);
    box.innerHTML = `<div class="cv-panel"><div class="cv-top"><span class="muted">${job.tasks.length ? "Choose a task to see and change it." : ""}</span><span class="grow"></span>${w() ? `<button class="btn small" id="add-task" type="button">${ICON.plus} Add task</button>` : ""}</div>
      ${job.tasks.length ? cvFrame("canvas") : empty("This job has no tasks", "Add the first one.")}</div>`;
    const canvas = $("#canvas"), paint = () => { z = cvPaint(canvas, taskGraph(job.tasks, { sel, ran: byKey(st0()) }), zoom); };
    fit = canvas ? paint : () => {};
    if (canvas) { paint(); canvas.onclick = (ev) => {
      const n = ev.target.closest("[data-task]"), zb = ev.target.closest("[data-z]");
      if (zb) { zoom = cvStep(z, zb.dataset.z); paint(); } else if (n) { sel = n.dataset.task; drawTasks($("#tab")); }
    }; }
    const add = $("#add-task"), side = $("#side"), done = () => { sel = null; drawTasks($("#tab")); };
    if (add) add.onclick = () => { sel = "__new__"; drawTasks($("#tab")); };
    if (!t && !fresh) { drawSide(side, (state.jobs || {})[key] || {}); return; }
    const [tone, icon] = TASK_LOOK[t ? t.kind : "agent"] || TASK_LOOK.unsupported;
    side.innerHTML = `<div class="side-card task-panel"><div class="fl-head">${cvIcon(tone, t ? icon : ICON.plus)}<span><strong>${esc(t ? t.key : "New task")}</strong><small>${esc(t ? KIND_LABEL[t.kind] || t.type : "Choose its type below")}</small></span><button type="button" class="icon-btn" id="t-close" aria-label="Close">${ICON.cross}</button></div>
      ${t && w() ? `<div class="task-acts"><button class="btn small" data-a="run">${ICON.play} Run</button><button class="btn small" data-a="clone">${ICON.copy} Clone</button><button class="btn small" data-a="toggle">${ICON.ban} ${t.disabled ? "Enable" : "Disable"}</button><button class="btn small danger" data-a="del">${ICON.trash} Delete</button></div>` : ""}
      <div class="task-form" id="tform">${loading}</div></div>`;
    $("#t-close").onclick = done;
    const acts = $(".task-acts", side);
    if (acts) acts.onclick = (ev) => { const b = ev.target.closest("[data-a]"); if (b) taskActions[b.dataset.a](sel); };
    renderTaskForm($("#tform"), job, fresh ? null : sel, { reload, cancel: done, saved: (k) => { sel = k; } });
    if (innerWidth < 1100) side.scrollIntoView({ block: "start" });
  };
  const st0 = () => (((state.jobs || {})[key] || {}).runs || [])[0];
  const taskActions = {
    run: async (k) => { try { await S.post(`/jobs/${encodeURIComponent(key)}/tasks/${encodeURIComponent(k)}/run`); toast(`Run requested for task ${k}.`); } catch (e) { toast(e.message, "bad"); } },
    clone: async (k) => { const t = job.tasks.find((x) => x.key === k); let nk = k + "_copy"; let n = 2; while (job.tasks.some((x) => x.key === nk)) nk = `${k}_copy${n++}`;
      const spec = { ...t.spec }; delete spec.task_key; try { await S.put(`/jobs/${encodeURIComponent(key)}/tasks/${encodeURIComponent(nk)}`, { task: spec }); sel = nk; toast("Task cloned"); await reload(); } catch (e) { toast(e.message, "bad"); } },
    toggle: async (k) => { const t = job.tasks.find((x) => x.key === k); try { await S.put(`/jobs/${encodeURIComponent(key)}/tasks/${encodeURIComponent(k)}`, { task: { disabled: t.disabled ? null : true } }); toast(t.disabled ? "Task enabled" : "Task disabled"); await reload(); } catch (e) { toast(e.message, "bad"); } },
    del: (k) => confirmBox("Delete task", `Delete task <b>${esc(k)}</b>? Tasks that depend on it lose that dependency.`, "Delete", async () => { await S.del(`/jobs/${encodeURIComponent(key)}/tasks/${encodeURIComponent(k)}`); sel = null; toast("Task deleted"); await reload(); }),
  };

  /* ----- side panel ----- */
  const drawSide = (box, st) => {
    const sch = job.schedule, w2 = canWrite();
    const next = !job.paused && st.proximo ? `next run ${fmtIn(Date.parse(st.proximo)).replace(/^in /, "in ")}` : "";
    const params = Object.entries(job.parameters || {});
    box.innerHTML = `<details class="sec" open><summary>${ICON.caret}Job details</summary>
        <div class="row"><span>Job ID</span><span class="mono">${esc(job.key)} <button class="icon-btn" data-copy="${esc(job.key)}" aria-label="Copy job ID">${ICON.copy}</button></span></div>
        <div class="row"><span>Creator</span><span class="person">${ICON.person}memo-agente</span></div>
        <div class="row"><span>Run as</span><span class="person">${ICON.person}memo-agente</span></div>
        <div class="row"><span>Description</span><span>${job.description ? `${esc(job.description)} ${w2 ? `<button class="icon-btn" id="edit-desc" aria-label="Edit description">${ICON.pencil}</button>` : ""}` : w2 ? '<button class="btn small" id="edit-desc">Add description</button>' : '<span class="muted">None</span>'}</span></div>
        <div class="row"><span>Compute</span><span><span class="badge">Local worker</span></span></div>
        <div class="row"><span>File</span><span class="mono">${esc(job.file)}</span></div></details>
      <details class="sec" open><summary>${ICON.caret}Schedules &amp; Triggers</summary>
        ${sch.source === "cron" ? `<div>${esc(cronText(sch.cron))} <span class="muted">(${esc(sch.timezone)})</span>${job.paused ? ' <span class="pill warn">Paused</span>' : ""}</div>${next ? `<div class="hint">${esc(next)}</div>` : ""}`
          : sch.source === "memo" ? '<div>Uses the schedule set in Memo (Claude → Settings).</div>' : '<div class="muted">No trigger. The job runs only when you start it or another job does.</div>'}
        ${w2 ? `<div class="btns"><button class="btn small" id="edit-trigger">${sch.source === "cron" ? "Edit trigger" : "Add trigger"}</button>${sch.source === "cron" ? `<button class="btn small" id="pause-trigger">${job.paused ? "Resume" : "Pause"}</button><button class="btn small" id="del-trigger">Delete</button>` : ""}</div>` : ""}</details>
      <details class="sec" open><summary>${ICON.caret}Job parameters</summary>
        <div class="params">${params.length ? params.map(([k, v]) => `<div class="row"><span>${esc(k)}</span><span class="${v === "" ? "empty-v" : ""}">${v === "" ? "Empty" : esc(v)}</span></div>`).join("") : '<div class="muted">No job parameters are defined for this job.</div>'}</div>
        ${w2 ? '<div class="btns"><button class="btn small" id="edit-params">Edit parameters</button></div>' : ""}</details>
      <details class="sec" open><summary>${ICON.caret}Compute</summary><span class="badge">Local worker</span><div class="hint" style="margin-top:6px">Tasks run inside the worker container.</div></details>
      <details class="sec" open><summary>${ICON.caret}Tags</summary>${Object.keys(job.tags || {}).length ? Object.entries(job.tags).map(([k, v]) => `<span class="chip">${esc(k)}${v ? ": " + esc(v) : ""}</span>`).join("") : '<span class="muted">None</span>'}
        ${w2 ? '<div class="btns"><button class="btn small" id="edit-tags">Edit tags</button></div>' : ""}</details>`;
    const on = (id, fn) => { const el = $(id, box); if (el) el.onclick = fn; };
    on("#edit-desc", editDescription); on("#edit-trigger", editTrigger); on("#edit-params", editParams); on("#edit-tags", editTags);
    on("#pause-trigger", async () => { try { await S.post(`/jobs/${encodeURIComponent(key)}/${job.paused ? "resume" : "pause"}`); toast(job.paused ? "Job resumed" : "Job paused"); await reload(); } catch (e) { toast(e.message, "bad"); } });
    on("#del-trigger", () => confirmBox("Delete trigger", "The job stops running on a schedule. You can still run it manually.", "Delete", async () => { await S.put(`/jobs/${encodeURIComponent(key)}/settings`, { schedule: { cron: "" } }); toast("Trigger deleted"); await reload(); }));
  };
  const saveSettings = async (body, msg, close) => { await S.put(`/jobs/${encodeURIComponent(key)}/settings`, body); close(); toast(msg); await reload(); };
  const editDescription = () => openForm({ title: "Description", html: `<label class="field">Description<textarea name="d" rows="4" maxlength="500">${esc(job.description)}</textarea></label>`, onSubmit: (f, close) => saveSettings({ description: f.elements.d.value.trim() }, "Description saved", close) });
  const editTags = () => { let ed; openForm({ title: "Edit tags", html: '<div id="kv"></div>', onSubmit: (f, close) => saveSettings({ tags: Object.fromEntries(ed.get()) }, "Tags saved", close) }); ed = kvEditor($("dialog[open] #kv"), Object.entries(job.tags || {}), { keyLabel: "Key", valueLabel: "Value" }); };
  const editParams = () => { let ed; openForm({ title: "Edit job parameters", html: '<p class="hint" style="margin-top:0">Tasks can use them as <code>{{job.parameters.name}}</code>.</p><div id="kv"></div>', onSubmit: (f, close) => saveSettings({ parameters: Object.fromEntries(ed.get()) }, "Parameters saved", close) }); ed = kvEditor($("dialog[open] #kv"), Object.entries(job.parameters || {}), { keyLabel: "Name", valueLabel: "Default value" }); };
  const runWithParams = () => { let ed; openForm({ title: "Run now with different parameters", submit: "Run", html: '<p class="hint" style="margin-top:0">These values apply to this run only.</p><div id="kv"></div>', onSubmit: async (f, close) => { await S.post(`/jobs/${encodeURIComponent(key)}/run`, { parameters: Object.fromEntries(ed.get()) }); close(); toast("Run requested. The worker starts it within seconds."); } }); ed = kvEditor($("dialog[open] #kv"), Object.entries(job.parameters || {}), { keyLabel: "Name", valueLabel: "Value" }); };
  const editTrigger = () => {
    const cur = job.schedule.source === "cron" ? job.schedule.cron : "0 0 8 * * ?";
    const dlg = openForm({
      title: job.schedule.source === "cron" ? "Edit trigger" : "Add trigger", wide: true, submit: "Save",
      html: `<div class="two"><label class="field">Repeat<select name="preset"><option value="day">Every day</option><option value="weekday">Every weekday</option><option value="week">Every week (Monday)</option><option value="hour">Every hour</option><option value="custom">Custom cron</option></select></label>
        <label class="field">At<input name="time" type="time" value="08:00"></label></div>
        <label class="field">Quartz cron expression<input name="cron" class="mono" value="${esc(cur)}" autocomplete="off"><span class="hint">Seconds minutes hours day-of-month month day-of-week. One of the two day fields must be <code>?</code>.</span></label>
        <label class="field">Time zone<input name="tz" value="${esc(job.schedule.timezone && job.schedule.source === "cron" ? job.schedule.timezone : "America/Bogota")}" autocomplete="off"></label>
        <label class="check"><input type="checkbox" name="paused" ${job.paused ? "checked" : ""}> Create the trigger paused</label>`,
      onSubmit: (f, close) => saveSettings({ schedule: { cron: f.elements.cron.value.trim(), timezone: f.elements.tz.value.trim() || "UTC", paused: f.elements.paused.checked } }, "Trigger saved", close),
    });
    const f = $("form", dlg.dlg);
    const m = /^0 (\d+) (\d+) /.exec(cur);
    if (m) f.elements.time.value = String(m[2]).padStart(2, "0") + ":" + String(m[1]).padStart(2, "0");
    const preset = { "0 0 * * * ?": "hour" }[cur] || (/^0 \d+ \d+ \* \* \?$/.test(cur) ? "day" : /MON-FRI$/.test(cur) ? "weekday" : /\? \* MON$/.test(cur) ? "week" : "custom");
    f.elements.preset.value = preset;
    const gen = () => { const [h, mi] = (f.elements.time.value || "08:00").split(":").map(Number); const p = f.elements.preset.value;
      if (p === "custom") return; f.elements.cron.value = p === "hour" ? "0 0 * * * ?" : p === "day" ? `0 ${mi} ${h} * * ?` : p === "weekday" ? `0 ${mi} ${h} ? * MON-FRI` : `0 ${mi} ${h} ? * MON`; };
    f.elements.preset.addEventListener("change", gen); f.elements.time.addEventListener("change", gen);
    f.elements.cron.addEventListener("input", () => { f.elements.preset.value = "custom"; });
  };

  draw();
  schedule(async () => { if (document.querySelector("dialog[open]")) return; try { await load(); if (tab === "runs") draw(); else if (!sel) drawTasks($("#tab")); } catch { /* sigue con lo ultimo */ } });
}

/* ================= graph: left to right, one column per level ================= */
const TASK_LOOK = { agent: ["blue", ICON.agent], script: ["teal", ICON.script], run_job: ["indigo", ICON.jobs], condition: ["violet", ICON.cond], wheel: ["blue", ICON.agent], unsupported: ["slate", ICON.warn] };
const TG = { W: 216, H: 56, GX: 64, GY: 44, PAD: 30 };
function nodeSub(t) {
  if (t.kind === "agent") return SUB(t.notebook_path) || "No file";
  if (t.kind === "script") return SUB(t.python_file) || "No file";
  if (t.kind === "run_job") return "Run job: " + (t.target_job || "?");
  if (t.kind === "condition" && t.condition) return `${t.condition.left} ${OPS[String(t.condition.op).toUpperCase()] || t.condition.op} ${t.condition.right}`;
  return KIND_LABEL[t.kind] || t.type;
}
const stateBadge = (st, text) => cvBadge(STATUS_KIND[st] || "idle", text || st);
const taskSecs = (t) => (t.inicio && t.fin ? (Date.parse(t.fin) - Date.parse(t.inicio)) / 1000 : null);
/* `ran`: task key -> its result in a run; each card shows how long it took and how it ended. */
function taskGraph(tasks, { sel = null, ran = {} } = {}) {
  const cols = [], pos = {};
  tasks.forEach((t) => (cols[t.level || 0] = cols[t.level || 0] || []).push(t));
  const tall = Math.max(...cols.map((c) => c.length)), rows = TG.PAD * 2 + tall * TG.H + (tall - 1) * TG.GY, W = TG.PAD * 2 + cols.length * TG.W + (cols.length - 1) * TG.GX;
  cols.forEach((c, i) => { let y = (rows - c.length * TG.H - (c.length - 1) * TG.GY) / 2; c.forEach((t) => { pos[t.key] = { x: TG.PAD + i * (TG.W + TG.GX), y }; y += TG.H + TG.GY; }); });
  let svg = "", html = "", H = rows;
  tasks.forEach((t) => (t.depends_on || []).forEach((d) => {
    const a = pos[d.task_key], b = pos[t.key];
    if (!a || !b) return;
    const x1 = a.x + TG.W, y1 = a.y + TG.H / 2, y2 = b.y + TG.H / 2, far = b.x - x1 > TG.GX + 1, bus = b.x - TG.GX / 2;
    let dip = 0;
    if (far) { dip = H; H += 14; }                         // it skips a column: it goes under everything, in its own lane
    svg += cvArrow(far ? [[x1, y1], [x1 + TG.GX / 2, y1], [x1 + TG.GX / 2, dip], [bus, dip], [bus, y2], [b.x, y2]] : y1 === y2 ? [[x1, y1], [b.x, y2]] : [[x1, y1], [bus, y1], [bus, y2], [b.x, y2]]);
    if (d.outcome) html += cvLabel(b.x - TG.GX / 4 - 2, y2 - 15, d.outcome === "true" ? "True" : "False");
  }));
  tasks.forEach((t) => {
    const [tone, icon] = TASK_LOOK[t.kind] || TASK_LOOK.unsupported, p = pos[t.key], r = ran[t.key];
    if ((t.depends_on || []).length && RUN_IF_TEXT[t.run_if]) html += `<span class="cv-cap" style="left:${p.x}px;top:${p.y + TG.H + 4}px;width:${TG.W}px">${RUN_IF_TEXT[t.run_if]}</span>`;
    html += cvCard({ id: t.key, attr: "task", x: p.x, y: p.y, w: TG.W, h: TG.H, tone, icon, title: t.key, sub: nodeSub(t), sel: t.key === sel, cls: t.disabled ? "off" : r && STATUS_KIND[r.estado] === "bad" ? "failed" : "",
      badge: t.disabled ? cvBadge("idle", "Disabled") : r ? stateBadge(r.estado, taskSecs(r) !== null ? fmtDur(taskSecs(r)) : r.estado) : "", hint: r ? `${t.key}: ${r.estado}` : `${t.key} · ${KIND_LABEL[t.kind] || t.type}` });
  });
  return { W, H, svg, html, middle: true };
}
const byKey = (run) => Object.fromEntries(((run && run.tareas) || []).map((t) => [t.key, t]));

/* ================= task form ================= */
function diffDict(oldD, newD) { const out = { ...newD }; Object.keys(oldD || {}).forEach((k) => { if (!(k in newD)) out[k] = null; }); return out; }
const FILE_START = { md: "Describe here what Claude should do in this task.\nUse {{job.parameters.name}} for job parameters.\n", py: "# Python script run by this task.\nimport sys\nprint(\"hello\", sys.argv[1:])\n" };

async function renderTaskForm(box, job, key, ctl) {
  const t = key ? job.tasks.find((x) => x.key === key) : null;
  if (!t && key) { box.innerHTML = ""; return; }
  if (!t && !job.tasks.length && false) return;
  const w = canWrite();
  let skills = [], servers = [], files = [], otherJobs = [];
  try { [skills, servers, files, otherJobs] = await Promise.all([S.get("/skills").then((r) => r.skills), S.get("/mcp").then((r) => r.servers), S.get("/workspace/files").then((r) => r.files), S.get("/jobs").then((r) => r.jobs.filter((j) => j.key !== job.key))]); } catch { /* el formulario funciona sin estas listas */ }
  const kind = t ? t.kind : "agent";
  const others = job.tasks.filter((x) => x.key !== key);
  const dep = (x) => (t ? t.depends_on.find((d) => d.task_key === x.key) : null);
  const bp = t && t.kind === "agent" ? Object.entries((t.spec.notebook_task || {}).base_parameters || {}).filter(([k]) => !["skills", "mcp_servers", "max_usd"].includes(k)) : [];
  const fixed = t && t.kind === "unsupported";
  const dis = !w || fixed ? "disabled" : "";
  const path = t ? (t.kind === "agent" ? t.notebook_path : t.kind === "script" ? t.python_file : "") : "";
  const defaultPath = (k, ext) => `/Workspace/memo-agente/${job.key}/${k || "task"}.${ext}`;
  box.innerHTML = `<div class="body"><fieldset ${dis}>
    <div class="frow"><label for="f-key">Task name*</label><input id="f-key" name="key" value="${esc(key || "")}" ${t ? "disabled" : ""} required maxlength="100" pattern="[A-Za-z0-9_\\-.]+" placeholder="collect" autocomplete="off"></div>
    <div class="frow"><label for="f-kind">Type*</label><select id="f-kind" name="kind" ${t ? "disabled" : ""}>${[["agent", "Agent prompt (Claude)"], ["script", "Python script"], ["run_job", "Run Job"], ["condition", "If/else condition"], ...(t && t.kind === "wheel" ? [["wheel", "Google Tasks pipeline"]] : []), ...(fixed ? [["unsupported", t.type + " (not supported)"]] : [])].map(([v, l]) => `<option value="${v}" ${kind === v ? "selected" : ""}>${esc(l)}</option>`).join("")}</select></div>
    <div data-for="agent script"><div class="frow"><label>Source*</label><select disabled><option>Workspace</option></select></div>
      <div class="frow"><label for="f-path">Path*</label><div><div class="path-row"><input id="f-path" name="path" value="${esc(path)}" list="ws-files" placeholder="/Workspace/memo-agente/${esc(job.key)}/task.md" autocomplete="off"><button type="button" class="btn icon" id="open-file" title="Open or create the file" aria-label="Open or create the file">${ICON.ext}</button></div>
        <datalist id="ws-files">${files.map((f) => `<option value="${esc(f.path)}">`).join("")}</datalist><span class="hint" id="path-hint">Agent prompts are <code>.md</code> files, scripts are <code>.py</code>. The file is created for you if it doesn't exist.</span></div></div></div>
    <div data-for="agent"><div class="frow"><span class="lab">Skills</span><div class="checks">${skills.length ? skills.map((s) => `<label class="check"><input type="checkbox" name="skills" value="${esc(s.name)}" ${t && t.skills.includes(s.name) ? "checked" : ""}> ${esc(s.name)}</label>`).join("") : '<span class="hint">None yet. Create one in <a href="#/skills">Skills</a>.</span>'}</div></div>
      <div class="frow"><span class="lab">MCP servers</span><div class="checks">${servers.length ? servers.map((s) => `<label class="check"><input type="checkbox" name="mcp" value="${esc(s.name)}" ${t && t.mcp_servers.includes(s.name) ? "checked" : ""}> ${esc(s.name)}</label>`).join("") : '<span class="hint">None yet. Add one in <a href="#/mcp">MCP servers</a>.</span>'}</div></div>
      <div class="frow"><label for="f-usd">Cost limit (USD)</label><input id="f-usd" name="max_usd" type="number" min="0.01" step="0.01" value="${esc(t && t.max_usd ? t.max_usd : "0.50")}"></div>
      <div class="frow"><span class="lab">Parameters</span><div><div class="seg ui-json" role="group"><button type="button" data-pm="ui" aria-pressed="true">UI</button><button type="button" data-pm="json" aria-pressed="false">JSON</button></div><div id="kv-p"></div><textarea id="json-p" class="code" rows="4" hidden style="min-height:90px"></textarea></div></div></div>
    <div data-for="script"><div class="frow"><label for="f-args">Parameters</label><div><textarea id="f-args" name="args" rows="3" class="code" style="min-height:70px" placeholder="One argument per line, e.g. {{job.parameters.name}}">${esc(t && t.arguments ? t.arguments.join("\n") : "")}</textarea><span class="hint">They reach the script as <code>sys.argv</code>.</span></div></div></div>
    <div data-for="run_job"><div class="frow"><label for="f-target">Job*</label><select id="f-target" name="target">${otherJobs.map((j) => `<option value="${esc(j.key)}" ${t && t.target_job === j.key ? "selected" : ""}>${esc(j.name)}</option>`).join("") || "<option value=''>No other jobs</option>"}</select></div></div>
    <div data-for="condition"><div class="frow"><label>Condition*</label><div class="two" style="grid-template-columns:1fr 150px 1fr"><input name="left" value="${esc(t && t.condition ? t.condition.left : "")}" placeholder="{{tasks.collect.values.output}}" autocomplete="off" aria-label="Left"><select name="op" aria-label="Operator">${Object.entries(OPS).map(([k, v]) => `<option value="${k}" ${t && t.condition && String(t.condition.op).toUpperCase() === k ? "selected" : ""}>${v} (${k.toLowerCase().replace(/_/g, " ")})</option>`).join("")}</select><input name="right" value="${esc(t && t.condition ? t.condition.right : "")}" autocomplete="off" aria-label="Right"></div></div></div>
    <div class="frow"><span class="lab">Depends on</span><div class="deps">${others.length ? others.map((x) => `<div class="dep"><label class="check"><input type="checkbox" name="dep" value="${esc(x.key)}" ${dep(x) ? "checked" : ""}> ${esc(x.key)}</label>${x.kind === "condition" ? `<select name="out-${esc(x.key)}" aria-label="Outcome of ${esc(x.key)}"><option value="">any result</option><option value="true" ${dep(x)?.outcome === "true" ? "selected" : ""}>True</option><option value="false" ${dep(x)?.outcome === "false" ? "selected" : ""}>False</option></select>` : ""}</div>`).join("") : '<span class="hint">No other tasks yet.</span>'}</div></div>
    <div class="frow"><label for="f-runif">Run if dependencies</label><select id="f-runif" name="run_if">${[["ALL_SUCCESS", "All succeeded"], ["ALL_DONE", "All done"], ["AT_LEAST_ONE_SUCCESS", "At least one succeeded"], ["NONE_FAILED", "None failed"], ["AT_LEAST_ONE_FAILED", "At least one failed"], ["ALL_FAILED", "All failed"]].map(([v, l]) => `<option value="${v}" ${(t ? t.run_if : "ALL_SUCCESS") === v ? "selected" : ""}>${l}</option>`).join("")}</select></div>
    <div class="frow"><label for="f-retries">Retries</label><input id="f-retries" name="retries" type="number" min="0" max="5" value="${t ? t.max_retries : 0}" style="max-width:120px"></div>
    <div class="frow"><label for="f-timeout">Timeout (seconds)</label><input id="f-timeout" name="timeout" type="number" min="0" step="30" value="${t && t.timeout_seconds ? t.timeout_seconds : 0}" style="max-width:160px"></div>
    <div class="frow"><label for="f-desc">Description</label><input id="f-desc" name="description" value="${esc(t ? t.description : "")}" maxlength="200" autocomplete="off"></div></fieldset>
    ${fixed ? `<p class="hint">${esc(t.type)} can't run in memo-agente. It is kept in the YAML; edit or remove it with Edit as YAML.</p>` : ""}
    <div class="form-error" id="tf-err" hidden></div></div>
    ${w && !fixed ? `<footer><button type="button" class="btn" id="tf-cancel">Cancel</button><button type="button" class="btn primary" id="tf-save">Save task</button></footer>` : ""}`;
  const q = (n) => box.querySelector(`[name="${n}"]`);
  const sync = () => { const k = q("kind").value; box.querySelectorAll("[data-for]").forEach((d) => { d.hidden = !d.dataset.for.split(" ").includes(k); }); };
  q("kind").addEventListener("change", () => { sync(); const ext = q("kind").value === "script" ? "py" : "md"; if (!q("path").value || /\/task\.(md|py)$/.test(q("path").value) || /\/[^/]*\.(md|py)$/.test(q("path").value) && !t) q("path").value = defaultPath(q("key").value || "task", ext); });
  q("key").addEventListener("input", () => { if (!t && /\/memo-agente\//.test(q("path").value) && !q("path").dataset.touched) q("path").value = defaultPath(q("key").value, q("kind").value === "script" ? "py" : "md"); });
  q("path").addEventListener("input", () => { q("path").dataset.touched = "1"; });
  sync();
  if (!t && !q("path").value) q("path").value = defaultPath("task", "md");
  const kvBox = $("#kv-p", box);
  let ed = kvBox ? kvEditor(kvBox, bp, { keyLabel: "Key", valueLabel: "Value" }) : null;
  const jsonBox = $("#json-p", box);
  box.querySelectorAll("[data-pm]").forEach((b) => b.addEventListener("click", () => {
    const toJson = b.dataset.pm === "json";
    box.querySelectorAll("[data-pm]").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    if (toJson) { jsonBox.value = JSON.stringify(Object.fromEntries(ed.get()), null, 2); } else { try { const o = JSON.parse(jsonBox.value || "{}"); kvBox.innerHTML = ""; ed = kvEditor(kvBox, Object.entries(o).map(([k, v]) => [k, String(v)]), { keyLabel: "Key", valueLabel: "Value" }); } catch { return toast("That JSON isn't valid", "bad"); } }
    kvBox.hidden = toJson; jsonBox.hidden = !toJson;
  }));
  const err = (m) => { const e = $("#tf-err", box); e.textContent = m; e.hidden = !m; };
  const openFile = $("#open-file", box);
  if (openFile) openFile.onclick = () => fileEditor(q("path").value.trim(), q("kind").value === "script" ? "py" : "md");
  const cancel = $("#tf-cancel", box);
  if (cancel) cancel.onclick = () => ctl.cancel();
  const save = $("#tf-save", box);
  if (save) save.onclick = async () => {
    err("");
    try {
      const k = t ? key : q("key").value.trim();
      if (!/^[A-Za-z0-9_\-.]{1,100}$/.test(k)) throw new Error("The task name may only use letters, digits, '-', '_' and '.'.");
      if (!t && job.tasks.some((x) => x.key === k)) throw new Error("This job already has a task with that name.");
      const kd = t ? t.kind : q("kind").value;
      const deps = [...box.querySelectorAll("input[name=dep]:checked")].map((c) => { const o = box.querySelector(`[name="out-${CSS.escape(c.value)}"]`); return o && o.value ? { task_key: c.value, outcome: o.value } : { task_key: c.value }; });
      const retries = Number(q("retries").value), timeout = Number(q("timeout").value);
      const patch = { description: q("description").value.trim() || null, depends_on: deps.length ? deps : null, run_if: deps.length && q("run_if").value !== "ALL_SUCCESS" ? q("run_if").value : null, max_retries: retries > 0 ? retries : null, timeout_seconds: timeout > 0 ? timeout : null };
      let starter = null;
      if (kd === "agent" || kd === "script") {
        const p = q("path").value.trim(), ext = kd === "script" ? ".py" : ".md";
        if (!p.startsWith("/Workspace/") || !p.endsWith(ext)) throw new Error(`The path must start with /Workspace/ and end in ${ext}.`);
        if (!files.some((f) => f.path === p)) starter = [p, FILE_START[kd === "script" ? "py" : "md"]];
        if (kd === "agent") {
          const pick = (n) => [...box.querySelectorAll(`input[name=${n}]:checked`)].map((c) => c.value).join(",");
          let extra = Object.fromEntries(ed.get());
          if (!jsonBox.hidden) { try { extra = JSON.parse(jsonBox.value || "{}"); } catch { throw new Error("The parameters JSON isn't valid."); } }
          const oldBp = t ? (t.spec.notebook_task || {}).base_parameters || {} : {};
          const bpNew = { ...Object.fromEntries(Object.entries(extra).map(([a, b]) => [a, String(b)])), skills: pick("skills") || null, mcp_servers: pick("mcp") || null, max_usd: String(Number(q("max_usd").value) || 0.5) };
          for (const kk of Object.keys(oldBp)) if (!(kk in bpNew)) bpNew[kk] = null;
          patch.notebook_task = { notebook_path: p, source: "WORKSPACE", base_parameters: bpNew };
        } else {
          patch.spark_python_task = { python_file: p, source: "WORKSPACE", parameters: q("args").value.split("\n").map((x) => x.trim()).filter(Boolean) };
        }
      } else if (kd === "run_job") {
        if (!q("target").value) throw new Error("Pick the job to run.");
        patch.run_job_task = { job_id: "${resources.jobs." + q("target").value + ".id}" };
      } else if (kd === "condition") {
        patch.condition_task = { op: q("op").value, left: q("left").value, right: q("right").value };
      }
      if (starter) await S.put("/workspace/file?path=" + encodeURIComponent(starter[0]), { content: starter[1] });
      await S.put(`/jobs/${encodeURIComponent(job.key)}/tasks/${encodeURIComponent(k)}`, { task: patch });
      ctl.saved(k); toast("Task saved"); await ctl.reload();
    } catch (e) { err(e.message || String(e)); }
  };
}

/* ================= workspace file editor ================= */
async function fileEditor(path, ext) {
  if (!path.startsWith("/Workspace/")) return toast("The path must start with /Workspace/.", "bad");
  let content = FILE_START[ext] || "", exists = true;
  try { content = (await S.get("/workspace/file?path=" + encodeURIComponent(path))).content; } catch (e) { if (e.code === 404) exists = false; else return toast(e.message, "bad"); }
  openForm({
    title: path, xl: true, wide: true, submit: exists ? "Save" : "Create file",
    html: `${exists ? "" : '<p class="hint" style="margin-top:0">This file doesn\'t exist yet. Saving creates it.</p>'}<textarea name="c" class="code" spellcheck="false" rows="24" ${canWrite() ? "" : "readonly"}>${esc(content)}</textarea>`,
    onSubmit: canWrite() ? async (f, close) => { await S.put("/workspace/file?path=" + encodeURIComponent(path), { content: f.elements.c.value }); close(); toast("File saved"); } : undefined,
  });
}
