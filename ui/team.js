/* Team (C4): the tech lead's view. One column per person, most blocked first. Data: GET /team?scope=&days=&sync= */
"use strict";

const TEAM_STATES = [["pregunta", "Needs info"], ["revision", "In review"], ["en_curso", "In progress"], ["listo", "Ready"]];

async function pageTeam(query) {
  crumbs.innerHTML = "Agent / Team";
  const q = new URLSearchParams(query || "");
  const teams = ME.scopes.filter((s) => s.id !== "mine");
  let scope = q.get("team") || (SCOPE !== "mine" && teams.some((s) => s.id === SCOPE) ? SCOPE : (teams[0] || { id: "all" }).id);
  let days = ["1", "7", "30"].includes(q.get("days")) ? q.get("days") : "30";
  let onlyBlocked = false;
  view.innerHTML = `<h1>Team</h1><p class="sub">Who is blocked, at a glance. Red: waiting for an answer (Needs info). Amber: a pull request in review for more than 2 days.</p>
    <div class="toolbar team-tools">
      <label ${teams.length < 2 ? "hidden" : ""}>Team <select id="team-scope">${teams.map((s) => `<option value="${esc(s.id)}">${esc(s.label)}</option>`).join("")}</select></label>
      <label>Period <select id="team-days"><option value="1">1 day</option><option value="7">7 days</option><option value="30">30 days</option></select></label>
      <label class="check"><input type="checkbox" id="team-blocked"> Only blocked</label>
      <button class="btn" id="team-sync">Refresh</button>
    </div>
    <p class="muted team-note">Agent cost measures how much the agent was used on each person's tasks. It is not a measure of performance.</p>
    <p class="muted" id="team-totals"></p>
    <div class="team-budgets" id="team-budgets"></div>
    <div class="team-cols" id="team-cols">${loading}</div>
    <div class="team-unassigned" id="team-unassigned"></div>`;
  $("#team-scope").value = scope;
  $("#team-days").value = days;
  let data = null;
  const age = (d) => (d == null ? "" : `${d}d`);
  const card = (t) => `<li class="team-card${t.alert ? " old" : ""}"><span class="t">${t.url ? `<a href="${esc(t.url)}" target="_blank" rel="noopener">${esc(t.title || t.id)}</a>` : esc(t.title || t.id)}</span>
      ${t.pr ? `<a class="pr" href="${esc(t.pr)}" target="_blank" rel="noopener">PR</a>` : ""}<span class="age">${age(t.days)}${t.alert ? "!" : ""}</span></li>`;
  const column = (p) => {
    const blocked = p.blocked > 0, amber = !blocked && p.review_alert;
    const mine = p.tasks.filter((t) => !t.unassigned);
    const body = TEAM_STATES.map(([k, label]) => {
      const ts = mine.filter((t) => t.key === k);
      return ts.length ? `<h4>${esc(ts[0].state || label)}</h4><ul>${ts.map(card).join("")}</ul>` : "";
    }).join("") || '<p class="muted">No open tasks</p>';
    return `<details class="team-col${blocked ? " blocked" : amber ? " amber" : ""}" open data-login="${esc(p.login)}">
      <summary><b>${esc(p.name)}</b> <span class="muted">${esc(p.role || "")}</span>
        <div class="team-badges">${p.blocked ? `<span class="pill bad">⛔ ${p.blocked} Needs info</span>` : ""}${p.in_review ? `<span class="pill ${p.review_alert ? "warn" : ""}">⏳ ${p.in_review} PR in review</span>` : ""}${!p.blocked && !p.in_review ? `<span class="muted">${p.open} open</span>` : ""}</div>
        <div class="team-load" title="open tasks"><span style="width:${Math.min(100, p.open * 20)}%"></span></div><span class="muted">load ${p.open} · $${p.usd.toFixed(2)} · ${p.runs} run${p.runs === 1 ? "" : "s"}</span>
      </summary>${body}</details>`;
  };
  const draw = () => {
    if (!data) return;
    const t = data.totals;
    $("#team-totals").textContent = `${t.people} people · ${t.open} open · ${t.blocked} blocked · ${t.in_review} PRs in review · $${t.usd.toFixed(2)} agent cost (${data.days} d)`
      + (data.errors && data.errors.length ? ` · ${data.errors.join("; ")}` : "");
    drawBudgets();
    const people = onlyBlocked ? data.people.filter((p) => p.blocked || p.review_alert) : data.people;
    $("#team-cols").innerHTML = people.length ? people.map(column).join("") : empty(onlyBlocked ? "Nobody is blocked" : "No people in this team", "");
    const u = data.unassigned || { tasks: [] };
    $("#team-unassigned").innerHTML = u.tasks.length ? `<b>Unassigned (→ lead ${esc(u.lead || "?")}): ${u.tasks.length}</b> ${u.tasks.map((x) => `<span class="chip">${esc(x.title || x.id)}</span>`).join(" ")}` : "";
  };
  // C6: cost per owning team (a shared project counts only in its first team) and the team's daily cap.
  let teamInfo = [];
  const drawBudgets = () => {
    const by = (data && data.by_team) || { teams: {}, all: { usd: 0 } };
    const rows = Object.entries(by.teams).map(([id, v]) => {
      const t = teamInfo.find((x) => x.id === id) || {}, s = t.spend || {}, cap = (t.budget || {}).usd_dia;
      const pct = cap ? Math.min(100, (s.usd_hoy || 0) / cap * 100) : 0;
      return `<div class="team-budget${s.permitido === false ? " bad" : ""}"><b>${esc(t.name || id)}</b> $${v.usd.toFixed(2)} (${data.days} d)
        · today $${(s.usd_hoy || 0).toFixed(2)} / ${cap ? "$" + cap.toFixed(2) : "no team cap"}${s.permitido === false ? ` <span class="pill bad">paused: ${esc(s.motivo)}</span>` : ""}
        <div class="team-load"><span style="width:${pct}%"></span></div>
        <button class="btn small" data-budget="${esc(id)}">Edit cap</button></div>`;
    });
    $("#team-budgets").innerHTML = rows.length ? rows.join("") + (rows.length > 1 ? `<p class="muted">All my teams: $${by.all.usd.toFixed(2)} (each cost counted once)</p>` : "") : "";
    $("#team-budgets").querySelectorAll("[data-budget]").forEach((b) => b.onclick = async () => {
      const id = b.dataset.budget, t = teamInfo.find((x) => x.id === id) || {}, cur = (t.budget || {}).usd_dia || 0;
      const v = prompt(`Daily cap for ${t.name || id} in USD (0 = only the global cap):`, String(cur));
      if (v === null) return;
      const n = Number(v);
      if (!Number.isFinite(n) || n < 0) { toast("Enter a number of USD, 0 or more"); return; }
      if (!confirm(`Change the daily cap of ${t.name || id} from $${cur} to $${n}? The global cap still applies.`)) return;
      try { teamInfo = (await S.put(`/teams/${encodeURIComponent(id)}/budget`, { ...(t.budget || {}), usd_dia: n })).teams; drawBudgets(); toast("Team cap saved"); }
      catch (e) { toast(e.message || String(e)); }
    });
  };
  const load = async (sync) => {
    $("#team-cols").innerHTML = loading;
    try { teamInfo = (await S.get("/teams")).teams || []; } catch (e) { teamInfo = []; }
    try { data = await S.get(`/team?scope=${encodeURIComponent(scope)}&days=${days}${sync ? "&sync=1" : ""}`); draw(); }
    catch (e) { $("#team-cols").innerHTML = `<p class="err">${esc(e.message || String(e))}</p>`; }
  };
  $("#team-scope").onchange = (e) => { scope = e.target.value; load(false); };
  $("#team-days").onchange = (e) => { days = e.target.value; load(false); };
  $("#team-blocked").onchange = (e) => { onlyBlocked = e.target.checked; draw(); };
  $("#team-sync").onclick = () => load(true);
  await load(false);
}
