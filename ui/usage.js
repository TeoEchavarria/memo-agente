/* Usage: what the worker spends on Claude, by day and by job. */
"use strict";

const usageState = { days: 30 };
const PALETTE = ["var(--bar-1)", "var(--bar-2)", "var(--bar-3)", "var(--bar-4)", "var(--bar-5)", "var(--bar-6)"];

async function pageUsage() {
  crumbs.innerHTML = "Account / Usage";
  view.innerHTML = `<h1>Usage</h1><p class="sub">What the worker spends on Claude, by day and by job.</p>
    <div class="toolbar"><div class="seg" id="seg-days" role="group" aria-label="Period"></div></div>
    <div class="panel" id="usage">${loading}</div><div id="budget"></div>`;
  const seg = $("#seg-days");
  const draw = async () => {
    seg.innerHTML = [7, 30, 90].map((d) => `<button type="button" data-d="${d}" aria-pressed="${usageState.days === d}">Last ${d} days</button>`).join("");
    seg.onclick = (ev) => { const b = ev.target.closest("button"); if (b) { usageState.days = Number(b.dataset.d); draw(); } };
    let runs;
    try { runs = await loadRuns(); } catch (e) { $("#usage").innerHTML = errorBox(e, "MLflow"); return; }
    const since = Date.now() - usageState.days * 86400000;
    const rs = runs.filter((r) => r.start >= since);
    if (!rs.length) { $("#usage").innerHTML = empty("No usage in this period", "Costs appear after a job's first run with tracking on."); return; }
    const tot = { usd: sum(rs, "usd"), tok: sum(rs, "tokens"), dur: sum(rs, "dur") };
    const jobs = [...new Set(rs.map((r) => r.job))].sort();
    const color = (j) => PALETTE[jobs.indexOf(j) % PALETTE.length];
    const byJob = jobs.map((j) => { const x = rs.filter((r) => r.job === j); return { j, n: x.length, tok: sum(x, "tokens"), usd: sum(x, "usd"), dur: sum(x, "dur") / x.length }; });
    $("#usage").innerHTML = `<div class="totals">
        <div class="t"><b class="num">${fmtUsd(tot.usd)}</b><span>Cost</span></div>
        <div class="t"><b class="num">${fmtInt(tot.tok)}</b><span>Tokens</span></div>
        <div class="t"><b class="num">${fmtInt(rs.length)}</b><span>Model calls</span></div>
        <div class="t"><b class="num">${fmtDur(tot.dur / rs.length)}</b><span>Average duration</span></div></div>
      <div class="chart">${chart(rs, jobs, usageState.days, color)}</div>
      <div class="legend">${jobs.map((j) => `<span><i style="background:${color(j)}"></i>${esc(j)}</span>`).join("")}</div>
      <div class="table-wrap" style="border-top:1px solid var(--line-soft)"><table><thead><tr><th>Job</th><th class="r">Calls</th><th class="r">Tokens</th><th class="r">Cost</th><th class="r">Avg duration</th></tr></thead><tbody>
        ${byJob.map((x) => `<tr><td>${esc(x.j)}</td><td class="r num">${fmtInt(x.n)}</td><td class="r num">${fmtInt(x.tok)}</td><td class="r num">${fmtUsd(x.usd)}</td><td class="r num">${fmtDur(x.dur)}</td></tr>`).join("")}
      </tbody></table></div>`;
  };
  await draw();
  try {
    const c = await getJson("/api/memo/config");
    const meter = (label, used, cap) => cap ? `<div class="row"><span>${label}</span><div class="meter ${used / cap > 0.8 ? "hot" : ""}"><span style="width:${Math.min(100, (used / cap) * 100).toFixed(1)}%"></span></div><span class="num muted">${fmtInt(used)} / ${fmtInt(cap)} tokens</span></div>` : "";
    $("#budget").innerHTML = `<h2 style="margin-top:22px">Token limits</h2><div class="panel budget">
      ${meter("Last hour", c.ultima_hora?.tokens || 0, c.config?.tokens_hora)}${meter("Last 24 hours", c.ultimas_24h?.tokens || 0, c.config?.tokens_dia)}
      <p class="hint" style="margin:10px 0 0">${c.permitido ? "The worker is allowed to run." : "The worker is blocked: " + esc(c.motivo || "limit reached")}. Limits are set in Memo (Claude → Settings).</p></div>`;
  } catch (e) {
    $("#budget").innerHTML = `<p class="hint" style="margin-top:18px">Token limits are not shown: Memo isn't connected. See <a href="#/catalog/connections">Connections</a>.</p>`;
  }
}

function chart(rs, jobs, days, color) {
  const W = 760, H = 220, L = 46, B = 24, T = 8, R = 6;
  const day = (ms) => { const d = new Date(ms); return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime(); };
  const today = day(Date.now());
  const buckets = [];
  for (let i = days - 1; i >= 0; i--) buckets.push({ t: today - i * 86400000, by: Object.fromEntries(jobs.map((j) => [j, 0])) });
  const idx = new Map(buckets.map((b, i) => [b.t, i]));
  for (const r of rs) { const i = idx.get(day(r.start)); if (i !== undefined) buckets[i].by[r.job] += r.usd; }
  const totals = buckets.map((b) => Object.values(b.by).reduce((a, v) => a + v, 0));
  const max = niceMax(Math.max(...totals, 0.001));
  const bw = (W - L - R) / buckets.length, gap = Math.min(4, bw * 0.25);
  const y = (v) => T + (H - T - B) * (1 - v / max);
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Cost per day, stacked by job">`;
  for (let i = 0; i <= 4; i++) { const v = (max / 4) * i; svg += `<line class="axis" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${fmtUsd(v).replace(/0+$/, "").replace(/\.$/, "")}</text>`; }
  buckets.forEach((b, i) => {
    let acc = 0;
    jobs.forEach((j) => { const v = b.by[j]; if (!v) return; const h = y(acc) - y(acc + v); svg += `<rect x="${(L + i * bw + gap / 2).toFixed(1)}" y="${y(acc + v).toFixed(1)}" width="${Math.max(1, bw - gap).toFixed(1)}" height="${Math.max(0.5, h).toFixed(1)}" rx="1.5" fill="${color(j)}"><title>${esc(new Date(b.t).toLocaleDateString("en-US", { month: "short", day: "numeric" }))} · ${esc(j)} · ${fmtUsd(v)}</title></rect>`; acc += v; });
    const every = Math.ceil(buckets.length / 8);
    if (i % every === 0) svg += `<text x="${(L + i * bw + bw / 2).toFixed(1)}" y="${H - 6}" text-anchor="middle">${new Date(b.t).toLocaleDateString("en-US", { month: "short", day: "numeric" })}</text>`;
  });
  return svg + "</svg>";
}
function niceMax(v) { const p = Math.pow(10, Math.floor(Math.log10(v))); const n = v / p; return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p; }
