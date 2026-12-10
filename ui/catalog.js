/* Catalog: explorer tree, landing, and pages for catalogs, schemas, volumes (files) and tables, with full CRUD.
   Objects are real: volumes are folders under /Volumes/<catalog>/<schema>/<volume> that jobs can read and write;
   tables are defined over a .csv/.json/.jsonl file of a volume. System objects (schema `agent`) are read-only. */
"use strict";

const treeOpen = new Set();
let treeQ = "", TREE = [];
const typeOf = (v) => v === null || v === undefined ? "string" : typeof v === "number" ? (Number.isInteger(v) ? "bigint" : "double") : typeof v === "boolean" ? "boolean" : /^\d{4}-\d{2}-\d{2}T/.test(v) ? "timestamp" : "string";
const cell = (v) => { if (v === null || v === undefined) return '<span class="muted">null</span>'; const s = typeof v === "object" ? JSON.stringify(v) : String(v); return esc(s.length > 80 ? s.slice(0, 80) + "…" : s); };
const hrefOf = { catalog: (f) => `#/catalog/catalog/${f}`, schema: (f) => `#/catalog/schema/${f}`, volume: (f) => `#/catalog/volume/${f}`, table: (f) => `#/catalog/table/${f}` };
const KIND_ICON2 = { catalog: ICON.catalog, schema: ICON.schema, volume: ICON.volume, table: ICON.table };
const KIND_NAME = { catalog: "Catalog", schema: "Schema", volume: "Volume", table: "Table" };
const volPath = (full) => "/Volumes/" + full.split(".").join("/");
const encQ = (o) => Object.entries(o).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");

async function loadTree() { TREE = (await S.get("/catalog/tree")).catalogs; return TREE; }
const findCatalog = (c) => TREE.find((x) => x.name === c);
const findSchema = (c, s) => (findCatalog(c)?.schemas || []).find((x) => x.name === s);

/* ---------- tree ---------- */
function treeHtml(active) {
  const q = treeQ.trim().toLowerCase();
  const match = (l) => !q || l.toLowerCase().includes(q);
  const node = (id, icon, label, { href, lvl = 0, kids = null, sel = false, sys = false } = {}) => {
    const open = q ? true : treeOpen.has(id);
    const lead = kids !== null ? `<span class="chev-btn" data-toggle="${id}" role="button" aria-label="Toggle">${ICON.chev.replace("<svg", `<svg class="chev ${open ? "open" : ""}"`)}</span>` : '<span class="sp"></span>';
    const inner = `${lead}${icon}<span>${esc(label)}</span>${sys ? '<span class="sys">system</span>' : ""}`;
    const row = href ? `<a class="tnode ${sel ? "sel" : ""}" style="padding-left:${6 + lvl * 16}px" href="${href}">${inner}</a>` : `<div class="tnode" style="padding-left:${6 + lvl * 16}px" data-toggle="${id}">${inner}</div>`;
    return row + (kids !== null && open ? kids : "");
  };
  const schema = (c, s) => {
    const tb = s.tables.filter((t) => match(t.name)).map((t) => node(`tb:${c.name}.${s.name}.${t.name}`, ICON.table, t.name, { href: hrefOf.table(`${c.name}.${s.name}.${t.name}`), lvl: 4, sel: active === `table:${c.name}.${s.name}.${t.name}` })).join("");
    const vo = s.volumes.filter((v) => match(v.name)).map((v) => node(`vo:${c.name}.${s.name}.${v.name}`, ICON.volume, v.name, { href: hrefOf.volume(`${c.name}.${s.name}.${v.name}`), lvl: 4, sel: active === `volume:${c.name}.${s.name}.${v.name}` })).join("");
    const kids = (s.tables.length || !s.system ? node(`t:${c.name}.${s.name}`, "", `Tables (${s.tables.length})`, { lvl: 3, kids: tb }) : "") + node(`v:${c.name}.${s.name}`, "", `Volumes (${s.volumes.length})`, { lvl: 3, kids: vo });
    return node(`s:${c.name}.${s.name}`, ICON.schema, s.name, { href: hrefOf.schema(`${c.name}.${s.name}`), lvl: 2, kids, sel: active === `schema:${c.name}.${s.name}`, sys: s.system });
  };
  return `<div class="hd"><span>Catalog</span><span class="tools"><button class="icon-btn" id="tree-refresh" aria-label="Refresh" title="Refresh">${ICON.refresh}</button>${canWrite() ? `<button class="icon-btn" id="tree-add" aria-label="Create catalog" title="Create catalog">${ICON.plus}</button>` : ""}</span></div>
    <div class="search"><input type="search" id="tree-q" placeholder="Type to search" value="${esc(treeQ)}" aria-label="Search the catalog"></div>
    ${node("org", "", "My organization", { kids: TREE.map((c) => node(`c:${c.name}`, ICON.catalog, c.name, { href: hrefOf.catalog(c.name), lvl: 1, kids: c.schemas.map((s) => schema(c, s)).join(""), sel: active === `catalog:${c.name}` })).join("") })}`;
}

