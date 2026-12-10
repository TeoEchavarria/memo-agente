/* memo-agente workspace — router. Pages live in the other scripts (runs, jobs, skills, mcp, connections, catalog, usage). */
"use strict";

function route() {
  clearInterval(timer);
  const [path, query] = (location.hash.slice(1) || "/jobs").split("?");
  const p = path.split("/").filter(Boolean).map(decodeURIComponent);
  let active = "jobs";
  crumbs.innerHTML = "";
  if (p[0] === "jobs" && p[1]) { active = "jobs"; pageJob(p[1], p[2]); }
  else if (p[0] === "jobs") { active = "jobs"; pageJobs(); }
  else if (p[0] === "runs" && p[1] && p[2]) { active = "runs"; pageRun(p[1], p[2]); }
  else if (p[0] === "runs") { active = "runs"; pageRuns(); }
  else if (p[0] === "skills" && p[1]) { active = "skills"; pageSkill(p[1]); }
  else if (p[0] === "skills") { active = "skills"; pageSkills(); }
  else if (p[0] === "mcp") { active = "mcp"; pageMcp(); }
  else if (p[0] === "usage") { active = "usage"; pageUsage(); }
  else if (p[0] === "catalog" && p[1] === "volumes") { active = "volumes"; pageVolumes(p.slice(2), query === "file"); }
  else if (p[0] === "catalog" && p[1] === "connections") { active = "connections"; pageConnections(); }
  else if (p[0] === "catalog") { active = "tables"; pageTables(p[2] && p[3] ? p[2] + "." + p[3] : p[2]); }
  else { active = "jobs"; pageJobs(); }
  document.querySelectorAll(".nav a.item").forEach((a) => (a.dataset.route === active ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  $("#nav").classList.remove("open");
  $("#menu").setAttribute("aria-expanded", "false");
  document.title = "memo-agente workspace";
  window.scrollTo(0, 0);
}
$("#menu").addEventListener("click", () => { const open = $("#nav").classList.toggle("open"); $("#menu").setAttribute("aria-expanded", String(open)); });
window.addEventListener("hashchange", route);
route();
