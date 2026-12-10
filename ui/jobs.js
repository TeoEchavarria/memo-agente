/* Jobs: the list, one job (Runs, Tasks, Settings) and the task graph. Jobs are declarative YAML in the same
   format as Databricks Asset Bundles; this page edits that YAML for you. */
"use strict";

const scheduleText = (s) => (s.source === "memo" ? "Memo schedule" : s.source === "cron" ? `${s.cron} · ${s.timezone}` : "Manual only");
const jobState = (j) => (j.errors.length ? '<span class="pill bad">Invalid</span>' : j.paused ? '<span class="pill warn">Paused</span>' : '<span class="pill ok">Active</span>');
const KIND_ICON = { agent: ICON.agent, run_job: ICON.job, condition: ICON.cond, wheel: ICON.agent, unsupported: ICON.warn };
const KIND_LABEL = { agent: "Agent task", run_job: "Run job", condition: "If / else", wheel: "Google Tasks", unsupported: "Not supported" };

/* ---------- list ---------- */
async function pageJobs() {
  crumbs.innerHTML = "Jobs &amp; Pipelines / Jobs";
  view.innerHTML = `<h1>Jobs</h1><p class="sub">Each job is a declarative workflow of tasks. They use the same YAML format as Databricks Asset Bundles.</p>
    <div class="toolbar">${canWrite() ? `<button class="btn primary" id="create">${ICON.plus} Create job</button>` : ""}
    <button class="btn icon" id="reload" aria-label="Refresh" title="Refresh">${ICON.refresh}</button><span class="muted" id="stamp"></span></div>
    <div class="panel"><div class="table-wrap" id="grid">${loading}</div></div>`;
  const load = async () => {
    try {
      const [{ jobs, broken_files: broken }, state] = await Promise.all([S.get("/jobs"), loadJobState()]);
      const st = state.jobs || {};
      $("#grid").innerHTML = (jobs.length ? `<table><thead><tr><th>Name</th><th>Schedule</th><th>State</th><th>Last run</th><th>Next run</th><th class="r">Tasks</th></tr></thead><tbody>${jobs.map((j) => {
        const s = st[j.key] || {}, last = (s.runs || [])[0];
        const next = !j.paused && s.proximo ? fmtIn(Date.parse(s.proximo)) : "–";
        return `<tr class="click" data-href="#/jobs/${esc(j.key)}"><td><a href="#/jobs/${esc(j.key)}"><b>${esc(j.name)}</b></a><div class="hint mono">${esc(j.key)}</div></td>
          <td>${esc(scheduleText(j.schedule))}</td><td>${jobState(j)}</td>
          <td>${last ? runStatus(last.estado) + ` <span class="muted">${esc(fmtAgo(Date.parse(last.inicio)))}</span>` : '<span class="muted">Never run</span>'}</td>
          <td class="muted">${esc(next)}</td><td class="r num">${j.tasks.length}</td></tr>`;
      }).join("")}</tbody></table>` : empty("No jobs yet", "Create one to start.")) +
        Object.entries(broken || {}).map(([f, m]) => `<div class="errbox"><b>${esc(f)}</b>: ${esc(m)}</div>`).join("");
      $("#grid").onclick = (ev) => { const tr = ev.target.closest("tr[data-href]"); if (tr && !ev.target.closest("a")) location.hash = tr.dataset.href; };
      $("#stamp").textContent = stamp();
    } catch (e) { $("#grid").innerHTML = errorBox(e, "the workspace service"); }
  };
  $("#reload").onclick = load;
  const c = $("#create");
  if (c) c.onclick = createJobDialog;
  await load();
  schedule(load);
}

