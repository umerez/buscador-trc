"""Lagunas de Madrid, Cataluña y Castilla y León localizadas el 29/12/2026: fichas con el número o la fecha mal puestos
y fichas que el buscador del tribunal no enseña."""
import re
import unittest
from datetime import date

from construir_indice import sanear
from scrapers import cataluna, cyl, madrid
from scrapers.base import Registro, ya_indexada

DOCS = "https://www.comunidad.madrid/info/docs/documents/"
FICHA = "https://www.comunidad.madrid/info/tacp/resolucion/"


def _m(n, f, pdf, ficha):
    return Registro(t="madrid", n=n, f=f, pdf=pdf and DOCS + pdf, url=FICHA + ficha)


class TestMadridResolver(unittest.TestCase):
    def _numeros(self, *filas):
        return {r.n: r.url.rsplit("/", 1)[-1] for r in madrid._resolver(list(filas))}

    def test_titulo_con_el_numero_del_expediente(self):
        out = self._numeros(_m("161/2026", "2026-04-30", "resolucion_205-2026_expediente_161-2026_.pdf", "1612026-0"),
                            _m("161/2026", "2026-04-09", "resolucion_161-2026_expediente_112-2026.pdf", "1612026"))
        self.assertEqual(out, {"205/2026": "1612026-0", "161/2026": "1612026"})

    def test_repetida_con_el_numero_del_expediente_se_descarta(self):
        out = self._numeros(_m("396/2026", "2026-09-03", "resolucion_431-2026._expediente_396-2026.pdf", "3962026"),
                            _m("396/2026", "2026-07-30", "resolucion_396-2026_expediente_347-2026.pdf", "3962026-0"),
                            _m("431/2026", "2026-09-03", "resolucion_431-2026_expediente_396-2026.pdf", "4312026"))
        self.assertEqual(out, {"396/2026": "3962026-0", "431/2026": "4312026"})

    def test_titulo_de_otro_anio_y_de_otro_numero(self):
        self.assertEqual(self._numeros(_m("612/2021", "2022-01-13", "resolucion_022-2022.pdf", "6122021")),
                         {"22/2022": "6122021"})

    def test_errata_en_el_pdf_no_cambia_el_numero(self):
        out = self._numeros(_m("590/2026", "2026-11-19", "resolucion_590-2021_expediente_571-2026_.pdf", "5902026"),
                            _m("50/2026", "2026-02-02", "resolucion_051-2026.pdf", "0502026"))
        self.assertEqual(sorted(out), ["50/2026", "590/2026"])

    def test_dos_fichas_de_la_misma_gana_la_que_tiene_pdf(self):
        out = self._numeros(_m("198/2026", "2026-04-23", None, "1982026"),
                            _m("198/2026", "2026-04-23", "resolucion_198-2026_expediente_171-2026_.pdf", "1982026-0"))
        self.assertEqual(out, {"198/2026": "1982026-0"})

    def test_ficha_repetida_en_otra_direccion_no_inventa_un_numero(self):
        pdf = "Resoluci%C3%B3n%20616-2026%20Expediente%20579-2026.pdf"
        self.assertEqual(self._numeros(_m("616/2026", "2026-12-03", pdf, "6162026"), _m("616/2026", "2026-12-03", pdf, "6262026")),
                         {"616/2026": "6162026"})


class TestMadridAusentes(unittest.TestCase):
    def test_solo_vale_la_ficha_que_es_de_ese_numero(self):
        def ficha(titulo, pdf):
            return (f'<html><head><title>{titulo} | Comunidad de Madrid</title></head><body><p class="node-resolution__date">'
                    f'<time datetime="2020-04-16T12:00:00Z">x</time></p>'
                    f'<a class="node-resolution__download-link" href="/info/docs/documents/{pdf}">PDF</a></body></html>')
        fichas = {FICHA + "0022026": ficha("2/2026", "resolucion_002-2026_expediente_133-2026_.pdf"),
                  FICHA + "0032026": ficha("4/2026", "resolucion_004-2026.pdf")}
        antes = madrid._get_ficha
        madrid._get_ficha = lambda ses, url, avisar=True: fichas.get(url)
        try:
            regs = [Registro(t="madrid", n=f"{i}/2026", f="2026-04-16") for i in (1, 4, 6)]
            out = madrid._buscar_ausentes(None, 2026, regs, {})
        finally:
            madrid._get_ficha = antes
        self.assertEqual([r.n for r in out], ["2/2026"])


