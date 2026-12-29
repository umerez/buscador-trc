"""Tribunal Català de Contractes del Sector Públic (TCCSP).

Fuente: buscador GET (OpenCms) https://contractacio.gencat.cat/ca/contacte/tccsp/cercador-resolucions/index.html
con ``datainf``/``datasup`` (dd/mm/aaaa) para acotar el año.

Comportamiento comprobado el 11/10/2026:

- El listado pagina de 10 en 10 con ``page74bdffe4-cd83-11ea-a60c-005056924a59=N`` (1-based), pero admite
  ``rows=N`` para pedir hasta N resultados de golpe (probado con 500 y 1000: devuelve el año entero, ~900 KB).
  OJO: ``page…`` ignora ``rows`` (con rows=200 las páginas 1, 2 y 3 se solapan), así que no se combinan:
  o una sola petición con ``rows`` grande, o paginación clásica de 10 en 10. Aquí se usa lo primero y,
  si el servidor devolviera menos artículos que el contador «S'han trobat N resultats», se recurre a lo segundo.
- Cada ``<article class='llistat_cerca_avancada'>`` trae: título «Resolució núm. 352/2023, de 31 de maig»
  (o «Acord núm. 18/2026, …»), enlace a la ficha HTML, href del PDF, fecha dd/mm/aaaa y un resumen
  (``div.descripcio``) que empieza por el sentido («Estimació. Exclusió i desert. …»).
- El listado NO trae nº de recurso, administración reclamada ni sentido normalizado: solo la ficha HTML
  («Sentit de la resolució», «Administració reclamada», «Paraula/es clau» y, en el texto,
  «Resolució: 485/2024 (recurs N-2024-0545)»). Por eso ``listar`` abre la ficha de cada registro
  (1 petición por resolución, ~4.100 en 2017-2026). Con ``fichas=False`` se obtiene solo el listado
  (10 peticiones para todo el histórico) con n, f, d, pdf y url.
- En 2017 la ficha no reproduce el texto íntegro (solo un resumen), así que el nº de recurso suele faltar.
- Los «Acord núm. N/AAAA» (desistimientos, archivo…) llevan ``k="acuerdo"``; su ficha no tiene «Sentit».
- Los nombres de PDF cambian por año (``Resolucio-num.-176_2017.pdf``, ``resolucio-num-352-2023.pdf``,
  ``resolucio_num._485_2024.pdf``, acuerdos en ``/resolucions/acords/AAAA/``): se toma siempre el href del listado.
- Cobertura 2017-2026. Años sin resultados: «No s'han trobat resultats.» → ``[]``.
- Solo catalán: ``f`` se toma del ``<span>dd/mm/aaaa</span>``; si faltara, ``fecha_iso`` entiende los meses catalanes.
"""
from __future__ import annotations

import calendar
import logging
import math
import re
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup

from scrapers.base import TIMEOUT, Registro, Sesion, limpiar, numero, fecha_iso, absoluta, sin_acentos, ya_indexada

log = logging.getLogger("scrapers.cataluna")

TRIBUNAL = {
    "id": "cataluna",
    "siglas": "TCCSP",
    "nombre": "Tribunal Català de Contractes del Sector Públic",
    "ambito": "Cataluña",
    "buscador": "https://contractacio.gencat.cat/ca/contacte/tccsp/cercador-resolucions/index.html",
    "idioma": "ca",
    "desde": 2017,
    "documento": "Resolució",
}

BASE = "https://contractacio.gencat.cat"
RUTA_SIN_FICHA = Path(__file__).with_name("cataluna_sin_ficha.tsv")
BUSCADOR = TRIBUNAL["buscador"]
PARAM_PAGINA = "page74bdffe4-cd83-11ea-a60c-005056924a59"
POR_PAGINA = 10          # tamaño de página cuando se pagina de forma clásica
ROWS_MAX = 1000          # resultados por petición con ``rows`` (el año más largo visto: 488)
MAX_DESCRIPCION = 1200   # el resumen del listado puede ser largo; se recorta para no engordar el índice

