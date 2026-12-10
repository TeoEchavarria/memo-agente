/* MCP servers: the tools agent tasks can reach (Gmail, Drive, your own). Values of env vars and headers are write-only. */
"use strict";

async function pageMcp(query) {
  crumbs.innerHTML = "Agent / MCP servers";
  view.innerHTML = `<h1>MCP servers</h1><p class="sub">Servers that give agent tasks extra tools. A task only loads the servers you pick for it, and only their read-only tools unless a job is approved to act.</p>
    ${canWrite() ? `<div class="warnbox">A command server runs inside the worker container with its secrets. Only add servers you trust.</div>` : ""}
    <div class="toolbar">${canWrite() ? `<button class="btn primary" id="add">${ICON.plus} Add server</button>` : ""}</div>
    <div class="panel"><div class="table-wrap" id="grid">${loading}</div></div>`;
  let servers = [];
  const draw = () => {
    $("#grid").innerHTML = servers.length ? `<table><thead><tr><th>Name</th><th>Type</th><th>Command or URL</th><th>Read-only tools</th><th>Used by</th></tr></thead><tbody>${servers.map((s) =>
      `<tr class="click" data-name="${esc(s.name)}"><td><b class="mono">${esc(s.name)}</b></td><td>${esc(s.type === "stdio" ? "Command" : s.type.toUpperCase())}</td>
        <td class="trunc mono">${esc(s.type === "stdio" ? [s.command, ...s.args].join(" ") : s.url)}</td>
        <td style="white-space:normal">${s.read_tools.length ? s.read_tools.map((t) => `<span class="chip">${esc(t)}</span>`).join(" ") : '<span class="muted">None. Every call needs approval.</span>'}</td>
        <td>${s.used_by.length ? s.used_by.map(esc).join(", ") : '<span class="muted">No job</span>'}</td></tr>`).join("")}</tbody></table>`
      : empty("No MCP servers yet", canWrite() ? "Add one to give tasks access to Gmail, Drive or your own tools." : "");
    $("#grid").onclick = (ev) => { const tr = ev.target.closest("tr[data-name]"); if (tr) mcpDialog(servers.find((s) => s.name === tr.dataset.name), reload); };
  };
  const reload = async () => { servers = (await S.get("/mcp")).servers; draw(); };
  try { await reload(); } catch (e) { $("#grid").innerHTML = errorBox(e, "the workspace service"); }
  const add = $("#add");
  if (add) add.onclick = () => mcpDialog(null, reload);
  if (query === "new" && canWrite()) mcpDialog(null, reload);
}

function mcpDialog(s, done) {
  const isNew = !s;
  const kv = (label, name, keys) => `<div class="field">${label}<div class="kvs" data-kv="${name}">${keys.map((k) => kvRow(k, true)).join("")}</div><button type="button" class="btn small" data-addkv="${name}">${ICON.plus} Add</button></div>`;
  const rows = (name) => [...document.querySelectorAll(`dialog [data-kv="${name}"] .kvrow`)].map((r) => [$("[data-k]", r).value.trim(), $("[data-v]", r).value]).filter(([k]) => k);
  const dlg = openForm({
    title: isNew ? "Add MCP server" : `MCP server: ${s.name}`, wide: true, submit: "Save server",
    html: `<fieldset ${canWrite() ? "" : "disabled"}>
      <label class="field">Name<input name="srvname" value="${esc(s ? s.name : "")}" ${isNew ? "" : "disabled"} required maxlength="63" pattern="[a-z0-9][a-z0-9\\-]*" placeholder="gmail" autocomplete="off"></label>
      <label class="field">Type<select name="type"><option value="stdio" ${s && s.type === "stdio" ? "selected" : ""}>Command (runs in the container)</option><option value="http" ${s && s.type === "http" ? "selected" : ""}>HTTP URL</option><option value="sse" ${s && s.type === "sse" ? "selected" : ""}>SSE URL</option></select></label>
      <div data-for="stdio"><label class="field">Command<input name="command" value="${esc(s ? s.command : "")}" placeholder="npx" autocomplete="off"></label>
        <label class="field">Arguments<input name="args" value="${esc(s ? s.args.join(" ") : "")}" placeholder="-y @modelcontextprotocol/server-everything" autocomplete="off"></label>
        ${kv("Environment variables <span class='hint'>(values stay hidden; leave one empty to keep it)</span>", "env", s ? s.env_keys : [])}</div>
      <div data-for="url"><label class="field">URL<input name="url" value="${esc(s ? s.url : "")}" placeholder="https://example.com/mcp" autocomplete="off"></label>
        ${kv("Headers <span class='hint'>(values stay hidden; leave one empty to keep it)</span>", "headers", s ? s.header_keys : [])}</div>
      <label class="field">Read-only tools<textarea name="tools" rows="3" class="code" placeholder="search_threads, get_thread">${esc(s ? s.read_tools.join(", ") : "")}</textarea><span class="hint">Tool names agent tasks may call without approval, separated by commas. Leave empty to allow none.</span></label></fieldset>`,
    onSubmit: canWrite() ? async (f, close) => {
      const name = isNew ? f.elements.srvname.value.trim() : s.name;
      if (!/^[a-z0-9][a-z0-9-]{0,62}$/.test(name)) throw new Error("Use lowercase letters, digits and '-' for the name.");
      const type = f.elements.type.value;
      const server = type === "stdio"
        ? { command: f.elements.command.value.trim(), args: f.elements.args.value.trim() ? f.elements.args.value.trim().split(/\s+/) : [], env: Object.fromEntries(rows("env")) }
        : { type, url: f.elements.url.value.trim(), headers: Object.fromEntries(rows("headers")) };
      const tools = f.elements.tools.value.split(/[\s,]+/).filter(Boolean);
      await S.put("/mcp/" + encodeURIComponent(name), { server, read_tools: tools });
      close(); toast("Server saved"); await done();
    } : undefined,
    extra: !isNew && canWrite() ? [{ label: "Remove server", danger: true, onClick: async (f, close) => { await S.del("/mcp/" + encodeURIComponent(s.name)); close(); toast("Server removed"); await done(); } }] : [],
  });
  const d = dlg.dlg, f = $("form", d);
  const sync = () => { const t = f.elements.type.value; d.querySelectorAll("[data-for]").forEach((x) => { x.hidden = x.dataset.for !== (t === "stdio" ? "stdio" : "url"); }); };
  f.elements.type.addEventListener("change", sync);
  sync();
  d.addEventListener("click", (ev) => {
    const add = ev.target.closest("[data-addkv]");
    if (add) { $(`[data-kv="${add.dataset.addkv}"]`, d).insertAdjacentHTML("beforeend", kvRow("", false)); return; }
    const rm = ev.target.closest("[data-rmkv]");
    if (rm) rm.closest(".kvrow").remove();
  });
}
const kvRow = (key, existing) => `<div class="kvrow"><input data-k value="${esc(key)}" ${existing ? "readonly" : ""} placeholder="NAME" aria-label="Name" autocomplete="off"><input data-v type="password" placeholder="${existing ? "unchanged" : "value"}" aria-label="Value" autocomplete="new-password"><button type="button" class="btn icon" data-rmkv aria-label="Remove">×</button></div>`;
