/* Flows tab of a project: the internal logic of the program as a short diagram, kept up to date by the agent (docs/flows.md).
   - Read: the general map, what the last iteration touched, what a pull request would change (drawn as pending).
   - Break down: only the step you ask for opens, in place; the rest stays simple.
   - Edit: you change the drawing, see the list of changes and choose: "the code should work this way" (a ticket) or "only the drawing is wrong" (instant). */
"use strict";
const FLOW_KIND = { start: "Start", step: "Step", decision: "Decision", data: "Stored data", external: "Other service", end: "End" };
const FLOW_STATE = { open: ["warn", "In a pull request"], local: ["warn", "Not published"], merged: ["ok", "Merged"], closed: ["", "Discarded"], failed: ["bad", "Checks failed"] };

/* ================= the map as data ================= */
const flowCopy = (m) => JSON.parse(JSON.stringify({ steps: m.steps || [], edges: m.edges || [], detail: m.detail || {} }));
const flowGraphs = (m) => [["", m], ...Object.entries(m.detail || {})];
function flowFind(m, id) {
  for (const [parent, g] of flowGraphs(m)) { const s = g.steps.find((x) => x.id === id); if (s) return { parent, g, s }; }
  return null;
}
const flowName = (m, id) => { const x = flowFind(m, id); return x ? x.s.name : id; };

/* What changed between two maps, as the operations the server understands. Diffing the result (not recording clicks) means undoing something by hand leaves no trace. */
function flowDiff(a, b) {
  const add = [], cut = [], link = [], drop = [];
  const same = (g, e) => g.edges.find((x) => x.from === e.from && x.to === e.to);
  for (const [parent, g] of flowGraphs(b)) {
    const old = parent ? a.detail[parent] || { steps: [], edges: [] } : a;
    for (const s of g.steps) {
      const o = old.steps.find((x) => x.id === s.id);
      if (!o) add.push({ op: "step", id: s.id, ...(parent ? { in: parent } : {}), name: s.name, kind: s.kind, note: s.note || "" });
      else { const ch = {}; ["name", "kind", "note"].forEach((k) => { if ((o[k] || "") !== (s[k] || "")) ch[k] = s[k] || ""; }); if (Object.keys(ch).length) add.push({ op: "step", id: s.id, ...ch }); }
    }
    for (const e of g.edges) { const o = same(old, e); if (!o || (o.label || "") !== (e.label || "")) link.push({ op: "edge", from: e.from, to: e.to, label: e.label || "" }); }
    const stays = (id) => g.steps.some((s) => s.id === id);
    for (const e of old.edges) if (!same(g, e) && stays(e.from) && stays(e.to)) cut.push({ op: "remove_edge", from: e.from, to: e.to });
    for (const s of old.steps) if (!stays(s.id)) drop.push({ op: "remove_step", id: s.id });
  }
  return [...add, ...cut, ...link, ...drop];
}
function flowDescribe(a, b, ops) {
  const n = (id) => `“${flowName(b, id) === id ? flowName(a, id) : flowName(b, id)}”`;
  return ops.map((o) => {
    if (o.op === "remove_step") return `Remove the step ${n(o.id)}`;
    if (o.op === "remove_edge") return `Disconnect ${n(o.from)} → ${n(o.to)}`;
    if (o.op === "edge") return `Connect ${n(o.from)} → ${n(o.to)}${o.label ? ` (${o.label})` : ""}`;
    const old = flowFind(a, o.id);
    if (!old) return `Add the step ${n(o.id)}${o.in ? ` inside ${n(o.in)}` : ""}`;
    return [o.name ? `Rename “${old.s.name}” to “${o.name}”` : "", o.kind ? `${n(o.id)} is: ${FLOW_KIND[o.kind].toLowerCase()}` : "", "note" in o ? `${n(o.id)}: ${o.note || "(no description)"}` : ""].filter(Boolean).join("; ");
  });
}

