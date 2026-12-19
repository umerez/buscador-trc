"""Avisos de novedades de hacienda.gob.es como fuente del índice del TACRC.

El portal del Ministerio de Hacienda tiene un servicio de suscripción por correo (botón «Suscribirse» de la página
del buscador del TACRC). Cada aviso («Novedades Hacienda.gob.es», de notificacionesPortal@app.hacienda.gob.es) trae
una tabla «Resoluciones del TACRC» con una fila por resolución publicada: el texto «Resolución 1822/2026», el enlace
directo al PDF (cuyo nombre lleva recurso, número y fecha) y la fecha y hora de publicación. Algunos avisos traen
además otras secciones (OIReScon…), que se ignoran.

Este módulo lee esos avisos del buzón donde llegan (IMAP, en solo lectura: no marca, no mueve ni borra nada) y
guarda lo que interesa en `tacrc_avisos.tsv`, junto a este fichero. `tacrc.py` lee esa lista en cada pasada. Al
repositorio solo va la lista (enlaces públicos, números y fechas de publicación); los correos no.

La configuración del buzón NO está en el repositorio (es público): se lee de `~/.config/buscador-trc/avisos.json`

    {"servidor": "imap.ejemplo.es", "usuario": "buzon@ejemplo.es", "carpeta": "INBOX.Suscripciones"}

y la contraseña, del Llavero de macOS (entrada de Internet con ese servidor y ese usuario), igual que el gestor de
correo. `carpeta` es opcional: si falta, se busca una carpeta que se llame «Suscripciones».

Uso:
    python3 -m scrapers.tacrc_avisos                    # lee el buzón y actualiza la lista
    python3 -m scrapers.tacrc_avisos --simulacro        # lee el buzón y dice qué añadiría, sin escribir
    python3 -m scrapers.tacrc_avisos --eml a.eml b.eml  # carga avisos guardados como .eml

Las líneas que empiezan por «AVISO:» las recoge el resumen de la pasada nocturna (logs/ultimo_estado.txt).
"""
from __future__ import annotations

import argparse
import email
import html
import imaplib
import json
import re
import subprocess
import sys
from datetime import datetime
from email import policy
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import unquote

REMITENTE = "notificacionesportal@app.hacienda.gob.es"
LISTA = Path(__file__).with_name("tacrc_avisos.tsv")
CONFIG = Path.home() / ".config" / "buscador-trc" / "avisos.json"
CABECERA = (
    "# Resoluciones del TACRC anunciadas en los avisos de novedades de hacienda.gob.es (scrapers/tacrc_avisos.py).\n"
    "# Columnas: nº de resolución según el aviso, fecha y hora de publicación, URL del PDF. Solo se añaden líneas.\n"
)

# fila de la tabla: <a href="…/TACRC/Resoluciones/…pdf">Resolución 1822/2026</a></td> <td …>18/11/2026 13:44</td>
RE_FILA = re.compile(
    r'<a\s+href="(?P<url>[^"]*/tacrc/[^"]+)"[^>]*>(?P<texto>[^<]*)</a>\s*</td>\s*<td[^>]*>(?P<fecha>[^<]*)</td>',
    re.I,
)
RE_ENLACE = re.compile(r'<a\s+href="(?P<url>[^"]*/tacrc/[^"]+\.pdf)"', re.I)
RE_SECCION = re.compile(r"Resoluciones\s+del\s+TACRC", re.I)
RE_NUMERO = re.compile(r"(\d{1,4})\s*/\s*(\d{4})")


def _numero(texto: str) -> Optional[str]:
    m = RE_NUMERO.search(texto or "")
    return f"{int(m.group(1))}/{m.group(2)}" if m else None


def _publicado(texto: str) -> str:
    """«18/11/2026 13:44» → «2026-11-18T13:44» (si no encaja, el texto tal cual)."""
    texto = (texto or "").strip()
    for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y"):
        try:
            return datetime.strptime(texto, fmt).isoformat(timespec="minutes")
        except ValueError:
            pass
    return texto


