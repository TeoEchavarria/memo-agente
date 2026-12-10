"""Works the Google Tasks list "CLAUDE": triages each task, prepares a draft and runs what you approve.

This file lives in /Workspace/memo-agente/system/, so it runs with the worker's credentials (Memo, Claude session, GitHub).
Everything else in the workspace runs with a clean environment. Edit with care."""
import sys

from agente.entrada import procesar_google_tasks

sys.exit(procesar_google_tasks())
