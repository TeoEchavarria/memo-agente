/* Skills: reusable instructions (SKILL.md, the open Agent Skills format) that tasks can load. */
"use strict";

async function pageSkills(query) {
  crumbs.innerHTML = "Agent / Skills";
  view.innerHTML = `<h1>Skills</h1><p class="sub">A skill is a short set of instructions written once and reused by any agent task. Pick skills for a task in its editor on the <a href="#/jobs">Jobs</a> page.</p>
    <div class="toolbar">${canWrite() ? `<button class="btn primary" id="create">${ICON.plus} Create skill</button>` : ""}</div>
    <div class="panel"><div class="table-wrap" id="grid">${loading}</div></div>`;
  try {
    const { skills } = await S.get("/skills");
    $("#grid").innerHTML = skills.length ? `<table><thead><tr><th>Name</th><th>When to use it</th><th>Used by</th><th class="r">Size</th></tr></thead><tbody>${skills.map((s) =>
      `<tr class="click" data-href="#/skills/${esc(s.name)}"><td><a href="#/skills/${esc(s.name)}"><b class="mono">${esc(s.name)}</b></a>${s.valid ? "" : ' <span class="pill bad">Invalid</span>'}</td>
        <td style="white-space:normal;max-width:480px">${esc(s.description || "–")}</td><td>${s.used_by.length ? s.used_by.map(esc).join(", ") : '<span class="muted">No job</span>'}</td><td class="r num">${fmtBytes(s.bytes)}</td></tr>`).join("")}</tbody></table>`
      : empty("No skills yet", canWrite() ? "Create one to give your tasks reusable instructions." : "");
    $("#grid").onclick = (ev) => { const tr = ev.target.closest("tr[data-href]"); if (tr && !ev.target.closest("a")) location.hash = tr.dataset.href; };
  } catch (e) { $("#grid").innerHTML = errorBox(e, "the workspace service"); }
  const c = $("#create");
  const openCreate = () => openForm({
    title: "Create skill", submit: "Create",
    html: `<label class="field">Name<input name="skill" required maxlength="63" pattern="[a-z0-9][a-z0-9\\-]*" placeholder="concise-summary" autocomplete="off"><span class="hint">Lowercase letters, digits and <code>-</code>.</span></label>
      <label class="field">When should the agent use it?<input name="desc" required maxlength="300" placeholder="Write short summaries. Use it for any digest or recap." autocomplete="off"></label>`,
    onSubmit: async (f, close) => {
      const name = f.elements.skill.value.trim(), desc = f.elements.desc.value.trim();
      if (!/^[a-z0-9][a-z0-9-]{0,62}$/.test(name)) throw new Error("Use lowercase letters, digits and '-' for the name.");
      if (!desc) throw new Error("Describe when the agent should use this skill.");
      await S.put("/skills/" + encodeURIComponent(name), { content: `---\nname: ${name}\ndescription: ${desc.replace(/\n/g, " ")}\n---\n\n# ${name}\n\nWrite the instructions here.\n` });
      close(); toast("Skill created"); location.hash = "#/skills/" + name;
    },
  });
  if (c) c.onclick = openCreate;
  if (query === "new" && canWrite()) openCreate();
}

async function pageSkill(name) {
  crumbs.innerHTML = `<a href="#/skills">Skills</a> / ${esc(name)}`;
  view.innerHTML = loading;
  try {
    const [{ content }, { skills }] = await Promise.all([S.get("/skills/" + encodeURIComponent(name)), S.get("/skills")]);
    const meta = skills.find((s) => s.name === name) || { used_by: [] };
    view.innerHTML = `<div class="head-row"><div><h1 class="mono" style="font-size:20px">${esc(name)}</h1><p class="sub">Used by: ${meta.used_by.length ? meta.used_by.map(esc).join(", ") : "no job yet"}.</p></div>
      ${canWrite() ? `<div class="actions"><button class="btn danger" id="delete">Delete</button></div>` : ""}</div>
      <p class="hint" style="margin:0 0 10px">The file starts with a <code>name</code> and a <code>description</code> between <code>---</code> lines. Everything after is what the agent reads when a task uses this skill.</p>
      <div class="panel"><textarea id="md" class="code" spellcheck="false" rows="22" ${canWrite() ? "" : "readonly"} aria-label="SKILL.md">${esc(content)}</textarea>
      ${canWrite() ? `<div class="bar"><span class="form-error" id="err" hidden></span><span class="grow"></span><button class="btn" id="revert">Revert</button><button class="btn primary" id="save">Save</button></div>` : ""}</div>`;
    const save = $("#save");
    if (save) {
      $("#revert").onclick = () => { $("#md").value = content; $("#err").hidden = true; };
      save.onclick = async () => {
        save.disabled = true; $("#err").hidden = true;
        try { await S.put("/skills/" + encodeURIComponent(name), { content: $("#md").value }); toast("Skill saved"); } catch (e) { $("#err").textContent = e.message; $("#err").hidden = false; }
        save.disabled = false;
      };
      $("#delete").onclick = () => confirmBox("Delete skill", `Delete <b>${esc(name)}</b>? Tasks that list it will run without it.`, "Delete", async () => { await S.del("/skills/" + encodeURIComponent(name)); toast("Skill deleted"); location.hash = "#/skills"; });
    }
  } catch (e) { view.innerHTML = e.code === 404 ? empty("Skill not found", `<a href="#/skills">Back to Skills</a>`) : errorBox(e, "the workspace service"); }
}