function drawShell(active, html) {
  ["org"].forEach((x) => treeOpen.add(x));
  const m = /^(?:catalog|schema|volume|table):(.+)$/.exec(active || "");
  if (m) { const p = m[1].split("."); treeOpen.add("c:" + p[0]); if (p[1]) { treeOpen.add(`s:${p[0]}.${p[1]}`); treeOpen.add(`t:${p[0]}.${p[1]}`); treeOpen.add(`v:${p[0]}.${p[1]}`); } }
  view.innerHTML = `<div class="catalog"><aside class="cat-tree" id="tree">${treeHtml(active)}</aside><section class="cat-main" id="cat-main">${html}</section></div>`;
  const tree = $("#tree");
  const bind = () => {
    const q = $("#tree-q", tree);
    q.oninput = (ev) => { treeQ = ev.target.value; tree.innerHTML = treeHtml(active); bind(); const n = $("#tree-q", tree); n.focus(); n.setSelectionRange(treeQ.length, treeQ.length); };
    $("#tree-refresh", tree).onclick = () => route();
    const add = $("#tree-add", tree);
    if (add) add.onclick = () => createObjectDialog("catalog", "");
  };
  tree.onclick = (ev) => {
    const t = ev.target.closest("[data-toggle]");
    if (t && (!ev.target.closest("a") || ev.target.closest(".chev-btn"))) { ev.preventDefault(); const id = t.dataset.toggle; treeOpen.has(id) ? treeOpen.delete(id) : treeOpen.add(id); tree.innerHTML = treeHtml(active); bind(); }
  };
  bind();
  return $("#cat-main");
}

/* ---------- dialogs: create / rename / delete / description ---------- */
const CHILD = { catalog: [["schema", "Schema"]], schema: [["volume", "Volume"], ["table", "Table"]], volume: [], table: [] };
async function volumeFiles(vol) {
  const out = [];
  const walk = async (sub, depth) => {
    let items = [];
    try { items = (await S.get(`/catalog/file?${encQ({ volume: vol, path: sub })}`)).items; } catch { return; }
    for (const it of items) {
      const p = sub ? sub + "/" + it.name : it.name;
      if (it.type === "directory" && depth < 3) await walk(p, depth + 1);
      else if (/\.(csv|json|jsonl)$/i.test(it.name)) out.push(p);
    }
  };
  await walk("", 0);
  return out;
}

async function createObjectDialog(kind, parent) {
  const isTable = kind === "table";
  let vols = [];
  if (isTable) { const [c, s] = parent.split("."); vols = TREE.flatMap((cc) => cc.schemas.flatMap((ss) => ss.volumes.map((v) => `${cc.name}.${ss.name}.${v.name}`))).filter((v) => !/^memo_agente\.agent\./.test(v)); }
  const dlg = openForm({
    title: `Create ${KIND_NAME[kind].toLowerCase()}`, submit: "Create", wide: isTable,
    html: `${parent ? `<p class="hint" style="margin-top:0">In <b>${esc(parent)}</b></p>` : ""}
      <label class="field">Name<input name="name" required maxlength="63" pattern="[a-z][a-z0-9_]*" placeholder="${kind === "table" ? "costs" : "analytics"}" autocomplete="off"><span class="hint">Lowercase letters, digits and <code>_</code>, starting with a letter.</span></label>
      <label class="field">Description<input name="comment" maxlength="500" autocomplete="off"></label>
      ${isTable ? `<div class="two"><label class="field">Volume<select name="vol">${vols.map((v) => `<option>${esc(v)}</option>`).join("") || "<option value=''>No volumes yet</option>"}</select></label>
        <label class="field">File<select name="file"><option value="">Loading files…</option></select></label></div><p class="hint">The first row of a CSV is the header. JSON files must be a list of objects; JSONL has one object per line.</p>` : ""}`,
    onSubmit: async (f, close) => {
      const body = { kind, parent, name: f.elements.name.value.trim(), comment: f.elements.comment.value.trim() };
      if (isTable) { if (!f.elements.file.value) throw new Error("Pick the file the table reads."); body.source = volPath(f.elements.vol.value) + "/" + f.elements.file.value; }
      const r = await S.post("/catalog/objects", body);
      close(); toast(`${KIND_NAME[kind]} created`); await loadTree(); location.hash = hrefOf[kind](r.name);
      if (location.hash === hrefOf[kind](r.name)) route();
    },
  });
  if (isTable) {
    const f = $("form", dlg.dlg);
    const fill = async () => { const sel = f.elements.file; sel.innerHTML = "<option value=''>Loading files…</option>"; if (!f.elements.vol.value) { sel.innerHTML = "<option value=''>No files</option>"; return; } const files = await volumeFiles(f.elements.vol.value); sel.innerHTML = files.length ? files.map((x) => `<option>${esc(x)}</option>`).join("") : "<option value=''>No .csv, .json or .jsonl files in this volume</option>"; };
    f.elements.vol.addEventListener("change", fill);
    fill();
  }
}

