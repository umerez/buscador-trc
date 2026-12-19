"""Pruebas del scraper de Madrid sobre el portal nuevo de comunidad.madrid (migración detectada el 19/12/2026).

Los fragmentos de HTML están copiados (y recortados) de las páginas reales del 19/12/2026.

Ejecutar: python3 -m pytest tests   (o python3 -m unittest discover tests)
"""
import json
import unittest

from scrapers import madrid
from scrapers.base import Registro

LISTADO = """
<html><body>
<div class="view-header">1 - 10 de 6075 resultados</div>
<div class="views-row">
 <article about="/info/tacp/resolucion/6332026" class="resolution search-result buscador-resoluciones-result">
  <h2 class="buscador-resoluciones-result__number"><a href="/info/tacp/resolucion/6332026"> 633/2026 </a></h2>
  <p class="buscador-resoluciones-result__date">Fecha: <time datetime="2026-12-11T12:00:00Z">11/12/2026</time></p>
  <div class="buscador-resoluciones-result__summary">Recurso contra la adjudicación de un contrato de plataforma
   de cursos de formación online a una oferta incursa en presunción de anormalidad.</div>
  <p class="buscador-resoluciones-result__document">
   <a class="buscador-resoluciones-result__link" href="/info/docs/2026/Resoluci%C3%B3n%20633-2026%20Expediente%20610-2026.pdf?VersionId=A2i8_Bu4UVqoaayrYjSihg6o7TIbjoZJ" rel="noopener" target="_blank">
    <span class="buscador-resoluciones-result__link-text">Resolución 633-2026 — Expediente 610-2026</span>
    <span class="buscador-resoluciones-result__meta">[PDF - 225 kB]</span></a></p>
 </article>
</div>
</body></html>
"""

VACIO = "<html><body><p>No hay resultados para la búsqueda actual en este portal.</p></body></html>"

FICHA = """
<html><body><main>
<article about="/info/tacp/resolucion/0932025" class="node-resolution--full resolution full clearfix">
 <div class="node-resolution__content content">
  <div class="node-resolution__context">
   <p class="node-resolution__date"><span>Fecha:</span> <time datetime="2025-03-06T12:00:00+00:00">06/03/2025</time></p>
  </div>
  <div class="node-resolution__body"><div class="field field--name-field-text"><p>Aptitud para contratar. Solvencia técnica.</p></div></div>
  <dl class="node-resolution__metadata">
   <div class="node-resolution__metadata-row"><dt>Nº de expediente</dt><dd><div class="field--item">051/2025</div></dd></div>
   <div class="node-resolution__metadata-row"><dt>Tipo de contrato</dt><dd><a href="/info/tacp/resoluciones?tipo_contrato=3307">Otros</a></dd></div>
   <div class="node-resolution__metadata-row"><dt>Tipo de resolución</dt><dd><a href="/info/tacp/resoluciones?sentido=3316">Desestimatoria</a></dd></div>
   <div class="node-resolution__metadata-row"><dt>Acto recurrido</dt><dd><a href="/info/tacp/resoluciones?acto_recurrido=3290">Actos de trámite cualificados-Exclusión</a></dd></div>
   <div class="node-resolution__metadata-row"><dt>Procedencia</dt><dd><a href="/info/tacp/resoluciones?tipo_organo=3313">Municipios/Entidades Locales</a></dd></div>
  </dl>
  <div class="node-resolution__download">
   <a class="node-resolution__download-link" download="" href="/info/docs/documents/resolucion_093-2025_expediente_051-2025.pdf?VersionId=Wbn8g2xmX8u51UNPxR3eMfZNUHgPXZsB"><span>Descargar PDF de la resolución</span></a>
  </div>
 </div>
</article>
</main></body></html>
"""


class SesionFicha:
    """Sesión mínima para `_completar`: devuelve siempre la misma ficha."""

    encoding = None

    def __init__(self, html):
        self.html = html

        class _S:
            def get(_self, url, timeout=None):
                class _R:
                    status_code = 200
                    text = html
                    encoding = None
                return _R()

        self.s = _S()

    def _espera(self):
        pass

    def texto(self, url, **kw):
        return self.html


