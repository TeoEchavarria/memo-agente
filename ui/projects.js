/* Projects: the GitHub repos agents can work on. A task points at one with "[id] #size title" in the CLAUDE list. */
"use strict";

async function pageProjects() {
  crumbs.innerHTML = "Agent / Projects";
  view.innerHTML = `<h1>Projects</h1><p class="sub">Each project is a GitHub repository the agent can change. In Google Tasks, write <code>[project-id] #s Change the footer</code> to point a task at one and pick how much process it gets (xs, s, m or l).</p>
    <div class="toolbar">${canWrite() ? `<button class="btn primary" id="add">${ICON.plus} Add project</button>` : ""}</div>
    <p class="muted showing" id="showing" hidden></p>
    <div class="panel"><div class="table-wrap" id="grid">${loading}</div></div>
    <h2 style="margin-top:24px">Recent activity</h2><div id="activity"></div>
    <h2 style="margin-top:24px">Sizes</h2><div class="panel"><div class="table-wrap" id="sizes"></div></div>`;
  let data = { projects: [], sizes: [] };
  const teamsOn = ME.scopes.length > 1;
  const draw = () => {
    const sh = $("#showing");
    sh.hidden = !scoped();
    if (scoped()) sh.innerHTML = `Showing ${data.projects.length} of ${data.total ?? data.projects.length} projects · ${esc(scopeLabel())} · <a href="#" id="see-all">See All teams</a>`;
    const seeAll = $("#see-all");
    if (seeAll) seeAll.onclick = (ev) => { ev.preventDefault(); setScope("all"); };
    $("#grid").innerHTML = data.projects.length ? `<table><thead><tr><th>Id</th>${teamsOn ? "<th>Teams</th>" : ""}<th>Repositories</th><th>Base</th><th>Size</th><th>Min size</th><th class="r">Agents</th><th>Environments</th><th>Token</th></tr></thead><tbody>${data.projects.map((p) =>
      `<tr class="click" data-id="${esc(p.id)}"><td><a href="#/projects/${encodeURIComponent(p.id)}"><b class="mono">${esc(p.id)}</b></a></td>${teamsOn ? `<td>${teamChips(p)}</td>` : ""}<td>${p.repos.map((r, i) => `<span class="chip mono" title="${i === 0 ? "default repository" : "pick it with [" + esc(p.id) + "][" + esc(r.alias) + "]"}">${esc(r.alias)} → ${esc(r.repo)}</span>`).join(" ")}</td><td class="mono">${esc(p.rama_base)}</td>
        <td><span class="chip">${esc(p.talla.toUpperCase())}</span></td><td><span class="chip">${esc(p.talla_minima.toUpperCase())}</span></td><td class="r num">${p.max_agentes}</td>
        <td>${p.ambientes.length ? p.ambientes.map((a) => `<span class="chip">${esc(a)}</span>`).join(" ") : '<span class="muted">None</span>'}</td>
        <td>${p.token ? '<span class="pill ok">Own token</span>' : '<span class="muted">Shared GitHub token</span>'}</td></tr>`).join("")}</tbody></table>`
      : scoped() ? empty(`Nothing in ${esc(scopeLabel())}`, '<a href="#" onclick="setScope(\'all\');return false">See All teams</a>')
      : empty("No projects yet", canWrite() ? "Add a repository so tasks can target it." : "");
    $("#grid").onclick = (ev) => { const tr = ev.target.closest("tr[data-id]"); if (tr && !ev.target.closest("a")) location.hash = "#/projects/" + encodeURIComponent(tr.dataset.id); };
    $("#sizes").innerHTML = `<table><thead><tr><th>Size</th><th>What it does</th><th class="r">Agents</th><th>Assesses first</th><th>Reviewer</th><th class="r">Max USD</th></tr></thead><tbody>${data.sizes.map((s) =>
      `<tr><td><span class="chip">${esc(s.key.toUpperCase())}</span></td><td style="white-space:normal">${esc(s.description)}</td><td class="r num">${s.agents}</td><td>${s.assess ? "Yes" : "No"}</td><td>${s.reviewer ? "Yes" : "No"}</td><td class="r num">$${Number(s.max_usd).toFixed(2)}</td></tr>`).join("")}</tbody></table>`;
  };
  const reload = async () => { data = await S.get(withScope("/projects")); draw(); };   // after a save, re-read with the scope
  try { await reload(); } catch (e) { $("#grid").innerHTML = errorBox(e, "the workspace service"); }
  const add = $("#add");
  if (add) add.onclick = () => projectDialog(data, null, reload);
  activityPanel($("#activity"), null);
}

