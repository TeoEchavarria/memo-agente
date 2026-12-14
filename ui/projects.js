/* Projects: the GitHub repos agents can work on. A task points at one with "[id] #size title" in the CLAUDE list. */
"use strict";

async function pageProjects() {
  crumbs.innerHTML = "Agent / Projects";
  view.innerHTML = `<h1>Projects</h1><p class="sub">Each project is a GitHub repository the agent can change. In Google Tasks, write <code>[project-id] #s Change the footer</code> to point a task at one and pick how much process it gets (xs, s, m or l).</p>
    <div class="toolbar">${canWrite() ? `<button class="btn primary" id="add">${ICON.plus} Add project</button>` : ""}</div>
    <div class="panel"><div class="table-wrap" id="grid">${loading}</div></div>
    <h2 style="margin-top:24px">Recent activity</h2><div id="activity"></div>
    <h2 style="margin-top:24px">Sizes</h2><div class="panel"><div class="table-wrap" id="sizes"></div></div>`;
  let data = { projects: [], sizes: [] };
  const draw = () => {
    $("#grid").innerHTML = data.projects.length ? `<table><thead><tr><th>Id</th><th>Repositories</th><th>Base</th><th>Size</th><th>Min size</th><th class="r">Agents</th><th>Environments</th><th>Token</th></tr></thead><tbody>${data.projects.map((p) =>
      `<tr class="click" data-id="${esc(p.id)}"><td><a href="#/projects/${encodeURIComponent(p.id)}"><b class="mono">${esc(p.id)}</b></a></td><td>${p.repos.map((r, i) => `<span class="chip mono" title="${i === 0 ? "default repository" : "pick it with [" + esc(p.id) + "][" + esc(r.alias) + "]"}">${esc(r.alias)} → ${esc(r.repo)}</span>`).join(" ")}</td><td class="mono">${esc(p.rama_base)}</td>
        <td><span class="chip">${esc(p.talla.toUpperCase())}</span></td><td><span class="chip">${esc(p.talla_minima.toUpperCase())}</span></td><td class="r num">${p.max_agentes}</td>
        <td>${p.ambientes.length ? p.ambientes.map((a) => `<span class="chip">${esc(a)}</span>`).join(" ") : '<span class="muted">None</span>'}</td>
        <td>${p.token ? '<span class="pill ok">Own token</span>' : '<span class="muted">Shared GitHub token</span>'}</td></tr>`).join("")}</tbody></table>`
      : empty("No projects yet", canWrite() ? "Add a repository so tasks can target it." : "");
    $("#grid").onclick = (ev) => { const tr = ev.target.closest("tr[data-id]"); if (tr && !ev.target.closest("a")) location.hash = "#/projects/" + encodeURIComponent(tr.dataset.id); };
    $("#sizes").innerHTML = `<table><thead><tr><th>Size</th><th>What it does</th><th class="r">Agents</th><th>Assesses first</th><th>Reviewer</th><th class="r">Max USD</th></tr></thead><tbody>${data.sizes.map((s) =>
      `<tr><td><span class="chip">${esc(s.key.toUpperCase())}</span></td><td style="white-space:normal">${esc(s.description)}</td><td class="r num">${s.agents}</td><td>${s.assess ? "Yes" : "No"}</td><td>${s.reviewer ? "Yes" : "No"}</td><td class="r num">$${Number(s.max_usd).toFixed(2)}</td></tr>`).join("")}</tbody></table>`;
  };
  const reload = async (d) => { data = d && d.projects ? d : await S.get("/projects"); draw(); };
  try { await reload(); } catch (e) { $("#grid").innerHTML = errorBox(e, "the workspace service"); }
  const add = $("#add");
  if (add) add.onclick = () => projectDialog(data, null, reload);
  activityPanel($("#activity"), null);
}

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

/* One project, master-detail: active tickets on the left (scope), their PRs and conversation on the right (execution).
   Every message is a one-line headline with the full text under it; technical details sit in small tabs, closed by default. */
