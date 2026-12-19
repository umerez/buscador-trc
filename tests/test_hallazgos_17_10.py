"""Pruebas de las correcciones del 17/10/2026 (Madrid, Andalucía, Cataluña) con servidores simulados.

Ejecutar: python3 -m pytest tests   (o python3 -m unittest discover tests)
"""
import logging
import random
import unittest
from datetime import date, datetime, timedelta

import json
import tempfile
from pathlib import Path

from scrapers import andalucia, cataluna, madrid, tacrc
from scrapers.base import Registro


# ---------------------------------------------------------------- Madrid: paginación de orden inestable

class SesionMadridFalsa:
    """Imita el buscador del TACP (portal nuevo, desde el 15/12/2026): `items_per_page` filas por página y, entre
    resoluciones con la misma fecha, un orden distinto en cada petición (lo que hacía que se repitieran unas filas
    y se saltaran otras en el portal antiguo)."""

    def __init__(self, items, semilla=1):
        self.items = items          # [(número, fecha)]
        self.rng = random.Random(semilla)
        self.peticiones = 0

    def texto(self, url, params=None, **kw):
        self.peticiones += 1
        ini = date.fromisoformat(params["fecha[min]"])
        fin = date.fromisoformat(params["fecha[max]"])
        por_pagina = int(params["items_per_page"])
        pagina = int(params["page"])
        sel = [it for it in self.items if ini <= it[1] <= fin]
        if not sel:
            return "<html><body><p>No hay resultados para la búsqueda actual en este portal.</p></body></html>"
        self.rng.shuffle(sel)
        sel.sort(key=lambda it: it[1], reverse=True)       # sort estable: los empates quedan barajados
        filas = sel[pagina * por_pagina:(pagina + 1) * por_pagina]
        arts = "".join(
            f'<div class="views-row"><article class="resolution search-result buscador-resoluciones-result">'
            f'<h2 class="buscador-resoluciones-result__number"><a href="/info/tacp/resolucion/{n}2026">{n}/2026</a></h2>'
            f'<p class="buscador-resoluciones-result__date">Fecha: <time datetime="{f.isoformat()}T12:00:00Z">{f:%d/%m/%Y}</time></p>'
            f'<div class="buscador-resoluciones-result__summary">Resumen {n}</div>'
            f'<p class="buscador-resoluciones-result__document"><a class="buscador-resoluciones-result__link" '
            f'href="/info/docs/2026/Resoluci%C3%B3n%20{n}-2026.pdf?VersionId=abc">PDF</a></p></article></div>'
            for n, f in filas)
        return (f'<html><body><div>{pagina * por_pagina + 1} - {pagina * por_pagina + len(filas)} de {len(sel)} resultados</div>'
                f'{arts}</body></html>')


def _items_madrid(total=508, semilla=7):
    rng = random.Random(semilla)
    dias, d = [], date(2026, 1, 8)
    while len(dias) < 120:
        if d.weekday() < 5:
            dias.append(d)
        d += timedelta(days=1)
    items = []
    for n in range(1, total + 1):
        items.append((n, dias[min(int(n / total * 119 + rng.choice([0, 0, 1])), 119)]))
    return items


class TestMadridRangos(unittest.TestCase):
    def test_lee_todo_aunque_el_orden_sea_inestable(self):
        items = _items_madrid()
        # hay días con muchas resoluciones el mismo día (el caso real llega a 26)
        mayor = max(sum(1 for _, f in items if f == d) for d in {f for _, f in items})
        self.assertGreaterEqual(mayor, 6)
        ses = SesionMadridFalsa(items)
        regs = madrid.listar(2026, ses, fichas=False)
        self.assertEqual(len({r.clave() for r in regs}), 508)
        self.assertEqual(len(regs), 508)

    def test_sin_resultados(self):
        self.assertEqual(madrid.listar(2026, SesionMadridFalsa([]), fichas=False), [])

    def test_dia_que_no_se_puede_completar_se_avisa(self):
        items = _items_madrid(40)
        items.append(items[0])  # misma resolución dos veces el mismo día: el contador cuenta 41 y las claves son 40
        with self.assertLogs("scrapers.madrid", level="WARNING") as cm:
            regs = madrid.listar(2026, SesionMadridFalsa(items), fichas=False)
        self.assertEqual(len(regs), 40)
        self.assertTrue(any("contador" in m for m in cm.output))