const teamChips = (p) => (p.teams && p.teams.length ? p.teams.map((t) => `<span class="chip">${esc(t.name)}</span>`).join(" ") : '<span class="muted">Personal</span>');

function projectDialog(data, p, done) {
  const isNew = !p;
  const opt = (cur) => data.sizes.map((s) => `<option value="${s.key}" ${s.key === cur ? "selected" : ""}>${s.key.toUpperCase()} · ${esc(s.description)}</option>`).join("");
  const repoRow = (r, i) => `<fieldset class="repo-row" data-i="${i}"><legend>${i === 0 ? "Default repository" : "Repository"}</legend>
      <label class="field">Repository<input data-f="repo" list="gh-repos" value="${esc(r.repo)}" ${i === 0 ? "required" : ""} placeholder="Pick one of your GitHub repositories or type owner/name" autocomplete="off"></label>
      <label class="field">Alias <span class="hint" style="display:inline">for <code>[${esc(p ? p.id : "project")}][alias]</code></span><input data-f="alias" value="${esc(r.alias || "")}" placeholder="${i === 0 ? "same as the project id" : "backend"}" maxlength="31" pattern="[a-z][a-z0-9_\\-]*" autocomplete="off"></label>
      <label class="field">Base branch<input data-f="rama" value="${esc(r.rama_base || "main")}" autocomplete="off"></label>
      <label class="field">Check commands<textarea data-f="validar" rows="2" spellcheck="false" placeholder="pytest -q&#10;npm test" autocomplete="off">${esc((r.validar || []).join("\n"))}</textarea><span class="hint">One per line, run in this repository's worktree before its pull request is opened.</span></label>
      ${i > 0 && canWrite() ? '<button type="button" class="btn danger" data-del>Remove this repository</button>' : ""}</fieldset>`;
  const repos0 = p ? p.repos : [{ repo: "", alias: "", rama_base: "main", validar: [] }];
  const f = openForm({
    title: isNew ? "Add project" : `Project: ${p.id}`, wide: true, submit: "Save project",
    html: `<fieldset ${canWrite() ? "" : "disabled"}>
      <label class="field">Id<input name="pid" value="${esc(p ? p.id : "")}" ${isNew ? "" : "disabled"} required maxlength="41" pattern="[a-z][a-z0-9_\\-]*" placeholder="memo" autocomplete="off"><span class="hint">Used in the task title: <code>[id] ...</code>. A project can have several repositories; pick one with a second bracket: <code>[id][repo] ...</code></span></label>
      <datalist id="gh-repos"></datalist><span class="hint" id="gh-hint">${isNew ? "Loading your GitHub repositories…" : ""}</span>
      <div id="repo-rows">${repos0.map(repoRow).join("")}</div>
      <button type="button" class="btn" id="add-repo">${ICON.plus} Add another repository</button>
      <label class="field">Default size<select name="talla">${opt(p ? p.talla : "xs")}</select></label>
      <label class="field">Minimum size<select name="minima">${opt(p ? p.talla_minima : "xs")}</select><span class="hint">A task can ask for less, but never below this.</span></label>
      <label class="field">Max parallel agents<input name="agentes" type="number" min="1" max="8" value="${p ? p.max_agentes : 1}"></label>
      <label class="field">Environments<input name="amb" value="${esc(p ? p.ambientes.join(", ") : "")}" placeholder="preview, staging" autocomplete="off"><span class="hint">Where a change can be deployed. Production always needs your approval.</span></label>
      <label class="field"><span><input name="memoria" type="checkbox" ${p && p.memoria ? "checked" : ""}> Project memory (Engram)</span><span class="hint">Agents read it; one memory agent writes it when a request closes.</span></label>
      <label class="field">GitHub token<input name="token" type="password" autocomplete="new-password" spellcheck="false" placeholder="${p && p.token ? "Leave empty to keep the current one" : "Optional: uses the shared GitHub token if empty"}"><span class="hint">Fine-grained, limited to this project's repositories. One token covers all of them.</span></label>
    </fieldset>`,
    onSubmit: canWrite() ? async (form, close) => {
      const pid = p ? p.id : form.elements.pid.value.trim();
      const rows = [...form.querySelectorAll(".repo-row")].map((r) => {
        const g = (k) => r.querySelector(`[data-f="${k}"]`).value.trim();
        return { repo: g("repo"), alias: g("alias"), rama_base: g("rama") || "main", validar: g("validar").split("\n").map((x) => x.trim()).filter(Boolean) };
      }).filter((r) => r.repo);
      const body = { repos: rows, talla: form.elements.talla.value, talla_minima: form.elements.minima.value, max_agentes: Number(form.elements.agentes.value) || 1,
        ambientes: form.elements.amb.value.split(",").map((x) => x.trim()).filter(Boolean), memoria: form.elements.memoria.checked, token: form.elements.token.value.trim() };
      await done(await S.put("/projects/" + encodeURIComponent(pid), body)); close(); toast("Project saved");
    } : null,
    extra: p && canWrite() ? [{ label: "Delete", danger: true, onClick: async (fm, close) => { await done(await S.del("/projects/" + encodeURIComponent(p.id))); close(); toast("Project deleted"); } }] : [],
  });
  const dlg = f.dlg, rowsEl = $("#repo-rows", dlg);
  const wire = () => rowsEl.querySelectorAll("[data-del]").forEach((b) => { b.onclick = () => { b.closest(".repo-row").remove(); }; });
  wire();
  $("#add-repo", dlg).onclick = () => { rowsEl.insertAdjacentHTML("beforeend", repoRow({ repo: "", alias: "", rama_base: "main", validar: [] }, rowsEl.children.length)); wire(); fillFromPicks(dlg); };
  pickRepo(dlg, isNew);
}