const REQ_STATE = {
  validate: { label: "Ready to validate", kind: "warn" }, answer: { label: "Needs your answer", kind: "warn" }, approve: { label: "Needs your approval", kind: "warn" },
  working: { label: "Working", kind: "run" }, done: { label: "Done", kind: "ok" }, failed: { label: "Failed", kind: "bad" },
};
const WHO = { usuario: "You", agente: "Agent", valorador: "Agent", entrega: "Delivery", sistema: "System", planificador: "Planner", validador: "Checks" };
const INTERNAL = new Set(["entrega", "sistema", "planificador", "validador"]);          // lo que escribe el sistema para el agente: va aparte
const whoOf = (de) => WHO[de] || (String(de).startsWith("agente") ? "Agent" : de);
const estChip = (st) => `<span class="est ${REQ_STATE[st].kind}">${esc(REQ_STATE[st].label)}</span>`;
const prChips = (prs) => (prs || []).map((p) => `<a class="chip mono" href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">${p.number ? "PR #" + p.number : "PR"} ${ICON.ext}</a>`).join(" ");
const extLink = (url, label) => (url ? `<a class="ext" href="${esc(url)}" target="_blank" rel="noopener noreferrer" title="${esc(label)}" aria-label="${esc(label)}">${ICON.ext}</a>` : "");
const needsYou = (r) => ["validate", "answer", "approve"].includes(r.state);

function msgHtml(m) {
  return `<details class="msg"><summary><span class="who">${esc(whoOf(m.de))}</span><span class="t">${esc(m.resumen)}</span><span class="when">${esc(fmtAgo(parseFecha(m.t)))}</span></summary>
    <div class="md">${md(m.texto)}</div></details>`;
}

