"""Vocabulario público de las alertas para la página /alertas/ de umerez.eu (decisión D1: enseñar qué se busca).

Escribe docs/alertas/vocabulario.json (GitHub Pages) con los temas y sus variantes, el glosario castellano-catalán,
los tribunales, los sentidos y los tipos de contrato. Hay que volver a generarlo cuando cambien temas.json o
glosario.tsv (las pruebas avisan si está desfasado):

    python3 -m alertas.vocabulario
"""
from __future__ import annotations

import json

from . import coincidencia as co
from . import entradas as en

RUTA = en.RAIZ / "docs" / "alertas" / "vocabulario.json"
NOMBRE_SENTIDO = {"estima": "Estimación", "parcial": "Estimación parcial", "desestima": "Desestimación",
                  "inadmite": "Inadmisión", "archivo": "Desistimiento, pérdida de objeto o archivo", "otros": "Otros"}


def generar() -> dict:
    datos = json.loads((co.CARPETA / "temas.json").read_text(encoding="utf-8"))
    glosario = {}
    for linea in (co.CARPETA / "glosario.tsv").read_text(encoding="utf-8").splitlines():
        if linea.strip() and not linea.startswith("#"):
            es, _, ca = linea.partition("\t")
            glosario[co.norm(es.strip())] = [v.strip() for v in ca.split("|") if v.strip()]
    meta = json.loads((en.DATOS / "meta.json").read_text(encoding="utf-8"))
    return {
        "temas": [{"id": t["id"], "nombre": t["nombre"], "es": t["es"], "ca": t["ca"]} for t in datos["temas"]],
        "glosario": glosario,
        "tribunales": [{"id": t["id"], "siglas": t.get("siglas", t["id"]), "nombre": t.get("nombre", "")}
                       for t in meta["tribunales"]],
        "sentidos": [{"id": s, "nombre": NOMBRE_SENTIDO[s]} for s in co.SENTIDOS],
        "tipos": list(co.GRUPOS_TIPO),
        "limites": {"alertas": 3, "terminos": co.MAX_TERMINOS, "min_letras": co.MIN_LETRAS},
        "palabras_vacias": sorted(co.PALABRAS_VACIAS),
    }


def texto() -> str:
    return json.dumps(generar(), ensure_ascii=False, indent=1) + "\n"


def main() -> int:
    RUTA.parent.mkdir(exist_ok=True)
    RUTA.write_text(texto(), encoding="utf-8")
    print(f"Vocabulario: {RUTA}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