def extraer(cuerpo_html: str) -> Tuple[List[Dict[str, str]], bool]:
    """Filas del TACRC de un aviso: [{n, publicado, url}], y si el aviso tiene la sección «Resoluciones del TACRC»."""
    filas: List[Dict[str, str]] = []
    vistos = set()
    for m in RE_FILA.finditer(cuerpo_html):
        url = html.unescape(m.group("url")).strip()
        if not url.lower().endswith(".pdf") or url in vistos:
            continue
        vistos.add(url)
        filas.append({"n": _numero(m.group("texto")) or "", "publicado": _publicado(m.group("fecha")), "url": url})
    # enlaces a PDF del TACRC fuera del formato de fila conocido: se guardan igual, sin nº ni fecha de publicación
    for m in RE_ENLACE.finditer(cuerpo_html):
        url = html.unescape(m.group("url")).strip()
        if url not in vistos:
            vistos.add(url)
            filas.append({"n": "", "publicado": "", "url": url})
    return filas, bool(RE_SECCION.search(cuerpo_html))


def _cuerpo(raw: bytes) -> Tuple[str, str]:
    """(fecha del correo, HTML del cuerpo) de un mensaje en bruto."""
    msg = email.message_from_bytes(raw, policy=policy.default)
    parte = msg.get_body(("html",))
    return str(msg.get("Date", "")), (parte.get_content() if parte else "")


def _es_aviso(raw: bytes) -> bool:
    msg = email.message_from_bytes(raw, policy=policy.default)
    return REMITENTE in str(msg.get("From", "")).lower()


# ------------------------------------------------------------------ lista

def leer_lista(ruta: Optional[Path] = None) -> List[Dict[str, str]]:
    ruta = ruta or LISTA
    if not ruta.exists():
        return []
    filas = []
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        if not linea.strip() or linea.startswith("#"):
            continue
        partes = linea.split("\t")
        if len(partes) == 3:
            filas.append({"n": partes[0], "publicado": partes[1], "url": partes[2]})
    return filas


def _clave(url: str) -> str:
    return unquote(url).strip().lower()


def fusionar(nuevas: List[Dict[str, str]], ruta: Optional[Path] = None, escribir: bool = True) -> List[Dict[str, str]]:
    """Añade a la lista las filas cuya URL no estaba. Devuelve las añadidas."""
    ruta = ruta or LISTA
    actuales = leer_lista(ruta)
    claves = {_clave(f["url"]) for f in actuales}
    añadidas = []
    for f in nuevas:
        if _clave(f["url"]) not in claves:
            claves.add(_clave(f["url"]))
            añadidas.append(f)
    if añadidas and escribir:
        todas = actuales + añadidas

        def orden(f):
            m = RE_NUMERO.search(f["n"])
            return (int(m.group(2)), int(m.group(1))) if m else (9999, 0)

        todas.sort(key=orden)
        tmp = ruta.with_suffix(".tmp")
        tmp.write_text(CABECERA + "".join(f"{f['n']}\t{f['publicado']}\t{f['url']}\n" for f in todas), encoding="utf-8")
        tmp.replace(ruta)
    return añadidas


# ------------------------------------------------------------------ buzón

def _config() -> Dict[str, str]:
    if not CONFIG.exists():
        raise LookupError(f"no hay configuración del buzón en {CONFIG}")
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    if not cfg.get("servidor") or not cfg.get("usuario"):
        raise LookupError(f"{CONFIG} debe tener «servidor» y «usuario»")
    return cfg


