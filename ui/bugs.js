/* memo-agente workspace — «Report a bug» side panel (top right).
   Flow: Alt+B → one sentence → Enter. Similar open issues are looked up while you type; one that is very close shows as a chip that adds your
   case to it (comment + 👍, with a few seconds to undo). Everything else is optional, under "+ details".
   Writes only through /api/settings/bugs/*. What will be attached is always listed in the form. */
"use strict";

const BUG_ICON = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M5.5 5.5a2.5 2.5 0 015 0v3.5a2.5 2.5 0 01-5 0zM8 6.5V12M5.5 8H3M10.5 8H13M5.7 4.2L4 2.8M10.3 4.2L12 2.8M5.6 10.6L3.8 12.2M10.4 10.6l1.8 1.6"/></svg>';

const Bug = {
  open: false, cfg: null, shot: null, path: null, snapshot: [], mode: "errors", picked: new Set(), errors: [], matches: [], checked: null, seq: 0, timer: null, undo: null, busy: false,
  waitMs: 600, undoMs: 4000,
  failed: (p) => !p.status || p.status >= 400,
  sendable: () => {
    if (Bug.mode === "none") return [];
    if (Bug.mode === "errors") return Bug.snapshot.filter(Bug.failed);
    if (Bug.mode === "pick") return Bug.snapshot.filter((p) => Bug.picked.has(p.id));
    return Bug.snapshot;
  },
  payload(withImages) {
    const f = $("#bug-form");
    const p = {
      title: f.elements.title.value.trim(), found: f.elements.found.value.trim(), expected: f.elements.expected.value.trim(), page: Bug.page || location.hash || "#/",
      requests: Bug.sendable().map((r) => ({ method: r.method, path: r.path, status: r.status, ms: r.ms })),
      errors: Bug.errors, browser: navigator.userAgent.slice(0, 120), viewport: innerWidth + "x" + innerHeight,
    };
    if (withImages) { p.screenshot = Bug.shot || ""; p.path_screenshot = Bug.path || ""; }
    return p;
  },
};

/* Downscale to at most 1600 px so a retina screenshot doesn't weigh megabytes; PNG first, JPEG if it is still big. */
function bugImage(file) {
  return new Promise((resolve, reject) => {
    if (!file || !/^image\/(png|jpeg|webp)$/.test(file.type)) return reject(new Error("Use a PNG, JPEG or WebP image."));
    const url = URL.createObjectURL(file), img = new Image();
    img.onload = () => {
      const k = Math.min(1, 1600 / Math.max(img.width, img.height));
      const c = document.createElement("canvas");
      c.width = Math.max(1, Math.round(img.width * k)); c.height = Math.max(1, Math.round(img.height * k));
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      URL.revokeObjectURL(url);
      let out = c.toDataURL("image/png");
      if (out.length > 1_400_000) out = c.toDataURL("image/jpeg", 0.82);
      resolve(out);
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error("That file could not be read as an image.")); };
    img.src = url;
  });
}

function bugSlot(key, title, hint) {
  return `<div class="bug-slot" data-slot="${key}" tabindex="0" role="group" aria-label="${esc(title)}">
    <strong>${esc(title)}</strong><span class="hint">${esc(hint)}</span>
    <div class="bug-shot" hidden><img alt="${esc(title)} preview"><button type="button" class="btn small" data-clear>Remove</button></div>
    <label class="btn small bug-pick">Choose image<input type="file" accept="image/png,image/jpeg,image/webp" hidden></label>
  </div>`;
}

function bugRequestsHtml() {
  const all = Bug.snapshot, err = all.filter(Bug.failed);
  const opt = (v, label) => `<label class="bug-opt"><input type="radio" name="bugmode" value="${v}"${Bug.mode === v ? " checked" : ""}> ${label}</label>`;
  const list = Bug.mode === "pick" ? `<div class="bug-reqs" role="group" aria-label="Requests to attach">${all.slice().reverse().map((r) =>
    `<label class="bug-req${Bug.failed(r) ? " bad" : ""}"><input type="checkbox" data-id="${r.id}"${Bug.picked.has(r.id) ? " checked" : ""}> <code>${esc(r.method)}</code> <span>${esc(r.path)}</span> <em>${r.status || "failed"}</em></label>`).join("") || '<p class="hint">No requests recorded yet.</p>'}</div>` : "";
  return `${opt("all", `All requests (${all.length})`)}${opt("errors", `Only the ones that failed (${err.length})`)}${opt("none", "None")}${opt("pick", "Let me pick one by one")}${list}
    <p class="hint">Attached: <strong>${Bug.sendable().length}</strong>. Only method, path, status and time are sent — never headers, bodies or tokens.</p>`;
}

