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
  const branchRow = (b) => `<div class="brow"><input data-b="name" value="${esc(b.rama)}" placeholder="branch name" maxlength="100" autocomplete="off"><label class="small"><input type="checkbox" data-b="auto" ${b.auto_merge ? "checked" : ""}> auto-merge</label><button type="button" class="btn small" data-brdel title="Remove this branch" aria-label="Remove this branch">×</button></div>`;
  const repoRow = (r, i) => `<fieldset class="repo-row" data-i="${i}"><legend>${i === 0 ? "Default repository" : "Repository"}</legend>
      <label class="field">Repository<input data-f="repo" list="gh-repos" value="${esc(r.repo)}" ${i === 0 ? "required" : ""} placeholder="Pick one of your GitHub repositories or type owner/name" autocomplete="off"></label>
      <label class="field">Alias <span class="hint" style="display:inline">for <code>[${esc(p ? p.id : "project")}][alias]</code></span><input data-f="alias" value="${esc(r.alias || "")}" placeholder="${i === 0 ? "same as the project id" : "backend"}" maxlength="31" pattern="[a-z][a-z0-9_\\-]*" autocomplete="off"></label>
      <div class="field flow-edit"><span>Branch flow</span><span class="hint">In order, as many as you need. The agent's work lands in the first one and each branch is promoted to the next. Tick <em>auto-merge</em> on the branches that may receive changes without asking you.</span>
        <div class="brows" data-f="ramas">${(r.ramas && r.ramas.length ? r.ramas : [{ rama: r.rama_base || "main", auto_merge: false }]).map(branchRow).join("")}</div>
        <button type="button" class="btn small" data-bradd>${ICON.plus} Add branch</button></div>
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
        const ramas = [...r.querySelectorAll(".brow")].map((b) => ({ rama: b.querySelector('[data-b="name"]').value.trim(), auto_merge: b.querySelector('[data-b="auto"]').checked })).filter((b) => b.rama);
        return { repo: g("repo"), alias: g("alias"), ramas: ramas.length ? ramas : [{ rama: "main", auto_merge: false }], validar: g("validar").split("\n").map((x) => x.trim()).filter(Boolean) };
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
  dlg.addEventListener("click", (ev) => {
    const add = ev.target.closest("[data-bradd]"), del = ev.target.closest("[data-brdel]");
    if (add) { const box = add.closest(".flow-edit").querySelector(".brows"); if (box.children.length < 6) { box.insertAdjacentHTML("beforeend", branchRow({ rama: "", auto_merge: false })); box.lastElementChild.querySelector("input").focus(); } }
    if (del) { const box = del.closest(".brows"); if (box.children.length > 1) del.closest(".brow").remove(); }
  });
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

/* One project, master-detail: active tickets on the left (scope), their PRs and conversation on the right (execution).
   Every message is a one-line headline with the full text under it; technical details sit in small tabs, closed by default. */
const REQ_STATE = {
  validate: { label: "Ready to validate", kind: "warn" }, merge: { label: "Ready to merge", kind: "warn" }, answer: { label: "Needs your answer", kind: "warn" }, approve: { label: "Needs your approval", kind: "warn" },
  working: { label: "Working", kind: "run" }, idle: { label: "Not started", kind: "" }, done: { label: "Done", kind: "ok" }, failed: { label: "Failed", kind: "bad" },
};
const WHO = { usuario: "You", agente: "Agent", valorador: "Agent", entrega: "Delivery", sistema: "System", planificador: "Planner", validador: "Checks" };
const INTERNAL = new Set(["entrega", "sistema", "planificador", "validador"]);          // lo que escribe el sistema para el agente: va aparte
const whoOf = (de) => WHO[de] || (String(de).startsWith("agente") ? "Agent" : de);
const estChip = (st) => `<span class="est ${REQ_STATE[st].kind}">${esc(REQ_STATE[st].label)}</span>`;
/* El estado que se muestra es el PROPIO de la fuente (Backlog, In review… en GitHub Projects; los de Azure DevOps…); lo que te necesita a ti se destaca con nuestra etiqueta. */
const stLabel = (r) => (r.closed ? "Closed" : r.native || REQ_STATE[r.state].label);
/* Una solicitud que el agente debe trabajar pero no avanza (tope de tokens, o ya tiene tu respuesta y espera su turno): la etiqueta de la fuente («Needs info»…) engaña. */
const stopTip = (s) => s.kind === "plan"
  ? `Your Claude plan limit was reached.${s.resume_at ? ` It resets around ${new Date(parseFecha(s.resume_at)).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}.` : ""} The agent waits and then runs everything in the queue by itself. Nothing extra is charged.`
  : s.kind === "budget"
  ? `${s.reason.charAt(0).toUpperCase() + s.reason.slice(1)}: ${Number(s.used).toLocaleString("en-US")} of ${Number(s.cap).toLocaleString("en-US")} tokens.${s.resume_at ? ` It resumes by itself around ${new Date(parseFecha(s.resume_at)).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}, or raise the limit.` : " Raise the limit to continue."}`
  : s.reason;
/* Va despues de otro ticket (`Depends on #12`): gira si solo falta que el otro termine; ambar si alguien tiene que hacer algo. */
const waitChip = (r) => (r.stopped.problem ? `<span class="est warn" title="${esc(r.stopped.reason)}">${esc(r.stopped.label)}</span>` : `<span class="est run" title="${esc(r.stopped.reason)}"><span class="spin" aria-hidden="true"></span> ${esc(r.stopped.label)}</span>`);
/* Done NO es el final: el agente termino, pero solo esta completo cuando el issue esta CERRADO. */
const doneChip = (r) => (r.closed ? '<span class="est ok solid" title="Closed on GitHub: accepted">Closed</span>'
  : '<span class="est half" title="The agent finished. It is complete only when you close the ticket.">Done · awaiting close</span>');
const stChip = (r) => (!r.epic && r.state === "done" && !r.stopped ? doneChip(r) : prGate(r) && prGate(r).kind === "wait" ? `<span class="est run" title="${esc(prGate(r).tip)}"><span class="spin" aria-hidden="true"></span> ${esc(prGate(r).chip || "Checks running")}</span>${r.native ? ` <span class="muted small">${esc(r.native)}</span>` : ""}` : r.stopped && r.stopped.kind === "waiting" ? waitChip(r) : r.stopped ? `<span class="est warn" title="${esc(stopTip(r.stopped))}">${esc(r.stopped.label)}</span>${r.native ? ` <span class="muted small" title="The status on the board, not updated until the agent works it">${esc(r.native)}</span>` : ""}`
  : r.native && !needsYou(r) ? `<span class="est ${REQ_STATE[r.state].kind}">${esc(r.native)}</span>` : estChip(r.state) + (r.native ? ` <span class="muted small">${esc(r.native)}</span>` : "")) + (r.state === "idle" && r.after && r.after.length ? ` <span class="muted small">after ${esc(r.after.join(", "))}</span>` : "");
const prChips = (prs) => (prs || []).map((p) => `<a class="chip mono" href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">${p.number ? "PR #" + p.number : "PR"}${p.base ? " → " + esc(p.base) : ""}${prLive(p)} ${ICON.ext}</a>`).join(" ");
const extLink = (url, label) => (url ? `<a class="ext" href="${esc(url)}" target="_blank" rel="noopener noreferrer" title="${esc(label)}" aria-label="${esc(label)}">${ICON.ext}</a>` : "");
const needsYou = (r) => ["validate", "merge", "answer", "approve"].includes(r.state);
const prLive = (p) => ({ merged: " · merged", draft: " · draft", closed: " · closed" }[p.state] || "");
const openPrs = (r) => (r.prs || []).filter((p) => p.state !== "merged" && p.state !== "closed");
/* Por que NO se puede mergear todavia (o null): las comprobaciones del PR corren, fallaron o hay conflictos. Se ve de inmediato en el boton. */
const prGate = (r) => {
  const cs = openPrs(r).map((q) => ({ q, c: q.checks })).filter((x) => x.c);
  const run = cs.find((x) => x.c.state === "pending");
  if (run) return { kind: "wait", text: `Waiting for checks · ${run.c.total - run.c.pending}/${run.c.total}`, tip: "The pull request's checks are still running. You can merge when they finish; this updates by itself." };
  if (cs.some((x) => x.c.conflicts)) return r.resolving_conflict
    ? { kind: "wait", chip: "Resolving conflicts", text: "Resolving merge conflicts…", tip: "The agent is merging the base branch into this pull request's branch and resolving the conflicts there. This updates by itself." }
    : { kind: "bad", text: "Merge conflicts", tip: "GitHub reports conflicts in this pull request. The agent picks it up on its next sync and resolves them on the same branch (no action needed); you can also resolve them in GitHub." };
  if (cs.some((x) => x.c.state === "failure")) return { kind: "bad", text: "Checks failed", tip: "At least one check failed on this pull request. Open it to see which." };
  return null;
};

function msgHtml(m) {
  return `<details class="msg"><summary><span class="who">${esc(whoOf(m.de))}</span><span class="t">${esc(m.resumen)}</span><span class="when">${esc(fmtAgo(parseFecha(m.t)))}</span></summary>
    <div class="md">${md(m.texto)}</div></details>`;
}

function bubbleHtml(m, key, open) {
  const me = m.de === "usuario";
  return `<details class="bub ${me ? "me" : "ag"}${m.pendiente ? " pend" : ""}" data-mk="${esc(key)}" ${open || m.pendiente ? "open" : ""}><summary><span class="who">${esc(me ? "You" : whoOf(m.de))}</span><span class="t">${esc(m.resumen)}</span><span class="when">${esc(fmtAgo(parseFecha(m.t)))}</span></summary>
    <div class="md">${md(m.texto)}</div></details>`;
}

/* The technical detail of a request, one panel per tab (only the tabs that have content). */
function techPanels(f, internal) {
  const li = (xs) => `<ul>${xs.map((x) => `<li>${mdInline(x)}</li>`).join("")}</ul>`;
  const out = [], ch = [];
  if ((f.cambios || []).length) ch.push(li(f.cambios));
  if (f.verificar) ch.push(`<p><strong>How to check:</strong> ${mdInline(f.verificar)}</p>`);
  if ((f.checks || []).length) ch.push(`<div class="checks">${f.checks.map((c) => `<span class="chk ${c.ok ? "ok" : "bad"}" title="${esc(c.detalle || "")}">${c.ok ? ICON.check : "✗"} ${esc(c.nombre)}</span>`).join("")}</div>`);
  if (ch.length) out.push({ k: "changes", label: "What changed", html: ch.join("") });
  if ((f.supuestos || []).length) out.push({ k: "assumptions", label: "Assumptions", html: li(f.supuestos) });
  if ((f.archivos || []).length) out.push({ k: "files", label: `Files (${f.archivos.length})`, html: `<ul class="files mono">${f.archivos.map((a) => `<li>${esc(a)}</li>`).join("")}</ul>` });
  if (internal.length) out.push({ k: "notes", label: "Agent notes", html: `<div class="msgs">${internal.map(msgHtml).join("")}</div>` });
  return out;
}

