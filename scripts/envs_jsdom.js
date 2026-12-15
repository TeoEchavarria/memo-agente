#!/usr/bin/env node
/* D4 · Environments panel smoke test with jsdom (no server). Needs `npm i -D jsdom` (or a global jsdom).
   Run: node scripts/envs_jsdom.js   → prints "ok" and exits 0, or throws. */
"use strict";
const fs = require("fs");
const path = require("path");
const assert = require("assert");
const { JSDOM } = require("jsdom");

const UI = path.join(__dirname, "..", "ui");
const SCRIPTS = [...fs.readFileSync(path.join(UI, "index.html"), "utf8").matchAll(/<script src="([^"]+)"><\/script>/g)].map((m) => m[1]);
const CODE = SCRIPTS.map((s) => fs.readFileSync(path.join(UI, s), "utf8")).join("\n;\n");
const CSS = fs.readFileSync(path.join(UI, "styles.css"), "utf8");

const REPO = (alias, repo) => ({ alias, repo, rama_base: "main", validar: [] });
const PROJ = (repos, ramas) => ({ id: "web", teams: [], equipos: ["plataforma"], repos, rama_base: "main", talla: "s", talla_minima: "xs", max_agentes: 1,
  ambientes: [], memoria: false, token: false, ramas });
// a chain of n environments: dev ... prod; `pending[i]` = commits branch i lacks from branch i-1
function chain(names, pending) {
  const n = names.length;
  return names.map(([nombre, ambiente], i) => {
    const last = n > 1 && i === n - 1;
    return { nombre, ambiente, auto_validate: i === 0, auto_merge: i === 0 && !last, requires_authorization: last,
      pending: i ? pending[i] : null, next: i + 1 < n ? names[i + 1][0] : null };
  });
}
const ramasOf = (bs) => bs.map((b) => ({ nombre: b.nombre, ambiente: b.ambiente, auto_merge: b.auto_merge, auto_validate: b.auto_validate,
  autorizacion: b.requires_authorization ? "persona" : "ninguna" }));

function api(state, calls) {
  return async (url, opts = {}) => {
    const u = new URL(url, "http://localhost");
    const method = opts.method || "GET";
    calls.push({ method, path: u.pathname, body: opts.body ? JSON.parse(opts.body) : null });
    let body = {};
    if (u.pathname === "/api/settings/me") body = { login: "teo", name: "teo", scopes: [{ id: "all", label: "All teams" }] };
    else if (u.pathname === "/api/settings/connections") body = { read_only: false };
    else if (u.pathname === "/api/settings/projects") body = { projects: [state.project], sizes: [] };
    else if (u.pathname === "/api/settings/projects/activity") body = { read_at: new Date().toISOString(), sources: [], tasks: [], total_tasks: 0, max_failures: 2,
      runs: [{ id: "r1", start: null, state: "Succeeded", trigger: "manual", usd: 0, projects: ["web"], last_event: "done", owner: null }] };
    else if (u.pathname === "/api/settings/projects/web/threads") body = { threads: [] };
    else if (u.pathname === "/api/settings/projects/web/environments") body = state.envs;
    else if (u.pathname === "/api/settings/projects/web" && method === "PUT") body = { projects: [state.project], sizes: [] };
    else if (u.pathname === "/api/settings/projects/web/promote") body = { promovida: true, motivo: "ok", hacia: "x" };
    return { ok: true, status: 200, json: async () => body };
  };
}
const tick = () => new Promise((r) => setTimeout(r, 40));
const settle = async (n = 6) => { for (let i = 0; i < n; i++) await tick(); };

async function page(state) {
  const html = fs.readFileSync(path.join(UI, "index.html"), "utf8").replace(/<script src="[^"]+"><\/script>/g, "");
  const dom = new JSDOM(html, { url: "http://localhost/#/projects/web", runScripts: "outside-only", pretendToBeVisual: true });
  const calls = [];
  const asked = [];
  dom.window.fetch = api(state, calls);
  dom.window.scrollTo = () => {};
  dom.window.confirm = (m) => { asked.push(m); return state.answer !== false; };
  dom.window.eval(CODE);
  await settle(8);
  return { w: dom.window, d: dom.window.document, calls, asked };
}
const setup = (names, pending, repos = [REPO("web", "t/web")]) => {
  const bs = chain(names, pending);
  const envs = { project: "web", repos: repos.map((r, i) => ({ alias: r.alias, repo: r.repo, principal: i === 0, configured: i === 0 && names.length > 1,
    branches: i === 0 ? bs : chain([["main", "dev"]], []).map((b) => ({ ...b, next: null })) })) };
  return { project: PROJ(repos, names.length > 1 ? ramasOf(bs) : []), envs };
};
const rows = (d) => [...d.querySelectorAll('#envs .env-repo[data-repo="web"] .env-row')];

