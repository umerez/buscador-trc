"""Qué entradas del índice cuentan como novedad para las alertas (decisión D4).

- Solo las de la pasada nocturna (origen «n»): las pasadas a mano y la carga inicial no avisan nunca.
- Solo resoluciones fechadas en los 12 meses anteriores a su entrada en el índice.
- Freno: si una noche un tribunal mete más de 5 resoluciones de más de 6 meses, esas se retienen para revisión.
- Las que entran con más de 60 días de retraso llevan la etiqueta «nueva en el índice».
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

MAX_ANTIGUEDAD_DIAS = 365
FRENO_ANTIGUEDAD_DIAS = 183
FRENO_MAXIMO = 5
ETIQUETA_DIAS = 60
ETIQUETA = "nueva en el índice"


def _dias(entrada: str, f: str | None) -> int | None:
    if not f:
        return None
    try:
        return (date.fromisoformat(entrada) - date.fromisoformat(f)).days
    except ValueError:
        return None


def seleccionar(entradas: dict[str, list[str]], registros: dict[str, dict], desde: str, hasta: str) -> dict:
    """Novedades con entrada en (desde, hasta], fechas AAAA-MM-DD.

    Devuelve {"novedades": [(clave, registro, etiqueta|None)], "a_mano": n, "antiguas": [...], "retenidas": [...]}."""
    candidatas, a_mano = [], 0
    for k, (fecha, origen) in entradas.items():
        if not (desde < fecha <= hasta):
            continue
        if origen != "n":
            a_mano += 1
            continue
        if k in registros:
            candidatas.append((k, registros[k], fecha))

    antiguas, por_noche = [], defaultdict(list)
    vigentes = []
    for k, r, fecha in candidatas:
        dias = _dias(fecha, r.get("f"))
        if dias is not None and dias > MAX_ANTIGUEDAD_DIAS:
            antiguas.append((k, r, fecha))
            continue
        vigentes.append((k, r, fecha, dias))
        if dias is not None and dias > FRENO_ANTIGUEDAD_DIAS:
            por_noche[(fecha, r["t"])].append(k)
    frenadas = {k for ks in por_noche.values() if len(ks) > FRENO_MAXIMO for k in ks}

    novedades, retenidas = [], []
    for k, r, fecha, dias in vigentes:
        if k in frenadas:
            retenidas.append((k, r, fecha))
        else:
            novedades.append((k, r, ETIQUETA if dias is not None and dias > ETIQUETA_DIAS else None))
    return {"novedades": novedades, "a_mano": a_mano, "antiguas": antiguas, "retenidas": retenidas}