function createJobDialog() {
  openForm({
    title: "Create job", submit: "Create",
    html: `<label class="field">Name<input name="name" required maxlength="80" placeholder="Weekly digest" autocomplete="off"></label>
      <label class="field">Job key<input name="key" required maxlength="60" pattern="[A-Za-z0-9_\\-]+" placeholder="weekly-digest" autocomplete="off"><span class="hint">Used in file names and in <code>run_job_task</code>. Letters, digits, <code>-</code> and <code>_</code>.</span></label>`,
    onSubmit: async (f, close) => {
      const name = f.elements.name.value.trim(), key = (f.elements.key.value.trim() || slug(name));
      if (!name || !/^[A-Za-z0-9_\-]{1,60}$/.test(key)) throw new Error("Give the job a name and a key with letters, digits, '-' or '_'.");
      await S.put("/jobs/" + encodeURIComponent(key), { name });
      close();
      toast("Job created");
      location.hash = "#/jobs/" + encodeURIComponent(key) + "/tasks";
    },
  });
  const f = $("dialog.modal form");
  f.elements.name.addEventListener("input", () => { if (!f.elements.key.dataset.touched) f.elements.key.value = slug(f.elements.name.value); });
  f.elements.key.addEventListener("input", () => { f.elements.key.dataset.touched = "1"; });
}