function bugAttached() {
  const n = Bug.sendable().length, e = Bug.errors.length, shots = [Bug.shot, Bug.path].filter(Boolean).length;
  const bit = (k, one) => `${k} ${one}${k === 1 ? "" : "s"}`;
  const kind = Bug.mode === "errors" ? "failed request" : "request";
  return `Attached: screen <code>${esc(Bug.page || "#/")}</code> · ${bit(n, kind)} · ${bit(e, "page error")}${shots ? ` · ${bit(shots, "screenshot")}` : ""}`;
}

function bugForm() {
  const off = Bug.cfg && !Bug.cfg.connected;
  const warn = off ? '<div class="bug-warn">Connect GitHub in <a href="#/connections">Connections</a> to file reports.</div>' : "";
  return `${warn}<form id="bug-form" novalidate>
    <label class="field">What happened?<textarea name="found" rows="3" maxlength="4000" required placeholder="One sentence is enough. Paste a screenshot anytime."></textarea></label>
    <div id="bug-similar" aria-live="polite"></div>
    <p class="hint" id="bug-attached">${bugAttached()}</p>
    <details class="bug-more"><summary>+ details</summary>
      <label class="field">What did you expect?<textarea name="expected" rows="2" maxlength="4000"></textarea></label>
      <label class="field">Title <span class="hint">the first line of what happened is used otherwise</span><input name="title" maxlength="100" autocomplete="off"></label>
      ${bugSlot("shot", "Screenshot of the problem", "Choose a file, or paste it anywhere in this panel (Ctrl/⌘+V).")}
      ${bugSlot("path", "Screenshot of how you got here", "Select this box and paste, or choose a file.")}
      <fieldset class="bug-fs"><legend>Requests this page made</legend><div id="bug-requests">${bugRequestsHtml()}</div></fieldset>
      ${Bug.errors.length ? `<fieldset class="bug-fs"><legend>Errors on this page</legend>${Bug.errors.map((e) => `<div class="bug-req bad"><span title="${esc(e.message)}">${esc(e.message)}</span> <em>${esc(e.at)}</em></div>`).join("")}<button type="button" class="btn small" data-noerrors>Don't attach them</button></fieldset>` : ""}
    </details>
    <p class="hint bug-public">Filed in <code>${esc((Bug.cfg && Bug.cfg.repo) || "the repository")}</code>. Anyone who can see that repository will see all of this — don't include secrets or personal data.</p>
    <div class="form-error" id="bug-error" role="alert" hidden></div>
    <div class="bug-actions"><button type="button" class="btn" data-bug-close>Cancel</button><span class="grow"></span><span class="hint">Enter sends · Shift+Enter new line</span><button type="submit" class="btn primary"${off ? " disabled" : ""}>Send</button></div>
  </form>`;
}

/* While you type: a very close issue is a chip (one click adds your case to it); the rest are only links. */
function bugSimilarHtml() {
  const near = Bug.matches.filter((x) => x.close).slice(0, 2), rest = Bug.matches.filter((x) => !x.close).slice(0, 3);
  if (Bug.undo) return `<div class="bug-chip on"><span class="spin" aria-hidden="true"></span> Adding your case to #${Bug.undo.n}… <button type="button" class="btn small" data-undo>Undo</button></div>`;
  return near.map((x) => `<div class="bug-chip"><button type="button" class="btn small primary" data-join="${x.number}">Is it #${x.number}?</button>
      <a href="${esc(x.url)}" target="_blank" rel="noopener noreferrer">${esc(x.title)}</a> <span class="hint">${esc(x.reasons.join(" · "))} · 👍 ${x.votes}</span></div>`).join("")
    + (rest.length ? `<p class="hint">Related: ${rest.map((x) => `<a href="${esc(x.url)}" target="_blank" rel="noopener noreferrer" title="${esc(x.title)}">#${x.number}</a>`).join(", ")}</p>` : "");
}
function bugSimilarDraw() {
  const box = $("#bug-similar");
  if (!box) return;
  box.innerHTML = bugSimilarHtml();
  box.querySelectorAll("[data-join]").forEach((b) => b.addEventListener("click", () => bugJoin(Number(b.dataset.join))));
  const u = $("[data-undo]", box);
  if (u) { u.addEventListener("click", bugUndo); u.focus(); }
}
async function bugLook() {                                                                  // last answer wins; a failure never blocks sending
  const f = $("#bug-form"), text = f ? f.elements.found.value.trim() : "", me = ++Bug.seq;
  clearTimeout(Bug.timer);
  if (text.length < 8 || (Bug.cfg && !Bug.cfg.connected)) { Bug.matches = []; Bug.checked = text; bugSimilarDraw(); return; }
  try {
    const r = await S.post("/bugs/similar", Bug.payload(false));
    if (me !== Bug.seq) return;
    Bug.matches = r.matches || [];
  } catch { if (me !== Bug.seq) return; Bug.matches = []; }
  Bug.checked = text;
  bugSimilarDraw();
}
function bugJoin(n) {
  if (Bug.busy || Bug.undo) return;
  Bug.undo = { n, timer: setTimeout(() => { Bug.undo = null; bugSimilarDraw(); bugSend({ mode: "join", issue: n }); }, Bug.undoMs) };
  bugSimilarDraw();
}
function bugUndo() {
  if (!Bug.undo) return;
  clearTimeout(Bug.undo.timer); Bug.undo = null; bugSimilarDraw();
  const f = $("#bug-form"); if (f) f.elements.found.focus();
}

function bugDone(r) {
  const joined = r.mode === "join";
  return `<div class="bug-step"><h3>${joined ? "Added to the existing issue" : "Issue created"}</h3>
    <p><a href="${esc(r.url)}" target="_blank" rel="noopener noreferrer">#${r.number} ${esc(r.title || "")}</a></p>
    ${joined ? `<p class="hint">Your comment and 👍 are in. It now has ${r.votes} 👍.</p>` : ""}
    <div class="bug-actions"><span class="grow"></span><button type="button" class="btn primary" data-bug-close>Done</button></div></div>`;
}

function bugFail(e) { const b = $("#bug-error"); if (b) { b.textContent = e.message || String(e); b.hidden = false; } }
function bugBusy(on, btn) { Bug.busy = on; if (btn) { btn.disabled = on; btn.dataset.label = btn.dataset.label || btn.textContent; btn.textContent = on ? "Working…" : btn.dataset.label; } }

const bugAttachedDraw = () => { const a = $("#bug-attached"); if (a) a.innerHTML = bugAttached(); };

function bugRender(html) {
  const body = $("#bug-body");
  body.innerHTML = html;
  const form = $("#bug-form");
  if (form) {
    form.addEventListener("submit", bugSubmit);
    const found = form.elements.found;
    found.addEventListener("keydown", (ev) => { if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); bugSubmit(ev); } });
    found.addEventListener("input", () => { clearTimeout(Bug.timer); Bug.timer = setTimeout(bugLook, Bug.waitMs); });
    body.querySelectorAll(".bug-slot").forEach(bugWireSlot);
    $("#bug-requests").addEventListener("change", (ev) => {
      if (ev.target.name === "bugmode") Bug.mode = ev.target.value;
      else if (ev.target.dataset.id) { const id = Number(ev.target.dataset.id); ev.target.checked ? Bug.picked.add(id) : Bug.picked.delete(id); }
      $("#bug-requests").innerHTML = bugRequestsHtml();
      bugAttachedDraw();
    });
    const ne = $("[data-noerrors]", body);
    if (ne) ne.addEventListener("click", () => { Bug.errors = []; ne.closest("fieldset").remove(); bugAttachedDraw(); });
    ["shot", "path"].forEach((k) => bugShow(k));
  }
  body.querySelectorAll("[data-bug-close]").forEach((b) => b.addEventListener("click", bugClose));
}

