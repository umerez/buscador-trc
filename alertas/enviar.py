"""Envío semanal de las alertas por correo. Fase 4: personas y alertas en Supabase.

Cada martes reúne las resoluciones que entraron en el índice desde el martes anterior (pasadas nocturnas del
miércoles al martes, reglas de alertas/reglas.py), aplica las alertas de cada persona confirmada y le envía un
solo correo por Brevo, con su enlace de gestión y su enlace de baja (también «en un clic», RFC 8058). Quien no
tiene resultados no recibe nada.

Personas y alertas viven en el proyecto de Supabase de la newsletter (tablas alertas_personas y alertas_alertas,
función «alertas»); cada envío se anota en alertas_envios (persona, martes), así que lanzar el script dos veces no
repite nada y una segunda pasada solo manda lo que faltó. Antes de enviar cuenta lo que ha salido por Brevo en las
últimas 24 horas (newsletter, confirmaciones y alertas) y no pasa de TOPE_DIARIO menos una reserva para las
confirmaciones del día; lo que no quepa se queda pendiente y se avisa en el registro.

Todo se lee de la configuración de la newsletter (~/.config/newsletter-umerez/config.env): SUPABASE_URL,
SUPABASE_SECRET_KEY, BREVO_API_KEY, FROM_EMAIL, FROM_NAME, REPLY_TO, SITE_URL y TOPE_DIARIO.

    python3 -m alertas.enviar                      envío del martes de hoy (solo si hoy es martes)
    python3 -m alertas.enviar --simular RUTA.html  escribe los correos en RUTA.html, sin enviar ni registrar
    python3 -m alertas.enviar --solo CORREO        limita el envío (o la simulación) a esa persona
    python3 -m alertas.enviar --prueba --solo CORREO
                                                   envía ya, cualquier día, con «[Prueba]» en el asunto, sin registrar
    python3 -m alertas.enviar --martes AAAA-MM-DD  calcula (y envía) la semana que acaba ese martes
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import coincidencia as co
from . import entradas as en
from . import reglas

TOPE_ALERTA, TOPE_CORREO = 15, 30
SITIO = "https://umerez.eu"
BUSCADOR = f"{SITIO}/buscador/"
RESERVA = 20  # correos que se dejan libres en las 24 horas para confirmaciones y enlaces
NEWSLETTER = Path.home() / ".config" / "newsletter-umerez" / "config.env"
LOG = en.RAIZ / "logs" / "alertas.log"
UA = "buscador-trc-alertas/1.0"
MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre")
NOMBRE_SENTIDO = {"estima": "estimación", "parcial": "estimación parcial", "desestima": "desestimación",
                  "inadmite": "inadmisión", "archivo": "archivo", "otros": "otros"}

# Estilo cercano al de los correos de la newsletter.
FUENTE = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
TINTA, AZUL, GRIS = "#1a1a1a", "#1f4e79", "#666666"


# ---------------------------------------------------------------- fechas y textos

def fecha_corta(f: str | None) -> str:
    return date.fromisoformat(f).strftime("%d/%m/%Y") if f else "sin fecha"


def intervalo(desde: date, hasta: date) -> str:
    """«del 16 al 22 de diciembre» (los dos días incluidos)."""
    if desde.month == hasta.month:
        return f"del {desde.day} al {hasta.day} de {MESES[hasta.month - 1]}"
    return f"del {desde.day} de {MESES[desde.month - 1]} al {hasta.day} de {MESES[hasta.month - 1]}"


# Los resúmenes del TACRC (scrapers/tacrc_resumenes.py) acaban con el motivo del fallo: salen enteros.
LARGO = {"tacrc": 700}


def recortar(s: str, n: int = 320) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0] + "…"


def url_buscador(**params) -> str:
    p = {k: v for k, v in params.items() if v}
    return BUSCADOR + ("?" + urllib.parse.urlencode(p) if p else "")


def glosario_legible() -> dict[str, list[str]]:
    """Glosario con las variantes catalanas tal como están escritas (con tildes), para enseñarlas en el correo."""
    out: dict[str, list[str]] = {}
    for linea in (co.CARPETA / "glosario.tsv").read_text(encoding="utf-8").splitlines():
        if linea.strip() and not linea.startswith("#"):
            es, _, ca = linea.partition("\t")
            out[co.norm(es.strip())] = [v.strip() for v in ca.split("|") if v.strip()]
    return out


def describir(alerta: dict, siglas: dict[str, str]) -> list[str]:
    """Qué se busca y con qué filtros, para la cabecera de cada alerta."""
    out = []
    if alerta.get("tema"):
        t = co.temas()[alerta["tema"]]
        out.append(f"Tema «{t['nombre']}»: " + ", ".join(t["es"]) + (f"; en catalán: {', '.join(t['ca'])}" if t["ca"] else ""))
    if alerta.get("q"):
        cat = [v for t in co.terminos(alerta["q"]) for v in glosario_legible().get(t, ())]
        out.append(f"Términos: {alerta['q']}" + (f"; en catalán, también: {', '.join(cat)}" if cat else ""))
    if alerta.get("tribunales"):
        out.append("Tribunales: " + ", ".join(siglas.get(t, t) for t in alerta["tribunales"]))
    if alerta.get("sentido"):
        out.append("Sentido: " + ", ".join(NOMBRE_SENTIDO.get(s, s) for s in alerta["sentido"]))
    if alerta.get("tipo"):
        out.append("Tipo de contrato: " + ", ".join(alerta["tipo"])
                   + " (también las resoluciones en que no consta o es mixto)")
    return out or ["Todas las resoluciones nuevas"]


# ---------------------------------------------------------------- selección

def semana(martes: date) -> tuple[str, str]:
    """(desde, hasta) para reglas.seleccionar: entradas del miércoles anterior al martes, ambos incluidos."""
    return (martes - timedelta(days=7)).isoformat(), martes.isoformat()


def novedades_semana(martes: date) -> dict:
    """Novedades de la semana que acaba ese martes, con su texto buscable ya calculado."""
    registro = en.cargar()
    registros = en.registros_de_ficheros()
    meta = json.loads((en.DATOS / "meta.json").read_text(encoding="utf-8"))
    siglas = {t["id"]: t.get("siglas", t["id"]) for t in meta["tribunales"]}
    desde, hasta = semana(martes)
    sel = reglas.seleccionar(registro, registros, desde, hasta)
    nov = [(k, r, e, co.texto_buscable(r, siglas.get(r["t"], ""))) for k, r, e in sel["novedades"]]
    return {"desde": desde, "hasta": hasta, "novedades": len(nov), "retenidas": sel["retenidas"],
            "siglas": siglas, "lista": nov}


def aplicar(alertas: list[dict], info: dict) -> list[dict]:
    out = []
    for a in alertas:
        hits = [(k, r, e) for k, r, e, h in info["lista"] if co.coincide(a, r, h)]
        hits.sort(key=lambda x: (x[1].get("f") or "", x[1]["t"], x[0]), reverse=True)
        out.append({"alerta": a, "hits": hits})
    return out


def resultados(alertas: list[dict], martes: date) -> tuple[list[dict], dict]:
    info = novedades_semana(martes)
    return aplicar(alertas, info), info


def limpiar_alerta(a: dict) -> dict:
    """Fila de alertas_alertas → dict de alertas/coincidencia.py (sin nulos)."""
    return {"nombre": a.get("nombre") or "Alerta", "tema": a.get("tema") or None, "q": a.get("q") or "",
            "tribunales": a.get("tribunales") or [], "sentido": a.get("sentido") or [], "tipo": a.get("tipo") or []}


def ocultar(email: str) -> str:
    """«pe***@ejemplo.es», para el registro (igual que la página de gestión)."""
    u, _, d = email.partition("@")
    return f"{u[:2]}***@{d}"


# ---------------------------------------------------------------- composición

def _resolucion_html(r: dict, etiqueta: str | None, siglas: dict, aviso_tipo: bool) -> str:
    cab = [f"<strong>{html.escape(siglas.get(r['t'], r['t']))} {html.escape(r['n'])}</strong>",
           fecha_corta(r.get("f"))]
    if r.get("s"):
        cab.append(html.escape(r["s"]))
    if r.get("c"):
        cab.append(html.escape(r["c"]))
    marca = (f' <span style="background:#fff3cd;color:#7a5b00;font-size:12px;padding:1px 6px;border-radius:3px">'
             f'{html.escape(etiqueta)}</span>') if etiqueta else ""
    aviso = (' <span style="color:#7a5b00;font-size:12px">(tipo de contrato no consta o mixto)</span>'
             if aviso_tipo else "")
    org = f'<span style="color:{GRIS}">{html.escape(r["o"])}.</span> ' if r.get("o") else ""
    enlaces = []
    if r.get("pdf"):
        enlaces.append(f'<a href="{html.escape(r["pdf"])}" style="color:{AZUL}">PDF</a>')
    if r.get("url"):
        enlaces.append(f'<a href="{html.escape(r["url"])}" style="color:{AZUL}">Ficha oficial</a>')
    enlaces.append(f'<a href="{html.escape(url_buscador(num=r["n"], t=r["t"]))}" style="color:{AZUL}">En el buscador</a>')
    return (f'<li style="margin:0 0 14px">{" · ".join(cab)}{marca}{aviso}<br>'
            f'<span style="font-size:14px">{org}{html.escape(recortar(r.get("d") or r.get("a") or "", LARGO.get(r["t"], 320)))}</span><br>'
            f'<span style="font-size:13px">{" · ".join(enlaces)}</span></li>')


def _resolucion_texto(r: dict, etiqueta: str | None, siglas: dict, aviso_tipo: bool) -> str:
    cab = " · ".join(x for x in (f"{siglas.get(r['t'], r['t'])} {r['n']}", fecha_corta(r.get("f")), r.get("s"),
                                 r.get("c"), f"[{etiqueta}]" if etiqueta else None,
                                 "(tipo de contrato no consta o mixto)" if aviso_tipo else None) if x)
    lineas = [f"- {cab}", f"  {(r['o'] + '. ') if r.get('o') else ''}{recortar(r.get('d') or r.get('a') or '', LARGO.get(r['t'], 320))}"]
    if r.get("pdf"):
        lineas.append(f"  PDF: {r['pdf']}")
    if r.get("url"):
        lineas.append(f"  Ficha oficial: {r['url']}")
    return "\n".join(lineas)


def marcar(cuerpo: str, sitio: str, origen: str) -> str:
    """Añade ?de=ORIGEN a los enlaces a la web, igual en todos los correos, para contar las visitas
    que llegan desde ellos. No toca las fotos ni las páginas de gestión y baja."""
    def poner(m):
        ruta, consulta, ancla = m.group(1) or "/", m.group(2), m.group(3) or ""
        if ruta.startswith(("/uploads/", "/newsletter-")) or re.search(r"[?;&](t|g|de)=[0-9a-z-]{36}|[?;&]de=", consulta or ""):
            return m.group(0)
        return f'href="{sitio}{ruta}{consulta + "&amp;" if consulta else "?"}de={origen}{ancla}"'
    return re.sub(rf'href="{re.escape(sitio)}(/[^"?#]*)?(\?[^"#]*)?(#[^"]*)?"', poner, cuerpo)


def componer(res: list[dict], info: dict, contacto: str, prueba: bool = False,
             enlaces: dict | None = None) -> dict | None:
    """Mensaje para Brevo (subject, htmlContent, textContent, n) o None si ninguna alerta tiene resultados.
    `enlaces`: {"gestion": URL, "baja": URL} de la persona, para el pie."""
    con = [x for x in res if x["hits"]]
    if not con:
        return None
    siglas = info["siglas"]
    desde = date.fromisoformat(info["desde"]) + timedelta(days=1)
    hasta = date.fromisoformat(info["hasta"])
    n = len({k for x in con for k, _, _ in x["hits"]})
    asunto = (f"Resoluciones contractuales: {n} {'nueva' if n == 1 else 'nuevas'} para tus alertas "
              f"({intervalo(desde, hasta)})")
    if prueba:
        asunto = "[Prueba] " + asunto

    partes_html, partes_txt, quedan = [], [], TOPE_CORREO
    for x in res:
        a, hits = x["alerta"], x["hits"]
        busca = describir(a, siglas)
        partes_html.append(f'<h2 style="font-size:19px;line-height:1.3;margin:30px 0 4px;color:{AZUL}">'
                           f'{html.escape(a.get("nombre") or "Alerta")}</h2>'
                           f'<div style="font-size:12px;color:{GRIS};margin:0 0 12px">'
                           + "<br>".join(html.escape(s) for s in busca) + "</div>")
        partes_txt.append(f"\n== {a.get('nombre') or 'Alerta'} ==\n" + "\n".join(busca) + "\n")
        if not hits:
            partes_html.append(f'<p style="font-size:14px;color:{GRIS};margin:0">Nada nuevo esta semana.</p>')
            partes_txt.append("Nada nuevo esta semana.")
            continue
        mostrar = hits[:max(0, min(TOPE_ALERTA, quedan))]
        resto = len(hits) - len(mostrar)
        quedan -= len(mostrar)
        items = []
        for k, r, e in mostrar:
            aviso_tipo = bool(a.get("tipo")) and co.grupo_tipo(r.get("c")) is None
            items.append(_resolucion_html(r, e, siglas, aviso_tipo))
            partes_txt.append(_resolucion_texto(r, e, siglas, aviso_tipo))
        if items:
            partes_html.append('<ul style="padding-left:18px;margin:0">' + "".join(items) + "</ul>")
        if resto:
            enlace = url_buscador(q=a.get("q") or "", t=",".join(a.get("tribunales") or []))
            partes_html.append(f'<p style="font-size:14px;margin:0">Y {resto} más. '
                               f'<a href="{html.escape(enlace)}" style="color:{AZUL}">Consúltalas en el buscador</a>.</p>')
            partes_txt.append(f"Y {resto} más: {enlace}")

    motivo = "Recibes este correo porque te suscribiste a las alertas de resoluciones contractuales de umerez.eu."
    aviso = ("El buscador no es una fuente oficial: antes de citar una resolución, compruébala en la web del tribunal. "
             "La marca «nueva en el índice» señala las resoluciones de más de 60 días que han llegado al índice esta semana.")
    if enlaces:
        gestion_html = (f' <a href="{html.escape(enlaces["gestion"])}" style="color:{AZUL}">Cambiar mis alertas</a> · '
                        f'<a href="{html.escape(enlaces["baja"])}" style="color:{AZUL}">Darme de baja</a>')
        gestion_txt = f"\nCambiar mis alertas: {enlaces['gestion']}\nDarme de baja: {enlaces['baja']}"
    else:
        gestion_html = gestion_txt = ""

    def enlace_pie(ruta: str, texto: str) -> str:
        return f'<a href="{SITIO}/{ruta}/" style="color:{GRIS}">{texto}</a>'
    web_html = (f'En la web tienes también una {enlace_pie("calculadora", "calculadora de plazos")}, '
                f'un {enlace_pie("repertorio", "repertorio")}, '
                f'un {enlace_pie("buscador", "buscador de resoluciones")} '
                f'y los {enlace_pie("blog", "artículos del blog")}, '
                f'que puedes {enlace_pie("newsletter", "recibir por correo")}.')
    web_txt = ("En la web tienes también una calculadora de plazos, un repertorio, un buscador de resoluciones "
               "y los artículos del blog, que puedes recibir por correo:\n"
               f"Calculadora: {SITIO}/calculadora/\nRepertorio: {SITIO}/repertorio/\nBuscador: {BUSCADOR}\n"
               f"Blog: {SITIO}/blog/\nArtículos por correo: {SITIO}/newsletter/")
    intro = (f"{n} {'resolución nueva' if n == 1 else 'resoluciones nuevas'} para tus alertas, "
             f"incorporadas al índice {intervalo(desde, hasta)}.")
    cuerpo = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(asunto)}</title></head>
<body style="margin:0;padding:0;background:#ffffff">
<div style="max-width:640px;margin:0 auto;padding:28px 18px 36px;font-family:{FUENTE};font-size:15px;line-height:1.5;color:{TINTA}">
<div style="font-size:20px;font-weight:700;margin:0 0 20px"><a href="https://umerez.eu" style="color:{TINTA};text-decoration:none">umerez.eu</a>
<span style="font-weight:400;color:{GRIS};font-size:15px"> · alertas de resoluciones contractuales</span></div>
<p style="margin:0 0 6px">{intro}</p>
{''.join(partes_html)}
<div style="margin-top:36px;padding-top:14px;border-top:1px solid #dddddd;font-size:12px;line-height:1.5;color:{GRIS}">
{motivo}{gestion_html}
<div style="margin-top:8px">{web_html}</div>
<div style="margin-top:8px">{aviso}</div>
<div style="margin-top:8px">Esteban Umerez · <a href="mailto:{html.escape(contacto)}" style="color:{GRIS}">{html.escape(contacto)}</a></div></div>
</div></body></html>"""
    texto = (intro + "\n" + "\n".join(partes_txt)
             + f"\n\n--\n{motivo}{gestion_txt}\n\n{web_txt}\n\n{aviso}\n\nEsteban Umerez · {contacto}\n")
    return {"subject": asunto, "htmlContent": marcar(cuerpo, SITIO, "alertas"), "textContent": texto, "n": n}