# Palabras clave de la ficha → tipo de contrato (c) y acto recurrido (a). Se comparan sin acentos y en minúscula.
_CONTRATOS = {
    "serveis": "Serveis", "servei": "Serveis",
    "obres": "Obres", "obra": "Obres",
    "subministraments": "Subministraments", "subministrament": "Subministraments",
    "concessio de serveis": "Concessió de serveis", "concessio d'obres": "Concessió d'obres",
    "concessio": "Concessió", "acord marc": "Acord marc", "mixt": "Mixt", "privat": "Privat",
    "sistema dinamic d'adquisicio": "Sistema dinàmic d'adquisició",
}
_ACTOS = [
    ("plecs", "Plecs"), ("plec", "Plecs"), ("anunci", "Anunci"), ("adjudicacio", "Adjudicació"),
    ("exclusio", "Exclusió"), ("admissio", "Admissió"), ("desert", "Desert"), ("desistiment de l'organ", "Desistiment"),
    ("renuncia", "Renúncia"), ("modificacio", "Modificació"), ("encarrec", "Encàrrec"), ("rescat", "Rescat"),
    ("formalitzacio", "Formalització"), ("acte de tramit", "Acte de tràmit"), ("valoracio", "Valoració"),
    ("classificacio", "Classificació"), ("baixa anormal", "Baixa anormal"), ("resolucio del contracte", "Resolució del contracte"),
]
# Sentido a partir de la primera frase del resumen, cuando la ficha no lo trae (acuerdos, fichas incompletas).
_SENTIDOS_RESUMEN = re.compile(
    r"^(Estimaci[oó] parcial|Estimaci[oó]|Desestimaci[oó]|Inadmissi[oó]|Acceptaci[oó] del desistiment|"
    r"Desistiment|Arxiu|Rectificaci[oó]|Mesura cautelar|Aclariment)\b", re.I)

_peticiones = 0  # contador de peticiones HTTP de este módulo (para el informe de __main__)


# ---------------------------------------------------------------- HTTP

def _get(sesion: Sesion, url: str, **kw) -> str:
    global _peticiones
    _peticiones += 1
    return sesion.texto(url, **kw)


def _pagina_listado(sesion: Sesion, anio: int, rows: Optional[int] = None, pagina: Optional[int] = None,
                    ini: Optional[str] = None, fin: Optional[str] = None) -> str:
    params = {"datainf": ini or f"01/01/{anio}", "datasup": fin or f"31/12/{anio}"}
    if rows:
        params["rows"] = str(rows)
    if pagina and pagina > 1:
        params[PARAM_PAGINA] = str(pagina)
    return _get(sesion, BUSCADOR, params=params)


# ---------------------------------------------------------------- parseo del listado

def _contador(soup: BeautifulSoup) -> Optional[int]:
    """«S'han trobat <span>488</span> resultats» → 488; «No s'han trobat resultats.» → 0; None si no aparece."""
    p = soup.find("p", class_="txt_result")
    if p is None:
        return 0 if soup.find(string=re.compile(r"No s'han trobat resultats")) else None
    txt = limpiar(p.get_text(" ")) or ""
    if "No s'han trobat" in txt:
        return 0
    m = re.search(r"S'han trobat\s+(\d[\d.]*)\s+resultat", txt)
    return int(m.group(1).replace(".", "")) if m else None


def _articulos(soup: BeautifulSoup):
    return soup.find_all("article", class_="llistat_cerca_avancada")


