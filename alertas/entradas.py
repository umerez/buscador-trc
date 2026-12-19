"""Registro de entradas del índice: cuándo apareció cada resolución por primera vez.

`docs/data/entradas.json` guarda, para cada clave (`tribunal|clase|número`), la fecha de la primera noche en que
la resolución apareció en el índice y el origen de esa aparición:

    n  pasada nocturna: es una novedad y puede avisarse
    m  pasada a mano (rehacer un tribunal, correcciones): se da por vista y no se avisa nunca
    i  carga inicial, anterior a que existiera la pasada nocturna

El registro no se borra nunca. Así, una resolución que desaparece una noche y vuelve a la siguiente (pasa con
algunas de Cataluña) no se toma por nueva.

Uso en la pasada nocturna (ops/actualizar_nocturno.sh):

    python3 -m alertas.entradas --origen manual --head    # antes de construir_indice.py: absorbe lo commiteado a mano
    python3 -m alertas.entradas --origen nocturna         # después: apunta lo que ha traído la pasada

Para rehacer el registro entero desde el historial de git:

    python3 -m alertas.entradas --reconstruir
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DATOS = RAIZ / "docs" / "data"
RUTA = DATOS / "entradas.json"
NO_TRIBUNAL = {"meta.json", "estado.json", "entradas.json"}
ORIGENES = {"nocturna": "n", "manual": "m", "inicial": "i"}
ASUNTO_NOCTURNA = "Índice actualizado"


def clave(r: dict) -> str:
    return f"{r['t']}|{r.get('k', 'resolucion')}|{r['n']}"


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(RAIZ), *args], capture_output=True, check=True, text=True).stdout


def _es_tribunal(ruta: str) -> bool:
    nombre = ruta.rsplit("/", 1)[-1]
    return ruta.startswith("docs/data/") and nombre.endswith(".json") and nombre not in NO_TRIBUNAL


def registros_de_ficheros(carpeta: Path = DATOS) -> dict[str, dict]:
    """Registros del índice tal como está en disco."""
    out: dict[str, dict] = {}
    for ruta in sorted(carpeta.glob("*.json")):
        if ruta.name in NO_TRIBUNAL:
            continue
        for r in json.loads(ruta.read_text(encoding="utf-8")):
            out[clave(r)] = r
    return out


def registros_en_commit(commit: str, rutas: list[str] | None = None) -> dict[str, dict]:
    """Registros de los ficheros de tribunal de un commit (todos, o solo `rutas`)."""
    if rutas is None:
        rutas = [p for p in _git("ls-tree", "--name-only", commit, "docs/data/").split() if _es_tribunal(p)]
    out: dict[str, dict] = {}
    for p in rutas:
        try:
            datos = json.loads(_git("show", f"{commit}:{p}"))
        except (subprocess.CalledProcessError, json.JSONDecodeError):
            continue  # fichero borrado o ilegible en ese commit
        for r in datos:
            out[clave(r)] = r
    return out


def cargar(ruta: Path = RUTA) -> dict[str, list[str]]:
    if ruta.exists():
        return json.loads(ruta.read_text(encoding="utf-8"))
    return {}


def guardar(registro: dict[str, list[str]], ruta: Path = RUTA) -> None:
    # Una clave por línea, ordenadas: los commits nocturnos solo cambian las líneas nuevas.
    lineas = [f"{json.dumps(k, ensure_ascii=False)}:{json.dumps(v)}" for k, v in sorted(registro.items())]
    ruta.write_text("{\n" + ",\n".join(lineas) + "\n}\n", encoding="utf-8")


def registrar(registro: dict[str, list[str]], claves, fecha: str, origen: str) -> list[str]:
    """Añade las claves que no estaban. Devuelve las nuevas. Nunca cambia ni borra las que ya había."""
    nuevas = sorted(k for k in claves if k not in registro)
    for k in nuevas:
        registro[k] = [fecha, origen]
    return nuevas


def historial() -> list[tuple[str, str, str]]:
    """Commits que tocan docs/data, del más antiguo al más reciente: (hash, fecha, asunto)."""
    salida = _git("log", "--reverse", "--format=%H%x09%ad%x09%s", "--date=format-local:%Y-%m-%d", "--", "docs/data")
    return [tuple(l.split("\t", 2)) for l in salida.splitlines() if l]


def reconstruir(con_registros: bool = False):
    """Rehace el registro recorriendo el historial de git.

    El primer commit cuenta como carga inicial; los commits de la pasada nocturna («Índice actualizado …»), como
    nocturnos; cualquier otro, como pasada a mano. Con `con_registros`, devuelve también el registro de cada
    resolución tal como estaba la primera vez que apareció (para la simulación)."""
    registro: dict[str, list[str]] = {}
    primeros: dict[str, dict] = {}
    for i, (h, fecha, asunto) in enumerate(historial()):
        origen = "i" if i == 0 else ("n" if asunto.startswith(ASUNTO_NOCTURNA) else "m")
        # Solo hace falta leer los ficheros de tribunal que cambian en cada commit: el registro no borra nada.
        cambiados = [p for p in _git("diff-tree", "--no-commit-id", "--name-only", "-r", "--root", h, "--",
                                     "docs/data").split() if _es_tribunal(p)]
        regs = registros_en_commit(h, cambiados)
        for k in registrar(registro, regs, fecha, origen):
            if con_registros:
                primeros[k] = regs[k]
    return (registro, primeros) if con_registros else registro


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--origen", choices=["nocturna", "manual"], help="origen de las claves nuevas")
    ap.add_argument("--head", action="store_true", help="lee el índice del último commit en vez del disco")
    ap.add_argument("--fecha", help="fecha de entrada (AAAA-MM-DD); por defecto, hoy")
    ap.add_argument("--reconstruir", action="store_true", help="rehace el registro desde el historial de git")
    args = ap.parse_args(argv)

    if args.reconstruir:
        registro = reconstruir()
        guardar(registro)
        cuenta = {o: sum(1 for v in registro.values() if v[1] == o) for o in "inm"}
        print(f"Entradas: registro rehecho con {len(registro)} claves "
              f"(inicial {cuenta['i']}, nocturna {cuenta['n']}, a mano {cuenta['m']})")
        return 0
    if not args.origen:
        ap.error("falta --origen (o --reconstruir)")
    registro = cargar()
    if not registro:
        print("ERROR: no hay docs/data/entradas.json; ejecuta antes --reconstruir", file=sys.stderr)
        return 2
    regs = registros_en_commit("HEAD") if args.head else registros_de_ficheros()
    nuevas = registrar(registro, regs, args.fecha or date.today().isoformat(), ORIGENES[args.origen])
    if nuevas:
        guardar(registro)
    print(f"Entradas: {len(nuevas)} nuevas ({args.origen}{', último commit' if args.head else ''})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
