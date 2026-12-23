"""Coincidencia de una alerta con una resolución del índice.

Una alerta es un dict:

    {"nombre": "...", "tema": "ofertas-anormalmente-bajas", "q": "texto libre",
     "tribunales": ["oarc", "madrid"], "sentido": ["estima"], "tipo": ["obras"]}

Todos los campos salvo `nombre` son opcionales; vacío = sin filtro. Dentro de un criterio basta una opción
(Madrid u OARC); entre criterios deben cumplirse todos. El texto libre funciona como el buscador: todas las
palabras deben aparecer, las comillas buscan una frase, sin acentos ni mayúsculas, y los términos de hasta tres
letras se buscan como palabra entera. Cada término se amplía con sus equivalentes catalanes del glosario.
"""
from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

CARPETA = Path(__file__).resolve().parent
MAX_TERMINOS = 5
MIN_LETRAS = 3
GRUPOS_TIPO = ("servicios", "suministros", "obras", "concesiones")
SENTIDOS = ("estima", "parcial", "desestima", "inadmite", "archivo", "otros")

# Palabras que casarían con casi todo. Castellano y catalán (las resoluciones catalanas llegan en catalán).
PALABRAS_VACIAS = set("""
a al ante bajo con contra de del desde durante e el en entre es esa ese esta este hacia hasta la las lo los mas
mediante ni no o os para pero por que se segun si sin sobre su sus tras u un una uno unos unas y ya
als amb dels els les per pel pels i o ho que es se un una uns unes
""".split())


def norm(s) -> str:
    """Igual que el buscador (minúsculas, sin acentos) y además unifica el apóstrofo tipográfico."""
    s = unicodedata.normalize("NFD", str(s or "").lower().replace("\u2019", "'"))
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


# Comillas curvas (las que pone el teclado del móvil) y angulares: valen lo mismo que las rectas.
COMILLAS = re.compile("[\u201c\u201d\u201e\u201f\u00ab\u00bb\u2033]")


def terminos(q: str) -> list[str]:
    q = COMILLAS.sub('"', q or "")
    return [norm(a or b) for a, b in re.findall(r'"([^"]+)"|(\S+)', q) if norm(a or b)]


def corto(t: str) -> bool:
    return len(t) <= MIN_LETRAS and not re.search(r"\s", t)


@lru_cache(maxsize=None)
def _patron(t: str):
    return re.compile(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])") if corto(t) else None


def aparece(t: str, h: str) -> bool:
    p = _patron(t)
    return bool(p.search(h)) if p else t in h


def clasificar_sentido(s) -> str:
    """Los mismos grupos que el buscador (docs/app.js, clasificar)."""
    t = norm(s)
    if not t:
        return ""
    if "parcial" in t:
        return "parcial"
    if "desestim" in t:
        return "desestima"
    if re.search(r"inadmi|inadmet|inadmis", t):
        return "inadmite"
    if re.search(r"desist|perd(a|ida)|perdua|archiv|arquiv|conclus|sin objeto|sense objecte|terminaci|finalitz|renunci", t):
        return "archivo"
    if "estim" in t:
        return "estima"
    return "otros"


def grupo_tipo(c) -> str | None:
    """Servicios, suministros, obras o concesiones. None si no se informa o es mixto, acuerdo marco u otro:
    en ese caso la resolución pasa con cualquier filtro de tipo (decisión D2)."""
    t = norm(c)
    if not t or re.search(r"mixt|acuerdo marco|acord marc", t):
        return None
    if re.search(r"concesi|concessi|gestion (de )?(los )?servicios? public|g\.s\.p", t):
        return "concesiones"
    if re.search(r"suministr|subministr", t):
        return "suministros"
    if re.search(r"\bobra|\bobres\b", t):
        return "obras"
    if re.search(r"servic|serveis|servei", t):
        return "servicios"
    return None