/* ---------- one job ---------- */
async function pageJob(key, tab) {
  tab = ["runs", "tasks", "settings"].includes(tab) ? tab : "runs";
  crumbs.innerHTML = `<a href="#/jobs">Jobs</a> / ${esc(key)}`;
  view.innerHTML = loading;
  let job, state;
  const load = async () => {
    [job, state] = await Promise.all([S.get("/jobs/" + encodeURIComponent(key)), loadJobState()]);
  };
  try { await load(); } catch (e) {
    view.innerHTML = e.code === 404 ? empty("Job not found", `<a href="#/jobs">Back to Jobs</a>`) : errorBox(e, "the workspace service");
    return;
  }
  const draw = () => {
    const st = (state.jobs || {})[key] || {};
    const writes = canWrite();
    const hasSchedule = job.schedule.source === "cron";
    view.innerHTML = `<div class="head-row"><div><h1>${esc(job.name)} ${jobState(job)}</h1><p class="sub" style="margin-bottom:6px">${esc(job.description || "No description.")}</p>
        <div class="hint">${esc(scheduleText(job.schedule))}${!job.paused && st.proximo ? ` · next run ${esc(fmtIn(Date.parse(st.proximo)))}` : ""} · <span class="mono">${esc(job.file)}</span></div></div>
      ${writes ? `<div class="actions"><button class="btn primary" id="run" ${job.errors.length ? "disabled" : ""}>Run now</button>
        ${hasSchedule ? `<button class="btn" id="pause">${job.paused ? "Resume" : "Pause"}</button>` : ""}<button class="btn danger" id="delete">Delete</button></div>` : ""}</div>
      ${job.errors.map((m) => `<div class="errbox">${esc(m)}</div>`).join("")}${job.warnings.map((m) => `<div class="warnbox">${esc(m)}</div>`).join("")}
      <div class="tabs" role="tablist" style="margin-top:14px">${[["runs", "Runs"], ["tasks", "Tasks"], ["settings", "Settings"]].map(([t, l]) => `<a href="#/jobs/${esc(key)}/${t}" ${t === tab ? 'aria-current="page"' : ""}>${l}</a>`).join("")}</div>
      <div id="tab"></div>`;
    ({ runs: drawRunsTab, tasks: drawTasksTab, settings: drawSettingsTab })[tab]($("#tab"));
    const run = $("#run");
    if (run) run.onclick = async () => { run.disabled = true; try { await S.post(`/jobs/${encodeURIComponent(key)}/run`); toast("Run requested. The worker starts it within seconds."); } catch (e) { toast(e.message, "bad"); } run.disabled = false; };
    const pause = $("#pause");
    if (pause) pause.onclick = async () => { try { job = { ...job, ...(await S.post(`/jobs/${encodeURIComponent(key)}/${job.paused ? "resume" : "pause"}`)) }; await load(); draw(); toast(job.paused ? "Job paused" : "Job resumed"); } catch (e) { toast(e.message, "bad"); } };
    const del = $("#delete");
    if (del) del.onclick = () => confirmBox("Delete job", `This removes <b>${esc(job.name)}</b> and its YAML file. Its run history stays.`, "Delete", async () => { await S.del("/jobs/" + encodeURIComponent(key)); toast("Job deleted"); location.hash = "#/jobs"; });
  };

  const drawRunsTab = (box) => {
    const runs = (state.jobs?.[key]?.runs) || [];
    box.innerHTML = `<div class="panel">${runs.length ? `<div class="table-wrap"><table><thead><tr><th>Start time</th><th>Run</th><th>Trigger</th><th>Status</th><th class="r">Duration</th><th class="r">Tokens</th><th class="r">Cost</th></tr></thead><tbody>${runs.map((r) =>
      `<tr class="click" data-href="#/runs/${esc(key)}/${esc(r.id)}"><td class="num">${fmtTime(Date.parse(r.inicio))}</td><td><a class="mono" href="#/runs/${esc(key)}/${esc(r.id)}">${esc(r.id)}</a></td><td>${esc(triggerLabel(r.disparador))}</td><td>${runStatus(r.estado)}</td>
       <td class="r num">${fmtDur(runDuration(r))}</td><td class="r num">${fmtInt(r.tokens)}</td><td class="r num">${fmtUsd(r.usd)}</td></tr>`).join("")}</tbody></table></div>`
      : empty("No runs yet", job.errors.length ? "Fix the job's errors, then run it." : canWrite() ? "Choose <b>Run now</b> to start the first one." : "Runs appear here when the job starts.")}</div>`;
    box.onclick = (ev) => { const tr = ev.target.closest("tr[data-href]"); if (tr && !ev.target.closest("a")) location.hash = tr.dataset.href; };
  };

  const drawTasksTab = (box) => {
    box.innerHTML = `<div class="toolbar">${canWrite() ? `<button class="btn" id="add">${ICON.plus} Add task</button>` : ""}<span class="hint">Click a task to ${canWrite() ? "edit it" : "see it"}. Arrows show what must finish first.</span></div>
      <div class="panel graph-wrap">${job.tasks.length ? graphHtml(job, state.jobs?.[key]?.runs?.[0]) : empty("This job has no tasks", "Add the first one.")}</div>`;
    box.onclick = (ev) => { const n = ev.target.closest("[data-task]"); if (n && !ev.target.closest("a")) taskDialog(key, job, n.dataset.task, reload); };
    const add = $("#add");
    if (add) add.onclick = () => taskDialog(key, job, null, reload);
  };

  const drawSettingsTab = (box) => {
    box.innerHTML = `<p class="hint" style="margin:0 0 10px">This is the job's file, in the <a href="https://learn.microsoft.com/azure/databricks/dev-tools/bundles/resources" target="_blank" rel="noopener">Databricks Asset Bundle</a> format. Anything Databricks supports but this worker can't run is kept and marked as not supported.</p>
      <div class="panel"><textarea id="yaml" class="code" spellcheck="false" rows="22" ${canWrite() ? "" : "readonly"} aria-label="Job YAML">${esc(job.yaml)}</textarea>
      ${canWrite() ? `<div class="bar"><span class="form-error" id="yerr" hidden></span><span class="grow"></span><button class="btn" id="revert">Revert</button><button class="btn primary" id="save">Save</button></div>` : ""}</div>`;
    const save = $("#save");
    if (save) {
      $("#revert").onclick = () => { $("#yaml").value = job.yaml; $("#yerr").hidden = true; };
      save.onclick = async () => {
        save.disabled = true; $("#yerr").hidden = true;
        try { await S.put("/jobs/" + encodeURIComponent(key), { yaml: $("#yaml").value }); await reload(); toast("Job saved"); } catch (e) { $("#yerr").textContent = e.message; $("#yerr").hidden = false; }
        save.disabled = false;
      };
    }
  };

  const reload = async () => { await load(); draw(); };
  draw();
  schedule(async () => { if (tab === "settings") return; try { await load(); draw(); } catch { /* sigue con lo ultimo */ } });
}

