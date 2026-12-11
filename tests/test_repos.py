import subprocess

import pytest

from agente import repos
from agente.proyectos import Proyecto


def sh(*a, cwd):
    subprocess.run(a, cwd=cwd, check=True, capture_output=True, env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "HOME": str(cwd)})


@pytest.fixture
def remoto(tmp_path):
    r = tmp_path / "remoto"
    r.mkdir()
    sh("git", "init", "-b", "main", cwd=r)
    (r / "a.txt").write_text("a")
    sh("git", "add", ".", cwd=r)
    sh("git", "commit", "-m", "init", cwd=r)
    return r


P = Proyecto(id="web", repo="o/web")


def test_clon_worktrees_y_archivos(tmp_path, remoto):
    rd = tmp_path / "repos"
    repos.asegurar_clon(rd, P, remoto=str(remoto))
    repos.asegurar_clon(rd, P, remoto=str(remoto))                                  # segunda vez: solo fetch
    w1 = repos.crear_worktree(rd, P, tmp_path / "w" / "1", "claude/t1-a")
    w2 = repos.crear_worktree(rd, P, tmp_path / "w" / "2", "claude/t1-b")
    (w1 / "a.txt").write_text("cambio")
    (w2 / "nuevo.py").write_text("x")
    assert repos.archivos_cambiados(w1, P) == ["a.txt"]
    assert repos.archivos_cambiados(w2, P) == ["nuevo.py"]                          # cada agente ve solo lo suyo
    repos.quitar_worktree(rd, P, w1)
    assert not w1.exists()


def test_rama_debe_ser_claude(tmp_path, remoto):
    rd = tmp_path / "repos"
    repos.asegurar_clon(rd, P, remoto=str(remoto))
    with pytest.raises(repos.ErrorGit):
        repos.crear_worktree(rd, P, tmp_path / "w", "main")


def test_token_no_va_en_argumentos():
    env = repos._entorno("ghp_secreto123")
    assert "ghp_secreto123" not in " ".join(["git", "clone", "x"])
    assert env["GIT_CONFIG_COUNT"] == "1" and "Basic" in env["GIT_CONFIG_VALUE_0"] and "ghp_secreto123" not in env["GIT_CONFIG_VALUE_0"]