function renameDialog(kind, full, after) {
  const cur = full.split(".").pop();
  openForm({
    title: `Rename ${KIND_NAME[kind].toLowerCase()}`, submit: "Rename",
    html: `<label class="field">New name<input name="name" value="${esc(cur)}" required maxlength="63" pattern="[a-z][a-z0-9_]*" autocomplete="off"><span class="hint">${kind === "volume" ? "Tables that read files of this volume follow the new name." : kind === "table" ? "" : "Everything inside moves with it, and tables keep working."}</span></label>`,
    onSubmit: async (f, close) => { const r = await S.patch(`/catalog/objects/${kind}/${full}`, { name: f.elements.name.value.trim() }); close(); toast("Renamed"); await loadTree(); location.hash = hrefOf[kind](r.name); if (after) after(r.name); },
  });
}

function deleteDialog(kind, full) {
  const name = full.split(".").pop();
  const finish = async (confirm) => { await S.del(`/catalog/objects/${kind}/${full}` + (confirm ? "?confirm=" + encodeURIComponent(confirm) : "")); toast(`${KIND_NAME[kind]} deleted`); await loadTree(); location.hash = kind === "catalog" ? "#/catalog" : hrefOf[{ schema: "catalog", volume: "schema", table: "schema" }[kind]](full.split(".").slice(0, -1).join(".")); };
  openForm({
    title: `Delete ${KIND_NAME[kind].toLowerCase()}`, submit: "Delete",
    html: `<p style="margin-top:0">Delete <b>${esc(full)}</b>? ${kind === "volume" ? "Its files are deleted too." : kind === "table" ? "The file it reads is not touched." : "Everything inside is deleted."} This can't be undone.</p><div id="typed" hidden><label class="field">Type <b>${esc(name)}</b> to confirm<input name="typed" autocomplete="off"></label></div>`,
    onSubmit: async (f, close) => {
      const typed = f.elements.typed.value.trim();
      try { await finish(typed); close(); } catch (e) { if (/Type its name/.test(e.message)) { $("#typed", f).hidden = false; f.elements.typed.focus(); throw new Error(`It has contents. Type "${name}" and press Delete again.`); } throw e; }
    },
  });
}

function descDialog(kind, full, current, after) {
  openForm({ title: "Description", html: `<label class="field">Description<textarea name="d" rows="4" maxlength="500">${esc(current)}</textarea></label>`,
    onSubmit: async (f, close) => { await S.patch(`/catalog/objects/${kind}/${full}`, { comment: f.elements.d.value.trim() }); close(); toast("Description saved"); await loadTree(); after(); } });
}

/* ---------- common page pieces ---------- */
function objHeader(kind, full, obj, extraTools = "") {
  const name = full.split(".").pop(), locked = obj.system || obj.protected;
  const why = obj.protected ? "The default catalog can't be changed." : "System objects are read-only.";
  return `<div class="page-head"><span class="icon-box">${KIND_ICON2[kind]}</span><h1>${esc(name)}</h1>${obj.system ? '<span class="system-tag">System</span>' : ""}<button class="icon-btn" data-copy="${esc(full)}" aria-label="Copy full name" title="Copy full name">${ICON.copy}</button>${starBtn(`${kind}:${full}`)}
    <div class="tools">${canWrite() ? `<button class="icon-btn" id="obj-more" aria-label="More">${ICON.kebab}</button>${CHILD[kind].length ? `<button class="btn primary" id="obj-create">Create ${ICON.caret}</button>` : ""}` : ""}${extraTools}</div></div>`;
}
function bindHeader(kind, full, obj, reload) {
  const locked = obj.system || obj.protected, why = obj.protected ? "The default catalog can't be changed." : "System objects are read-only.";
  const more = $("#obj-more");
  if (more) more.onclick = () => openMenu(more, [
    { label: "Rename", icon: ICON.pencil, onClick: () => renameDialog(kind, full, reload), ...(locked ? { disabled: why } : {}) },
    { label: "Delete", icon: ICON.trash, danger: true, onClick: () => deleteDialog(kind, full), ...(locked ? { disabled: why } : {}) },
  ]);
  const cr = $("#obj-create");
  if (cr) cr.onclick = () => openMenu(cr, CHILD[kind].map(([k, l]) => ({ label: l, icon: KIND_ICON2[k], onClick: () => createObjectDialog(k, full), ...(obj.system && kind === "schema" ? { disabled: why } : {}) })));
}
function descBlock(kind, full, obj) {
  const locked = obj.system || obj.protected && false;
  return `<div class="desc-block"><h2>Description ${canWrite() && !obj.system ? `<button class="icon-btn" id="edit-desc" aria-label="Edit description">${ICON.pencil}</button>` : ""}</h2><p style="margin:0">${obj.comment ? esc(obj.comment) : '<span class="muted">No description.</span>'}</p></div>`;
}
const tabsHtml = (base, tabs, active) => `<div class="tabs" role="tablist">${tabs.map(([v, l]) => `<a href="${base}${v === "overview" ? "" : "/" + v}" ${v === active ? 'aria-current="page"' : ""}>${l}</a>`).join("")}</div>`;
const permsHtml = () => `<div class="panel"><div class="table-wrap"><table><thead><tr><th>Principal</th><th>Privileges</th></tr></thead><tbody>
  <tr><td><span class="status idle" style="color:var(--text)">${ICON.person}memo-agente (workspace owner)</span></td><td><span class="chip">ALL PRIVILEGES</span></td></tr>
  <tr><td><span class="status idle" style="color:var(--text)">${ICON.person}Jobs and scripts of this worker</span></td><td><span class="chip">READ VOLUME</span> <span class="chip">WRITE VOLUME</span></td></tr></tbody></table></div></div>
  <p class="hint" style="margin-top:12px">This workspace has no users or roles. Whoever can open it manages everything here; permissions can't be edited.</p>`;
