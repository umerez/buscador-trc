"""Pruebas de los avisos de novedades de hacienda.gob.es (scrapers/tacrc_avisos.py) y de los nombres de PDF del TACRC.

El HTML está recortado de dos avisos reales («Novedades Hacienda.gob.es», 15/10/2026 y 27/11/2026), sin cabeceras
ni pie: solo las tablas.

Ejecutar: python3 -m pytest tests   (o python3 -m unittest discover tests)
"""
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path
from unittest import mock

from scrapers import tacrc, tacrc_avisos

H = "https://www.hacienda.gob.es/TACRC/Resoluciones/A%C3%B1o 2026/"


def _fila(nombre, texto, fecha):
    return (f'<tr>\n        <td width="80%"><a href="{H}{nombre}">{texto}</a></td>\n'
            f'        <td width="20%" align="center">{fecha}</td>\n      </tr>')


def _tabla(titulo, filas):
    return (f'<div style="font-size:10pt;"><b style="color: #1e90ff">{titulo}</b><br><table width="80%" border="1">\n'
            '    <thead>\n      <tr><th width="80%">Título</th><th width="20%">Fecha</th></tr>\n    </thead>\n'
            '    <tbody>\n      ' + "\n      ".join(filas) + '\n    </tbody>\n  </table><br></div>')


OIRESCON = _tabla("Regulación y Supervisión de la Contratación", [
    '<tr>\n        <td width="80%"><a href="https://www.hacienda.gob.es/es-ES/Oirescon/Paginas/one-informes2026.aspx">'
    'Informes preceptivos evacuados por la Oficina Nacional de Evaluación (ONE) 2026</a></td>\n'
    '        <td width="20%" align="center">27/11/2026 13:13</td>\n      </tr>'])

AVISO_27_11 = OIRESCON + _tabla("Resoluciones del TACRC", [
    _fila("Recurso 1056-2026 (Res. 1840) 19-11-2026.pdf", "Resolución 1840/2026", "27/11/2026 14:14"),
    _fila("Recurso 1727-2026 VAL 315-2026 (Res 1836) 18-11-2026.pdf", "Resolución 1836/2026", "27/11/2026 13:47"),
    _fila("Recursos 1183 y 1321-2026 (Res 1822) 18-11-2026.pdf", "Resolución 1822/2026", "27/11/2026 13:44"),
])

AVISO_15_10 = _tabla("Resoluciones del TACRC", [
    _fila("Recurso 0864 VAL 150-2026 (Res 1521) 30-09-2026.pdf", "Resolución 1521/2026", "15/10/2026 12:38"),
    _fila("Recurso 0849-2026 VAL 146 (Res 1519) 30-09-2026.pdf", "Resolución 1519/2026", "15/10/2026 10:50"),
    _fila("Recurso 0828-2026 (Res 1059) 19-06-2026.pdf", "Resolución 1059/2026", "15/10/2026 13:24"),
])


def _correo(cuerpo, remitente="notificacionesPortal@app.hacienda.gob.es", fecha="27 Nov 2026 20:07:55 +0100"):
    m = EmailMessage()
    m["From"], m["To"], m["Date"], m["Subject"] = remitente, "buzon@ejemplo.es", fecha, "Novedades Hacienda.gob.es"
    m.set_content(cuerpo, subtype="html")
    return m.as_bytes()


