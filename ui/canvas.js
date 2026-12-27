/* The canvas shared by Flows and Jobs: cards with a type icon, right-angle arrows with rounded corners, labels on the arrow and one zoom bar.
   The COLOR of a card says what kind of step it is; its STATE goes in a badge with an icon, so nothing depends on color alone. Our own drawing, no library (see docs/referentes.md). */
"use strict";
const CV_BADGE = { ok: ICON.check, bad: ICON.cross, warn: ICON.warn, run: '<span class="spin" aria-hidden="true"></span>', idle: ICON.zout, new: ICON.plus, touch: ICON.pencil };

/* A right-angle path through the points, with rounded corners. */
function cvPath(pts, r = 8) {
  let d = `M${pts[0][0]} ${pts[0][1]}`;
  for (let i = 1; i < pts.length; i++) {
    const [x, y] = pts[i], [px, py] = pts[i - 1], n = pts[i + 1];
    if (!n) { d += ` L${x} ${y}`; break; }
    const a = Math.min(r, Math.hypot(x - px, y - py) / 2), b = Math.min(r, Math.hypot(n[0] - x, n[1] - y) / 2);
    if (!a || !b) continue;
    d += ` L${x - Math.sign(x - px) * a} ${y - Math.sign(y - py) * a} Q${x} ${y} ${x + Math.sign(n[0] - x) * b} ${y + Math.sign(n[1] - y) * b}`;
  }
  return d;
}
/* An arrow that stops just before the last point, pointing the way it arrives. */
function cvArrow(pts, cls = "") {
  const e = pts[pts.length - 1], p = pts[pts.length - 2], dx = Math.sign(e[0] - p[0]), dy = Math.sign(e[1] - p[1]);
  const end = [e[0] - dx * 6, e[1] - dy * 6], tip = dx ? `M${end[0]} ${e[1] - 4}v8l${dx * 6} -4z` : `M${e[0] - 4} ${end[1]}h8l-4 ${dy * 6}z`;
  return `<g class="cv-edge ${cls}"><path d="${cvPath([...pts.slice(0, -1), end])}"/><path class="tip" d="${tip}"/></g>`;
}
const cvLabel = (x, y, text, cls = "") => (text ? `<span class="cv-lab ${cls}" style="left:${x}px;top:${y}px">${esc(text)}</span>` : "");
const cvIcon = (tone, icon) => `<span class="cv-ic" style="--tone:var(--t-${tone})">${icon}</span>`;
const cvBadge = (kind, text) => `<span class="cv-badge ${kind}">${text ? `<span>${esc(text)}</span>` : ""}<i>${CV_BADGE[kind] || ICON.idle}</i></span>`;
/* One card. It is a real button: keyboard and screen readers work. */
function cvCard({ id, attr = "step", x, y, w, h, tone, icon, title, sub = "", badge = "", cls = "", sel = false, hint = "", who = "", foot = "" }) {
  return `<button type="button" class="cv-card ${cls} ${sel ? "sel" : ""}" data-${attr}="${esc(id)}" aria-pressed="${sel}" title="${esc(hint || title)}" style="--tone:var(--t-${tone});left:${x}px;top:${y}px;width:${w}px;height:${h}px">
    ${cvIcon(tone, icon)}<span class="cv-tx"><b>${esc(title)}</b>${sub ? `<small>${esc(sub)}</small>` : ""}${foot}</span>${badge}${who}</button>`;
}
const cvZoomBar = () => `<div class="cv-zoom"><button type="button" data-z="0.83" title="Zoom out" aria-label="Zoom out">${ICON.zout}</button><button type="button" data-z="0" title="Fit" aria-label="Fit">${ICON.fit}</button><button type="button" data-z="1.2" title="Zoom in" aria-label="Zoom in">${ICON.zin}</button></div>`;
const cvFrame = (id) => `<div class="cv" id="${id}"><div class="cv-scroll"><div class="cv-size"><div class="cv-graph"></div></div></div>${cvZoomBar()}</div>`;
const cvStep = (zoom, z) => (z === "0" ? 0 : Math.max(0.4, Math.min(1.6, (zoom || 1) * Number(z))));
/* Puts a drawing {W, H, svg, html} in its frame. zoom 0 = fit the width. Returns the zoom used. */
function cvPaint(frame, d, zoom) {
  const box = $(".cv-scroll", frame), g = $(".cv-graph", frame), keep = [box.scrollLeft, box.scrollTop], room = box.clientWidth || d.W;
  const h = d.middle ? Math.max(320, Math.min(innerHeight - 262, d.H + 90)) : 0;
  if (h) box.style.height = h + "px";                       // a small graph does not need a tall canvas
  const z = zoom || Math.max(d.middle ? 0.66 : 0.6, Math.min(1, (room - 8) / d.W));
  g.style.cssText = `width:${d.W}px;height:${d.H}px;transform:scale(${z});margin-left:${Math.max(0, (room - d.W * z) / 2)}px;margin-top:${d.middle ? Math.max(0, (box.clientHeight - d.H * z) / 2) : 0}px`;
  $(".cv-size", frame).style.cssText = `width:${d.W * z}px;height:${d.H * z}px`;
  g.innerHTML = `<svg width="${d.W}" height="${d.H}" aria-hidden="true">${d.svg}</svg>${d.html}`;
  [box.scrollLeft, box.scrollTop] = keep;
  return z;
}
/* The bar between a drawing and its panel: drag, arrow keys, or double-click to go back to `start`. The width goes to the parent as --side and is remembered in this
   browser under `key`. `repaint` fits the drawing again. */
const cvSplitBar = (id) => `<div class="cv-split" id="${id}" role="separator" tabindex="0" aria-orientation="vertical" aria-label="Panel width" title="Drag to resize. Double-click to reset."></div>`;
function cvSplit(bar, { key, start, min = 280 }, repaint) {
  const cols = bar.parentElement, most = () => Math.max(min, Math.round((cols.clientWidth || 1600) * 0.6));      // 0 = drawn while hidden: keep the saved width
  let w = start;
  const put = (n) => { w = Math.round(Math.max(min, Math.min(most(), n))); cols.style.setProperty("--side", w + "px"); bar.setAttribute("aria-valuenow", w); bar.setAttribute("aria-valuemin", min); bar.setAttribute("aria-valuemax", most()); };
  const set = (n) => { put(n); try { localStorage.setItem(key, w); } catch { /* sin storage */ } repaint(); };
  let saved = 0;
  try { saved = Number(localStorage.getItem(key)); } catch { /* sin storage */ }
  put(saved || start);
  bar.onpointerdown = (e) => {
    if (e.button) return;
    e.preventDefault(); bar.focus(); bar.setPointerCapture(e.pointerId); bar.classList.add("on");
    const x = e.clientX, from = w;
    bar.onpointermove = (m) => set(from + x - m.clientX);
    bar.onlostpointercapture = () => { bar.onpointermove = bar.onlostpointercapture = null; bar.classList.remove("on"); };
  };
  bar.ondblclick = () => set(start);
  bar.onkeydown = (e) => { const d = { ArrowLeft: 24, ArrowRight: -24 }[e.key]; if (d) { e.preventDefault(); set(w + d); } };
}
