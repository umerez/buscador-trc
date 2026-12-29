"""TACP Madrid: Tribunal Administrativo de Contratación Pública de la Comunidad de Madrid.

Fuente: buscador Drupal 10 `https://www.comunidad.madrid/info/tacp/resoluciones` (GET).

Portal nuevo (migración de comunidad.madrid detectada el 19/12/2026; el scraper devolvía 0 desde la noche del
15/12). La dirección antigua `/tacp/busquedaresoluciones` redirige (301) a la nueva, pero con otro formulario;
las fichas antiguas `/tacp/resolucion/NNNAAAA` redirigen a `/info/tacp/resolucion/NNNAAAA`, y los PDF antiguos
`/tacp/sites/default/files/...` dan 404: los PDF están ahora en `/info/docs/<año o documents>/...`.

Estrategia (comprobada el 19/12/2026):

- El rango se acota con `fecha[min]` / `fecha[max]` (aaaa-mm-dd, ambos incluidos). `items_per_page` admite
  5, 10, 25 y 50; se usa 50. `page` empieza en 0. Sin resultados, la página dice «No hay resultados…».
- El contador va en el texto «1 - 50 de N resultados».
- Cada resultado es un `article.buscador-resoluciones-result` con: nº de resolución (h2, con enlace a la
  ficha), fecha (`time[datetime]`), resumen (`__summary`) y el enlace directo al PDF (`__link`), con un
  parámetro `VersionId` que se quita (sin él, el servidor da la versión vigente: comprobado, 200 y PDF).
- El listado NO trae recurso, sentido, tipo de contrato, acto recurrido ni procedencia. Esos campos
  solo están en la ficha (`dl.node-resolution__metadata`, pares dt/dd), así que `listar()` abre una ficha
  por registro nuevo (`fichas=False` lo desactiva y deja solo n, f, d, pdf y url).
- `o` (órgano) solo puede rellenarse con la categoría «Procedencia» (Consejerías, Hospitales,
  Municipios/Entidades Locales, Universidades, Otros Poderes Adjudicadores): el tribunal no publica
  el órgano concreto en los metadatos.
- La categoría «Objeto» (Limpieza, TICs…) ya no figura en el portal nuevo. Los registros antiguos la llevan al
  final de `d` como «(Objeto: …)»; `fusionar()` la conserva al refrescar el registro con el listado nuevo.
- Orden inestable (corregido el 17/10/2026 en el portal antiguo; se mantiene por prudencia): con muchas
  resoluciones el mismo día la paginación podía repetir unas filas y saltar otras. `listar` lee por meses y,
  si un rango no cuadra con su contador, lo relee y lo parte hasta llegar a un día.
- Erratas del tribunal (comprobadas ficha a ficha el 29/12/2026). El contador cuenta fichas y una resolución puede
  tener dos, así que la lectura se cuadra por ficha y no por número. Después `_resolver` corrige los números: hay
  fichas tituladas con el número del expediente (la 205/2026 figura como 161/2026) o con otro número; el nombre del
  PDF lleva el bueno. Y `_buscar_ausentes` abre la ficha de los números que faltan en la serie, porque las que
  tienen el año de la fecha equivocado no salen al buscar por fechas (la 176/2026 está fechada en 2020).
- Rodeo a `Sesion`: `Sesion._pedir` reintenta tres veces (con esperas de 2+4+6 s) también los errores
  4xx, que son definitivos. Para las fichas se usa `_get_ficha`, que hace la petición directa con la
  misma pausa y solo delega en `Sesion.texto` (con reintentos) ante errores de red o 5xx.
"""
from __future__ import annotations

import calendar
import logging
import math
import re
import sys
from datetime import date, timedelta
from typing import Dict, List, Optional
from urllib.parse import unquote, urlsplit, urlunsplit

from bs4 import BeautifulSoup

import requests

from scrapers.base import TIMEOUT, Registro, Sesion, limpiar, numero, fecha_iso, absoluta, ya_indexada