class ExtraerAvisos(unittest.TestCase):
    def test_solo_filas_del_tacrc(self):
        filas, con_seccion = tacrc_avisos.extraer(AVISO_27_11)
        self.assertTrue(con_seccion)
        self.assertEqual([f["n"] for f in filas], ["1840/2026", "1836/2026", "1822/2026"])
        self.assertEqual(filas[0]["publicado"], "2026-11-27T14:14")
        self.assertTrue(filas[2]["url"].endswith("Recursos 1183 y 1321-2026 (Res 1822) 18-11-2026.pdf"))

    def test_seccion_sin_enlaces_es_incidencia(self):
        vacio = _tabla("Resoluciones del TACRC", [])
        filas, incidencias, leidos = tacrc_avisos.procesar([_correo(vacio)])
        self.assertEqual((filas, leidos), ([], 1))
        self.assertIn("ha cambiado el formato", incidencias[0])

    def test_ignora_otros_remitentes(self):
        filas, _, leidos = tacrc_avisos.procesar([_correo(AVISO_15_10, remitente="otro@ejemplo.es")])
        self.assertEqual((filas, leidos), ([], 0))

    def test_fusionar_es_idempotente(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "avisos.tsv"
            filas, _, _ = tacrc_avisos.procesar([_correo(AVISO_27_11), _correo(AVISO_15_10)])
            self.assertEqual(len(tacrc_avisos.fusionar(filas, ruta)), 6)
            self.assertEqual(tacrc_avisos.fusionar(filas, ruta), [])
            lista = tacrc_avisos.leer_lista(ruta)
            self.assertEqual([f["n"] for f in lista][:2], ["1059/2026", "1519/2026"])   # ordenada por número
            self.assertTrue(ruta.read_text(encoding="utf-8").startswith("# "))

    def test_nombre_de_carpeta_en_respuesta_list(self):
        self.assertEqual(tacrc_avisos._nombre_carpeta(b'(\\HasNoChildren) "." "INBOX.Suscripciones"'),
                         "INBOX.Suscripciones")
        self.assertEqual(tacrc_avisos._nombre_carpeta(b'(\\HasNoChildren) "/" INBOX/Suscripciones'),
                         "INBOX/Suscripciones")


class NombresDePdf(unittest.TestCase):
    def casos(self, nombre):
        r = tacrc._registro(H + nombre)
        return r and (r.n, r.r, r.f)

    def test_variantes_de_los_avisos(self):
        self.assertEqual(self.casos("Recursos 1183 y 1321-2026 (Res 1822) 18-11-2026.pdf"),
                         ("1822/2026", "1183/2026, 1321/2026", "2026-11-18"))
        self.assertEqual(self.casos("Recurso 0864 VAL 150-2026 (Res 1521) 30-09-2026.pdf"),
                         ("1521/2026", "864/2026 (VAL 150/2026)", "2026-09-30"))
        self.assertEqual(self.casos("Recurso 0849-2026 VAL 146 (Res 1519) 30-09-2026.pdf"),
                         ("1519/2026", "849/2026 (VAL 146/2026)", "2026-09-30"))
        self.assertEqual(self.casos("Recurso 1056-2026 (Res. 1840) 19-11-2026.pdf"),
                         ("1840/2026", "1056/2026", "2026-11-19"))

    def test_variantes_antiguas(self):
        h13 = "https://www.hacienda.gob.es/tacrc/resoluciones/a%C3%B1o%202013/"
        r = tacrc._registro(h13 + "recursos%200119-0120%20y%200123-2013%20(res%20132)%2005-04-13.pdf")
        self.assertEqual((r.n, r.r), ("132/2013", "119/2013, 120/2013, 123/2013"))
        r = tacrc._registro(h13 + "recursos%200750%20y%2017%20m%C3%A1s%20(res%20551)%2029-11-2013.pdf")
        self.assertEqual((r.n, r.r), ("551/2013", "750/2013"))
        h15 = "https://www.hacienda.gob.es/tacrc/resoluciones/a%C3%B1o%202015/"
        r = tacrc._registro(h15 + "recurso%201077-14%20ext-%2041-2014%20(res%2040)%2014-01-2015.pdf")
        self.assertEqual((r.n, r.r), ("40/2015", "1077/2014 (EXT 41/2014)"))
        r = tacrc._registro(h15 + "Recursos%200574%20a%200577-2015%20(Res%20633)%2006-07-2015.pdf")
        self.assertEqual((r.n, r.r), ("633/2015", "574/2015 a 577/2015"))

    def test_numeros_corregidos_con_la_cabecera(self):
        h = "https://www.hacienda.gob.es/TACRC/Resoluciones/"
        r = tacrc._registro(h + "a%C3%91o%202024/recurso%200359-2024%20(res%20783)%2020-06-2024.pdf")
        self.assertEqual((r.n, r.f, r.r), ("793/2024", "2024-06-20", "359/2024"))
        r = tacrc._registro(h + "A%C3%B1o%202019/Recurso%201290-2018%20(Res%20511)%2006-05-2022.pdf")
        self.assertEqual((r.n, r.f), ("511/2022", "2022-05-06"))
        r = tacrc._registro(h + "a%C3%B1o%202010/recurso%2064-2010%20(res%2024)%2009-02-11.pdf")
        self.assertEqual((r.n, r.r), ("24/2011", "64/2010"))

    def test_dos_resoluciones_con_el_mismo_numero(self):
        h = "https://www.hacienda.gob.es/TACRC/resoluciones/a%C3%B1o%202012/"
        a = tacrc._registro(h + "recurso%200071-2012%20(res%20122)%2023-05-12.pdf")
        b = tacrc._registro(h + "recurso%200099-2012%20(res%20122)%2030-05-12.pdf")
        self.assertEqual((a.n, a.k, b.n, b.f), ("122/2012", None, "122/2012", "2012-05-30"))
        self.assertNotEqual(a.clave(), b.clave())

    def test_aviso_con_nombre_irreconocible_usa_el_numero_del_aviso(self):
        r = tacrc._registro_aviso({"n": "1900/2026", "publicado": "2026-12-01T10:00",
                                   "url": H + "Resolucion pleno 1900 01-12-2026.pdf"})
        self.assertEqual((r.n, r.f, r.r), ("1900/2026", "2026-12-01", None))

    def test_aviso_de_suscripcion_parada(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "avisos.tsv"
            ruta.write_text("1/2026\t2026-01-02T10:00\t" + H + "x.pdf\n", encoding="utf-8")
            with mock.patch.object(tacrc_avisos, "LISTA", ruta), \
                    self.assertLogs("scrapers.tacrc", level="WARNING") as cm:
                tacrc._comprobar_avisos()
            self.assertIn("sigue activa la suscripción", cm.output[0])


if __name__ == "__main__":
    unittest.main()
