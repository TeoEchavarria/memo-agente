"""B · Reporte de bugs desde la interfaz: parecido con los issues abiertos, evidencia y creacion del issue (o un voto).

Todo lo que no es red es puro y se prueba solo:
- `vector` / `similitud`: un «embedding» barato y gratuito: bolsa de palabras + bigramas + n-gramas de caracteres, con
  hashing a 4096 dimensiones y pesos IDF sobre los issues abiertos. Es lexico (no entiende sinonimos), pero no baja ningun
  modelo y cuesta microsegundos. Se refuerza con dos senales mas fuertes: la pantalla y las peticiones que fallaron.
- `parecidos`: los issues abiertos mas cercanos al reporte, con la razon de cada uno.
La red (GitHub) recibe un `httpx.Client` para poder probarla con un transporte falso.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import unicodedata
import uuid
from collections import Counter
from datetime import datetime, timezone

import httpx

API = "https://api.github.com"
REPO_POR_DEFECTO = "TeoEchavarria/memo-agente"
ETIQUETA = "bug-report"
RAMA_EVIDENCIA = "bug-evidence"          # las capturas se guardan aqui: GitHub no tiene API para subir imagenes a un issue
MAX_IMAGEN = 2_000_000                   # bytes ya decodificados
MAX_PETICIONES = 100
MAX_TEXTO = 4000
MAX_ERRORES = 20
CERCA = 0.6
DIM = 1 << 12
UMBRAL = 0.30                            # por debajo, no se ofrece como parecido
MAX_PARECIDOS = 5
FIRMA = "memo-bug"                       # comentario HTML con la pantalla y las peticiones que fallaron: sirve para comparar despues

_STOP = frozenset("""the and for with that this from have has had was were are not but you your when then than into its can cant
doesnt dont does did out all any one get got see saw show shows should would could there here what which while after before
una uno unos unas que los las del por con para como pero esta este esto estos estas ese esa mas muy sin sobre entre cuando
donde hay fue son ser esta estan tiene tienen puede pueden solo tambien aqui alli todo toda todos todas""".split())
_ID = re.compile(r"\d+|[0-9a-f]{8,}|[0-9a-f]{8}-[0-9a-f-]{27}", re.I)
_DATA_URL = re.compile(r"data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=\s]+)\Z")
_FIRMA_RX = re.compile(r"<!-- " + FIRMA + r" (\{.*?\}) -->", re.S)
_MAGIA = {"png": b"\x89PNG\r\n\x1a\n", "jpeg": b"\xff\xd8\xff", "webp": b"RIFF"}


class ErrorBugs(Exception):
    """Algo que el usuario puede entender (se muestra tal cual en la interfaz)."""


# ------------------------------------------------------------------ parecido (puro)
def _sin_acentos(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


def tokens(texto: str) -> list[str]:
    out = []
    for t in re.findall(r"[a-z0-9]{3,}", _sin_acentos(texto)):
        if t in _STOP or t.isdigit():
            continue
        out.append(t[:-1] if len(t) > 4 and t.endswith("s") else t)       # plural muy basico (es/en)
    return out


def _h(rasgo: str) -> int:
    return int.from_bytes(hashlib.blake2b(rasgo.encode(), digest_size=4).digest(), "big") % DIM


def vector(texto: str) -> dict[int, float]:
    """Vector disperso (sin normalizar): palabras, pares de palabras y 4-gramas de caracteres (toleran erratas)."""
    ts = tokens(texto)
    v: Counter = Counter()
    for t in ts:
        v[_h("w:" + t)] += 1.0
        if len(t) >= 5:
            for i in range(len(t) - 3):
                v[_h("c:" + t[i:i + 4])] += 0.25
    for a, b in zip(ts, ts[1:]):
        v[_h(f"b:{a} {b}")] += 0.7
    return {k: 1 + math.log(x) for k, x in v.items()}


def _idf(vectores: list[dict[int, float]]) -> dict[int, float]:
    n = len(vectores)
    df: Counter = Counter()
    for v in vectores:
        df.update(v.keys())
    return {k: math.log((1 + n) / (1 + c)) + 1 for k, c in df.items()}


def _ponderar(v: dict[int, float], idf: dict[int, float]) -> dict[int, float]:
    w = {k: x * idf.get(k, 1.0) for k, x in v.items()}
    norma = math.sqrt(sum(x * x for x in w.values())) or 1.0
    return {k: x / norma for k, x in w.items()}


def similitud(a: str, b: str) -> float:
    """Coseno entre dos textos (0 a 1). Sin corpus, sin IDF: para pruebas y usos sueltos."""
    va, vb = _ponderar(vector(a), {}), _ponderar(vector(b), {})
    return sum(x * vb.get(k, 0.0) for k, x in va.items())


def ruta_normal(ruta: str) -> str:
    """`/projects/12/requests?x=1` -> `/projects/:id/requests`: sin query y con los identificadores variables fuera."""
    ruta = re.sub(r"^https?://[^/]+", "", str(ruta)).split("?")[0].split("#")[0]
    return "/".join(":id" if _ID.fullmatch(s) else s for s in ruta.split("/"))[:160]


def firma_peticion(p: dict) -> str:
    return f"{str(p.get('method', 'GET')).upper()} {ruta_normal(p.get('path', ''))} {p.get('status', 0)}"


def falla(p: dict) -> bool:
    s = p.get("status")
    return not isinstance(s, int) or s == 0 or s >= 400


def pantalla(pagina: str) -> str:
    """`#/projects/fime?scope=x` -> `projects`: la primera seccion de la interfaz."""
    return (re.sub(r"^#?/?", "", str(pagina)).split("?")[0].split("/") or [""])[0].lower()[:40]


def limpiar_peticiones(crudas) -> list[dict]:
    """Lo unico que sale hacia GitHub: metodo, ruta sin query, estado y duracion. Nunca cabeceras ni cuerpos."""
    out = []
    for p in (crudas if isinstance(crudas, list) else [])[:MAX_PETICIONES]:
        if not isinstance(p, dict):
            continue
        metodo = str(p.get("method", "GET")).upper()
        estado = p.get("status")
        ms = p.get("ms")
        out.append({"method": metodo if re.fullmatch(r"[A-Z]{3,7}", metodo) else "GET",
                    "path": re.sub(r"[^\x20-\x7e]", "", ruta_normal_visible(p.get("path", "")))[:160],
                    "status": estado if isinstance(estado, int) and 0 <= estado < 1000 else 0,
                    "ms": int(ms) if isinstance(ms, (int, float)) and 0 <= ms < 3_600_000 else None})
    return out


def ruta_normal_visible(ruta: str) -> str:
    """Igual que `ruta_normal` pero conserva los identificadores (el humano los quiere ver); solo quita host y query."""
    return re.sub(r"^https?://[^/]+", "", str(ruta)).split("?")[0].split("#")[0]


def _texto_issue(i: dict) -> str:
    cuerpo = _FIRMA_RX.sub("", i.get("body") or "")
    cuerpo = re.sub(r"!\[[^\]]*\]\([^)]*\)|<[^>]+>|https?://\S+", " ", cuerpo)
    t = i.get("title") or ""
    return f"{t} {t} {cuerpo[:2000]}"


def firma_de(issue: dict) -> dict:
    m = _FIRMA_RX.search(issue.get("body") or "")
    try:
        d = json.loads(m.group(1)) if m else {}
    except ValueError:
        d = {}
    return {"page": str(d.get("page", ""))[:40], "fails": [str(x)[:200] for x in d.get("fails", [])[:MAX_PETICIONES]] if isinstance(d.get("fails"), list) else []}


def parecidos(reporte: dict, issues: list[dict]) -> list[dict]:
    """Issues abiertos ordenados por parecido con el reporte (`title`, `found`, `expected`, `page`, `requests`).

    Puntaje = 0.6 texto (coseno con IDF) + 0.3 peticiones fallidas en comun + 0.1 misma pantalla. Una peticion fallida
    identica en la misma pantalla basta por si sola para proponerlo aunque el texto sea distinto."""
    cand = [i for i in issues if "pull_request" not in i]
    if not cand:
        return []
    textos = [vector(_texto_issue(i)) for i in cand]
    idf = _idf(textos)
    mio = _ponderar(vector(" ".join([reporte.get("title", ""), reporte.get("found", ""), reporte.get("expected", "")])), idf)
    pag = pantalla(reporte.get("page", ""))
    fallos = {firma_peticion(p) for p in reporte.get("requests", []) if falla(p)}
    out = []
    for i, v in zip(cand, textos):
        w = _ponderar(v, idf)
        texto = sum(x * w.get(k, 0.0) for k, x in mio.items())
        f = firma_de(i)
        suyos = set(f["fails"])
        comun = fallos & suyos
        req = len(comun) / len(fallos | suyos) if fallos and suyos else 0.0
        misma = bool(pag) and pag == f["page"]
        score = 0.6 * texto + 0.3 * req + 0.1 * (1.0 if misma else 0.0)
        if comun and misma:
            score = max(score, 0.5 + 0.5 * req)
        if score < UMBRAL:
            continue
        razones = []
        if texto >= 0.2:
            razones.append(f"similar wording ({round(texto * 100)}%)")
        if comun:
            razones.append("same failing request: " + sorted(comun)[0])
        if misma:
            razones.append("same screen")
        out.append({"number": i["number"], "title": i.get("title", ""), "url": i.get("html_url", ""), "score": round(min(score, 1.0), 2),
                    "close": score >= CERCA or texto >= CERCA,              # probablemente el mismo: el texto solo pesa 0.6 del puntaje
                    "reasons": razones, "votes": int((i.get("reactions") or {}).get("+1", 0)), "comments": int(i.get("comments", 0))})
    out.sort(key=lambda x: (-x["score"], -x["votes"]))
    return out[:MAX_PARECIDOS]


# ------------------------------------------------------------------ texto del issue (puro)
_CORREO = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_LARGO = re.compile(r"(?i)\b(?:bearer|token|key|secret|password)\b[\s:=\"']+\S{6,}|\b[A-Za-z0-9_-]{32,}\b")


def _sin_secretos(t: str) -> str:
    from .validacion import SECRETOS
    for rx, _ in SECRETOS:
        t = rx.sub("[hidden]", t)
    return t


def limpiar_errores(crudos) -> list[dict]:
    """Errores de la pagina que pueden salir hacia GitHub: mensaje sin correos, tokens ni direcciones, y `archivo:linea`."""
    out = []
    for e in (crudos if isinstance(crudos, list) else [])[-MAX_ERRORES:]:
        if not isinstance(e, dict) or not str(e.get("message") or "").strip():
            continue
        m = " ".join(str(e["message"]).split())[:300]
        m = re.sub(r"https?://\S+", "[url]", m)
        m = _LARGO.sub("[hidden]", _CORREO.sub("[email]", _sin_secretos(m)))
        at = str(e.get("at") or "")
        veces = e.get("times")
        out.append({"message": m.replace("`", "'"), "at": at if re.fullmatch(r"[\w.-]{1,60}:\d{1,6}", at) else "",
                    "times": veces if isinstance(veces, int) and 1 <= veces < 100_000 else 1})
    return out


def _sin_menciones(t: str) -> str:
    """Un `@usuario` en el texto avisaria a esa persona: se rompe con un espacio de ancho cero."""
    return re.sub(r"@(?=\w)", "@\u200b", t)


def _recortar(t, n=MAX_TEXTO) -> str:
    return _sin_menciones(_sin_secretos(str(t or "").replace("\r", "").strip()))[:n]


def titulo_de(reporte: dict) -> str:
    t = _recortar(reporte.get("title"), 120).splitlines()
    t = t[0].strip() if t else ""
    if not t:
        primera = _recortar(reporte.get("found"), 200).splitlines()
        t = primera[0].strip() if primera else ""
    if not t:
        raise ErrorBugs("Tell us what you found.")
    return t[:100]


def tabla_peticiones(peticiones: list[dict]) -> str:
    if not peticiones:
        return "_None attached._"
    filas = ["| Method | Path | Status | ms |", "|---|---|---|---|"]
    filas += [f"| {p['method']} | `{p['path'].replace('`', '')}` | {p['status'] or 'failed'} | {p['ms'] if p['ms'] is not None else ''} |" for p in peticiones]
    return "\n".join(filas)


def _lista_errores(errores: list[dict]) -> str:
    return "\n".join(f"- `{e['message']}`" + (f" ({e['at']})" if e["at"] else "") + (f" ×{e['times']}" if e["times"] > 1 else "") for e in errores)


def cuerpo_issue(reporte: dict, peticiones: list[dict], urls: dict[str, str], entorno: dict) -> str:
    p = [f"## What I found\n{_recortar(reporte.get('found'))}"]
    if str(reporte.get("expected") or "").strip():
        p.append(f"## What I expected\n{_recortar(reporte.get('expected'))}")
    if urls.get("shot"):
        p.append(f"## Screenshot\n![screenshot]({urls['shot']})")
    if urls.get("path"):
        p.append(f"## How I got here\n![how I got here]({urls['path']})")
    p.append(f"## Where\nScreen `{str(reporte.get('page', ''))[:80].replace('`', '')}` · {_recortar(entorno.get('browser'), 120).replace('`', '')}"
             f" · viewport {_recortar(entorno.get('viewport'), 20)}" + (f" · version `{entorno['version']}`" if entorno.get("version") else ""))
    errores = limpiar_errores(reporte.get("errors"))
    if errores:
        p.append(f"## Errors on the page\n{_lista_errores(errores)}")
    p.append(f"<details><summary>Requests ({len(peticiones)})</summary>\n\n{tabla_peticiones(peticiones)}\n\n</details>")
    p.append("_Reported from the memo-agente workspace._")
    meta = {"page": pantalla(reporte.get("page", "")), "fails": sorted({firma_peticion(x) for x in peticiones if falla(x)})}
    p.append(f"<!-- {FIRMA} {json.dumps(meta, ensure_ascii=True)} -->")
    return "\n\n".join(p)


def cuerpo_comentario(reporte: dict, peticiones: list[dict], urls: dict[str, str]) -> str:
    p = ["**This also happened to me.**", f"What I found: {_recortar(reporte.get('found'), 1500)}"]
    if reporte.get("expected"):
        p.append(f"What I expected: {_recortar(reporte.get('expected'), 1500)}")
    if urls.get("shot"):
        p.append(f"![screenshot]({urls['shot']})")
    if urls.get("path"):
        p.append(f"How I got here:\n\n![how I got here]({urls['path']})")
    p.append(f"Screen `{str(reporte.get('page', ''))[:80].replace('`', '')}`")
    errores = limpiar_errores(reporte.get("errors"))
    if errores:
        p.append(f"Errors on the page:\n{_lista_errores(errores)}")
    if peticiones:
        p.append(f"<details><summary>Requests ({len(peticiones)})</summary>\n\n{tabla_peticiones(peticiones)}\n\n</details>")
    return "\n\n".join(p)


def decodificar_imagen(data_url) -> tuple[str, bytes]:
    """(extension, bytes) de un `data:image/...;base64,...`. Comprueba tipo, firma del archivo y tamano."""
    m = _DATA_URL.match(str(data_url or ""))
    if not m:
        raise ErrorBugs("Screenshots must be PNG, JPEG or WebP images.")
    try:
        datos = base64.b64decode(re.sub(r"\s", "", m.group(2)), validate=True)
    except ValueError:
        raise ErrorBugs("A screenshot is not valid image data.") from None
    ext = m.group(1)
    if not datos.startswith(_MAGIA[ext]):
        raise ErrorBugs("A screenshot does not look like a " + ext.upper() + " image.")
    if len(datos) > MAX_IMAGEN:
        raise ErrorBugs("A screenshot is larger than 2 MB.")
    return ext, datos


# ------------------------------------------------------------------ GitHub (red)
def _h_api(tk: str) -> dict:
    return {"Authorization": f"Bearer {tk}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


def _revisar(r: httpx.Response, que: str) -> httpx.Response:
    if r.status_code in (401, 403):
        raise ErrorBugs(f"GitHub did not let the saved token {que}. It needs Issues: read and write on that repository.")
    if r.status_code == 404:
        raise ErrorBugs(f"GitHub can't find that repository ({que}). Check BUGS_REPO and the token's access.")
    if r.status_code == 410:
        raise ErrorBugs("Issues are disabled in that repository.")
    r.raise_for_status()
    return r


def repo_valido(repo: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_.-]{1,60}/[A-Za-z0-9_.-]{1,100}", repo or ""))


def abiertos(repo: str, tk: str, c: httpx.Client | None = None) -> list[dict]:
    """Hasta 200 issues abiertos (sin PRs) para comparar."""
    c = c or httpx.Client(timeout=20)
    out: list[dict] = []
    for pagina in (1, 2):
        r = _revisar(c.get(f"{API}/repos/{repo}/issues", headers=_h_api(tk), params={"state": "open", "per_page": 100, "page": pagina}), "list issues")
        lote = r.json()
        out += [i for i in lote if "pull_request" not in i]
        if len(lote) < 100:
            break
    return out


def _asegurar_rama(repo: str, tk: str, c: httpx.Client) -> None:
    h = _h_api(tk)
    if c.get(f"{API}/repos/{repo}/git/ref/heads/{RAMA_EVIDENCIA}", headers=h).status_code == 200:
        return
    base = _revisar(c.get(f"{API}/repos/{repo}", headers=h), "read the repository").json().get("default_branch") or "main"
    sha = _revisar(c.get(f"{API}/repos/{repo}/git/ref/heads/{base}", headers=h), "read the default branch").json()["object"]["sha"]
    r = c.post(f"{API}/repos/{repo}/git/refs", headers=h, json={"ref": f"refs/heads/{RAMA_EVIDENCIA}", "sha": sha})
    if r.status_code != 422:                      # 422: otra captura la creo justo antes
        _revisar(r, "create the evidence branch")


def subir_imagen(repo: str, tk: str, data_url: str, carpeta: str, nombre: str, c: httpx.Client) -> str:
    ext, datos = decodificar_imagen(data_url)
    ruta = f"reports/{carpeta}/{nombre}.{'jpg' if ext == 'jpeg' else ext}"
    _asegurar_rama(repo, tk, c)
    _revisar(c.put(f"{API}/repos/{repo}/contents/{ruta}", headers=_h_api(tk), json={
        "message": f"bug report evidence {carpeta}", "content": base64.b64encode(datos).decode(), "branch": RAMA_EVIDENCIA}), "store the screenshot")
    return f"https://github.com/{repo}/blob/{RAMA_EVIDENCIA}/{ruta}?raw=true"


def _evidencia(repo: str, tk: str, reporte: dict, c: httpx.Client) -> dict[str, str]:
    carpeta = f"{datetime.now(timezone.utc):%Y%m%d}-{uuid.uuid4().hex[:8]}"
    urls = {}
    for clave, campo in (("shot", "screenshot"), ("path", "path_screenshot")):
        if reporte.get(campo):
            urls[clave] = subir_imagen(repo, tk, reporte[campo], carpeta, clave, c)
    return urls


def validar(reporte: dict) -> None:
    """Falla (ErrorBugs) antes de tocar la red: basta una frase de que paso; las imagenes, si vienen, validas."""
    if not str(reporte.get("found", "")).strip():
        raise ErrorBugs("Tell us what you found.")
    for campo in ("screenshot", "path_screenshot"):
        if reporte.get(campo):
            decodificar_imagen(reporte[campo])


def crear(repo: str, tk: str, reporte: dict, entorno: dict, c: httpx.Client | None = None, proyecto: str = "") -> dict:
    """`proyecto`: el que tiene este repo; el titulo lleva `[proyecto] #s` para que el agente sepa donde trabajarlo cuando lo pases a Ready."""
    validar(reporte)
    titulo = (f"[{proyecto}] #s " if proyecto else "") + titulo_de(reporte)
    c = c or httpx.Client(timeout=30)
    peticiones = limpiar_peticiones(reporte.get("requests"))
    urls = _evidencia(repo, tk, reporte, c)
    r = _revisar(c.post(f"{API}/repos/{repo}/issues", headers=_h_api(tk), json={
        "title": titulo, "body": cuerpo_issue(reporte, peticiones, urls, entorno), "labels": [ETIQUETA]}), "create the issue")
    d = r.json()
    return {"mode": "new", "number": d["number"], "url": d["html_url"], "title": titulo}


def sumarse(repo: str, tk: str, numero: int, reporte: dict, c: httpx.Client | None = None) -> dict:
    """«A mi tambien me paso»: un comentario con mi caso y un 👍 al issue para que suba en la lista de votos."""
    validar(reporte)
    c = c or httpx.Client(timeout=30)
    h = _h_api(tk)
    issue = _revisar(c.get(f"{API}/repos/{repo}/issues/{numero}", headers=h), "read the issue").json()
    if "pull_request" in issue or issue.get("state") != "open":
        raise ErrorBugs("That issue is closed. Create a new report instead.")
    peticiones = limpiar_peticiones(reporte.get("requests"))
    urls = _evidencia(repo, tk, reporte, c)
    _revisar(c.post(f"{API}/repos/{repo}/issues/{numero}/comments", headers=h, json={"body": cuerpo_comentario(reporte, peticiones, urls)}), "comment")
    _revisar(c.post(f"{API}/repos/{repo}/issues/{numero}/reactions", headers=h, json={"content": "+1"}), "add a reaction")
    votos = int(((_revisar(c.get(f"{API}/repos/{repo}/issues/{numero}", headers=h), "read the issue").json()).get("reactions") or {}).get("+1", 0))
    return {"mode": "join", "number": numero, "url": issue["html_url"], "title": issue.get("title", ""), "votes": votos}
