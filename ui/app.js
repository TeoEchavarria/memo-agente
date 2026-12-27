/* memo-agente workspace — router. Pages live in the other scripts (runs, jobs, skills, mcp, connections, catalog, usage). */
"use strict";

function route() {
  clearInterval(timer);
  const u = scopeFromUrl();
  if (u && scopeIds().includes(u) && u !== SCOPE) { SCOPE = u; $("#scope").value = u; }
  const [path, query] = (location.hash.slice(1) || "/jobs").split("?");
  const p = path.split("/").filter(Boolean).map(decodeURIComponent);
  let active = "jobs";
  crumbs.innerHTML = "";
  if (p[0] === "jobs" && p[1]) { active = "jobs"; pageJob(p[1], p[2], query); }
  else if (p[0] === "jobs") { active = "jobs"; pageJobs(query); }
  else if (p[0] === "runs" && p[1] && p[2]) { active = "jobs"; pageRun(p[1], p[2]); }
  else if (p[0] === "runs") { active = "jobs"; pageRuns(); }
  else if (p[0] === "skills" && p[1]) { active = "skills"; pageSkill(p[1]); }
  else if (p[0] === "skills") { active = "skills"; pageSkills(query); }
  else if (p[0] === "projects" && p[1]) { active = "projects"; pageProject(p[1], query); }
  else if (p[0] === "projects") { active = "projects"; pageProjects(); }
  else if (p[0] === "team") { active = "team"; pageTeam(query); }
  else if (p[0] === "mcp") { active = "mcp"; pageMcp(query); }
  else if (p[0] === "usage") { active = "usage"; pageUsage(); }
  else if (p[0] === "connections" || (p[0] === "catalog" && p[1] === "connections")) { active = "connections"; pageConnections(); }
  else if (p[0] === "catalog") { active = "catalog"; pageCatalog(p.slice(1), query); }
  else { active = "jobs"; pageJobs(query); }
  document.querySelectorAll(".nav a.item").forEach((a) => (a.dataset.route === active ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  $("#nav").classList.remove("open");
  $("#menu").setAttribute("aria-expanded", "false");
  document.title = "memo-agente workspace";
  window.scrollTo(0, 0);
  document.body.classList.toggle("in-catalog", active === "catalog");
}
$("#menu").addEventListener("click", () => { const open = $("#nav").classList.toggle("open"); $("#menu").setAttribute("aria-expanded", String(open)); });
window.addEventListener("hashchange", route);

/* Scope selector (C3): hidden when only "All teams" exists (no equipos.json). Changing it repaints the page without reloading. */
function setScope(id) {
  SCOPE = id;
  $("#scope").value = id;
  try { localStorage.setItem("memo.scope", id); } catch { /* sin storage */ }
  if (/[?&]scope=/.test(location.hash)) location.hash = location.hash.replace(/([?&]scope=)[^&]*/, "$1" + encodeURIComponent(id));
  else route();
}
document.addEventListener("click", (ev) => { const a = ev.target.closest("[data-scope]"); if (a) { ev.preventDefault(); setScope(a.dataset.scope); } });      // sin onclick en el HTML: la CSP lo bloquea
function drawScope() {
  const ag = $("#agent-id");
  if (ag && AGENT && AGENT.id) { ag.textContent = "agent: " + AGENT.id; ag.title = "Aliases: " + (AGENT.aliases || []).join(", "); ag.hidden = false; }
  const sel = $("#scope");
  sel.innerHTML = ME.scopes.map((s) => `<option value="${esc(s.id)}">${esc(s.label)}${s.role ? " (" + esc(s.role) + ")" : ""}</option>`).join("");
  sel.value = SCOPE;
  $("#scope-wrap").hidden = ME.scopes.length < 2;
  sel.onchange = () => setScope(sel.value);
  if (ME.name) {
    $("#who-name").textContent = ME.name;
    const av = $(".who .avatar");
    if (av) av.textContent = ME.name.trim().charAt(0).toUpperCase() || "M";
  }
}
ME_READY.then(() => { drawScope(); route(); });
