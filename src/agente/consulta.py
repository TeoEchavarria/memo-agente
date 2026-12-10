"""Motor de consultas SQL de solo lectura para la pestana Sample Data del Catalog.

Es un subconjunto de SQLite (no de Spark SQL). Por cada consulta se crea una base EN MEMORIA, se cargan SOLO las
tablas que la consulta menciona y se ejecuta con un autorizador que permite unicamente SELECT. Nada persiste."""
from __future__ import annotations

import json
import re
import sqlite3
import time
from typing import Callable

MAX_FILAS_CARGA = 5000
MAX_FILAS = 1000
MAX_SEGUNDOS = 5.0
FUNCIONES_PROHIBIDAS = {"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"}


class ConsultaError(ValueError):
    """Mensaje legible para la interfaz."""


def _nombre_interno(t: str) -> str:
    return t.replace(".", "__")


def normalizar(sql: str, tablas: list[str]) -> str:
    """Valida que sea UNA sentencia de lectura y traduce `catalogo.esquema.tabla` (o `esquema.tabla` si no es ambiguo) a la tabla interna."""
    s = sql.strip().rstrip(";").strip()
    if not s:
        raise ConsultaError("Write a query first.")
    if len(s) > 20000:
        raise ConsultaError("The query is too long.")
    if ";" in s and not sqlite3.complete_statement(s + ";") or re.search(r";\s*\S", s):
        raise ConsultaError("Run one statement at a time.")
    if not re.match(r"(?is)^(select|with)\b", s):
        raise ConsultaError("Only SELECT queries are allowed here.")
    for t in tablas:                                                       # tres partes: catalogo.esquema.tabla
        s = re.sub(rf"(?<![\w.]){re.escape(t)}(?![\w.])", _nombre_interno(t), s)
    cortos: dict[str, list[str]] = {}
    for t in tablas:
        cortos.setdefault(t.split(".", 1)[1], []).append(t)                # dos partes: esquema.tabla, solo si es unico
    for corto, lista in cortos.items():
        if len(lista) == 1:
            s = re.sub(rf"(?<![\w.]){re.escape(corto)}(?![\w.])", _nombre_interno(lista[0]), s)
    return s


def tablas_usadas(sql_norm: str, tablas: list[str]) -> list[str]:
    return [t for t in tablas if re.search(rf"\b{_nombre_interno(t)}\b", sql_norm)]


def _tipo(valores: list) -> str:
    vs = [v for v in valores if v is not None]
    if vs and all(isinstance(v, bool) or isinstance(v, int) for v in vs):
        return "INTEGER"
    if vs and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vs):
        return "REAL"
    return "TEXT"


def _celda(v):
    if v is None or isinstance(v, (int, float, str)):
        return int(v) if isinstance(v, bool) else v
    return json.dumps(v, ensure_ascii=False)


def cargar(con: sqlite3.Connection, nombre: str, filas: list[dict]) -> None:
    cols_previas = list(getattr(filas, "columnas", []) or [])
    filas = [f for f in filas[:MAX_FILAS_CARGA] if isinstance(f, dict)]
    cols: list[str] = cols_previas
    for f in filas:
        for k in f:
            if str(k) not in cols:
                cols.append(str(k))
    if not cols:
        cols = ["_empty"]
    defs = ", ".join(f'"{c.replace(chr(34), "")}" {_tipo([f.get(c) for f in filas])}' for c in cols)
    con.execute(f'CREATE TABLE "{nombre}" ({defs})')
    if filas:
        con.executemany(f'INSERT INTO "{nombre}" VALUES ({",".join("?" * len(cols))})',
                        [[_celda(f.get(c)) for c in cols] for f in filas])


def consultar(sql: str, fuentes: dict[str, Callable[[], list[dict]]]) -> dict:
    """{columns, rows, truncated, ms, tables}. Lanza ConsultaError con un mensaje para mostrar tal cual."""
    t0 = time.monotonic()
    nombres = sorted(fuentes)
    norm = normalizar(sql, nombres)
    usadas = tablas_usadas(norm, nombres)
    if not usadas:
        raise ConsultaError("Query a table by its full name, for example: " + (nombres[0] if nombres else "catalog.schema.table") + "."
                            + ("" if nombres else " Create a table first (Catalog → schema → Create → Table)."))
    con = sqlite3.connect(":memory:")
    try:
        for t in usadas:
            try:
                cargar(con, _nombre_interno(t), fuentes[t]())
            except KeyError:
                raise ConsultaError(f"Table {t} is not available.") from None
            except ConsultaError:
                raise
            except Exception as e:  # noqa: BLE001
                raise ConsultaError(f"Could not read {t}: {e}") from None
        con.execute("PRAGMA query_only = ON")
        permitido = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_RECURSIVE}

        def autorizar(accion, a, b, c, d):
            if accion == sqlite3.SQLITE_FUNCTION:
                return sqlite3.SQLITE_DENY if (b or "").lower() in FUNCIONES_PROHIBIDAS else sqlite3.SQLITE_OK
            return sqlite3.SQLITE_OK if accion in permitido else sqlite3.SQLITE_DENY
        con.set_authorizer(autorizar)
        limite = time.monotonic() + MAX_SEGUNDOS
        con.set_progress_handler(lambda: 1 if time.monotonic() > limite else 0, 20000)
        try:
            cur = con.execute(norm)
            filas = cur.fetchmany(MAX_FILAS + 1)
        except sqlite3.OperationalError as e:
            msg = str(e)
            if "interrupted" in msg:
                raise ConsultaError(f"The query took longer than {int(MAX_SEGUNDOS)} seconds.") from None
            raise ConsultaError(msg.replace("__", ".")) from None
        except sqlite3.DatabaseError as e:
            raise ConsultaError(str(e)) from None
        cols = [d[0] for d in (cur.description or [])]
        return {"columns": cols, "rows": [list(r) for r in filas[:MAX_FILAS]], "truncated": len(filas) > MAX_FILAS,
                "ms": int((time.monotonic() - t0) * 1000), "tables": usadas}
    finally:
        con.close()