class TestListadoNuevo(unittest.TestCase):
    def test_fila(self):
        soup = madrid._sopa(LISTADO)
        filas = madrid._filas(soup)
        self.assertEqual(len(filas), 1)
        reg = madrid._fila(filas[0], 2026)
        self.assertEqual(reg.n, "633/2026")
        self.assertEqual(reg.f, "2026-12-11")
        self.assertEqual(reg.url, "https://www.comunidad.madrid/info/tacp/resolucion/6332026")
        self.assertEqual(reg.pdf, "https://www.comunidad.madrid/info/docs/2026/Resoluci%C3%B3n%20633-2026%20Expediente%20610-2026.pdf")
        self.assertTrue(reg.d.startswith("Recurso contra la adjudicación"))

    def test_total(self):
        self.assertEqual(madrid._total(madrid._sopa(LISTADO)), 6075)
        self.assertEqual(madrid._total(madrid._sopa(VACIO)), 0)
        self.assertEqual(madrid._filas(madrid._sopa(VACIO)), [])

    def test_parametros_del_formulario_nuevo(self):
        visto = {}

        class S:
            def texto(self, url, params=None, **kw):
                visto.update(url=url, params=params)
                return VACIO

        madrid._pagina(S(), 2026, 0)
        self.assertEqual(visto["url"], "https://www.comunidad.madrid/info/tacp/resoluciones")
        self.assertEqual(visto["params"], {"fecha[min]": "2026-01-01", "fecha[max]": "2026-12-31",
                                           "items_per_page": 50, "page": 0})


class TestFichaNueva(unittest.TestCase):
    def test_completar(self):
        reg = Registro(t="madrid", n="93/2025", url="https://www.comunidad.madrid/info/tacp/resolucion/0932025")
        self.assertTrue(madrid._completar(reg, SesionFicha(FICHA)))
        self.assertEqual(reg.r, "51/2025")
        self.assertEqual(reg.s, "Desestimatoria")
        self.assertEqual(reg.c, "Otros")
        self.assertEqual(reg.a, "Actos de trámite cualificados-Exclusión")
        self.assertEqual(reg.o, "Municipios/Entidades Locales")
        self.assertEqual(reg.f, "2025-03-06")
        self.assertEqual(reg.d, "Aptitud para contratar. Solvencia técnica.")
        self.assertEqual(reg.pdf, "https://www.comunidad.madrid/info/docs/documents/resolucion_093-2025_expediente_051-2025.pdf")


class TestFusionar(unittest.TestCase):
    VIEJO = {"t": "madrid", "n": "93/2025", "f": "2025-03-06", "r": "51/2025", "s": "Desestimatoria",
             "o": "Municipios/Entidades Locales", "a": "Actos de trámite cualificados-Exclusión", "c": "Otros",
             "d": "Aptitud para contratar. Solvencia técnica. (Objeto: TICs)",
             "pdf": "https://www.comunidad.madrid/tacp/sites/default/files/resolucion_093-2025_expediente_051-2025.pdf",
             "url": "https://www.comunidad.madrid/tacp/resolucion/0932025"}

    def test_manda_el_listado_y_se_conservan_campos_de_ficha_y_objeto(self):
        nuevo = {"t": "madrid", "n": "93/2025", "f": "2025-03-06", "d": "Aptitud para contratar. Solvencia técnica.",
                 "pdf": "https://www.comunidad.madrid/info/docs/documents/resolucion_093-2025_expediente_051-2025.pdf",
                 "url": "https://www.comunidad.madrid/info/tacp/resolucion/0932025"}
        r = madrid.fusionar(self.VIEJO, nuevo)
        self.assertEqual(r["pdf"], nuevo["pdf"])
        self.assertEqual(r["url"], nuevo["url"])
        self.assertEqual(r["d"], "Aptitud para contratar. Solvencia técnica. (Objeto: TICs)")
        for campo in ("r", "s", "o", "a", "c"):
            self.assertEqual(r[campo], self.VIEJO[campo])

    def test_sin_pdf_en_el_listado_se_queda_el_antiguo(self):
        viejo = {**self.VIEJO, "pdf": "https://www.comunidad.madrid/info/docs/documents/resolucion_093-2025_expediente_051-2025.pdf"}
        nuevo = {"t": "madrid", "n": "93/2025", "d": "Otro resumen"}
        r = madrid.fusionar(viejo, nuevo)
        self.assertEqual(r["pdf"], viejo["pdf"])
        self.assertEqual(r["d"], "Otro resumen (Objeto: TICs)")


    def test_pdf_del_portal_antiguo_no_se_conserva(self):
        viejo = {"t": "madrid", "n": "198/2026", "pdf": "https://www.comunidad.madrid/tacp/file/8436/download?token=2pv4DxPr"}
        r = madrid.fusionar(viejo, {"t": "madrid", "n": "198/2026", "url": "https://www.comunidad.madrid/info/tacp/resolucion/1982026"})
        self.assertNotIn("pdf", r)