const aboutHtml = (obj, extra = "") => `<div class="about"><span>Owner</span><span>${obj.system ? "System user" : "memo-agente"}</span>${obj.created ? `<span>Created</span><span>${esc(new Date(obj.created).toLocaleString("en-US"))}</span>` : ""}${extra}</div>`;
const entryRows = (rows, emptyMsg) => rows.length ? `<div class="panel flat"><table><thead><tr><th>Name</th><th>Last viewed</th><th>Type</th></tr></thead><tbody>${rows.map((e) => {
  const r = recents.all().find((x) => x.id === e.id);
  return `<tr><td><div class="name-cell"><span class="icon-box">${KIND_ICON2[e.kind]}</span><div><a href="${e.href}">${esc(e.name)}</a>${e.system ? ' <span class="system-tag">System</span>' : ""}<small>${esc(e.path)}</small></div></div></td><td class="muted">${r ? esc(fmtAgo(r.t)) : "—"}</td><td>${KIND_NAME[e.kind]}</td></tr>`;
}).join("")}</tbody></table></div>` : empty(emptyMsg, "");
const entriesOf = (cat = null, sch = null) => {
  const out = [];
  for (const c of TREE) {
    if (cat && c.name !== cat) continue;
    if (!cat) out.push({ id: `catalog:${c.name}`, kind: "catalog", name: c.name, path: "My organization", href: hrefOf.catalog(c.name) });
    for (const s of c.schemas) {
      if (sch && s.name !== sch) continue;
      if (!sch) out.push({ id: `schema:${c.name}.${s.name}`, kind: "schema", name: s.name, path: c.name, system: s.system, href: hrefOf.schema(`${c.name}.${s.name}`) });
      s.tables.forEach((t) => out.push({ id: `table:${c.name}.${s.name}.${t.name}`, kind: "table", name: t.name, path: `${c.name}.${s.name}`, href: hrefOf.table(`${c.name}.${s.name}.${t.name}`) }));
      s.volumes.forEach((v) => out.push({ id: `volume:${c.name}.${s.name}.${v.name}`, kind: "volume", name: v.name, path: `${c.name}.${s.name}`, system: s.system, href: hrefOf.volume(`${c.name}.${s.name}.${v.name}`) }));
    }
  }
  return out;
};

/* ---------- router ---------- */
async function pageCatalog(parts, query) {
  crumbs.innerHTML = "";
  try { await loadTree(); } catch (e) { view.innerHTML = errorBox(e, "the workspace service"); return; }
  const [kind, a, ...rest] = parts;
  if (kind === "catalog" && a) return pageObject("catalog", a, rest[0]);
  if (kind === "schema" && a) return pageObject("schema", a, rest[0]);
  if (kind === "volume" && a) return pageVolume(a, rest, query === "file");
  if (kind === "table" && a) return pageTable(a, rest[0]);
  return pageLanding();
}

