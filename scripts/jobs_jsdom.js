#!/usr/bin/env node
/* Jobs screens smoke test with jsdom (no server): Tasks graph and panel, Runs matrix, run detail (Graph · Timeline · List).
   Run: node scripts/jobs_jsdom.js   → prints "ok" and exits 0, or throws. */
"use strict";
const fs = require("fs");
const path = require("path");
const assert = require("assert");
const { JSDOM } = require("jsdom");

const UI = path.join(__dirname, "..", "ui");
const SCRIPTS = [...fs.readFileSync(path.join(UI, "index.html"), "utf8").matchAll(/<script src="([^"]+)"><\/script>/g)].map((m) => m[1]);
const CODE = SCRIPTS.map((s) => fs.readFileSync(path.join(UI, s), "utf8")).join("\n;\n");
const T = (key, kind, level, deps = [], o = {}) => ({ key, kind, level, depends_on: deps, run_if: "ALL_SUCCESS", skills: [], mcp_servers: [], spec: {}, max_retries: 0, timeout_seconds: 0, description: "", notebook_path: `/Workspace/s/${key}.md`, python_file: `/Workspace/s/${key}.py`, ...o });
const TASKS = [T("collect", "script", 0), T("many", "condition", 1, [{ task_key: "collect" }], { condition: { left: "a", op: "GREATER_THAN", right: "1" } }), T("write", "agent", 2, [{ task_key: "many", outcome: "true" }]), T("late", "script", 2, [{ task_key: "collect" }], { disabled: true })];
const JOB = { key: "j", name: "Orders", errors: [], warnings: [], paused: false, schedule: { source: "none" }, tags: {}, parameters: {}, file: "j.yml", yaml: "", tasks: TASKS };
const at = (s) => new Date(Date.UTC(2026, 0, 1, 7, 0, s)).toISOString();
const R = (key, estado, a, z, o = {}) => ({ key, tipo: "x", estado, inicio: a === null ? null : at(a), fin: z === null ? null : at(z), usd: 0, tokens: 0, ...o });
const RUN = { id: "r1", inicio: at(0), fin: at(100), estado: "Failed", disparador: "manual", usd: 0.1, tokens: 5, parametros: {}, eventos: [{ t: at(1), tipo: "pr", texto: "<img src=x>" }], recursos: { prs: ["https://github.com/t/web/pull/4", "javascript:alert(1)"] },
  tareas: [R("collect", "Succeeded", 0, 50), R("many", "Succeeded", 50, 50), R("write", "Failed", 50, 100, { error: "<b>limit</b>" }), R("gone", "Skipped", null, null)] };
const tick = (ms = 80) => new Promise((r) => setTimeout(r, ms));

async function page(hash, readOnly = false) {
  const html = fs.readFileSync(path.join(UI, "index.html"), "utf8").replace(/<script src="[^"]+"><\/script>/g, "");
  const dom = new JSDOM(html, { url: "http://localhost/" + hash, runScripts: "outside-only", pretendToBeVisual: true });
  const w = dom.window, sent = [];
  w.HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
  w.HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };
  w.HTMLElement.prototype.scrollIntoView = () => {};
  w.CSS = { escape: (s) => s };
  w.scrollTo = () => {};
  w.fetch = async (url, opt = {}) => {
    const u = String(url).split("?")[0], method = opt.method || "GET";
    if (method !== "GET") sent.push([method, u, opt.body ? JSON.parse(opt.body) : null]);
    const body = u.endsWith("/jobs/j") ? JOB : u.endsWith("jobs-estado.json") ? { jobs: { j: { nombre: "Orders", runs: [RUN, { ...RUN, id: "r0", estado: "Succeeded" }] } } } : u.endsWith("/jobs") ? { jobs: [JOB] } : u.endsWith("/health") ? { ok: true, read_only: readOnly, readonly: readOnly, writable: !readOnly } : { skills: [], servers: [], files: [], teams: [], projects: [], runs: [] };
    return { ok: true, status: 200, headers: { get: () => "application/json" }, json: async () => body, text: async () => JSON.stringify(body) };
  };
  w.eval(CODE);
  await tick(200);
  const d = w.document, $ = (s) => d.querySelector(s);
  return { w, d, $, sent, click: async (s) => { assert.ok($(s), "missing " + s); $(s).dispatchEvent(new w.MouseEvent("click", { bubbles: true, cancelable: true })); await tick(); } };
}