/* ---------- task graph ---------- */
const NW = 210, NH = 64, GX = 64, GY = 18, PAD = 14;
function graphHtml(job, lastRun) {
  const cols = {};
  job.tasks.forEach((t) => (cols[t.level] = cols[t.level] || []).push(t));
  const pos = {};
  Object.entries(cols).forEach(([lv, ts]) => ts.forEach((t, i) => { pos[t.key] = { x: PAD + lv * (NW + GX), y: PAD + i * (NH + GY) }; }));
  const W = PAD * 2 + (Math.max(...Object.keys(cols).map(Number)) + 1) * (NW + GX) - GX;
  const H = PAD * 2 + Math.max(...Object.values(cols).map((c) => c.length)) * (NH + GY) - GY;
  const lastState = Object.fromEntries(((lastRun && lastRun.tareas) || []).map((t) => [t.key, t.estado]));
  let edges = "";
  job.tasks.forEach((t) => t.depends_on.forEach((d) => {
    const a = pos[d.task_key], b = pos[t.key];
    if (!a || !b) return;
    const x1 = a.x + NW, y1 = a.y + NH / 2, x2 = b.x, y2 = b.y + NH / 2, mx = (x1 + x2) / 2;
    edges += `<path d="M${x1} ${y1} C${mx} ${y1} ${mx} ${y2} ${x2 - 6} ${y2}" class="edge"/><path d="M${x2 - 7} ${y2 - 4}l6 4-6 4z" class="arrow"/>`;
    if (d.outcome) edges += `<text x="${mx}" y="${(y1 + y2) / 2 - 4}" text-anchor="middle" class="edge-label">${esc(d.outcome)}</text>`;
  }));
  const nodes = job.tasks.map((t) => {
    const p = pos[t.key], ls = lastState[t.key];
    const sub = t.kind === "run_job" ? `Runs <a href="#/jobs/${esc(t.target_job)}">${esc(t.target_job)}</a>` : t.kind === "agent" ? [...t.skills.map((s) => "skill: " + s), ...t.mcp_servers.map((m) => "mcp: " + m)].join(" · ") || "Claude task" : esc(KIND_LABEL[t.kind]);
    return `<button type="button" class="node-task ${t.kind === "unsupported" ? "unsupported" : ""}" data-task="${esc(t.key)}" style="left:${p.x}px;top:${p.y}px;width:${NW}px;height:${NH}px">
      <span class="ico">${KIND_ICON[t.kind]}</span><span class="txt"><b>${esc(t.key)}</b><small>${t.kind === "agent" ? esc(sub) : sub}</small></span>${ls ? `<i class="dot ${STATUS_KIND[ls] || "idle"}" title="${esc(ls)} in the last run"></i>` : ""}</button>`;
  }).join("");
  return `<div class="graph" style="width:${W}px;height:${H}px"><svg width="${W}" height="${H}" aria-hidden="true">${edges}</svg>${nodes}</div>`;
}