/* Fill the repository list from the saved GitHub connection; choosing one also suggests the alias and the base branch of that row. */
let GH_REPOS = [];
function fillFromPicks(dlg) {
  dlg.querySelectorAll(".repo-row").forEach((row) => {
    const repo = row.querySelector('[data-f="repo"]');
    if (repo.dataset.wired) return;
    repo.dataset.wired = "1";
    repo.addEventListener("change", () => {
      const x = GH_REPOS.find((y) => y.full_name === repo.value.trim());
      if (!x) return;
      const alias = row.querySelector('[data-f="alias"]'), rama = row.querySelector('[data-f="rama"]'), hint = $("#gh-hint", dlg);
      const i = [...dlg.querySelectorAll(".repo-row")].indexOf(row);
      const id = dlg.querySelector('[name="pid"]');
      if (i === 0 && id && !id.value) id.value = x.full_name.split("/")[1].toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^[^a-z]+/, "").slice(0, 41);
      if (i > 0 && !alias.value) alias.value = x.full_name.split("/")[1].toLowerCase().replace(new RegExp("^" + ((id && id.value) || "") + "-"), "").replace(/[^a-z0-9_-]+/g, "-").replace(/^[^a-z]+/, "").slice(0, 31);
      if (rama) rama.value = x.default_branch;
      hint.textContent = x.can_push ? `${x.private ? "Private" : "Public"} repository, base branch ${x.default_branch}.` : "The saved token cannot push to this repository: the agent could only read it.";
    });
  });
}

async function pickRepo(dlg, isNew) {
  const hint = $("#gh-hint", dlg), list = $("#gh-repos", dlg);
  try {
    const r = await S.get("/github/repos");
    if (!r.connected) { hint.innerHTML = 'Connect GitHub in <a href="#/connections">Connections</a> to pick from a list, or type owner/name.'; fillFromPicks(dlg); return; }
    if (r.error) { hint.textContent = r.error + " You can still type owner/name."; fillFromPicks(dlg); return; }
    GH_REPOS = r.repos;
  } catch { hint.textContent = "Could not load your repositories. You can still type owner/name."; fillFromPicks(dlg); return; }
  list.innerHTML = GH_REPOS.map((x) => `<option value="${esc(x.full_name)}">${x.private ? "private" : "public"} · ${esc(x.default_branch)}${x.can_push ? "" : " · read-only"}${x.description ? " · " + esc(x.description) : ""}</option>`).join("");
  hint.textContent = `${GH_REPOS.length} repositories from your GitHub connection. Start typing to filter.`;
  fillFromPicks(dlg);
}