def _contrasena(servidor: str, usuario: str) -> str:
    r = subprocess.run(["security", "find-internet-password", "-a", usuario, "-s", servidor, "-w"],
                       capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout.strip():
        raise LookupError(f"no hay contraseña en el Llavero para {servidor} (entrada de Internet)")
    return r.stdout.strip()


def _nombre_carpeta(linea: bytes) -> str:
    """Nombre de carpeta de una respuesta LIST: (\\HasNoChildren) "." "INBOX.Suscripciones"."""
    texto = linea.decode("utf-8", "replace")
    m = re.search(r'"([^"]*)"\s*$', texto) or re.search(r"(\S+)\s*$", texto)
    return m.group(1) if m else texto


def _buscar_carpeta(imap: imaplib.IMAP4) -> str:
    tipo, lineas = imap.list()
    if tipo != "OK":
        raise RuntimeError("el servidor no devolvió la lista de carpetas")
    nombres = [_nombre_carpeta(l) for l in lineas if isinstance(l, bytes)]
    candidatas = [n for n in nombres if re.search(r"(^|[./])Suscripciones$", n, re.I)]
    candidatas.sort(key=lambda n: (not n.upper().startswith("INBOX"), len(n)))
    if not candidatas:
        raise LookupError("no hay ninguna carpeta «Suscripciones» en el buzón")
    return candidatas[0]


def leer_buzon() -> Tuple[List[bytes], str]:
    """Mensajes en bruto de los avisos de Hacienda en la carpeta de suscripciones, sin modificar nada."""
    cfg = _config()
    imap = imaplib.IMAP4_SSL(cfg["servidor"], int(cfg.get("puerto", 993)), timeout=60)
    try:
        imap.login(cfg["usuario"], _contrasena(cfg["servidor"], cfg["usuario"]))
        carpeta = cfg.get("carpeta") or _buscar_carpeta(imap)
        tipo, _ = imap.select(f'"{carpeta}"', readonly=True)        # EXAMINE: no cambia marcas
        if tipo != "OK":
            raise LookupError(f"no se pudo abrir la carpeta {carpeta}")
        tipo, datos = imap.search(None, "FROM", f'"{REMITENTE}"')
        ids = datos[0].split() if tipo == "OK" and datos and datos[0] else []
        mensajes = []
        for i in ids:
            tipo, partes = imap.fetch(i, "(BODY.PEEK[])")
            for p in partes or []:
                if isinstance(p, tuple) and len(p) == 2:
                    mensajes.append(p[1])
        return mensajes, carpeta
    finally:
        try:
            imap.logout()
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------ main

def procesar(mensajes: List[bytes]) -> Tuple[List[Dict[str, str]], List[str], int]:
    """Filas de todos los avisos, incidencias y nº de avisos leídos."""
    filas: List[Dict[str, str]] = []
    incidencias: List[str] = []
    leidos = 0
    for raw in mensajes:
        if not _es_aviso(raw):
            continue
        leidos += 1
        fecha, cuerpo = _cuerpo(raw)
        f, con_seccion = extraer(cuerpo)
        if con_seccion and not f:
            incidencias.append(f"el aviso del {fecha} tiene la sección del TACRC pero no se ha sacado ningún enlace "
                               "(¿ha cambiado el formato?)")
        sin_numero = [x["url"] for x in f if not x["n"]]
        if sin_numero:
            incidencias.append(f"el aviso del {fecha} tiene {len(sin_numero)} enlaces sin nº de resolución reconocible")
        filas.extend(f)
    return filas, incidencias, leidos


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--eml", nargs="+", type=Path, help="cargar avisos guardados como .eml en lugar de leer el buzón")
    ap.add_argument("--simulacro", action="store_true", help="no escribe la lista")
    args = ap.parse_args(argv)

    try:
        if args.eml:
            mensajes, origen = [p.read_bytes() for p in args.eml], f"{len(args.eml)} ficheros .eml"
        else:
            mensajes, origen = leer_buzon()
    except LookupError as e:
        print(f"AVISO: avisos TACRC sin leer: {e}")
        return 0
    except (OSError, imaplib.IMAP4.error, RuntimeError) as e:
        print(f"AVISO: avisos TACRC sin leer: error del buzón: {e}")
        return 1

    filas, incidencias, leidos = procesar(mensajes)
    añadidas = fusionar(filas, escribir=not args.simulacro)
    total = len(leer_lista()) + (len(añadidas) if args.simulacro else 0)
    print(f"Avisos TACRC ({origen}): {leidos} avisos, {len(filas)} resoluciones, "
          f"{len(añadidas)} nuevas en la lista{' (simulacro)' if args.simulacro else ''}; total {total}.")
    for f in añadidas:
        print(f"  + {f['n'] or '¿?'}  {f['publicado']}  {unquote(f['url']).rsplit('/', 1)[-1]}")
    for inc in incidencias:
        print(f"AVISO: avisos TACRC: {inc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