/* ================= layout: top to bottom, one row per level; a broken-down step is a box sized by what it holds ================= */
const FLOW_LOOK = { start: ["blue", ICON.play], step: ["teal", ICON.step], decision: ["violet", ICON.cond], data: ["indigo", ICON.db], external: ["pink", ICON.cloud], end: ["slate", ICON.flag] };
const FL = { W: 256, H: 56, GX: 32, GY: 58, PAD: 20, HEAD: 52, LANE: 20 };
function flowLayout(g, m, open, editing) {
  const gy = FL.GY + (editing ? 14 : 0), ids = g.steps.map((s) => s.id), out = Object.fromEntries(ids.map((i) => [i, []])), into = Object.fromEntries(ids.map((i) => [i, []]));
  g.edges.forEach((e) => { if (out[e.from] && into[e.to]) { out[e.from].push(e.to); into[e.to].push(e.from); } });
  const state = {}, back = new Set(), topo = [];
  const walk = (i) => { state[i] = 1; out[i].forEach((j) => { if (state[j] === 1) back.add(i + ">" + j); else if (!state[j]) walk(j); }); state[i] = 2; topo.unshift(i); };
  ids.filter((i) => !into[i].length).concat(ids).forEach((i) => { if (!state[i]) walk(i); });
  const rank = Object.fromEntries(ids.map((i) => [i, 0]));
  topo.forEach((i) => out[i].forEach((j) => { if (!back.has(i + ">" + j)) rank[j] = Math.max(rank[j], rank[i] + 1); }));
  const rows = [];
  ids.forEach((i) => (rows[rank[i]] = rows[rank[i]] || []).push(i));
  rows.forEach((row, r) => { if (r) { const at = Object.fromEntries(rows[r - 1].map((i, k) => [i, k])); const w = (i) => { const ps = into[i].filter((p) => p in at); return ps.length ? ps.reduce((t, p) => t + at[p], 0) / ps.length : 0; }; row.sort((x, y) => w(x) - w(y)); } });
  const box = {};
  g.steps.forEach((s) => {
    const inner = open.has(s.id) && m.detail && m.detail[s.id];
    if (inner) { const l = flowLayout(inner, { detail: {} }, new Set(), editing); box[s.id] = { w: Math.max(FL.W, l.w + FL.PAD * 2), h: l.h + FL.HEAD + 14 + FL.PAD, inner: l }; } else box[s.id] = { w: FL.W, h: FL.H };
  });
  let y = 0, half = 0;
  rows.forEach((row) => {
    const w = row.reduce((t, i) => t + box[i].w, 0) + FL.GX * (row.length - 1), h = Math.max(...row.map((i) => box[i].h));
    let x = -w / 2;
    row.forEach((i) => { Object.assign(box[i], { x, y }); x += box[i].w + FL.GX; });
    y += h + gy; half = Math.max(half, w / 2);
  });
  /* arrows that go back up or skip a level run along the side, each in its own lane */
  const lanes = { l: 0, r: 0 }, off = { l: 16, r: 16 }, mid = (i) => box[i].x + box[i].w / 2, near = (e) => rank[e.to] === rank[e.from] + 1;
  const sideOf = (e) => (mid(e.from) < -1 && mid(e.to) < 1 ? -1 : 1);
  g.edges.forEach((e) => { if (e.label && box[e.from] && box[e.to] && !near(e)) { const s = sideOf(e), k = s < 0 ? "l" : "r", b = box[e.from]; off[k] = Math.max(off[k], e.label.length * 6.6 + 40 - (half - (s > 0 ? b.x + b.w : -b.x))); } });   // room for its label before the lane
  const edges = g.edges.filter((e) => box[e.from] && box[e.to]).map((e) => {
    const a = box[e.from], b = box[e.to], ax = mid(e.from), bx = mid(e.to);
    if (near(e)) {
      const y1 = a.y + a.h, y2 = b.y, bus = y2 - gy + 14, bent = Math.abs(ax - bx) > 1;
      return { e, pts: bent ? [[ax, y1], [ax, bus], [bx, bus], [bx, y2]] : [[ax, y1], [bx, y2]], lab: [bx, y2 - gy + (bent ? 30 : 24)], plus: [bx, y2 - (e.label ? 20 : gy / 2)] };
    }
    const s = sideOf(e), k = s < 0 ? "l" : "r", lane = s * (half + off[k] + lanes[k]++ * FL.LANE), x1 = s > 0 ? a.x + a.w : a.x, x2 = s > 0 ? b.x + b.w : b.x, y1 = a.y + FL.H / 2, y2 = b.y + FL.H / 2;
    return { e, pts: [[x1, y1], [lane, y1], [lane, y2], [x2, y2]], lab: [(x1 + lane) / 2, y1], plus: [lane, (y1 + y2) / 2] };
  });
  const left = half + (lanes.l ? off.l + lanes.l * FL.LANE : 0), right = half + (lanes.r ? off.r + lanes.r * FL.LANE : 0);
  return { box, edges, rows, w: left + right, h: Math.max(0, y - gy), ox: left };
}

/* The bar between the map and the panel: drag, arrow keys, or double-click to go back. The width is remembered in this browser. */
const SIDE = { key: "memo.flow.side", min: 280, start: 340 };
function flowSplit(bar, repaint) {
  const cols = bar.parentElement, most = () => Math.max(SIDE.min, Math.round((cols.clientWidth || 1600) * 0.6));      // 0 = drawn while hidden: keep the saved width
  let w = SIDE.start;
  const put = (n) => { w = Math.round(Math.max(SIDE.min, Math.min(most(), n))); cols.style.setProperty("--side", w + "px"); bar.setAttribute("aria-valuenow", w); bar.setAttribute("aria-valuemin", SIDE.min); bar.setAttribute("aria-valuemax", most()); };
  const keep = () => { try { localStorage.setItem(SIDE.key, w); } catch { /* sin storage */ } };
  const set = (n) => { put(n); repaint(); keep(); };
  try { put(Number(localStorage.getItem(SIDE.key)) || SIDE.start); } catch { put(SIDE.start); }
  bar.onpointerdown = (e) => {
    if (e.button) return;
    e.preventDefault(); bar.focus(); bar.setPointerCapture(e.pointerId); bar.classList.add("on");
    const x = e.clientX, from = w;
    bar.onpointermove = (m) => { put(from + x - m.clientX); repaint(); };
    bar.onlostpointercapture = () => { bar.onpointermove = bar.onlostpointercapture = null; bar.classList.remove("on"); keep(); };
  };
  bar.ondblclick = () => set(SIDE.start);
  bar.onkeydown = (e) => { const d = { ArrowLeft: 24, ArrowRight: -24 }[e.key]; if (d) { e.preventDefault(); set(w + d); } };
}