function pageLanding() {
  const state = { tab: store.get("memo.catTab", "suggested"), q: "" };
  const main = drawShell("", `<div class="page-head"><span class="icon-box">${ICON.catalog}</span><h1>Catalog</h1><div class="tools">${canWrite() ? `<button class="btn primary" id="new-cat">Create catalog</button>` : ""}</div></div>
    <div class="toolbar" style="justify-content:space-between"><div class="seg pill-seg" id="cat-seg"></div><input type="search" id="cat-q" placeholder="Filter" aria-label="Filter" style="min-width:260px"></div><div id="cat-list"></div>`);
  const draw = () => {
    $("#cat-seg", main).innerHTML = [["suggested", ICON.bolt, "Suggested"], ["favs", ICON.star, "Favorites"], ["recents", ICON.refresh, "Recents"]].map(([v, ic, l]) => `<button type="button" data-v="${v}" aria-pressed="${state.tab === v}">${ic}${l}</button>`).join("");
    const q = state.q.trim().toLowerCase();
    let rows = entriesOf();
    if (state.tab === "favs") rows = rows.filter((e) => favs.has(e.id));
    if (state.tab === "recents") { const ids = recents.all().map((r) => r.id); rows = ids.map((id) => rows.find((e) => e.id === id)).filter(Boolean); }
    if (q) rows = rows.filter((e) => e.name.toLowerCase().includes(q) || e.path.toLowerCase().includes(q));
    $("#cat-list", main).innerHTML = entryRows(rows, state.tab === "favs" ? "No favorites yet. Star an object to find it here." : state.tab === "recents" ? "Nothing viewed yet." : "Nothing matches.");
  };
  $("#cat-seg", main).onclick = (ev) => { const b = ev.target.closest("button"); if (b) { state.tab = b.dataset.v; store.set("memo.catTab", state.tab); draw(); } };
  $("#cat-q", main).oninput = (ev) => { state.q = ev.target.value; draw(); };
  const nc = $("#new-cat", main);
  if (nc) nc.onclick = () => createObjectDialog("catalog", "");
  draw();
}

/* ---------- catalog and schema pages ---------- */
async function pageObject(kind, full, tab) {
  tab = ["details", "permissions"].includes(tab) ? tab : "overview";
  const parts = full.split(".");
  const c = findCatalog(parts[0]), s = kind === "schema" ? findSchema(parts[0], parts[1]) : null;
  if (!c || (kind === "schema" && !s)) { drawShell("", empty("Not found", `<a href="#/catalog">Back to the catalog</a>`)); return; }
  let obj;
  try { obj = await S.get(`/catalog/objects/${kind}/${full}`); } catch (e) { drawShell("", errorBox(e, "the catalog")); return; }
  recents.add(`${kind}:${full}`);
  const base = `#/catalog/${kind}/${full}`;
  const crumbsH = crumb([`<a href="#/catalog">Catalog Explorer</a>`, ...(kind === "schema" ? [`<a href="${hrefOf.catalog(parts[0])}">${esc(parts[0])}</a>`] : [])]);
  const reload = () => route();
  let body = "";
  if (tab === "overview") {
    const rows = kind === "catalog" ? entriesOf(full).filter((e) => e.kind === "schema") : entriesOf(parts[0], parts[1]).filter((e) => e.kind !== "schema");
    body = `<div class="grid-2"><div>${descBlock(kind, full, obj)}<h2>${kind === "catalog" ? "Schemas" : "Contents"}</h2>${entryRows(rows, kind === "catalog" ? "No schemas yet. Use Create → Schema." : "Nothing here yet. Use Create → Volume or Table.")}</div>
      <div><h2>About this ${kind}</h2>${aboutHtml(obj)}</div></div>`;
  } else if (tab === "details") {
    body = `<div class="panel"><div class="kv"><div class="k">Full name</div><div class="mono">${esc(full)}</div><div class="k">Type</div><div>${KIND_NAME[kind]}</div><div class="k">Owner</div><div>${obj.system ? "System user" : "memo-agente"}</div>
      ${obj.created ? `<div class="k">Created</div><div>${esc(new Date(obj.created).toLocaleString("en-US"))}</div>` : ""}${kind === "schema" ? `<div class="k">Storage</div><div class="mono">/Volumes/${esc(parts[0])}/${esc(parts[1])}/</div>` : `<div class="k">Storage</div><div class="mono">/Volumes/${esc(parts[0])}/</div>`}</div></div>`;
  } else body = permsHtml();
  const main = drawShell(`${kind}:${full}`, `<div class="crumbs">${crumbsH}</div>${objHeader(kind, full, obj)}${tabsHtml(base, [["overview", "Overview"], ["details", "Details"], ["permissions", "Permissions"]], tab)}${body}`);
  bindHeader(kind, full, obj, reload);
  const ed = $("#edit-desc", main);
  if (ed) ed.onclick = () => descDialog(kind, full, obj.comment, reload);
}

