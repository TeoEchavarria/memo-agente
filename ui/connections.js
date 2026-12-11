/* Catalog / Connections: what the worker needs, whether each piece works, and a way to add the missing ones. */
"use strict";

const origenTxt = (o) => (o === "ui" ? "set here" : o === "env" ? "set in .env" : "");

async function pageConnections() {
  crumbs.innerHTML = "Catalog / Connections";
  view.innerHTML = `<h1>Connections</h1><p class="sub">What the worker needs to do its job, and whether each piece is working. Secrets you add here are stored in the workspace volume and are never shown again.</p>
    <div class="toolbar"><button class="btn icon" id="reload" aria-label="Refresh" title="Refresh">${ICON.refresh}</button><span class="muted" id="stamp"></span></div>
    <div class="panel"><div class="table-wrap" id="conn">${loading}</div></div>
    <h2 style="margin-top:24px">Task sources</h2><p class="sub">Where the agent gets work from. Each source has its own list or board: a task there becomes a request, and the result goes back to it. Memo is optional.</p>
    <div class="toolbar">${canWrite() ? `<button class="btn primary" id="add-source">${ICON.plus} Add source</button>` : ""}</div>
    <div class="panel"><div class="table-wrap" id="sources">${loading}</div></div>`;
  const q = (location.hash.split("?")[1] || "");
  if (q.includes("google=ok")) toast("Google connected");
  else if (q.includes("google=norefresh")) toast("Google did not return a refresh token. Remove the app at myaccount.google.com/permissions and connect again.");
  else if (q.includes("google=error")) toast("Google login failed. Check the client ID, secret and redirect URI.");
  const probe = async (url) => { try { const r = await fetch(url, { cache: "no-store" }); return { ok: r.ok, code: r.status, r }; } catch { return { ok: false, code: 0 }; } };
  const load = async () => {
    const [memo, beat, flags, set, mcp] = await Promise.all([probe("/api/memo/config"), probe("/files/latido"), probe("/files/conexiones.json"),
      S.get("/connections").catch(() => null), S.get("/mcp").then((r) => r.servers).catch(() => null)]);
    const w = canWrite() && set;
    const btn = (id, has) => (w ? `<button class="btn small" data-conn="${id}">${has ? "Edit" : "Add"}</button>` : "");
    let memoKind = "ok", memoLabel = "Connected", memoDetail = "Reachable.";
    if (set && !set.memo.url) { memoKind = "idle"; memoLabel = "Not connected"; memoDetail = "Add the address and token of your Memo API."; }
    else if (memo.ok) { const c = await memo.r.json(); memoDetail = c.permitido ? "Reachable. The worker is allowed to run." : "Reachable, but the worker is blocked: " + (c.motivo || "limit reached"); if (!c.permitido) memoKind = "warn"; }
    else { memoKind = "bad"; memoLabel = "Unreachable"; memoDetail = memo.code === 401 || memo.code === 403 ? "Memo rejected the token. Edit the connection and paste a valid one." : "Check the address and that Memo is up."; }
    if (set && set.memo.url) memoDetail += ` ${esc(set.memo.host)} (address ${origenTxt(set.memo.url)}, token ${set.memo.token ? origenTxt(set.memo.token) : "not set"}).`;
    const beatMs = beat.ok ? Date.parse(beat.r.headers.get("Last-Modified")) : NaN;
    const fresh = beatMs && Date.now() - beatMs < 15 * 60000;
    const f = flags.ok ? await flags.r.json() : null;
    const claudeOn = (set && set.claude.token) || (f && f.claude_sesion);
    const githubOn = (set && set.github.token) || (f && f.github_token);
    const rows = [
      ["Memo API", "HTTP API", status(memoKind, memoLabel), memoDetail, btn("memo", set && set.memo.url)],
      ["Claude session", "Subscription token", claudeOn ? status("ok", "Signed in") : status("warn", "Not signed in"), claudeOn ? (set && set.claude.token ? "A token is set here." : "Signed in from the terminal.") : "Add the token from <code>claude setup-token</code>, or sign in once from a terminal.", btn("claude", set && set.claude.token)],
      ["GitHub", "Access token", githubOn ? status("ok", "Configured") : status("warn", "Missing"), githubOn ? (set && set.github.token ? "A token is set here." : "Set in .env.") : "Optional. Lets the worker open pull requests.", btn("github", set && set.github.token)],
      ["Google (OAuth client)", "Client ID and secret", set && set.google.client ? (set.google.connected ? status("ok", "Connected") : status("warn", "Not connected")) : status("idle", "Not set"),
        set && set.google.connected ? `Signed in as ${esc(set.google.email || "your Google account")}.` : "Needed by the Google Tasks source. Create an OAuth client (Web application) in Google Cloud and register the redirect URI shown in the dialog.",
        w ? `${set && set.google.client ? `<a class="btn small primary" href="/api/settings/google/login">${set.google.connected ? "Reconnect" : "Connect"}</a> ` : ""}${btn("google", set && set.google.client)}` : ""],
      ["GitHub Projects", "Access token", set && set.ghprojects.token ? status("ok", "Configured") : githubOn ? status("idle", "Uses the GitHub token") : status("idle", "Not set"),
        "Projects v2 needs a classic token with the <code>project</code> scope (a fine-grained token cannot read a user's projects).", btn("ghprojects", set && set.ghprojects.token)],
      ["Azure DevOps", "Personal access token", set && set.azure.token ? status("ok", "Configured") : status("idle", "Not set"), "A token with Work Items read and write. Untested against a live organization.", btn("azure", set && set.azure.token)],
      ["MCP servers", "Tool servers", mcp === null ? status("idle", "Unknown") : mcp.length ? status("ok", mcp.length + " configured") : status("warn", "None"), "Gmail, Drive or your own tools for agent tasks.", `<a class="btn small" href="#/mcp">Manage</a>`],
      ["Worker", "Docker container", fresh ? status("ok", "Running") : beat.ok ? status("warn", "No heartbeat") : status("idle", "Not started"), beat.ok ? "Last heartbeat " + esc(fmtAgo(beatMs)) + "." : "Start it with <code>make up</code>.", ""],
    ];
    $("#conn").innerHTML = `<table><thead><tr><th>Name</th><th>Type</th><th>Status</th><th>Details</th><th></th></tr></thead><tbody>${rows.map((r) => `<tr><td><b>${r[0]}</b></td><td class="muted">${r[1]}</td><td>${r[2]}</td><td style="white-space:normal">${r[3]}</td><td class="r">${r[4]}</td></tr>`).join("")}</tbody></table>`;
    $("#conn").onclick = (ev) => { const b = ev.target.closest("[data-conn]"); if (b) connectionDialog(b.dataset.conn, set, load); };
    await loadSources(load, set);
    $("#stamp").textContent = stamp();
  };
  $("#reload").onclick = load;
  await load();
  schedule(load);
}