function bugShow(key) {
  const slot = $(`.bug-slot[data-slot="${key}"]`), data = Bug[key];
  if (!slot) return;
  $(".bug-shot", slot).hidden = !data;
  if (data) $(".bug-shot img", slot).src = data;
  bugAttachedDraw();
}
const bugPasted = (ev) => [...(ev.clipboardData ? ev.clipboardData.files : [])].find((x) => x.type.startsWith("image/"));
function bugWireSlot(slot) {
  const key = slot.dataset.slot;
  const take = async (file) => { try { Bug[key] = await bugImage(file); bugShow(key); } catch (e) { bugFail(e); } };
  $("input[type=file]", slot).addEventListener("change", (ev) => { take(ev.target.files[0]); ev.target.value = ""; });
  $("[data-clear]", slot).addEventListener("click", () => { Bug[key] = null; bugShow(key); });
  slot.addEventListener("paste", (ev) => {
    const f = bugPasted(ev);
    if (f) { ev.preventDefault(); ev.stopPropagation(); take(f); }
  });
}

/* Enter: creates the issue. If the text was not compared yet it is compared first, and a very close match stops the sending ONCE so you can pick it. */
async function bugSubmit(ev) {
  ev.preventDefault();
  if (Bug.busy || Bug.undo) return;
  const f = $("#bug-form"), text = f.elements.found.value.trim();
  $("#bug-error").hidden = true;
  if (!text) { bugFail(new Error("Write what happened.")); return; }
  if (Bug.cfg && !Bug.cfg.connected) { bugFail(new Error("Connect GitHub first.")); return; }
  const btn = $("button[type=submit]", f);
  if (Bug.checked !== text) {
    bugBusy(true, btn);
    await bugLook();
    bugBusy(false, btn);
    if (Bug.matches.some((x) => x.close)) { btn.textContent = btn.dataset.label = "Send as a new report"; return; }
  }
  bugSend({ mode: "new" });
}

