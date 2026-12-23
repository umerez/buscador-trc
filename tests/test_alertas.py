"""Pruebas de las alertas: registro de entradas, reglas de novedad y coincidencia.
Ejecutar: python3 -m unittest tests.test_alertas"""
import tempfile
import unittest
from pathlib import Path

from alertas import coincidencia as co
from alertas import entradas as en
from alertas import reglas


def reg(t="madrid", n="1/2026", f="2026-12-01", **kw):
    return dict(t=t, n=n, f=f, **kw)


class TestEntradas(unittest.TestCase):
    def test_registrar_no_pisa_ni_borra(self):
        r = {"madrid|resolucion|1/2026": ["2026-10-01", "m"]}
        nuevas = en.registrar(r, ["madrid|resolucion|1/2026", "oarc|resolucion|2/2026"], "2026-12-19", "n")
        self.assertEqual(nuevas, ["oarc|resolucion|2/2026"])
        self.assertEqual(r["madrid|resolucion|1/2026"], ["2026-10-01", "m"])
        self.assertEqual(r["oarc|resolucion|2/2026"], ["2026-12-19", "n"])

    def test_reaparicion_no_es_nueva(self):
        r = {}
        en.registrar(r, ["cataluna|resolucion|13/2026"], "2026-10-11", "i")
        en.registrar(r, [], "2026-12-16", "n")                      # desaparece una noche
        self.assertEqual(en.registrar(r, ["cataluna|resolucion|13/2026"], "2026-12-17", "n"), [])

    def test_clave(self):
        self.assertEqual(en.clave({"t": "aragon", "n": "15/2024", "k": "cautelar"}), "aragon|cautelar|15/2024")
        self.assertEqual(en.clave({"t": "oarc", "n": "3/2026"}), "oarc|resolucion|3/2026")

    def test_guardar_y_cargar(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "entradas.json"
            datos = {"b|resolucion|2/2026": ["2026-12-01", "n"], "a|resolucion|1/2026": ["2026-10-11", "i"]}
            en.guardar(datos, ruta)
            self.assertEqual(en.cargar(ruta), datos)
            self.assertTrue(ruta.read_text().splitlines()[1].startswith('"a|'))   # ordenado, una por línea


class TestReglas(unittest.TestCase):
    def sel(self, entradas, registros):
        return reglas.seleccionar(entradas, registros, "2026-12-08", "2026-12-15")

    def test_solo_nocturnas_y_ventana(self):
        e = {"a": ["2026-12-10", "n"], "b": ["2026-12-10", "m"], "c": ["2026-12-01", "n"], "d": ["2026-12-15", "n"]}
        rs = {k: reg(n=f"{i}/2026") for i, k in enumerate(e)}
        s = self.sel(e, rs)
        self.assertEqual(sorted(k for k, _, _ in s["novedades"]), ["a", "d"])
        self.assertEqual(s["a_mano"], 1)

    def test_doce_meses(self):
        e = {"vieja": ["2026-12-10", "n"], "tardia": ["2026-12-10", "n"]}
        rs = {"vieja": reg(f="2025-11-01"), "tardia": reg(f="2026-08-01")}
        s = self.sel(e, rs)
        self.assertEqual([k for k, _, _ in s["antiguas"]], ["vieja"])
        self.assertEqual(s["novedades"], [("tardia", rs["tardia"], reglas.ETIQUETA)])

    def test_freno(self):
        e = {f"x{i}": ["2026-12-10", "n"] for i in range(6)}
        rs = {k: reg(t="tacrc", f="2026-03-01") for k in e}
        self.assertEqual(len(self.sel(e, rs)["retenidas"]), 6)
        e.pop("x5")
        self.assertEqual(len(self.sel(e, rs)["retenidas"]), 0)   # 5 no activa el freno

    def test_sin_etiqueta_si_es_reciente(self):
        e = {"a": ["2026-12-10", "n"]}
        self.assertIsNone(self.sel(e, {"a": reg(f="2026-11-20")})["novedades"][0][2])


class TestCoincidencia(unittest.TestCase):
    def test_comillas_curvas_y_angulares(self):
        for q in ('"baja temeraria" UTE', '“baja temeraria” UTE', '„baja temeraria‟ UTE', '«baja temeraria» UTE'):
            self.assertEqual(co.terminos(q), ["baja temeraria", "ute"], q)

    def test_palabra_entera_en_terminos_cortos(self):
        self.assertFalse(co.coincide({"q": "IVA"}, reg(d="Contratación administrativa de servicios")))
        self.assertTrue(co.coincide({"q": "IVA"}, reg(d="Precio sin IVA.")))
        self.assertTrue(co.coincide({"q": "ute"}, reg(d="Exclusió de l’UTE recurrent")))
        self.assertTrue(co.coincide({"q": "solvencia"}, reg(d="Requisits de solvència tècnica")))

    def test_glosario_catalan(self):
        r = reg(t="cataluna", d="Exclusió per baixa temerària no justificada")
        self.assertTrue(co.coincide({"q": '"baja temeraria"'}, r))
        self.assertTrue(co.coincide({"q": "baja temeraria"}, r))
        self.assertFalse(co.coincide({"q": "baja temeraria"}, reg(d="Baja del contratista")))

    def test_todas_las_palabras(self):
        self.assertFalse(co.coincide({"q": "solvencia obras"}, reg(d="Solvencia técnica en un suministro")))

    def test_tema_y_falsos_positivos(self):
        tema = {"tema": "ofertas-anormalmente-bajas"}
        self.assertTrue(co.coincide(tema, reg(d="Oferta incursa en presunción de temeridad")))
        self.assertTrue(co.coincide(tema, reg(t="cataluna", d="Oferta presumptament anormal")))
        self.assertFalse(co.coincide(tema, reg(d="Se aprecia temeridad en la interposición del recurso")))
        self.assertFalse(co.coincide(tema, reg(d="Multa por temeridad y mala fe")))

    def test_tribunales_sentido_tipo(self):
        a = {"tribunales": ["oarc"], "sentido": ["estima"], "tipo": ["obras"]}
        self.assertTrue(co.coincide(a, reg(t="oarc", s="Estimación", c="Obras")))
        self.assertFalse(co.coincide(a, reg(t="madrid", s="Estimación", c="Obras")))
        self.assertFalse(co.coincide(a, reg(t="oarc", s="Desestimación", c="Obras")))
        self.assertFalse(co.coincide(a, reg(t="oarc", s="Estimación", c="Servicios")))
        self.assertTrue(co.coincide(a, reg(t="oarc", s="Estimación")))              # sin tipo: pasa (D2)
        self.assertTrue(co.coincide(a, reg(t="oarc", s="Estimación", c="Mixto")))   # mixto: pasa

    def test_grupo_tipo(self):
        self.assertEqual(co.grupo_tipo("Contrato de servicios"), "servicios")
        self.assertEqual(co.grupo_tipo("serveis"), "servicios")
        self.assertEqual(co.grupo_tipo("subministraments"), "suministros")
        self.assertEqual(co.grupo_tipo("obres"), "obras")
        self.assertEqual(co.grupo_tipo("Concesión de servicio – G.S.P."), "concesiones")
        self.assertEqual(co.grupo_tipo("Gestión servicio público"), "concesiones")
        self.assertIsNone(co.grupo_tipo("Mixto. Servicios/Suministros"))
        self.assertIsNone(co.grupo_tipo("Acuerdo marco"))
        self.assertIsNone(co.grupo_tipo(None))

    def test_validar(self):
        self.assertEqual(co.validar({"q": "solvencia UTE"}), [])
        self.assertTrue(co.validar({"q": "de la solvencia"}))          # palabras vacías
        self.assertTrue(co.validar({"q": "ab"}))                       # demasiado corto
        self.assertTrue(co.validar({"q": "uno dos tres cuatro cinco seis"}))
        self.assertTrue(co.validar({}))                                # alerta vacía
        self.assertEqual(co.validar({"tribunales": ["oarc"]}), [])     # todo lo de un tribunal

    def test_que_se_busca(self):
        lineas = co.que_se_busca({"q": "baja temeraria"})
        self.assertIn("«baja», también: baixa", lineas)


class TestEnvio(unittest.TestCase):
    """Composición del correo semanal (alertas/enviar.py), sin enviar nada."""

    def setUp(self):
        from alertas import enviar
        self.env = enviar
        self.info = {"desde": "2026-12-15", "hasta": "2026-12-22", "novedades": 0, "retenidas": [],
                     "siglas": {"oarc": "OARC/KEAO", "madrid": "TACP Madrid"}}

    def _r(self, i, t="oarc"):
        return (f"{t}|resolucion|{i}/2026", {"t": t, "n": f"{i}/2026", "f": "2026-12-10", "d": "Objeto",
                                             "pdf": "https://ejemplo/x.pdf"}, None)

    def test_semana_de_miercoles_a_martes(self):
        from datetime import date
        self.assertEqual(self.env.semana(date(2026, 12, 22)), ("2026-12-15", "2026-12-22"))

    def test_sin_resultados_no_hay_correo(self):
        res = [{"alerta": {"nombre": "A", "tribunales": ["oarc"]}, "hits": []}]
        self.assertIsNone(self.env.componer(res, self.info, "contacto@ejemplo.es"))

    def test_topes_por_alerta_y_por_correo(self):
        res = [{"alerta": {"nombre": "A", "tribunales": ["oarc"]}, "hits": [self._r(i) for i in range(20)]},
               {"alerta": {"nombre": "B", "tribunales": ["madrid"]}, "hits": [self._r(i, "madrid") for i in range(20)]}]
        msg = self.env.componer(res, self.info, "contacto@ejemplo.es")
        self.assertEqual(msg["htmlContent"].count("<li "), 30)
        self.assertIn("Y 5 más", msg["htmlContent"])
        self.assertIn("40 nuevas", msg["subject"])
        self.assertIn("del 16 al 22 de diciembre", msg["subject"])

    def test_prueba_en_el_asunto(self):
        res = [{"alerta": {"nombre": "A", "tribunales": ["oarc"]}, "hits": [self._r(1)]}]
        msg = self.env.componer(res, self.info, "contacto@ejemplo.es", prueba=True)
        self.assertTrue(msg["subject"].startswith("[Prueba] "))
        self.assertIn("1 nueva para", msg["subject"])


class TestEnvioSupabase(unittest.TestCase):
    """Fase 4: personas de Supabase, pie con enlaces, baja en un clic, registro y cupo (sin red)."""

    def setUp(self):
        from alertas import enviar
        self.env = enviar
        self.guardado = {k: getattr(enviar, k) for k in ("Supabase", "leer_env", "novedades_semana",
                                                          "enviar_brevo", "log")}
        r = {"t": "oarc", "n": "1/2026", "f": "2026-12-10", "d": "Modificación del contrato de limpieza"}
        self.info = {"desde": "2026-12-15", "hasta": "2026-12-22", "novedades": 1, "retenidas": [],
                     "siglas": {"oarc": "OARC/KEAO"}, "lista": [("oarc|resolucion|1/2026", r, None,
                                                                   "1/2026 modificacion del contrato de limpieza")]}
        self.cfg = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SECRET_KEY": "k", "BREVO_API_KEY": "b",
                    "FROM_EMAIL": "de@ejemplo.es", "FROM_NAME": "De", "SITE_URL": "https://umerez.eu",
                    "TOPE_DIARIO": "280"}
        self.enviados, self.registro, self.lineas = [], {}, []
        prueba = self

        class Falso:
            def __init__(self, *a):
                pass

            def select(self, tabla, **params):
                if tabla == "alertas_personas" and "token" in params.get("select", ""):
                    return [{"id": "p1", "email": "ana@ejemplo.es", "token": "t-1",
                             "alertas_alertas": [{"id": 1, "nombre": "Mod", "tema": None, "q": "modificación",
                                                  "tribunales": None, "sentido": [], "tipo": None}]},
                            {"id": "p2", "email": "bea@ejemplo.es", "token": "t-2",
                             "alertas_alertas": [{"id": 2, "nombre": "Nada", "tema": None, "q": "solvencia",
                                                  "tribunales": [], "sentido": [], "tipo": []}]}]
                if tabla == "alertas_envios" and "semana" in params:
                    return [{"persona_id": k[0]} for k, v in prueba.registro.items() if not v.get("error")]
                if tabla == "envios":
                    return [{}] * prueba.newsletter_24h
                return []

            def upsert(self, tabla, fila):
                prueba.registro[(fila["persona_id"], fila["semana"])] = fila

        self.newsletter_24h = 0
        enviar.Supabase = Falso
        enviar.leer_env = lambda ruta: dict(self.cfg)
        enviar.novedades_semana = lambda martes: self.info
        enviar.enviar_brevo = lambda cfg, a, msg, baja=None: (self.enviados.append((a, msg, baja)) or True, "<id>")
        enviar.log = self.lineas.append

    def tearDown(self):
        for k, v in self.guardado.items():
            setattr(self.env, k, v)

    def test_un_correo_por_persona_con_resultados_y_registro(self):
        self.assertEqual(self.env.main(["--martes", "2026-12-22"]), 0)
        self.assertEqual([a for a, _, _ in self.enviados], ["ana@ejemplo.es"])
        _, msg, baja = self.enviados[0]
        self.assertEqual(baja, "https://x.supabase.co/functions/v1/alertas/baja?g=t-1")
        self.assertIn("https://umerez.eu/alertas/?g=t-1", msg["htmlContent"])
        self.assertIn("Darme de baja", msg["htmlContent"])
        self.assertIn("Darme de baja: https://x.supabase.co/functions/v1/alertas/baja?g=t-1", msg["textContent"])
        self.assertEqual(self.registro[("p1", "2026-12-22")]["id_mensaje"], "<id>")
        self.assertFalse(any("ana@ejemplo.es" in l for l in self.lineas), "el registro no lleva direcciones enteras")
        # Segunda pasada: no repite.
        self.env.main(["--martes", "2026-12-22"])
        self.assertEqual(len(self.enviados), 1)

    def test_cupo_de_brevo(self):
        self.newsletter_24h = 280 - self.env.RESERVA  # sin hueco
        self.env.main(["--martes", "2026-12-22"])
        self.assertEqual(self.enviados, [])
        self.assertTrue(any("AVISO: cupo de Brevo" in l for l in self.lineas))
        self.assertEqual(self.registro, {})

    def test_simular_y_prueba_no_registran(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            self.env.main(["--martes", "2026-12-22", "--simular", os.path.join(d, "s.html")])
        self.env.main(["--prueba", "--solo", "ana@ejemplo.es"])
        self.assertEqual(self.registro, {})
        self.assertTrue(self.enviados[0][1]["subject"].startswith("[Prueba] "))

    def test_cabeceras_de_baja_en_un_clic(self):
        from unittest import mock
        enviar_brevo = self.guardado["enviar_brevo"]
        visto = {}

        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return b'{"messageId": "<m>"}'

        def falso(req, timeout=None):
            import json as j
            visto.update(j.loads(req.data))
            return Resp()
        with mock.patch("urllib.request.urlopen", falso):
            ok, _ = enviar_brevo(self.cfg, "ana@ejemplo.es", {"subject": "s", "htmlContent": "h", "textContent": "t"},
                                 baja="https://x/baja?g=t-1")
        self.assertTrue(ok)
        self.assertEqual(visto["headers"], {"List-Unsubscribe": "<https://x/baja?g=t-1>",
                                            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"})


class TestVocabulario(unittest.TestCase):
    def test_vocabulario_publicado_al_dia(self):
        from alertas import vocabulario
        self.assertEqual(vocabulario.RUTA.read_text(encoding="utf-8"), vocabulario.texto(),
                         "docs/alertas/vocabulario.json desfasado: python3 -m alertas.vocabulario")


if __name__ == "__main__":
    unittest.main()
