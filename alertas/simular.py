"""Simulación de las alertas sobre el historial real del índice (fase 1: sin datos personales, sin enviar nada).

Rehace el registro de entradas desde git, aplica las reglas de novedad (alertas/reglas.py) y cuenta, para unas
alertas de ejemplo, qué habría llegado cada martes. Escribe un informe en Markdown.

    python3 -m alertas.simular --informe /ruta/informe.md [--pendientes /ruta/a/otro/docs/data]

Con --pendientes, añade como pasada nocturna hipotética del día siguiente a la última lo que haya en esa carpeta
y no esté aún en el historial (por ejemplo, cambios sin commitear de la copia principal).
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from . import coincidencia as co
from . import entradas as en
from . import reglas

TOPE_ALERTA, TOPE_CORREO = 15, 30

ALERTAS = [
    {"nombre": f"Tema: {t['nombre']}", "tema": tid} for tid, t in co.temas().items()
] + [
    {"nombre": "OARC y Madrid: ofertas anormalmente bajas", "tema": "ofertas-anormalmente-bajas",
     "tribunales": ["oarc", "madrid"]},
    {"nombre": "Todo lo del TACP Madrid", "tribunales": ["madrid"]},
    {"nombre": "Término libre: \"baja temeraria\"", "q": "\"baja temeraria\""},
    {"nombre": "Término libre: IVA", "q": "IVA"},
    {"nombre": "Término libre: solvencia, solo obras", "q": "solvencia", "tipo": ["obras"]},
]


def martes_de_envio(primero: date, ultimo: date) -> list[date]:
    d = primero + timedelta(days=(1 - primero.weekday()) % 7)
    out = []
    while d <= ultimo + timedelta(days=6):
        out.append(d)
        d += timedelta(days=7)
    return out


def _fecha(f) -> str:
    return date.fromisoformat(f).strftime("%d/%m/%Y") if f else "sin fecha"


def tabla(cabecera: list[str], filas: list[list]) -> str:
    out = ["| " + " | ".join(cabecera) + " |", "|" + "|".join("---" for _ in cabecera) + "|"]
    out += ["| " + " | ".join(str(x) for x in f) + " |" for f in filas]
    return "\n".join(out)


def informe_glosario(todos: dict[str, dict]) -> str:
    cat = [co.norm(" ".join(str(r.get(k) or "") for k in "doasc")) for r in todos.values() if r["t"] == "cataluna"]
    resto = [co.norm(" ".join(str(r.get(k) or "") for k in "doasc")) for r in todos.values() if r["t"] != "cataluna"]
    filas = []
    for es, cas in co.glosario().items():
        n_es = sum(1 for h in resto if co.aparece(es, h))
        for ca in cas:
            n_ca = sum(1 for h in cat if co.aparece(ca, h))
            filas.append([es, ca, n_es, n_ca, "revisar" if n_ca == 0 else ""])
    return tabla(["Castellano", "Catalán", "Apariciones fuera de Cataluña", "Apariciones en Cataluña", ""], filas)


def informe_temas(todos: dict[str, dict], siglas: dict[str, str]) -> str:
    filas = []
    regs = [(r, co.texto_buscable(r, siglas.get(r["t"], ""))) for r in todos.values() if (r.get("f") or "") >= "2026-01-01"]
    for tid, t in co.temas().items():
        es = [co.norm(v) for v in t["es"]]
        total = [(r, h) for r, h in regs if any(v in h for v in t["variantes"])]
        solo_ca = [1 for r, h in total if not any(v in h for v in es)]
        cat = sum(1 for r, _ in total if r["t"] == "cataluna")
        filas.append([t["nombre"], len(total), cat, len(solo_ca), f"{len(total) / 50:.1f}".replace(".", ",")])
    return tabla(["Tema", "Resoluciones de 2026", "De Cataluña", "Halladas solo por la variante catalana",
                  "Media semanal"], filas)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--informe", required=True)
    ap.add_argument("--pendientes", help="carpeta docs/data con cambios aún no commiteados")
    ap.add_argument("--desde", default="2026-10-27", help="primer martes de envío simulado")
    args = ap.parse_args(argv)

    registro, primeros = en.reconstruir(con_registros=True)
    ultima = max(v[0] for v in registro.values())
    nota_pendientes = ""
    if args.pendientes:
        hipotetica = (date.fromisoformat(ultima) + timedelta(days=1)).isoformat()
        regs = en.registros_de_ficheros(Path(args.pendientes))
        nuevas = en.registrar(registro, regs, hipotetica, "n")
        for k in nuevas:
            primeros[k] = regs[k]
        nota_pendientes = (f"Se ha añadido una pasada nocturna hipotética del {_fecha(hipotetica)} con {len(nuevas)} resoluciones "
                           f"que están en `{args.pendientes}` sin commitear.")
        ultima = hipotetica

    meta = json.loads((en.DATOS / "meta.json").read_text(encoding="utf-8"))
    siglas = {t["id"]: t.get("siglas", t["id"]) for t in meta["tribunales"]}
    envios = [d for d in martes_de_envio(date.fromisoformat(args.desde), date.fromisoformat(ultima))]

    filas_reglas, por_alerta, ejemplos = [], {a["nombre"]: [] for a in ALERTAS}, {}
    retenidas_total, tardias = [], []
    for martes in envios:
        desde, hasta = (martes - timedelta(days=7)).isoformat(), martes.isoformat()
        sel = reglas.seleccionar(registro, primeros, desde, hasta)
        nov = sel["novedades"]
        etiquetadas = sum(1 for _, _, e in nov if e)
        parcial = " (parcial)" if hasta > ultima else ""
        filas_reglas.append([martes.strftime("%d/%m") + parcial, len(nov), sel["a_mano"], len(sel["antiguas"]),
                             len(sel["retenidas"]), etiquetadas])
        retenidas_total += sel["retenidas"]
        tardias += [(k, r) for k, r, e in nov if e]
        for a in ALERTAS:
            hits = [(k, r, e) for k, r, e in nov if co.coincide(a, r, co.texto_buscable(r, siglas.get(r["t"], "")))]
            por_alerta[a["nombre"]].append(len(hits))
            if hits:
                ejemplos[a["nombre"]] = (martes, hits)

    lineas = [
        "# Simulación de las alertas sobre el historial del índice",
        "",
        f"Generado el {date.today().strftime('%d/%m/%Y')} con `python3 -m alertas.simular`. Sin datos personales y sin "
        "enviar nada. El registro de entradas se rehace desde el historial de git del repositorio.",
        "",
        f"Registro: {len(registro)} claves. Última entrada: {date.fromisoformat(ultima).strftime('%d/%m/%Y')}. "
        + nota_pendientes,
        "",
        "## 1. Reglas de novedad, envío a envío",
        "",
        "Cada martes recoge lo que entró en el índice desde el martes anterior (pasadas del miércoles al martes).",
        "",
        tabla(["Martes", "Novedades", "Silenciadas (pasada a mano)", "Fuera de 12 meses", "Retenidas por el freno",
               "Con etiqueta «nueva en el índice»"], filas_reglas),
        "",
        "## 2. Alertas de ejemplo: resoluciones por envío",
        "",
        f"En negrita, los envíos que superan el tope de {TOPE_ALERTA} por alerta (el resto iría en «y N más»).",
        "",
        tabla(["Alerta"] + [d.strftime("%d/%m") for d in envios] + ["Media"],
              [[n] + [f"**{x}**" if x > TOPE_ALERTA else x for x in v] + [f"{sum(v) / len(v):.1f}".replace(".", ",")]
               for n, v in por_alerta.items()]),
        "",
        "## 3. Último envío con resultados de cada alerta",
        "",
    ]
    for nombre, (martes, hits) in ejemplos.items():
        lineas.append(f"**{nombre}** (martes {martes.strftime('%d/%m')}):")
        lineas.append("")
        for k, r, e in hits[:TOPE_ALERTA]:
            obj = (r.get("d") or "").replace("|", "/")[:160]
            lineas.append(f"- {siglas.get(r['t'], r['t'])} {r['n']} · {_fecha(r.get('f'))}"
                          f"{' · *' + e + '*' if e else ''} · {obj}")
        if len(hits) > TOPE_ALERTA:
            lineas.append(f"- *y {len(hits) - TOPE_ALERTA} más*")
        lineas.append("")
    lineas += [
        "## 4. Retenidas por el freno",
        "",
        (f"{len(retenidas_total)} resoluciones. Por noche y tribunal: "
         + ", ".join(f"{f} {t} ({n})" for (f, t), n in Counter((x[2], x[1]['t']) for x in retenidas_total).items())
         if retenidas_total else "Ninguna."),
        "",
        "## 5. Temas: alcance en 2026 y aportación de las variantes catalanas",
        "",
        informe_temas(primeros | en.registros_de_ficheros(), siglas),
        "",
        "## 6. Glosario: apariciones de cada variante",
        "",
        "«revisar» marca las variantes catalanas que no aparecen ni una vez en el índice de Cataluña.",
        "",
        informe_glosario(en.registros_de_ficheros()),
        "",
    ]
    Path(args.informe).write_text("\n".join(lineas), encoding="utf-8")
    print(f"Informe: {args.informe}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
