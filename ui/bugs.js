/* memo-agente workspace — «Report a bug» side panel (top right).
   Flow: describe + screenshots + choose requests → check open issues for a similar one → join it (comment + 👍) or create a new one.
   Writes only through /api/settings/bugs/*. What is attached is listed before sending; nothing is sent until the last click. */
"use strict";

const BUG_ICON = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M5.5 5.5a2.5 2.5 0 015 0v3.5a2.5 2.5 0 01-5 0zM8 6.5V12M5.5 8H3M10.5 8H13M5.7 4.2L4 2.8M10.3 4.2L12 2.8M5.6 10.6L3.8 12.2M10.4 10.6l1.8 1.6"/></svg>';

const Bug = {
  open: false, cfg: null, shot: null, path: null, snapshot: [], mode: "errors", picked: new Set(), step: "form", matches: [], busy: false,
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
      title: f.elements.title.value.trim(), found: f.elements.found.value.trim(), expected: f.elements.expected.value.trim(), page: location.hash || "#/",
      requests: Bug.sendable().map((r) => ({ method: r.method, path: r.path, status: r.status, ms: r.ms })),
      browser: navigator.userAgent.slice(0, 120), viewport: innerWidth + "x" + innerHeight,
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

function bugForm() {
  const warn = Bug.cfg && !Bug.cfg.connected ? '<div class="bug-warn">Connect GitHub in <a href="#/connections">Connections</a> to file reports.</div>' : "";
  return `${warn}<form id="bug-form" novalidate>
    <label class="field">Title <span class="hint">optional — the first line of what you found is used otherwise</span><input name="title" maxlength="100" autocomplete="off"></label>
    <label class="field">What did you find?<textarea name="found" rows="4" maxlength="4000" required placeholder="What happened"></textarea></label>
    <label class="field">What did you expect?<textarea name="expected" rows="3" maxlength="4000" required placeholder="What should have happened"></textarea></label>
    ${bugSlot("shot", "Screenshot of the problem", "Choose a file, or select this box and paste (Ctrl/⌘+V).")}
    ${bugSlot("path", "Screenshot of how you got here", "The step before it went wrong.")}
    <fieldset class="bug-fs"><legend>Requests this page made</legend><div id="bug-requests">${bugRequestsHtml()}</div></fieldset>
    <p class="hint bug-public">Filed in <code>${esc((Bug.cfg && Bug.cfg.repo) || "the repository")}</code>. Anyone who can see that repository will see your text, screenshots and requests — don't include secrets or personal data.</p>
    <div class="form-error" id="bug-error" role="alert" hidden></div>
    <div class="bug-actions"><button type="button" class="btn" data-bug-close>Cancel</button><span class="grow"></span><button type="submit" class="btn primary"${Bug.cfg && !Bug.cfg.connected ? " disabled" : ""}>Check for similar reports</button></div>
  </form>`;
}

function bugMatches() {
  const m = Bug.matches;
  const items = m.map((x) => `<li class="bug-match"><a href="${esc(x.url)}" target="_blank" rel="noopener noreferrer"><strong>#${x.number}</strong> ${esc(x.title)}</a>
      <div class="hint">${esc(x.reasons.join(" · ") || "related wording")} · match ${Math.round(x.score * 100)}% · 👍 ${x.votes} · ${x.comments} comment${x.comments === 1 ? "" : "s"}</div>
      <button type="button" class="btn small primary" data-join="${x.number}">It's the same — add my case and 👍</button></li>`).join("");
  return `<div class="bug-step"><h3>${m.length ? "This looks like an existing issue" : "No similar open issue found"}</h3>
    ${m.length ? `<p class="hint">Adding your case posts a comment and a 👍 so it gets attention sooner. Nothing has been sent yet.</p><ul class="bug-matches">${items}</ul>` : '<p class="hint">Nothing has been sent yet.</p>'}
    <div class="form-error" id="bug-error" role="alert" hidden></div>
    <div class="bug-actions"><button type="button" class="btn" data-back>Back</button><span class="grow"></span><button type="button" class="btn${m.length ? "" : " primary"}" data-new>${m.length ? "None of these — create a new issue" : "Create issue"}</button></div></div>`;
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

function bugRender(html) {
  const body = $("#bug-body");
  body.innerHTML = html;
  const form = $("#bug-form");
  if (form) {
    form.addEventListener("submit", bugCheck);
    body.querySelectorAll(".bug-slot").forEach(bugWireSlot);
    $("#bug-requests").addEventListener("change", (ev) => {
      if (ev.target.name === "bugmode") Bug.mode = ev.target.value;
      else if (ev.target.dataset.id) { const id = Number(ev.target.dataset.id); ev.target.checked ? Bug.picked.add(id) : Bug.picked.delete(id); }
      $("#bug-requests").innerHTML = bugRequestsHtml();
    });
    ["shot", "path"].forEach((k) => bugShow(k));
  }
  body.querySelectorAll("[data-bug-close]").forEach((b) => b.addEventListener("click", bugClose));
  const back = $("[data-back]", body); if (back) back.addEventListener("click", () => { bugRestore(); });
  const nw = $("[data-new]", body); if (nw) nw.addEventListener("click", () => bugSend({ mode: "new" }, nw));
  body.querySelectorAll("[data-join]").forEach((b) => b.addEventListener("click", () => bugSend({ mode: "join", issue: Number(b.dataset.join) }, b)));
}

let bugDraft = null;      // what was typed, to restore it when going back from the matches
function bugRestore() {
  bugRender(bugForm());
  const f = $("#bug-form");
  if (bugDraft) { f.elements.title.value = bugDraft.title; f.elements.found.value = bugDraft.found; f.elements.expected.value = bugDraft.expected; }
}

function bugShow(key) {
  const slot = $(`.bug-slot[data-slot="${key}"]`), data = Bug[key];
  if (!slot) return;
  $(".bug-shot", slot).hidden = !data;
  if (data) $(".bug-shot img", slot).src = data;
}
function bugWireSlot(slot) {
  const key = slot.dataset.slot;
  const take = async (file) => { try { Bug[key] = await bugImage(file); bugShow(key); } catch (e) { bugFail(e); } };
  $("input[type=file]", slot).addEventListener("change", (ev) => { take(ev.target.files[0]); ev.target.value = ""; });
  $("[data-clear]", slot).addEventListener("click", () => { Bug[key] = null; bugShow(key); });
  slot.addEventListener("paste", (ev) => {
    const f = [...(ev.clipboardData ? ev.clipboardData.files : [])].find((x) => x.type.startsWith("image/"));
    if (f) { ev.preventDefault(); take(f); }
  });
}

async function bugCheck(ev) {
  ev.preventDefault();
  const f = $("#bug-form"), btn = $("button[type=submit]", f);
  $("#bug-error").hidden = true;
  if (!f.elements.found.value.trim() || !f.elements.expected.value.trim()) return bugFail(new Error("Describe what you found and what you expected."));
  bugDraft = { title: f.elements.title.value, found: f.elements.found.value, expected: f.elements.expected.value };
  bugBusy(true, btn);
  try {
    const r = await S.post("/bugs/similar", Bug.payload(false));
    Bug.matches = r.matches || [];
    bugRender(bugMatches());
  } catch (e) { bugFail(e); } finally { bugBusy(false, btn); }
}

async function bugSend(extra, btn) {
  if (Bug.busy) return;
  bugBusy(true, btn);
  try {
    const body = { ...bugPayloadFromDraft(), ...extra };
    const r = await S.post("/bugs/report", body);
    bugDraft = null; Bug.shot = Bug.path = null; Bug.picked.clear();
    bugRender(bugDone(r));
    toast(r.mode === "join" ? "Added to issue #" + r.number : "Issue #" + r.number + " created");
  } catch (e) { bugFail(e); } finally { bugBusy(false, btn); }
}
function bugPayloadFromDraft() {
  return {
    title: (bugDraft.title || "").trim(), found: bugDraft.found.trim(), expected: bugDraft.expected.trim(), page: Bug.page || location.hash || "#/",
    requests: Bug.sendable().map((r) => ({ method: r.method, path: r.path, status: r.status, ms: r.ms })),
    browser: navigator.userAgent.slice(0, 120), viewport: innerWidth + "x" + innerHeight, screenshot: Bug.shot || "", path_screenshot: Bug.path || "",
  };
}

async function bugOpen() {
  const drawer = $("#bug-drawer");
  Bug.page = location.hash || "#/";
  Bug.snapshot = NET_LOG.slice();
  Bug.step = "form"; Bug.mode = "errors";
  drawer.hidden = false;
  requestAnimationFrame(() => drawer.classList.add("open"));
  $("#bug-btn").setAttribute("aria-expanded", "true");
  Bug.open = true;
  if (!Bug.cfg) { try { Bug.cfg = await S.get("/bugs/config"); } catch { Bug.cfg = { repo: "", connected: false }; } }
  bugRestore();
  const first = $("#bug-form input[name=title]"); if (first) first.focus();
}
function bugClose() {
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
  btn.setAttribute("aria-label", "Report a bug"); btn.setAttribute("aria-expanded", "false"); btn.title = "Report a bug";
  btn.innerHTML = BUG_ICON;
  top.insertBefore(btn, $(".who", top));
  const drawer = document.createElement("aside");
  drawer.id = "bug-drawer"; drawer.className = "bug-drawer"; drawer.hidden = true;
  drawer.setAttribute("role", "dialog"); drawer.setAttribute("aria-label", "Report a bug");
  drawer.innerHTML = '<header><h2>Report a bug</h2><button type="button" class="btn icon ghost" data-bug-close aria-label="Close">×</button></header><div id="bug-body"></div>';
  document.body.appendChild(drawer);
  $("[data-bug-close]", drawer).addEventListener("click", bugClose);
  btn.addEventListener("click", () => (Bug.open ? bugClose() : bugOpen()));
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && Bug.open && !document.querySelector("dialog[open]")) bugClose(); });
})();
