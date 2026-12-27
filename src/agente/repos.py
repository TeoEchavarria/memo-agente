"""Checkouts de los proyectos: un clon por proyecto y un worktree por agente (aislamiento sin colisiones de archivos).

El token de GitHub nunca va en la URL ni en los argumentos del proceso (se veria en `ps`): viaja por una cabecera
`http.extraheader` pasada en variables de entorno del proceso `git`."""
from __future__ import annotations

import base64
import functools
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

from .proyectos import Proyecto

GITHUB = "https://github.com/"
RAMA = re.compile(r"claude/[a-z0-9][a-z0-9._-]{0,60}")


class ErrorGit(Exception):
    pass


_TROZO = re.compile(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def _entorno(token: str = "") -> dict:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1"}
    if token:
        cab = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.https://github.com/.extraheader",
                   GIT_CONFIG_VALUE_0=f"Authorization: Basic {cab}")
    return env


def git(args: list[str], cwd: Path | None = None, token: str = "", timeout: int = 300) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=cwd, env=_entorno(token), capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ErrorGit(f"git {args[0]}: {e}") from None
    if r.returncode:
        raise ErrorGit(f"git {args[0]} fallo: {(r.stderr or r.stdout).strip()[:300].replace(token, '***') if token else (r.stderr or r.stdout).strip()[:300]}")
    return r.stdout.strip()


def dir_proyecto(repos_dir: Path, p: Proyecto) -> Path:
    return repos_dir / (p.carpeta or p.id)


_cerrojos: dict[str, threading.RLock] = {}
_cerrojos_llave = threading.Lock()


def cerrojo_de(repos_dir: Path, p: Proyecto) -> threading.RLock:
    """Uno por clon: dos tickets del mismo repo (van en paralelo) no hacen `fetch` ni crean o quitan worktrees a la vez. Repos distintos no se esperan."""
    with _cerrojos_llave:
        return _cerrojos.setdefault(str(dir_proyecto(repos_dir, p)), threading.RLock())


def _en_turno(fn):
    @functools.wraps(fn)
    def f(repos_dir: Path, p: Proyecto, *a, **k):
        with cerrojo_de(repos_dir, p):
            return fn(repos_dir, p, *a, **k)
    return f


@_en_turno
def asegurar_clon(repos_dir: Path, p: Proyecto, token: str = "", remoto: str | None = None) -> Path:
    """Clona si no existe; si existe, trae lo ultimo de la rama base. `remoto` solo se cambia en pruebas."""
    destino = dir_proyecto(repos_dir, p)
    url = remoto or f"{GITHUB}{p.repo}.git"
    if (destino / ".git").exists():
        git(["fetch", "--prune", "origin", p.rama_base], destino, token)
    else:
        repos_dir.mkdir(parents=True, exist_ok=True)
        git(["clone", "--no-tags", url, str(destino)], None, token)
    return destino


@_en_turno
def crear_worktree(repos_dir: Path, p: Proyecto, destino: Path, rama: str, desde: str | None = None, reutilizar: bool = False) -> Path:
    """Worktree nuevo en `destino` con la rama `claude/...` partiendo de `origin/<rama_base>` (o de `desde`).
    Con `reutilizar`, si ya hay un worktree en esa rama se conserva tal cual (una tarea que se reanudo tras una pregunta no pierde su trabajo)."""
    if not RAMA.fullmatch(rama):
        raise ErrorGit("La rama del agente debe llamarse claude/<algo>.")
    clon = dir_proyecto(repos_dir, p)
    destino.parent.mkdir(parents=True, exist_ok=True)
    if destino.exists():
        if reutilizar and (destino / ".git").exists():
            try:
                if git(["rev-parse", "--abbrev-ref", "HEAD"], destino) == rama:
                    return destino
            except ErrorGit:
                pass
        quitar_worktree(repos_dir, p, destino)
    git(["worktree", "add", "-B", rama, str(destino), desde or f"origin/{p.rama_base}"], clon)
    return destino


@_en_turno
def quitar_worktree(repos_dir: Path, p: Proyecto, destino: Path) -> None:
    clon = dir_proyecto(repos_dir, p)
    try:
        git(["worktree", "remove", "--force", str(destino)], clon)
    except ErrorGit:
        shutil.rmtree(destino, ignore_errors=True)
        try:
            git(["worktree", "prune"], clon)
        except ErrorGit:
            pass


def archivos_cambiados(worktree: Path, p: Proyecto) -> list[str]:
    """Archivos que difieren de la rama base (commits + sin commitear): alimenta el timeline y el planificador de conflictos."""
    base = git(["merge-base", "HEAD", f"origin/{p.rama_base}"], worktree)
    sal = git(["diff", "--name-only", base], worktree)
    nuevos = git(["ls-files", "--others", "--exclude-standard"], worktree)
    return sorted({x for x in (sal + "\n" + nuevos).splitlines() if x})