def _registro_de_articulo(art, anio: int) -> Optional[Registro]:
    enlaces = art.find_all("a", href=True)
    ficha = next((a for a in enlaces if "/cercador-resolucions/resolucio/" in a["href"]), None)
    pdf = next((a for a in enlaces if a["href"].lower().endswith(".pdf")), None)
    titulo = limpiar((ficha or (enlaces[0] if enlaces else None) or art).get("title") or "") \
        or limpiar((ficha.get_text(" ") if ficha else art.get_text(" ")))
    if not titulo:
        return None
    # Formas vistas: «núm. 352/2023», «núm. 222//2025», «núm. 359, de 29 d'octubre de 2020» (sin año),
    # «núm. 1202020, de 12 de març» (número y año pegados).
    m = re.search(r"(Resoluci[oó]|Acord)\s+n[uú]m\.?\s*:?\s*(\d{1,8})(?:\s*/+\s*(\d{2,4}))?", titulo, re.I)
    if not m:
        log.warning("título no reconocido: %r", titulo)
        return None
    k = "acuerdo" if m.group(1).lower().startswith("acord") else "resolucion"
    num, an = m.group(2), m.group(3)
    if an is None and len(num) >= 5 and 2000 <= int(num[-4:]) <= 2100:
        num, an = num[:-4], num[-4:]
    if an is None:
        ma = re.search(r"\bde\s+(\d{4})\s*$", titulo)
        an = ma.group(1) if ma else str(anio)
    n = numero(f"{num}/{an}")

    f = None
    for sp in art.find_all("span"):
        t = limpiar(sp.get_text())
        if t and re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", t):
            f = fecha_iso(t)
            break
    if not f:
        f = fecha_iso(titulo) or fecha_iso(re.sub(r".*,\s*", "", titulo) + f" de {anio}")

    # Título con el año equivocado (la 27/2023 figura como «27/2022»): si la dirección de la ficha da el mismo número
    # con el año de la fecha, vale ese.
    mu = re.search(r"num\.?-0*(\d{1,4})-(\d{4})-", ficha["href"]) if ficha else None
    if mu and f and f"{mu.group(1)}/{mu.group(2)}" == f"{n.split('/')[0]}/{f[:4]}":
        n = f"{mu.group(1)}/{mu.group(2)}"

    desc_div = art.find("div", class_="descripcio")
    d = limpiar(desc_div.get_text(" ")) if desc_div else None
    if d and len(d) > MAX_DESCRIPCION:
        d = d[:MAX_DESCRIPCION].rsplit(" ", 1)[0] + "…"

    s = None
    if d:
        ms = _SENTIDOS_RESUMEN.match(d)
        if ms:
            s = ms.group(1)

    return Registro(
        t=TRIBUNAL["id"], n=n, f=f, d=d, s=s, k=k,
        pdf=absoluta(BASE, pdf["href"]) if pdf else None,
        url=absoluta(BASE, ficha["href"]) if ficha else None,
    )