/* ---------- task editor ---------- */
async function taskDialog(jobKey, job, taskKey, done) {
  const t = taskKey ? job.tasks.find((x) => x.key === taskKey) : null;
  let skills = [], servers = [];
  try { [skills, servers] = await Promise.all([S.get("/skills").then((r) => r.skills), S.get("/mcp").then((r) => r.servers)]); } catch { /* el formulario funciona sin la lista */ }
  const kind = t ? t.kind : "agent";
  const others = job.tasks.filter((x) => x.key !== taskKey);
  const otherJobs = await S.get("/jobs").then((r) => r.jobs.filter((j) => j.key !== jobKey)).catch(() => []);
  const check = (name, value, label, on) => `<label class="check"><input type="checkbox" name="${name}" value="${esc(value)}" ${on ? "checked" : ""}> ${label}</label>`;
  const dep = (x) => (t ? t.depends_on.find((d) => d.task_key === x.key) : null);
  const fixed = t && (t.kind === "unsupported");
  const html = `<fieldset ${canWrite() && !fixed ? "" : "disabled"}>
    <label class="field">Task key<input name="key" value="${esc(taskKey || "")}" ${t ? "disabled" : ""} required maxlength="100" pattern="[A-Za-z0-9_\\-.]+" placeholder="collect" autocomplete="off"></label>
    <label class="field">Type<select name="kind" ${t ? "disabled" : ""}>${[["agent", "Agent task: Claude runs a prompt"], ["run_job", "Run job: start another job"], ["condition", "If / else: compare two values"], ...(t && t.kind === "wheel" ? [["wheel", "Google Tasks pipeline"]] : []), ...(t && t.kind === "unsupported" ? [["unsupported", t.type + " (not supported)"]] : [])].map(([v, l]) => `<option value="${v}" ${kind === v ? "selected" : ""}>${esc(l)}</option>`).join("")}</select></label>
    <label class="field">Description<input name="description" value="${esc(t ? t.description : "")}" maxlength="200" autocomplete="off"></label>
    <div data-for="agent">
      <label class="field">Prompt<textarea name="prompt" rows="7" class="code" placeholder="What should Claude do? Use {{tasks.other.values.output}} to use another task's result."></textarea></label>
      <div class="field">Skills<div class="checks">${skills.length ? skills.map((s) => check("skills", s.name, esc(s.name), t && t.skills.includes(s.name))).join("") : '<span class="hint">None yet. Create one in <a href="#/skills">Skills</a>.</span>'}</div></div>
      <div class="field">MCP servers<div class="checks">${servers.length ? servers.map((s) => check("mcp", s.name, esc(s.name), t && t.mcp_servers.includes(s.name))).join("") : '<span class="hint">None yet. Add one in <a href="#/mcp">MCP servers</a>.</span>'}</div></div>
      <div class="two"><label class="field">Cost limit (USD)<input name="max_usd" type="number" min="0.01" step="0.01" value="${esc(t && t.max_usd ? t.max_usd : "0.50")}"></label>
      <label class="field">Timeout (seconds)<input name="timeout" type="number" min="0" step="30" value="${t && t.timeout_seconds ? t.timeout_seconds : 600}"></label></div>
    </div>
    <div data-for="run_job"><label class="field">Job to run<select name="target">${otherJobs.map((j) => `<option value="${esc(j.key)}" ${t && t.target_job === j.key ? "selected" : ""}>${esc(j.name)}</option>`).join("") || "<option value=''>No other jobs</option>"}</select></label></div>
    <div data-for="condition"><div class="two"><label class="field">Left<input name="left" value="${esc(t && t.condition ? t.condition.left : "")}" autocomplete="off" placeholder="{{tasks.collect.values.output}}"></label>
      <label class="field">Operator<select name="op">${["EQUAL_TO", "NOT_EQUAL", "GREATER_THAN", "GREATER_THAN_OR_EQUAL", "LESS_THAN", "LESS_THAN_OR_EQUAL"].map((o) => `<option>${o}</option>`).join("")}</select></label></div>
      <label class="field">Right<input name="right" value="${esc(t && t.condition ? t.condition.right : "")}" autocomplete="off"></label>
      <p class="hint">Tasks that depend on this one can run only when the result is true or false.</p></div>
    <div class="field">Runs after${others.length ? "" : '<span class="hint"> — no other tasks yet</span>'}<div class="deps">${others.map((x) => `<div class="dep"><label class="check"><input type="checkbox" name="dep" value="${esc(x.key)}" ${dep(x) ? "checked" : ""}> ${esc(x.key)}</label>${x.kind === "condition" ? `<select name="out-${esc(x.key)}" aria-label="Outcome of ${esc(x.key)}"><option value="">any result</option><option value="true" ${dep(x)?.outcome === "true" ? "selected" : ""}>when true</option><option value="false" ${dep(x)?.outcome === "false" ? "selected" : ""}>when false</option></select>` : ""}</div>`).join("")}</div></div>
    <div class="two"><label class="field">Run if<select name="run_if">${[["ALL_SUCCESS", "All dependencies succeeded"], ["ALL_DONE", "All dependencies finished"], ["AT_LEAST_ONE_SUCCESS", "At least one succeeded"], ["NONE_FAILED", "None failed"], ["AT_LEAST_ONE_FAILED", "At least one failed"], ["ALL_FAILED", "All failed"]].map(([v, l]) => `<option value="${v}" ${(t ? t.run_if : "ALL_SUCCESS") === v ? "selected" : ""}>${l}</option>`).join("")}</select></label>
    <label class="field">Retries<input name="retries" type="number" min="0" max="5" value="${t ? t.max_retries : 0}"></label></div></fieldset>`;
  const dlg = openForm({
    title: t ? `Task: ${taskKey}` : "Add task", wide: true, submit: t ? "Save task" : "Add task",
    html: fixed ? html + `<p class="hint">${esc(t.type)} can't run in memo-agente. It is kept in the YAML; edit or delete it in Settings.</p>` : html,
    onSubmit: canWrite() && !fixed ? async (f, close) => {
      const key = t ? taskKey : f.elements.key.value.trim();
      if (!/^[A-Za-z0-9_\-.]{1,100}$/.test(key)) throw new Error("The task key may only use letters, digits, '-', '_' and '.'.");
      if (!t && job.tasks.some((x) => x.key === key)) throw new Error("This job already has a task with that key.");
      const k = t ? t.kind : f.elements.kind.value;
      const deps = [...f.querySelectorAll("input[name=dep]:checked")].map((c) => {
        const o = f.querySelector(`[name="out-${CSS.escape(c.value)}"]`);
        return o && o.value ? { task_key: c.value, outcome: o.value } : { task_key: c.value };
      });
      const patch = {
        description: f.elements.description.value.trim() || null, depends_on: deps.length ? deps : null,
        run_if: deps.length && f.elements.run_if.value !== "ALL_SUCCESS" ? f.elements.run_if.value : null,
        max_retries: Number(f.elements.retries.value) > 0 ? Number(f.elements.retries.value) : null,
      };
      let prompt;
      if (k === "agent") {
        const pick = (n) => [...f.querySelectorAll(`input[name=${n}]:checked`)].map((c) => c.value).join(",");
        patch.notebook_task = { notebook_path: t ? t.notebook_path : `./prompts/${jobKey}/${key}.md`, base_parameters: { skills: pick("skills") || null, mcp_servers: pick("mcp") || null, max_usd: String(Number(f.elements.max_usd.value) || 0.5) } };
        patch.timeout_seconds = Number(f.elements.timeout.value) > 0 ? Number(f.elements.timeout.value) : null;
        prompt = f.elements.prompt.value;
        if (!prompt.trim()) throw new Error("Write the prompt Claude should run.");
      } else if (k === "run_job") {
        const target = f.elements.target.value;
        if (!target) throw new Error("Pick the job to run.");
        patch.run_job_task = { job_id: "${resources.jobs." + target + ".id}" };
      } else if (k === "condition") {
        patch.condition_task = { op: f.elements.op.value, left: f.elements.left.value, right: f.elements.right.value };
      }
      await S.put(`/jobs/${encodeURIComponent(jobKey)}/tasks/${encodeURIComponent(key)}`, { task: patch, prompt });
      close(); toast("Task saved"); await done();
    } : undefined,
    extra: t && canWrite() ? [{ label: "Delete task", danger: true, onClick: async (f, close) => { await S.del(`/jobs/${encodeURIComponent(jobKey)}/tasks/${encodeURIComponent(taskKey)}`); close(); toast("Task deleted"); await done(); } }] : [],
  });
  const f = $("form", dlg.dlg);
  const sync = () => { const k = f.elements.kind.value; dlg.dlg.querySelectorAll("[data-for]").forEach((d) => { d.hidden = d.dataset.for !== k; }); };
  f.elements.kind.addEventListener("change", sync);
  sync();
  if (t && t.kind === "condition" && t.condition) f.elements.op.value = String(t.condition.op || "EQUAL_TO").toUpperCase();
  if (t && t.kind === "agent") {                                  // the prompt lives in its own file
    try { f.elements.prompt.value = (await S.get("/jobs/" + encodeURIComponent(jobKey))).prompts[taskKey] || ""; } catch { /* vacio */ }
  }
}
