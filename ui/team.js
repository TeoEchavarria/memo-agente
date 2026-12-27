/* Team (C4, rediseñada): una tarjeta por persona con su carga, lo bloqueado primero y sus tareas activas enlazadas al hilo.
   Patron de las herramientas de equipo (ClickUp Team view, Asana Workload, Mosaic): resumen arriba, una tarjeta por persona con barra de carga, y una tarjeta de «sin asignar».
   Datos: GET /team?scope=&days=&sync= y GET /teams (topes). Solo cuenta trabajo ACTIVO (Needs info · In review · In progress · Ready): ni epicas ni Backlog. */
"use strict";

const TM_ORDER = [["pregunta", "Needs info", "bad"], ["revision", "In review", "warn"], ["en_curso", "In progress", "run"], ["listo", "Ready", ""]];
const TM_MAX = 5;

async function pageTeam(query) {
  crumbs.innerHTML = "Agent / Team";
  const q = new URLSearchParams(query || "");
  const teams = ME.scopes.filter((s) => s.id !== "mine");
  let scope = q.get("team") || (SCOPE !== "mine" && teams.some((s) => s.id === SCOPE) ? SCOPE : (teams[0] || { id: "all" }).id);
  let days = ["1", "7", "30"].includes(q.get("days")) ? q.get("days") : "30";
  let onlyBlocked = false, data = null, teamInfo = [];
  const EXPANDED = new Set();
  view.innerHTML = `<div class="tm-head"><div><h1>Team</h1><p class="sub">Who is working on what, and who is stuck. Blocked people first.</p></div>
      <div class="tm-tools">
        <label ${teams.length < 2 ? "hidden" : ""} class="tm-field"><span>Team</span><select id="team-scope">${teams.map((s) => `<option value="${esc(s.id)}">${esc(s.label)}</option>`).join("")}</select></label>
        <div class="seg" id="team-days" role="group" aria-label="Period">${[["1", "1 day"], ["7", "7 days"], ["30", "30 days"]].map(([v, l]) => `<button type="button" data-d="${v}">${l}</button>`).join("")}</div>
        <label class="switch mini"><input type="checkbox" id="team-blocked"><span class="knob"></span><span>Only blocked</span></label>
        <button class="btn" id="team-sync" type="button">${ICON.refresh || "↻"} Refresh</button>
      </div></div>
    <div class="tm-kpis" id="team-totals"></div>
    <div class="tm-budgets" id="team-budgets"></div>
    <div class="tm-grid" id="team-cols">${loading}</div>
    <div id="team-unassigned"></div>
    <p class="muted small tm-note">Agent cost is how much the agent was used on each person's tasks. It is not a measure of performance.</p>`;
  $("#team-scope").value = scope;
  const segSync = () => view.querySelectorAll("#team-days button").forEach((b) => b.classList.toggle("on", b.dataset.d === days));
  segSync();

  const initials = (n) => String(n || "?").split(/[\s._-]+/).filter(Boolean).slice(0, 2).map((x) => x[0]).join("").toUpperCase() || "?";
  const isEpic = (t) => /^\s*(\[[^\]]*\]\s*)?(épica|epica|epic)\b/i.test(t.title || "");
  const isBacklog = (t) => String(t.state || "").toLowerCase() === "backlog";
  const active = (p) => (p.tasks || []).filter((t) => !t.unassigned && !isEpic(t) && !isBacklog(t));
  const backlog = (p) => (p.tasks || []).filter((t) => !t.unassigned && !isEpic(t) && isBacklog(t)).length;
  const rank = (t) => { const i = TM_ORDER.findIndex(([k]) => k === t.key); return i < 0 ? 9 : i; };
  const age = (d) => (d == null ? "" : d === 0 ? "today" : `${d}d`);
  const link = (t) => (t.project ? `#/projects/${encodeURIComponent(t.project)}?thread=${encodeURIComponent(t.id)}` : t.url || "#");

  const taskRow = (t) => {
    const [, , kind] = TM_ORDER.find(([k]) => k === t.key) || ["", "", ""];
    return `<li class="tm-task"><span class="tm-dot ${kind}" title="${esc(t.state || "")}"></span>
      <a class="tm-tt" href="${esc(link(t))}">${esc(String(t.title || t.id).replace(/^\[[^\]]+\]\s*/, ""))}</a>
      <span class="tm-meta">${t.pr ? `<a class="chip mono" href="${esc(t.pr)}" target="_blank" rel="noopener noreferrer" title="Open the pull request">PR</a>` : ""}<span class="est ${kind}">${esc(t.state || "")}</span><span class="muted small ${t.alert ? "tm-late" : ""}" title="Time in this state">${age(t.days)}${t.alert ? " (late)" : ""}</span></span></li>`;
  };