def _listado(sesion: Sesion, anio: int, omitir=None) -> list[Registro]:
    """Todos los artículos del año: en una petición con ``rows``; si no cuadra con el contador, por tramos de fechas
    y, para las fichas que el buscador no llega a enseñar, por su dirección. Se cuadra por fichas, porque una misma
    resolución puede tener dos (la 65/2024)."""
    html = _pagina_listado(sesion, anio, rows=ROWS_MAX)
    soup = BeautifulSoup(html, "lxml")
    total = _contador(soup)
    arts = _articulos(soup)
    if total is None and not arts:
        # Con `rows` el servidor devuelve a veces su página de error genérica («La pàgina que demaneu no es
        # troba al servidor»; visto en 2026 con cualquier valor de rows). Sin `rows` sí responde: se pagina.
        log.info("%d: sin resultados con rows=%d; se reintenta sin rows", anio, ROWS_MAX)
        soup = BeautifulSoup(_pagina_listado(sesion, anio), "lxml")
        total = _contador(soup)
        arts = _articulos(soup)
    if total == 0 or (total is None and not arts):
        return []
    if total is not None and len(arts) < total and total > ROWS_MAX:
        html = _pagina_listado(sesion, anio, rows=total + 50)
        soup = BeautifulSoup(html, "lxml")
        arts = _articulos(soup)
    registros: dict[str, Registro] = {}

    def _fusionar(articulos) -> None:
        for art in articulos:
            reg = _registro_de_articulo(art, anio)
            if reg is None:
                continue
            previo = registros.get(reg.clave())
            if previo is None:
                registros[reg.clave()] = reg
            else:
                # Dos fichas distintas con el mismo título: si el nombre de la ficha de la segunda lleva otro número
                # libre, es otra resolución con el título mal tecleado y se guarda con ese número.
                if reg.url and previo.url and reg.url != previo.url:
                    m = re.search(r"num\.?[\s_\-]*(\d{1,4})[\s_\-/]+(\d{4})", reg.url, re.I)
                    n_url = numero(f"{m.group(1)}/{m.group(2)}") if m else None
                    if n_url and n_url != reg.n:
                        alt = Registro(**{**reg.__dict__, "n": n_url})
                        if alt.clave() not in registros:
                            log.info("%d: dos fichas con el título %s; la de %s se guarda como %s", anio, reg.n, reg.url, n_url)
                            registros[alt.clave()] = alt
                            continue
                # mismo número repetido en el listado: completar huecos, no duplicar
                for campo in ("f", "d", "s", "pdf", "url"):
                    if not getattr(previo, campo) and getattr(reg, campo):
                        setattr(previo, campo, getattr(reg, campo))

    INCOMPLETOS.discard(anio)
    vistas = {_href(a) for a in arts}
    _fusionar(arts)
    if total is not None and len(vistas) < total:
        # Alguna ficha rompe la página de resultados del tribunal: cualquier búsqueda que la incluya da error. Se parte
        # el año en tramos cada vez más cortos para aislarla y leer las demás.
        log.info("%d: leídas %d de %d; se relee por tramos", anio, len(vistas), total)
        for mes in range(1, 13):
            articulos = _leer_tramo(sesion, anio, date(anio, mes, 1), date(anio, mes, calendar.monthrange(anio, mes)[1]))
            vistas |= {_href(a) for a in articulos}
            _fusionar(articulos)
    if total is not None and len(vistas) < total:
        # La paginación de 10 en 10 del año entero salva las que comparten página con la ficha rota en su tramo.
        log.info("%d: leídas %d de %d; se pagina el año de %d en %d", anio, len(vistas), total, POR_PAGINA, POR_PAGINA)
        for pagina in range(1, math.ceil(total / POR_PAGINA) + 1):
            articulos = _articulos(BeautifulSoup(_pagina_listado(sesion, anio, pagina=pagina), "lxml"))
            vistas |= {_href(a) for a in articulos}
            _fusionar(articulos)
            if len(vistas) >= total:
                break
    if total is not None and len(vistas) < total:
        halladas = _buscar_ausentes(sesion, anio, list(registros.values()), total - len(vistas))
        for reg in halladas:
            vistas.add(urlsplit(reg.url).path)
            if omitir and reg.clave() in omitir:
                reg.d = None        # el índice ya tiene el resumen del listado, más completo que las palabras clave
            registros.setdefault(reg.clave(), reg)
    if total is not None and len(vistas) < total:
        INCOMPLETOS.add(anio)
        ausentes = _numeros_ausentes(list(registros.values()), anio, "resolucion")
        log.warning("%d: el contador dice %d y se han obtenido %d registros únicos (números de resolución ausentes: %s)",
                    anio, total, len(vistas), ausentes[:20])
    return list(registros.values())


def _href(art) -> str:
    a = next((a for a in art.find_all("a", href=True) if "/cercador-resolucions/resolucio/" in a["href"]), None)
    return urlsplit(a["href"]).path if a else str(id(art))


def _leer_tramo(sesion: Sesion, anio: int, ini: date, fin: date) -> list:
    """Artículos fechados en [ini, fin]. Si la búsqueda da error se parte por la mitad; en un solo día, se junta lo
    que devuelven las búsquedas de pocos resultados, que se salvan cuando la ficha rota no entra en ellas."""
    def pedir(**kw):
        soup = BeautifulSoup(_pagina_listado(sesion, anio, ini=f"{ini:%d/%m/%Y}", fin=f"{fin:%d/%m/%Y}", **kw), "lxml")
        return _contador(soup), list(_articulos(soup))

    total, arts = pedir(rows=ROWS_MAX)
    if total is not None and len({_href(a) for a in arts}) >= total:
        return arts
    if ini < fin:
        mitad = ini + (fin - ini) // 2
        return _leer_tramo(sesion, anio, ini, mitad) + _leer_tramo(sesion, anio, mitad + timedelta(days=1), fin)
    total, mas = pedir()
    arts += mas
    for pagina in range(2, math.ceil((total or 0) / POR_PAGINA) + 1):
        arts += pedir(pagina=pagina)[1]
    # `rows` admite cualquier tamaño: el mayor que no da error enseña todas las anteriores a la ficha rota
    for rows in range(1 if total is None else POR_PAGINA + 1, min(total or 40, 40) + 1):
        _, mas = pedir(rows=rows)
        if not mas:
            break
        arts += mas
    return arts