function connectionDialog(id, set, done) {
  const secret = (name, label, hint) => `<label class="field">${label}<input name="${name}" type="password" autocomplete="new-password" spellcheck="false" placeholder="${(set[id] && set[id].token) || (id === "memo" && set.memo.token) || (id === "google" && set.google.client) ? "Leave empty to keep the current one" : ""}"><span class="hint">${hint}</span></label>`;
  const uri = `${location.origin}/api/settings/google/callback`;
  const defs = {
    memo: { title: "Memo API", html: `<label class="field">Address<input name="memourl" value="${esc(set.memo.host ? "https://" + set.memo.host : "")}" placeholder="https://your-memo.example.com" autocomplete="off"></label>
      ${secret("token", "Access token", "The <code>MEMO_TOKEN</code> of your Memo API. Leave it empty if Memo needs none.")}`,
      body: (f) => ({ url: f.elements.memourl.value.trim(), token: f.elements.token.value.trim() }) },
    claude: { title: "Claude session", html: `${secret("token", "Token", "Run <code>claude setup-token</code> in a terminal and paste what it prints. It uses your Claude subscription and lasts about a year.")}`,
      body: (f) => ({ token: f.elements.token.value.trim() }) },
    github: { title: "GitHub", html: `${secret("token", "Access token", "A fine-grained token with Contents and Pull requests (read and write) and Metadata (read). Without it the worker can't open pull requests.")}`,
      body: (f) => ({ token: f.elements.token.value.trim() }) },
    ghprojects: { title: "GitHub Projects", html: `${secret("token", "Access token", "A <b>classic</b> personal access token with the <code>project</code> scope (and <code>repo</code> if the project has private issues). Or run <code>gh auth refresh -s project</code> and paste <code>gh auth token</code>. Empty uses the GitHub token above.")}`,
      body: (f) => ({ token: f.elements.token.value.trim() }) },
    azure: { title: "Azure DevOps", html: `${secret("token", "Personal access token", "Create it at dev.azure.com → User settings → Personal access tokens, with Work Items (read &amp; write).")}`,
      body: (f) => ({ token: f.elements.token.value.trim() }) },
    google: { title: "Google (OAuth client)", html: `<label class="field">Client ID<input name="cid" value="" placeholder="123456789-abc.apps.googleusercontent.com" autocomplete="off" spellcheck="false"></label>
      ${secret("secret", "Client secret", `In Google Cloud: enable the <b>Google Tasks API</b>, create an OAuth client of type <i>Web application</i> and add this authorized redirect URI: <code>${esc(uri)}</code>. Then publish the consent screen (<i>In production</i>): in <i>Testing</i> the login expires every 7 days.`)}`,
      body: (f) => ({ client_id: f.elements.cid.value.trim(), client_secret: f.elements.secret.value.trim() }) },
  }[id];
  const configured = id === "memo" ? set.memo.url === "ui" : id === "google" ? set.google.client === "ui" : set[id].token === "ui";
  openForm({
    title: defs.title, submit: "Save",
    html: defs.html,
    onSubmit: async (f, close) => { await S.put("/connections/" + id, defs.body(f)); close(); toast("Saved. The worker picks it up in a few seconds."); await done(); },
    extra: configured ? [{ label: "Remove", danger: true, onClick: async (f, close) => { await S.del("/connections/" + id); close(); toast("Removed"); await done(); } }] : [],
  });
}