/* In a big program the steps of one area go in one chip: fifteen loose names do not say what a person does. */
const tmSteps = (steps) => { const by = {}, out = []; steps.forEach((s) => { const k = s.area && s.project + "|" + s.area; if (!k) out.push(s); else if (by[k]) { by[k].all.push(s.name); by[k].name = `${s.area} (${by[k].all.length} steps)`; } else out.push(by[k] = { ...s, all: [s.name] }); }); return out; };
  const loadBar = (ts) => {
    const segs = TM_ORDER.map(([k, label, kind]) => ({ label, kind, c: ts.filter((t) => t.key === k).length })).filter((s) => s.c);
    return ts.length ? `<div class="tm-bar" role="img" aria-label="${esc(segs.map((s) => `${s.c} ${s.label}`).join(", "))}">${segs.map((s) => `<span class="${s.kind || "idle"}" style="flex:${s.c}" title="${s.c} ${esc(s.label)}"></span>`).join("")}</div>
      <div class="tm-legend">${segs.map((s) => `<span><i class="${s.kind || "idle"}"></i>${s.c} ${esc(s.label)}</span>`).join("")}</div>` : '<div class="tm-bar empty"></div>';
  };
  const person = (p) => {
    const ts = active(p).sort((a, b) => rank(a) - rank(b) || (b.days || 0) - (a.days || 0));
    const blocked = ts.filter((t) => t.key === "pregunta").length, review = ts.filter((t) => t.key === "revision").length, working = ts.filter((t) => t.key === "en_curso").length;
    const status = blocked ? ["Blocked", "bad"] : p.review_alert ? ["PR waiting", "warn"] : working ? ["Working", "run"] : review || ts.length ? ["Queued", ""] : ["Free", "ok"];
    const open = EXPANDED.has(p.login), shown = open ? ts : ts.slice(0, TM_MAX), more = ts.length - shown.length, bl = backlog(p);
    return `<article class="tm-card ${blocked ? "blocked" : p.review_alert ? "amber" : ""}" data-login="${esc(p.login)}">
      <header><span class="tm-av">${esc(initials(p.name || p.login))}</span><div class="tm-who"><b>${esc(p.name || p.login)}</b><span class="muted small">${esc(p.role || "member")}</span></div><span class="est ${status[1]}">${status[0]}</span></header>
      ${loadBar(ts)}
      <div class="tm-stats"><span><b>${ts.length}</b> active</span><span><b>$${Number(p.usd || 0).toFixed(2)}</b> agent</span><span><b>${p.runs || 0}</b> run${p.runs === 1 ? "" : "s"}</span></div>
      ${(p.steps || []).length ? `<div class="tm-steps"><span class="muted small">In charge of</span>${tmSteps(p.steps).map((s) => `<a class="chip" href="#/projects/${encodeURIComponent(s.project)}?flow=${encodeURIComponent(s.step)}" title="${esc(s.all ? s.all.join(", ") : `Open it in the flow of ${s.project}`)}">${esc(s.name)}</a>`).join("")}</div>` : ""}
      ${ts.length ? `<ul class="tm-tasks">${shown.map(taskRow).join("")}</ul>` : '<p class="muted small tm-empty">Nothing active. Free to take work.</p>'}
      ${more > 0 ? `<button type="button" class="tm-more" data-more="${esc(p.login)}">Show ${more} more</button>` : open && ts.length > TM_MAX ? `<button type="button" class="tm-more" data-more="${esc(p.login)}">Show less</button>` : ""}
      ${bl ? `<p class="muted small tm-bl">${bl} in backlog</p>` : ""}</article>`;
  };
  const kpi = (v, label, kind) => `<div class="tm-kpi ${kind || ""}"><b>${v}</b><span>${esc(label)}</span></div>`;

  const draw = () => {
    if (!data) return;
    const ppl = data.people.map((p) => ({ p, ts: active(p) }));
    const act = ppl.reduce((n, x) => n + x.ts.length, 0), blk = ppl.reduce((n, x) => n + x.ts.filter((t) => t.key === "pregunta").length, 0), rev = ppl.reduce((n, x) => n + x.ts.filter((t) => t.key === "revision").length, 0);
    $("#team-totals").innerHTML = kpi(data.totals.people, data.totals.people === 1 ? "person" : "people") + kpi(act, "active tickets") + kpi(blk, "blocked", blk ? "bad" : "") + kpi(rev, "PRs in review", rev ? "warn" : "") + kpi("$" + Number(data.totals.usd || 0).toFixed(2), `agent cost · ${data.days} d`);
    drawBudgets();
    const lista = ppl.filter(({ p, ts }) => !onlyBlocked || ts.some((t) => t.key === "pregunta") || p.review_alert)
      .sort((a, b) => (b.ts.filter((t) => t.key === "pregunta").length - a.ts.filter((t) => t.key === "pregunta").length) || ((b.p.review_alert | 0) - (a.p.review_alert | 0)) || (b.ts.length - a.ts.length)).map((x) => x.p);
    $("#team-cols").innerHTML = lista.length ? lista.map(person).join("") : empty(onlyBlocked ? "Nobody is blocked" : "No people in this team", onlyBlocked ? "Everyone can keep going." : "Add people in equipos.json.");
    const u = (data.unassigned || { tasks: [] }), ut = (u.tasks || []).filter((t) => !isEpic(t) && !isBacklog(t));
    $("#team-unassigned").innerHTML = ut.length ? `<article class="tm-card tm-un"><header><span class="tm-av dashed">?</span><div class="tm-who"><b>Unassigned</b><span class="muted small">goes to the lead${u.lead ? ": " + esc(u.lead) : ""}</span></div><span class="est warn">${ut.length}</span></header><ul class="tm-tasks">${ut.map(taskRow).join("")}</ul></article>` : "";
    if (data.errors && data.errors.length) $("#team-unassigned").insertAdjacentHTML("beforeend", `<p class="err small">${esc(data.errors.join("; "))}</p>`);
  };

  // C6: costo por equipo y su tope diario (editable en la propia tarjeta, sin ventanas emergentes)
  const drawBudgets = () => {
    const by = (data && data.by_team) || { teams: {}, all: { usd: 0 } };
    const rows = Object.entries(by.teams).map(([id, v]) => {
      const t = teamInfo.find((x) => x.id === id) || {}, s = t.spend || {}, cap = (t.budget || {}).usd_dia, pct = cap ? Math.min(100, ((s.usd_hoy || 0) / cap) * 100) : 0;
      return `<div class="tm-bud ${s.permitido === false ? "bad" : ""}"><div class="tm-bud-h"><b>${esc(t.name || id)}</b><span class="muted small">$${v.usd.toFixed(2)} · ${data.days} d</span>${s.permitido === false ? `<span class="est bad">paused: ${esc(s.motivo)}</span>` : ""}</div>
        <div class="tm-bar"><span class="${pct > 85 ? "bad" : "run"}" style="flex:${pct || 0}"></span><span class="idle" style="flex:${100 - pct}"></span></div>
        <form class="tm-cap" data-team="${esc(id)}"><span class="muted small">Today $${(s.usd_hoy || 0).toFixed(2)} of</span><input type="number" min="0" step="0.5" value="${cap || 0}" aria-label="Daily cap in US dollars"><span class="muted small">/day (0 = global cap only)</span><button class="btn small" type="submit">Save</button></form></div>`;
    });
    $("#team-budgets").innerHTML = rows.join("");
    $("#team-budgets").querySelectorAll("form[data-team]").forEach((f) => f.onsubmit = async (ev) => {
      ev.preventDefault();
      const id = f.dataset.team, t = teamInfo.find((x) => x.id === id) || {}, n = Number(f.querySelector("input").value), btn = f.querySelector("button");
      if (!Number.isFinite(n) || n < 0) { toast("Enter a number of USD, 0 or more.", "bad"); return; }
      btn.disabled = true;
      try { teamInfo = (await S.put(`/teams/${encodeURIComponent(id)}/budget`, { ...(t.budget || {}), usd_dia: n })).teams; drawBudgets(); toast("Team cap saved."); }
      catch (e) { toast(e.message || String(e), "bad"); btn.disabled = false; }
    });
  };

  const load = async (sync) => {
    const btn = $("#team-sync");
    btn.disabled = true; btn.classList.add("busy");
    if (!data) $("#team-cols").innerHTML = loading;
    try { teamInfo = (await S.get("/teams")).teams || []; } catch (e) { teamInfo = []; }
    try { data = await S.get(`/team?scope=${encodeURIComponent(scope)}&days=${days}${sync ? "&sync=1" : ""}`); draw(); }
    catch (e) { $("#team-cols").innerHTML = `<p class="err">${esc(e.message || String(e))}</p>`; }
    finally { btn.disabled = false; btn.classList.remove("busy"); }
  };
  $("#team-scope").onchange = (e) => { scope = e.target.value; data = null; load(false); };
  $("#team-days").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; days = b.dataset.d; segSync(); load(false); };
  $("#team-blocked").onchange = (e) => { onlyBlocked = e.target.checked; draw(); };
  $("#team-sync").onclick = () => load(true);
  $("#team-cols").onclick = (e) => { const m = e.target.closest("[data-more]"); if (!m) return; const k = m.dataset.more; EXPANDED.has(k) ? EXPANDED.delete(k) : EXPANDED.add(k); draw(); };
  await load(false);
}
