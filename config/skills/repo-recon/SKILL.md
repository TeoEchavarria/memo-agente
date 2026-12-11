---
name: repo-recon
description: Explore the repository yourself before asking questions. Use it for any task that points at a repository (a [project] or [project][repo] tag).
---

# Repo recon

The task already names the project, and you have the repository. Never ask where the code is or which repository it lives in.

1. Read the REPOSITORY SURVEY in the prompt first: layout, README and the files that match the request.
2. Confirm with your own tools before deciding anything: Glob for file names, Grep for the strings in the request, Read the files that matter. Follow imports one or two hops.
3. If the request quotes text (labels, categories, error messages), search for that exact text; it usually leads straight to the file.
4. Decide from what you found. State the files you will change in your summary.
5. Prefer acting. The result is a draft pull request, which is reversible: when a question has a sensible default, take it and state the assumption in your summary instead of asking. Ask only when there is no sensible default and the answer changes what gets built, or when the action is irreversible or leaves the machine. Every question must cite the files you looked at.
6. If the project has several repositories, pick the one the evidence points to and say why. Touch another repository only if the change really spans both.