class TestCastillaYLeon(unittest.TestCase):
    def test_el_anio_es_el_de_la_carpeta(self):
        html = '<div id="cmBodyContentChildrens">' + "".join(
            f'<li class="cmContentItem"><a class="cmContentLink" href="/es/x/resoluciones/resoluciones-ano-{c}/{s}">Resolución</a></li>'
            for c, s in ((2021, "resolucion-196-2022"), (2021, "resolucion-195-2021"), (2021, "resolucion-45-2021-b375"),
                         (2021, "otra-cosa"))) + "</div>"
        items, _ = cyl._parsear_listado(html, 2021)
        antes = cyl._listado_anual, cyl._preparar_ssl
        cyl._listado_anual, cyl._preparar_ssl = (lambda a, s: items), (lambda s: None)
        try:
            regs = cyl.listar(2021, object(), fichas=False)
        finally:
            cyl._listado_anual, cyl._preparar_ssl = antes
        self.assertEqual([r.n for r in regs], ["45/2021", "195/2021", "196/2021"])


class _Resp:
    def __init__(self, texto):
        self.status_code, self.text = (200, texto) if texto else (404, "")


class SesionCatalunaRota:
    """La resolución 12 rompe toda búsqueda que la incluya; su ficha existe."""

    def __init__(self):
        self.items = [(i, date(2026, 11, 11 if i < 10 else 18)) for i in range(1, 15)]
        self.s = self

    def _espera(self):
        pass

    def get(self, url, timeout=None):
        m = re.search(r"/Resolucio-num\.-(1[234])-2026-de-18-de-novembre$", url)
        if not m:
            return _Resp(None)
        return _Resp('<html><head><title>Resolució núm. %s/2026, de 18 de novembre . Contractació pública</title></head><body>'
                     '<div id="detall"><p>18/11/2026</p><p><strong>Sentit de la resolució:</strong> Inadmissió</p>'
                     '<p>Resolució : 12/2026 (recurs N-2026-0687)</p></div></body></html>' % m.group(1))

    def texto(self, url, params=None, **kw):
        a, b = (date(*reversed([int(x) for x in params[c].split("/")])) for c in ("datainf", "datasup"))
        sel = [(i, f) for i, f in self.items if a <= f <= b]
        if "rows" in params:
            visibles = sel[:int(params["rows"])]
        else:
            p = int(params.get(cataluna.PARAM_PAGINA, 1))
            visibles = sel[(p - 1) * 10:p * 10]
        if any(i == 12 for i, _ in visibles):
            return "<html><body>La pàgina que demaneu no es troba al servidor</body></html>"
        return (f"<html><body><p class=\"txt_result\">S'han trobat <span>{len(sel)}</span> resultats</p>" + "".join(
            f'<article class="llistat_cerca_avancada"><a title="Resolució núm. {i}/2026" href="/ca/contacte/tccsp/'
            f'cercador-resolucions/resolucio/Resolucio-num.-{i}-2026-x">x</a><span>{f:%d/%m/%Y}</span></article>'
            for i, f in visibles) + "</body></html>")


