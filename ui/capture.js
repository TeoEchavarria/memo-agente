/* memo-agente workspace — records this page's own network calls so a bug report can attach them.
   Keeps only method, path (no query string), status, duration and the screen. Never headers, bodies or tokens.
   Also keeps this page's last uncaught errors: message (cut to 300 characters) and file:line. Never the objects involved.
   Must load before every other script so it sees all their requests. */
"use strict";

const NET_LOG = [];
const ERR_LOG = [];
(function () {
  const MAX = 60;
  const original = window.fetch.bind(window);
  let seq = 0;
  function note(method, path, status, t0) {
    NET_LOG.push({ id: ++seq, t: Date.now(), method, path, status, ms: Math.round(performance.now() - t0), page: location.hash.split("?")[0] || "#/" });
    if (NET_LOG.length > MAX) NET_LOG.shift();
  }
  window.fetch = async function (input, init) {
    const t0 = performance.now();
    const method = String((init && init.method) || (input && input.method) || "GET").toUpperCase();
    let path = "";
    try { path = new URL(typeof input === "string" ? input : input.url, location.href).pathname; } catch { path = String(input).split("?")[0]; }
    const own = path.startsWith("/api/settings/bugs/");        // the report's own calls are not part of the evidence
    try {
      const r = await original(input, init);
      if (!own) note(method, path, r.status, t0);
      return r;
    } catch (e) {
      if (!own) note(method, path, 0, t0);
      throw e;
    }
  };
})();
(function () {
  const MAX = 20;
  const file = (u) => String(u || "").split(/[?#]/)[0].split("/").pop().slice(0, 60);
  function note(msg, at) {
    const m = String(msg || "Unknown error").split("\n")[0].slice(0, 300), last = ERR_LOG[ERR_LOG.length - 1];
    if (last && last.message === m && last.at === at) { last.times++; return; }          // the same error in a loop is one entry
    ERR_LOG.push({ message: m, at, times: 1 });
    if (ERR_LOG.length > MAX) ERR_LOG.shift();
  }
  const frame = (stack) => { const m = /([^/\s()]+\.js)[^:\s]*:(\d+)/.exec(String(stack || "")); return m ? m[1] + ":" + m[2] : ""; };
  window.addEventListener("error", (ev) => { if (ev.message) note(ev.message, ev.filename ? file(ev.filename) + ":" + (ev.lineno || 0) : frame(ev.error && ev.error.stack)); });
  window.addEventListener("unhandledrejection", (ev) => {
    const r = ev.reason;
    note(r instanceof Error ? `${r.name}: ${r.message}` : typeof r === "string" ? r : "Unhandled rejection", frame(r && r.stack));
  });
})();
