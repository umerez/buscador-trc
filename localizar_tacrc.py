"""Localiza el PDF de una resolución del TACRC a partir de recurso, resolución y fecha.

El nombre del PDF lleva, si el recurso viene de una comunidad con convenio, el número autonómico:

    Recurso 0353-2024 (Res 992) 31-07-2024.pdf               (Estado)
    Recurso 0586-2024 IB 31-2024 (Res 743) 06-06-2024.pdf    (Illes Balears)

Las citas casi nunca dan ese segundo número. Como las dos numeraciones avanzan a la vez dentro de cada año,
los recursos ya indexados acotan el autonómico a unos pocos valores, que se comprueban con peticiones HEAD.
"""
from __future__ import annotations

import re
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, unquote

BASE = "https://www.hacienda.gob.es/TACRC/Resoluciones/"
COMUNIDADES = {
    "VAL": "Comunitat Valenciana", "CLM": "Castilla-La Mancha", "MU": "Región de Murcia", "IB": "Illes Balears",
    "AST": "Asturias", "CAN": "Cantabria", "LR": "La Rioja", "CE": "Ceuta", "ML": "Melilla",
    "GA": "Galicia (hasta 2018)", "EXT": "Extremadura (hasta 2015)",
}
ULTIMO_ANIO = {"GA": 2018, "EXT": 2016}
MAX_PETICIONES = 200
_RE = re.compile(r"recurso\s+(\d+)-(\d{4})\s+([A-Z]{2,4})[\s-]+(\d+)-(\d{4})\s*\(res", re.I)


def puntos(urls) -> dict:
    """{(sufijo, año): [(nº recurso, nº autonómico), …]} ordenado y creciente, a partir de las URL indexadas."""
    brutos: dict = {}
    for u in urls:
        m = _RE.search(unquote(u or "").rsplit("/", 1)[-1])
        if m and m.group(2) == m.group(5):
            brutos.setdefault((m.group(3).upper(), int(m.group(2))), set()).add((int(m.group(1)), int(m.group(4))))
    return {k: _creciente(sorted(v)) for k, v in brutos.items()}


def _creciente(pts: list) -> list:
    """Subsecuencia creciente más larga: descarta los números mal tecleados en origen."""
    mejor: list = []
    for i, (_, y) in enumerate(pts):
        previas = [mejor[j] for j in range(i) if pts[j][1] < y and pts[j][0] < pts[i][0]]
        mejor.append(max(previas, key=len, default=[]) + [pts[i]])
    return max(mejor, key=len, default=[])


def candidatos(pts: list, rec: int, margen: int = 40) -> list:
    """Números autonómicos posibles para el recurso `rec`, del más al menos probable."""
    pts = [(0, 0)] + pts
    i = bisect_left(pts, (rec, 0))
    if i < len(pts) and pts[i][0] == rec:
        return [pts[i][1]]
    x0, y0 = pts[i - 1]
    if i < len(pts):
        x1, y1 = pts[i]
        centro, tope = y0 + (y1 - y0) * (rec - x0) / (x1 - x0), y1
    else:
        ritmo = y0 / x0 if x0 else 0.05
        centro, tope = y0 + ritmo * (rec - x0), None
    bajo = max(1, y0 - 1, int(centro) - margen)
    alto = int(centro) + margen if tope is None else min(tope + 1, int(centro) + margen)
    return sorted(range(bajo, alto + 1), key=lambda n: abs(n - centro))


def url(rec, anio_rec, res, anio_res, fecha, suf="", num=None, anio_num=None, antiguo=False) -> str:
    """`antiguo`: formato habitual hasta 2014 (número autonómico con tres cifras y año de la fecha con dos)."""
    aut = f" {suf} {num:03d}-{anio_num or anio_rec}" if suf and antiguo else (
        f" {suf} {num}-{anio_num or anio_rec}" if suf else "")
    f = fecha.strftime("%d-%m-%y" if antiguo else "%d-%m-%Y")
    return BASE + quote(f"Año {anio_res}") + "/" + quote(f"Recurso {rec:04d}-{anio_rec}{aut} (Res {res}) {f}.pdf", safe="()")


def urls_posibles(pts: dict, rec, anio_rec, res, anio_res, fecha, suf="", num=None, anio_num=None) -> list:
    formatos = [True, False] if anio_res <= 2014 else [False, True] if anio_res == 2015 else [False]
    datos = (rec, anio_rec, res, anio_res, fecha)
    if suf and num:
        return [url(*datos, suf, num, anio_num, a) for a in formatos]
    salida = [] if suf else [url(*datos, antiguo=a) for a in formatos]
    listas = []
    for s in ([suf] if suf else COMUNIDADES):
        if not suf and anio_rec > ULTIMO_ANIO.get(s, 9999):
            continue
        listas.append([(s, n) for n in candidatos(pts.get((s, anio_rec), []), rec)])
    for i in range(max(map(len, listas), default=0)):     # por rondas: primero lo más probable de cada comunidad
        for lista in listas:
            if i < len(lista):
                salida += [url(*datos, *lista[i], antiguo=a) for a in formatos]
    return salida


def localizar(posibles: list, sesion, maximo: int = MAX_PETICIONES) -> tuple:
    """(URL que existe o None, nº de peticiones, nº de peticiones sin respuesta válida)."""
    def existe(u):
        try:
            return sesion.head(u, timeout=15, allow_redirects=False).status_code
        except Exception:  # noqa: BLE001
            return 0

    hechas = fallos = 0
    with ThreadPoolExecutor(6) as pool:
        for i in range(0, min(len(posibles), maximo), 6):
            lote = posibles[i:min(i + 6, maximo)]
            estados = list(pool.map(existe, lote))
            hechas += len(lote)
            fallos += sum(e not in (200, 404) for e in estados)
            if 200 in estados:
                return lote[estados.index(200)], hechas, fallos
            if fallos >= 12:      # el servidor no responde o rechaza: no insistir
                break
    return None, hechas, fallos