# ---------------------------------------------------------------- Andalucía: duplicados con título mal tecleado

def _reg(n, r, pdf, f="2026-06-19"):
    return Registro(t="andalucia", n=n, f=f, r=r,
                    pdf=f"https://www.juntadeandalucia.es/sites/default/files/2026-06/{pdf}")


class TestAndaluciaDuplicados(unittest.TestCase):
    def test_gana_la_fila_cuyo_pdf_cuadra(self):
        # 401/2026: una fila cuadra con su PDF y otra, con el mismo título, enlaza al PDF de la 396 (título mal tecleado):
        # la buena conserva el 401 y la otra pasa a ser la 396, que estaba ausente del listado
        mala = _reg("401/2026", "368/2026", "Resoluci%C3%B3n_396_2026_Recurso_368_2026.pdf")
        buena = _reg("401/2026", "353/2026", "Resoluci%C3%B3n_401_2026_Recurso_353_2026.pdf", f="2026-06-18")
        for orden in ([mala, buena], [buena, mala]):
            out = {r.n: r for r in andalucia._deduplicar(list(orden), 2026)}
            self.assertEqual(sorted(out), ["396/2026", "401/2026"])
            self.assertIn("401_2026_Recurso_353", out["401/2026"].pdf)

    def test_mismo_recurso_con_un_pdf_que_no_cuadra_se_queda_con_el_que_cuadra(self):
        mala = _reg("401/2026", "353/2026", "Resoluci%C3%B3n_396_2026_Recurso_368_2026.pdf")
        buena = _reg("401/2026", "353/2026", "Resoluci%C3%B3n_401_2026_Recurso_353_2026.pdf", f="2026-06-18")
        for orden in ([mala, buena], [buena, mala]):
            out = andalucia._deduplicar(list(orden), 2026)
            self.assertTrue(all("401_2026_Recurso_353" in r.pdf for r in out if r.n == "401/2026"))

    def test_titulo_equivocado_se_reubica_si_su_numero_esta_libre(self):
        a = _reg("369/2026", "332/2026", "Resoluci%C3%B3n_369_2026_Recurso_332_2026.pdf")
        b = _reg("369/2026", "368/2026", "Resoluci%C3%B3n_396_2026_Recurso_368_2026.pdf")
        out = andalucia._deduplicar([a, b], 2026)
        self.assertEqual(sorted(r.n for r in out), ["369/2026", "396/2026"])
        self.assertEqual(len({r.clave() for r in out}), 2)

    def test_sin_arreglo_no_deja_claves_repetidas_y_avisa(self):
        a = _reg("589/2026", "590/2026", "Resoluci%C3%B3n_589_2026_Recurso_590_2026_0.pdf")
        b = _reg("589/2026", "577/2026", "Resoluci%C3%B3n_589_2026_Recurso_577_2026.pdf")
        with self.assertLogs("scrapers.andalucia", level="WARNING") as cm:
            out = andalucia._deduplicar([a, b], 2026)
        self.assertEqual(len(out), 1)
        self.assertTrue(any("589/2026" in m and "descarta" in m for m in cm.output))

    def test_resubidas_conservan_la_de_fecha_mas_reciente(self):
        a = _reg("63/2026", "19/2026", "Resoluci%C3%B3n_63_2026_Recurso_19_2026.pdf", f="2026-02-10")
        b = _reg("63/2026", "19/2026", "Resoluci%C3%B3n_63_2026_Recurso_19_2026_0.pdf", f="2026-02-12")
        out = andalucia._deduplicar([a, b], 2026)
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0].pdf.endswith("_0.pdf"))


