#!/usr/bin/env python3
"""Diagnóstico del TACP de Madrid: qué devuelve el buscador para un día concreto.

Uso:  .venv/bin/python ops/diagnosticar_dia_madrid.py 2026-01-15

Lee el día tres veces (el orden del buscador no es estable) y dice cuántas filas declara el contador, cuántas
fichas distintas se ven en total, y qué números salen repetidos con fichas distintas (título mal tecleado).
Sirve para entender por qué un día sigue sin cuadrar tras repetir la lectura.
"""
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scrapers import madrid  # noqa: E402
from scrapers.base import Sesion  # noqa: E402

dia = date.fromisoformat(sys.argv[1])
ses = Sesion()
fichas = {}                      # url de ficha → número del título
total = None
for pasada in range(1, 4):
    leidas = 0
    for page in range(60):
        soup = madrid._pagina(ses, dia.year, page, dia, dia)
        vc = madrid._view_content(soup)
        if vc is None:
            break
        total = total or madrid._total(vc)
        filas = vc.select("li.views-row")
        for li in filas:
            r = madrid._fila(li, dia.year)
            if r:
                leidas += 1
                fichas.setdefault(r.url, r.n)
        if len(filas) < madrid.POR_PAGINA:
            break
    print(f"pasada {pasada}: {leidas} filas leídas; fichas distintas acumuladas: {len(fichas)}; contador: {total}")

por_numero = defaultdict(list)
for url, n in fichas.items():
    por_numero[n].append(url)
print(f"\n{dia}: contador {total}, fichas distintas {len(fichas)}, números distintos {len(por_numero)}")
rep = {n: u for n, u in por_numero.items() if len(u) > 1}
if rep:
    print("Números repetidos con fichas distintas (título mal tecleado; el alias de la ficha da el número real):")
    for n, urls in sorted(rep.items()):
        print(f"  {n}: {urls}")
elif total and len(fichas) < total:
    print("Faltan filas que el buscador declara pero no devuelve en ninguna pasada.")
else:
    print("El día cuadra.")
