/* Catalog / Connections: what the worker needs, whether each piece works, and a way to add the missing ones. */
"use strict";

const origenTxt = (o) => (o === "ui" ? "set here" : o === "env" ? "set in .env" : "");

async function pageConnections() {
  crumbs.innerHTML = "Catalog / Connections";
  view.innerHTML = `<h1>Connections</h1><p class="sub">What the worker needs to do its job, and whether each piece is working. Secrets you add here are stored in the workspace volume and are never shown again.</p>
    <div class="toolbar"><button class="btn icon" id="reload" aria-label="Refresh" title="Refresh">${ICON.refresh}</button><span class="muted" id="stamp"></span></div>
    <div class="panel"><div class="table-wrap" id="conn">${loading}</div></div>`;
  const probe = async (url) => { try { const r = await fetch(url, { cache: "no-store" }); return { ok: r.ok, code: r.status, r }; } catch { return { ok: false, code: 0 }; } };
  const load = async () => {
    const [memo, ml, beat, flags, set, mcp] = await Promise.all([probe("/api/memo/config"), probe("/api/mlflow/health"), probe("/files/latido"), probe("/files/conexiones.json"),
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
      ["MCP servers", "Tool servers", mcp === null ? status("idle", "Unknown") : mcp.length ? status("ok", mcp.length + " configured") : status("warn", "None"), "Gmail, Drive or your own tools for agent tasks.", `<a class="btn small" href="#/mcp">Manage</a>`],
      ["MLflow", "Tracking server", ml.ok ? status("ok", "Connected") : status("bad", "Unreachable"), ml.ok ? "Stores every model call." : "Start it with <code>make obs</code>.", ""],
      ["Worker", "Docker container", fresh ? status("ok", "Running") : beat.ok ? status("warn", "No heartbeat") : status("idle", "Not started"), beat.ok ? "Last heartbeat " + esc(fmtAgo(beatMs)) + "." : "Start it with <code>make up</code>.", ""],
    ];
    $("#conn").innerHTML = `<table><thead><tr><th>Name</th><th>Type</th><th>Status</th><th>Details</th><th></th></tr></thead><tbody>${rows.map((r) => `<tr><td><b>${r[0]}</b></td><td class="muted">${r[1]}</td><td>${r[2]}</td><td style="white-space:normal">${r[3]}</td><td class="r">${r[4]}</td></tr>`).join("")}</tbody></table>`;
    $("#conn").onclick = (ev) => { const b = ev.target.closest("[data-conn]"); if (b) connectionDialog(b.dataset.conn, set, load); };
    $("#stamp").textContent = stamp();
  };
  $("#reload").onclick = load;
  await load();
  schedule(load);
}

function connectionDialog(id, set, done) {
  const secret = (name, label, hint) => `<label class="field">${label}<input name="${name}" type="password" autocomplete="new-password" spellcheck="false" placeholder="${set[id].token || (id === "memo" && set.memo.token) ? "Leave empty to keep the current one" : ""}"><span class="hint">${hint}</span></label>`;
  const defs = {
    memo: { title: "Memo API", html: `<label class="field">Address<input name="memourl" value="${esc(set.memo.host ? "https://" + set.memo.host : "")}" placeholder="https://your-memo.example.com" autocomplete="off"></label>
      ${secret("token", "Access token", "The <code>MEMO_TOKEN</code> of your Memo API. Leave it empty if Memo needs none.")}`,
      body: (f) => ({ url: f.elements.memourl.value.trim(), token: f.elements.token.value.trim() }) },
    claude: { title: "Claude session", html: `${secret("token", "Token", "Run <code>claude setup-token</code> in a terminal and paste what it prints. It uses your Claude subscription and lasts about a year.")}`,
      body: (f) => ({ token: f.elements.token.value.trim() }) },
    github: { title: "GitHub", html: `${secret("token", "Access token", "A fine-grained token with Contents and Pull requests (read and write) and Metadata (read). Without it the worker can't open pull requests.")}`,
      body: (f) => ({ token: f.elements.token.value.trim() }) },
  }[id];
  const configured = id === "memo" ? set.memo.url === "ui" : set[id].token === "ui";
  openForm({
    title: defs.title, submit: "Save",
    html: defs.html,
    onSubmit: async (f, close) => { await S.put("/connections/" + id, defs.body(f)); close(); toast("Saved. The worker picks it up in a few seconds."); await done(); },
    extra: configured ? [{ label: "Remove", danger: true, onClick: async (f, close) => { await S.del("/connections/" + id); close(); toast("Removed"); await done(); } }] : [],
  });
}