_MESES = ["de-gener", "de-febrer", "de-marc", "dabril", "de-maig", "de-juny", "de-juliol", "dagost", "de-setembre",
          "doctubre", "de-novembre", "de-desembre"]
MAX_FICHAS_AUSENTES = 300
INCOMPLETOS: set[int] = set()     # años cuya última lectura no llegó al contador: el índice conserva lo que ya tenía


def _numeros_ausentes(registros: list[Registro], anio: int, k: str, margen: int = 0) -> list[int]:
    """Huecos en la numeración del año, más los `margen` números siguientes al último."""
    nums = {int(r.n.split("/")[0]) for r in registros if r.k == k and r.n.endswith(f"/{anio}")}
    return [i for i in range(1, max(nums) + margen + 1) if i not in nums] if nums else []


def _urls_posibles(k: str, num: int, dia: date) -> list[str]:
    """Direcciones que da el tribunal a la ficha: «Resolucio-num.-461-2026-de-18-de-novembre», «…-d11-de-juny»."""
    base = f"{BASE}/ca/contacte/tccsp/cercador-resolucions/resolucio/{'Acord' if k == 'acuerdo' else 'Resolucio'}-num."
    nums = [str(num)] + ([f"{num:03d}"] if num < 100 else [])      # a principios de 2023: «num.-001-2023»
    d, mes = dia.day, _MESES[dia.month - 1]
    dias = [f"d{d}" if d in (1, 11) else f"de-{d}"] + ([f"de-{d:02d}"] if d < 10 else [])
    return [f"{base}-{n}-{dia.year}-{x}-{mes}" for n in nums for x in dias]


def _buscar_ausentes(sesion: Sesion, anio: int, registros: list[Registro], faltan: int) -> list[Registro]:
    """Fichas que el buscador no enseña pero que existen: se prueba la dirección de cada número que falta con las
    fechas de las resoluciones de número vecino. Para al completar `faltan` o agotar MAX_FICHAS_AUSENTES."""
    if not hasattr(sesion, "s"):    # sesiones de prueba sin HTTP
        return []
    halladas: list[Registro] = []
    pruebas = 0
    for k in ("resolucion", "acuerdo"):
        fechas = {int(r.n.split("/")[0]): r.f for r in registros if r.k == k and r.f and r.n.endswith(f"/{anio}")}
        todas = sorted({r.f for r in registros if r.f and r.f[:4] == str(anio)})
        for num in _numeros_ausentes(registros, anio, k, min(faltan, 5)):
            antes = next((fechas[i] for i in range(num - 1, 0, -1) if i in fechas), todas[0])
            despues = next((fechas[i] for i in range(num + 1, max(fechas) + 1) if i in fechas), todas[-1])
            candidatas = [f for f in todas if antes <= f <= despues] or [antes]
            # primero las dos fechas vecinas; los acuerdos son pocos y pueden tener muchas fechas en medio
            candidatas = list(dict.fromkeys([candidatas[0], candidatas[-1]] + candidatas))[:12]
            for url in (u for f in candidatas for u in _urls_posibles(k, num, date.fromisoformat(f))):
                if len(halladas) >= faltan or pruebas >= MAX_FICHAS_AUSENTES:
                    break
                pruebas += 1
                reg = _registro_de_ficha(sesion, url, k, num, anio)
                if reg:
                    halladas.append(reg)
                    break
    log.info("%d: fichas que el buscador no enseña, recuperadas por su dirección (%d pruebas): %s",
             anio, pruebas, [(r.k, r.n) for r in halladas])
    return halladas


