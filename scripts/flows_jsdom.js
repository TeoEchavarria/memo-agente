#!/usr/bin/env node
/* Flows tab smoke test with jsdom (no server). Needs `npm i -D jsdom` (or a global jsdom).
   Run: node scripts/flows_jsdom.js   → prints "ok" and exits 0, or throws. */
"use strict";
const fs = require("fs");
const path = require("path");
const assert = require("assert");
const { JSDOM } = require("jsdom");

const UI = path.join(__dirname, "..", "ui");
const SCRIPTS = [...fs.readFileSync(path.join(UI, "index.html"), "utf8").matchAll(/<script src="([^"]+)"><\/script>/g)].map((m) => m[1]);
const CODE = SCRIPTS.map((s) => fs.readFileSync(path.join(UI, s), "utf8")).join("\n;\n");
const st = (id, name, kind = "step", file = "") => ({ id, name, kind, note: "", anchors: file ? [{ repo: "web", file, symbol: "f", line: 7 }] : [] });
const ed = (from, to, label = "") => ({ from, to, label });
const MAP = () => ({ steps: [st("scraping", "Scraping", "start", "src/s.py"), st("clean", "Cleaning"), st("ok", "Valid?", "decision"), st("db", "<b>Save</b>", "data")],
  edges: [ed("scraping", "clean"), ed("clean", "ok"), ed("ok", "db", "Yes"), ed("ok", "scraping", "No")],
  detail: { clean: { steps: [st("clean.a", "Trim"), st("clean.b", "Parse")], edges: [ed("clean.a", "clean.b")] } } });
const RUN = { id: "r1", task: "t1", title: "Fix commas", date: "2026-01-01T10:00:00", state: "failed", outside: ["x.py"], prs: [], summary: "", updated: true, reason: "", touched: ["clean", "clean.b"], next: ["ok"], path: "Cleaning", changes: [] };
const view = (o = {}) => ({ project: "web", exists: true, ...MAP(), base: MAP(), runs: [RUN], stale: ["db"], updated: "2026-01-01T10:00:00", corrections: [], repos: { web: { repo: "t/web", ref: "dev" } }, job: null, blocked: null, ...o });
const PROJECT = { id: "web", teams: [], repos: [{ alias: "web", repo: "t/web", rama_base: "dev", validar: [], ramas: [{ rama: "dev", auto_merge: false }] }], rama_base: "dev", talla: "s", talla_minima: "xs", max_agentes: 1, ambientes: [], token: false };
const tick = (ms = 60) => new Promise((r) => setTimeout(r, ms));

async function page(flow, readOnly = false) {
  const html = fs.readFileSync(path.join(UI, "index.html"), "utf8").replace(/<script src="[^"]+"><\/script>/g, "");
  const dom = new JSDOM(html, { url: "http://localhost/#/projects/web", runScripts: "outside-only", pretendToBeVisual: true });
  const w = dom.window, sent = [], state = { flow };
  w.HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
  w.HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); this.dispatchEvent(new w.Event("close")); };
  w.CSS = { escape: (s) => s.replace(/\./g, "\\.") };
  w.scrollTo = () => {};
  w.fetch = async (url, o = {}) => {
    const p = new URL(url, "http://localhost").pathname.replace("/api/settings", "");
    let body = {};
    if ((o.method || "GET") !== "GET") { sent.push([p, JSON.parse(o.body || "{}")]); body = { id: "t9" }; }
    else if (p === "/me") body = { login: "ana", name: "Ana", scopes: [{ id: "all", label: "All teams" }] };
    else if (p === "/connections") body = { read_only: readOnly };
    else if (p === "/projects/web/environments") body = { environments: [] };
    else if (p === "/projects") body = { projects: [PROJECT], total: 1, scope: "all", sizes: [] };
    else if (p === "/projects/web/flow") body = state.flow;
    else if (p === "/projects/web/requests") body = { requests: [], states: [], sources: [] };
    else if (p === "/projects/activity") body = { read_at: new Date().toISOString(), sources: [], tasks: [], runs: [], total_tasks: 0, max_failures: 2 };
    return { ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(body)) };
  };
  w.eval(CODE);
  for (let i = 0; i < 6; i++) await tick();
  const d = w.document, $ = (s) => d.querySelector(s);
  const click = async (s) => { const e = $(s); assert.ok(e, "missing " + s); assert.ok(!e.disabled, "disabled " + s); e.click(); await tick(); };
  const set = async (s, v) => { const e = $(s); assert.ok(e, "missing " + s); e.value = v; e.dispatchEvent(new w.Event("change", { bubbles: true })); await tick(); };
  const submit = async () => { $("dialog[open] form").dispatchEvent(new w.Event("submit", { bubbles: true, cancelable: true })); await tick(); await tick(); };
  await click('#seg [data-tab="flows"]');
  await tick();
  return { w, d, $, click, set, submit, sent, state };
}

