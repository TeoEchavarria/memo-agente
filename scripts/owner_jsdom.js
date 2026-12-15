#!/usr/bin/env node
/* D1 · Activity "Owner" column smoke test with jsdom (no server). Needs `npm i -D jsdom` (or a global jsdom).
   Run: node scripts/owner_jsdom.js   → prints "ok" and exits 0, or throws. */
"use strict";
const fs = require("fs");
const path = require("path");
const assert = require("assert");
const { JSDOM } = require("jsdom");

const UI = path.join(__dirname, "..", "ui");
const SCRIPTS = [...fs.readFileSync(path.join(UI, "index.html"), "utf8").matchAll(/<script src="([^"]+)"><\/script>/g)].map((m) => m[1]);
const CODE = SCRIPTS.map((s) => fs.readFileSync(path.join(UI, s), "utf8")).join("\n;\n");

const TASK = (id, owner, owner_name, owner_source) => ({ id, title: "Task " + id, source: "gh", project: null, state: "nueva", state_label: "New",
  attempts: 0, failures: 0, owner, owner_name, owner_source });
const ACT = { read_at: new Date().toISOString(), sources: [], total_tasks: 2, max_failures: 2,
  tasks: [TASK("1", "ana-dev", "Ana Dev", "assignee"), TASK("2", null, null, "lead")],
  runs: [{ id: "r1", start: null, state: "Succeeded", trigger: "manual", usd: 0, projects: [], last_event: "Agent working in x", owner: null }] };
const ANA = { login: "ana-dev", name: "Ana", scopes: [{ id: "mine", label: "My work" }, { id: "all", label: "All teams" }] };
const NONE = { login: "teo", name: "teo", scopes: [{ id: "all", label: "All teams" }] };

function api(me) {
  return async (url) => {
    const u = new URL(url, "http://localhost");
    let body = {};
    if (u.pathname === "/api/settings/me") body = me;
    else if (u.pathname === "/api/settings/projects") body = { projects: [], total: 0, scope: "all", sizes: [] };
    else if (u.pathname === "/api/settings/projects/activity") body = ACT;
    else if (u.pathname === "/api/settings/connections") body = { read_only: true };
    return { ok: true, status: 200, json: async () => body };
  };
}
const tick = () => new Promise((r) => setTimeout(r, 60));

async function page(me) {
  const html = fs.readFileSync(path.join(UI, "index.html"), "utf8").replace(/<script src="[^"]+"><\/script>/g, "");
  const dom = new JSDOM(html, { url: "http://localhost/#/projects", runScripts: "outside-only", pretendToBeVisual: true });
  dom.window.fetch = api(me);
  dom.window.scrollTo = () => {};
  dom.window.localStorage.setItem("memo.scope", "all");
  dom.window.eval(CODE);
  for (let i = 0; i < 6; i++) await tick();
  return { w: dom.window, d: dom.window.document };
}

(async () => {
  let { w, d } = await page(ANA);
  const rows = [...d.querySelectorAll("#act-tasks tbody tr")];
  assert.strictEqual(rows.length, 2);
  const [con, sin] = rows.map((tr) => tr.querySelector("td.owner-col"));
  assert.match(con.textContent, /AD\s*Ana Dev/);
  assert.match(con.querySelector(".owner").title, /Ana Dev \(ana-dev\) · assignee/);
  assert.strictEqual(sin.textContent.trim(), "—");
  assert.strictEqual(d.querySelector("#act-runs tbody td.owner-col").textContent.trim(), "—");
  // "Only mine" exists with teams and keeps only Ana's rows
  const box = d.querySelector("#act-mine");
  assert.ok(box);
  box.checked = true;
  box.dispatchEvent(new w.Event("change"));
  assert.strictEqual(d.querySelectorAll("#act-tasks tbody tr").length, 1);
  w.close();

  // without equipos.json: no "Only mine", the column still renders
  ({ w, d } = await page(NONE));
  assert.strictEqual(d.querySelector("#act-mine"), null);
  assert.strictEqual(d.querySelectorAll("#act-tasks tbody td.owner-col").length, 2);
  w.close();
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