let PROJECT_SEQ = 0;                                                       // cada vez que se abre la pagina del proyecto; las anteriores dejan de tocar el DOM
async function pageProject(id, query) {
  const teamsOn = ME.scopes.length > 1;                                  // hay equipos (equipos.json): se muestran chips de equipo, dueño y «Only my threads»
  const me = ++PROJECT_SEQ, gone = () => me !== PROJECT_SEQ || !document.getElementById("p-threads");   // navegaste a otra pantalla (o se abrio otra vez): nada de lo que siga debe escribir
  crumbs.innerHTML = `<a href="#/projects">Projects</a> / ${esc(id)}`;
  view.innerHTML = `<div class="pp-head"><h1>${esc(id)}</h1><span class="pp-meta" id="psub"></span><span class="muted small" id="note"></span><span class="sp"></span>
      <div class="seg" id="seg"><button type="button" data-tab="activity" class="on">Activity</button><button type="button" data-tab="threads">Threads</button><button type="button" data-tab="flows">Flows</button><button type="button" data-tab="memory">Memory</button></div>
      <button class="btn small" id="refresh">${ICON.refresh}<span id="refresh-t">Refresh</span></button>${canWrite() ? `<button class="btn small" id="edit">Edit</button>` : ""}</div>
    <div class="pp-split" id="p-activity"><section class="act-col"><div class="act-bar"><div class="seg" id="actview" role="group" aria-label="Activity view"><button type="button" data-v="tree">Tree</button><button type="button" data-v="timeline">Timeline</button></div><span class="muted small" id="act-hint"></span></div><div class="act-main" id="act-main"></div></section><aside class="act-runs"><div class="side-card"><div class="pp-lh"><strong>Runs</strong></div><div id="act-runs"></div></div>
      <div class="side-card"><div class="pp-lh"><strong>Environments</strong><span class="muted small" id="env-sub"></span></div><div class="env-panel" id="envbar"></div></div>
      <div class="side-card"><div class="pp-lh"><strong>Active tickets</strong><span class="muted small" id="active-sub"></span></div><div id="active-panel">${loading}</div></div></aside></div>
    <div class="pp-cols" id="p-threads" hidden><aside class="pp-left"><div class="pp-lh"><strong id="lcount">Threads</strong><span class="lh-r"><label class="small muted"><input type="checkbox" id="closed"> Show closed</label>${teamsOn && ME.login ? `<label class="small muted mine-only"><input type="checkbox" id="mine-only" ${SCOPE === "mine" ? "checked" : ""}> Only my threads</label>` : ""}${canWrite() ? `<button type="button" class="btn small primary" id="newth-open">${ICON.plus || "+"} New</button>` : ""}</span></div>
      <div class="stf-row"><select id="stfilter" aria-label="Filter by status"><option value="">All statuses</option></select></div>
      <form class="newth" id="newth" hidden><input name="title" placeholder="What should the agent do?" maxlength="140" autocomplete="off" required>
        <textarea name="text" rows="3" maxlength="6000" placeholder="Details (optional, markdown)"></textarea>
        <div class="nrow ngh" hidden><select name="repo" aria-label="Repository"></select><select name="parent" aria-label="Epic"></select>
          <select name="state" aria-label="Initial state"><option value="backlog">Start in Backlog</option><option value="ready">Send to the agent now (Ready)</option></select>
          <input name="after" placeholder="After (optional): #12, #13" aria-label="Tickets that go first" title="It starts when those tickets are done and their pull requests are merged" maxlength="120" autocomplete="off"></div>
        <div class="nrow"><select name="size" aria-label="Size"><option value="">Size: project default</option><option value="xs">XS: direct</option><option value="s">S: simple</option><option value="m">M: standard</option><option value="l">L: large</option></select>
          <span class="sp"></span><button type="button" class="btn small" id="newth-cancel">Cancel</button><button type="submit" class="btn small primary">Create thread</button></div></form>
      <div class="pp-list" id="left">${loading}</div></aside>
      <section class="pp-right" id="right"></section></div>
    <div class="pp-pane" id="p-flows" hidden></div><div class="pp-pane" id="p-memory" hidden></div>`;
  const enc = encodeURIComponent, base = `/projects/${enc(id)}`;
  let data;
  try { data = await S.get("/projects"); } catch (e) { if (!gone()) $("#left").innerHTML = errorBox(e, "the workspace service"); return; }
  if (gone()) return;
  let p = data.projects.find((x) => x.id === id);
  if (!p) { view.innerHTML = `<h1>${esc(id)}</h1>${empty("Project not found", '<a href="#/projects">Back to projects</a>')}`; return; }
  if (teamsOn) $("#psub").insertAdjacentHTML("beforebegin", `<p class="team-chips">${teamChips(p)}</p>`);
  if (scoped()) {        // the project page is not filtered; it only warns when the project is outside the current scope
    S.get(withScope("/projects")).then((s) => {
      if (!s.projects.some((x) => x.id === id)) $("#psub").insertAdjacentHTML("afterend", `<p class="muted">Not in ${esc(scopeLabel())} · <a href="#" onclick="setScope('all');return false">switch to All teams</a></p>`);
    }).catch(() => {});
  }
  $("#psub").innerHTML = `${p.repos.map((r) => `<span class="chip mono" title="${esc(r.repo)}">${esc(r.alias)}</span>`).join(" ")} <span class="muted small">size ${esc(p.talla.toUpperCase())} · ${p.max_agentes} agent(s)</span>`;
  if ($("#edit")) $("#edit").onclick = () => projectDialog(data, p, () => pageProject(id));

  let REQS = [], SEL = null, SHOW_CLOSED = false, CURTAB = "activity", ENVS = [], STATUS = "", SRC_STATES = [], SRCS = [], FAST = null, PROMOTING = "", FLOWRUNS = [], FLOWK = "";
  const OPENEP = new Set();                                                 // epicas desplegadas en la lista
  const BUSY = new Map();                                                   // solicitud -> lo que se esta haciendo ("Merging…"): la tarjeta lo muestra con un spinner
  const bodyOf = (q, patch) => ({ repos: q.repos.map((r) => ({ repo: r.repo, alias: r.alias, ramas: r.ramas, validar: r.validar })), talla: q.talla, talla_minima: q.talla_minima,
    max_agentes: q.max_agentes, ambientes: q.ambientes, memoria: q.memoria, auto_validate: q.auto_validate, ...patch });
  /* Configuracion como codigo: el `.memo-agente.yml` del repo elegido MANDA sobre lo que se edita aqui (docs/ambientes.md). */
  const owned = (campo) => (p.origen || []).includes(campo);
  const cfgBar = () => {
    if (!p.config) return `<div class="cfg-bar off"><div class="cfg-t"><b>Configuration file</b><span class="muted small">Define the flow, validations and pipelines in a YAML inside your repo (<code>.memo-agente.yml</code>). It wins over what you set here.</span></div>${canWrite() ? '<div class="cfg-a"><button type="button" class="btn small primary" data-cfg="source">Set up</button></div>' : ""}</div>`;
    const c = p.config_status || {};
    const st = { ok: ["ok", "Valid"], invalid: ["bad", "Has errors"], missing: ["warn", "File not found"], error: ["bad", "Cannot read"], pending: ["", "Reading…"] }[c.estado || "pending"] || ["", c.estado];
    const file = c.full_repo ? `https://github.com/${c.full_repo}/blob/${encodeURIComponent(c.branch)}/${c.path}` : "";
    return `<div class="cfg-bar"><div class="cfg-t"><span class="est ${st[0]}">${st[1]}</span> ${file ? `<a class="mono small" href="${esc(file)}" target="_blank" rel="noopener noreferrer">${esc(c.repo)}:${esc(c.path)}</a>` : `<span class="mono small">${esc(p.config.repo)}:${esc(p.config.path)}</span>`}
        <span class="muted small">@ ${esc(c.branch || "")}${c.sha ? " · " + esc(c.sha) : ""}${c.leido ? " · synced " + esc(fmtAgo(parseFecha(c.leido))) : ""}</span></div>
      ${(c.errores || []).length ? `<ul class="cfg-err">${c.errores.slice(0, 4).map((e) => `<li>${esc(e)}</li>`).join("")}</ul>${c.estado === "invalid" ? '<div class="muted small">Using the last valid version until this is fixed.</div>' : ""}` : ""}
      ${c.estado === "missing" ? '<div class="muted small">The file does not exist on that branch yet: create it from your current settings.</div>' : ""}
      <div class="cfg-a"><button type="button" class="btn small" data-cfg="refresh">${ICON.refresh || "↻"} Refresh</button>${canWrite() ? '<button type="button" class="btn small" data-cfg="edit">Edit config</button><button type="button" class="btn small" data-cfg="source">Change source</button>' : ""}</div></div>`;
  };
  const pipeChip = (x, e) => {
    const icon = x.state === "running" || x.state === "queued" ? '<span class="spin" aria-hidden="true"></span>' : x.state === "success" ? ICON.check : x.state === "failure" ? "✗" : "•";
    return `<span class="pipe ${esc(x.state)}" title="${esc(x.workflow)} on ${esc(x.branch)}: ${esc(x.state === "none" ? "never ran" : x.state)}${x.required ? " · required to promote" : ""}">${icon} ${x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener noreferrer">${esc(x.workflow)}</a>` : esc(x.workflow)}${x.al === "merge" ? '<span class="muted small"> · on merge</span>' : ""}${canWrite() && x.state !== "running" && x.state !== "queued" ? ` <button type="button" class="linkish" data-pipe="${esc(e.alias)}|${esc(x.workflow)}">run</button>` : ""}</span>`;
  };
  const renderEnv = () => {
    if (gone()) return;
    const multi = ENVS.length > 1;
    const w = canWrite();
    const yamlAv = owned("auto_validate") || owned("flujo");
    const trust = `<label class="env-trust switch mini ${w && !yamlAv ? "" : "off"}" title="${yamlAv ? "Defined in the configuration file: edit the file to change it." : "When the agent delivers a pull request and its checks pass, it counts as validated: you only write prompts. Branches without auto-merge still ask you."}"><input type="checkbox" id="autovalidate" ${p.auto_validate ? "checked" : ""} ${w && !yamlAv ? "" : "disabled"}><span class="knob"></span><span><b>Auto-validate</b> ${yamlAv ? '<span class="env-src">YAML</span>' : '<span class="muted small">PRs whose checks pass count as validated</span>'}</span></label>`;
    $("#env-sub").textContent = ENVS.length ? "branch flow" : "";
    $("#envbar").innerHTML = cfgBar() + trust + (ENVS.map((e) => `<div class="env-repo">${multi ? `<div class="env-repo-t"><span class="chip mono">${esc(e.alias)}</span></div>` : ""}${e.branches.map((b, i) => {
      const prev = e.branches[i - 1], busy = PROMOTING === e.alias + ":" + b.name;
      const label = b.env ? b.env.toUpperCase() : "";
      const gate = b.gate;
      const promote = !i ? "" : busy ? `<span class="req-sent busy"><span class="spin" aria-hidden="true"></span> Promoting…</span>`
        : !w ? "" : gate ? `<button type="button" class="btn small gated ${gate.state === "running" || gate.state === "queued" ? "wait" : "bad"}" disabled aria-disabled="true" title="${esc(gate.reason)}">${gate.state === "running" || gate.state === "queued" ? '<span class="spin" aria-hidden="true"></span>' : ICON.warn} ${gate.state === "running" || gate.state === "queued" ? `Waiting for ${esc(gate.workflow)}` : esc(gate.reason)}</button>`
        : `<button type="button" class="btn small" data-promote="${esc(e.alias)}" data-to="${esc(b.name)}" ${b.ahead === 0 ? "disabled title=\"Nothing to promote\"" : ""}>Promote ${esc(prev.name)} → ${esc(b.name)}</button>`;
      const link = i ? `<div class="env-link"><span class="env-arrow">↓</span>${b.ahead == null ? "" : `<span class="muted small">${b.ahead ? `${b.ahead} ${b.ahead === 1 ? "commit" : "commits"} to promote` : "up to date"}</span>`}${promote}</div>` : "";
      const lockFlow = owned("flujo");
      const rule = b.locked ? `<span class="env-lock" title="Production never merges by itself, whatever the settings say: every promotion needs your authorization.">needs your authorization</span>`
        : `<label class="switch mini ${w && !lockFlow ? "" : "off"}" title="${lockFlow ? "Defined in the configuration file: edit the file to change it." : i ? `Changes promoted into ${esc(b.name)} ${b.auto_merge ? "merge by themselves" : "need your OK"}.` : `The agent's pull requests land here. ${b.auto_merge ? "After you validate a thread, its PR merges by itself." : "You merge each PR yourself."}`}"><input type="checkbox" data-branch="${esc(e.alias)}" data-i="${i}" ${b.auto_merge ? "checked" : ""} ${w && !lockFlow ? "" : "disabled"}><span class="knob"></span><span>auto-merge</span></label>`;
      return `${link}<div class="env-row ${b.auto_merge ? "auto" : ""} ${b.locked ? "prod" : ""}"><div class="env-name">${label ? `<span class="env-tag ${esc(b.env)}">${esc(label)}</span>` : ""}<span class="mono">${esc(b.name)}</span>${owned("flujo") ? '<span class="env-src" title="Defined in the configuration file">YAML</span>' : ""}</div>${rule}
        ${(b.pipelines || []).length ? `<div class="env-pipes">${b.pipelines.map((x) => pipeChip(x, e)).join("")}</div>` : ""}</div>`;
    }).join("")}</div>`).join("") || '<div class="muted small">No branches yet.</div>');
  };
  const reloadProject = async () => { try { p = (await S.get("/projects")).projects.find((x) => x.id === id) || p; } catch { /* se queda con lo que tenia */ } };
  let ENVPOLL = null;
  const loadEnvs = async () => {
    try { ENVS = (await S.get(`${base}/environments`)).environments; } catch { ENVS = []; }
    if (gone()) return;
    renderEnv();
    clearTimeout(ENVPOLL);                                                   // mientras un workflow corre se mira cada 8 s: el boton de promover se habilita solo
    if (ENVS.some((e) => e.branches.some((b) => (b.pipelines || []).some((x) => x.state === "running" || x.state === "queued")))) ENVPOLL = setTimeout(() => { if (!gone()) loadEnvs(); }, 8000);
  };
  /* Editor del archivo: valida mientras escribes y SOLO propone un PR (nunca escribe directo ni se fusiona solo). */
  const cfgEditor = async () => {
    let texto = "";
    try {
      const c = await S.get(`${base}/config?text=1`);
      texto = c.text || "";
      if (!texto) texto = (await S.get(`${base}/config/template`)).text;
    } catch (e) { toast(e.message, "bad"); return; }
    const dlg = openForm({ title: "Edit configuration file", xl: true, submit: "Propose change (opens a PR)", html: `<p class="muted small">This file drives the flow, validations and pipelines. Saving opens a pull request against <code>${esc((p.config_status || {}).branch || "the entry branch")}</code>; you review and merge it. It is never merged automatically.</p>
        <textarea class="cfg-ed mono" id="cfg-text" spellcheck="false" rows="22">${esc(texto)}</textarea><div id="cfg-val" class="cfg-val muted small">Checking…</div>`,
      onSubmit: async (f, close) => {
        const r = await S.post(`${base}/config/propose`, { text: $("#cfg-text", f).value });
        close();
        toast(`Pull request #${r.number} opened. Merge it to apply the change.`);
        if (r.url) window.open(r.url, "_blank", "noopener");
      } });
    const ta = $("#cfg-text", dlg.dlg), out = $("#cfg-val", dlg.dlg), btn = $("button[type=submit]", dlg.dlg);
    let timer = null, seq = 0;
    const validar = async () => {
      const mi = ++seq;
      try {
        const r = await S.post(`${base}/config/validate`, { text: ta.value });
        if (mi !== seq || !out.isConnected) return;
        btn.disabled = !r.ok;
        out.innerHTML = r.ok ? `<span class="est ok">Valid</span> ${esc(Object.entries(r.summary).map(([a, bs]) => `${a}: ${bs.map((x) => x.branch).join(" → ")}`).join(" · "))}${r.warnings.length ? `<ul class="cfg-warn">${r.warnings.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}`
          : `<span class="est bad">Has errors</span><ul class="cfg-err">${r.errors.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
      } catch (e) { out.textContent = e.message; }
    };
    ta.addEventListener("input", () => { clearTimeout(timer); out.textContent = "Checking…"; timer = setTimeout(validar, 450); });
    validar();
  };
  const cfgSource = () => {
    const cur = p.config || { repo: p.repos[0].alias, path: ".memo-agente.yml" };
    openForm({ title: "Configuration file", submit: "Use this file", html: `<p class="muted small">Pick which repository of the project holds <code>.memo-agente.yml</code>. It is read from that repository's entry branch.</p>
        <label class="field">Repository<select name="repo">${p.repos.map((r) => `<option value="${esc(r.alias)}" ${r.alias === cur.repo ? "selected" : ""}>${esc(r.alias)} → ${esc(r.repo)}</option>`).join("")}</select></label>
        <label class="field">File path<input name="path" value="${esc(cur.path)}" placeholder=".memo-agente.yml" autocomplete="off"></label>`,
      extra: p.config ? [{ label: "Stop using a file", danger: true, onClick: async (f, close) => { await S.put(`${base}/config-source`, {}); await reloadProject(); renderEnv(); close(); toast("The configuration file is no longer used."); } }] : [],
      onSubmit: async (f, close) => {
        const r = await S.put(`${base}/config-source`, { repo: f.elements.repo.value, path: f.elements.path.value.trim() || ".memo-agente.yml" });
        await reloadProject(); await loadEnvs(); close();
        toast(r.estado === "missing" ? "No file there yet: create it from your current settings." : "Configuration file set.");
        if (r.estado === "missing" || r.estado === "pending") cfgEditor();
      } });
  };
  let ACTIVE = null;
  const loadActive = async () => {
    try { ACTIVE = await S.get(`${base}/active`); } catch { ACTIVE = null; }
    if (gone()) return;
    const el = $("#active-panel");
    if (!el) return;
    if (!ACTIVE || !(ACTIVE.iterations || []).length) { el.innerHTML = empty("Nothing active", "Epics and tickets in progress show up here."); return; }
    const ini = (o) => String(o || "?").replace(/[^a-z0-9]/gi, "").slice(0, 2).toUpperCase() || "?";
    const owners = (xs) => (xs || []).length ? `<span class="avs">${xs.slice(0, 4).map((o) => `<span class="av" title="${esc(o)}">${esc(ini(o))}</span>`).join("")}${xs.length > 4 ? `<span class="muted small">+${xs.length - 4}</span>` : ""}</span>` : "";
    const item = (x) => {
      const pct = Math.round(100 * (x.progress || 0));
      return `<div class="ac-i" ${x.id ? `data-go="${esc(x.id)}"` : ""} role="button" tabindex="0"><div class="ac-t">${x.kind === "epic" ? "" : '<span class="ac-dot"></span>'}<span>${esc(String(x.title || "").replace(/^\[[^\]]+\]\s*/, ""))}</span></div>
        <div class="ac-m">${x.kind === "epic" ? `<span class="prog"><span class="bar"><span style="width:${pct}%"></span></span><span class="muted small">${x.done}/${x.total} · ${pct}%</span></span>` : `<span class="est">${esc(x.state || "")}</span>`}${owners(x.owners || (x.owner ? [x.owner] : []))}</div>
        ${(x.children || []).length ? `<div class="ac-kids">${x.children.slice(0, 6).map((c) => `<div class="ac-k" data-go="${esc(c.id)}" role="button" tabindex="0"><span class="muted small">${esc(c.state || "")}</span> ${esc(String(c.title || "").replace(/^\[[^\]]+\]\s*/, ""))}</div>`).join("")}</div>` : ""}</div>`;
    };
    { const n = ACTIVE.iterations.reduce((s, g) => s + (g.items || []).length, 0); $("#active-sub").textContent = `${n} ${n === 1 ? "item" : "items"}`; }
    el.innerHTML = ACTIVE.iterations.map((g) => `<div class="ac-g"><div class="ac-gt">${esc(g.iteration)}${g.current ? ' <span class="est ok">current</span>' : ""}</div>${(g.items || []).map(item).join("")}</div>`).join("");
  };
  const DET = {}, DETK = {}, SENT = new Set(), MK = new Map(), TAB = {}, DRAFT = {}, REPLY = new Set();
  const byId = (rid) => REQS.find((x) => x.id === rid);
  const kids = (r) => (r.children || []).map(byId).filter(Boolean);
  const MINE = () => !!(document.getElementById("mine-only") && document.getElementById("mine-only").checked);           // C3: «Only my threads»
  const visible = (r) => (SHOW_CLOSED || r.state !== "done" || !!STATUS) && (!STATUS || stLabel(r) === STATUS) && (!MINE() || r.owner === ME.login);
  const shownTop = (r) => visible(r) || (r.epic && kids(r).some(visible));      // una epica se ve si ella o alguna de sus tareas pasa el filtro
  const roots = () => REQS.filter((r) => !(r.parent && byId(r.parent)) && shownTop(r));
  const attention = (r) => !r.epic && (needsYou(r) || r.state === "working" || r.state === "failed");
  /* Panel derecho: una epica -> ella y sus tareas; una tarea -> solo ella; sin eleccion -> lo que necesita algo o esta en marcha. */
  const shown = () => {
    const s = SEL && byId(SEL);
    if (s && s.epic) return kids(s).filter(visible);
    if (s) return [s];
    return REQS.filter((r) => visible(r) && attention(r));
  };
  const stamp = (r) => `${r.updated}|${r.thread.messages}|${r.state}`;
  const progress = (r) => {
    const total = Math.max(r.children_total || 0, (r.children || []).length);
    const hijos = kids(r);
    const hechas = Math.min(total, Math.max(r.children_done || 0, hijos.filter((k) => k.state === "done").length));
    const cerradas = Math.min(hechas, Math.max(r.children_closed || 0, hijos.filter((k) => k.closed).length));
    const abiertas = hechas - cerradas, pc = (100 * cerradas) / (total || 1), pd = (100 * abiertas) / (total || 1);
    return total ? `<span class="prog" title="${cerradas} closed · ${abiertas} done, awaiting close · ${total} in total"><span class="bar"><span class="seg-c" style="width:${pc.toFixed(1)}%"></span><span class="seg-d" style="width:${pd.toFixed(1)}%"></span></span><span class="muted small">${cerradas}/${total}${abiertas ? ` <span class="prog-d">+${abiertas}</span>` : ""}</span></span>` : "";
  };
  const leftCard = (r, hijo) => `<div class="th ${r.epic ? "epic" : ""} ${hijo ? "kid" : ""} ${r.id === SEL ? "sel" : ""} ${needsYou(r) ? "need" : ""}" role="button" tabindex="0" data-sel="${esc(r.id)}">
    <div class="t">${r.state === "done" && !r.epic ? `<span class="tick ${r.closed ? "" : "half"}" title="${r.closed ? "Closed" : "Done, awaiting close"}">${ICON.check}</span>` : ""}${r.epic ? `<button type="button" class="chev ${OPENEP.has(r.id) ? "open" : ""}" data-toggle="${esc(r.id)}" aria-label="${OPENEP.has(r.id) ? "Collapse" : "Expand"} the epic" aria-expanded="${OPENEP.has(r.id)}">${ICON.caret}</button>` : ""}${esc(r.title)}</div>
    <div class="m">${r.key ? `<span class="chip mono">${esc(r.key)}</span>` : ""}${stChip(r)}${r.epic ? progress(r) + (r.autopilot && r.autopilot.active ? `<span class="chip ap-chip ${r.autopilot.status}" title="Autopilot: ${esc(r.autopilot.reason)}">${r.autopilot.status === "running" ? '<span class="spin" aria-hidden="true"></span> ' : ""}auto</span>` : "") : `<span class="muted small">${r.prs.length ? r.prs.length + (r.prs.length === 1 ? " PR" : " PRs") : "no PR yet"}</span>`}${extLink(r.url, "Open the ticket")}</div></div>`;
  const leftTree = (r) => leftCard(r, false) + (r.epic && OPENEP.has(r.id) ? `<div class="kids">${kids(r).filter((k) => visible(k) || (!STATUS && k.state === "done")).map((k) => leftCard(k, true)).join("") || '<div class="muted small kid-none">No tasks match.</div>'}</div>` : "");
  /* Modo autonomo: el agente recorre las tareas de la epica una tras otra hasta terminar, pararse o llegar al tope de gasto. */
  const autopilotRow = (r) => {
    const a = r.autopilot;
    if (!a) return "";
    const estado = { running: `<span class="spin" aria-hidden="true"></span> ${esc(a.reason)}`, paused: `⏸ ${esc(a.reason)}`, capped: `⏸ ${esc(a.reason)}`, done: `✓ ${esc(a.reason)}`, idle: "Off: the agent only works what is in Ready." }[a.status] || "";
    return `<div class="ap-row"><label class="switch mini ${canWrite() ? "" : "off"}" title="The agent works this epic's tasks one after another without you moving them to Ready, up to the cap. It stops at a question, a failure or a delivery you have not validated."><input type="checkbox" data-autopilot="${esc(r.id)}" ${a.active ? "checked" : ""} ${canWrite() ? "" : "disabled"}><span class="knob"></span><span>Autopilot</span></label>
      <span class="small muted">Spent $${a.spent.toFixed(2)} of $<input class="cap" type="number" min="1" max="100" step="1" value="${a.cap}" data-cap="${esc(r.id)}" aria-label="Spending cap in US dollars" ${canWrite() ? "" : "disabled"}></span>
      <span class="ap-status ${a.status}">${estado}</span></div>`;
  };
  const epicCard = (r) => {
    const cuenta = new Map();
    kids(r).forEach((k) => cuenta.set(stLabel(k), (cuenta.get(stLabel(k)) || 0) + 1));
    return `<article class="up epic-head" data-id="${esc(r.id)}"><div class="uh"><div class="r1">${stChip(r)}<span class="title">${esc(r.title)}</span>${r.key ? `<span class="chip mono">${esc(r.key)}</span>` : ""}${extLink(r.url, "Open the epic")}${tkActions(r)}</div>
      <div class="r2">${progress(r)} <span class="muted small">${[...cuenta].map(([k, n]) => `${esc(k)} ${n}`).join(" · ")}</span></div>${autopilotRow(r)}</div></article>`;
  };

  const spinning = (txt) => `<div class="req-sent busy"><span class="spin" aria-hidden="true"></span> ${esc(txt)}</div>`;
  const withBusy = async (rid, txt, fn) => {
    BUSY.set(rid, txt); draw(true);
    try { return await fn(); } finally { BUSY.delete(rid); draw(true); }
  };
  const actions = (r) => {
    if (BUSY.has(r.id)) return spinning(BUSY.get(r.id));
    if (SENT.has(r.id)) return `<div class="req-sent">${ICON.send} Sent. The agent picks it up in a few seconds.</div>`;
    if (!canWrite()) return "";
    if (!r.epic && r.state === "done") return r.closed
      ? `<div class="acts"><button class="btn small" data-act="reopen">Reopen</button><span class="muted small">Closed on GitHub. Reopen it if it needs more work.</span></div>`
      : `<div class="acts"><button class="btn primary small" data-act="close">${ICON.check} Close ticket</button><span class="muted small">Done is not final: close it when it is what you expected, or describe the changes you still want.</span></div>`;
    if (r.stopped && r.stopped.kind === "budget") {                                   // detenida por el tope de tokens: se sube desde aqui mismo y sigue
      const key = /hourly/.test(r.stopped.reason) ? "tokens_hora" : "tokens_dia", cap = Number(r.stopped.cap) || 0, sug = Math.max(10000, Math.ceil((cap * 1.5) / 10000) * 10000);
      return `<div class="raise"><span class="small muted">${esc(stopTip(r.stopped))}</span><div class="acts"><label class="small">${key === "tokens_hora" ? "Tokens per hour" : "Tokens per day"} <input type="number" class="cap" min="0" step="10000" value="${sug}" data-limit="${key}" aria-label="New token limit"></label>
        <button class="btn primary small" data-act="raise">Raise the limit and continue</button></div></div>`;
    }
    if (r.stopped && r.stopped.kind === "waiting") {                                  // va despues de otro: se dice que falta y se lleva hasta alla
      const antes = r.stopped.label.match(/#\d+/g) || [], ir = REQS.filter((x) => antes.includes(x.key));
      return `<div class="raise"><span class="small muted">${esc(r.stopped.reason)} ${r.stopped.problem ? "It stays here until that is solved, or until you take “Depends on” out of its description." : "It starts by itself after that."}</span><div class="acts">${ir.map((x) => `<button class="btn small" data-go="${esc(x.id)}">Open ${esc(x.key)}</button>`).join("")}</div></div>`;
    }
    const box = (ph, act) => `<div class="reply" ${r.state === "validate" && !REPLY.has(r.id) && !DRAFT[r.id] ? "hidden" : ""}><textarea rows="2" placeholder="${ph}" data-draft="${esc(r.id)}">${esc(DRAFT[r.id] || "")}</textarea><button class="btn primary small" data-act="${act}">${ICON.send} Send</button></div>`;
    if (r.state === "idle") return `<div class="acts"><button class="btn primary small" data-act="start">${ICON.send} Send to agent</button><span class="muted small">Moves it to Ready on the board.</span></div>`;
    const gate = prGate(r);
    const mergeBtn = (primary) => gate ? `<button class="btn small gated ${gate.kind}" disabled aria-disabled="true" title="${esc(gate.tip)}">${gate.kind === "wait" ? '<span class="spin" aria-hidden="true"></span>' : ICON.warn} ${esc(gate.text)}</button>` : openPrs(r).length ? `<button class="btn ${primary ? "primary " : ""}small" data-act="merge">${ICON.check} ${openPrs(r).length === 1 ? "Merge PR" + (openPrs(r)[0].number ? " #" + openPrs(r)[0].number : "") : "Merge " + openPrs(r).length + " PRs"}</button>` : "";
    if (r.state === "merge") return `<div class="acts">${mergeBtn(true)}</div>`;
    if (r.state === "validate") return `<div class="acts">${mergeBtn(true)}<button class="btn small${openPrs(r).length ? "" : " primary"}" data-act="validate">${ICON.check} ${openPrs(r).length ? "Validate only" : "Looks good"}</button><button class="btn small" data-act="changes-open">${ICON.pencil} Request changes</button></div>${box("What should change?", "changes")}`;
    if (r.state === "answer") return box("Your answer", "answer");
    if (r.state === "approve") return `<div class="acts"><button class="btn primary small" data-act="approve">Approve</button><button class="btn small" data-act="reject">Reject</button></div>`;
    return "";
  };

  /* Chat de feedback: en cualquier ticket (Done, Closed, en curso...) se escribe lo que se espera que cambie, con adjuntos; el agente itera en el mismo ticket. */
  const FB = {};                                                                 // ticket -> {text, files:[{name, size, data}]}
  const FB_OK = /\.(png|jpe?g|gif|webp|pdf|txt|md|log|json)$/i, FB_MAX = 5 * 1024 * 1024;
  const fbState = (rid) => (FB[rid] = FB[rid] || { text: "", files: [] });
  const fbFiles = (rid) => {
    const s = fbState(rid);
    return s.files.map((f, i) => `<span class="fb-chip" title="${esc(f.name)} · ${Math.round(f.size / 1024)} KB">${/\.(png|jpe?g|gif|webp)$/i.test(f.name) ? `<img alt="" src="data:${esc(f.type)};base64,${f.data}">` : ICON.ext}<span>${esc(f.name)}</span><button type="button" data-fbrm="${esc(rid)}|${i}" aria-label="Remove ${esc(f.name)}">×</button></span>`).join("");
  };
  const fbWarn = (r, s) => (s.files.length ? `<div class="fb-warn">${ICON.warn} Attachments are committed to the <code>memo-adjuntos</code> branch of the repository: anyone who can see the repo can see them. Do not attach anything private.</div>` : "");
  const composer = (r) => {
    if (!canWrite() || r.epic || !r.url || ["idle", "answer", "approve"].includes(r.state)) return "";
    const s = fbState(r.id);
    return `<form class="fb" data-fb="${esc(r.id)}"><div class="fb-h"><strong>Feedback</strong><span class="muted small">${r.closed ? "This ticket is closed: sending feedback reopens it." : r.state === "done" ? "Not what you expected? Describe the changes: the agent iterates on this same ticket." : "Add what you expect to change; the agent takes it into account."}</span></div>
      <textarea rows="2" placeholder="What do you expect to change? Paste or drop screenshots here." data-fbtext>${esc(s.text)}</textarea>
      <div class="fb-files" data-fbfiles="${esc(r.id)}">${fbFiles(r.id)}</div><div data-fbwarn="${esc(r.id)}">${fbWarn(r, s)}</div>
      <div class="fb-bar"><label class="btn small"><input type="file" hidden multiple accept=".png,.jpg,.jpeg,.gif,.webp,.pdf,.txt,.md,.log,.json" data-fbfile>${ICON.plus || "+"} Attach</label><span class="muted small">up to 5 files · 5 MB each</span><span class="sp"></span><button class="btn primary small" type="submit">${ICON.send} Send feedback</button></div></form>`;
  };
  const fbRefresh = (rid) => {
    const a = view.querySelector(`[data-fbfiles="${rid}"]`), w = view.querySelector(`[data-fbwarn="${rid}"]`), r = byId(rid);
    if (a) a.innerHTML = fbFiles(rid);
    if (w && r) w.innerHTML = fbWarn(r, fbState(rid));
  };
  const fbAdd = async (rid, lista) => {
    const s = fbState(rid);
    for (const f of lista) {
      if (s.files.length >= 5) { toast("At most 5 attachments per message.", "bad"); break; }
      if (!FB_OK.test(f.name)) { toast(`${f.name}: that file type is not allowed.`, "bad"); continue; }
      if (f.size > FB_MAX) { toast(`${f.name} is larger than 5 MB.`, "bad"); continue; }
      const data = await new Promise((ok, no) => { const fr = new FileReader(); fr.onload = () => ok(String(fr.result).split(",")[1] || ""); fr.onerror = no; fr.readAsDataURL(f); });
      s.files.push({ name: f.name, size: f.size, type: f.type || "application/octet-stream", data });
    }
    fbRefresh(rid);
  };
  const fbSend = (rid) => {
    const s = fbState(rid), r = byId(rid);
    if (!s.text.trim() && !s.files.length) { toast("Write what you expect to change, or attach a file.", "bad"); return; }
    const go = async () => {
      const txt = s.text, files = s.files.slice();
      try {
        await withBusy(rid, "Sending your feedback…", async () => {
          await S.post(`${base}/requests/${enc(rid)}/feedback`, { text: txt, attachments: files.map((f) => ({ name: f.name, data: f.data })) });
          delete FB[rid]; SENT.add(rid);
          const det = DET[rid]; if (det && det.messages) det.messages.push({ t: new Date().toISOString(), de: "usuario", tipo: "respuesta", texto: txt || "(attachments)", resumen: "Your feedback · sent", pendiente: true });
          await load(true);
        });
        toast(r && r.closed ? "Feedback sent. The ticket was reopened and the agent will iterate." : "Feedback sent. The agent will iterate on this ticket.");
      } catch (e) { toast(e.message, "bad"); }
    };
    if (s.files.length) confirmBox("Upload attachments", `${s.files.length} file${s.files.length === 1 ? "" : "s"} will be committed to the <code>memo-adjuntos</code> branch of this repository and linked in the ticket. <strong>Anyone who can see the repository can see them.</strong>`, "Upload and send", go);
    else go();
  };
  /* Editar y eliminar un ticket (GitHub Projects). Eliminar es PERMANENTE: se confirma escribiendo su numero. */
  const tkActions = (r) => (canWrite() && r.url && /\/issues\/\d+/.test(r.url) ? `<span class="tk-acts"><button type="button" class="icon-btn" data-tk="edit|${esc(r.id)}" title="Edit the ticket" aria-label="Edit the ticket">${ICON.pencil}</button><button type="button" class="icon-btn danger" data-tk="delete|${esc(r.id)}" title="Delete the ticket forever" aria-label="Delete the ticket">${ICON.trash}</button></span>` : "");
  const editTicket = async (rid) => {
    let cur;
    try { cur = await S.get(`${base}/requests/${enc(rid)}?body=1`); } catch (e) { toast(e.message, "bad"); return; }
    openForm({ title: `Edit ${cur.key || "ticket"}`, wide: true, submit: "Save changes", html: `<label class="field">Title<input name="title" value="${esc(cur.title)}" maxlength="140" autocomplete="off" required></label>
        <label class="field">Description <span class="muted small">(markdown)</span><textarea name="text" rows="10" maxlength="6000" class="mono">${esc(cur.body)}</textarea></label>
        <label class="field">Size<select name="size"><option value="">Project default</option>${["xs", "s", "m", "l"].map((x) => `<option value="${x}" ${cur.size === x ? "selected" : ""}>${x.toUpperCase()}</option>`).join("")}</select></label>
        <p class="muted small">The <code>[project]</code> tag is kept for you. Editing a ticket the agent is working on takes effect on its next read.</p>`,
      onSubmit: async (f, close) => {
        await S.put(`${base}/requests/${enc(rid)}`, { title: f.elements.title.value, text: f.elements.text.value, size: f.elements.size.value });
        close(); toast("Ticket updated."); await load(true); draw(true);
      } });
  };
  const deleteTicket = (rid) => {
    const r = byId(rid);
    if (!r) return;
    const key = r.key || "";
    const dlg = openForm({ title: `Delete ${key || "this ticket"} forever`, submit: "Delete forever", html: `<p>This <strong>permanently deletes the GitHub issue</strong> “${esc(r.title)}” with all its comments. It cannot be undone, and the agent loses its thread.</p>
        ${r.epic ? `<p class="fb-warn">${ICON.warn} This is an epic: its ${r.children_total || (r.children || []).length} tasks stay on the board without a parent.</p>` : ""}
        <label class="field">Type <b class="mono">${esc(key)}</b> to confirm<input name="confirm" autocomplete="off" placeholder="${esc(key)}"></label>`,
      onSubmit: async (f, close) => {
        await S.post(`${base}/requests/${enc(rid)}/delete`, { confirm: f.elements.confirm.value });
        close(); toast(`${key} deleted.`);
        if (SEL === rid) SEL = null;
        await load(true); draw(true);
      } });
    const btn = $("button[type=submit]", dlg.dlg), inp = $('input[name="confirm"]', dlg.dlg);
    btn.disabled = true; btn.classList.add("danger");
    inp.addEventListener("input", () => { btn.disabled = inp.value.trim().replace(/^#/, "") !== key.replace(/^#/, ""); });
  };
  const upCard = (r) => {
    const det = DET[r.id], f = (det && det.ficha) || {}, ms = det ? det.messages : null;
    const vis = (ms || []).filter((m) => !INTERNAL.has(m.de)), internal = (ms || []).filter((m) => INTERNAL.has(m.de));
    const av = (f.avisos || [])[0];
    const conv = !ms ? `<div class="muted small">${loading}</div>` : vis.length ? `<div class="conv">${vis.map((m, i) => { const k = r.id + ":" + i; return bubbleHtml(m, k, MK.has(k) ? MK.get(k) : i === vis.length - 1 && m.texto.length <= 400); }).join("")}</div>` : `<div class="muted small">No messages yet.</div>`;
    const tabs = techPanels(f, internal), cur = TAB[r.id] || "";
    return `<article class="up" data-id="${esc(r.id)}"><div class="uh"><div class="r1">${stChip(r)}<span class="title">${esc(r.title)}</span>${prChips(r.prs)}${extLink(r.url, "Open the ticket")}${tkActions(r)}</div>
      ${r.state === "answer" && r.question ? `<div class="r2 md">${md(r.question)}</div>` : r.summary ? `<div class="r2 muted">${esc(r.summary)}</div>` : ""}
      ${av ? `<div class="aviso">${ICON.warn} <span>${mdInline(av)}${(f.avisos || []).length > 1 ? ` <span class="muted">(+${f.avisos.length - 1} more)</span>` : ""}</span></div>` : ""}${flowLine(r)}${actions(r)}</div>
      <div class="ub">${conv}${tabs.length ? `<div class="tabs" role="tablist">${tabs.map((t) => `<button type="button" role="tab" data-tab="${t.k}" class="${cur === t.k ? "on" : ""}">${esc(t.label)}</button>`).join("")}</div>
        ${tabs.map((t) => `<div class="tp" data-p="${t.k}" ${cur === t.k ? "" : "hidden"}>${t.html}</div>`).join("")}` : ""}</div>${composer(r)}</article>`;
  };

  let CHK = null;
  const watchChecks = () => {                                                  // mientras un PR espera sus comprobaciones se mira cada 8 s: el boton se habilita solo al terminar
    clearTimeout(CHK);
    if (REQS.some((r) => { const g = prGate(r); return g && g.kind === "wait"; })) CHK = setTimeout(async () => { if (gone()) return; await load(false); draw(true); }, 8000);
  };
  const draw = (force) => {
    if (gone()) return;
    watchChecks();
    if (!force && document.activeElement && document.activeElement.matches && document.activeElement.matches(".pp-right textarea")) return;   // no pisar lo que se esta escribiendo
    const L = $("#left"), R = $("#right"), ls = L.scrollTop, rs = R.scrollTop;
    const raices = roots();
    const cuenta = new Map();
    REQS.forEach((r) => cuenta.set(stLabel(r), (cuenta.get(stLabel(r)) || 0) + 1));
    const orden = [...SRC_STATES.filter((x) => cuenta.has(x)), ...[...cuenta.keys()].filter((x) => !SRC_STATES.includes(x))];
    const sf = $("#stfilter");
    if (STATUS && !cuenta.has(STATUS)) STATUS = "";
    sf.innerHTML = `<option value="">All statuses (${REQS.length})</option>` + orden.map((x) => `<option value="${esc(x)}" ${x === STATUS ? "selected" : ""}>${esc(x)} (${cuenta.get(x)})</option>`).join("");
    const eligible = (r) => r && (visible(r) || shownTop(r) || (!STATUS && r.state === "done" && r.parent && byId(r.parent)));       // un ticket Done dentro de su epica se puede abrir (para dar feedback o cerrarlo)
    if (SEL && !eligible(byId(SEL))) SEL = null;        // el hilo elegido ya no esta a la vista: se muestra lo que necesita algo
    SENT.forEach((rid) => { const r = REQS.find((x) => x.id === rid); if (!r || !needsYou(r)) SENT.delete(rid); });
    $("#lcount").textContent = `Threads · ${raices.filter((r) => r.state !== "done").length}`;
    L.innerHTML = raices.length ? raices.map(leftTree).join("") : empty("No active threads", REQS.length ? "Everything is closed." : "Write a task such as <code>[" + esc(id) + "] #s Do something</code> in one of your task sources.");
    const list = shown(), sel = SEL && byId(SEL);
    const cabeza = sel && sel.epic ? epicCard(sel) : "";
    R.innerHTML = cabeza + (list.length ? list.map(upCard).join("") : cabeza ? `<div class="pp-none">${(() => { const hs = sel ? kids(sel) : [], hechas = hs.filter((k) => k.state === "done"), abiertas = hechas.filter((k) => !k.closed).length;
      return hechas.length && hechas.length === hs.length ? `${ICON.check} All ${hs.length} tasks are Done${abiertas ? `, ${abiertas} still awaiting close` : " and closed"}. Open one from the list on the left to close it, send feedback or edit it.` : "No tasks match the filter."; })()}</div>` : `<div class="pp-none">${ICON.check} Nothing needs you right now. Pick an epic or a task on the left.</div>`);
    L.scrollTop = ls; R.scrollTop = rs;
  };

  const ensureDetails = () => Promise.all(shown().filter((x) => !x.epic && DETK[x.id] !== stamp(x)).map(async (x) => {          // solo lo que se muestra
    try { DET[x.id] = await S.get(`${base}/requests/${enc(x.id)}`); DETK[x.id] = stamp(x); } catch { /* se reintenta en la siguiente lectura */ }
  }));
  const load = async (sync) => {
    const btn = $("#refresh");
    if (sync) {                                                            // lectura manual (tarda segundos: lee la fuente): se ve que esta pasando algo
      btn.disabled = true;
      btn.classList.add("busy");
      $("#refresh-t").textContent = "Refreshing…";
      $("#note").textContent = "Reading your task sources…";
      $("#note").style.color = "";
      $(".pp-left").classList.add("reading");
      $("#envbar").classList.add("reading");
    }
    try {
      const r = await S.get(`${base}/requests${sync ? "?sync=1" : ""}`);
      if (gone()) return;
      REQS = r.requests;
      S.get(`${base}/flow`).then((f) => { const k = JSON.stringify(f.runs.map((x) => [x.id, x.state, x.path])); if (gone() || k === FLOWK) return; FLOWK = k; FLOWRUNS = f.runs; if (CURTAB === "threads") draw(false); }).catch(() => {});      // which steps each ticket touched
      SRC_STATES = [...new Set(r.sources.flatMap((s) => s.states || []))];
      SRCS = r.sources;
      const err = r.sources.find((s) => s.error);
      $("#note").textContent = r.sources.length ? (err ? `${err.label}: ${err.error}` : `${r.sources.map((s) => s.label).join(" · ")} · ${sync ? "read just now" : "up to date"}`) : "No task source is connected.";
      $("#note").style.color = err || !r.sources.length ? "var(--bad)" : "";
      await ensureDetails();
      draw(!!sync);
    } catch (e) { if (!gone()) $("#left").innerHTML = errorBox(e, "the workspace service"); }
    finally {
      if (sync && !gone()) {                                                          // la lectura automatica de fondo no apaga la animacion de una manual en curso
        btn.disabled = false;
        btn.classList.remove("busy");
        $("#refresh-t").textContent = "Refresh";
        $(".pp-left").classList.remove("reading");
        $("#envbar").classList.remove("reading");
      }
    }
  };
  const mergeFlow = (rid) => {
    const r = REQS.find((x) => x.id === rid), prs = r ? openPrs(r) : [];
    if (!prs.length) return;
    const entradas = new Set(ENVS.map((e) => e.branches[0].name)), tardias = prs.filter((q) => q.base && !entradas.has(q.base));
    confirmBox("Merge pull request" + (prs.length > 1 ? "s" : ""), `${prs.map((q) => "PR #" + (q.number || "?")).map(esc).join(", ")} will be squash-merged into ${tardias.length ? "<code>" + esc(tardias[0].base) + "</code> <strong>(not the entry branch of your flow)</strong>" : "the base branch"}${prs.some((q) => /^claude\//.test(q.head || "")) ? " and its <code>claude/</code> branch deleted" : ""}.${r.state === "validate" ? " The request is validated too." : ""} This can't be undone from here.`, "Merge", async () => {
      try {
        const out = await withBusy(rid, "Merging…", async () => {
          const o = await S.post(`${base}/requests/${enc(rid)}/merge`, {});
          await load(true);                                              // la tarjeta sigue en "Merging…" hasta que se ve el resultado
          return o;
        });
        toast(`Merged ${out.merged.map((n) => "#" + n).join(", ")}${out.validated ? " and validated" : ""}.` + (out.warning ? " " + out.warning : ""));
      } catch (e) { toast(e.message, "bad"); }
    });
  };
  const promoteFlow = (alias, to) => {
    const e = ENVS.find((x) => x.alias === alias), i = e ? e.branches.findIndex((b) => b.name === to) : -1;
    if (i < 1) return;
    const from = e.branches[i - 1], dest = e.branches[i];
    confirmBox(`Promote ${esc(from.name)} to ${esc(dest.name)}`, `${dest.ahead ? dest.ahead + (dest.ahead === 1 ? " commit" : " commits") : "Everything"} from <code>${esc(from.name)}</code> will be merged into <code>${esc(dest.name)}</code> with a merge commit. <code>${esc(from.name)}</code> is kept. This can't be undone from here.`, "Promote", async () => {
      PROMOTING = alias + ":" + to; renderEnv();
      try {
        const out = await S.post(`${base}/promote`, { repo: alias, to });
        toast(`Promoted ${out.from} to ${out.to} (PR #${out.number}).`);
        await loadEnvs(); await load(true); draw(true);
      } catch (e2) { toast(e2.message, "bad"); }
      finally { PROMOTING = ""; renderEnv(); }
    });
  };
  const send = async (rid, action, text) => {
    const txt = { close: "Closing the ticket…", reopen: "Reopening the ticket…", validate: "Validating…", start: "Sending to the agent…", changes: "Sending your changes…", answer: "Sending your answer…", approve: "Approving…", reject: "Rejecting…" }[action] || "Sending…";
    try {
      await withBusy(rid, txt, async () => {
        await S.post(`${base}/requests/${enc(rid)}/reply`, { action, text });
        SENT.add(rid); delete DRAFT[rid]; REPLY.delete(rid);
        await load(false);
      });
      if (action === "close" || action === "reopen") { await load(true); draw(true); toast(action === "close" ? "Ticket closed on GitHub." : "Ticket reopened."); }
      else toast("Sent. The agent will pick it up in a few seconds.");
    } catch (e) { toast(e.message, "bad"); }
  };

  const EV = { request: ["Request", "run", ICON.send], question: ["Question", "warn", ICON.warn], reply: ["Reply", "run", ICON.send], delivery: ["Delivery", "ok", ICON.ext],
    waiting: ["Waiting", "warn", ICON.check], merged: ["Merged", "ok", ICON.check], merge_failed: ["Merge failed", "bad", ICON.warn], closed: ["Closed", "ok", ICON.check], run: ["Run", "", ICON.refresh] };
  const dayLabel = (iso) => {
    const t = parseFecha(iso), n = new Date(), day = new Date(t);
    const same = (a, b) => a.toDateString() === b.toDateString();
    if (same(day, n)) return "Today";
    if (same(day, new Date(n.getTime() - 864e5))) return "Yesterday";
    return day.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
  };
  const eventHtml = (e) => {
    const k = EV[e.kind] || ["", "", ""], st = e.kind === "run" ? (e.state === "Succeeded" ? "ok" : e.state === "Failed" ? "bad" : "run") : k[1];
    const go = e.ticket ? ` data-go="${esc(e.ticket)}" role="button" tabindex="0"` : e.run ? ` data-run="${esc(e.run)}" role="button" tabindex="0"` : "";
    const vivo = e.kind === "run" && e.state === "Running";
    return `<div class="ev ${st}${vivo ? " live" : ""}"${go}><span class="dot">${vivo ? '<span class="spin" aria-hidden="true"></span>' : k[2]}</span><div class="eb"><div class="et">${esc(e.kind === "run" ? String(e.text).replace(/^[a-z_]+:\s+/, "").slice(0, 110) : e.text)}</div>
      <div class="em muted small">${esc(e.title)}${vivo ? ' · <span class="live-tag">Running now</span>' : e.kind === "run" && e.state ? " · " + esc(e.state) : ""}${e.usd ? " · " + fmtUsd(e.usd) : ""} · ${esc(fmtAgo(parseFecha(e.t)))}${prChips(e.prs) ? " " + prChips(e.prs) : ""}</div></div></div>`;
  };
  /* Vista en arbol de Activity: epica -> ticket -> PR. Con varios tickets en paralelo, cada PR cuelga del ticket que lo abrio. Sale de las solicitudes (REQS) y de lo ultimo
     que paso en cada una (los eventos); no pide nada nuevo. */
  let ACTVIEW = "tree";
  try { ACTVIEW = localStorage.getItem("memo.actview") === "timeline" ? "timeline" : "tree"; } catch { /* sin almacenamiento: arbol */ }
  const PRSTATE = { merged: ["merged", "ok"], draft: ["draft", "run"], open: ["open", "run"], closed: ["closed", "bad"] };
  const treeHtml = (evs) => {
    const ult = new Map();
    evs.forEach((e) => { if (e.ticket && !ult.has(e.ticket)) ult.set(e.ticket, e); });              // el mas reciente de cada ticket (vienen del mas nuevo al mas viejo)
    const enMarcha = (r) => r.state === "working" || r.state === "validate" || r.state === "merge" || r.state === "answer" || r.state === "approve";
    const prRow = (p) => { const s = PRSTATE[p.state] || ["", ""]; return `<div class="tr-pr"><a class="chip mono" href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">${p.number ? "PR #" + p.number : "PR"} ${ICON.ext}</a>${s[0] ? `<span class="est ${s[1]}">${s[0]}</span>` : ""}${p.base ? `<span class="muted small">→ ${esc(p.base)}</span>` : ""}${p.checks && p.state !== "merged" ? (p.checks.state === "pending" ? `<span class="est run"><span class="spin" aria-hidden="true"></span> checks ${p.checks.total - p.checks.pending}/${p.checks.total}</span>` : p.checks.state === "failure" ? '<span class="est bad">checks failed</span>' : p.checks.state === "success" ? '<span class="est ok">checks passed</span>' : "") : ""}${p.head ? `<span class="muted small mono tr-head">${esc(p.head)}</span>` : ""}</div>`; };
    const node = (r) => {
      const ev = ult.get(r.id), done = r.state === "done", vivo = r.state === "working" && !r.stopped && /progress/i.test(r.native || "");
      const prs = (r.prs || []).map(prRow).join("");
      return `<details class="tr-n ${done ? "done" : ""}" ${done ? "" : "open"}><summary><span class="tr-ico ${done && r.closed ? "ok" : done ? "half" : ""}">${done ? ICON.check : vivo ? '<span class="spin" aria-hidden="true"></span>' : "•"}</span>
        <span class="tr-t" data-go="${esc(r.id)}" role="button" tabindex="0">${esc(r.title)}</span>${r.key ? `<span class="chip mono">${esc(r.key)}</span>` : ""}${stChip(r)}
        <span class="muted small tr-when">${esc(fmtAgo(parseFecha((ev && ev.t) || r.updated)))}</span></summary>
        ${ev ? `<div class="tr-ev muted small">${esc(ev.text)}</div>` : ""}${prs ? `<div class="tr-prs">${prs}</div>` : (done ? "" : '<div class="tr-prs"><div class="tr-pr muted small">No pull request yet</div></div>')}</details>`;
    };
    const epicas = REQS.filter((r) => r.epic).map((e) => ({ e, ks: kids(e) }));
    const sueltas = REQS.filter((r) => !r.epic && !(r.parent && byId(r.parent)));
    const actividad = (xs) => xs.some((k) => enMarcha(k) || ult.has(k.id));
    const orden = (a, b) => (actividad(b.ks) - actividad(a.ks)) || (Math.max(0, ...b.ks.map((k) => parseFecha(k.updated) || 0)) - Math.max(0, ...a.ks.map((k) => parseFecha(k.updated) || 0)));
    const blocks = epicas.sort(orden).map(({ e, ks }) => {
      const hechos = Math.min(ks.length, Math.max(e.children_done || 0, ks.filter((k) => k.state === "done").length)), total = Math.max(e.children_total || 0, ks.length);
      const act = ks.filter((k) => !(k.state === "done")).sort((a, b) => (parseFecha(b.updated) || 0) - (parseFecha(a.updated) || 0));
      const ya = ks.filter((k) => k.state === "done").sort((a, b) => (parseFecha(b.updated) || 0) - (parseFecha(a.updated) || 0));
      return `<details class="tr-e" ${actividad(ks) ? "open" : ""}><summary><span class="tr-t" data-go="${esc(e.id)}" role="button" tabindex="0">${esc(e.title)}</span>${e.key ? `<span class="chip mono">${esc(e.key)}</span>` : ""}${stChip(e)}${progress(e)}</summary>
        <div class="tr-kids">${act.map(node).join("")}${ya.length ? `<details class="tr-done"><summary class="muted small">${ya.length} done</summary>${ya.map(node).join("")}</details>` : ""}${ks.length ? "" : '<div class="muted small">No tasks.</div>'}</div></details>`;
    });
    if (sueltas.length) blocks.push(`<details class="tr-e" open><summary><span class="tr-t muted">No epic</span></summary><div class="tr-kids">${sueltas.sort((a, b) => (parseFecha(b.updated) || 0) - (parseFecha(a.updated) || 0)).map(node).join("")}</div></details>`);
    return blocks.length ? `<div class="tree">${blocks.join("")}</div>` : empty("Nothing here yet", "Epics, tickets and their pull requests appear here as a tree.");
  };
  const pane = {
    activity: async () => {
      if (gone()) return;
      const el = $("#act-main");
      const corriendo = pane.runs($("#act-runs"));
      if (!el.dataset.ready) el.innerHTML = loading;
      try {
        const evs = (await S.get(`${base}/events`)).events;
        if (gone()) return;
        view.querySelectorAll("#actview button").forEach((b) => b.classList.toggle("on", b.dataset.v === ACTVIEW));
        $("#act-hint").textContent = ACTVIEW === "tree" ? "Epic → ticket → its pull requests" : "Everything that happened, newest first";
        if (ACTVIEW === "tree") {
          if (!REQS.length) await load(false);
          if (gone()) return;
          const abiertos = new Set([...el.querySelectorAll("details[open]")].map((d) => d.querySelector(".tr-t") && d.querySelector(".tr-t").dataset.go).filter(Boolean));
          el.innerHTML = treeHtml(evs);
          if (el.dataset.ready) el.querySelectorAll("details.tr-n, details.tr-e").forEach((d) => { const k = d.querySelector(".tr-t") && d.querySelector(".tr-t").dataset.go; if (k && el.dataset.prev && !abiertos.has(k) && el.dataset.prev.includes(k)) d.removeAttribute("open"); });
          el.dataset.prev = [...abiertos].join(",");
        } else {
        let last = "";
        el.innerHTML = evs.length ? `<div class="act">${evs.map((e) => { const day = dayLabel(e.t), head = day !== last ? `<div class="act-day">${esc(day)}</div>` : ""; last = day; return head + eventHtml(e); }).join("")}</div>`
          : empty("Nothing has happened yet", "New requests, questions, deliveries and runs of this project appear here.");
        }
        el.dataset.ready = "1";
        clearTimeout(FAST);                                                     // mientras algo corre se mira cada 4 s en vez de cada 15: se ve cuando termina
        if (evs.some((x) => x.kind === "run" && x.state === "Running") || await corriendo) FAST = setTimeout(() => { if (!gone() && CURTAB === "activity") pane.activity(); }, 4000);
      } catch (e) { if (!gone()) el.innerHTML = errorBox(e, "the workspace service"); }
    },
    memory: async (el) => {
      el.innerHTML = loading;
      try {
        const ms = (await S.get(`${base}/threads/universal`)).messages;
        if (gone()) return;
        el.innerHTML = ms.length ? `<p class="muted small">What the agent remembers about this project: one line per request you validated.</p><div class="msgs">${ms.map(msgHtml).join("")}</div>` : empty("Nothing yet", "Each request you validate adds one line here for the agent to remember.");
      } catch (e) { el.innerHTML = errorBox(e, "the workspace service"); }
    },
    runs: async (el) => {
      if (!el.dataset.ready) el.innerHTML = loading;
      try {
        const runs = (await S.get("/projects/activity")).runs.filter((r) => r.projects.includes(id));
        if (gone()) return false;
        el.innerHTML = runs.length ? runs.map((r) => `<div class="rn ${r.state === "Running" ? "live" : ""}" data-run="${esc(r.id)}" role="button" tabindex="0"><div class="rt"><span class="pill ${r.state === "Succeeded" ? "ok" : r.state === "Failed" ? "bad" : "warn"}">${r.state === "Running" ? '<span class="spin" aria-hidden="true"></span> ' : ""}${esc(r.state)}</span>
          <span class="muted small">${esc(fmtAgo(parseFecha(r.start)))}${r.usd ? " · " + fmtUsd(r.usd) : ""}</span></div><div class="rl small">${esc(String(r.last_event || "").replace(/^[a-z_]+:\s+/, ""))}</div></div>`).join("") : empty("No runs yet", "");
        el.dataset.ready = "1";
        return runs.some((r) => r.state === "Running");
      } catch (e) { el.innerHTML = errorBox(e, "the workspace service"); return false; }
    },
  };
  let FLOWS = null;
  /* «Touched: Scraping → Cleaning» on the ticket, linked to the map with that iteration highlighted. */
  const flowLine = (r) => {
    const mine = (r.prs || []).map((p) => p.url), f = FLOWRUNS.find((x) => x.task === r.id) || FLOWRUNS.find((x) => x.prs.some((p) => mine.includes(p.url)));
    return f && (f.path || f.outside.length) ? `<div class="fl-line ${f.state === "failed" ? "bad" : ""}">${ICON.jobs}<span>${f.state === "failed" ? "Was changing" : "Touched"}: <button type="button" class="linkish" data-flow="${esc(f.task || f.id)}">${esc(f.path || "nothing on the map")}</button>${f.outside.length ? ` <span class="muted small">+${f.outside.length} file${f.outside.length === 1 ? "" : "s"} outside the map</span>` : ""}</span></div>` : "";
  };
  const openTicket = async (tid, fresh) => {                                // from the Flows tab: open that ticket (a new one is read from the source now)
    if (fresh) await load(true);
    if (!byId(tid)) await load(false);
    const t = byId(tid);
    if (!t) { toast("That ticket is no longer on the board", "bad"); return; }
    SEL = tid;
    if (t.parent) OPENEP.add(t.parent);
    if ((t.state === "done" || t.closed) && !SHOW_CLOSED) { SHOW_CLOSED = true; $("#closed").checked = true; }
    setTab("threads"); draw(true); ensureDetails().then(() => draw(false));
  };
  const setTab = (name, task, step) => {
    if (gone()) return;
    view.querySelectorAll("#seg button").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
    CURTAB = name;
    $("#p-activity").hidden = name !== "activity"; $("#p-threads").hidden = name !== "threads"; $("#p-memory").hidden = name !== "memory"; $("#p-flows").hidden = name !== "flows";
    if (name === "flows") { FLOWS = FLOWS || flowsPanel($("#p-flows"), id, { gone, onTicket: openTicket }); FLOWS.show(task, step); }
    if (name === "activity") pane.activity(); else if (name === "memory") pane.memory($("#p-memory"));
  };

  view.addEventListener("input", (ev) => { const t = ev.target.closest("textarea[data-draft]"); if (t) DRAFT[t.dataset.draft] = t.value; const f = ev.target.closest("textarea[data-fbtext]"); if (f) fbState(f.closest("[data-fb]").dataset.fb).text = f.value; });
  view.addEventListener("change", (ev) => { const i = ev.target.closest("input[data-fbfile]"); if (i) { const rid = i.closest("[data-fb]").dataset.fb; fbAdd(rid, [...i.files]).then(() => { i.value = ""; }); } });
  view.addEventListener("paste", (ev) => { const f = ev.target.closest("textarea[data-fbtext]"); if (!f) return; const imgs = [...(ev.clipboardData ? ev.clipboardData.files : [])].filter((x) => x.type.startsWith("image/")); if (!imgs.length) return; ev.preventDefault(); fbAdd(f.closest("[data-fb]").dataset.fb, imgs.map((x, k) => new File([x], x.name && x.name !== "image.png" ? x.name : `pasted-${Date.now()}-${k + 1}.png`, { type: x.type }))); });
  view.addEventListener("dragover", (ev) => { if (ev.target.closest("[data-fb]")) ev.preventDefault(); });
  view.addEventListener("drop", (ev) => { const f = ev.target.closest("[data-fb]"); if (!f) return; ev.preventDefault(); fbAdd(f.dataset.fb, [...ev.dataTransfer.files]); });
  view.addEventListener("submit", (ev) => { const f = ev.target.closest("form[data-fb]"); if (!f) return; ev.preventDefault(); fbSend(f.dataset.fb); });
  view.addEventListener("click", (ev) => {
    const pr = ev.target.closest("[data-promote]");
    if (pr) { promoteFlow(pr.dataset.promote, pr.dataset.to); return; }
    const tk = ev.target.closest("[data-tk]");
    if (tk) { const [k, rid] = tk.dataset.tk.split("|"); (k === "edit" ? editTicket : deleteTicket)(rid); return; }
    const rm = ev.target.closest("[data-fbrm]");
    if (rm) { const [rid, k] = rm.dataset.fbrm.split("|"); fbState(rid).files.splice(Number(k), 1); fbRefresh(rid); return; }
    const cfg = ev.target.closest("[data-cfg]");
    if (cfg) {
      const k = cfg.dataset.cfg;
      if (k === "edit") cfgEditor();
      else if (k === "source") cfgSource();
      else if (k === "refresh") { cfg.disabled = true; cfg.classList.add("busy"); S.get(`${base}/config?sync=1`).then(async () => { await reloadProject(); await loadEnvs(); toast("Configuration read from GitHub."); }).catch((e) => toast(e.message, "bad")).finally(() => { cfg.disabled = false; cfg.classList.remove("busy"); }); }
      return;
    }
    const pipe = ev.target.closest("[data-pipe]");
    if (pipe) {
      const [alias, wf] = pipe.dataset.pipe.split("|");
      pipe.disabled = true;
      S.post(`${base}/pipelines/run`, { repo: alias, workflow: wf }).then(async () => { toast(`${wf} started.`); await loadEnvs(); }).catch((e) => { toast(e.message, "bad"); pipe.disabled = false; });
      return;
    }
    const fl = ev.target.closest("[data-flow]");
    if (fl) { setTab("flows", fl.dataset.flow); return; }
    const seg = ev.target.closest("#seg button");
    if (seg) { setTab(seg.dataset.tab); return; }
    const sum = ev.target.closest(".bub > summary");                          // se recuerda lo que abres a mano, no lo que abre el dibujo
    if (sum) { const d = sum.parentElement; setTimeout(() => MK.set(d.dataset.mk, d.open)); return; }
    const tab = ev.target.closest(".tabs button");
    if (tab) {
      const card = tab.closest(".up"), k = tab.dataset.tab, now = TAB[card.dataset.id] === k ? "" : k;
      TAB[card.dataset.id] = now;
      card.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === now));
      card.querySelectorAll(".tp").forEach((d) => { d.hidden = d.dataset.p !== now; });
      return;
    }
    const b = ev.target.closest("[data-act]");
    if (b) {
      const card = b.closest(".up"), rid = card.dataset.id, act = b.dataset.act;
      if (act === "changes-open") { const r = card.querySelector(".reply"); r.hidden = !r.hidden; if (r.hidden) REPLY.delete(rid); else { REPLY.add(rid); r.querySelector("textarea").focus(); } return; }
      if (act === "merge") { mergeFlow(rid); return; }
      if (act === "raise") {
        const inp = card.querySelector("[data-limit]");
        b.disabled = true;
        S.put("/agent/limits", { [inp.dataset.limit]: inp.value })
          .then((r) => { toast(r.woken ? "Limit raised. The agent resumes now." : "Limit raised."); return load(false); })
          .then(() => draw(true))
          .catch((e) => { toast(e.message || "Could not raise the limit.", "bad"); b.disabled = false; });
        return;
      }
      const ta = card.querySelector("textarea"), text = ta ? ta.value.trim() : "";
      if ((act === "answer" || act === "changes") && !text) { toast("Write something first.", "bad"); return; }
      send(rid, act, text);
      return;
    }
    if (ev.target.closest("a")) return;                                       // los enlaces externos abren aparte, no seleccionan
    const go = ev.target.closest("[data-go]");
    if (go) {
      SEL = go.dataset.go;
      const t = REQS.find((r) => r.id === SEL);
      if (t && t.parent) OPENEP.add(t.parent);                                // si es tarea de una epica, se despliega
      if (t && t.state === "done" && !SHOW_CLOSED) { SHOW_CLOSED = true; $("#closed").checked = true; }       // un ticket ya cerrado se muestra aunque no estuviera activado
      setTab("threads");
      load(false).then(() => draw(true));
      return;
    }
    const run = ev.target.closest("#p-activity [data-run]");
    if (run) { location.hash = "#/runs/memo_agent/" + encodeURIComponent(run.dataset.run); return; }
    const tg = ev.target.closest("[data-toggle]");                            // el chevron solo despliega/pliega, no elige
    if (tg) { const k = tg.dataset.toggle; OPENEP.has(k) ? OPENEP.delete(k) : OPENEP.add(k); draw(true); return; }
    const th = ev.target.closest("[data-sel]");
    if (th) {
      SEL = SEL === th.dataset.sel ? null : th.dataset.sel;
      const s = SEL && byId(SEL);
      if (s && s.epic) OPENEP.add(s.id);                                      // elegir una epica la despliega
      draw(true);
      ensureDetails().then(() => draw(false));                                // los detalles de lo que se acaba de mostrar
    }
  });
  view.addEventListener("keydown", (ev) => { if ((ev.key === "Enter" || ev.key === " ") && ev.target.matches("[data-sel]")) { ev.preventDefault(); ev.target.click(); } });
  const nf = $("#newth");
  if (nf) {
    const fillNew = () => {                                                                // con GitHub Projects el ticket nace como issue: repo, epica padre y estado
      const gh = (SRCS || []).some((s) => s.type === "github_projects");
      nf.querySelector(".ngh").hidden = !gh;
      nf.querySelector('[type="submit"]').textContent = gh ? "Create ticket" : "Create thread";
      if (!gh) return;
      nf.elements.repo.innerHTML = p.repos.map((r) => `<option value="${esc(r.alias)}">${esc(r.alias)} → ${esc(r.repo)}</option>`).join("");
      nf.elements.repo.hidden = p.repos.length < 2;
      nf.elements.parent.innerHTML = '<option value="">No epic</option>' + REQS.filter((x) => x.epic).map((x) => `<option value="${esc(x.id)}">${esc(x.title)}</option>`).join("");
    };
    if ($("#newth-open")) $("#newth-open").onclick = () => { nf.hidden = !nf.hidden; if (!nf.hidden) { fillNew(); nf.elements.title.focus(); } };
    $("#newth-cancel").onclick = () => { nf.hidden = true; nf.reset(); };
    nf.onsubmit = async (ev) => {
      ev.preventDefault();
      const btn = nf.querySelector('[type="submit"]');
      btn.disabled = true;
      try {
        const gh = !nf.querySelector(".ngh").hidden;
        const r = await S.post(`${base}/requests`, { title: nf.elements.title.value, text: nf.elements.text.value, size: nf.elements.size.value,
          ...(gh ? { repo: nf.elements.repo.value, parent: nf.elements.parent.value || undefined, state: nf.elements.state.value, after: nf.elements.after.value.split(/[\s,]+/).filter(Boolean) } : {}) });
        const ready = gh && nf.elements.state.value === "ready";
        nf.hidden = true; nf.reset();
        toast(gh ? `Ticket #${r.number} created${ready ? (r.after && r.after.length ? `: it starts after ${r.after.join(", ")}.` : ": the agent picks it up now.") : " in Backlog."}` : "Thread created. The agent picks it up in a few seconds.");
        SEL = r.id; SHOW_CLOSED = false; $("#closed").checked = false;
        await load(true);                                                       // lee la fuente ahora: el thread nuevo aparece sin esperar la vuelta del agente
        setTab("threads"); draw(true);
      } catch (e) { toast(e.message, "bad"); }
      finally { btn.disabled = false; }
    };
  }
  const setAutopilot = async (rid, active, cap) => {
    const body = { active };
    if (cap != null) body.cap_usd = cap;
    try {
      const out = await S.put(`${base}/epics/${enc(rid)}/autopilot`, body);
      const r = byId(rid);
      if (r) r.autopilot = out.autopilot;
      toast(active ? "Autopilot on. The agent starts in a few seconds." : "Autopilot off.");
    } catch (e) { toast(e.message, "bad"); }
    draw(true);
    load(false);
  };
  view.addEventListener("change", async (ev) => {
    const ap = ev.target.closest("[data-autopilot]"), capEl = ev.target.closest("[data-cap]");
    if (ap) {
      const rid = ap.dataset.autopilot, on = ap.checked, r = byId(rid), cap = Number((r && r.autopilot && r.autopilot.cap) || 5);
      if (!on) { setAutopilot(rid, false, null); return; }
      ap.checked = false;                                                       // gasta dinero y mergea sin preguntar: primero se confirma
      confirmBox("Turn on autopilot", `The agent will work <strong>${esc(r ? r.title : "this epic")}</strong>'s tasks one after another, up to <strong>$${cap.toFixed(2)}</strong>, without you moving them to Ready.
        ${(p.auto_validate ? "Deliveries are validated automatically when their checks pass" : "It pauses after each delivery until you validate it (turn on Auto-validate to skip that)")} and branches with auto-merge receive the changes without asking. It stops at a question, a failure or the cap.`, "Turn on", async () => { await setAutopilot(rid, true, null); });
      return;
    }
    if (capEl) {
      const rid = capEl.dataset.cap, v = Number(capEl.value), r = byId(rid);
      if (!(v > 0 && v <= 100)) { toast("The cap must be between 1 and 100 US dollars.", "bad"); draw(true); return; }
      await setAutopilot(rid, !!(r && r.autopilot && r.autopilot.active), v);
      return;
    }
    if (ev.target.id === "autovalidate") {
      const on = ev.target.checked;
      try {
        const out = await S.put("/projects/" + encodeURIComponent(id), bodyOf(p, { auto_validate: on }));
        p = out.projects.find((x) => x.id === id) || { ...p, auto_validate: on };
        toast(on ? "Auto-validate on: deliveries whose checks pass count as validated." : "Auto-validate off: you validate each delivery.");
      } catch (e) { ev.target.checked = !on; toast(e.message, "bad"); }
      renderEnv();
      return;
    }
    const cb = ev.target.closest("[data-branch]");
    if (!cb) return;
    const on = cb.checked, i = Number(cb.dataset.i), repo = p.repos.find((r) => r.alias === cb.dataset.branch);
    if (!repo) return;
    const repos = p.repos.map((r) => (r === repo ? { ...r, ramas: r.ramas.map((b, k) => (k === i ? { ...b, auto_merge: on } : b)) } : r));
    try {
      const out = await S.put("/projects/" + encodeURIComponent(id), bodyOf({ ...p, repos }, {}));
      p = out.projects.find((x) => x.id === id) || { ...p, repos };
      toast(`Auto-merge ${on ? "on" : "off"} for ${repo.ramas[i].rama}.`);
    } catch (e) { cb.checked = !on; toast(e.message, "bad"); return; }
    await loadEnvs();
  });
  $("#stfilter").onchange = async (ev) => { STATUS = ev.target.value; await load(false); draw(true); };
  $("#closed").onchange = async (ev) => { SHOW_CLOSED = ev.target.checked; await load(false); draw(true); };
  if ($("#mine-only")) $("#mine-only").onchange = () => draw(true);                         // C3: solo mis hilos (los de las que soy dueño)
  $("#refresh").onclick = () => { load(true); if (CURTAB === "activity") pane.activity(); };
  $("#actview").onclick = (ev) => { const b = ev.target.closest("button"); if (!b) return; ACTVIEW = b.dataset.v; try { localStorage.setItem("memo.actview", ACTVIEW); } catch { /* da igual */ } $("#act-main").dataset.ready = ""; $("#act-main").dataset.prev = ""; pane.activity(); };
  await loadEnvs();
  loadActive();
  if (gone()) return;
  await load(false);
  if (gone()) return;
  const quiero = new URLSearchParams(query || "").get("thread");              // un enlace (p. ej. desde Recent activity) abre directo ese hilo
  const hilo = quiero && byId(quiero), paso = new URLSearchParams(query || "").get("flow");      // ?flow=<step>: from Team, opens the map on that step
  if (paso && !hilo) setTab("flows", "", paso);
  if (hilo) {
    if (hilo.state === "done") { SHOW_CLOSED = true; $("#closed").checked = true; }
    if (hilo.parent) OPENEP.add(hilo.parent);
    SEL = hilo.id;
    setTab("threads");
    await ensureDetails();
    if (gone()) return;
    draw(true);
    setTimeout(() => { const el = document.querySelector(".up"); if (el && el.scrollIntoView) el.scrollIntoView({ block: "start" }); }, 0);
  } else pane.activity();
  schedule(() => { if (gone()) return; load(false); loadEnvs(); loadActive(); if (CURTAB === "activity") pane.activity(); });
}

/* Recent activity: what the agent reads from the CLAUDE list (through Memo), how many times each task was retried, and the latest runs.
   "Refresh" asks Memo to read Google Tasks right now; the page also re-reads what Memo already has every 15 seconds. */
const TASK_STATE_CLASS = { nueva: "", respondida: "", espera_usuario: "warn", necesita_ok: "warn", aprobada: "ok", rechazada: "bad", hecha: "ok", ya_esta: "ok" };

/* D1 · Responsable column: initials + name, "—" without an owner; full name and origin (assignee, lead, personal) in the tooltip. */
const initials = (s) => String(s || "").split(/[\s._-]+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join("") || "?";
// E3 · who has each ticket on a shared board, and the disabled "Send to agent" when it belongs to another instance
const hhmm = (iso) => (iso ? new Date(iso).toISOString().slice(11, 16) + " UTC" : "");
function claimLabel(t, me) {
  if (!t || !t.shared) return "";
  if (t.claimed_by && t.claimed_by !== me) return `<span class="pill warn claim">Running on ${esc(t.claimed_by)}</span>`;
  if (t.claimed_by) return `<span class="pill ok claim" title="Last heartbeat">Running here · ${esc(hhmm(t.heartbeat))}</span>`;
  if (!t.assigned_to) return `<span class="pill claim">Not assigned</span>`;
  return t.mine ? `<span class="pill ok claim">Assigned to you (${esc(me || t.assigned_to)})</span>` : `<span class="pill claim">Assigned to ${esc(t.assigned_to)}</span>`;
}
function sendButton(t) {
  if (!t || !t.shared || t.mine) return "";
  const who = t.claimed_by || t.assigned_to;
  return `<button class="btn sm send-agent" disabled title="Out of scope: reassign on the board">${who ? `Not assigned to you · belongs to ${esc(who)}` : "Not assigned to you"}</button>`;
}
function agentsPanel(host, projectId) {
  host.innerHTML = loading;
  S.get(`/projects/${encodeURIComponent(projectId)}/agents`).then((r) => {
    host.innerHTML = r.agents.length ? `<table><thead><tr><th>Agent</th><th>Last heartbeat</th><th>Current ticket</th><th class="r">Recent spend</th><th class="r">Assigned</th></tr></thead><tbody>${r.agents.map((a) =>
      `<tr><td><span class="chip mono">${esc(a.id)}</span>${a.me ? ' <span class="muted">(this one)</span>' : ""}</td><td>${a.heartbeat ? esc(fmtAgo(Date.parse(a.heartbeat))) : "–"}</td>
       <td style="white-space:normal">${a.current ? esc(a.current.title) : '<span class="muted">Idle</span>'}</td><td class="r num">${a.usd == null ? "—" : fmtUsd(a.usd)}</td><td class="r num">${a.assigned}</td></tr>`).join("")}</tbody></table>` : empty("No agents seen", "");
  }).catch((e) => { host.innerHTML = errorBox(e, "the workspace service"); });
}

function ownerBadge(x) {
  if (!x || !x.owner) return `<span class="muted" title="${x && x.owner_source ? "No owner · " + esc(x.owner_source) : "No owner"}">—</span>`;
  const name = x.owner_name || x.owner;
  const tip = `${name} (${x.owner})${x.owner_source ? " · " + x.owner_source : ""}`;
  return `<span class="owner" title="${esc(tip)}"><span class="owner-ini">${esc(initials(name))}</span><span class="owner-name">${esc(name)}</span></span>`;
}

function activityPanel(host, projectId, runsHost, onLoad) {      // D4: `runsHost` puts the runs table in the right column; D5: `onLoad` re-reads Active tickets
  const runsHtml = `<div class="panel"><div class="table-wrap" id="act-runs"></div></div>`;
  host.innerHTML = `<div class="toolbar"><button class="btn" id="act-refresh">${ICON.refresh || "↻"} Refresh</button><span class="muted" id="act-note"></span></div>
    <div class="panel"><div class="table-wrap" id="act-tasks">${loading}</div></div>
    ${runsHost ? "" : `<h3 style="margin:18px 0 8px">Recent runs</h3>${runsHtml}`}
    ${projectId ? `<h3 style="margin:18px 0 8px">Agents</h3><div class="panel"><div class="table-wrap" id="act-agents"></div></div>` : ""}`;
  if (runsHost) runsHost.innerHTML = runsHtml;
  const runsEl = $("#act-runs", runsHost || host);
  const note = $("#act-note", host), btn = $("#act-refresh", host);
  const teamsOn = ME.scopes.length > 1, inScope = !projectId && scoped();   // a project page is not filtered by scope
  // D1 · "Only mine" only exists with equipos.json (a known login and more than one scope)
  if (teamsOn && ME.login) $(".toolbar", host).insertAdjacentHTML("beforeend", `<label class="mine-only"><input type="checkbox" id="act-mine"> Only mine</label>`);
  const mineBox = $("#act-mine", host);
  let last = null;
  if (mineBox) mineBox.onchange = () => last && draw(last);
  const draw = (a) => {
    const mine = (x) => !mineBox || !mineBox.checked || x.owner === ME.login;
    const delProyecto = a.tasks.filter((t) => (!projectId || t.project === projectId) && mine(t));
    /* Lo que importa primero: pendiente de validar/responder, luego lo que falla, luego lo que esta en marcha, y al final lo ya hecho. Lo "Not started" (esta en el tablero pero
       nadie lo mando al agente) no es actividad: no aparece aqui, se ve en Threads. */
    const rango = (t) => (t.awaiting ? 0 : t.failures >= a.max_failures ? 1 : ["hecha", "ya_esta"].includes(t.state) ? 3 : 2);
    const tasks = delProyecto.filter((t) => t.state !== "fuera").sort((x, y) => rango(x) - rango(y) || (parseFecha(y.last_run || y.updated) || 0) - (parseFecha(x.last_run || x.updated) || 0));
    const ocultas = delProyecto.length - tasks.length;
    const runs = a.runs.filter((r) => (!projectId || r.projects.includes(projectId)) && mine(r));
    const when = (iso) => (iso ? fmtAgo(parseFecha(iso)) : "–");
    const fuentes = a.sources.length ? a.sources.map((x) => `${x.label || x.id}: ${x.error ? x.error : x.synced ? "read just now" : "as last stored"}`).join(" · ") : "No task source is connected (see Connections).";
    note.innerHTML = `${esc(fuentes)}.${inScope ? ` Scope: ${esc(scopeLabel())} (${tasks.length} of ${a.total_tasks ?? tasks.length} tasks).` : ""} Checked ${esc(fmtAgo(parseFecha(a.read_at)))}.${ocultas ? ` ${ocultas} not started stay on the board (see Threads).` : ""}${a.last_trigger ? " Last scheduled run: " + esc(when(a.last_trigger)) + "." : ""}${a.sources.length ? "" : ' <a href="#/connections">Connections</a>'}`;
    note.style.color = a.sources.some((x) => x.error) || !a.sources.length ? "var(--bad)" : "";
    $("#act-tasks", host).innerHTML = tasks.length ? `<table><thead><tr><th>Task</th><th>Source</th><th>Project</th><th>Size</th><th>State</th><th class="r">Attempts</th><th class="r">Failed in a row</th><th>Last run</th><th class="owner-col">Owner</th></tr></thead><tbody>${tasks.map((t) =>
      `<tr${t.project ? ` class="click" data-go="${esc(t.project)}|${esc(t.id)}" title="${t.awaiting ? "Go to where you validate it" : "Open this thread"}"` : ""}><td style="white-space:normal;min-width:240px">${esc(t.title)}${t.summary && t.state === "espera_usuario" ? `<div class="muted" style="font-size:12px;margin-top:2px">${esc(t.summary.split("\n")[0].slice(0, 140))}</div>` : ""}<div class="owner-tag">${ownerBadge(t)}</div>${t.shared ? `<div class="claim-row">${claimLabel(t, a.agent_id)} ${sendButton(t)}</div>` : ""}</td>
       <td><span class="chip">${esc(t.source || "")}</span></td>
       <td>${t.project ? `<a class="chip mono" href="#/projects/${encodeURIComponent(t.project)}">${esc(t.project)}${t.repo && t.repo !== t.project ? "·" + esc(t.repo) : ""}</a>` : t.unknown_project ? `<span class="pill bad" title="${esc(t.unknown_project)}">Unknown</span>` : '<span class="muted">None</span>'}</td>
       <td>${t.size ? `<span class="chip">${esc(t.size.toUpperCase())}</span>` : '<span class="muted">–</span>'}</td>
       <td><span class="pill ${t.awaiting ? "warn" : TASK_STATE_CLASS[t.state] || ""}">${esc(t.awaiting ? { validacion: "Ready to validate", pregunta: "Needs your answer", aprobacion: "Needs your approval" }[t.awaiting] + " →" : t.state_label)}</span></td><td class="r num">${t.attempts}</td>
       <td class="r num">${t.failures ? `<span class="pill ${t.failures >= a.max_failures ? "bad" : "warn"}">${t.failures}/${a.max_failures}</span>` : "0"}</td><td>${when(t.last_run)}</td><td class="owner-col">${ownerBadge(t)}</td></tr>`).join("")}</tbody></table>`
      : inScope ? empty(`Nothing in ${esc(scopeLabel())}`, '<a href="#" onclick="setScope(\'all\');return false">See All teams</a>')
      : empty(projectId ? "No tasks for this project in the CLAUDE list" : "The CLAUDE list is empty", a.sources.length ? "Write a task in a source as <code>[project][repo] #s Do something</code>." : "");
    runsEl.innerHTML = runs.length ? `<table><thead><tr><th>Started</th><th>Trigger</th><th>Result</th><th class="r">Cost</th><th>Projects</th><th>Last step</th><th class="owner-col">Owner</th></tr></thead><tbody>${runs.map((r) =>
      `<tr class="click" data-run="${esc(r.id)}"><td>${when(r.start)}</td><td>${esc(r.trigger || "")}</td><td><span class="pill ${r.state === "Succeeded" ? "ok" : r.state === "Failed" ? "bad" : "warn"}">${esc(r.state)}</span></td>
       <td class="r num">${fmtUsd(r.usd)}</td><td>${r.projects.map((x) => `<span class="chip mono">${esc(x)}</span>`).join(" ") || '<span class="muted">–</span>'}</td><td style="white-space:normal">${esc(r.last_event)}<div class="owner-tag">${ownerBadge(r)}</div></td><td class="owner-col">${ownerBadge(r)}</td></tr>`).join("")}</tbody></table>`
      : empty("No runs yet", "");
    $("#act-tasks", host).onclick = (ev) => {
      if (ev.target.closest("a")) return;
      const tr = ev.target.closest("tr[data-go]");
      if (!tr) return;
      const [proy, tid] = tr.dataset.go.split("|");
      location.hash = `#/projects/${encodeURIComponent(proy)}?thread=${encodeURIComponent(tid)}`;
    };
    $("#act-runs", host).onclick = (ev) => { const tr = ev.target.closest("tr[data-run]"); if (tr) location.hash = "#/runs/memo_agent/" + encodeURIComponent(tr.dataset.run); };
  };
  const load = async (sync) => {
    btn.disabled = true;
    if (sync) { btn.classList.add("busy"); note.textContent = "Reading your task sources…"; }
    const url = "/projects/activity" + (sync ? "?sync=1" : "");
    try { draw(await S.get(inScope ? withScope(url) : url)); }
    catch (e) { $("#act-tasks", host).innerHTML = errorBox(e, "the workspace service"); }
    finally { btn.disabled = false; btn.classList.remove("busy"); }
    if (projectId && $("#act-agents", host)) agentsPanel($("#act-agents", host), projectId);   // E3
    if (onLoad) await onLoad(sync);           // D5: after the sources were read, so Active tickets sees the same data
  };
  btn.onclick = () => load(true);
  load(false);
  schedule(() => load(false));
}