/* ---------- volume page ---------- */
async function pageVolume(full, pathParts, isFile) {
  const [c, s, v] = full.split(".");
  const sch = findSchema(c, s);
  if (!sch || !sch.volumes.some((x) => x.name === v)) { drawShell("", empty("Volume not found", `<a href="#/catalog">Back to the catalog</a>`)); return; }
  const tab = pathParts[0] === "_details" ? "details" : pathParts[0] === "_permissions" ? "permissions" : "overview";
  if (tab !== "overview") pathParts = [];
  let obj;
  try { obj = await S.get(`/catalog/objects/volume/${full}`); } catch (e) { drawShell("", errorBox(e, "the catalog")); return; }
  recents.add("volume:" + full);
  const sub = pathParts.join("/"), writable = canWrite() && !obj.system;
  const enc = (ps) => ps.map(encodeURIComponent).join("/");
  const base = `#/catalog/volume/${full}`;
  const tabs = tabsHtml(base, [["overview", "Overview"], ["_details", "Details"], ["_permissions", "Permissions"]].map(([a, b]) => [a === "_details" ? "_details" : a === "_permissions" ? "_permissions" : a, b]), tab === "details" ? "_details" : tab === "permissions" ? "_permissions" : "overview");
  let body = "";
  const crumbsH = crumb([`<a href="#/catalog">Catalog Explorer</a>`, `<a href="${hrefOf.catalog(c)}">${esc(c)}</a>`, `<a href="${hrefOf.schema(c + "." + s)}">${esc(s)}</a>`]);
  if (tab === "details") {
    body = `<div class="panel"><div class="kv"><div class="k">Full name</div><div class="mono">${esc(full)}</div><div class="k">Type</div><div>${obj.system ? "Managed (system)" : "Managed"}</div><div class="k">Path</div><div class="mono">${esc(obj.path)}</div>${obj.created ? `<div class="k">Created</div><div>${esc(new Date(obj.created).toLocaleString("en-US"))}</div>` : ""}</div></div>
      <p class="hint" style="margin-top:12px">Jobs and scripts read and write files with this path, for example <code>${esc(obj.path)}/file.csv</code>.</p>`;
  } else if (tab === "permissions") body = permsHtml();
  else body = `<div class="grid-2"><div>${descBlock("volume", full, obj)}</div><div><h2>About this volume</h2>${aboutHtml(obj, `<span>Path</span><span class="mono" style="word-break:break-all">${esc(obj.path)}</span>`)}</div></div>
    <h2>Files</h2>
    <div class="toolbar">${writable ? `<button class="btn primary" id="up">Upload</button><input type="file" id="up-input" multiple hidden><button class="btn" id="mkdir">Create directory</button><button class="btn" id="mkfile">Create file</button>` : ""}<span class="grow"></span><span class="hint">${writable ? "Drop files here to upload them. Up to 10 MB each." : "Read-only volume."}</span></div>
    <div class="panel dropzone" id="vol"></div>`;
  const main = drawShell(`volume:${full}`, `<div class="crumbs">${crumbsH}</div>${objHeader("volume", full, obj)}${tabs}${body}`);
  bindHeader("volume", full, obj, () => route());
  const ed = $("#edit-desc", main);
  if (ed) ed.onclick = () => descDialog("volume", full, obj.comment, () => route());
  if (tab !== "overview") return;
  const box = $("#vol", main);
  const goto = (ps, file) => { location.hash = `${base}${ps.length ? "/" + enc(ps) : ""}${file ? "?file" : ""}`; };
  const pathBar = `<div style="padding:10px 14px;border-bottom:1px solid var(--line-soft)" class="mono"><a href="${base}">${esc(v)}</a>${pathParts.map((p, i) => ` / <a href="${base}/${enc(pathParts.slice(0, i + 1))}${i === pathParts.length - 1 && isFile ? "?file" : ""}">${esc(p)}</a>`).join("")}</div>`;
  const fileUrl = (p, mode) => `/api/settings/catalog/file?${encQ({ volume: full, path: p })}${mode ? "&mode=" + mode : ""}`;
  const refresh = () => route();
  try {
    const r = await S.get(`/catalog/file?${encQ({ volume: full, path: sub })}`);
    if (r.type === "file") { drawFile(box, pathBar, r, sub, writable, fileUrl, refresh, full); return; }
    box.innerHTML = pathBar + (r.items.length ? `<div class="table-wrap"><table><thead><tr><th>Name</th><th class="r">Size</th><th>Modified</th><th></th></tr></thead><tbody>${r.items.map((x) => { const dir = x.type === "directory"; const p = [...pathParts, x.name];
      return `<tr><td><a class="name-cell" href="${base}/${enc(p)}${dir ? "" : "?file"}">${dir ? ICON.folder : ICON.file}<span style="margin-left:2px">${esc(x.name)}</span></a></td><td class="r num muted">${dir ? "" : esc(fmtBytes(x.size))}</td><td class="muted">${esc(fmtAgo(Date.parse(x.modified)))}</td>
        <td class="act"><button class="icon-btn" data-more="${esc(x.name)}" data-dir="${dir ? 1 : 0}" aria-label="More">${ICON.kebab}</button></td></tr>`; }).join("")}</tbody></table></div>` : empty("This folder is empty", writable ? "Upload a file or create one." : ""));
    box.onclick = (ev) => {
      const b = ev.target.closest("[data-more]");
      if (!b) return;
      const name = b.dataset.more, p = [...pathParts, name].join("/"), dir = b.dataset.dir === "1";
      openMenu(b, [
        ...(dir ? [] : [{ label: "Download", icon: ICON.ext, onClick: () => { location.href = fileUrl(p, "download"); } }]),
        { label: "Rename", icon: ICON.pencil, onClick: () => openForm({ title: "Rename", submit: "Rename", html: `<label class="field">New name<input name="n" value="${esc(name)}" required maxlength="120" autocomplete="off"></label>`, onSubmit: async (f, close) => { await S.patch(`/catalog/file?${encQ({ volume: full, path: p })}`, { name: f.elements.n.value.trim() }); close(); toast("Renamed"); refresh(); } }), ...(writable ? {} : { disabled: "Read-only volume." }) },
        { label: "Delete", icon: ICON.trash, danger: true, onClick: () => confirmBox("Delete", `Delete <b>${esc(name)}</b>${dir ? " and everything inside" : ""}? This can't be undone.`, "Delete", async () => { await S.del(`/catalog/file?${encQ({ volume: full, path: p })}`); toast("Deleted"); refresh(); }), ...(writable ? {} : { disabled: "Read-only volume." }) },
      ]);
    };
  } catch (e) { box.innerHTML = pathBar + (e.code === 404 ? empty("Not found", "") : errorBox(e, "the volume")); }
  if (!writable) return;
  const upload = async (files) => {
    for (const f of files) {
      try { await S.putRaw(`/catalog/file?${encQ({ volume: full, path: [...pathParts, f.name].join("/") })}`, f, f.type || "application/octet-stream"); toast(`Uploaded ${f.name}`); } catch (e) { toast(`${f.name}: ${e.message}`, "bad"); }
    }
    refresh();
  };
  $("#up", main).onclick = () => $("#up-input", main).click();
  $("#up-input", main).onchange = (ev) => upload([...ev.target.files]);
  $("#mkdir", main).onclick = () => openForm({ title: "Create directory", submit: "Create", html: '<label class="field">Name<input name="n" required maxlength="120" autocomplete="off"></label>', onSubmit: async (f, close) => { await S.post("/catalog/mkdir", { volume: full, path: [...pathParts, f.elements.n.value.trim()].join("/") }); close(); toast("Directory created"); refresh(); } });
  $("#mkfile", main).onclick = () => openForm({ title: "Create file", submit: "Create", html: '<label class="field">Name<input name="n" required maxlength="120" placeholder="notes.txt" autocomplete="off"></label>', onSubmit: async (f, close) => { const p = [...pathParts, f.elements.n.value.trim()].join("/"); await S.putRaw(`/catalog/file?${encQ({ volume: full, path: p })}`, "", "text/plain"); close(); toast("File created"); goto([...pathParts, f.elements.n.value.trim()], true); } });
  const dz = $("#vol", main);
  ["dragenter", "dragover"].forEach((t) => dz.addEventListener(t, (ev) => { ev.preventDefault(); dz.classList.add("over"); }));
  ["dragleave", "drop"].forEach((t) => dz.addEventListener(t, (ev) => { ev.preventDefault(); dz.classList.remove("over"); }));
  dz.addEventListener("drop", (ev) => { if (ev.dataTransfer && ev.dataTransfer.files.length) upload([...ev.dataTransfer.files]); });
}