class TestCatalunaFichaRota(unittest.TestCase):
    def test_se_recupera_por_su_direccion(self):
        with self.assertLogs("scrapers.cataluna", level="INFO") as cm:
            regs = {r.n: r for r in cataluna._listado(SesionCatalunaRota(), 2026)}
        self.assertIn("12/2026", regs)
        self.assertEqual((regs["12/2026"].f, regs["12/2026"].r, regs["12/2026"].s), ("2026-11-18", "N-2026-0687", "Inadmissió"))
        self.assertEqual(set(regs), {f"{i}/2026" for i in range(1, 15)})
        self.assertFalse([m for m in cm.output if "WARNING" in m])

    def test_direcciones(self):
        def fin(num, dia):
            return [u.rsplit("2026-", 1)[-1] for u in cataluna._urls_posibles("resolucion", num, dia)]
        self.assertEqual(fin(1, date(2026, 11, 11)), ["d11-de-novembre"] * 2)
        self.assertEqual(fin(1, date(2026, 4, 6)), ["de-6-dabril", "de-06-dabril"] * 2)

    def test_ficha_fechada_en_otro_anio_no_se_pierde_al_rehacer_los_dos(self):
        import json
        import tempfile
        from pathlib import Path
        import construir_indice as ci

        class Modulo:
            TRIBUNAL = {"id": "cataluna", "desde": 2017}

            @staticmethod
            def listar(anio, sesion=None, omitir=None):
                return {2020: [Registro(t="cataluna", n="10/2021", f="2020-01-14", url="u10")],
                        2021: [Registro(t="cataluna", n="9/2021", f="2021-01-14", url="u9")]}[anio]
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "cataluna.json").write_text(json.dumps([{"t": "cataluna", "n": "10/2021", "f": "2021-01-14", "url": "u10"}]))
            antes = ci.DATOS, ci.cargar_modulo
            ci.DATOS, ci.cargar_modulo = Path(d), lambda tid: Modulo
            try:
                ci.actualizar_tribunal("cataluna", [2020, 2021], {})
            finally:
                ci.DATOS, ci.cargar_modulo = antes
            out = {r["n"]: r["f"] for r in json.loads((Path(d) / "cataluna.json").read_text())}
        self.assertEqual(out, {"10/2021": "2021-01-14", "9/2021": "2021-01-14"})

    def test_lectura_incompleta_conserva_lo_indexado(self):
        import json
        import tempfile
        from pathlib import Path
        import construir_indice as ci

        class Modulo:
            TRIBUNAL = {"id": "cataluna", "desde": 2017}
            INCOMPLETOS = {2023}

            @staticmethod
            def listar(anio, sesion=None, omitir=None):
                return [Registro(t="cataluna", n=f"1/{anio}", f=f"{anio}-01-11")]
        viejo = [{"t": "cataluna", "n": f"{i}/{a}", "f": f"{a}-01-11"} for a in (2023, 2024) for i in (1, 2)]
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "cataluna.json").write_text(json.dumps(viejo))
            antes = ci.DATOS, ci.cargar_modulo
            ci.DATOS, ci.cargar_modulo = Path(d), lambda tid: Modulo
            try:
                ci.actualizar_tribunal("cataluna", [2023, 2024], {})
            finally:
                ci.DATOS, ci.cargar_modulo = antes
            out = {r["n"] for r in json.loads((Path(d) / "cataluna.json").read_text())}
        self.assertEqual(out, {"1/2023", "2/2023", "1/2024"})

    def test_resoluciones_con_pdf_y_sin_ficha(self):
        todas = [r for a in range(2017, 2027) for r in cataluna._sin_ficha(a)]
        self.assertEqual((len(todas), len({r.clave() for r in todas})), (71, 71))
        self.assertTrue(all(r.f and r.o and r.d and r.pdf.endswith(".pdf") and not r.url for r in todas))
        antes = cataluna._listado
        cataluna._listado = lambda s, a, o=None: [Registro(t="cataluna", n="66/2024", url="u"), Registro(t="cataluna", n="1/2024", url="v")]
        try:
            regs = cataluna.listar(2024, object(), fichas=False)
        finally:
            cataluna._listado = antes
        self.assertEqual([(r.n, r.url) for r in regs], [("1/2024", "v"), ("66/2024", "u")])     # si hay ficha, manda la ficha

    def test_el_sentido_de_la_ficha_manda_sobre_el_del_listado(self):
        viejo = {"n": "23/2026", "s": "Estimatòria", "r": "N-1", "pdf": "a"}
        self.assertEqual(cataluna.fusionar(viejo, {"n": "23/2026", "s": "Estimació", "pdf": "b"}), viejo)
        self.assertEqual(cataluna.fusionar({"n": "23/2026"}, {"n": "23/2026", "s": "Inadmissió", "r": "N-2"})["s"], "Inadmissió")


class TestComunes(unittest.TestCase):
    def test_ya_indexada_mira_la_ficha(self):
        r = Registro(t="madrid", n="161/2026", url="https://x/1612026")
        self.assertTrue(ya_indexada({"madrid|resolucion|161/2026"}, r))
        self.assertTrue(ya_indexada({"madrid|resolucion|161/2026": "https://x/1612026"}, r))
        self.assertFalse(ya_indexada({"madrid|resolucion|161/2026": "https://x/1612026-0"}, r))
        self.assertFalse(ya_indexada(None, r))

    def test_fecha_del_anio_vecino_que_encaja(self):
        def reg(n, f, pdf=None):
            return {"t": "madrid", "n": n, "f": f, **({"pdf": pdf} if pdf else {})}
        out = {r["n"]: r["f"] for r in sanear([
            reg("2/2020", "2020-01-08"), reg("3/2020", "2019-01-08", "resolucion-003-2020.pdf"), reg("4/2020", "2020-01-08"),
            reg("533/2025", "2025-12-18"), reg("534/2025", "2026-03-17", "resolucion_534-2025.pdf"), reg("535/2025", "2025-12-18"),
        ], date(2026, 12, 29))}
        self.assertEqual(out["3/2020"], "2020-01-08")
        self.assertEqual(out["534/2025"], "2026-03-17")      # con 2025 no encaja: se deja


if __name__ == "__main__":
    unittest.main()