# ---------------------------------------------------------------- Cataluña: relectura mes a mes

def _articulo(n, f):
    return (f'<article class="llistat_cerca_avancada"><a title="Resolució núm. {n}/2026, de {f.day} de març" '
            f'href="/ca/contacte/tccsp/cercador-resolucions/resolucio/r{n}">x</a>'
            f'<a href="/.content/contacte/tccsp/resolucions/2026/resolucio-num-{n}-2026.pdf">pdf</a>'
            f'<span>{f:%d/%m/%Y}</span><div class="descripcio">Estimació. Algo.</div></article>')


class SesionCatalunaFalsa:
    """El año entero devuelve 10 resoluciones menos de las que declara; por meses salen todas."""

    def __init__(self, n=40):
        self.items = [(i, date(2026, 1 + (i - 1) * 12 // n, 15)) for i in range(1, n + 1)]
        self.ocultas = {i for i, _ in self.items[:10]}

    def texto(self, url, params=None, **kw):
        ini = datetime.strptime(params["datainf"], "%d/%m/%Y").date()
        fin = datetime.strptime(params["datasup"], "%d/%m/%Y").date()
        sel = [(i, f) for i, f in self.items if ini <= f <= fin]
        anual = (fin - ini).days > 200
        visibles = [(i, f) for i, f in sel if not (anual and i in self.ocultas)]
        if "page74bdffe4-cd83-11ea-a60c-005056924a59" in params:
            visibles = []          # la paginación clásica tampoco los devuelve
        return (f'<html><body><p class="txt_result">S\'han trobat <span>{len(sel)}</span> resultats</p>'
                + "".join(_articulo(i, f) for i, f in visibles) + "</body></html>")


class TestCatalunaMeses(unittest.TestCase):
    def test_relee_mes_a_mes_si_el_contador_no_cuadra(self):
        regs = cataluna._listado(SesionCatalunaFalsa(), 2026)
        self.assertEqual(len(regs), 40)


# ---------------------------------------------------------------- Andalucía: rectificaciones e incidentes con título de resolución

def _li(titulo, pdf, recurso, fecha="2026-07-03"):
    return (f'<li><div class="views-field-title"><a href="https://www.juntadeandalucia.es/sites/default/files/2026-07/{pdf}">{titulo}</a></div>'
            f'<div class="views-field-field-res-num-fecha-fecha"><time datetime="{fecha}T00:00:00Z">x</time></div>'
            f'<div class="views-field-field-expediente-oc"><div class="field-content">Recurso {recurso}</div></div>'
            f'<div class="views-field-field-observaciones"><div class="field-content">Texto.</div></div></li>')


class TestAndaluciaSecundarios(unittest.TestCase):
    def test_rectificacion_e_incidente_no_pisan_a_la_resolucion(self):
        html = ('<div class="view-header">4 recursos disponibles</div><div class="view-content"><ul>'
                + _li("Resolución 18/2026", "Resoluci%C3%B3n_18_2026_Recurso_3_2026.pdf", "3/2026")
                + _li("Resolución 18/2026", "Resoluci%C3%B3n%20Rectificacion_18_2026_%28Resoluci%C3%B3n_446_2026_Recurso_427_2026%29.pdf", "427/2026")
                + _li("Resolución 11/2026", "Resoluci%C3%B3n_11_2026_Recurso_6_2026.pdf", "6/2026")
                + _li("Resolución 11/2026", "INCIDENTE%20EJECUCION_11_2026_Resoluci%C3%B3n_503_2026_Recurso_463_2026.pdf", "463/2026")
                + '</ul></div>')
        filas, _ = andalucia._parsear_pagina(html, 2026)
        out = andalucia._deduplicar(filas, 2026)
        claves = sorted(r.clave() for r in out)
        self.assertEqual(claves, ["andalucia|incidente|11/2026", "andalucia|rectificacion|18/2026",
                                  "andalucia|resolucion|11/2026", "andalucia|resolucion|18/2026"])
        rect = next(r for r in out if r.k == "rectificacion")
        self.assertTrue(rect.d.startswith("Rectificación de la Resolución 446/2026."))
        inc = next(r for r in out if r.k == "incidente")
        self.assertTrue(inc.d.startswith("Incidente de ejecución de la Resolución 503/2026."))

    def test_incidente_cuyo_numero_va_detras_no_se_reclasifica(self):
        # «Resolucion_546_23_Incidente_Ejecucion_5_23…» es la resolución 546 con su incidente en el mismo PDF
        self.assertIsNone(andalucia._secundario("https://x/Resolucion_546_23_Incidente_Ejecucion_5_23_Recurso_266_23.pdf"))
        self.assertIsNone(andalucia._secundario("https://x/Resolucion_433_2025_y_Resoluci%C3%B3n_Aclaraci%C3%B3n_20_2025.pdf"))

    def test_mismo_pdf_con_recurso_mal_tecleado_es_la_misma_fila(self):
        a = _reg("589/2026", "590/2026", "Resoluci%C3%B3n_589_2026_Recurso_590_2026_0.pdf")
        b = _reg("589/2026", "589/2026", "Resoluci%C3%B3n_589_2026_Recurso_590_2026.pdf")
        with self.assertNoLogs("scrapers.andalucia", level="WARNING"):
            out = andalucia._deduplicar([a, b], 2026)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].r, "590/2026")


# ---------------------------------------------------------------- Madrid: dos filas con el mismo título

class TestMadridColision(unittest.TestCase):
    def test_numero_repetido_con_otra_ficha_se_guarda_con_el_numero_de_su_ficha(self):
        ac = {}
        madrid._anadir(ac, Registro(t="madrid", n="93/2026", f="2026-01-15", url="https://www.comunidad.madrid/info/tacp/resolucion/932026"))
        madrid._anadir(ac, Registro(t="madrid", n="93/2026", f="2026-01-15", url="https://www.comunidad.madrid/info/tacp/resolucion/942026"))
        madrid._anadir(ac, Registro(t="madrid", n="93/2026", f="2026-01-15", url="https://www.comunidad.madrid/info/tacp/resolucion/932026"))
        self.assertEqual(sorted(ac), ["madrid|resolucion|93/2026", "madrid|resolucion|94/2026"])

    def test_n_de_url(self):
        self.assertEqual(madrid._n_de_url("https://x/tacp/resolucion/1222026"), "122/2026")
        self.assertEqual(madrid._n_de_url("https://x/tacp/resolucion/202026"), "20/2026")
        self.assertIsNone(madrid._n_de_url(None))


# ---------------------------------------------------------------- TACRC: el índice solo crece

class TestTacrcSoloCrece(unittest.TestCase):
    def test_conserva_lo_guardado_si_hoy_no_sale(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "tacrc.json"
            ruta.write_text(json.dumps([{"t": "tacrc", "n": "5/2026", "f": "2026-01-20", "pdf": "https://x/5.pdf"},
                                        {"t": "tacrc", "n": "9/2025", "pdf": "https://x/9.pdf"}]), encoding="utf-8")
            antes, antes_todos = tacrc.RUTA_GUARDADO, tacrc._todos
            tacrc.RUTA_GUARDADO = ruta
            tacrc._todos = lambda sesion: [Registro(t="tacrc", n="7/2026", pdf="https://x/7.pdf")]
            try:
                regs = tacrc.listar(2026)
            finally:
                tacrc.RUTA_GUARDADO, tacrc._todos = antes, antes_todos
        self.assertEqual([r.n for r in regs], ["5/2026", "7/2026"])


if __name__ == "__main__":
    unittest.main()