function drawFile(box, pathBar, r, sub, writable, fileUrl, refresh, full) {
  const actions = `<div class="bar"><span class="muted">${esc(fmtBytes(r.size))}</span><span class="grow"></span><a class="btn" href="${fileUrl(sub, "download")}">Download</a>${writable && !r.binary && !r.truncated ? '<button class="btn primary" id="save-file">Save</button>' : ""}</div>`;
  box.innerHTML = pathBar + (r.binary ? empty("Binary file", "It can't be previewed. Download it instead.") : `${writable && !r.truncated ? `<textarea id="file-text" class="code" spellcheck="false" style="min-height:360px;border:0;border-radius:0;background:transparent">${esc(r.content)}</textarea>` : `<pre class="preview">${esc(r.content)}</pre>`}${r.truncated ? '<div class="hint" style="padding:8px 14px">Showing the first 300 KB.</div>' : ""}`) + actions;
  const save = $("#save-file", box);
  if (save) save.onclick = async () => { try { await S.putRaw(`/catalog/file?${encQ({ volume: full, path: sub })}`, $("#file-text", box).value, "text/plain"); toast("File saved"); } catch (e) { toast(e.message, "bad"); } };
}

/* ---------- table page ---------- */
const sqlDefault = (full) => `SELECT * FROM ${full} LIMIT 100`;
function resultTable(r) {
  return r.columns.length ? `<div class="res-wrap table-wrap"><table><thead><tr>${r.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${r.rows.map((row) => `<tr>${row.map((v) => `<td class="trunc">${cell(v)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
    <div class="res-foot">${fmtInt(r.rows.length)} row${r.rows.length === 1 ? "" : "s"}${r.truncated ? " (limited to 1,000)" : ""} · ${r.ms} ms</div>` : empty("The query returned no columns", "");
}
async function pageTable(full, tab) {
  tab = ["sample", "details", "permissions"].includes(tab) ? tab : "overview";
  const [c, s, t] = full.split(".");
  if (!findSchema(c, s)?.tables.some((x) => x.name === t)) { drawShell("", empty("Table not found", `<a href="#/catalog">Back to the catalog</a>`)); return; }
  let obj;
  try { obj = await S.get(`/catalog/objects/table/${full}`); } catch (e) { drawShell("", errorBox(e, "the catalog")); return; }
  recents.add("table:" + full);
  const base = `#/catalog/table/${full}`;
  const main = drawShell(`table:${full}`, `<div class="crumbs">${crumb([`<a href="#/catalog">Catalog Explorer</a>`, `<a href="${hrefOf.catalog(c)}">${esc(c)}</a>`, `<a href="${hrefOf.schema(c + "." + s)}">${esc(s)}</a>`])}</div>${objHeader("table", full, obj)}
    ${tabsHtml(base, [["overview", "Overview"], ["sample", "Sample Data"], ["details", "Details"], ["permissions", "Permissions"]], tab)}<div id="tbody">${loading}</div>`);
  bindHeader("table", full, obj, () => route());
  const body = $("#tbody", main);
  const vol = obj.source.split("/").slice(2, 5).join("."), rest = obj.source.split("/").slice(5).join("/");
  const srcLink = `<a href="${hrefOf.volume(vol)}${rest ? "/" + rest.split("/").map(encodeURIComponent).join("/") + "?file" : ""}" class="mono">${esc(obj.source)}</a>`;
  if (tab === "permissions") { body.innerHTML = permsHtml(); return; }
  if (tab === "sample") {
    body.innerHTML = `<div class="sql"><textarea id="sql" spellcheck="false" aria-label="SQL query">${esc(sqlDefault(full))}</textarea>
      <div class="bar"><span class="hint">Read-only SQL (SQLite dialect). Refer to tables by their full name, <code>catalog.schema.table</code>.</span><button class="btn primary" id="run-sql">${ICON.play} Run <span style="opacity:.7">⌘↵</span></button></div></div><div class="panel" id="result"></div>`;
    const run = async () => {
      const box = $("#result", body); box.innerHTML = loading; $("#run-sql").disabled = true;
      try { box.innerHTML = resultTable(await S.post("/query", { sql: $("#sql").value })); } catch (e) { box.innerHTML = e.code === 400 || e.code === 404 ? `<div class="errbox">${esc(e.message)}</div>` : errorBox(e, "the query engine"); }
      $("#run-sql").disabled = false;
    };
    $("#run-sql").onclick = run;
    $("#sql").addEventListener("keydown", (ev) => { if ((ev.metaKey || ev.ctrlKey) && ev.key === "Enter") { ev.preventDefault(); run(); } });
    return run();
  }
  let r = null, err = null;
  try { r = await S.post("/query", { sql: sqlDefault(full) }); } catch (e) { err = e; }
  if (tab === "details") {
    body.innerHTML = `<div class="panel"><div class="kv"><div class="k">Full name</div><div class="mono">${esc(full)}</div><div class="k">Type</div><div>External</div><div class="k">Source file</div><div>${srcLink}</div><div class="k">Format</div><div>${esc(obj.format.toUpperCase())}</div>
      <div class="k">Columns</div><div class="num">${r ? r.columns.length : "—"}</div><div class="k">Rows (first 5,000 read)</div><div class="num">${r ? fmtInt(r.rows.length) : "—"}</div>${obj.created ? `<div class="k">Created</div><div>${esc(new Date(obj.created).toLocaleString("en-US"))}</div>` : ""}</div></div>`;
    return;
  }
  const cols = r ? r.columns.map((cn, i) => [cn, typeOf((r.rows.find((row) => row[i] !== null) || [])[i])]) : [];
  body.innerHTML = `${descBlock("table", full, obj)}${err ? `<div class="errbox">${esc(err.message)}</div>` : ""}
    <div class="panel"><div class="col-filter"><input type="search" id="col-q" placeholder="Filter columns…" aria-label="Filter columns" style="width:100%"></div>
      <div class="table-wrap"><table><thead><tr><th>Column</th><th>Type</th></tr></thead><tbody id="cols"></tbody></table></div></div>
    <h2 style="margin-top:26px">About this table</h2>
    ${aboutHtml(obj, `<span>Type</span><span><span class="badge ok">${ICON.bolt}External</span></span><span>Data source</span><span><span class="badge blue">${esc(obj.format.toUpperCase())} file</span></span><span>Source</span><span style="word-break:break-all">${srcLink}</span>`)}`;
  const drawCols = () => { const q = $("#col-q", body).value.trim().toLowerCase(); $("#cols", body).innerHTML = cols.filter(([cn]) => cn.toLowerCase().includes(q)).map(([cn, ty]) => `<tr><td>${esc(cn)}</td><td class="muted">${esc(ty)}</td></tr>`).join("") || `<tr><td colspan="2" class="muted">No columns match.</td></tr>`; };
  $("#col-q", body).oninput = drawCols;
  drawCols();
  const ed = $("#edit-desc", body);
  if (ed) ed.onclick = () => descDialog("table", full, obj.comment, () => route());
}
