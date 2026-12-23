"""Localizador de PDF del TACRC (sin red)."""
import unittest
from datetime import date
from types import SimpleNamespace
from urllib.parse import unquote

import localizar_tacrc as L

B = "https://www.hacienda.gob.es/TACRC/Resoluciones/A%C3%B1o%202024/"
CASO = (586, 2024, 743, 2024, date(2024, 6, 6))
BUENA = B + "Recurso%200586-2024%20IB%2031-2024%20(Res%20743)%2006-06-2024.pdf"


class TestLocalizar(unittest.TestCase):
    def setUp(self):
        self.pts = L.puntos([B + "Recurso%200002-2024%20IB%201-2024%20(Res%20226)%2015-02-2024.pdf",
                             B + "recurso%200748-2024%20ib%2040-2024%20(res%20956)%2018-07-2024.pdf"])

    def test_743_2024_sin_saber_la_comunidad(self):
        self.assertIn(BUENA, L.urls_posibles(self.pts, *CASO)[:L.MAX_PETICIONES])

    def test_numero_autonomico_conocido(self):
        self.assertEqual(L.urls_posibles(self.pts, *CASO, "IB", 31), [BUENA])

    def test_formato_hasta_2014(self):
        u = unquote(L.url(411, 2014, 454, 2014, date(2014, 6, 13), "CLM", 30, antiguo=True))
        self.assertTrue(u.endswith("Recurso 0411-2014 CLM 030-2014 (Res 454) 13-06-14.pdf"))

    def test_descarta_numeros_mal_tecleados(self):
        self.assertEqual(L._creciente([(1, 1), (50, 90), (60, 5), (80, 7)]), [(1, 1), (60, 5), (80, 7)])

    def test_localizar(self):
        ses = SimpleNamespace(head=lambda u, **k: SimpleNamespace(status_code=200 if u == BUENA else 404))
        self.assertEqual(L.localizar(L.urls_posibles(self.pts, *CASO), ses)[0], BUENA)
        caida = SimpleNamespace(head=lambda u, **k: SimpleNamespace(status_code=503))
        self.assertEqual(L.localizar(["x"] * 100, caida), (None, 12, 12))


if __name__ == "__main__":
    unittest.main()