/* The drawing. `mark(id)` -> css classes, `badge(step)` -> the state badge. In edit mode every arrow has a + to put a step there. */
function flowDraw(m, { open, sel, mark = () => "", badge = () => "", who = () => "", editing = false }) {
  const l = flowLayout(m, m, open, editing), P = 30, W = l.w + P * 2, H = l.h + P * 2 + 34;
  let svg = "", html = "";
  const paint = (g, lay, ox, oy) => {
    lay.edges.forEach(({ e, pts, lab, plus }) => {
      svg += cvArrow(pts.map(([x, y]) => [x + ox, y + oy]), e.change || "");
      html += cvLabel(ox + lab[0], oy + lab[1], e.label, e.change || "") + (editing ? `<button type="button" class="cv-plus" data-insert="${esc(e.from)}|${esc(e.to)}" title="Add a step here" aria-label="Add a step between ${esc(flowName(m, e.from))} and ${esc(flowName(m, e.to))}" style="left:${ox + plus[0]}px;top:${oy + plus[1]}px">${ICON.plus}</button>` : "");
    });
    lay.rows.flat().forEach((id) => {
      const s = g.steps.find((x) => x.id === id), b = lay.box[id], x = ox + b.x, y = oy + b.y, [tone, icon] = FLOW_LOOK[s.kind] || FLOW_LOOK.step;
      const cls = `${mark(id)} ${s.change || ""}`, has = m.detail && m.detail[id];
      const card = { id, x, y, w: b.w, h: b.inner ? FL.HEAD : b.h, tone, icon, title: s.name, sub: s.note || FLOW_KIND[s.kind], badge: badge(s), who: who(id), cls, sel: id === sel, hint: s.note || s.name };
      if (b.inner) html += `<div class="cv-group ${cls} ${id === sel ? "sel" : ""}" style="--tone:var(--t-${tone});left:${x}px;top:${y}px;width:${b.w}px;height:${b.h}px"></div>` + cvCard({ ...card, cls: "head " + cls });
      else html += cvCard(card);
      if (has) html += `<button type="button" class="cv-fold" data-fold="${esc(id)}" aria-expanded="${!!b.inner}" title="${b.inner ? "Collapse" : `Show the ${has.steps.length} steps inside`}" aria-label="${b.inner ? "Collapse" : "Open"} ${esc(s.name)}" style="left:${x + b.w - 32}px;top:${y + (b.inner ? FL.HEAD : FL.H) / 2 - 12}px">${b.inner ? ICON.zout : ICON.caret}</button>`;
      if (b.inner) paint(m.detail[id], b.inner, x + (b.w - b.inner.w) / 2 + b.inner.ox, y + FL.HEAD + 14);
    });
  };
  paint(m, l, P + l.ox, P);
  return { W, H, svg, html };
}