# ---------------------------------------------------------------- envío

def leer_env(ruta: Path) -> dict:
    cfg = {}
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if linea and not linea.startswith("#") and "=" in linea:
            k, v = linea.split("=", 1)
            cfg[k.strip()] = v.strip().strip('"').strip("'")
    return cfg


def enviar_brevo(cfg: dict, destinatario: str, msg: dict, baja: str | None = None) -> tuple[bool, str]:
    cuerpo = {
        "sender": {"name": cfg["FROM_NAME"], "email": cfg["FROM_EMAIL"]},
        "to": [{"email": destinatario}],
        "replyTo": {"email": cfg.get("REPLY_TO") or cfg["FROM_EMAIL"]},
        "tags": ["alertas"],
        "subject": msg["subject"], "htmlContent": msg["htmlContent"], "textContent": msg["textContent"],
    }
    if baja:  # baja en un clic (RFC 8058): Gmail y Apple Mail hacen POST a esta dirección
        cuerpo["headers"] = {"List-Unsubscribe": f"<{baja}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}
    req = urllib.request.Request("https://api.brevo.com/v3/smtp/email", data=json.dumps(cuerpo).encode("utf-8"),
                                 headers={"api-key": cfg["BREVO_API_KEY"], "Accept": "application/json",
                                          "Content-Type": "application/json", "User-Agent": UA},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return True, json.loads(r.read().decode("utf-8") or "{}").get("messageId", "")
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code} {e.read().decode('utf-8', 'replace')[:300]}"
    except Exception as e:  # red, DNS, timeout
        return False, str(e)


def log(msg: str) -> None:
    linea = f"{datetime.now().isoformat(timespec='seconds')} {msg}"
    print(linea)
    LOG.parent.mkdir(exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(linea + "\n")


class Supabase:
    """Lo justo de la API REST de Supabase (PostgREST) con la clave secreta de la newsletter."""

    def __init__(self, url: str, clave: str):
        self.base = url.rstrip("/") + "/rest/v1/"
        self.cab = {"apikey": clave, "Authorization": f"Bearer {clave}", "Accept": "application/json",
                    "Content-Type": "application/json", "User-Agent": UA}

    def _pedir(self, metodo: str, tabla: str, params: dict | None = None, cuerpo=None, prefer: str = ""):
        url = self.base + tabla + ("?" + urllib.parse.urlencode(params) if params else "")
        cab = dict(self.cab, **({"Prefer": prefer} if prefer else {}))
        datos = json.dumps(cuerpo).encode("utf-8") if cuerpo is not None else None
        with urllib.request.urlopen(urllib.request.Request(url, data=datos, headers=cab, method=metodo),
                                    timeout=30) as r:
            texto = r.read().decode("utf-8")
            return json.loads(texto) if texto else None

    def select(self, tabla: str, **params) -> list:
        return self._pedir("GET", tabla, params)

    def upsert(self, tabla: str, fila: dict) -> None:
        self._pedir("POST", tabla, cuerpo=fila, prefer="return=minimal,resolution=merge-duplicates")


def hace_24h() -> str:
    # Sin «+00:00»: el «+» de las fechas mal codificado ya dio un disgusto en la newsletter.
    return (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")


def enviados_24h(sb: Supabase) -> dict:
    """Correos que han salido por Brevo en las últimas 24 horas, por tipo (para no pasar del cupo diario)."""
    desde = hace_24h()
    return {
        "newsletter": len(sb.select("envios", select="suscriptor_id", enviado_en=f"gte.{desde}", error="is.null")),
        "alertas": len(sb.select("alertas_envios", select="persona_id", enviado_en=f"gte.{desde}", error="is.null")),
        "confirmaciones": len(sb.select("suscriptores", select="id", confirmacion_enviada_en=f"gte.{desde}"))
        + sum(p.get("correos_dia") or 0 for p in
              sb.select("alertas_personas", select="correos_dia", correo_enviado_en=f"gte.{desde}")),
    }


def personas(sb: Supabase, solo: str | None = None) -> list[dict]:
    params = {"select": "id,email,token,alertas_alertas(id,nombre,tema,q,tribunales,sentido,tipo)",
              "estado": "eq.confirmado", "order": "confirmado_en.asc"}
    if solo:
        params["email"] = f"eq.{solo.strip().lower()}"
    out = sb.select("alertas_personas", **params)
    for p in out:
        p["alertas"] = [limpiar_alerta(a) for a in sorted(p.pop("alertas_alertas") or [], key=lambda a: a["id"])]
    return out


def enlaces_de(cfg: dict, token: str) -> dict:
    sitio = (cfg.get("SITE_URL") or "https://umerez.eu").rstrip("/")
    funcion = cfg["SUPABASE_URL"].rstrip("/") + "/functions/v1/alertas"
    return {"gestion": f"{sitio}/alertas/?g={token}", "baja": f"{funcion}/baja?g={token}"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--martes", help="último día de la semana (AAAA-MM-DD); por defecto, hoy")
    ap.add_argument("--simular", metavar="RUTA.html", help="escribe los correos en un fichero; no envía")
    ap.add_argument("--solo", metavar="CORREO", help="solo esta persona")
    ap.add_argument("--prueba", action="store_true", help="envía ya, con [Prueba] en el asunto, sin registrar")
    args = ap.parse_args(argv)
    if args.prueba and not args.solo:
        ap.error("--prueba necesita --solo CORREO")

    martes = date.fromisoformat(args.martes) if args.martes else date.today()
    if not (args.simular or args.prueba or args.martes) and martes.weekday() != 1:
        log(f"Hoy no es martes ({martes}); no se envía nada.")
        return 0

    cfg = leer_env(NEWSLETTER)
    faltan = [k for k in ("SUPABASE_URL", "SUPABASE_SECRET_KEY", "BREVO_API_KEY", "FROM_EMAIL", "FROM_NAME")
              if not cfg.get(k)]
    if faltan:
        log(f"ERROR: faltan en {NEWSLETTER}: {', '.join(faltan)}")
        return 2
    sb = Supabase(cfg["SUPABASE_URL"], cfg["SUPABASE_SECRET_KEY"])
    contacto = cfg.get("REPLY_TO") or cfg["FROM_EMAIL"]
    registrar = not (args.simular or args.prueba)

    try:
        gente = personas(sb, args.solo)
        hechos = set() if not registrar else {
            f["persona_id"] for f in sb.select("alertas_envios", select="persona_id",
                                               semana=f"eq.{martes.isoformat()}", error="is.null")}
    except Exception as e:
        log(f"ERROR al leer Supabase: {e}")
        return 1

    info = novedades_semana(martes)
    if info["retenidas"]:
        log(f"AVISO: {len(info['retenidas'])} resoluciones retenidas por el freno de antigüedad esta semana.")

    correos = []  # (persona, mensaje, resumen)
    for p in gente:
        if p["id"] in hechos:
            continue
        validas = []
        for a in p["alertas"]:
            errores = co.validar(a)
            if errores:
                log(f"AVISO: alerta «{a['nombre']}» de {ocultar(p['email'])} no válida ({' '.join(errores)}); se omite.")
            else:
                validas.append(a)
        res = aplicar(validas, info)
        msg = componer(res, info, contacto, prueba=args.prueba, enlaces=enlaces_de(cfg, p["token"]))
        if msg:
            correos.append((p, msg, ", ".join(f"{x['alerta']['nombre']}: {len(x['hits'])}" for x in res)))

    cab = (f"semana {info['desde']}→{info['hasta']}: {info['novedades']} novedades, {len(gente)} personas"
           f"{' (ya hechas: ' + str(len(hechos)) + ')' if hechos else ''}, {len(correos)} con resultados")

    if args.simular:
        bloques = [f'<p style="font-family:sans-serif;background:#eee;padding:6px">Para {html.escape(ocultar(p["email"]))}'
                   f' · {html.escape(m["subject"])}</p>{m["htmlContent"]}' for p, m, _ in correos]
        Path(args.simular).write_text("<hr>".join(bloques) or "<p>Sin resultados: no se enviaría nada.</p>",
                                      encoding="utf-8")
        log(f"Simulación {cab}. HTML: {args.simular}")
        return 0
    if not correos:
        log(f"Envío {cab}; nada que enviar.")
        return 0

    try:
        cuenta = enviados_24h(sb)
    except Exception as e:
        log(f"ERROR al contar los envíos de las últimas 24 horas: {e}")
        return 1
    hueco = int(cfg.get("TOPE_DIARIO") or 280) - sum(cuenta.values()) - RESERVA
    if hueco < len(correos):
        log(f"AVISO: cupo de Brevo ({cuenta}, tope {cfg.get('TOPE_DIARIO') or 280}, reserva {RESERVA}): "
            f"caben {max(hueco, 0)} de {len(correos)} correos; el resto queda pendiente "
            f"(python3 -m alertas.enviar --martes {martes.isoformat()} cuando haya cupo).")
        correos = correos[:max(hueco, 0)]

    fallos = 0
    for p, msg, resumen in correos:
        enl = enlaces_de(cfg, p["token"])
        ok, detalle = enviar_brevo(cfg, p["email"], msg, baja=enl["baja"])
        if registrar:
            try:
                sb.upsert("alertas_envios", {"persona_id": p["id"], "semana": martes.isoformat(),
                                             "enviado_en": datetime.now(timezone.utc).isoformat(),
                                             "resoluciones": msg["n"], "id_mensaje": detalle if ok else None,
                                             "error": None if ok else detalle[:500]})
            except Exception as e:
                log(f"ERROR al anotar el envío a {ocultar(p['email'])}: {e}")
        if ok:
            log(f"Enviado{' (prueba)' if args.prueba else ''} a {ocultar(p['email'])}: {msg['n']} resoluciones "
                f"({resumen}); Brevo {detalle}")
        else:
            fallos += 1
            log(f"ERROR al enviar a {ocultar(p['email'])} por Brevo: {detalle}")
    log(f"Envío {cab}; enviados {len(correos) - fallos}, fallidos {fallos}.")
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
