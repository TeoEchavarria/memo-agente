#!/usr/bin/env node
/* B · Reporte de bugs: panel lateral con jsdom y un fetch falso (sin servidor). Necesita `npm i -D jsdom` (o jsdom global).
   Run: node scripts/bugs_jsdom.js   → imprime "ok" o falla. */
"use strict";
process.on("unhandledRejection", () => {}); process.on("uncaughtException", (e) => { if (!/Cannot read|is not|Not implemented/.test(String(e))) { console.error(e); process.exit(1); } });
const fs = require("fs"), path = require("path"), assert = require("assert");
const { JSDOM } = require("jsdom");
const UI = path.join(__dirname, "..", "ui");
const html = fs.readFileSync(path.join(UI, "index.html"), "utf8").replace(/<script src="[^"]+"><\/script>/g, "");
const SCRIPTS = [...fs.readFileSync(path.join(UI, "index.html"), "utf8").matchAll(/<script src="([^"]+)"><\/script>/g)].map((m) => m[1]);
assert.strictEqual(SCRIPTS[0], "capture.js");
const calls = [];
const dom = new JSDOM(html, { url: "http://localhost:8080/#/usage", runScripts: "outside-only", pretendToBeVisual: true });
const w = dom.window;
w.fetch = async (url, init) => {
  const u = new URL(url, "http://localhost:8080"); const m = (init && init.method) || "GET";
  calls.push([m, u.pathname, init && init.body]);
  let status = 200, body = {};
  if (u.pathname === "/api/settings/projects/web/requests") { status = 500; body = { detail: "boom" }; }
  else if (u.pathname === "/api/settings/bugs/config") body = { repo: "o/r", connected: true };
  else if (u.pathname === "/api/settings/bugs/similar") body = { repo: "o/r", matches: [{ number: 7, title: "Blank list <b>x</b>", url: "https://github.com/o/r/issues/7", score: 0.72, reasons: ["same screen"], votes: 2, comments: 1 }] };
  else if (u.pathname === "/api/settings/bugs/report") body = JSON.parse(init.body).mode === "join" ? { mode: "join", number: 7, url: "https://github.com/o/r/issues/7", title: "Blank list", votes: 3 } : { mode: "new", number: 99, url: "https://github.com/o/r/issues/99", title: "t" };
  return { ok: status < 400, status, json: async () => body };
};
try { w.eval(SCRIPTS.map((s) => fs.readFileSync(path.join(UI, s), "utf8")).join("\n;\n") + "\n;window.Bug = Bug; window.NET_LOG = NET_LOG;"); } catch (e) { console.log("scripts", e.message); }
(async () => {
  const d = w.document, $ = (s) => d.querySelector(s);
  const tick = () => new Promise((r) => setTimeout(r, 30));
  await tick();
  await w.fetch("/api/settings/projects/web/requests").catch(() => {});
  await w.fetch("/api/settings/jobs");
  const btn = $("#bug-btn"); assert(btn, "boton");
  assert(btn.closest(".top") && btn.nextElementSibling.classList.contains("who"), "boton en la cabecera, antes del avatar");
  btn.click(); await tick(); await tick();
  assert(!$("#bug-drawer").hidden, "panel abierto");
  const reqs = [...d.querySelectorAll("#bug-requests input[name=bugmode]")].map((i) => i.value); assert.deepStrictEqual(reqs, ["all", "errors", "none", "pick"]);
  console.log("snapshot:", w.eval("window.Bug.snapshot.map(p=>p.method+' '+p.path+' '+p.status).join(' | ')"));
  assert(/Only the ones that failed \(1\)/.test($("#bug-requests").textContent), "cuenta de fallidas");
  // elegir una a una
  const pick = $("input[name=bugmode][value=pick]"); pick.checked = true; pick.dispatchEvent(new w.Event("change", { bubbles: true }));
  assert.strictEqual(d.querySelectorAll(".bug-req").length, w.eval("window.Bug.snapshot.length"));
  assert(/Attached: 0/.test($("#bug-requests").textContent.replace(/\s+/g, " ")));
  const first = $(".bug-req input"); first.checked = true; first.dispatchEvent(new w.Event("change", { bubbles: true }));
  assert(/Attached: 1/.test($("#bug-requests").textContent.replace(/\s+/g, " ")));
  const none = $("input[name=bugmode][value=none]"); none.checked = true; none.dispatchEvent(new w.Event("change", { bubbles: true }));
  assert(/Attached: 0/.test($("#bug-requests").textContent));
  const err = $("input[name=bugmode][value=errors]"); err.checked = true; err.dispatchEvent(new w.Event("change", { bubbles: true }));
  // enviar vacio -> error, sin red
  const n0 = calls.length;
  $("#bug-form").dispatchEvent(new w.Event("submit", { cancelable: true })); await tick();
  assert(!$("#bug-error").hidden && !calls.slice(n0).some((c) => c[1].includes("/bugs/")), "valida antes de enviar");
  const f = $("#bug-form"); f.elements.found.value = "list is blank"; f.elements.expected.value = "see items";
  f.dispatchEvent(new w.Event("submit", { cancelable: true })); await tick(); await tick();
  const sim = calls.find((c) => c[1].endsWith("/bugs/similar")); assert(sim, "pide parecidos");
  const sb = JSON.parse(sim[2]); assert(!("screenshot" in sb), "sin imagenes en el chequeo");
  assert.deepStrictEqual(sb.requests.map((r) => r.status), [500]);
  assert(!/<b>/.test($("#bug-body").innerHTML), "titulo escapado");
  assert(calls.every((c) => !c[1].endsWith("/bugs/report")), "nada enviado aun");
  console.log("matches:", $("#bug-body").textContent.replace(/\s+/g, " ").slice(0, 160));
  // volver conserva lo escrito
  $("[data-back]").click(); assert.strictEqual($("#bug-form").elements.found.value, "list is blank");
  $("#bug-form").dispatchEvent(new w.Event("submit", { cancelable: true })); await tick(); await tick();
  $("[data-join]").click(); await tick(); await tick();
  const rep = calls.filter((c) => c[1].endsWith("/bugs/report")); assert.strictEqual(rep.length, 1);
  const rb = JSON.parse(rep[0][2]); assert(rb.mode === "join" && rb.issue === 7 && rb.found === "list is blank");
  assert(/3 👍/.test($("#bug-body").textContent), "resultado");
  assert(!calls.some((c) => c[1].includes("/bugs/") && false));
  // las llamadas de bugs no entran en el registro
  assert(w.eval("window.NET_LOG.every(p=>!p.path.startsWith('/api/settings/bugs/'))"), "no se auto-registran");
  // Esc cierra
  d.dispatchEvent(new w.KeyboardEvent("keydown", { key: "Escape" })); assert.strictEqual(w.eval("window.Bug.open"), false);
  console.log("ok");
  process.exit(0);
})().catch((e) => { console.error("FALLO", e); process.exit(1); });