log = logging.getLogger("scrapers.madrid")

BASE = "https://www.comunidad.madrid"
BUSCADOR = BASE + "/info/tacp/resoluciones"
POR_PAGINA = 50         # máximo que admite el buscador (5, 10, 25, 50)
MAX_PAGINAS = 400       # cortafuegos contra bucles

TRIBUNAL = {
    "id": "madrid",
    "siglas": "TACP Madrid",
    "nombre": "Tribunal Administrativo de Contratación Pública de la Comunidad de Madrid",
    "ambito": "Comunidad de Madrid",
    "buscador": BUSCADOR,
    "idioma": "es",
    "desde": 2011,
    "documento": "Resolución",
}

# Nombres del tribunal → valores normalizados del campo `s`
SENTIDOS = {
    "desestimatoria": "Desestimatoria",
    "estimatoria": "Estimatoria",
    "estimatoria parcial": "Estimación parcial",
    "inadmision": "Inadmisión",
    "inadmisión": "Inadmisión",
    "otros": "Otros",
}

_RE_TOTAL = re.compile(r"de\s+([\d.]+)\s+resultados?")
_RE_OBJETO = re.compile(r"\s*\(Objeto: [^)]*\)$")


# ---------------------------------------------------------------- listado

def _sopa(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "lxml")


def _filas(soup: BeautifulSoup):
    return soup.select("article.buscador-resoluciones-result")


def _total(soup: BeautifulSoup) -> Optional[int]:
    """Total declarado («1 - 50 de 6075 resultados»); 0 si la página dice que no hay resultados."""
    texto = soup.get_text(" ", strip=True)
    m = _RE_TOTAL.search(texto)
    if m:
        return int(m.group(1).replace(".", ""))
    if "No hay resultados" in texto:
        return 0
    return None


def _pdf_limpio(href: Optional[str]) -> Optional[str]:
    """URL absoluta del PDF sin la query (`VersionId`): sin ella el servidor sirve la versión vigente."""
    if not href:
        return None
    p = urlsplit(absoluta(BASE, href))
    return urlunsplit((p.scheme, p.netloc, p.path, "", ""))


def _fila(art, anio: int) -> Optional[Registro]:
    a = art.select_one(".buscador-resoluciones-result__number a[href]")
    if a is None:
        return None
    n_txt = limpiar(a.get_text()) or ""
    n = numero(n_txt, anio)
    if not re.search(r"\d", n):
        return None
    url = absoluta(BASE, a["href"])

    f = None
    t = art.select_one(".buscador-resoluciones-result__date time")
    if t is not None:
        f = fecha_iso(t.get("datetime") or t.get_text())

    d = None
    body = art.select_one(".buscador-resoluciones-result__summary")
    if body is not None:
        d = limpiar(body.get_text(" "))

    doc = art.select_one("a.buscador-resoluciones-result__link[href]")
    pdf = _pdf_limpio(doc["href"]) if doc is not None else None

    return Registro(t=TRIBUNAL["id"], n=n, f=f, d=d, pdf=pdf, url=url)


def _pagina(ses: Sesion, anio: int, page: int, ini: Optional[date] = None, fin: Optional[date] = None):
    """Una página del listado. Sin rango explícito, el año entero."""
    params = {
        "fecha[min]": (ini or date(anio, 1, 1)).isoformat(),
        "fecha[max]": (fin or date(anio, 12, 31)).isoformat(),
        "items_per_page": POR_PAGINA,
        "page": page,
    }
    html = ses.texto(BUSCADOR, params=params)
    return _sopa(html)


_RE_N_URL = re.compile(r"/(\d{1,4})(20\d{2})/?$")


def _n_de_url(url: Optional[str]) -> Optional[str]:
    """Número que lleva el alias de la ficha: `/info/tacp/resolucion/1222026` → `122/2026`."""
    m = _RE_N_URL.search(urlsplit(url).path) if url else None
    return f"{int(m.group(1))}/{m.group(2)}" if m else None


