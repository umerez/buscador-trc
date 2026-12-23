"""Buscador de resoluciones de los tribunales de recursos contractuales, versión Streamlit.

Lee el mismo índice que la página estática (docs/data/*.json) y ofrece los mismos filtros:
texto libre, número de resolución, número de recurso, año, fechas, sentido y tribunales.

Ejecutar en local:
    .venv/bin/streamlit run app_streamlit.py
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import date
from pathlib import Path
from urllib.parse import unquote

import pandas as pd
import streamlit as st

import localizar_tacrc

DATOS = Path(__file__).parent / "docs" / "data"

st.set_page_config(page_title="Resoluciones contractuales", page_icon="⚖️", layout="wide")


# ---------------------------------------------------------------- utilidades

def _norm(s) -> str:
    s = "" if s is None else str(s)
    s = unicodedata.normalize("NFD", s.lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def _clasificar(s) -> str:
    t = _norm(s)
    if not t:
        return ""
    if "parcial" in t:
        return "Estimación parcial"
    if "desestim" in t:
        return "Desestimatoria"
    if re.search(r"inadmi|inadmet|inadmis", t):
        return "Inadmisión"
    if re.search(r"desist|perd(a|ida)|perdua|archiv|arquiv|conclus|sin objeto|sense objecte|terminaci|finalitz|renunci", t):
        return "Desistimiento / pérdida de objeto"
    if "estim" in t:
        return "Estimatoria"
    return "Otros"


def _terminos(q: str) -> list[str]:
    q = re.sub("[\u201c\u201d\u201e\u201f\u00ab\u00bb\u2033]", '"', q or "")  # comillas curvas (móvil) y angulares
    return [_norm(a or b) for a, b in re.findall(r'"([^"]+)"|(\S+)', q) if (a or b)]


def _numero(texto: str):
    t = re.sub(r"\s+", "", texto or "")
    if not t:
        return None
    m = re.fullmatch(r"(\d{1,4})[/\-_](\d{2,4})", t)
    if m:
        a = int(m.group(2))
        return {"num": int(m.group(1)), "anio": a + 2000 if a < 100 else a}
    if re.fullmatch(r"\d{1,4}", t):
        return {"num": int(t), "anio": None}
    return {"texto": _norm(t)}


# ---------------------------------------------------------------- datos

@st.cache_data(show_spinner="Cargando el índice…")
def cargar():
    meta = json.loads((DATOS / "meta.json").read_text(encoding="utf-8"))
    tribunales = {t["id"]: t for t in meta["tribunales"]}
    filas = []
    for t in meta["tribunales"]:
        if not t.get("fichero"):
            continue
        for r in json.loads((DATOS / Path(t["fichero"]).name).read_text(encoding="utf-8")):
            filas.append(r)
    df = pd.DataFrame(filas)
    for col in ("f", "r", "s", "o", "d", "a", "c", "k", "pdf", "p2", "url"):
        if col not in df.columns:
            df[col] = None
        # las claves ausentes en el JSON llegan como NaN (float): se dejan como None para poder hacer `if x`
        df[col] = df[col].astype(object).where(df[col].notna(), None)
    df["anio"] = df["n"].str.split("/").str[1].astype(int)
    df["num"] = df["n"].str.split("/").str[0].astype(int)
    df["fecha"] = pd.to_datetime(df["f"], errors="coerce")
    df["sentido"] = df["s"].map(_clasificar)
    df["siglas"] = df["t"].map(lambda x: tribunales[x]["siglas"])
    df["haystack"] = (
        df[["n", "r", "d", "o", "a", "s", "c", "siglas"]].fillna("").astype(str).agg(" \u0001 ".join, axis=1).map(_norm)
    )
    df["rdig"] = df["r"].fillna("").astype(str).str.replace(r"\D+", "", regex=True)
    return meta, tribunales, df


meta, TRIBUNALES, df = cargar()
con_indice = [t for t in meta["tribunales"] if t.get("fichero")]
sin_indice = [t for t in meta["tribunales"] if not t.get("fichero")]

# ---------------------------------------------------------------- cabecera y barra lateral

st.title("Buscador de resoluciones de los tribunales de recursos contractuales")
actualizado = meta["actualizado"][:10]
st.caption(
    f"{len(df):,} resoluciones de {len(con_indice)} tribunales. Índice actualizado el "
    f"{actualizado[8:10]}/{actualizado[5:7]}/{actualizado[:4]}. "
    "No es una fuente oficial: compruebe siempre la resolución en la web del tribunal.".replace(",", ".")
)

with st.sidebar:
    st.header("Sobre esta aplicación")
    st.markdown(
        "Busca en un único formulario las resoluciones de los tribunales y órganos de recursos "
        "contractuales de España. El índice se reconstruye cada noche a partir de los repositorios "
        "públicos de cada tribunal y contiene solo metadatos: número, fecha, recurso, sentido, órgano, "
        "objeto y enlace al PDF oficial."
    )
    for t in sin_indice:
        st.warning(f"**{t['siglas']}**: {t.get('sin_indice', 'sin índice')} [Buscador oficial]({t['buscador']})")
    for t in con_indice:
        if t.get("parcial"):
            st.warning(f"**{t['siglas']}** (índice parcial): {t['parcial']} [Buscador oficial]({t['buscador']})")
    st.markdown("---")
    st.markdown("**Tribunales**")
    seleccion = []
    for t in con_indice:
        etiqueta = f"{t['siglas']} · {t['total']:,}".replace(",", ".") + (" (parcial)" if t.get("parcial") else "")
        if st.checkbox(etiqueta, value=True, key=f"t_{t['id']}", help=t["nombre"]):
            seleccion.append(t["id"])
    st.markdown("---")
    st.caption(
        "Herramienta de uso libre y sin garantía, con finalidad orientativa. Los datos pertenecen a los tribunales "
        "que los publican. [Código y datos en GitHub](https://github.com/umerez/buscador-trc)."
    )
    st.caption(
        "Lo mantiene Esteban Umerez ([umerez.eu](https://umerez.eu/)). Las resoluciones de contratación de cada "
        "semana también se pueden recibir por correo: [suscripción a la newsletter](https://umerez.eu/newsletter/)."
    )

# ---------------------------------------------------------------- filtros

q = st.text_input("Texto libre", placeholder="objeto del contrato, órgano, acto recurrido, palabras del resumen… (entre comillas para frase exacta)")
c1, c2, c3 = st.columns(3)
num = c1.text_input("Nº de resolución", placeholder="400/2025 o 400")
rec = c2.text_input("Nº de recurso", placeholder="375/2025")
anios = ["Todos"] + [str(a) for a in sorted(df["anio"].unique().tolist(), reverse=True)]
anio = c3.selectbox("Año", anios)
c4, c5, c6 = st.columns(3)
desde = c4.date_input("Desde", value=None, min_value=date(2010, 1, 1), format="DD/MM/YYYY")
hasta = c5.date_input("Hasta", value=None, min_value=date(2010, 1, 1), format="DD/MM/YYYY")
sentidos = ["Todos", "Estimatoria", "Estimación parcial", "Desestimatoria", "Inadmisión", "Desistimiento / pérdida de objeto", "Otros"]
sentido = c6.selectbox("Sentido", sentidos)

# ---------------------------------------------------------------- búsqueda

mask = df["t"].isin(seleccion)
if anio != "Todos":
    mask &= df["anio"] == int(anio)
if desde:
    mask &= df["fecha"] >= pd.Timestamp(desde)
if hasta:
    mask &= df["fecha"] <= pd.Timestamp(hasta)
if sentido != "Todos":
    mask &= df["sentido"] == sentido
nf = _numero(num)
if nf:
    if "texto" in nf:
        mask &= df["n"].map(_norm).str.contains(nf["texto"], regex=False)
    else:
        mask &= df["num"] == nf["num"]
        if nf["anio"]:
            mask &= df["anio"] == nf["anio"]
if rec.strip():
    raw = _norm(rec)
    dig = re.sub(r"\D+", "", rec)
    m_raw = df["r"].fillna("").map(_norm).str.contains(raw, regex=False)
    m_dig = (df["rdig"] == dig) if len(dig) >= 3 else pd.Series(False, index=df.index)
    if len(dig) >= 5:
        m_dig |= df["rdig"].str.contains(dig, regex=False)
    mask &= m_raw | m_dig
for termino in _terminos(q):
    # Hasta 3 letras sin espacios (UTE, IVA, PPT): palabra entera; si no, «iva» casaría con «administrativa».
    if len(termino) <= 3 and not re.search(r"\s", termino):
        mask &= df["haystack"].str.contains(rf"(?<![a-z0-9]){re.escape(termino)}(?![a-z0-9])", regex=True)
    else:
        mask &= df["haystack"].str.contains(termino, regex=False)

res = df[mask].sort_values(["fecha", "anio", "num"], ascending=False, na_position="last")
hay_filtro = bool(q or num or rec or anio != "Todos" or desde or hasta or sentido != "Todos")

st.markdown(f"**{len(res):,} resoluciones**".replace(",", ".") + ("" if hay_filtro else " (las más recientes primero)"))

# ---------------------------------------------------------------- tabla

CLASE = {"acuerdo": "Acuerdo", "cautelar": "Resolución (cautelar / desistimiento)", "rectificacion": "Resolución (rectificación)", "incidente": "Resolución (incidente de ejecución)"}


def _documento(fila) -> str:
    doc = TRIBUNALES[fila["t"]].get("documento", "Resolución")
    if fila["k"] in CLASE:
        doc = CLASE[fila["k"]]
    return f"{doc} {fila['n']}"



MAX = 200
vista = res.head(MAX)
if len(res) > MAX:
    st.info(f"Se muestran las {MAX} más recientes. Afine la búsqueda para ver el resto.")

tabla = pd.DataFrame({
    "Tribunal": vista["siglas"],
    "Resolución": vista.apply(_documento, axis=1),
    "Fecha": vista["fecha"].dt.strftime("%d/%m/%Y"),
    "Recurso": vista["r"],
    "Sentido": vista["sentido"],
    "Órgano y objeto": vista.apply(lambda f: " · ".join(x for x in (f["o"], f["d"]) if x), axis=1),
    "PDF": vista["pdf"],
    "Otro idioma": vista["p2"],
    "Ficha": vista["url"],
})
st.dataframe(
    tabla,
    hide_index=True,
    width="stretch",
    column_config={
        "PDF": st.column_config.LinkColumn("PDF", display_text="PDF"),
        "Otro idioma": st.column_config.LinkColumn("Otro idioma", display_text="PDF"),
        "Ficha": st.column_config.LinkColumn("Ficha", display_text="Ficha"),
        "Órgano y objeto": st.column_config.TextColumn("Órgano y objeto", width="large"),
    },
    height=min(38 * (len(tabla) + 1), 900),
)

def _csv_de(resultados: pd.DataFrame):
    # El CSV se genera solo cuando alguien pulsa el botón: sin filtros son unos 19 MB, y generarlo en cada
    # recarga del script costaba tiempo y memoria por cada visitante.
    def generar() -> bytes:
        return resultados.drop(columns=["haystack", "rdig", "fecha", "num"]).to_csv(index=False).encode("utf-8")
    return generar


st.download_button(
    "Descargar estos resultados (CSV)",
    data=_csv_de(res),
    file_name="resoluciones.csv",
    mime="text/csv",
    disabled=res.empty,
    on_click="ignore",
)

# ---------------------------------------------------------------- buscadores oficiales

with st.expander("Buscar en las webs oficiales"):
    st.markdown(
        "Los enlaces abren el buscador oficial de cada tribunal. Las resoluciones del TACRC y de las comunidades "
        "que tiene conveniadas no están en este índice porque su buscador exige una comprobación anti-robots."
    )
    cols = st.columns(2)
    for i, t in enumerate(meta["tribunales"]):
        cols[i % 2].markdown(f"- [{t['siglas']}]({t['buscador']}): {t['nombre']}")

@st.cache_data(show_spinner=False, max_entries=500, ttl=86400)
def _localizar_tacrc(posibles: tuple):
    import requests
    from scrapers.base import UA
    with requests.Session() as sesion:
        sesion.headers["User-Agent"] = UA
        return localizar_tacrc.localizar(list(posibles), sesion)


# La página estática enlaza aquí con ?tacrc_rec=586/2024&tacrc_res=743/2024&tacrc_fecha=2024-06-06
_qp = st.query_params
try:
    _fecha_qp = date.fromisoformat(_qp.get("tacrc_fecha", ""))
except ValueError:
    _fecha_qp = None

with st.expander("TACRC: localizar el PDF de una resolución", expanded="tacrc_res" in _qp):
    st.markdown(
        "Escriba el número de recurso, el de resolución y la fecha. Si el recurso viene de una comunidad con convenio, "
        "el nombre del PDF lleva además un número autonómico que las citas no suelen dar: déjelo en blanco y la "
        "aplicación lo busca. Si conoce la comunidad, indíquela y tardará menos."
    )
    with st.form("form_tacrc"):
        t1, t2, t3 = st.columns(3)
        rec_t = t1.text_input("Nº de recurso", value=_qp.get("tacrc_rec", ""), placeholder="586/2024")
        res_t = t2.text_input("Nº de resolución", value=_qp.get("tacrc_res", ""), placeholder="743/2024")
        fecha_t = t3.date_input("Fecha", value=_fecha_qp, min_value=date(2011, 1, 1), format="DD/MM/YYYY")
        t4, t5 = st.columns(2)
        suf = t4.selectbox(
            "Comunidad (opcional)", ["", *localizar_tacrc.COMUNIDADES],
            format_func=lambda c: f"{localizar_tacrc.COMUNIDADES[c]} ({c})" if c else "No lo sé / ninguna",
        )
        rec_ccaa = t5.text_input("Nº de recurso autonómico (opcional)", placeholder="31/2024")
        enviado = st.form_submit_button("Localizar el PDF", type="primary")
    if enviado or "tacrc_res" in _qp:
        nr, ns, nc = _numero(rec_t) or {}, _numero(res_t) or {}, _numero(rec_ccaa) or {}
        if not (nr.get("num") and ns.get("num") and fecha_t):
            st.warning("Faltan datos: hacen falta el número de recurso, el de resolución y la fecha.")
        elif nc.get("num") and not suf:
            st.warning("Ha escrito un número autonómico: indique también la comunidad.")
        else:
            anio_rec, anio_res = nr["anio"] or fecha_t.year, ns["anio"] or fecha_t.year
            tac = df[df["t"] == "tacrc"]
            fila = tac[(tac["n"] == f"{ns['num']}/{anio_res}")
                       & tac["r"].fillna("").str.contains(rf"\b{nr['num']}\b[^(]*/{anio_rec}", regex=True)]
            if not fila.empty:
                url_t, hechas, fallos = fila.iloc[0]["pdf"], 0, 0
            else:
                posibles = localizar_tacrc.urls_posibles(
                    localizar_tacrc.puntos(tac["pdf"]), nr["num"], anio_rec, ns["num"], anio_res, fecha_t,
                    suf, nc.get("num"), nc.get("anio"),
                )
                with st.spinner("Comprobando los nombres posibles en la web del Ministerio (hasta un minuto)…"):
                    url_t, hechas, fallos = _localizar_tacrc(tuple(posibles))
            if url_t:
                st.success(f"[Abrir el PDF de la Resolución {ns['num']}/{anio_res}]({url_t})")
                st.code(unquote(url_t), language=None)
            elif fallos:
                st.error("La web del Ministerio no ha respondido bien a la comprobación. Inténtelo más tarde.")
            else:
                st.warning(
                    f"No aparece tras probar {hechas} nombres. Revise los datos (la fecha debe ser la de la resolución) "
                    "o búsquela en el [buscador oficial]"
                    f"({TRIBUNALES['tacrc']['buscador']})."
                )