async function bugSend(extra) {
  if (Bug.busy || !$("#bug-form")) return;
  const btn = $("#bug-form button[type=submit]");
  clearTimeout(Bug.timer); Bug.seq++;
  bugBusy(true, btn);
  try {
    const r = await S.post("/bugs/report", { ...Bug.payload(true), ...extra });
    Bug.shot = Bug.path = null; Bug.picked.clear();
    bugRender(bugDone(r));
    const done = $("#bug-body .btn.primary"); if (done) done.focus();
    toast(r.mode === "join" ? "Added to issue #" + r.number : "Issue #" + r.number + " created");
  } catch (e) { bugFail(e); } finally { bugBusy(false, btn); }
}

async function bugOpen() {
  const drawer = $("#bug-drawer");
  Bug.page = location.hash || "#/";
  Bug.snapshot = NET_LOG.slice();
  Bug.errors = ERR_LOG.slice();
  Bug.mode = "errors"; Bug.matches = []; Bug.checked = null; Bug.busy = false;
  drawer.hidden = false;
  requestAnimationFrame(() => drawer.classList.add("open"));
  $("#bug-btn").setAttribute("aria-expanded", "true");
  Bug.open = true;
  if (!Bug.cfg) { try { Bug.cfg = await S.get("/bugs/config"); } catch { Bug.cfg = { repo: "", connected: false }; } }
  if (!Bug.open) return;                                                                   // closed while the configuration was loading
  bugRender(bugForm());
  $("#bug-form").elements.found.focus();
}
function bugClose() {
  bugUndo();                                                                               // closing before the undo time ends sends nothing
  clearTimeout(Bug.timer);
  const drawer = $("#bug-drawer");
  drawer.classList.remove("open");
  setTimeout(() => { if (!Bug.open) drawer.hidden = true; }, 200);
  Bug.open = false;
  $("#bug-btn").setAttribute("aria-expanded", "false");
  $("#bug-btn").focus();
}

(function mountBugReport() {
  const top = $(".top");
  if (!top) return;
  const btn = document.createElement("button");
  btn.type = "button"; btn.id = "bug-btn"; btn.className = "btn icon ghost bug-btn";
  btn.setAttribute("aria-label", "Report a bug"); btn.setAttribute("aria-expanded", "false"); btn.title = "Report a bug (Alt+B)"; btn.setAttribute("aria-keyshortcuts", "Alt+B");
  btn.innerHTML = BUG_ICON;
  top.insertBefore(btn, $(".who", top));
  const drawer = document.createElement("aside");
  drawer.id = "bug-drawer"; drawer.className = "bug-drawer"; drawer.hidden = true;
  drawer.setAttribute("role", "dialog"); drawer.setAttribute("aria-label", "Report a bug");
  drawer.innerHTML = '<header><h2>Report a bug</h2><button type="button" class="btn icon ghost" data-bug-close aria-label="Close">×</button></header><div id="bug-body"></div>';
  document.body.appendChild(drawer);
  $("[data-bug-close]", drawer).addEventListener("click", bugClose);
  btn.addEventListener("click", () => (Bug.open ? bugClose() : bugOpen()));
  drawer.addEventListener("paste", (ev) => {                                               // a screenshot pasted anywhere in the panel
    const f = bugPasted(ev);
    if (f && $("#bug-form")) { ev.preventDefault(); bugImage(f).then((d) => { Bug.shot = d; bugShow("shot"); }).catch(bugFail); }
  });
  document.addEventListener("keydown", (ev) => {                                           // `code`: on a Mac, Option+B types another character
    if (ev.altKey && !ev.ctrlKey && !ev.metaKey && !ev.shiftKey && ev.code === "KeyB" && !document.querySelector("dialog[open]")) { ev.preventDefault(); if (!Bug.open) bugOpen(); }
  });
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && Bug.open && !document.querySelector("dialog[open]")) bugClose(); });
})();
