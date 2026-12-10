/* Shared widgets: dropdown menus, favourites/recents (localStorage), split button, global search, key/value editor. */
"use strict";

/* ---------- dropdown menu ---------- */
function openMenu(anchor, items) {
  document.querySelectorAll(".menu").forEach((m) => m.remove());
  const m = document.createElement("div");
  m.className = "menu";
  m.setAttribute("role", "menu");
  m.innerHTML = items.map((it, i) => it === "-" ? "<hr>" : `<button type="button" role="menuitem" data-i="${i}" class="${it.danger ? "danger" : ""}" ${it.disabled ? `disabled title="${esc(it.disabled)}"` : ""}>${it.icon || ""}${esc(it.label)}</button>`).join("");
  document.body.appendChild(m);
  const r = anchor.getBoundingClientRect();
  const left = Math.min(Math.max(8, r.left), window.innerWidth - m.offsetWidth - 8);
  m.style.left = left + "px";
  m.style.top = Math.min(r.bottom + 4, window.innerHeight - m.offsetHeight - 8) + "px";
  const close = () => { m.remove(); document.removeEventListener("mousedown", away, true); document.removeEventListener("keydown", esc2, true); };
  const away = (ev) => { if (!m.contains(ev.target) && ev.target !== anchor) close(); };
  const esc2 = (ev) => { if (ev.key === "Escape") close(); };
  m.addEventListener("click", (ev) => { const b = ev.target.closest("button"); if (!b) return; close(); items[Number(b.dataset.i)].onClick(); });
  document.addEventListener("mousedown", away, true);
  document.addEventListener("keydown", esc2, true);
  return close;
}

/* ---------- favourites and recents ---------- */
const store = {
  get(k, d) { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* sin almacenamiento */ } },
};
const favs = {
  all: () => store.get("memo.favs", []),
  has: (id) => favs.all().includes(id),
  toggle(id) { const a = favs.all(); const i = a.indexOf(id); if (i >= 0) a.splice(i, 1); else a.push(id); store.set("memo.favs", a); return i < 0; },
};
const recents = {
  all: () => store.get("memo.recent", []),
  add(id) { const a = recents.all().filter((x) => x.id !== id); a.unshift({ id, t: Date.now() }); store.set("memo.recent", a.slice(0, 30)); },
};
const starBtn = (id) => `<button type="button" class="icon-btn ${favs.has(id) ? "on" : ""}" data-star="${esc(id)}" aria-label="Favourite" title="Favourite">${favs.has(id) ? ICON.starOn : ICON.star}</button>`;
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-star]");
  if (!b) return;
  const on = favs.toggle(b.dataset.star);
  b.classList.toggle("on", on);
  b.innerHTML = on ? ICON.starOn : ICON.star;
});

/* ---------- misc ---------- */
const copyText = async (t) => { try { await navigator.clipboard.writeText(t); toast("Copied"); } catch { toast("Copy is not available here", "bad"); } };
document.addEventListener("click", (ev) => { const b = ev.target.closest("[data-copy]"); if (b) copyText(b.dataset.copy); });
const crumb = (parts) => parts.map((p, i) => (i < parts.length - 1 ? `${p}<span class="sep">${ICON.chev.replace("<svg", '<svg width="12" height="12"')}</span>` : p)).join("");

