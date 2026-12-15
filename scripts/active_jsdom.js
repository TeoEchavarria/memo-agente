#!/usr/bin/env node
/* D5 · Active tickets panel smoke test with jsdom (no server), with the data of epic C (Teams). Needs `npm i -D jsdom`.
   Run: node scripts/active_jsdom.js   → prints "ok" and exits 0, or throws. */
"use strict";
const fs = require("fs");
const path = require("path");
const assert = require("assert");
const { JSDOM } = require("jsdom");

const UI = path.join(__dirname, "..", "ui");
const SCRIPTS = [...fs.readFileSync(path.join(UI, "index.html"), "utf8").matchAll(/<script src="([^"]+)"><\/script>/g)].map((m) => m[1]);
const CODE = SCRIPTS.map((s) => fs.readFileSync(path.join(UI, s), "utf8")).join("\n;\n");

const PROJ = { id: "memo-agente", teams: [], equipos: [], repos: [{ alias: "memo-agente", repo: "t/memo-agente", rama_base: "dev", validar: [] }], rama_base: "dev",
  talla: "m", talla_minima: "xs", max_agentes: 1, ambientes: [], memoria: false, token: false, ramas: [] };
const KID = (id, title, key, state, owner) => ({ id, title, state, state_key: key, owner, url: null });
// epic C as GET /projects/<id>/active (D3) returns it: 8 sub-tickets, 5 done
const epicC = (done) => ({ id: "gh-C", kind: "epic", title: "[memo-agente] Épica C · Equipos", url: null, state: "In progress", state_key: "en_curso",
  autopilot: "nueva", owner: "teoechavarria", done, total: 8, progress: done / 8, owners: ["ana-perez", "teoechavarria"], spent: 120000, cap: 500000,
  children: [
    KID("gh-C5", "C5i · permisos por rol", "hecho", "Done", "teoechavarria"),
    KID("gh-C6", "C6i · varios equipos", "hecho", "Done", "teoechavarria"),
    KID("gh-C7", "C7i · migración", done >= 6 ? "hecho" : "revision", done >= 6 ? "Done" : "In review", "ana-perez"),
    KID("gh-C8", "C8i · tope de tokens", "en_curso", "In progress", "teoechavarria"),
    KID("gh-C9", "C9 · documentación", "listo", "Ready", null),
  ] });
const SPRINT = (items) => ({ iteration: "Sprint 12", start: "2026-12-07", days: 14, current: true, items });
const NOITER = (items) => ({ iteration: "No iteration", start: null, days: null, current: false, items });
const loose = { id: "gh-X1", kind: "ticket", title: "[memo-agente] Arreglar el footer", state: "Ready", state_key: "listo", owners: ["ana-perez"], autopilot: null };

function api(state, calls) {
  return async (url, opts = {}) => {
    const u = new URL(url, "http://localhost");
    calls.push(u.pathname + u.search);
    let body = {};
    if (u.pathname === "/api/settings/me") body = { login: "teo", name: "teo", scopes: [{ id: "all", label: "All teams" }] };
    else if (u.pathname === "/api/settings/connections") body = { read_only: false };
    else if (u.pathname === "/api/settings/projects") body = { projects: [PROJ], sizes: [] };
    else if (u.pathname === "/api/settings/projects/activity") body = { read_at: new Date().toISOString(), sources: [], tasks: [], total_tasks: 0, max_failures: 2, runs: [] };
    else if (u.pathname === "/api/settings/projects/memo-agente/threads") body = { threads: [{ id: "universal", universal: true, mensajes: 0 }] };
    else if (u.pathname.startsWith("/api/settings/projects/memo-agente/threads/")) body = { messages: [] };
    else if (u.pathname === "/api/settings/projects/memo-agente/environments") body = { project: "memo-agente", repos: [] };
    else if (u.pathname === "/api/settings/projects/memo-agente/active") {
      if (state.fail) return { ok: false, status: 500, json: async () => ({ error: "board down" }) };
      body = { project: "memo-agente", iterations: state.iterations };
    }
    return { ok: true, status: 200, json: async () => body };
  };
}
const tick = () => new Promise((r) => setTimeout(r, 40));
const settle = async (n = 8) => { for (let i = 0; i < n; i++) await tick(); };