_RE_PDF_RES = re.compile(r"resoluci[oó]n[^\d]{0,8}(\d{1,4})[-_](20\d{2})(?!\d)", re.I)
_RE_PDF_EXP = re.compile(r"exp[a-z]*[^\da-z]{0,3}(\d{1,4})[-_]+(20\d{2})(?!\d)", re.I)


def _del_pdf(pdf: Optional[str], patron) -> Optional[str]:
    """Número de la resolución o del expediente («205/2026») que lleva el nombre del PDF."""
    m = patron.search(unquote(pdf.rsplit("/", 1)[-1])) if pdf else None
    return f"{int(m.group(1))}/{m.group(2)}" if m else None


def _resolver(filas: List[Registro]) -> List[Registro]:
    """Una resolución por número a partir de las fichas leídas.

    El número del PDF sustituye al del título solo si el año del PDF es el de la fecha y consta que el título está
    mal: es el número del expediente, lo lleva también otra ficha cuyo PDF sí cuadra, o es de otro año. Si el número
    del PDF ya lo tiene otra ficha, es la misma resolución publicada dos veces y se descarta.
    """
    titulos = {r.n for r in filas}
    cuadran = {r.n for r in filas if _del_pdf(r.pdf, _RE_PDF_RES) == r.n}
    buenas: List[Registro] = []
    for r in filas:
        n_pdf = _del_pdf(r.pdf, _RE_PDF_RES)
        if n_pdf and n_pdf.split("/")[0] != r.n.split("/")[0] and n_pdf[-4:] == (r.f or "")[:4]:
            es_exp = _del_pdf(r.pdf, _RE_PDF_EXP) == r.n
            if es_exp or r.n in cuadran or r.n[-4:] != n_pdf[-4:]:
                if n_pdf in titulos:
                    log.info("madrid: la ficha %s (título %s) repite la %s", r.url, r.n, n_pdf)
                    continue
                log.info("madrid: la ficha %s, titulada %s, es la %s según su PDF", r.url, r.n, n_pdf)
                titulos.add(n_pdf)
                r = Registro(**{**r.__dict__, "n": n_pdf})
        buenas.append(r)
    # Con dos fichas del mismo número va primero la que tiene el PDF que cuadra y, después, la que tiene PDF.
    buenas.sort(key=lambda r: (_del_pdf(r.pdf, _RE_PDF_RES) != r.n, not r.pdf))
    acumulado: Dict[str, Registro] = {}
    for r in buenas:
        _anadir(acumulado, r)
    return list(acumulado.values())


def _anadir(acumulado: Dict[str, Registro], reg: Registro) -> None:
    """Suma `reg` al acumulado. Si su número ya está con otra ficha (dos filas con el mismo título), se prueba con el
    número del alias de su ficha; si tampoco sirve, es la misma fila leída otra vez y se ignora."""
    k = reg.clave()
    previo = acumulado.get(k)
    if previo is None:
        acumulado[k] = reg
        return
    if reg.url and previo.url and reg.url != previo.url:
        n_url = _n_de_url(reg.url)
        if n_url and n_url != reg.n and _del_pdf(reg.pdf, _RE_PDF_RES) != reg.n:
            alt = Registro(**{**reg.__dict__, "n": n_url})
            if alt.clave() not in acumulado:
                log.info("madrid: dos filas con el título %s; la de la ficha %s se guarda como %s", reg.n, reg.url, n_url)
                acumulado[alt.clave()] = alt