def _registro_de_ficha(sesion: Sesion, url: str, k: str, num: int, anio: int) -> Optional[Registro]:
    """Registro a partir de la ficha, o None si no existe o no es la del número buscado."""
    global _peticiones
    _peticiones += 1
    sesion._espera()
    try:
        r = sesion.s.get(url, timeout=TIMEOUT)
    except requests.RequestException as e:
        log.info("ficha %s: %s", url, e)
        return None
    if r.status_code != 200:
        return None
    r.encoding = "utf-8"
    soup = BeautifulSoup(r.text, "lxml")
    titulo = limpiar(soup.title.get_text()) if soup.title else ""
    m = re.search(r"(Resoluci[oó]|Acord)\s+n[uú]m\.?\s*0*(\d+)\s*/+\s*(\d{4}),?\s*(.*?)(?:\s*\.\s*Contractaci|$)", titulo or "", re.I)
    if not m or (int(m.group(2)), int(m.group(3))) != (num, anio) or (m.group(1).lower() == "acord") != (k == "acuerdo"):
        return None
    reg = Registro(t=TRIBUNAL["id"], n=f"{num}/{anio}", k=k, url=url)
    detalle = soup.find("div", id="detall") or soup
    f = re.search(r"\b(\d{1,2}/\d{1,2}/%d)\b" % anio, detalle.get_text(" "))
    reg.f = fecha_iso(f.group(1)) if f else fecha_iso(f"{m.group(4)} de {anio}")
    reg.d = _valor_tras(detalle, "Paraula/es clau:")
    _volcar_ficha(reg, soup)
    return reg


# ---------------------------------------------------------------- ficha

def _valor_tras(soup: BeautifulSoup, etiqueta: str) -> Optional[str]:
    """Texto del <p> que contiene <strong>etiqueta</strong>, sin la etiqueta."""
    st = soup.find("strong", string=re.compile(re.escape(etiqueta), re.I))
    if not st or not st.parent:
        return None
    txt = limpiar(st.parent.get_text(" ")) or ""
    txt = re.sub(r"^.*?" + re.escape(etiqueta.rstrip(":")) + r"\s*:?\s*", "", txt, count=1, flags=re.I)
    return limpiar(txt)


def _clasificar_claves(claves: Optional[str]):
    """«Serveis. Estimació. Exclusió. Desert.» → (c, a)."""
    if not claves:
        return None, None
    partes = [sin_acentos(p.strip().lower()) for p in re.split(r"[.;,]", claves) if p.strip()]
    c = None
    actos = []
    for p in partes:
        if c is None and p in _CONTRATOS:
            c = _CONTRATOS[p]
            continue
        for patron, nombre in _ACTOS:
            if p == patron or p.startswith(patron + " "):
                if nombre not in actos:
                    actos.append(nombre)
                break
    return c, (", ".join(actos) or None)


def _completar_con_ficha(sesion: Sesion, reg: Registro) -> None:
    _volcar_ficha(reg, BeautifulSoup(_get(sesion, reg.url), "lxml"))


def _volcar_ficha(reg: Registro, soup: BeautifulSoup) -> None:
    detalle = soup.find("div", id="detall") or soup

    sentit = _valor_tras(detalle, "Sentit de la resolució:")
    if sentit:
        reg.s = sentit
    admin = _valor_tras(detalle, "Administració reclamada:")
    if admin:
        reg.o = admin
    claves = _valor_tras(detalle, "Paraula/es clau:")
    c, a = _clasificar_claves(claves)
    reg.c = reg.c or c
    reg.a = reg.a or a

    texto = detalle.get_text(" ")
    m = re.search(r"\(\s*recurs\s+(N-\d{4}-\d{1,5})\s*\)", texto) or re.search(r"\b(N-\d{4}-\d{3,5})\b", texto)
    if m:
        reg.r = m.group(1)

    if not reg.pdf:
        a_pdf = detalle.find("a", href=re.compile(r"\.pdf$", re.I))
        if a_pdf:
            reg.pdf = absoluta(BASE, a_pdf["href"])


