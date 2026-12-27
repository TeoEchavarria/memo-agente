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
const calls = []; let near = true;
const dom = new JSDOM(html, { url: "http://localhost:8080/#/usage", runScripts: "outside-only", pretendToBeVisual: true });
const w = dom.window;
w.fetch = async (url, init) => {
  const u = new URL(url, "http://localhost:8080"); const m = (init && init.method) || "GET";
  calls.push([m, u.pathname, init && init.body]);
  let status = 200, body = {};
  if (u.pathname === "/api/settings/projects/web/requests") { status = 500; body = { detail: "boom" }; }
  else if (u.pathname === "/api/settings/bugs/config") body = { repo: "o/r", connected: true };
  else if (u.pathname === "/api/settings/bugs/similar") body = { repo: "o/r", matches: near ? [{ number: 7, title: "Blank list <b>x</b>", url: "https://github.com/o/r/issues/7", score: 0.42, close: true, reasons: ["same screen"], votes: 2, comments: 1 }, { number: 8, title: "Other", url: "https://github.com/o/r/issues/8", score: 0.4, close: false, reasons: [], votes: 0, comments: 0 }] : [] };
  else if (u.pathname === "/api/settings/bugs/report") body = JSON.parse(init.body).mode === "join" ? { mode: "join", number: 7, url: "https://github.com/o/r/issues/7", title: "Blank list", votes: 3 } : { mode: "new", number: 99, url: "https://github.com/o/r/issues/99", title: "t" };
  return { ok: status < 400, status, json: async () => body };
};
try { w.eval(SCRIPTS.map((s) => fs.readFileSync(path.join(UI, s), "utf8")).join("\n;\n") + "\n;window.Bug = Bug; window.NET_LOG = NET_LOG; window.ERR_LOG = ERR_LOG; window.bugClose = bugClose; window.bugOpen = bugOpen;"); } catch (e) { console.log("scripts", e.message); }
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
  // errores de la pagina: recortados, sin objetos y agrupados si se repiten
  w.eval("ERR_LOG.length = 0");
  for (let i = 0; i < 3; i++) w.dispatchEvent(new w.ErrorEvent("error", { message: "TypeError: boom", filename: "http://localhost:8080/jobs.js?v=1", lineno: 12 }));
  for (let i = 0; i < 25; i++) w.dispatchEvent(new w.ErrorEvent("error", { message: "e" + i + "x".repeat(500), filename: "a.js", lineno: i }));
  assert.strictEqual(w.eval("ERR_LOG.length"), 20); assert(w.eval("ERR_LOG.every((e) => e.message.length <= 300)"));
  w.eval("ERR_LOG.length = 0");
  for (let i = 0; i < 3; i++) w.dispatchEvent(new w.ErrorEvent("error", { message: "TypeError: boom", filename: "http://localhost:8080/jobs.js?v=1", lineno: 12 }));
  assert.deepStrictEqual(JSON.parse(w.eval("JSON.stringify(ERR_LOG)")), [{ message: "TypeError: boom", at: "jobs.js:12", times: 3 }]);
  // cerrar y reabrir con el atajo (en Mac, Option+B escribe otro caracter: cuenta la tecla fisica)
  w.eval("bugClose()"); w.eval("Bug.waitMs = 20; Bug.undoMs = 120;");
  d.dispatchEvent(new w.KeyboardEvent("keydown", { key: "∫", code: "KeyB", altKey: true, bubbles: true, cancelable: true })); await tick(); await tick();
  assert.strictEqual(w.eval("Bug.open"), true, "Alt+B abre");
  assert.strictEqual(d.activeElement.name, "found", "el foco va al unico campo");
  assert.strictEqual($(".bug-more").open, false, "detalles plegados");
  assert(/1 failed request · 1 page error/.test($("#bug-attached").textContent), $("#bug-attached").textContent);
  const type = (t) => { const x = $("#bug-form").elements.found; x.value = t; x.dispatchEvent(new w.Event("input", { bubbles: true })); };
  const enter = (o) => $("#bug-form").elements.found.dispatchEvent(new w.KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true, ...o }));
  const sent = () => calls.filter((c) => c[1].endsWith("/bugs/report")).map((c) => JSON.parse(c[2]));
  // Enter vacio -> error, sin red
  enter(); await tick();
  assert(!$("#bug-error").hidden && !calls.some((c) => /similar|report/.test(c[1])), "valida antes de enviar");
  // mientras escribes: un chip para el muy parecido, enlaces para el resto
  type("list is blank"); await new Promise((r) => setTimeout(r, 80));
  const sb = JSON.parse(calls.find((c) => c[1].endsWith("/bugs/similar"))[2]);
  assert(!("screenshot" in sb), "sin imagenes en el chequeo"); assert.deepStrictEqual(sb.requests.map((r) => r.status), [500]); assert.strictEqual(sb.errors.length, 1);
  assert(/Is it #7\?/.test($("#bug-similar").textContent) && /Related: #8/.test($("#bug-similar").textContent), "chip y relacionados");
  assert(!$("#bug-similar b"), "titulo escapado");
  // sumarse se puede deshacer; cerrar tampoco lo envia
  $("[data-join]").click(); assert(/Adding your case to #7/.test($("#bug-similar").textContent));
  $("[data-undo]").click(); await new Promise((r) => setTimeout(r, 180)); assert.strictEqual(sent().length, 0, "deshecho");
  $("[data-join]").click(); await new Promise((r) => setTimeout(r, 200));
  assert.strictEqual(sent().length, 1); assert(sent()[0].mode === "join" && sent()[0].issue === 7 && sent()[0].found === "list is blank");
  assert(/3 👍/.test($("#bug-body").textContent), "resultado");
  // Enter con texto sin comparar: se compara y, si hay uno muy parecido, se detiene UNA vez
  w.eval("bugClose(); Bug.waitMs = 5000; bugOpen()"); await tick(); await tick();
  type("list is blank again"); enter({ shiftKey: true }); await tick(); assert.strictEqual(sent().length, 1, "Shift+Enter no envia");
  enter(); await tick(); await tick(); assert.strictEqual(sent().length, 1, "se detiene para que elijas");
  assert(/Send as a new report/.test($("#bug-form button[type=submit]").textContent));
  enter(); await tick(); await tick(); assert.strictEqual(sent().length, 2); assert.strictEqual(sent()[1].mode, "new");
  // sin parecidos, un solo Enter
  near = false; w.eval("bugClose(); bugOpen()"); await tick(); await tick();
  type("something else broke"); enter(); await tick(); await tick(); await tick();
  assert.strictEqual(sent().length, 3); assert(/#99/.test($("#bug-body").textContent));
  // las llamadas de bugs no entran en el registro
  assert(w.eval("window.NET_LOG.every(p=>!p.path.startsWith('/api/settings/bugs/'))"), "no se auto-registran");
  // Esc cierra
  d.dispatchEvent(new w.KeyboardEvent("keydown", { key: "Escape" })); assert.strictEqual(w.eval("window.Bug.open"), false);
  console.log("ok");
  process.exit(0);
})().catch((e) => { console.error("FALLO", e); process.exit(1); });