def _leer_paginas(ses: Sesion, anio: int, ini: date, fin: date, acumulado: Dict[str, Registro]):
    """Recorre la paginación del rango [ini, fin] y suma a `acumulado` (por ficha) las filas nuevas. Devuelve el total declarado.

    No corta cuando una página no aporta nada nuevo: con un orden inestable una página puede repetir filas y la
    siguiente traer las que faltaban. Se acota por el total declarado (más una página de margen) y por MAX_PAGINAS.
    """
    total: Optional[int] = None
    for page in range(MAX_PAGINAS):
        soup = _pagina(ses, anio, page, ini, fin)
        if total is None:
            total = _total(soup)
        filas = _filas(soup)
        for art in filas:
            reg = _fila(art, anio)
            if reg is None:
                continue
            acumulado.setdefault(reg.url, reg)
        if not filas or len(filas) < POR_PAGINA:
            break
        if total is not None and page + 1 >= math.ceil(total / POR_PAGINA) + 1:
            break
    return total


def _leer_rango(ses: Sesion, anio: int, ini: date, fin: date, incompletos: List[tuple]) -> Dict[str, Registro]:
    """Todas las resoluciones fechadas en [ini, fin].

    Si el rango no cuadra con su contador se vuelve a leer (hasta tres pasadas en rangos de una semana o menos)
    y, si sigue sin cuadrar, se parte por la mitad hasta llegar a un día. Lo que no se pueda completar en un día
    se anota en `incompletos` (fecha, leídas, declaradas).
    """
    acumulado: Dict[str, Registro] = {}
    dias = (fin - ini).days
    pasadas = 1 if dias > 7 else 3
    total: Optional[int] = None
    for _ in range(pasadas):
        total = _leer_paginas(ses, anio, ini, fin, acumulado)
        if total is None or len(acumulado) >= total:
            break
    if total is None or len(acumulado) >= total:
        return acumulado
    if dias == 0:
        incompletos.append((ini, len(acumulado), total))
        return acumulado
    mitad = ini + timedelta(days=dias // 2)
    for sub_ini, sub_fin in ((ini, mitad), (mitad + timedelta(days=1), fin)):
        for k, reg in _leer_rango(ses, anio, sub_ini, sub_fin, incompletos).items():
            acumulado.setdefault(k, reg)
    return acumulado


def _meses(anio: int):
    for m in range(1, 13):
        ini = date(anio, m, 1)
        fin = date(anio, m, calendar.monthrange(anio, m)[1])
        yield ini, fin


# ---------------------------------------------------------------- ficha

def _metadato(soup: BeautifulSoup, etiqueta: str) -> Optional[str]:
    """Valor (dd) de la fila de metadatos cuya etiqueta (dt) es `etiqueta`."""
    for fila in soup.select("dl.node-resolution__metadata .node-resolution__metadata-row"):
        dt, dd = fila.find("dt"), fila.find("dd")
        if dt is None or dd is None:
            continue
        if (limpiar(dt.get_text(" ")) or "").lower() == etiqueta.lower():
            return limpiar(dd.get_text(" "))
    return None


def _get_ficha(ses: Sesion, url: str, avisar: bool = True) -> Optional[str]:
    """HTML de la ficha, o None si el servidor responde 4xx (sin reintentos: un 404 es definitivo)."""
    try:
        ses._espera()  # misma pausa que el resto de peticiones
        r = ses.s.get(url, timeout=TIMEOUT)
        if 400 <= r.status_code < 500:
            if avisar:
                log.warning("ficha %s: %d", url, r.status_code)
            return None
        if r.status_code < 400:
            if ses.encoding:
                r.encoding = ses.encoding
            return r.text
    except requests.RequestException as e:
        log.warning("ficha %s: %s; reintentando por Sesion", url, e)
    # error de red o 5xx: que Sesion reintente
    try:
        return ses.texto(url)
    except Exception as e:  # noqa: BLE001
        log.warning("ficha %s no disponible: %s", url, e)
        return None


def _completar(reg: Registro, ses: Sesion) -> bool:
    """Abre la ficha y rellena r, s, o, a, c, pdf (y f/d si faltaban). Devuelve False si no se pudo.

    Si la ficha no existe (404) se borra `url` para no enlazar a una página rota.
    """
    if not reg.url:
        return False
    html = _get_ficha(ses, reg.url)
    if html is None:
        reg.url = None
        return False
    _volcar_ficha(reg, _sopa(html))
    return True


def _volcar_ficha(reg: Registro, soup: BeautifulSoup) -> None:

    exp = _metadato(soup, "Nº de expediente")
    if exp:
        reg.r = numero(exp) if re.search(r"\d", exp) else exp

    tipo = _metadato(soup, "Tipo de resolución")
    if tipo:
        reg.s = SENTIDOS.get(tipo.lower(), tipo)

    reg.c = _metadato(soup, "Tipo de contrato") or reg.c
    reg.a = _metadato(soup, "Acto recurrido") or reg.a
    reg.o = _metadato(soup, "Procedencia") or reg.o

    if not reg.f:
        t = soup.select_one(".node-resolution__date time")
        reg.f = fecha_iso(t.get("datetime") or t.get_text()) if t is not None else None
    if not reg.d:
        body = soup.select_one(".node-resolution__body")
        reg.d = limpiar(body.get_text(" ")) if body is not None else None

    doc = soup.select_one("a.node-resolution__download-link[href]")
    if doc is not None:
        reg.pdf = _pdf_limpio(doc["href"])
    if reg.r == reg.n:      # título y expediente cambiados entre sí en la ficha: el PDF lleva el expediente
        reg.r = _del_pdf(reg.pdf, _RE_PDF_EXP) or reg.r


def _buscar_ausentes(ses: Sesion, anio: int, registros: List[Registro], fichas_vistas) -> List[Registro]:
    """Abre la ficha de los números que faltan en la serie del año. Solo vale si su título y su PDF son de ese número."""
    nums = {int(r.n.split("/")[0]) for r in registros if r.n.endswith(f"/{anio}")}
    ausentes = [i for i in range(1, max(nums) + 1) if i not in nums] if nums else []
    halladas: List[Registro] = []
    for i in ausentes:
        url = f"{BASE}/info/tacp/resolucion/{i:03d}{anio}"
        if url in fichas_vistas:
            continue
        html = _get_ficha(ses, url, avisar=False)
        if html is None:
            continue
        soup = _sopa(html)
        n = f"{i}/{anio}"
        titulo = re.match(r"\s*(\d{1,4})\s*/\s*(\d{4})", soup.title.get_text() if soup.title else "")
        reg = Registro(t=TRIBUNAL["id"], n=n, url=url)
        _volcar_ficha(reg, soup)
        if titulo and f"{int(titulo.group(1))}/{titulo.group(2)}" == n and _del_pdf(reg.pdf, _RE_PDF_RES) in (None, n):
            halladas.append(reg)
    log.info("madrid %d: %d números ausentes de la serie; recuperadas por su ficha: %s",
             anio, len(ausentes), [r.n for r in halladas])
    return halladas


# ---------------------------------------------------------------- fusión con el índice

def fusionar(viejo: dict, nuevo: dict) -> dict:
    """Registro ya indexado (`viejo`) refrescado con lo leído en el listado (`nuevo`).

    Manda el listado (resumen, PDF y ficha con las direcciones del portal nuevo); de lo viejo se conservan los
    campos que solo da la ficha (r, s, o, a, c) y la coletilla «(Objeto: …)», que el portal nuevo ya no publica.
    Si el listado no trae PDF, se queda el antiguo, salvo que sea del portal antiguo (`/tacp/...`), que ya da 404.
    """
    r = {**viejo, **nuevo}
    if not nuevo.get("pdf"):
        antiguo = viejo.get("pdf") or ""
        if antiguo and "comunidad.madrid/tacp/" not in antiguo:
            r["pdf"] = antiguo
        else:
            r.pop("pdf", None)
    m = _RE_OBJETO.search(viejo.get("d") or "")
    if m and "(Objeto:" not in (r.get("d") or ""):
        r["d"] = f"{r['d']} {m.group(0).strip()}" if r.get("d") else m.group(0).strip()
    return r


# ---------------------------------------------------------------- API

def listar(anio: int, sesion: Optional[Sesion] = None, fichas: bool = True, omitir=None) -> List[Registro]:
    """Devuelve TODAS las resoluciones del año (lee el listado mes a mes, de 50 en 50).

    Con `fichas=True` (por defecto) abre la ficha de cada resolución no omitida para completar recurso, sentido,
    tipo de contrato, acto recurrido y procedencia. `[]` si el año no tiene nada.
    """
    ses = sesion or Sesion()
    incompletos: List[tuple] = []
    vistos: Dict[str, Registro] = {}
    for ini, fin in _meses(anio):
        for k, reg in _leer_rango(ses, anio, ini, fin, incompletos).items():
            vistos.setdefault(k, reg)
    registros = _resolver(list(vistos.values()))
    if not registros:
        log.info("madrid %d: sin resultados", anio)
        return []
    log.info("madrid %d: %d fichas leídas, %d resoluciones", anio, len(vistos), len(registros))

    if incompletos:
        resumen = ", ".join(f"{d.isoformat()} ({leidas}/{decl})" for d, leidas, decl in incompletos[:8])
        log.warning("madrid %d: %d día(s) con menos resoluciones que su contador tras repetir la lectura: %s",
                    anio, len(incompletos), resumen)

    fuera = [r.n for r in registros if not r.n.endswith(f"/{anio}")]
    if fuera:
        # erratas de origen (número con año equivocado o fecha con año equivocado): no son un fallo del scraper
        log.info("madrid %d: %d resoluciones numeradas en otro año (erratas de origen): %s", anio, len(fuera), fuera[:10])

    if fichas:
        for i, reg in enumerate(registros, 1):
            if ya_indexada(omitir, reg):   # ya indexada: el orquestador conserva sus campos de ficha
                continue
            _completar(reg, ses)
            if i % 50 == 0:
                log.info("madrid %d: %d/%d fichas", anio, i, len(registros))
        registros += _buscar_ausentes(ses, anio, registros, vistos)

    return registros


# ---------------------------------------------------------------- CLI

def _main(argv: List[str]) -> int:
    import time
    from collections import Counter

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    anio = int(argv[1]) if len(argv) > 1 else 2024
    sin_fichas = "--sin-fichas" in argv

    ses = Sesion()
    peticiones = {"n": 0}

    def _contar(r, *a, **kw):  # noqa: ARG001
        peticiones["n"] += 1

    ses.s.hooks["response"].append(_contar)

    t0 = time.monotonic()
    regs = listar(anio, ses, fichas=not sin_fichas)
    dt = time.monotonic() - t0

    print(f"\n{TRIBUNAL['siglas']} {anio}: {len(regs)} registros en {peticiones['n']} peticiones ({dt:.0f} s)")
    for r in regs[:3]:
        print("  ", r.limpio())
    if len(regs) > 6:
        print("   ...")
    for r in regs[-3:]:
        print("  ", r.limpio())

    if regs:
        con_pdf = sum(1 for r in regs if r.pdf)
        con_f = sum(1 for r in regs if r.f)
        print(f"con pdf: {con_pdf}/{len(regs)} ({100 * con_pdf / len(regs):.1f} %)   "
              f"con fecha: {con_f}/{len(regs)} ({100 * con_f / len(regs):.1f} %)")
        for campo in ("r", "s", "o", "a", "c"):
            k = sum(1 for r in regs if getattr(r, campo))
            print(f"   {campo}: {k}/{len(regs)}", end="")
        print()
        print("sentidos:", dict(Counter(r.s for r in regs)))

    claves = Counter(r.clave() for r in regs)
    repetidas = {k: v for k, v in claves.items() if v > 1}
    if repetidas:
        print("CLAVES REPETIDAS:", repetidas)
        return 1
    print("claves únicas: OK")
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