/* One project: its details and its conversation threads (git-flow style: one universal thread plus one thread per request). */
const THREAD_LABEL = { mensaje: "", pregunta: "Question", respuesta: "Reply", plan: "Plan", hito: "Step", aviso: "Notice", cierre: "Closed" };

async function pageProject(id) {
  crumbs.innerHTML = `<a href="#/projects">Projects</a> / ${esc(id)}`;
  view.innerHTML = `<h1>${esc(id)}</h1><p class="sub" id="psub"></p><div class="toolbar">${canWrite() ? `<button class="btn" id="edit">Edit project</button>` : ""}</div>
    <div class="detail threads"><div class="panel"><div class="table-wrap" id="threads">${loading}</div></div><div class="panel" id="msgs">${empty("Pick a thread", "")}</div></div>
    <h2 style="margin-top:24px">Recent activity</h2><div id="activity"></div>`;
  activityPanel($("#activity"), id);
  let data;
  try { data = await S.get("/projects"); } catch (e) { $("#threads").innerHTML = errorBox(e, "the workspace service"); return; }
  const p = data.projects.find((x) => x.id === id);
  if (!p) { view.innerHTML = `<h1>${esc(id)}</h1>${empty("Project not found", '<a href="#/projects">Back to projects</a>')}`; return; }
  const teamsOn = ME.scopes.length > 1;
  if (teamsOn) $("#psub").insertAdjacentHTML("beforebegin", `<p class="team-chips">${teamChips(p)}</p>`);
  if (scoped()) {        // the project page is not filtered; it only warns when the project is outside the current scope
    S.get(withScope("/projects")).then((s) => {
      if (!s.projects.some((x) => x.id === id)) $("#psub").insertAdjacentHTML("afterend", `<p class="muted">Not in ${esc(scopeLabel())} · <a href="#" onclick="setScope('all');return false">switch to All teams</a></p>`);
    }).catch(() => {});
  }
  $("#psub").innerHTML = `${p.repos.map((r) => `<span class="chip mono">${esc(r.alias)} → ${esc(r.repo)} (${esc(r.rama_base)})</span>`).join(" ")} · size <span class="chip">${esc(p.talla.toUpperCase())}</span> · up to ${p.max_agentes} agent(s)${p.memoria ? " · memory on" : ""}${p.repos.some((r) => r.validar.length) ? ` · ${p.repos.reduce((n, r) => n + r.validar.length, 0)} check command(s)` : ""}`;
  const edit = $("#edit");
  if (edit) edit.onclick = () => projectDialog(data, p, () => pageProject(id));
  const open = async (hid) => {
    $("#msgs").innerHTML = loading;
    try {
      const m = (await S.get(`/projects/${encodeURIComponent(id)}/threads/${encodeURIComponent(hid)}`)).messages;
      $("#msgs").innerHTML = m.length ? `<ul class="timeline thread">${m.map((x) => `<li class="tl ${x.tipo === "aviso" ? "bad" : ""}"><span class="tl-t">${esc((x.t || "").slice(11, 16))}</span><span class="chip">${esc(x.de)}</span>
        <span class="tl-x">${THREAD_LABEL[x.tipo] ? `<b>${THREAD_LABEL[x.tipo]}:</b> ` : ""}${esc(x.texto)}</span></li>`).join("")}</ul>` : empty("Empty thread", "");
    } catch (e) { $("#msgs").innerHTML = errorBox(e, "the workspace service"); }
  };
  // "Only my threads" (C3): checked by default in My work; the universal thread is always listed
  if (teamsOn && ME.login) $("#threads").closest(".panel").insertAdjacentHTML("afterend", `<label class="mine-only"><input type="checkbox" id="mine-only" ${SCOPE === "mine" ? "checked" : ""}> Only my threads</label>`);
  const mineBox = $("#mine-only");
  const loadThreads = async () => { try {
    const mine = mineBox && mineBox.checked ? "?mine=1" : "";
    const t = (await S.get(`/projects/${encodeURIComponent(id)}/threads${mine}`)).threads.sort((a, b) => (b.universal ? 1 : 0) - (a.universal ? 1 : 0));
    $("#threads").innerHTML = t.length ? `<table><thead><tr><th>Thread</th>${teamsOn ? "<th>Owner</th>" : ""}<th class="r">Messages</th><th>State</th></tr></thead><tbody>${t.map((x) =>
      `<tr class="click" data-id="${esc(x.id)}"><td>${x.universal ? "<b>Universal</b> <span class='muted'>(project history)</span>" : `<span class="mono">${esc(x.id)}</span>`}</td>${teamsOn ? `<td>${x.owner ? esc(x.owner) : '<span class="muted">–</span>'}</td>` : ""}<td class="r num">${x.mensajes}</td><td>${x.universal ? "" : x.cerrado ? '<span class="pill ok">Closed</span>' : '<span class="pill">Open</span>'}</td></tr>`).join("")}</tbody></table>`
      : empty("No threads yet", "Requests of size M and L keep a thread. Closing one adds a single summary to the universal thread.");
    $("#threads").onclick = (ev) => { const tr = ev.target.closest("tr[data-id]"); if (tr) open(tr.dataset.id); };
    if (t.length) open((t.find((x) => x.universal) || t[0]).id);
  } catch (e) { $("#threads").innerHTML = errorBox(e, "the workspace service"); } };
  if (mineBox) mineBox.onchange = loadThreads;
  await loadThreads();
}