/* Task sources: the lists and boards the agent reads work from. */
const SOURCE_TYPE = { memo: "Memo", google_tasks: "Google Tasks", github_projects: "GitHub Projects", azure_devops: "Azure DevOps" };
const STATE_KEYS = [["listo", "Ready (the agent's inbox)"], ["en_curso", "In progress"], ["pregunta", "Needs info"], ["revision", "In review"], ["hecho", "Done"]];

async function loadSources(reloadAll, set) {
  const host = $("#sources");
  if (!host) return;
  let data;
  try { data = await S.get("/sources"); } catch (e) { host.innerHTML = errorBox(e, "the workspace service"); return; }
  const w = canWrite();
  host.innerHTML = data.sources.length ? `<table><thead><tr><th>Source</th><th>Type</th><th>Status</th><th>Details</th><th></th></tr></thead><tbody>${data.sources.map((s) => {
    const kind = !s.connected ? "warn" : s.error ? "bad" : "ok";
    const detail = s.error ? esc(s.error) : s.type === "google_tasks" ? `${esc(s.email || "")} · list <b>${esc((s.config || {}).lista || "CLAUDE")}</b>` : s.type === "github_projects" ? `${esc(s.config.owner)} · project #${esc(s.config.numero)}` : s.type === "azure_devops" ? `${esc(s.config.organizacion)} / ${esc(s.config.proyecto)}` : "Through your Memo API";
    return `<tr><td><b class="mono">${esc(s.id)}</b></td><td>${esc(SOURCE_TYPE[s.type] || s.type)}</td><td>${status(kind, !s.connected ? "Not connected" : s.error ? "Error" : "Connected")}</td><td style="white-space:normal">${detail}${s.synced ? ` <span class="muted">· read ${esc(fmtAgo(Date.parse(s.synced.endsWith("Z") ? s.synced : s.synced + "Z")))}</span>` : ""}</td>
      <td class="r">${w ? `<button class="btn small" data-src="${esc(s.id)}">Edit</button>` : ""}</td></tr>`;
  }).join("")}</tbody></table>` : empty("No task sources yet", w ? "Add Google Tasks, a GitHub Project, Azure DevOps or Memo so the agent has somewhere to read work from." : "");
  host.onclick = (ev) => { const b = ev.target.closest("[data-src]"); if (b) sourceDialog(data, data.sources.find((x) => x.id === b.dataset.src), reloadAll); };
  const add = $("#add-source");
  if (add) add.onclick = () => sourceDialog(data, null, reloadAll);
}

function sourceDialog(data, src, done) {
  const isNew = !src;
  const cfg = src ? src.config : {};
  const states = cfg.estados || {};
  const typeFields = (tipo) => ({
    memo: '<p class="hint">Memo uses its own connection above (address and token).</p>',
    google_tasks: `<label class="field">List<input name="lista" value="${esc(cfg.lista || "CLAUDE")}" autocomplete="off"><span class="hint">The Google Tasks list the agent works from. It is created if it does not exist.</span></label>
      <label class="field">Questions list<input name="siguientes" value="${esc(cfg.siguientes || "Next Actions")}" autocomplete="off"><span class="hint">Questions and approvals also appear here as a task; answer under "--- Tu respuesta ---" and mark it done.</span></label>`,
    github_projects: `<label class="field">Owner<input name="owner" value="${esc(cfg.owner || "")}" placeholder="your-user-or-org" autocomplete="off" required></label>
      <label class="field">Project number<input name="numero" type="number" min="1" value="${esc(cfg.numero || "")}" required><span class="hint">The number in the project's URL: github.com/users/you/projects/<b>3</b>.</span></label>
      <label class="field">Owner type<select name="tipo_owner"><option value="user" ${cfg.tipo_owner !== "organization" ? "selected" : ""}>User</option><option value="organization" ${cfg.tipo_owner === "organization" ? "selected" : ""}>Organization</option></select></label>
      <label class="field">Status field<input name="campo_estado" value="${esc(cfg.campo_estado || "Status")}" autocomplete="off"></label>
      <label class="field">memo-agente project<input name="proyecto" value="${esc(cfg.proyecto || "")}" placeholder="e.g. fime" autocomplete="off"><span class="hint">Used for items without a repository (drafts): the task becomes <code>[project] ...</code>. Issues use their own repository.</span></label>
      <fieldset class="repo-row"><legend>Status values (must exist in the project)</legend>${STATE_KEYS.map(([k, l]) => `<label class="field">${l}<input name="st_${k}" value="${esc(states[k] || "")}" placeholder="${{ listo: "Ready", en_curso: "In progress", pregunta: "Needs info", revision: "In review", hecho: "Done" }[k]}" autocomplete="off"></label>`).join("")}</fieldset>
      <p class="hint">Each issue's repository becomes <code>[project][repo]</code> automatically when it belongs to a registered project.</p>`,
    azure_devops: `<label class="field">Organization<input name="organizacion" value="${esc(cfg.organizacion || "")}" autocomplete="off" required></label>
      <label class="field">Project<input name="proyecto" value="${esc(cfg.proyecto || "")}" autocomplete="off" required></label>
      <label class="field">memo-agente project<input name="proyecto_agente" value="${esc(cfg.proyecto_agente || "")}" placeholder="e.g. fime" autocomplete="off"><span class="hint">The project id in Projects. A work item tagged <code>repo:backend</code> becomes <code>[fime][backend]</code>.</span></label>
      <label class="field">Default repo alias<input name="repo_defecto" value="${esc(cfg.repo_defecto || "")}" autocomplete="off"></label>
      <fieldset class="repo-row"><legend>State names of your process (an empty one does not move the item)</legend>${STATE_KEYS.map(([k, l]) => `<label class="field">${l}<input name="st_${k}" value="${esc(states[k] || "")}" placeholder="${{ listo: "To Do", en_curso: "Doing", pregunta: "", revision: "", hecho: "Done" }[k]}" autocomplete="off"></label>`).join("")}</fieldset>
      <p class="hint">Not yet tested against a live Azure DevOps organization.</p>`,
  })[tipo] || "";
  const f = openForm({
    title: isNew ? "Add task source" : `Source: ${src.id}`, wide: true, submit: "Save source",
    html: `<fieldset ${canWrite() ? "" : "disabled"}>
      ${isNew ? `<label class="field">Type<select name="tipo">${data.types.map((t) => `<option value="${t}">${esc(SOURCE_TYPE[t] || t)}</option>`).join("")}</select></label>
      <label class="field">Id<input name="sid" required maxlength="15" pattern="[a-z][a-z0-9]*" placeholder="google" autocomplete="off"><span class="hint">Lowercase letters and digits. It prefixes the task ids.</span></label>` : ""}
      <div id="src-fields">${typeFields(src ? src.type : data.types.includes("google_tasks") ? "google_tasks" : data.types[0])}</div></fieldset>`,
    onSubmit: canWrite() ? async (form, close) => {
      const tipo = isNew ? form.elements.tipo.value : src.type;
      const body = { tipo };
      form.querySelectorAll("#src-fields [name]").forEach((el) => { if (!el.name.startsWith("st_") && el.value.trim() !== "") body[el.name] = el.value.trim(); });
      const est = {};
      form.querySelectorAll('#src-fields [name^="st_"]').forEach((el) => { if (el.value.trim()) est[el.name.slice(3)] = el.value.trim(); });
      if (Object.keys(est).length) body.estados = est;
      await S.put("/sources/" + encodeURIComponent(isNew ? form.elements.sid.value.trim() : src.id), body);
      close(); toast("Source saved. The worker picks it up in a few seconds."); await done();
    } : null,
    extra: src && canWrite() ? [{ label: "Remove", danger: true, onClick: async (fm, close) => { await S.del("/sources/" + encodeURIComponent(src.id)); close(); toast("Source removed"); await done(); } }] : [],
  });
  if (isNew) {
    const sel = f.dlg.querySelector('[name="tipo"]'), id = f.dlg.querySelector('[name="sid"]');
    const sync = () => { $("#src-fields", f.dlg).innerHTML = typeFields(sel.value); if (!id.value || Object.keys(SOURCE_TYPE).some((t) => id.dataset.auto === t)) { id.value = { google_tasks: "google", github_projects: "gh", azure_devops: "ado", memo: "memo" }[sel.value]; id.dataset.auto = sel.value; } };
    sel.value = data.types.includes("google_tasks") ? "google_tasks" : data.types[0];
    sel.onchange = sync;
    sync();
  }
}