/* ================= the tab ================= */
/* flowsPanel(host, id, {gone, onTicket}) -> { show(runTask) }. `gone()` says the page is no longer this project. */
function flowsPanel(host, id, { gone, onTicket }) {
  const base = `/projects/${encodeURIComponent(id)}/flow`;
  const F = { data: null, sel: null, run: null, open: new Set(), zoom: 0, edit: null, base: null, timer: null, sent: "", err: "", only: "" };
  const general = () => (F.edit ? F.edit : F.data);
  const step = () => (F.sel ? flowFind(general(), F.sel) : null);
  const run = () => (F.data.runs || []).find((r) => r.id === F.run) || null;
  const drawing = () => F.sent || (F.data.job && ["queued", "running"].includes(F.data.job.state) ? F.data.job.kind : "");

  /* why drawing is not possible right now: always shown on the button itself */
  const block = () => {
    if (!canWrite()) return { text: "This workspace is read only." };
    if (drawing()) return { wait: true, text: F.data.job && F.data.job.state === "running" ? "The agent is drawing…" : "Waiting for the agent…" };
    if (F.data.blocked) return { text: F.data.blocked.reason + (F.data.blocked.until ? ` Back around ${new Date(parseFecha(F.data.blocked.until)).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })}.` : "") };
    if (F.edit) return { text: "Finish or discard your changes first." };
    return null;
  };
  const act = (attr, label, primary) => { const b = block(); return b
    ? `<button type="button" class="btn small gated ${b.wait ? "wait" : "bad"}" disabled title="${esc(b.text)}">${b.wait ? '<span class="spin" aria-hidden="true"></span>' : ICON.warn} ${esc(b.wait ? b.text : label)}</button>${b.wait ? "" : `<span class="hint">${esc(b.text)}</span>`}`
    : `<button type="button" class="btn small ${primary ? "primary" : ""}" ${attr}>${esc(label)}</button>`; };

  const link = (a) => { const r = F.data.repos[a.repo]; return r ? `<a class="mono" target="_blank" rel="noopener noreferrer" href="https://github.com/${esc(r.repo)}/${a.file.endsWith("/") ? "tree" : "blob"}/${encodeURIComponent(r.ref)}/${esc(a.file.split("/").map(encodeURIComponent).join("/"))}${a.line ? "#L" + a.line : ""}">${esc(a.file)}${a.symbol ? ` · ${esc(a.symbol)}` : ""}</a>` : `<span class="mono">${esc(a.file)}</span>`; };
  const prsOf = (r) => (r.prs || []).map((p) => `<a class="chip mono" target="_blank" rel="noopener noreferrer" href="${esc(p.url)}">PR #${esc(String(p.url).split("/").pop())} ${ICON.ext}</a>`).join(" ");
  const prNo = (r) => ((r.prs || []).length ? `#${esc(String(r.prs[0].url).split("/").pop())} ` : "");
  const runName = (r) => `<button type="button" class="linkish" ${r.task ? `data-ticket="${esc(r.task)}"` : `data-run="${esc(r.id)}"`}>${r.task ? "" : prNo(r)}${esc(r.title || r.task)}</button>`;      // a merged change from before the map has no thread here: it highlights its steps
  const stepLink = (i) => `<button type="button" class="linkish" data-go="${esc(i)}">${esc(flowName(F.data, i))}</button>`;

  /* who is in charge of each step: a face on the card, a filter above the map, and a selector in the panel */
  const people = () => F.data.people || [], owner = (i) => people().find((p) => p.login === (F.data.owners || {})[i]);
  const face = (p, i = people().indexOf(p)) => `<span class="fl-face p${i % 6}" aria-hidden="true">${esc(initials(p.name))}</span>`;
  const team = () => { const own = Object.values(F.data.owners || {}); return people().filter((p) => own.includes(p.login)).map((p) => `<button type="button" class="fl-who ${F.only === p.login ? "on" : ""}" data-only="${esc(p.login)}" aria-pressed="${F.only === p.login}" title="Show the steps ${esc(p.name)} is in charge of">${face(p)}${esc(p.name.split(" ")[0])}</button>`).join(""); };
  const charge = (s) => { if (!people().length) return ""; const p = owner(s.id); return `<dt>In charge</dt><dd class="fl-charge">${p ? face(p) : '<span class="fl-face none" aria-hidden="true">?</span>'}${canWrite() ? `<select data-charge aria-label="Who is in charge of ${esc(s.name)}"><option value="">Nobody yet</option>${people().map((x) => `<option value="${esc(x.login)}" ${p === x ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select>` : `<span>${esc(p ? p.name : "Nobody yet")}</span>`}</dd>`; };

  const runCard = () => {
    const rs = F.data.runs;
    if (!rs.length) return `<div class="side-card"><div class="pp-lh"><strong>Iterations</strong></div><div class="muted small">When the agent finishes a ticket, the steps it touched show up here and on the map.</div></div>`;
    const r = run(), st = r && (FLOW_STATE[r.state] || ["", r.state]);
    return `<div class="side-card"><div class="pp-lh"><strong>Iteration</strong><select id="fl-run" aria-label="Iteration to highlight"><option value="">None highlighted</option>${[["Recent", rs.filter((x) => x.task)], ["Already merged", rs.filter((x) => !x.task)]].map(([l, xs]) => (xs.length ? `<optgroup label="${l}">${xs.map((x) => `<option value="${esc(x.id)}" ${x.id === F.run ? "selected" : ""}>${prNo(x)}${esc(x.title || x.task)}</option>`).join("")}</optgroup>` : "")).join("")}</select></div>${!r ? '<div class="muted small">Pick one to see which steps it touched.</div>' : `<div class="fl-run">
      <div><span class="est ${st[0]}">${esc(st[1])}</span> ${prsOf(r)} <span class="muted small">${esc(fmtAgo(parseFecha(r.date)))}</span></div>
      <p>${runName(r)}${r.by ? ` <span class="muted small">${r.by === "agent" ? "By the agent" : "By hand"}</span>` : ""}</p>
      ${r.summary ? `<p class="muted">${esc(r.summary)}</p>` : ""}
      <dl><dt>${r.state === "failed" ? "Steps it was changing" : "Steps touched"}</dt><dd>${r.touched.length ? r.touched.map(stepLink).join(", ") : r.outside.length ? "None" : "None: only documents or tests changed"}</dd>
      ${r.next.length ? `<dt>What comes right after</dt><dd>${r.next.map(stepLink).join(", ")}</dd>` : ""}
      ${r.changes.length ? `<dt>The map will change when it merges</dt><dd><ul>${r.changes.map((c) => `<li>${esc(c)}</li>`).join("")}</ul></dd>` : ""}
      ${r.outside.length ? `<dt>${ICON.warn} Changes outside the map</dt><dd><ul class="mono small">${r.outside.map((f) => `<li>${esc(f)}</li>`).join("")}</ul></dd>` : ""}</dl>
      ${r.updated ? "" : `<p class="fl-warn">${ICON.warn} ${esc(r.reason || "The map could not be updated.")} The steps were marked from the code changes.</p>`}</div>`}</div>`;
  };

  const stepCard = () => {
    const x = step();
    if (!x) return "";
    const s = x.s, has = F.data.detail[s.id], stale = F.data.stale.includes(s.id), touched = F.data.runs.filter((r) => r.touched.includes(s.id)).slice(0, 5);
    return `<div class="side-card">${head(s)}<div class="fl-step">
      <p>${s.note ? esc(s.note) : '<span class="muted">No description.</span>'}</p>
      ${s.change ? `<p class="fl-warn">${{ new: "New in an open pull request: it is not in the program yet.", changed: `An open pull request changes this step${s.was ? ` (now “${esc(s.was)}”)` : ""}.`, removed: "An open pull request removes this step." }[s.change]}</p>` : ""}
      ${stale ? `<p class="fl-warn">${ICON.warn} May be outdated: this code changed outside the agent.</p>` : ""}
      <dl>${charge(s)}<dt>Code</dt><dd>${s.anchors && s.anchors.length ? `<ul>${s.anchors.map((a) => `<li>${link(a)}</li>`).join("")}</ul>` : '<span class="muted">Not tied to a file.</span>'}</dd>
      ${touched.length ? `<dt>Tickets that touched it</dt><dd><ul>${touched.map((r) => `<li>${runName(r)}</li>`).join("")}</ul></dd>` : ""}</dl>
      <div class="fl-acts">${canWrite() ? `<button type="button" class="btn small primary" data-wrong>Something is wrong here</button>` : ""}
      ${x.parent || s.change === "new" ? "" : has ? `<button type="button" class="btn small" data-fold="${esc(s.id)}">${F.open.has(s.id) ? "Collapse" : "Show what's inside"}</button>${stale ? act("data-expand", "Break down again") : ""}` : act("data-expand", "Break down")}</div></div></div>`;
  };

  /* ---- editing ---- */
  const ops = () => flowDiff(F.base, F.edit);
  const newId = (name, parent) => { const pre = parent ? parent + "." : "", root = slug(name).slice(0, 36) || "step"; let i = pre + root, n = 2; while (flowFind(F.edit, i) || flowFind(F.base, i)) i = `${pre}${root}-${n++}`; return i; };
  const nameIt = (i) => { F.sel = i; draw(); const n = $('[data-ed="name"]', host); if (n) { n.focus(); n.select(); } };
  const head = (s, label) => { const [tone, icon] = FLOW_LOOK[s.kind] || FLOW_LOOK.step; return `<div class="fl-head">${cvIcon(tone, icon)}<span><strong>${esc(s.name)}</strong><small>${esc(label || FLOW_KIND[s.kind])}</small></span><button type="button" class="icon-btn" data-unsel aria-label="Close">${ICON.cross}</button></div>`; };
  const editCard = () => {
    const x = step();
    if (!x) return `<div class="side-card"><div class="pp-lh"><strong>Edit the flow</strong></div><div class="muted small">Pick a step to rename it, connect it differently, add one after it or remove it.</div></div>`;
    const s = x.s, outs = x.g.edges.filter((e) => e.from === s.id), rest = x.g.steps.filter((q) => q.id !== s.id && !outs.some((e) => e.to === q.id));
    return `<div class="side-card">${head(s, "Edit step")}<div class="fl-step">
      <label class="field">Name<input data-ed="name" value="${esc(s.name)}" maxlength="48" autocomplete="off"></label>
      <label class="field">What it does<textarea data-ed="note" rows="2" maxlength="220">${esc(s.note || "")}</textarea></label>
      <label class="field">Type<select data-ed="kind">${Object.entries(FLOW_KIND).map(([k, v]) => `<option value="${k}" ${k === s.kind ? "selected" : ""}>${v}</option>`).join("")}</select></label>
      <div class="field"><span>Goes to</span>${outs.map((e) => `<div class="fl-out"><span>${esc(flowName(F.edit, e.to))}</span><input data-label="${esc(e.to)}" value="${esc(e.label || "")}" maxlength="30" placeholder="when… (optional)" aria-label="Condition to go to ${esc(flowName(F.edit, e.to))}" autocomplete="off"><button type="button" class="icon-btn" data-cut="${esc(e.to)}" aria-label="Disconnect ${esc(flowName(F.edit, e.to))}">${ICON.cross}</button></div>`).join("") || '<span class="hint">Nowhere: the chain ends here.</span>'}
        ${rest.length ? `<select data-connect aria-label="Connect to another step"><option value="">Connect to…</option>${rest.map((q) => `<option value="${esc(q.id)}">${esc(q.name)}</option>`).join("")}</select>` : ""}</div>
      <div class="fl-acts"><button type="button" class="btn small" data-after>${ICON.plus} Add a step after</button><button type="button" class="btn small danger" data-rm>Remove step</button></div></div></div>`;
  };
  const changesCard = () => {
    const o = ops(), d = flowDescribe(F.base, F.edit, o);
    return `<div class="side-card"><div class="pp-lh"><strong>Your changes</strong><span class="muted small">${d.length || "none yet"}</span></div><div>${d.length ? `<ul class="fl-ch">${d.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>` : ""}
      <div class="fl-acts"><button type="button" class="btn small" data-discard>${d.length ? "Discard" : "Leave edit mode"}</button><button type="button" class="btn small primary" data-continue ${d.length ? "" : 'disabled title="Change something in the diagram first."'}>Continue…</button></div></div></div>`;
  };
  const infoCard = () => {
    const cs = F.data.corrections, j = F.data.job;
    return `<div class="side-card"><div class="pp-lh"><strong>Map</strong><span class="muted small">${F.data.updated ? "updated " + esc(fmtAgo(parseFecha(F.data.updated + "Z"))) : ""}</span></div><div>
      ${j && j.state === "error" ? `<p class="fl-warn bad">${ICON.warn} ${j.kind === "expand" ? "The step could not be broken down" : "The map could not be drawn"}: ${esc(j.error)}</p>` : ""}
      ${F.data.stale.length ? `<p class="fl-warn">${ICON.warn} ${F.data.stale.length} step${F.data.stale.length === 1 ? "" : "s"} may be outdated.</p>` : ""}
      <p class="muted small">The agent updates it when it finishes a ticket. A pull request's change shows as pending until it merges.</p>
      <div class="fl-acts">${act("data-build", "Redraw")}</div>
      ${cs.length ? `<details class="fl-cor"><summary>${cs.length} correction${cs.length === 1 ? "" : "s"} by people</summary><ul class="fl-ch">${cs.map((c) => `<li>${c.changes.map(esc).join("; ")} <span class="muted small">${esc(c.by)} ${esc(fmtAgo(parseFecha(c.at + "Z")))}</span></li>`).join("")}</ul>${canWrite() ? '<button type="button" class="btn small" data-undo-cor>Undo the last one</button>' : ""}</details>` : ""}</div></div>`;
  };

  /* ---- drawing the tab ---- */
  const canvas = () => {
    const r = F.edit ? null : run(), m = general(), stale = (i) => !F.edit && F.data.stale.includes(i);
    const mark = (i) => [r && r.touched.includes(i) ? (r.state === "failed" ? "failed" : "touched") : "", r && r.next.includes(i) ? "next" : "", stale(i) ? "stale" : "", !F.edit && F.only && (F.data.owners || {})[i] !== F.only ? "dim" : ""].join(" ");
    const badge = (s) => { const hit = r && r.touched.includes(s.id);
      return drawing() === "expand" && F.data.job && F.data.job.step === s.id ? cvBadge("run", "Working") : hit && r.state === "failed" ? cvBadge("bad", "Failed") : s.change ? cvBadge(s.change === "removed" ? "idle" : "new", { new: "New", changed: "Changing", removed: "Going away" }[s.change])
        : hit ? cvBadge("touch", "Touched") : stale(s.id) ? cvBadge("warn", "Outdated?") : ""; };
    F.z = cvPaint($("#fl-canvas", host), flowDraw(m, { open: F.open, sel: F.sel, mark, badge, who: (i) => { const p = !F.edit && owner(i); return p ? `<span class="cv-who" title="In charge: ${esc(p.name)}">${face(p)}<span class="sr">In charge: ${esc(p.name)}</span></span>` : ""; }, editing: !!F.edit }), F.zoom);
  };
  const side = () => { $("#fl-side", host).innerHTML = F.edit ? changesCard() + editCard() : (F.sel ? stepCard() + runCard() : runCard()) + infoCard(); };
  const draw = () => {
    if (gone() || !F.data) return;
    if (!F.data.exists && !F.edit) {
      const j = F.data.job;
      host.innerHTML = `<div class="fl-empty">${ICON.jobs}<strong>See how this program works, step by step</strong><p class="muted">The agent reads the code and draws its logic in up to 7 steps. After that it keeps the map up to date by itself, once per finished ticket.</p>
        ${j && j.state === "error" ? `<p class="fl-warn bad">${ICON.warn} ${esc(j.error)}</p>` : ""}<div class="fl-acts">${act("data-build", "Build map", true)}</div><p class="hint">Costs up to $0.60 of your plan, once.</p></div>`;
      return;
    }
    if (F.sel && !flowFind(general(), F.sel)) F.sel = null;
    if (!$("#fl-canvas", host)) host.innerHTML = `<div class="fl-cols"><div class="fl-main"><div class="fl-bar" id="fl-bar"></div>${cvFrame("fl-canvas")}</div><div class="fl-split" id="fl-split" role="separator" tabindex="0" aria-orientation="vertical" aria-controls="fl-side" aria-label="Panel width" title="Drag to resize. Double-click to reset."></div><aside class="fl-side" id="fl-side"></aside></div>`;
    if (!$("#fl-split", host).onpointerdown) flowSplit($("#fl-split", host), canvas);
    const pend = F.data.runs.filter((r) => r.state === "open" && r.changes.length).length;
    $("#fl-bar", host).innerHTML = F.edit ? `<strong>Editing</strong><span class="muted small">Nothing changes until you choose what to do with it.</span><span class="grow"></span>`
      : `<span class="fl-key"><i class="touched"></i>Touched</span><span class="fl-key"><i class="next"></i>Right after</span>${pend ? '<span class="fl-key"><i class="new"></i>Pending in a pull request</span>' : ""}<span class="grow"></span>${team()}${canWrite() ? `<button type="button" class="btn small" data-edit>${ICON.pencil} Edit flow</button>` : ""}`;
    canvas(); side();
  };

  const watch = () => {
    clearTimeout(F.timer);
    if (gone() || host.hidden) return;
    F.timer = setTimeout(async () => { if (!gone() && !host.hidden && !F.edit && !document.hidden && !document.querySelector("dialog[open]")) await load(); watch(); }, drawing() ? 4000 : 15000);
  };
  const load = async () => {
    try {
      const d = await S.get(base);
      if (gone()) return;
      const was = F.data && F.data.job, first = !F.data, seen = F.data && F.data.runs[0] && F.data.runs[0].id;
      F.data = d; F.sent = "";
      if (d.runs[0] && (first || d.runs[0].id !== seen) && !F.want) F.run = (d.runs[0].task ? d.runs[0] : d.runs.find((x) => x.touched.length) || d.runs[0]).id;      // a new iteration is highlighted when it arrives; from the history, the last one that touched the program
      if (F.want) { const r = d.runs.find((x) => x.task === F.want || x.id === F.want); F.want = ""; if (r) F.run = r.id; }
      if (was && ["queued", "running"].includes(was.state) && d.job && d.job.state === "done") { if (d.job.kind === "expand") F.open.add(d.job.step); toast(d.job.kind === "expand" ? "Step broken down" : "Map ready"); }
      const open = document.activeElement && host.contains(document.activeElement) && document.activeElement.id === "fl-run";
      if (!F.edit && !open) draw();
    } catch (e) { if (!F.data && !gone()) host.innerHTML = errorBox(e, "the workspace service"); }
  };
  const ask = async (kind, stepId) => {
    F.sent = kind; draw();
    try { await S.post(`${base}/${kind}`, stepId ? { step: stepId } : {}); await load(); } catch (e) { F.sent = ""; draw(); toast(e.message, "bad"); }
    watch();
  };
  const startEdit = () => { F.base = flowCopy(F.data.base); F.edit = flowCopy(F.data.base); draw(); };
  const stopEdit = () => { F.edit = F.base = null; draw(); watch(); };

  const stateField = `<label class="field">When<select name="state"><option value="backlog">Leave it in Backlog</option><option value="ready">Send it to the agent now (Ready)</option></select></label>`;
  const wrong = () => {
    const x = step();
    openForm({ title: `Something is wrong in “${x.s.name}”`, submit: "Create ticket",
      html: `<label class="field">What is wrong?<textarea name="text" rows="4" maxlength="3000" required placeholder="What it does now and what it should do"></textarea></label>${stateField}
        <p class="hint">The ticket already says where this is in the code${x.s.anchors && x.s.anchors.length ? `: <code>${esc(x.s.anchors[0].file)}</code>` : ""} and includes the diagram.</p>`,
      onSubmit: async (f, close) => { if (!f.elements.text.value.trim()) throw new Error("Say what is wrong in this step."); const r = await S.post(`${base}/request`, { step: x.s.id, text: f.elements.text.value, state: f.elements.state.value }); close(); toast("Ticket created"); onTicket(r.id, true); } });
  };
  const finish = () => {
    const o = ops(), d = flowDescribe(F.base, F.edit, o);
    const dlg = openForm({ title: "What should happen with these changes?", submit: "Create ticket",
      html: `<ul class="fl-ch">${d.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>
        <label class="fl-pick"><input type="radio" name="how" value="code" checked><span><b>The code should work this way</b><span class="hint">Creates a ticket with the before and after. The map changes when the agent delivers it.</span></span></label>
        <label class="fl-pick"><input type="radio" name="how" value="map"><span><b>Only the drawing is wrong</b><span class="hint">The program already works like this. Fixes the map now, without tokens, and the agent keeps your correction.</span></span></label>
        <div data-code><label class="field">Anything else the agent should know?<textarea name="text" rows="3" maxlength="3000"></textarea></label>${stateField}</div>`,
      onSubmit: async (f, close) => {
        const code = f.elements.how.value === "code";
        const r = await S.post(`${base}/${code ? "request" : "correct"}`, code ? { ops: o, text: f.elements.text.value, state: f.elements.state.value } : { ops: o });
        close(); F.edit = F.base = null; toast(code ? "Ticket created" : "Map corrected"); await load(); watch();
        if (code) onTicket(r.id, true);
      } });
    dlg.dlg.addEventListener("change", (ev) => { if (ev.target.name !== "how") return; const code = ev.target.value === "code"; $("[data-code]", dlg.dlg).hidden = !code; $("button[type=submit]", dlg.dlg).textContent = code ? "Create ticket" : "Fix the map"; });
  };

  host.addEventListener("click", (ev) => {
    const t = ev.target.closest("button, [data-step]");
    if (!t || t.disabled || !F.data) return;
    const D = t.dataset, x = step();
    if ("step" in D) { F.sel = F.sel === D.step ? null : D.step; draw(); const b = $(`[data-step="${CSS.escape(D.step)}"]`, host); if (b) b.focus({ preventScroll: true }); }
    else if ("fold" in D) { F.open.has(D.fold) ? F.open.delete(D.fold) : F.open.add(D.fold); draw(); }
    else if ("go" in D) { F.sel = D.go; const p = flowFind(F.data, D.go); if (p && p.parent) F.open.add(p.parent); draw(); }
    else if ("only" in D) { F.only = F.only === D.only ? "" : D.only; draw(); }
    else if ("ticket" in D) onTicket(D.ticket);
    else if ("run" in D) { F.run = D.run; F.sel = null; draw(); }
    else if ("z" in D) { F.zoom = cvStep(F.z, D.z); canvas(); }
    else if ("unsel" in D) { F.sel = null; draw(); }
    else if ("build" in D) { if (F.data.exists) confirmBox("Redraw the map", "The agent reads the code again and redraws the map. Your corrections and the names that are still true are kept. It costs up to $0.60 of your plan.", "Redraw", () => { ask("build"); }); else ask("build"); }
    else if ("expand" in D) ask("expand", F.sel);
    else if ("wrong" in D) wrong();
    else if ("edit" in D) startEdit();
    else if ("discard" in D) stopEdit();
    else if ("continue" in D) finish();
    else if ("undoCor" in D) S.post(`${base}/correct`, { undo: true }).then(() => { toast("Correction undone"); return load(); }).catch((e) => toast(e.message, "bad"));
    else if ("insert" in D) {
      const [from, to] = D.insert.split("|"), p = flowFind(F.edit, from), e = p.g.edges.find((q) => q.from === from && q.to === to), nid = newId("New step", p.parent);
      p.g.steps.splice(p.g.steps.indexOf(p.s) + 1, 0, { id: nid, name: "New step", kind: "step", note: "", anchors: [] });
      p.g.edges.push({ from: nid, to, label: "" }); e.to = nid; nameIt(nid);
    } else if ("cut" in D) { x.g.edges = x.g.edges.filter((e) => !(e.from === x.s.id && e.to === D.cut)); draw(); }
    else if ("rm" in D) {
      const ins = x.g.edges.filter((e) => e.to === x.s.id), outs = x.g.edges.filter((e) => e.from === x.s.id);
      x.g.edges = x.g.edges.filter((e) => e.from !== x.s.id && e.to !== x.s.id);
      if (ins.length === 1 && outs.length === 1 && ins[0].from !== outs[0].to && !x.g.edges.some((e) => e.from === ins[0].from && e.to === outs[0].to)) x.g.edges.push({ from: ins[0].from, to: outs[0].to, label: ins[0].label || "" });   // the chain closes over the gap
      x.g.steps = x.g.steps.filter((s) => s.id !== x.s.id); if (!x.parent) delete F.edit.detail[x.s.id];
      F.sel = null; draw();
    } else if ("after" in D) {
      const nid = newId("New step", x.parent), outs = x.g.edges.filter((e) => e.from === x.s.id);
      x.g.steps.splice(x.g.steps.indexOf(x.s) + 1, 0, { id: nid, name: "New step", kind: "step", note: "", anchors: [] });
      if (outs.length === 1) { outs[0].from = nid; const lb = outs[0].label; outs[0].label = ""; x.g.edges.push({ from: x.s.id, to: nid, label: lb || "" }); } else x.g.edges.push({ from: x.s.id, to: nid, label: "" });   // on a straight chain it goes in between
      nameIt(nid);
    }
  });
  host.addEventListener("change", (ev) => {
    const t = ev.target, x = step();
    if ("charge" in t.dataset) { S.post(`${base}/owner`, { step: F.sel, owner: t.value }).then(() => { toast(t.value ? "Saved who is in charge" : "Nobody is in charge now"); return load(); }).catch((e) => { toast(e.message, "bad"); draw(); }); return; }
    if (t.id === "fl-run") { F.run = t.value || null; draw(); } else if (F.edit && x && t.dataset.ed) {
      const v = t.value.trim(); if (t.dataset.ed === "name" && !v) { t.value = x.s.name; return; }
      x.s[t.dataset.ed] = v; canvas(); $("#fl-side", host).firstElementChild.outerHTML = changesCard();
    } else if (F.edit && x && "label" in t.dataset) { const e = x.g.edges.find((q) => q.from === x.s.id && q.to === t.dataset.label); if (e) e.label = t.value.trim(); canvas(); $("#fl-side", host).firstElementChild.outerHTML = changesCard(); }
    else if (F.edit && x && "connect" in t.dataset && t.value) { x.g.edges.push({ from: x.s.id, to: t.value, label: "" }); draw(); }
  });
  return { show: async (task, stepId) => { host.hidden = false; if (task) F.want = task; if (!F.data) host.innerHTML = loading; await load(); if (stepId && F.data && !gone()) { const p = flowFind(F.data, stepId); if (p) { F.sel = stepId; if (p.parent) F.open.add(p.parent); draw(); } } watch(); }, busy: () => !!F.edit };
}
