#!/usr/bin/env node
/* C3 · scope selector smoke test with jsdom (no server). Needs `npm i -D jsdom` (or a global jsdom).
   Run: node scripts/scope_jsdom.js   → prints "ok" and exits 0, or throws. */
"use strict";
const fs = require("fs");
const path = require("path");
const assert = require("assert");
const { JSDOM } = require("jsdom");

const UI = path.join(__dirname, "..", "ui");
const SCRIPTS = [...fs.readFileSync(path.join(UI, "index.html"), "utf8").matchAll(/<script src="([^"]+)"><\/script>/g)].map((m) => m[1]);
const CODE = SCRIPTS.map((s) => fs.readFileSync(path.join(UI, s), "utf8")).join("\n;\n");

const PROJ = (id, teams) => ({ id, teams, repos: [{ alias: id, repo: "t/" + id, rama_base: "main", validar: [] }], rama_base: "main", talla: "s", talla_minima: "xs", max_agentes: 1, ambientes: [], token: false });
const ALL = [PROJ("memo-agente", [{ id: "plataforma", name: "Plataforma" }]), PROJ("fime", [{ id: "plataforma", name: "Plataforma" }, { id: "movil", name: "App móvil" }]),
  PROJ("memo", []), PROJ("otro", [{ id: "ventas", name: "Ventas" }])];
const ANA = { login: "ana-dev", name: "Ana", scopes: [{ id: "mine", label: "My work" }, { id: "plataforma", label: "Plataforma", role: "dev" },
  { id: "movil", label: "App móvil", role: "lead" }, { id: "all", label: "All teams" }] };
const NONE = { login: "teo", name: "teo", scopes: [{ id: "all", label: "All teams" }] };

function api(me, calls) {
  return async (url) => {
    const u = new URL(url, "http://localhost");
    calls.push(u.pathname + u.search);
    const scope = u.searchParams.get("scope") || "all";
    let body = {};
    if (u.pathname === "/api/settings/me") body = me;
    else if (u.pathname === "/api/settings/projects") {
      const ps = scope === "mine" ? ALL.slice(0, 3) : scope === "all" ? ALL : ALL.filter((p) => p.teams.some((t) => t.id === scope));
      body = { projects: ps, total: ALL.length, scope, sizes: [] };
    } else if (u.pathname === "/api/settings/projects/activity") body = { read_at: new Date().toISOString(), sources: [], tasks: [], runs: [], total_tasks: 0, max_failures: 2 };
    else if (u.pathname === "/api/settings/connections") body = { read_only: true };
    return { ok: true, status: 200, json: async () => body };
  };
}

const tick = () => new Promise((r) => setTimeout(r, 60));

async function page(me) {
  const html = fs.readFileSync(path.join(UI, "index.html"), "utf8").replace(/<script src="[^"]+"><\/script>/g, "");
  const dom = new JSDOM(html, { url: "http://localhost/#/projects", runScripts: "outside-only", pretendToBeVisual: true });
  const calls = [];
  dom.window.fetch = api(me, calls);
  dom.window.scrollTo = () => {};
  dom.window.eval(CODE);
  for (let i = 0; i < 5; i++) await tick();
  return { w: dom.window, d: dom.window.document, calls };
}

(async () => {
  // Ana, two teams: selector visible, My work by default, real name in .who, Teams column and "Showing N of M"
  let { w, d, calls } = await page(ANA);
  const sel = d.querySelector("#scope");
  assert.strictEqual(d.querySelector("#scope-wrap").hidden, false);
  assert.deepStrictEqual([...sel.options].map((o) => o.value), ["mine", "plataforma", "movil", "all"]);
  assert.strictEqual(sel.value, "mine");
  assert.strictEqual(d.querySelector("#who-name").textContent, "Ana");
  assert.ok(calls.includes("/api/settings/projects?scope=mine"), calls.join(" "));
  assert.ok(d.querySelector("#grid thead").textContent.includes("Teams"));
  assert.strictEqual(d.querySelectorAll("#grid tbody tr").length, 3);
  assert.match(d.querySelector("#showing").textContent, /Showing 3 of 4 projects/);
  // switching scope repaints without reloading and is remembered
  sel.value = "all";
  sel.dispatchEvent(new w.Event("change"));
  for (let i = 0; i < 3; i++) await tick();
  assert.strictEqual(d.querySelectorAll("#grid tbody tr").length, 4);
  assert.strictEqual(d.querySelector("#showing").hidden, true);
  assert.strictEqual(w.localStorage.getItem("memo.scope"), "all");
  w.close();

  // without equipos.json: no selector and the page looks like today (no Teams column; the request asks for scope=all)
  ({ w, d, calls } = await page(NONE));
  assert.strictEqual(d.querySelector("#scope-wrap").hidden, true);
  assert.ok(!d.querySelector("#grid thead").textContent.includes("Teams"));
  assert.strictEqual(d.querySelectorAll("#grid tbody tr").length, 4);
  w.close();
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