(async () => {
  // layout: right column stacked Runs · Environments · Active tickets, after Activity in the DOM (narrow screens stack it below)
  let st = setup([["main", "dev"], ["staging", "pruebas"], ["prod", "prod"]], [null, 2, 0]);
  let { w, d, calls, asked } = await page(st);
  const side = d.querySelector("#proj-side");
  assert.deepStrictEqual([...side.children].map((s) => s.id), ["side-runs", "side-envs", "side-active"]);
  assert.ok(d.querySelector("#activity").compareDocumentPosition(side) & w.Node.DOCUMENT_POSITION_FOLLOWING);
  assert.strictEqual(d.querySelectorAll("#side-runs #act-runs tbody tr").length, 1);
  assert.strictEqual(d.querySelector("#activity #act-runs"), null);
  assert.ok(d.querySelector('#side-active[data-slot="active-tickets"]'));
  assert.match(CSS, /@media \(max-width: 1100px\) \{ \.proj-layout \{ grid-template-columns: 1fr; \}/);

  // 3 environments: DEV has both rules, PROD waits for authorization and has no auto-merge switch
  let rs = rows(d);
  assert.strictEqual(rs.length, 3);
  assert.deepStrictEqual(rs.map((r) => r.querySelector(".env-name").textContent), ["DEV", "PRUEBAS", "PROD"]);
  assert.ok(rs[0].querySelector('[data-rule="auto_validate"]').checked && rs[0].querySelector('[data-rule="auto_merge"]').checked);
  assert.match(rs[2].textContent, /requires authorization/);
  assert.strictEqual(rs[2].querySelector('[data-rule="auto_merge"]'), null);
  assert.match(rs[1].querySelector(".env-pending").textContent, /2 commits behind DEV/);
  assert.match(d.querySelector("#env-line").textContent, /DEV main → PRUEBAS staging → PROD prod \(requires authorization\)/);
  assert.strictEqual(d.querySelectorAll("#envs .env-promote").length, 2);

  // switches: turning off needs no confirmation; turning on asks, and "No" reverts without saving
  const flip = async (row, rule) => { const i = row.querySelector(`[data-rule="${rule}"]`); i.checked = !i.checked; i.dispatchEvent(new w.Event("change", { bubbles: true })); await settle(); };
  await flip(rows(d)[0], "auto_merge");
  let put = calls.filter((c) => c.method === "PUT").pop();
  assert.strictEqual(asked.length, 0);
  assert.strictEqual(put.path, "/api/settings/projects/web");
  assert.strictEqual(put.body.ramas[0].auto_merge, false);
  assert.deepStrictEqual(put.body.equipos, ["plataforma"]);
  assert.strictEqual(put.body.ramas[2].autorizacion, "persona");
  st.answer = false;
  const before = calls.length;
  await flip(rows(d)[1], "auto_validate");
  assert.strictEqual(asked.length, 1);
  assert.strictEqual(calls.slice(before).filter((c) => c.method === "PUT").length, 0);
  assert.strictEqual(rows(d)[1].querySelector('[data-rule="auto_validate"]').checked, false);
  st.answer = true;
  await flip(rows(d)[1], "auto_validate");
  put = calls.filter((c) => c.method === "PUT").pop();
  assert.strictEqual(put.body.ramas[1].auto_validate, true);
  await flip(rows(d)[1], "auto_merge");
  put = calls.filter((c) => c.method === "PUT").pop();
  assert.strictEqual(put.body.ramas[1].auto_merge, true);
  assert.match(asked.pop(), /auto-merge for staging/);

  // promote with pending commits: confirmation, POST with the person's authorization
  const btnDev = rows(d)[0].querySelector(".env-promote");
  assert.match(btnDev.textContent, /Promote → PRUEBAS/);
  assert.strictEqual(btnDev.disabled, false);
  btnDev.click();
  await settle();
  const post = calls.filter((c) => c.method === "POST").pop();
  assert.deepStrictEqual(post, { method: "POST", path: "/api/settings/projects/web/promote", body: { from: "main", authorized: true } });
  assert.match(asked.pop(), /2 commit\(s\) will move/);
  // without pending commits: disabled, nothing is sent
  const btnStg = rows(d)[1].querySelector(".env-promote");
  assert.strictEqual(btnStg.disabled, true);
  const nPost = calls.filter((c) => c.method === "POST").length;
  btnStg.click();
  await settle();
  assert.strictEqual(calls.filter((c) => c.method === "POST").length, nPost);
  w.close();

  // 1 environment (no chain yet): one row, no promote button, an empty-state note
  st = setup([["main", "dev"]], []);
  ({ w, d } = await page(st));
  assert.strictEqual(rows(d).length, 1);
  assert.strictEqual(d.querySelectorAll("#envs .env-promote").length, 0);
  assert.ok(rows(d)[0].querySelector('[data-rule="auto_merge"]'));
  assert.ok(d.querySelector("#envs .env-note"));
  w.close();

  // 6 environments, two repositories: one section per repo
  st = setup([["dev", "dev"], ["qa", "qa"], ["pruebas", "pruebas"], ["uat", "uat"], ["staging", "staging"], ["prod", "prod"]], [null, 1, 1, null, 3, 4],
    [REPO("web", "t/web"), REPO("api", "t/web-api")]);
  ({ w, d } = await page(st));
  assert.strictEqual(rows(d).length, 6);
  assert.strictEqual(d.querySelectorAll('#envs .env-repo[data-repo="web"] .env-promote').length, 5);
  assert.strictEqual(d.querySelectorAll("#envs .env-repo").length, 2);
  assert.strictEqual(d.querySelectorAll('#envs .env-repo[data-repo="api"] .env-promote').length, 0);
  assert.strictEqual(rows(d)[3].querySelector(".env-pending").textContent, "—");
  w.close();
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