async function page(state) {
  const html = fs.readFileSync(path.join(UI, "index.html"), "utf8").replace(/<script src="[^"]+"><\/script>/g, "");
  const dom = new JSDOM(html, { url: "http://localhost/#/projects/memo-agente", runScripts: "outside-only", pretendToBeVisual: true });
  const calls = [];
  dom.window.fetch = api(state, calls);
  dom.window.scrollTo = () => {};
  dom.window.eval(CODE);
  await settle();
  return { w: dom.window, d: dom.window.document, calls };
}

(async () => {
  const st = { iterations: [SPRINT([epicC(5)]), NOITER([loose])] };
  const { w, d, calls } = await page(st);
  const slot = d.querySelector("#side-active #active-slot");
  assert.ok(calls.includes("/api/settings/projects/memo-agente/active"));

  // grouped by iteration, with name and dates, "No iteration" last
  const iters = [...slot.querySelectorAll(".act-iter")];
  assert.strictEqual(iters.length, 2);
  assert.match(iters[0].querySelector(".act-iter-title").textContent, /Sprint 12/);
  assert.match(iters[0].querySelector(".act-dates").textContent, /Dec 7 – Dec 20/);
  assert.ok(iters[0].classList.contains("current"));
  assert.match(iters[1].querySelector(".act-iter-title").textContent, /No iteration/);
  assert.match(iters[1].textContent, /Arreglar el footer/);

  // epic C: real percentage, done/total, owners' initials, state, spend against the cap; only active sub-tickets below
  const ep = slot.querySelector('details.act-epic[data-id="gh-C"]');
  assert.strictEqual(ep.querySelector(".act-pct").textContent, "63%");
  assert.strictEqual(ep.querySelector(".act-count").textContent, "5/8");
  assert.strictEqual(ep.querySelector(".act-bar > span").style.width, "63%");
  assert.deepStrictEqual([...ep.querySelectorAll("summary .act-owners .owner-ini")].map((x) => x.textContent), ["AP", "T"]);
  assert.match(ep.querySelector("summary").textContent, /In progress/);
  assert.match(ep.querySelector(".act-spent").textContent, /120,000 \/ 500,000 tokens/);
  assert.deepStrictEqual([...ep.querySelectorAll(".act-kids .act-ticket")].map((a) => a.dataset.thread), ["gh-C7", "gh-C8", "gh-C9"]);

  // folding: the user folds the epic; after Refresh (a sub-ticket finished) the percentage goes up and it stays folded
  assert.ok(ep.open);
  ep.open = false;
  st.iterations = [SPRINT([epicC(6)]), NOITER([loose])];
  d.querySelector("#act-refresh").click();
  await settle();
  let ep2 = slot.querySelector('details.act-epic[data-id="gh-C"]');
  assert.strictEqual(ep2.querySelector(".act-pct").textContent, "75%");
  assert.strictEqual(ep2.querySelector(".act-count").textContent, "6/8");
  assert.strictEqual(ep2.open, false);
  assert.ok(!ep2.querySelector('[data-thread="gh-C7"]'));

  // a failed automatic read keeps the last good data
  st.fail = true;
  d.querySelector("#act-refresh").click();
  await settle();
  assert.strictEqual(slot.querySelector('details.act-epic[data-id="gh-C"] .act-pct').textContent, "75%");
  assert.ok(!slot.classList.contains("loading"));
  assert.strictEqual(d.querySelector("#active-busy").innerHTML, "");
  st.fail = false;

  // a click on a ticket opens its thread (?thread=)
  const link = slot.querySelector('.act-ticket[data-thread="gh-C8"]');
  assert.strictEqual(link.getAttribute("href"), "#/projects/memo-agente?thread=gh-C8");
  link.click();
  await settle();
  assert.match(w.location.hash, /\?thread=gh-C8$/);
  assert.ok(calls.includes("/api/settings/projects/memo-agente/threads/gh-C8"));

  // empty states: nothing active; a board without an iteration field still renders its tickets
  st.iterations = [];
  d.querySelector("#act-refresh").click();
  await settle();
  assert.match(d.querySelector("#active-slot").textContent, /Nothing active/);
  st.iterations = [NOITER([epicC(5), loose])];
  d.querySelector("#act-refresh").click();
  await settle();
  const s2 = d.querySelector("#active-slot");
  assert.match(s2.textContent, /No iteration field on this board/);
  assert.strictEqual(s2.querySelectorAll(".act-iter-title").length, 0);
  assert.strictEqual(s2.querySelectorAll(".act-epic, .act-iter > .act-ticket").length, 2);

  w.close();
  console.log("ok");
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