@lru_cache(maxsize=None)
def temas() -> dict[str, dict]:
    datos = json.loads((CARPETA / "temas.json").read_text(encoding="utf-8"))
    out = {}
    for t in datos["temas"]:
        t = dict(t, variantes=tuple(dict.fromkeys(norm(v) for v in t["es"] + t["ca"])))
        out[t["id"]] = t
    return out


@lru_cache(maxsize=None)
def glosario() -> dict[str, tuple[str, ...]]:
    out: dict[str, tuple[str, ...]] = {}
    for linea in (CARPETA / "glosario.tsv").read_text(encoding="utf-8").splitlines():
        if not linea.strip() or linea.startswith("#"):
            continue
        es, _, ca = linea.partition("\t")
        out[norm(es.strip())] = tuple(norm(v.strip()) for v in ca.split("|") if v.strip())
    return out


def variantes(t: str) -> tuple[str, ...]:
    """El término y sus equivalentes catalanes (si el glosario los tiene)."""
    return tuple(dict.fromkeys((t,) + glosario().get(t, ())))


def texto_buscable(r: dict, siglas: str = "") -> str:
    """El mismo texto que busca la página (docs/app.js, campo _h)."""
    return norm(" \u0001 ".join(str(x) for x in (r.get("n"), r.get("r"), r.get("d"), r.get("o"), r.get("a"),
                                                   r.get("s"), r.get("c"), siglas) if x))


def validar(alerta: dict) -> list[str]:
    """Errores que el formulario debe mostrar antes de guardar la alerta (vacío si es válida)."""
    errores = []
    ts = terminos(alerta.get("q", ""))
    if not alerta.get("tema") and not ts and not alerta.get("tribunales"):
        errores.append("Elige un tema, escribe algún término o marca al menos un tribunal.")
    if alerta.get("tema") and alerta["tema"] not in temas():
        errores.append("El tema no existe.")
    if len(ts) > MAX_TERMINOS:
        errores.append(f"Como máximo {MAX_TERMINOS} términos.")
    for t in ts:
        if t in PALABRAS_VACIAS:
            errores.append(f"«{t}» casaría con casi todas las resoluciones: quítalo.")
        elif len(t) < MIN_LETRAS:
            errores.append(f"«{t}» es demasiado corto: los términos necesitan al menos {MIN_LETRAS} letras.")
    for s in alerta.get("sentido") or []:
        if s not in SENTIDOS:
            errores.append(f"Sentido desconocido: {s}.")
    for g in alerta.get("tipo") or []:
        if g not in GRUPOS_TIPO:
            errores.append(f"Tipo de contrato desconocido: {g}.")
    return errores


def coincide(alerta: dict, r: dict, h: str | None = None) -> bool:
    """¿Casa la resolución `r` con la alerta? `h` es su texto buscable, si ya se ha calculado."""
    if alerta.get("tribunales") and r["t"] not in alerta["tribunales"]:
        return False
    if alerta.get("sentido") and clasificar_sentido(r.get("s")) not in alerta["sentido"]:
        return False
    if alerta.get("tipo"):
        g = grupo_tipo(r.get("c"))
        if g is not None and g not in alerta["tipo"]:
            return False
    h = texto_buscable(r) if h is None else h
    if alerta.get("tema") and not any(v in h for v in temas()[alerta["tema"]]["variantes"]):
        return False
    for t in terminos(alerta.get("q", "")):
        if not any(aparece(v, h) for v in variantes(t)):
            return False
    return True


def que_se_busca(alerta: dict) -> list[str]:
    """Lo que la página de gestión enseña: cada término con las variantes que se añaden (decisión D1)."""
    out = []
    if alerta.get("tema"):
        t = temas()[alerta["tema"]]
        out.append(f"Tema «{t['nombre']}»: " + ", ".join(t["variantes"]))
    for t in terminos(alerta.get("q", "")):
        v = variantes(t)
        out.append(f"«{t}»" + (f", también: {', '.join(v[1:])}" if len(v) > 1 else ""))
    return out
