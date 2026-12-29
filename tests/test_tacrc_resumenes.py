"""Pruebas de los resúmenes del TACRC (scrapers/tacrc_resumenes.py). No llaman a Claude ni a la red."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from alertas import coincidencia as co, enviar
from scrapers import tacrc, tacrc_resumenes as tr
from scrapers.base import Registro

URL = "https://www.hacienda.gob.es/TACRC/Resoluciones/A%C3%B1o 2026/Recurso 0010-2026 (Res 20) 10-12-2026.pdf"
TEXTO = """Recurso nº 10/2026
Resolución nº 20/2026
VISTO el recurso interpuesto por D. A. B. C., en representación de la mercantil FERRALLAS DEL
NORTE, S.L., contra su exclusión del contrato de obras, el Tribunal, en sesión del día de la fecha, dicta esta
resolución. En la resolución 5/2020 dijimos que procedía estimar el recurso.
ESTE TRIBUNAL, en sesión celebrada en el día de la fecha, %s:
Primero. %s el recurso interpuesto por D. A. B. C., en representación de FERRALLAS DEL NORTE, S.L.
Segundo. Declarar que no se aprecia mala fe.
Esta resolución es definitiva en la vía administrativa."""
BUENO = {"s": "Desestimación", "o": "Ayuntamiento de Ejemplo", "a": "Exclusión", "c": "Obras",
         "d": "Obras de reforma de un colegio. " + "La recurrente no acreditó la solvencia exigida en el pliego. " * 3,
         "cita": "Desestimar el recurso interpuesto por D. A. B. C."}
DESESTIMA = TEXTO % ("ACUERDA", "Desestimar")


class Comprobaciones(unittest.TestCase):
    def test_correcto(self):
        self.assertEqual(tr.defectos(DESESTIMA, BUENO), [])
        self.assertEqual(tr.defectos(TEXTO % ("acuerda", "Desestimar"), BUENO), [])

    def test_sentido_contrario_al_fallo(self):
        self.assertIn("sentido", tr.defectos(DESESTIMA, dict(BUENO, s="Estimación"))[0])
        self.assertIn("sentido", tr.defectos(DESESTIMA, dict(BUENO, s="Otros"))[0])

    def test_sentidos(self):
        for verbo, sentido in {"Estimar": "estima", "Estimar parcialmente": "parcial", "Estimar en parte": "parcial",
                               "Desestimar": "desestima", "Inadmitir": "inadmite"}.items():
            self.assertEqual(tr.sentidos_del_fallo(tr.fallo(TEXTO % ("ACUERDA", verbo))), {sentido}, verbo)
        self.assertEqual(tr.sentidos_del_fallo("Primero. Inadmitir, por pérdida de su objeto, el recurso"),
                         {"inadmite", "objeto"})
        self.assertIn("parcial", tr.sentidos_del_fallo("Primero. Estimar el recurso de A. Segundo. Desestimar el de B."))

    def test_cita_inventada_o_de_fuera_del_fallo(self):
        for cita in ("Desestimar íntegramente la reclamación", "procedía estimar el recurso", "", "Primero"):
            self.assertIn("la cita del fallo no está en el texto", tr.defectos(DESESTIMA, dict(BUENO, cita=cita)), cita)

    def test_no_nombra_a_la_recurrente(self):
        for añadido in ("Recurre Ferrallas del Norte.", "Recurre D. A. B. C."):
            self.assertIn("el resumen nombra a la parte recurrente",
                          tr.defectos(DESESTIMA, dict(BUENO, d=BUENO["d"] + añadido)))

    def test_largo(self):
        self.assertTrue(tr.defectos(DESESTIMA, dict(BUENO, d="Corto.")))
        self.assertTrue(tr.defectos(DESESTIMA, dict(BUENO, d="Largo. " * 120)))

    def test_numero_de_la_cabecera(self):
        self.assertTrue(tr.es_la_resolucion(DESESTIMA, "20/2026"))
        self.assertTrue(tr.es_la_resolucion("Resolución nº 1611\nSección 1ª", "1611/2026"))
        self.assertTrue(tr.es_la_resolucion("Resolución n.º 1822/2026", "1822/2026"))
        for cabecera in ("Resolución nº1530/2023", "Resolución 1530/2023", "Resolución n°1530/2023"):
            self.assertTrue(tr.es_la_resolucion(cabecera, "1530/2023"), cabecera)
        self.assertFalse(tr.es_la_resolucion("Resolución nº 501/2017", "50/2017"))
        errata = "Resolución nº 370/2025\nEn Madrid, a 26 de febrero de 2026"
        self.assertTrue(tr.es_la_resolucion(errata, "370/2026"))
        self.assertFalse(tr.es_la_resolucion(errata, "370/2024"))
        self.assertFalse(tr.es_la_resolucion(DESESTIMA, "21/2026"))
        self.assertFalse(tr.es_la_resolucion(DESESTIMA, "20/2025"))


class Proceso(unittest.TestCase):
    def test_segundo_intento_y_renuncia(self):
        malo = dict(BUENO, s="Estimación")
        with mock.patch.object(tr, "pedir", side_effect=[malo, BUENO]) as p, \
                mock.patch.object(tr, "revisar", return_value=[]) as rev:
            self.assertNotIn("cita", tr.resumir(DESESTIMA, "20/2026"))
            self.assertIn("sentido", p.call_args[0][2])
            self.assertEqual(rev.call_count, 1)         # lo que ya falla por reglas no se manda a revisar
        with mock.patch.object(tr, "pedir", return_value=malo), self.assertRaises(RuntimeError):
            tr.resumir(DESESTIMA, "20/2026")

    def test_la_segunda_lectura_obliga_a_corregir(self):
        error = [{"error": "dice arbitraje", "texto": "arbitrariedad", "grave": False}]
        with mock.patch.object(tr, "pedir", return_value=BUENO) as p, \
                mock.patch.object(tr, "revisar", side_effect=[error, []]):
            self.assertEqual(tr.resumir(DESESTIMA, "20/2026")["s"], "Desestimación")
            self.assertIn("arbitrariedad", p.call_args[0][2])
        with mock.patch.object(tr, "pedir", return_value=BUENO), \
                mock.patch.object(tr, "revisar", return_value=error), self.assertRaises(RuntimeError):
            tr.resumir(DESESTIMA, "20/2026")

    def test_guarda_segun_llega_y_para_si_todo_falla(self):
        filas = [(f"{i}/2026", f"https://x.es/{i}.pdf") for i in range(1, 41)]
        for falla in (False, True):
            with tempfile.TemporaryDirectory() as d, mock.patch.object(tr, "RUTA", Path(d) / "r.json"), \
                    mock.patch.object(tr, "pendientes", return_value=filas), \
                    mock.patch("scrapers.base.Sesion"), mock.patch.object(tr, "texto_de", return_value="x"), \
                    mock.patch("builtins.print"), \
                    mock.patch.object(tr, "resumir", side_effect=RuntimeError("límite") if falla else None,
                                      return_value={"d": "Resumen"}) as r:
                tr.main([])
                self.assertEqual(len(tr.leer()), 0 if falla else 40)
                self.assertLess(r.call_count, 41 if not falla else 12 + 5 + 1)

    def test_llega_al_indice_a_las_alertas_y_al_correo(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "r.json"
            tr.guardar({tr.clave(URL): {"n": "20/2026", **{k: BUENO[k] for k in tr.CAMPOS}}}, ruta)
            reg, otra = tacrc._registro(URL), Registro(t="tacrc", n="21/2026", pdf="https://x.es/otra.pdf")
            with mock.patch.object(tr, "RUTA", ruta):
                tacrc._poner_resumenes([reg, otra])
        r = reg.limpio()
        self.assertEqual((r["n"], r["s"], r["o"], r["d"]), ("20/2026", BUENO["s"], BUENO["o"], BUENO["d"]))
        self.assertIsNone(otra.d)
        self.assertTrue(co.coincide({"tema": "solvencia", "sentido": ["desestima"], "tipo": ["obras"]}, r))
        largo = dict(r, d="palabra " * 80 + "final")
        self.assertIn("final", enviar._resolucion_html(largo, None, {}, False))
        self.assertIn("final", enviar._resolucion_texto(largo, None, {}, False))
        self.assertNotIn("final", enviar._resolucion_texto(dict(largo, t="madrid"), None, {}, False))


if __name__ == "__main__":
    unittest.main()