def confirmar(worktree: Path, mensaje: str, trailer: str = "") -> bool:
    """Commit de lo que el agente dejo sin confirmar. `trailer` (C7: `Requested-by: ...`) va como parrafo final; el autor
    sigue siendo el agente, no se suplanta a nadie. Devuelve si hizo commit."""
    if not git(["status", "--porcelain"], worktree):
        return False
    git(["add", "-A"], worktree)
    extra = ["-m", trailer.replace("\n", " ")[:300]] if trailer else []
    git(["-c", "user.name=Claude (agente de Teo)", "-c", "user.email=noreply@anthropic.com", "commit", "-m", mensaje[:200], *extra], worktree)
    return True


def empujar(worktree: Path, rama: str, token: str = "") -> None:
    """Solo ramas claude/*: nunca la rama base."""
    if not RAMA.fullmatch(rama):
        raise ErrorGit("Only claude/* branches can be pushed.")
    git(["push", "--force-with-lease", "-u", "origin", rama], worktree, token)


_ID_GIT = ["-c", "user.name=Claude (agente de Teo)", "-c", "user.email=noreply@anthropic.com"]


def fusionar(worktree: Path, rama: str, mensaje: str) -> bool:
    """Merge --no-ff de `rama` en el worktree. False si quedo en conflicto (el merge sigue abierto: resolver o abortar)."""
    try:
        git([*_ID_GIT, "merge", "--no-ff", "-m", mensaje[:200], rama], worktree)
        return True
    except ErrorGit:
        if not conflictos(worktree):
            raise
        return False


def alinear_con_remoto(worktree: Path, rama: str, token: str = "") -> None:
    """Trae `origin/<rama>` y, si lo local no tiene nada que el remoto no tenga (un worktree reutilizado de una entrega anterior), lo deja igual: asi se
    trabaja sobre lo ultimo que hay en el PR. Si hay commits locales sin empujar se conservan."""
    git(["fetch", "origin", rama], worktree, token)
    try:
        git(["merge-base", "--is-ancestor", "HEAD", f"origin/{rama}"], worktree)
    except ErrorGit:
        return
    if git(["status", "--porcelain"], worktree):
        return
    git(["reset", "--hard", f"origin/{rama}"], worktree)


def conflictos(worktree: Path) -> list[str]:
    return [x for x in git(["diff", "--name-only", "--diff-filter=U"], worktree).splitlines() if x]


def cerrar_fusion(worktree: Path, mensaje: str) -> None:
    git(["add", "-A"], worktree)
    git([*_ID_GIT, "commit", "-m", mensaje[:200]], worktree)


def abortar_fusion(worktree: Path) -> None:
    try:
        git(["merge", "--abort"], worktree)
    except ErrorGit:
        pass


@_en_turno
def worktree_lectura(repos_dir: Path, p: Proyecto, destino: Path, ref: str = "") -> Path:
    """Worktree desprendido (sin rama) en `origin/<rama_base>` (o en `ref`), para explorar sin riesgo de escribir en el clon."""
    clon = dir_proyecto(repos_dir, p)
    destino.parent.mkdir(parents=True, exist_ok=True)
    if destino.exists():
        quitar_worktree(repos_dir, p, destino)
    git(["worktree", "add", "--detach", str(destino), ref or f"origin/{p.rama_base}"], clon)
    return destino


def texto_en(clon: Path, ref: str, archivo: str) -> str:
    """El contenido de un archivo en un commit, tal cual (sin recortar lineas). Vacio si no existe."""
    try:
        r = subprocess.run(["git", "show", f"{ref}:{archivo}"], cwd=clon, env=_entorno(), capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""


def cambios_entre(clon: Path, desde: str, hasta: str) -> dict[str, list[tuple[int, int]]]:
    """{archivo: [(primera, ultima) linea nueva de cada trozo]} entre dos commits. Un archivo borrado (o binario) sale con la lista vacia."""
    out: dict[str, list[tuple[int, int]]] = {}
    for l in git(["-c", "core.quotepath=off", "diff", "--no-renames", "--name-only", desde, hasta], clon).splitlines():
        out[l] = []
    actual = None
    for l in git(["-c", "core.quotepath=off", "diff", "-U0", "--no-renames", "--no-color", "--no-ext-diff", desde, hasta], clon).splitlines():
        if l.startswith("+++ "):
            actual = l[6:].rstrip("\t") if l.startswith("+++ b/") else None          # `+++ /dev/null`: borrado
        elif actual in out and (m := _TROZO.match(l)):
            ini, n = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
            out[actual].append((ini, ini + max(n, 1) - 1 + (n == 0)))         # solo se quitaron lineas: vale el hueco
    return out