(async () => {
  // 1. Tasks: one card per task, one arrow per dependency, the outcome on its arrow; the job's details beside it
  let p = await page("#/jobs/j/tasks");
  assert.strictEqual(p.d.querySelectorAll(".cv-card").length, 4);
  assert.strictEqual(p.d.querySelectorAll(".cv-edge").length, 3);
  assert.strictEqual(p.$(".cv-lab").textContent, "True");
  assert.ok(p.$('[data-task="write"]').classList.contains("failed") && p.$('[data-task="late"]').classList.contains("off"));
  assert.ok(p.$("#side").textContent.includes("Job details") && !p.$("#tform"));
  // 2. choosing a task opens its form in the side panel, with its actions; closing brings the details back
  await p.click('[data-task="write"]');
  assert.strictEqual(p.$('#side [name="key"]').value, "write");
  await p.click('.task-acts [data-a="run"]');
  assert.ok(p.sent.pop()[1].endsWith("/jobs/j/tasks/write/run"));
  await p.click("#tf-save");
  assert.ok(p.sent.some(([m, u]) => m === "PUT" && u.endsWith("/jobs/j/tasks/write")));
  await p.click("#t-close");
  assert.ok(p.$("#side").textContent.includes("Job details"));
  await p.click("#add-task");
  assert.ok(p.$("#side").textContent.includes("New task") && !p.$(".task-acts"));

  // 3. Runs: a column per run with a square per task, and its detail when pointed at
  p = await page("#/jobs/j");
  assert.strictEqual(p.d.querySelectorAll(".rc-col").length, 2);
  assert.strictEqual(p.d.querySelectorAll(".rc-col .rc-sq").length, 10);
  p.$('.rc-col[data-i="1"]').dispatchEvent(new p.w.MouseEvent("mouseover", { bubbles: true }));
  assert.ok(p.$("#rc-tip").textContent.includes("Failed") && p.$("#rc-tip").textContent.includes("write: Failed"));

  // 3b. the panel width is changed with the keyboard, remembered, and shared by the job and its runs
  const bar = p.$("#job-split");
  bar.dispatchEvent(new p.w.KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }));
  assert.ok(bar.getAttribute("aria-valuenow") === "384" && p.w.localStorage.getItem("memo.job.side") === "384");
  bar.dispatchEvent(new p.w.Event("dblclick"));
  assert.strictEqual(bar.getAttribute("aria-valuenow"), "360");

  // 4. run detail: three views of the same run; the chosen task stays chosen
  p = await page("#/runs/j/r1");
  assert.strictEqual(p.d.querySelectorAll(".cv-card").length, 4, "a task the job no longer has still shows");
  await p.click('[data-task="write"]');
  assert.ok(p.$(".task-res .errbox").textContent.includes("<b>limit</b>") && !p.$(".task-res .errbox b"));
  await p.click('[data-tab="timeline"]');
  assert.strictEqual(p.d.querySelectorAll(".tb-row[data-task]").length, 4);
  assert.ok(p.$(".tb-row.sel") && p.$(".timeline").textContent.includes("<img src=x>") && !p.$(".timeline img"));
  await p.click('[data-tab="list"]');
  assert.ok(p.$("tr.sel").textContent.includes("write"));
  assert.ok(p.$('#side a[href="https://github.com/t/web/pull/4"]') && ![...p.d.querySelectorAll("a")].some((a) => a.href.startsWith("javascript:")));
  await p.click("[data-unsel]");
  assert.ok(!p.$(".task-panel"));

  console.log("ok");
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