def _sin_ficha(anio: int) -> list[Registro]:
    """Resoluciones del año con PDF en el servidor del tribunal pero sin ficha en su buscador (cataluna_sin_ficha.tsv)."""
    out = []
    for linea in RUTA_SIN_FICHA.read_text(encoding="utf-8").splitlines():
        if linea and not linea.startswith("#"):
            campos = dict(zip(("n", "f", "r", "s", "o", "a", "c", "d", "pdf"), (x or None for x in linea.split("\t"))))
            if campos["n"].endswith(f"/{anio}"):
                out.append(Registro(t=TRIBUNAL["id"], **campos))
    return out


def fusionar(viejo: dict, nuevo: dict) -> dict:
    """Registro ya indexado (`viejo`) refrescado con el listado. Se conservan el PDF y, si la ficha no se ha vuelto a
    abrir (`nuevo` sin recurso), el sentido que dio la ficha: el del listado es aproximado («Estimació»)."""
    r = {**viejo, **nuevo}
    if viejo.get("pdf"):
        r["pdf"] = viejo["pdf"]
    if viejo.get("s") and not nuevo.get("r"):
        r["s"] = viejo["s"]
    return r


# ---------------------------------------------------------------- interfaz

def listar(anio: int, sesion: Optional[Sesion] = None, fichas: bool = True, omitir=None) -> list[Registro]:
    """Devuelve TODAS las resoluciones y acuerdos del año.

    ``fichas=True`` (por defecto) abre la ficha HTML de cada registro para rellenar r, o, s, c y a
    (1 petición por registro). Con ``fichas=False`` solo se consulta el listado (n, f, d, s aproximado, pdf, url).
    """
    sesion = sesion or Sesion(encoding="utf-8")
    registros = _listado(sesion, anio, omitir)
    if fichas:
        for i, reg in enumerate(registros, 1):
            if not reg.url or reg.r or ya_indexada(omitir, reg):
                continue
            try:
                _completar_con_ficha(sesion, reg)
            except Exception as e:  # noqa: BLE001 - una ficha caída no debe tirar el año entero
                log.warning("ficha %s no disponible: %s", reg.url, e)
            if i % 50 == 0:
                log.info("%d: %d/%d fichas", anio, i, len(registros))
    if registros:
        claves = {r.clave() for r in registros}
        registros += [r for r in _sin_ficha(anio) if r.clave() not in claves]
    registros.sort(key=lambda r: (r.k or "resolucion", int(r.n.split("/")[0]) if r.n.split("/")[0].isdigit() else 0))
    return registros


if __name__ == "__main__":
    import time
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    sin_fichas = "--sin-fichas" in sys.argv
    anio = int(args[0]) if args else 2024
    t0 = time.monotonic()
    regs = listar(anio, fichas=not sin_fichas)
    dt = time.monotonic() - t0
    print(f"{TRIBUNAL['siglas']} {anio}: {len(regs)} registros, {_peticiones} peticiones, {dt:.0f} s"
          + (" (solo listado)" if sin_fichas else ""))
    for r in regs[:3]:
        print(" ", r.limpio())
    if len(regs) > 6:
        print("  ...")
    for r in regs[-3:]:
        print(" ", r.limpio())
    if regs:
        n = len(regs)
        print(f"con pdf: {sum(1 for r in regs if r.pdf) * 100 / n:.1f} %  con fecha: {sum(1 for r in regs if r.f) * 100 / n:.1f} %  "
              f"con recurso: {sum(1 for r in regs if r.r) * 100 / n:.1f} %  con órgano: {sum(1 for r in regs if r.o) * 100 / n:.1f} %  "
              f"con sentido: {sum(1 for r in regs if r.s) * 100 / n:.1f} %  con descripción: {sum(1 for r in regs if r.d) * 100 / n:.1f} %  "
              f"acuerdos: {sum(1 for r in regs if r.k == 'acuerdo')}")
    claves: dict[str, int] = {}
    for r in regs:
        claves[r.clave()] = claves.get(r.clave(), 0) + 1
    repetidas = {k: v for k, v in claves.items() if v > 1}
    print("claves repetidas:", repetidas or "ninguna")
