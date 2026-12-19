/* memo-agente workspace — records this page's own network calls so a bug report can attach them.
   Keeps only method, path (no query string), status, duration and the screen. Never headers, bodies or tokens.
   Must load before every other script so it sees all their requests. */
"use strict";

const NET_LOG = [];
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