(async () => {
  // 1. the map: one button per step, the back arrow does not hang the layout, names are escaped, failed and outdated marks
  let p = await page(view());
  assert.strictEqual(p.d.querySelectorAll("#fl-canvas [data-step]").length, 4);
  assert.strictEqual(p.$("#fl-canvas [data-step] b b"), null);
  assert.strictEqual(p.d.querySelectorAll("#fl-canvas .cv-edge").length, 4);
  assert.strictEqual(p.d.querySelectorAll(".cv-card.failed").length, 1);
  assert.ok(p.$('[data-step="db"]').textContent.includes("Outdated?"));
  assert.ok(p.$("#fl-side").textContent.includes("x.py"));
  // 2. only the step you open shows its inside
  await p.click('.cv-fold[data-fold="clean"]');
  assert.strictEqual(p.d.querySelectorAll("#fl-canvas [data-step]").length, 6);
  await p.click('.cv-fold[data-fold="clean"]');
  // 3. the selected step links to its line on GitHub, and "Something is wrong here" sends that step
  await p.click('[data-step="scraping"]');
  assert.strictEqual(p.$(".fl-step a.mono").href, "https://github.com/t/web/blob/dev/src/s.py#L7");
  await p.click("[data-wrong]");
  p.$('dialog[open] [name="text"]').value = "It skips page 2";
  await p.submit();
  assert.deepStrictEqual(p.sent.pop(), ["/projects/web/flow/request", { step: "scraping", text: "It skips page 2", state: "backlog" }]);

  // 3b. a change merged before the map: grouped apart, and it highlights its steps instead of opening a thread
  p = await page(view({ runs: [RUN, { ...RUN, id: "h1", task: "", by: "hand", state: "merged", title: "Old change", touched: ["db"], next: [], path: "Save", outside: [], prs: [{ url: "https://github.com/t/web/pull/3", repo: "web", state: "merged" }] }] }));
  assert.strictEqual(p.d.querySelectorAll("#fl-run optgroup").length, 2);
  await p.click('[data-step="db"]');
  await p.click('.fl-step [data-run="h1"]');
  assert.ok(p.$("#fl-side").textContent.includes("By hand") && p.$("#fl-run").value === "h1" && p.d.querySelectorAll(".cv-card.touched").length === 1);

  // 4. edit: remove a step (the chain closes), rename; "the code should work this way" sends the operations as a ticket
  p = await page(view());
  await p.click("[data-edit]");
  assert.ok(p.$("[data-continue]").disabled);
  await p.click('[data-step="clean"]');
  await p.click("[data-rm]");
  await p.click('[data-step="ok"]');
  await p.set('[data-ed="name"]', "Is it valid?");
  await p.click("[data-continue]");
  await p.submit();
  let [url, body] = p.sent.pop();
  assert.strictEqual(url, "/projects/web/flow/request");
  assert.deepStrictEqual(body.ops, [{ op: "step", id: "ok", name: "Is it valid?" }, { op: "edge", from: "scraping", to: "ok", label: "" }, { op: "remove_step", id: "clean" }]);

  // 5. edit: a step in between; "only the drawing is wrong" corrects the map and creates no ticket
  p = await page(view());
  await p.click("[data-edit]");
  await p.click('[data-step="scraping"]');
  await p.click("[data-after]");
  await p.set('[data-ed="name"]', "Parse HTML");
  await p.click("[data-continue]");
  const how = p.$('dialog[open] input[value="map"]');
  how.checked = true; how.dispatchEvent(new p.w.Event("change", { bubbles: true }));
  assert.strictEqual(p.$("dialog[open] button[type=submit]").textContent, "Fix the map");
  await p.submit();
  [url, body] = p.sent.pop();
  assert.strictEqual(url, "/projects/web/flow/correct");
  assert.deepStrictEqual(body.ops.map((o) => o.op), ["step", "remove_edge", "edge", "edge"]);
  assert.strictEqual(p.$("[data-continue]"), null);

  // 5b. the + on an arrow puts the step right there and keeps the condition on the first half
  await p.click("[data-edit]");
  await p.click('[data-insert="ok|db"]');
  await p.set('[data-ed="name"]', "Round prices");
  await p.click("[data-continue]");
  await p.submit();
  assert.deepStrictEqual(p.sent.pop()[1].ops, [{ op: "step", id: "new-step", name: "Round prices", kind: "step", note: "" }, { op: "remove_edge", from: "ok", to: "db" }, { op: "edge", from: "ok", to: "new-step", label: "Yes" }, { op: "edge", from: "new-step", to: "db", label: "" }]);

  // 5c. the panel can be made wider with the keyboard, never past its limits, and the width is remembered
  const bar = p.$("#fl-split"), press = (key) => bar.dispatchEvent(new p.d.defaultView.KeyboardEvent("keydown", { key, bubbles: true }));
  Object.defineProperty(bar.parentElement, "clientWidth", { value: 1200 });
  press("ArrowLeft");
  assert.strictEqual(bar.getAttribute("aria-valuenow"), "364");
  assert.strictEqual(p.d.defaultView.localStorage.getItem("memo.flow.side"), "364");
  for (let i = 0; i < 40; i++) press("ArrowLeft");
  assert.strictEqual(bar.getAttribute("aria-valuenow"), "720");
  bar.dispatchEvent(new p.d.defaultView.Event("dblclick"));
  assert.strictEqual(bar.getAttribute("aria-valuenow"), "340");

  // 5d. who is in charge: a face on the card, the filter dims the rest, and the selector saves it
  p = await page(view({ people: [{ login: "ana", name: "Ana Ruiz" }, { login: "bruno", name: "Bruno <b>" }], owners: { clean: "ana" } }));
  assert.strictEqual(p.d.querySelectorAll(".cv-who").length, 1);
  await p.click('[data-only="ana"]');
  assert.ok(!p.$('.cv-card[data-step="clean"]').classList.contains("dim") && p.$('.cv-card[data-step="db"]').classList.contains("dim"));
  await p.click('.cv-card[data-step="db"]');
  assert.strictEqual(p.$("[data-charge] b"), null);
  await p.set("[data-charge]", "bruno");
  assert.deepStrictEqual(p.sent.pop(), ["/projects/web/flow/owner", { step: "db", owner: "bruno" }]);

  // 6. no map yet: Build map; while it draws, the button says so; when blocked, it shows why
  p = await page(view({ exists: false, steps: [], edges: [], detail: {}, runs: [] }));
  p.state.flow = view({ exists: false, steps: [], edges: [], detail: {}, runs: [], job: { id: "j", kind: "build", step: "", state: "queued", error: "" } });
  await p.click("[data-build]");
  assert.strictEqual(p.sent.pop()[0], "/projects/web/flow/build");
  assert.ok(p.$("#p-flows .gated.wait .spin") && p.$("#p-flows .gated").disabled);
  p = await page(view({ blocked: { reason: "The token limit was reached.", until: null } }));
  assert.ok(p.$("#p-flows .gated.bad").disabled && p.$("#fl-side").textContent.includes("The token limit was reached."));

  // 7. a read-only workspace shows everything and offers no changes
  p = await page(view(), true);
  await p.click('[data-step="clean"]');
  assert.ok(p.$(".fl-step") && !p.$("[data-edit]") && !p.$("[data-wrong]") && !p.$("[data-build]") && !p.$("[data-expand]"));
  console.log("ok");
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