class ModuloFalso:
    """Tribunal simulado para `construir_indice.actualizar_tribunal`."""

    TRIBUNAL = {"id": "madrid", "desde": 2020}

    def __init__(self, por_anio):
        self.por_anio = por_anio

    def listar(self, anio, sesion=None, omitir=None):
        return [Registro(**r) for r in self.por_anio.get(anio, [])]


class TestFilasDeOtroAnio(unittest.TestCase):
    """Filas con el número de un año y la fecha de otro (p. ej. «309/2023» fechada en 2026 con el PDF de la
    309/2026) no deben pisar a la resolución auténtica de ese número."""

    def _pasar(self, existentes, por_anio, anios):
        import tempfile
        from pathlib import Path
        import construir_indice as ci
        with tempfile.TemporaryDirectory() as d:
            datos = Path(d)
            (datos / "madrid.json").write_text(json.dumps(existentes))
            antes = (ci.DATOS, ci.cargar_modulo)
            ci.DATOS, ci.cargar_modulo = datos, (lambda tid: ModuloFalso(por_anio))
            try:
                ci.actualizar_tribunal("madrid", anios, {})
            finally:
                ci.DATOS, ci.cargar_modulo = antes
            return {r["n"]: r for r in json.loads((datos / "madrid.json").read_text())}

    AUTENTICA = {"t": "madrid", "n": "309/2023", "f": "2023-08-10", "d": "Extemporaneidad",
                 "pdf": "https://www.comunidad.madrid/info/docs/documents/resolucion_309-2023.pdf"}
    ERRATA = {"t": "madrid", "n": "309/2023", "f": "2026-06-22", "d": "Lo que impugna la recurrente",
              "pdf": "https://www.comunidad.madrid/info/docs/documents/resolucion_309-2026_expediente_301_y_302-2026.pdf"}
    DE_2026 = {"t": "madrid", "n": "309/2026", "f": "2026-06-22", "d": "No considerándose el recurso especial",
               "pdf": "https://www.comunidad.madrid/info/docs/documents/resolucion_309-2026_expediente_301_y_302-2026.pdf"}

    def test_pasada_completa(self):
        out = self._pasar([], {2023: [self.AUTENTICA], 2026: [self.ERRATA, self.DE_2026]}, [2023, 2026])
        self.assertEqual(out["309/2023"]["f"], "2023-08-10")
        self.assertEqual(out["309/2023"]["d"], "Extemporaneidad")
        self.assertEqual(out["309/2026"]["d"], "No considerándose el recurso especial")

    def test_pasada_nocturna_del_anio_en_curso(self):
        out = self._pasar([self.AUTENTICA, self.DE_2026], {2026: [self.ERRATA, self.DE_2026]}, [2026])
        self.assertEqual(out["309/2023"]["d"], "Extemporaneidad")
        self.assertEqual(out["309/2026"]["d"], "No considerándose el recurso especial")

    def test_fila_con_titulo_de_otro_anio_y_pdf_propio_se_guarda_con_el_numero_del_pdf(self):
        autentica = {"t": "madrid", "n": "131/2025", "f": "2025-04-04", "d": "Presupuesto base de licitación",
                     "pdf": "https://www.comunidad.madrid/info/docs/documents/resolucion_131-2025_expediente_092-2025.pdf"}
        titulo_mal = {"t": "madrid", "n": "131/2025", "f": "2026-03-12", "d": "Oferta anormalmente baja",
                      "pdf": "https://www.comunidad.madrid/info/docs/documents/resolucion_131-2026_expediente_93-2026_.pdf"}
        out = self._pasar([], {2025: [autentica], 2026: [titulo_mal]}, [2025, 2026])
        self.assertEqual(out["131/2025"]["d"], "Presupuesto base de licitación")
        self.assertEqual(out["131/2026"]["d"], "Oferta anormalmente baja")

    def test_errata_sin_autentica_se_indexa(self):
        sola = {"t": "madrid", "n": "522/2025", "f": "2026-12-09", "d": "Acto de trámite no cualificado"}
        out = self._pasar([], {2026: [sola]}, [2026])
        self.assertIn("522/2025", out)


if __name__ == "__main__":
    unittest.main()