/* Recent activity: what the agent reads from the CLAUDE list (through Memo), how many times each task was retried, and the latest runs.
   "Refresh" asks Memo to read Google Tasks right now; the page also re-reads what Memo already has every 15 seconds. */
const TASK_STATE_CLASS = { nueva: "", respondida: "", espera_usuario: "warn", necesita_ok: "warn", aprobada: "ok", rechazada: "bad", hecha: "ok", ya_esta: "ok" };

/* D1 · Responsable column: initials + name, "—" without an owner; full name and origin (assignee, lead, personal) in the tooltip. */
const initials = (s) => String(s || "").split(/[\s._-]+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join("") || "?";
function ownerBadge(x) {
  if (!x || !x.owner) return `<span class="muted" title="${x && x.owner_source ? "No owner · " + esc(x.owner_source) : "No owner"}">—</span>`;
  const name = x.owner_name || x.owner;
  const tip = `${name} (${x.owner})${x.owner_source ? " · " + x.owner_source : ""}`;
  return `<span class="owner" title="${esc(tip)}"><span class="owner-ini">${esc(initials(name))}</span><span class="owner-name">${esc(name)}</span></span>`;
}

function activityPanel(host, projectId) {
  host.innerHTML = `<div class="toolbar"><button class="btn" id="act-refresh">${ICON.refresh || "↻"} Refresh</button><span class="muted" id="act-note"></span></div>
    <div class="panel"><div class="table-wrap" id="act-tasks">${loading}</div></div>
    <h3 style="margin:18px 0 8px">Recent runs</h3><div class="panel"><div class="table-wrap" id="act-runs"></div></div>`;
  const note = $("#act-note", host), btn = $("#act-refresh", host);
  const teamsOn = ME.scopes.length > 1, inScope = !projectId && scoped();   // a project page is not filtered by scope
  // D1 · "Only mine" only exists with equipos.json (a known login and more than one scope)
  if (teamsOn && ME.login) $(".toolbar", host).insertAdjacentHTML("beforeend", `<label class="mine-only"><input type="checkbox" id="act-mine"> Only mine</label>`);
  const mineBox = $("#act-mine", host);
  let last = null;
  if (mineBox) mineBox.onchange = () => last && draw(last);
  const draw = (a) => {
    last = a;
    const mine = (x) => !mineBox || !mineBox.checked || x.owner === ME.login;
    const tasks = a.tasks.filter((t) => (!projectId || t.project === projectId) && mine(t));
    const runs = a.runs.filter((r) => (!projectId || r.projects.includes(projectId)) && mine(r));
    const when = (iso) => (iso ? fmtAgo(Date.parse(iso.endsWith("Z") ? iso : iso + "Z")) : "–");
    const fuentes = a.sources.length ? a.sources.map((x) => `${x.label || x.id}: ${x.error ? x.error : x.synced ? "read just now" : "as last stored"}`).join(" · ") : "No task source is connected (see Connections).";
    note.innerHTML = `${esc(fuentes)}.${inScope ? ` Scope: ${esc(scopeLabel())} (${tasks.length} of ${a.total_tasks ?? tasks.length} tasks).` : ""} Checked ${esc(fmtAgo(Date.parse(a.read_at) || Date.now()))}.${a.last_trigger ? " Last scheduled run: " + esc(when(a.last_trigger)) + "." : ""}${a.sources.length ? "" : ' <a href="#/connections">Connections</a>'}`;
    note.style.color = a.sources.some((x) => x.error) || !a.sources.length ? "var(--bad)" : "";
    $("#act-tasks", host).innerHTML = tasks.length ? `<table><thead><tr><th>Task</th><th>Source</th><th>Project</th><th>Size</th><th>State</th><th class="r">Attempts</th><th class="r">Failed in a row</th><th>Last run</th><th class="owner-col">Owner</th></tr></thead><tbody>${tasks.map((t) =>
      `<tr><td style="white-space:normal;min-width:240px">${esc(t.title)}${t.summary && t.state === "espera_usuario" ? `<div class="muted" style="font-size:12px;margin-top:2px">${esc(t.summary.split("\n")[0].slice(0, 140))}</div>` : ""}<div class="owner-tag">${ownerBadge(t)}</div></td>
       <td><span class="chip">${esc(t.source || "")}</span></td>
       <td>${t.project ? `<a class="chip mono" href="#/projects/${encodeURIComponent(t.project)}">${esc(t.project)}${t.repo && t.repo !== t.project ? "·" + esc(t.repo) : ""}</a>` : t.unknown_project ? `<span class="pill bad" title="${esc(t.unknown_project)}">Unknown</span>` : '<span class="muted">None</span>'}</td>
       <td>${t.size ? `<span class="chip">${esc(t.size.toUpperCase())}</span>` : '<span class="muted">–</span>'}</td>
       <td><span class="pill ${TASK_STATE_CLASS[t.state] || ""}">${esc(t.state_label)}</span></td><td class="r num">${t.attempts}</td>
       <td class="r num">${t.failures ? `<span class="pill ${t.failures >= a.max_failures ? "bad" : "warn"}">${t.failures}/${a.max_failures}</span>` : "0"}</td><td>${when(t.last_run)}</td><td class="owner-col">${ownerBadge(t)}</td></tr>`).join("")}</tbody></table>`
      : inScope ? empty(`Nothing in ${esc(scopeLabel())}`, '<a href="#" onclick="setScope(\'all\');return false">See All teams</a>')
      : empty(projectId ? "No tasks for this project in the CLAUDE list" : "The CLAUDE list is empty", a.sources.length ? "Write a task in a source as <code>[project][repo] #s Do something</code>." : "");
    $("#act-runs", host).innerHTML = runs.length ? `<table><thead><tr><th>Started</th><th>Trigger</th><th>Result</th><th class="r">Cost</th><th>Projects</th><th>Last step</th><th class="owner-col">Owner</th></tr></thead><tbody>${runs.map((r) =>
      `<tr class="click" data-run="${esc(r.id)}"><td>${when(r.start)}</td><td>${esc(r.trigger || "")}</td><td><span class="pill ${r.state === "Succeeded" ? "ok" : r.state === "Failed" ? "bad" : "warn"}">${esc(r.state)}</span></td>
       <td class="r num">${fmtUsd(r.usd)}</td><td>${r.projects.map((x) => `<span class="chip mono">${esc(x)}</span>`).join(" ") || '<span class="muted">–</span>'}</td><td style="white-space:normal">${esc(r.last_event)}<div class="owner-tag">${ownerBadge(r)}</div></td><td class="owner-col">${ownerBadge(r)}</td></tr>`).join("")}</tbody></table>`
      : empty("No runs yet", "");
    $("#act-runs", host).onclick = (ev) => { const tr = ev.target.closest("tr[data-run]"); if (tr) location.hash = "#/runs/memo_agent/" + encodeURIComponent(tr.dataset.run); };
  };
  const load = async (sync) => {
    btn.disabled = true;
    const url = "/projects/activity" + (sync ? "?sync=1" : "");
    try { draw(await S.get(inScope ? withScope(url) : url)); }
    catch (e) { $("#act-tasks", host).innerHTML = errorBox(e, "the workspace service"); }
    finally { btn.disabled = false; }
  };
  btn.onclick = () => load(true);
  load(false);
  schedule(() => load(false));
}