function bubbleHtml(m, key, open) {
  const me = m.de === "usuario";
  return `<details class="bub ${me ? "me" : "ag"}" data-mk="${esc(key)}" ${open ? "open" : ""}><summary><span class="who">${esc(me ? "You" : whoOf(m.de))}</span><span class="t">${esc(m.resumen)}</span><span class="when">${esc(fmtAgo(parseFecha(m.t)))}</span></summary>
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

async function pageProject(id) {
  crumbs.innerHTML = `<a href="#/projects">Projects</a> / ${esc(id)}`;
  view.innerHTML = `<div class="pp-head"><h1>${esc(id)}</h1><span class="pp-meta" id="psub"></span><span class="muted small" id="note"></span><span class="sp"></span>
      <div class="seg" id="seg"><button type="button" data-tab="activity" class="on">Activity</button><button type="button" data-tab="threads">Threads</button><button type="button" data-tab="memory">Memory</button></div>
      <button class="btn small" id="refresh">${ICON.refresh} Refresh</button>${canWrite() ? `<button class="btn small" id="edit">Edit</button>` : ""}</div>
    <div class="pp-split" id="p-activity"><section class="act-main" id="act-main"></section><aside class="act-runs"><div class="pp-lh"><strong>Runs</strong></div><div id="act-runs"></div></aside></div>
    <div class="pp-cols" id="p-threads" hidden><aside class="pp-left"><div class="pp-lh"><strong id="lcount">Active threads</strong><label class="small muted"><input type="checkbox" id="closed"> Show closed</label></div><div class="pp-list" id="left">${loading}</div></aside>
      <section class="pp-right" id="right"></section></div>
    <div class="pp-pane" id="p-memory" hidden></div>`;
  const enc = encodeURIComponent, base = `/projects/${enc(id)}`;
  let data;
  try { data = await S.get("/projects"); } catch (e) { $("#left").innerHTML = errorBox(e, "the workspace service"); return; }
  const p = data.projects.find((x) => x.id === id);
  if (!p) { view.innerHTML = `<h1>${esc(id)}</h1>${empty("Project not found", '<a href="#/projects">Back to projects</a>')}`; return; }
  $("#psub").innerHTML = `${p.repos.map((r) => `<span class="chip mono" title="${esc(r.repo)}">${esc(r.alias)}</span>`).join(" ")} <span class="muted small">size ${esc(p.talla.toUpperCase())} · ${p.max_agentes} agent(s)</span>`;
  if ($("#edit")) $("#edit").onclick = () => projectDialog(data, p, () => pageProject(id));

  let REQS = [], SEL = null, SHOW_CLOSED = false, CURTAB = "activity";
  const DET = {}, DETK = {}, SENT = new Set(), MK = new Map(), TAB = {}, DRAFT = {}, REPLY = new Set();
  const shown = () => REQS.filter((r) => (SHOW_CLOSED || r.state !== "done") && (!SEL || r.id === SEL));
  const stamp = (r) => `${r.updated}|${r.thread.messages}|${r.state}`;

  const leftCard = (r) => `<div class="th ${r.id === SEL ? "sel" : ""} ${needsYou(r) ? "need" : ""}" role="button" tabindex="0" data-sel="${esc(r.id)}">
    <div class="t">${esc(r.title)}</div>
    <div class="m">${r.key ? `<span class="chip mono">${esc(r.key)}</span>` : ""}${estChip(r.state)}<span class="muted small">${r.prs.length ? r.prs.length + (r.prs.length === 1 ? " PR" : " PRs") : "no PR yet"}</span>${extLink(r.url, "Open the ticket")}</div></div>`;

  const actions = (r) => {
    if (SENT.has(r.id)) return `<div class="req-sent">${ICON.send} Sent. The agent picks it up in a few seconds.</div>`;
    if (!canWrite()) return "";
    const box = (ph, act) => `<div class="reply" ${r.state === "validate" && !REPLY.has(r.id) && !DRAFT[r.id] ? "hidden" : ""}><textarea rows="2" placeholder="${ph}" data-draft="${esc(r.id)}">${esc(DRAFT[r.id] || "")}</textarea><button class="btn primary small" data-act="${act}">${ICON.send} Send</button></div>`;
    if (r.state === "validate") return `<div class="acts"><button class="btn primary small" data-act="validate">${ICON.check} Looks good</button><button class="btn small" data-act="changes-open">${ICON.pencil} Request changes</button></div>${box("What should change?", "changes")}`;
    if (r.state === "answer") return box("Your answer", "answer");
    if (r.state === "approve") return `<div class="acts"><button class="btn primary small" data-act="approve">Approve</button><button class="btn small" data-act="reject">Reject</button></div>`;
    return "";
  };

  const upCard = (r) => {
    const det = DET[r.id], f = (det && det.ficha) || {}, ms = det ? det.messages : null;
    const vis = (ms || []).filter((m) => !INTERNAL.has(m.de)), internal = (ms || []).filter((m) => INTERNAL.has(m.de));
    const av = (f.avisos || [])[0];
    const conv = !ms ? `<div class="muted small">${loading}</div>` : vis.length ? `<div class="conv">${vis.map((m, i) => { const k = r.id + ":" + i; return bubbleHtml(m, k, MK.has(k) ? MK.get(k) : i === vis.length - 1 && m.texto.length <= 400); }).join("")}</div>` : `<div class="muted small">No messages yet.</div>`;
    const tabs = techPanels(f, internal), cur = TAB[r.id] || "";
    return `<article class="up" data-id="${esc(r.id)}"><div class="uh"><div class="r1">${estChip(r.state)}<span class="title">${esc(r.title)}</span>${prChips(r.prs)}${extLink(r.url, "Open the ticket")}</div>
      ${r.state === "answer" && r.question ? `<div class="r2 md">${md(r.question)}</div>` : r.summary ? `<div class="r2 muted">${esc(r.summary)}</div>` : ""}
      ${av ? `<div class="aviso">${ICON.warn} <span>${mdInline(av)}${(f.avisos || []).length > 1 ? ` <span class="muted">(+${f.avisos.length - 1} more)</span>` : ""}</span></div>` : ""}${actions(r)}</div>
      <div class="ub">${conv}${tabs.length ? `<div class="tabs" role="tablist">${tabs.map((t) => `<button type="button" role="tab" data-tab="${t.k}" class="${cur === t.k ? "on" : ""}">${esc(t.label)}</button>`).join("")}</div>
        ${tabs.map((t) => `<div class="tp" data-p="${t.k}" ${cur === t.k ? "" : "hidden"}>${t.html}</div>`).join("")}` : ""}</div></article>`;
  };

  const draw = (force) => {
    if (!force && document.activeElement && document.activeElement.matches && document.activeElement.matches(".pp-right textarea")) return;   // no pisar lo que se esta escribiendo
    const L = $("#left"), R = $("#right"), ls = L.scrollTop, rs = R.scrollTop;
    const act = REQS.filter((r) => SHOW_CLOSED || r.state !== "done");
    SENT.forEach((rid) => { const r = REQS.find((x) => x.id === rid); if (!r || !needsYou(r)) SENT.delete(rid); });
    $("#lcount").textContent = `Active threads · ${REQS.filter((r) => r.state !== "done").length}`;
    L.innerHTML = act.length ? act.map(leftCard).join("") : empty("No active threads", REQS.length ? "Everything is closed." : "Write a task such as <code>[" + esc(id) + "] #s Do something</code> in one of your task sources.");
    const list = shown();
    R.innerHTML = list.length ? list.map(upCard).join("") : `<div class="pp-none">${ICON.check} Nothing to follow right now.</div>`;
    L.scrollTop = ls; R.scrollTop = rs;
  };

  const load = async (sync) => {
    const btn = $("#refresh");
    btn.disabled = true;
    try {
      const r = await S.get(`${base}/requests${sync ? "?sync=1" : ""}`);
      REQS = r.requests;
      const err = r.sources.find((s) => s.error);
      $("#note").textContent = r.sources.length ? (err ? `${err.label}: ${err.error}` : `${r.sources.map((s) => s.label).join(" · ")} · ${sync ? "read just now" : "up to date"}`) : "No task source is connected.";
      $("#note").style.color = err || !r.sources.length ? "var(--bad)" : "";
      await Promise.all(REQS.filter((x) => (SHOW_CLOSED || x.state !== "done") && DETK[x.id] !== stamp(x)).map(async (x) => {
        try { DET[x.id] = await S.get(`${base}/requests/${enc(x.id)}`); DETK[x.id] = stamp(x); } catch { /* se reintenta en la siguiente lectura */ }
      }));
      draw(!!sync);
    } catch (e) { $("#left").innerHTML = errorBox(e, "the workspace service"); }
    finally { btn.disabled = false; }
  };
  const send = async (rid, action, text) => {
    try {
      await S.post(`${base}/requests/${enc(rid)}/reply`, { action, text });
      SENT.add(rid); delete DRAFT[rid]; REPLY.delete(rid);
      toast("Sent. The agent will pick it up in a few seconds.");
      await load(false); draw(true);
    } catch (e) { toast(e.message, "bad"); }
  };

  const EV = { request: ["Request", "run", ICON.send], question: ["Question", "warn", ICON.warn], reply: ["Reply", "run", ICON.send], delivery: ["Delivery", "ok", ICON.ext],
    waiting: ["Waiting", "warn", ICON.check], closed: ["Closed", "ok", ICON.check], run: ["Run", "", ICON.refresh] };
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
    return `<div class="ev ${st}"${go}><span class="dot">${k[2]}</span><div class="eb"><div class="et">${esc(e.kind === "run" ? String(e.text).replace(/^[a-z_]+:\s+/, "").slice(0, 110) : e.text)}</div>
      <div class="em muted small">${esc(e.title)}${e.kind === "run" && e.state ? " · " + esc(e.state) : ""}${e.usd ? " · " + fmtUsd(e.usd) : ""} · ${esc(fmtAgo(parseFecha(e.t)))}${prChips(e.prs) ? " " + prChips(e.prs) : ""}</div></div></div>`;
  };
  const pane = {
    activity: async () => {
      const el = $("#act-main");
      pane.runs($("#act-runs"));
      if (!el.dataset.ready) el.innerHTML = loading;
      try {
        const evs = (await S.get(`${base}/events`)).events;
        let last = "";
        el.innerHTML = evs.length ? `<div class="act">${evs.map((e) => { const day = dayLabel(e.t), head = day !== last ? `<div class="act-day">${esc(day)}</div>` : ""; last = day; return head + eventHtml(e); }).join("")}</div>`
          : empty("Nothing has happened yet", "New requests, questions, deliveries and runs of this project appear here.");
        el.dataset.ready = "1";
      } catch (e) { el.innerHTML = errorBox(e, "the workspace service"); }
    },
    memory: async (el) => {
      el.innerHTML = loading;
      try {
        const ms = (await S.get(`${base}/threads/universal`)).messages;
        el.innerHTML = ms.length ? `<p class="muted small">What the agent remembers about this project: one line per request you validated.</p><div class="msgs">${ms.map(msgHtml).join("")}</div>` : empty("Nothing yet", "Each request you validate adds one line here for the agent to remember.");
      } catch (e) { el.innerHTML = errorBox(e, "the workspace service"); }
    },
    runs: async (el) => {
      if (!el.dataset.ready) el.innerHTML = loading;
      try {
        const runs = (await S.get("/projects/activity")).runs.filter((r) => r.projects.includes(id));
        el.innerHTML = runs.length ? runs.map((r) => `<div class="rn" data-run="${esc(r.id)}" role="button" tabindex="0"><div class="rt"><span class="pill ${r.state === "Succeeded" ? "ok" : r.state === "Failed" ? "bad" : "warn"}">${esc(r.state)}</span>
          <span class="muted small">${esc(fmtAgo(parseFecha(r.start)))}${r.usd ? " · " + fmtUsd(r.usd) : ""}</span></div><div class="rl small">${esc(String(r.last_event || "").replace(/^[a-z_]+:\s+/, ""))}</div></div>`).join("") : empty("No runs yet", "");
        el.dataset.ready = "1";
      } catch (e) { el.innerHTML = errorBox(e, "the workspace service"); }
    },
  };
  const setTab = (name) => {
    view.querySelectorAll("#seg button").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
    CURTAB = name;
    $("#p-activity").hidden = name !== "activity"; $("#p-threads").hidden = name !== "threads"; $("#p-memory").hidden = name !== "memory";
    if (name === "activity") pane.activity(); else if (name === "memory") pane.memory($("#p-memory"));
  };

  view.addEventListener("input", (ev) => { const t = ev.target.closest("textarea[data-draft]"); if (t) DRAFT[t.dataset.draft] = t.value; });
  view.addEventListener("click", (ev) => {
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
      if (t && t.state === "done" && !SHOW_CLOSED) { SHOW_CLOSED = true; $("#closed").checked = true; }       // un ticket ya cerrado se muestra aunque no estuviera activado
      setTab("threads");
      load(false).then(() => draw(true));
      return;
    }
    const run = ev.target.closest("#p-activity [data-run]");
    if (run) { location.hash = "#/runs/memo_agent/" + encodeURIComponent(run.dataset.run); return; }
    const th = ev.target.closest("[data-sel]");
    if (th) { SEL = SEL === th.dataset.sel ? null : th.dataset.sel; draw(true); }
  });
  view.addEventListener("keydown", (ev) => { if ((ev.key === "Enter" || ev.key === " ") && ev.target.matches("[data-sel]")) { ev.preventDefault(); ev.target.click(); } });
  $("#closed").onchange = async (ev) => { SHOW_CLOSED = ev.target.checked; await load(false); draw(true); };
  $("#refresh").onclick = () => { load(true); if (CURTAB === "activity") pane.activity(); };
  await load(false);
  pane.activity();
  schedule(() => { load(false); if (CURTAB === "activity") pane.activity(); });
}

/* Recent activity: what the agent reads from the CLAUDE list (through Memo), how many times each task was retried, and the latest runs.
   "Refresh" asks Memo to read Google Tasks right now; the page also re-reads what Memo already has every 15 seconds. */
const TASK_STATE_CLASS = { nueva: "", respondida: "", espera_usuario: "warn", necesita_ok: "warn", aprobada: "ok", rechazada: "bad", hecha: "ok", ya_esta: "ok" };

function activityPanel(host, projectId) {
  host.innerHTML = `<div class="toolbar"><button class="btn" id="act-refresh">${ICON.refresh || "↻"} Refresh</button><span class="muted" id="act-note"></span></div>
    <div class="panel"><div class="table-wrap" id="act-tasks">${loading}</div></div>
    <h3 style="margin:18px 0 8px">Recent runs</h3><div class="panel"><div class="table-wrap" id="act-runs"></div></div>`;
  const note = $("#act-note", host), btn = $("#act-refresh", host);
  const draw = (a) => {
    const tasks = a.tasks.filter((t) => !projectId || t.project === projectId);
    const runs = a.runs.filter((r) => !projectId || r.projects.includes(projectId));
    const when = (iso) => (iso ? fmtAgo(parseFecha(iso)) : "–");
    const fuentes = a.sources.length ? a.sources.map((x) => `${x.label || x.id}: ${x.error ? x.error : x.synced ? "read just now" : "as last stored"}`).join(" · ") : "No task source is connected (see Connections).";
    note.innerHTML = `${esc(fuentes)}. Checked ${esc(fmtAgo(parseFecha(a.read_at)))}.${a.last_trigger ? " Last scheduled run: " + esc(when(a.last_trigger)) + "." : ""}${a.sources.length ? "" : ' <a href="#/connections">Connections</a>'}`;
    note.style.color = a.sources.some((x) => x.error) || !a.sources.length ? "var(--bad)" : "";
    $("#act-tasks", host).innerHTML = tasks.length ? `<table><thead><tr><th>Task</th><th>Source</th><th>Project</th><th>Size</th><th>State</th><th class="r">Attempts</th><th class="r">Failed in a row</th><th>Last run</th></tr></thead><tbody>${tasks.map((t) =>
      `<tr><td style="white-space:normal;min-width:240px">${esc(t.title)}${t.summary && t.state === "espera_usuario" ? `<div class="muted" style="font-size:12px;margin-top:2px">${esc(t.summary.split("\n")[0].slice(0, 140))}</div>` : ""}</td>
       <td><span class="chip">${esc(t.source || "")}</span></td>
       <td>${t.project ? `<a class="chip mono" href="#/projects/${encodeURIComponent(t.project)}">${esc(t.project)}${t.repo && t.repo !== t.project ? "·" + esc(t.repo) : ""}</a>` : t.unknown_project ? `<span class="pill bad" title="${esc(t.unknown_project)}">Unknown</span>` : '<span class="muted">None</span>'}</td>
       <td>${t.size ? `<span class="chip">${esc(t.size.toUpperCase())}</span>` : '<span class="muted">–</span>'}</td>
       <td><span class="pill ${t.awaiting ? "warn" : TASK_STATE_CLASS[t.state] || ""}">${esc(t.awaiting ? { validacion: "Ready to validate", pregunta: "Needs your answer", aprobacion: "Needs your approval" }[t.awaiting] : t.state_label)}</span></td><td class="r num">${t.attempts}</td>
       <td class="r num">${t.failures ? `<span class="pill ${t.failures >= a.max_failures ? "bad" : "warn"}">${t.failures}/${a.max_failures}</span>` : "0"}</td><td>${when(t.last_run)}</td></tr>`).join("")}</tbody></table>`
      : empty(projectId ? "No tasks for this project in the CLAUDE list" : "The CLAUDE list is empty", a.sources.length ? "Write a task in a source as <code>[project][repo] #s Do something</code>." : "");
    $("#act-runs", host).innerHTML = runs.length ? `<table><thead><tr><th>Started</th><th>Trigger</th><th>Result</th><th class="r">Cost</th><th>Projects</th><th>Last step</th></tr></thead><tbody>${runs.map((r) =>
      `<tr class="click" data-run="${esc(r.id)}"><td>${when(r.start)}</td><td>${esc(r.trigger || "")}</td><td><span class="pill ${r.state === "Succeeded" ? "ok" : r.state === "Failed" ? "bad" : "warn"}">${esc(r.state)}</span></td>
       <td class="r num">${fmtUsd(r.usd)}</td><td>${r.projects.map((x) => `<span class="chip mono">${esc(x)}</span>`).join(" ") || '<span class="muted">–</span>'}</td><td style="white-space:normal">${esc(r.last_event)}</td></tr>`).join("")}</tbody></table>`
      : empty("No runs yet", "");
    $("#act-runs", host).onclick = (ev) => { const tr = ev.target.closest("tr[data-run]"); if (tr) location.hash = "#/runs/memo_agent/" + encodeURIComponent(tr.dataset.run); };
  };
  const load = async (sync) => {
    btn.disabled = true;
    try { draw(await S.get("/projects/activity" + (sync ? "?sync=1" : ""))); }
    catch (e) { $("#act-tasks", host).innerHTML = errorBox(e, "the workspace service"); }
    finally { btn.disabled = false; }
  };
  btn.onclick = () => load(true);
  load(false);
  schedule(() => load(false));
}