/* key/value rows. kvEditor(container, {title, rows:[[k,v]], placeholderV}) -> {get()} */
function kvEditor(box, rows, { keyLabel = "Key", valueLabel = "Value", plain = true } = {}) {
  const row = (k = "", v = "") => `<div class="kvrow"><input data-k value="${esc(k)}" placeholder="${keyLabel.toLowerCase()}" aria-label="${keyLabel}" autocomplete="off"><input data-v ${plain ? "" : 'type="password"'} value="${esc(v)}" placeholder="${valueLabel.toLowerCase()}" aria-label="${valueLabel}" autocomplete="off"><button type="button" class="btn icon ghost" data-rm aria-label="Remove">${ICON.trash}</button></div>`;
  box.innerHTML = `<div class="kvhead"><span>${keyLabel}</span><span>${valueLabel}</span><span></span></div><div data-rows>${rows.map(([k, v]) => row(k, v)).join("")}</div><button type="button" class="btn small" data-add>${ICON.plus} Add</button>`;
  box.addEventListener("click", (ev) => {
    if (ev.target.closest("[data-add]")) $("[data-rows]", box).insertAdjacentHTML("beforeend", row());
    const rm = ev.target.closest("[data-rm]");
    if (rm) rm.closest(".kvrow").remove();
  });
  return { get: () => [...box.querySelectorAll(".kvrow")].map((r) => [$("[data-k]", r).value.trim(), $("[data-v]", r).value]).filter(([k]) => k) };
}

/* ---------- global search ---------- */
(function globalSearch() {
  const input = $("#gsearch"), box = $("#gresults");
  let index = null;
  const build = async () => {
    const [jobs, skills, mcp, tree] = await Promise.all([S.get("/jobs").then((r) => r.jobs).catch(() => []), S.get("/skills").then((r) => r.skills).catch(() => []), S.get("/mcp").then((r) => r.servers).catch(() => []), S.get("/catalog/tree").then((r) => r.catalogs).catch(() => [])]);
    const objs = tree.flatMap((c) => c.schemas.flatMap((s) => [...s.volumes.map((v) => ({ label: `${c.name}.${s.name}.${v.name}`, kind: "Volume", icon: ICON.volume, href: `#/catalog/volume/${c.name}.${s.name}.${v.name}` })), ...s.tables.map((t) => ({ label: `${c.name}.${s.name}.${t.name}`, kind: "Table", icon: ICON.table, href: `#/catalog/table/${c.name}.${s.name}.${t.name}` }))]));
    index = [
      ...jobs.map((j) => ({ label: j.name, kind: "Job", icon: ICON.jobs, href: "#/jobs/" + j.key })),
      ...skills.map((s) => ({ label: s.name, kind: "Skill", icon: ICON.agent, href: "#/skills/" + s.name })),
      ...mcp.map((m) => ({ label: m.name, kind: "MCP server", icon: ICON.bolt, href: "#/mcp" })),
      ...objs,
    ];
  };
  const show = () => {
    const q = input.value.trim().toLowerCase();
    if (!q || !index) { box.hidden = true; return; }
    const hits = index.filter((x) => x.label.toLowerCase().includes(q)).slice(0, 8);
    box.innerHTML = hits.length ? hits.map((h) => `<a href="${esc(h.href)}">${h.icon}<span>${esc(h.label)}</span><small>${h.kind}</small></a>`).join("") : `<div class="empty" style="padding:14px">No results</div>`;
    box.hidden = false;
  };
  input.addEventListener("focus", async () => { if (!index) await build(); show(); });
  input.addEventListener("input", async () => { if (!index) await build(); show(); });
  input.addEventListener("keydown", (ev) => { if (ev.key === "Escape") { box.hidden = true; input.blur(); } if (ev.key === "Enter") { const a = box.querySelector("a"); if (a) { location.hash = a.getAttribute("href"); box.hidden = true; input.blur(); } } });
  document.addEventListener("click", (ev) => { if (!ev.target.closest(".gsearch")) box.hidden = true; else if (ev.target.closest("#gresults a")) { box.hidden = true; input.value = ""; index = null; } });
  document.addEventListener("keydown", (ev) => { if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === "k") { ev.preventDefault(); input.focus(); } });
})();

/* ---------- + New menu ---------- */
$("#new-btn").addEventListener("click", (ev) => openMenu(ev.currentTarget, [
  { label: "Job", icon: ICON.jobs, onClick: () => { location.hash = "#/jobs?new"; if (location.hash === "#/jobs?new") route(); } },
  { label: "Skill", icon: ICON.agent, onClick: () => { location.hash = "#/skills?new"; } },
  { label: "MCP server", icon: ICON.bolt, onClick: () => { location.hash = "#/mcp?new"; } },
]));
