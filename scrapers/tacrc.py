"""TACRC (Tribunal Administrativo Central de Recursos Contractuales, Ministerio de Hacienda).

El buscador oficial exige un token de Cloudflare Turnstile validado en el servidor y no hay listados ni
sitemap de las resoluciones, así que no se puede indexar desde la propia web del tribunal. Lo que sí es
público es el nombre de cada PDF, que lleva el nº de recurso, el nº de resolución y la fecha:

    https://www.hacienda.gob.es/TACRC/Resoluciones/Año 2024/Recurso 0353-2024 (Res 992) 31-07-2024.pdf
    .../Año 2018/Recurso 0456-2018 CLM 31-2018 (Res 556) 08-06-2018.pdf      (comunidad conveniada)
    .../Año 2011/Recurso 0164 y 0173-2011 (Res 204) 07-09-11.pdf             (recursos acumulados, año de 2 cifras)
    .../tacrc/documentos/resoluciones de pleno 2022/resolución recurso 1028-2022 (res 1156) 06-10-2022.pdf

Este módulo reconstruye un índice PARCIAL a partir de las URL de PDF que conservan los archivos públicos de
la web: el índice CDX de la Wayback Machine (consulta en vivo, un GET por dominio) y una lista fija obtenida
de Common Crawl (`tacrc_urls_commoncrawl.txt`, junto a este fichero). Desde el 19/12/2026 suma además las
resoluciones nuevas que anuncian los avisos de novedades de hacienda.gob.es (`tacrc_avisos.tsv`, que mantiene
`tacrc_avisos.py` leyendo el buzón suscrito). Los nombres dan nº de resolución, nº de recurso, fecha y enlace al PDF. El
resumen, el sentido, el órgano, el acto y el tipo de contrato los saca de cada PDF `tacrc_resumenes.py`. Cobertura observada el 11/10/2026: unas 2.700 de las ~20.000 resoluciones.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import quote, unquote

from scrapers import tacrc_avisos, tacrc_resumenes
from scrapers.base import Registro, Sesion

log = logging.getLogger("scrapers.tacrc")

TRIBUNAL = {
    "id": "tacrc",
    "siglas": "TACRC",
    "nombre": "Tribunal Administrativo Central de Recursos Contractuales",
    "ambito": "Estado y comunidades conveniadas (Castilla-La Mancha, Comunitat Valenciana, Murcia, Illes Balears, Asturias, Extremadura, Cantabria, La Rioja, Ceuta y Melilla)",
    "buscador": "https://www.hacienda.gob.es/es-ES/Areas%20Tematicas/Contratacion/TACRC/Paginas/BuscadordeResoluciones.aspx",
    "idioma": "es",
    "desde": 2011,
    "documento": "Resolución",
    "parcial": "El buscador oficial del TACRC exige una comprobación anti-robots que impide indexarlo. Este índice solo contiene las resoluciones cuyos PDF conservan los archivos públicos de la web (Wayback Machine y Common Crawl) y las que anuncia desde octubre de 2026 el servicio de avisos de novedades de hacienda.gob.es. Para el resto, use el buscador oficial o el localizador de PDF.",
}

CDX = "http://web.archive.org/cdx/search/cdx"
DOMINIOS = ["hacienda.gob.es", "minhafp.gob.es", "minhap.gob.es"]
LISTA_CC = Path(__file__).with_name("tacrc_urls_commoncrawl.txt")
DIAS_SIN_AVISOS = 21      # más días sin avisos nuevos en el año en curso: ¿sigue activa la suscripción?
HOST = "https://www.hacienda.gob.es"

# «Recurso 0353-2024 (Res 992) 31-07-2024», «Recurso 0164 y 0173-2011 (Res 204) 07-09-11», «Recurso 0456-2018 CLM 31-2018 (Res 556) …»,
# «Recursos 1183 y 1321-2026 (Res 1822) …», «Recurso 0864 VAL 150-2026 (Res 1521) …» (sin año tras el recurso),
# «Recurso 0849-2026 VAL 146 (Res 1519) …» (sin año tras el nº de la comunidad), «(Res. 1840)», «Recurso 1043-14 …» (año
# con dos cifras), «Recursos 0119-0120 y 0123-2013 …» y «Recursos 0574 a 0577-2015 …» (listas y rangos), «AST-40», «ext- 41».
_NUM = r"\d+\b(?!\s*m[aá]s)"                                        # «y 19 más» no es un nº de recurso
_SEP = r"(?:\s*(?:,|y\b|\ba\b)\s*|\s*-(?!(?:19|20)\d{2}\b)(?=[01]\d{3}\b))"  # «, », « y », «1y», « a » o «-0120» (no un año)
_LISTA = rf"{_NUM}(?:{_SEP}{_NUM})*"
_ANIO = r"(?:(?:19|20)\d{2}|\d{2})\b(?![.\d])"   # «20.18» no es un año
RE_NOMBRE = re.compile(
    rf"recursos?\s+(?P<recs>{_LISTA})(?:-\s*(?P<anio_rec>{_ANIO}))?"
    rf"(?:\s+(?P<ccaa>[A-Z]{{2,4}})[\s-]+(?!(?:19|20)\d{2}\b)(?P<rec_ccaa>{_LISTA})(?:-\s*(?P<anio_ccaa>{_ANIO}))?)?"
    r"[^()]*\(res\.?\s*(?P<res>\d{1,4})\)"
    r"[^\d]*(?P<d>\d{1,2})-(?P<m>\d{1,2})-(?P<y>\d{2,4})",
    re.I,
)
RE_ANIO_CARPETA = re.compile(r"/(?:a[ñn]o|resoluciones de pleno)\s*(\d{4})/", re.I)

# PDF cuyo nombre lleva mal el número o la fecha. Manda la cabecera de la propia resolución, contrastada el 29/12/2026 con
# la fecha y las resoluciones vecinas; la 793/2024 y la 69/2014 las cita así, además, el propio TACRC en otras posteriores.
# (final del nombre del PDF, en minúsculas) → (nº correcto, fecha correcta)
CORRECCIONES = {
    "recurso 1657-2023 (res 1694) 28-12-2023.pdf": ("1694/2023", "2023-12-28"),
    "recurso 0359-2024 (res 783) 20-06-2024.pdf": ("793/2024", "2024-06-20"),
    "recurso 1290-2018 (res 511) 06-05-2022.pdf": ("511/2022", "2022-05-06"),
    "recursos 0609 y 0615-2017 (res 746) 11-08-2017.pdf": ("710/2017", "2017-08-11"),
    "recurso 0406-2017 mu 47-2017 (res 50) 08-06-2017.pdf": ("501/2017", "2017-06-08"),
    "recurso 0030-2015 ib 1-2015 (res 145) 13-02-15.pdf": ("146/2015", "2015-02-13"),
    "recurso 1019-2013 (res 076) 30-01-2014.pdf": ("69/2014", "2014-01-30"),
    "recurso 0007-2012 (res 229) 21-03-14.pdf": ("229/2014", "2014-03-21"),
    "recurso 0145-2014 (res 206) 14-03-14.pdf": ("227/2014", "2014-03-14"),
}

# El TACRC dio el nº 122/2012 a dos resoluciones distintas (recurso 71/2012, de 23 de mayo, y 99/2012, de 30 de mayo).
# La segunda entra con el nº de recurso como clase, que es lo que la distingue en la clave y lo que se lee junto al número.
REPETIDAS = {"recurso 0099-2012 (res 122) 30-05-12.pdf": "recurso 99/2012"}

_cache: Dict[str, List[Registro]] = {}


def _urls_wayback(sesion: Sesion) -> List[str]:
    urls: List[str] = []
    for dom in DOMINIOS:
        try:
            txt = sesion.texto(CDX, params={
                "url": f"{dom}/tacrc/*", "output": "txt", "fl": "original", "collapse": "urlkey",
                "filter": ["mimetype:application/pdf", "statuscode:200"],
            }, timeout=180)
        except Exception as e:  # noqa: BLE001
            log.warning("TACRC: Wayback CDX no responde para %s: %s", dom, e)
            continue
        urls.extend(l.strip() for l in txt.splitlines() if l.strip())
    log.info("TACRC: %d URL de PDF en la Wayback Machine", len(urls))
    return urls


def _urls_commoncrawl() -> List[str]:
    if not LISTA_CC.exists():
        return []
    return [l.strip() for l in LISTA_CC.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]


def _canonica(url: str) -> str:
    """Misma ruta en el dominio actual, codificada de forma uniforme (el servidor es insensible a mayúsculas)."""
    ruta = unquote(re.sub(r"^https?://(www\.)?[^/]+", "", url.strip()))
    return HOST + quote(ruta, safe="/()")


def _anio4(a: Optional[str]) -> Optional[str]:
    """«14» → «2014»; None si no hay año."""
    if not a:
        return None
    return a if len(a) == 4 else f"20{a}"


def _lista_recursos(texto: str, anio: str) -> str:
    """«0119-0120 y 0123» → «119/2013, 120/2013, 123/2013»; «0574 a 0577» → «574/2013 a 577/2013»."""
    partes = re.split(r"\s*(,|y\b|\ba\b|-)\s*", texto.strip(), flags=re.I)
    items = [f"{int(partes[0])}/{anio}"]
    for sep, num in zip(partes[1::2], partes[2::2]):
        if sep.lower() == "a":
            items[-1] += f" a {int(num)}/{anio}"
        else:
            items.append(f"{int(num)}/{anio}")
    return ", ".join(items)


def _registro(url: str) -> Optional[Registro]:
    ruta = unquote(url)
    nombre = ruta.rsplit("/", 1)[-1]
    m = RE_NOMBRE.search(nombre)
    if not m:
        return None
    y = int(m.group("y"))
    if y < 100:
        y += 2000
    try:
        fecha = f"{y:04d}-{int(m.group('m')):02d}-{int(m.group('d')):02d}"
    except ValueError:
        fecha = None
    mc = RE_ANIO_CARPETA.search(ruta)
    anio_res = int(mc.group(1)) if mc else y
    if anio_res == 2010 and y == 2011:
        anio_res = 2011       # la carpeta de 2010 guarda resoluciones de 2011 sobre recursos de 2010
    # si el nombre no da el año del recurso, se toma el del nº de la comunidad y, en su defecto, el de la carpeta
    anio_rec = _anio4(m.group("anio_rec")) or _anio4(m.group("anio_ccaa")) or str(anio_res)
    recurso = _lista_recursos(m.group("recs"), anio_rec)
    if m.group("ccaa"):
        anio_ccaa = _anio4(m.group("anio_ccaa")) or anio_rec
        recurso += " (" + m.group("ccaa").upper() + " " + _lista_recursos(m.group("rec_ccaa"), anio_ccaa) + ")"
    k = None
    if re.search(r"corregid|rectific", nombre, re.I):
        k = "rectificacion"
    n = f"{int(m.group('res'))}/{anio_res}"
    archivo = re.sub(r"\s+", " ", nombre.strip().lower())
    n, fecha = CORRECCIONES.get(archivo, (n, fecha))
    k = REPETIDAS.get(archivo, k)
    return Registro(t="tacrc", n=n, f=fecha, r=recurso, k=k, pdf=_canonica(url))


RE_FECHA_NOMBRE = re.compile(r"(\d{1,2})-(\d{1,2})-(\d{2,4})(?:\.[a-z]+)*\.pdf$", re.I)


def _registro_aviso(aviso: Dict[str, str]) -> Optional[Registro]:
    """Registro de una fila de los avisos: el nombre del PDF manda; si no encaja, el nº que da el propio aviso."""
    r = _registro(aviso["url"])
    n_aviso = aviso.get("n") or ""
    if r is not None:
        if n_aviso and r.n != n_aviso:
            log.warning("TACRC: el aviso dice %s y el nombre del PDF %s: %s", n_aviso, r.n, unquote(aviso["url"]))
        return r
    if not n_aviso:
        log.warning("TACRC: fila de aviso sin nº ni nombre reconocible: %s", unquote(aviso["url"]))
        return None
    fecha = None
    m = RE_FECHA_NOMBRE.search(unquote(aviso["url"]))
    if m:
        y = int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0)
        try:
            fecha = date(y, int(m.group(2)), int(m.group(1))).isoformat()
        except ValueError:
            pass
    log.info("TACRC: %s indexada con el nº del aviso (nombre de PDF no reconocido)", n_aviso)
    return Registro(t="tacrc", n=n_aviso, f=fecha, pdf=_canonica(aviso["url"]))


def _todos(sesion: Optional[Sesion]) -> List[Registro]:
    if "todos" in _cache:
        return _cache["todos"]
    sesion = sesion or Sesion()
    urls = _urls_wayback(sesion) + _urls_commoncrawl()
    vistos: Dict[str, Registro] = {}
    sin_patron = 0
    avisos = tacrc_avisos.leer_lista()
    for a in avisos:
        r = _registro_aviso(a)
        if r is not None:
            vistos[r.clave()] = r
    de_avisos = set(vistos)
    if avisos:
        log.info("TACRC: %d resoluciones en los avisos de novedades", len(avisos))
    for u in urls:
        r = _registro(u)
        if r is None:
            sin_patron += 1
            continue
        if r.clave() in de_avisos:
            continue          # ya viene de los avisos, con la URL vigente
        previo = vistos.get(r.clave())
        # entre variantes de la misma resolución (mayúsculas, dominio antiguo) vale cualquiera; se prefiere la del dominio actual
        if previo is None or ("hacienda.gob.es" in u and "hacienda.gob.es" not in (previo.pdf or "")):
            vistos[r.clave()] = r
    log.info("TACRC: %d resoluciones distintas (%d URL sin el patrón de nombre)", len(vistos), sin_patron)
    _cache["todos"] = list(vistos.values())
    return _cache["todos"]


RUTA_GUARDADO = Path(__file__).resolve().parent.parent / "docs" / "data" / "tacrc.json"


def _guardados(anio: int) -> List[Registro]:
    """Registros del año que ya estaban en el índice."""
    try:
        with open(RUTA_GUARDADO, encoding="utf-8") as f:
            datos = json.load(f)
    except (OSError, ValueError):
        return []
    campos = Registro.__dataclass_fields__
    return [Registro(**{k: v for k, v in r.items() if k in campos}) for r in datos if r["n"].endswith(f"/{anio}")]


def listar(anio: int, sesion: Optional[Sesion] = None) -> List[Registro]:
    """Resoluciones del año que dejan ver los archivos públicos, más las que ya estaban en el índice.

    Los archivos (Wayback Machine, Common Crawl) solo añaden: que una consulta falle o que una URL no salga hoy
    (el CDX de la Wayback Machine da 503 con frecuencia) no significa que la resolución haya desaparecido.
    """
    nuevos = {r.clave(): r for r in _todos(sesion) if r.n.endswith(f"/{anio}")}
    if anio == date.today().year:
        _comprobar_avisos()
    conservados = 0
    for r in _guardados(anio):
        if r.clave() not in nuevos:
            nuevos[r.clave()] = r
            conservados += 1
    _poner_resumenes(nuevos.values())
    if conservados:
        log.info("TACRC %d: %d resoluciones que no han salido hoy se conservan del índice", anio, conservados)
    return sorted(nuevos.values(), key=lambda r: int(r.n.split("/")[0]))


def _poner_resumenes(registros) -> None:
    """Completa con lo que `tacrc_resumenes.py` ha sacado de cada PDF."""
    resumenes = tacrc_resumenes.leer()
    for r in registros:
        for campo, valor in resumenes.get(tacrc_resumenes.clave(r.pdf or ""), {}).items():
            if campo in tacrc_resumenes.CAMPOS:
                setattr(r, campo, valor)


def _comprobar_avisos() -> None:
    """Avisa si hace demasiado que no llega ningún aviso de novedades (suscripción caída o buzón sin leer)."""
    fechas = []
    for a in tacrc_avisos.leer_lista():
        try:
            fechas.append(datetime.fromisoformat(a["publicado"]).date())
        except ValueError:
            pass
    if fechas and (date.today() - max(fechas)).days > DIAS_SIN_AVISOS:
        log.warning("TACRC: el último aviso de novedades es del %s; ¿sigue activa la suscripción y se lee el buzón?",
                    max(fechas).strftime("%d/%m/%Y"))


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    anio = int(sys.argv[1]) if len(sys.argv) > 1 else 2024
    regs = listar(anio)
    print(f"{anio}: {len(regs)} registros")
    for r in regs[:3] + regs[-3:]:
        print(" ", r.limpio())
    claves = [r.clave() for r in regs]
    print("claves repetidas:", len(claves) - len(set(claves)))
    print("con fecha:", sum(1 for r in regs if r.f), "con recurso:", sum(1 for r in regs if r.r))
