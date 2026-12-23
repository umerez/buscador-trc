/* Buscador de resoluciones de los tribunales de recursos contractuales.
   Carga el índice (docs/data/*.json) y busca en el navegador. Sin dependencias. */
(function () {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const PAGINA = 100;
  const estado = { meta: null, registros: [], filtrados: [], mostrados: 0, orden: { campo: "f", asc: false }, estadoCarga: null };

  // ------------------------------------------------------------ utilidades
  const quitarAcentos = (s) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  const norm = (s) => quitarAcentos(String(s || "").toLowerCase());
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fechaES = (iso) => (iso ? iso.slice(8, 10) + "/" + iso.slice(5, 7) + "/" + iso.slice(0, 4) : "");
  const anioDe = (n) => parseInt(String(n).split("/")[1], 10) || 0;
  const numDe = (n) => parseInt(String(n).split("/")[0], 10) || 0;
  const soloDigitos = (s) => String(s || "").replace(/\D+/g, "");

  function clasificar(s) {
    const t = norm(s);
    if (!t) return "";
    if (/parcial/.test(t)) return "parcial";
    if (/desestim/.test(t)) return "desestima";
    if (/inadmi|inadmet|inadmis/.test(t)) return "inadmite";
    if (/desist|perd(a|ida)|perdua|archiv|arquiv|conclus|sin objeto|sense objecte|terminaci|finalitz|renunci/.test(t)) return "archivo";
    if (/estim/.test(t)) return "estima";
    return "otros";
  }
  const ETIQUETA = { estima: "Estimatoria", parcial: "Estimación parcial", desestima: "Desestimatoria", inadmite: "Inadmisión", archivo: "Desistimiento / pérdida de objeto", otros: "Otros" };

  function normalizarNumero(texto) {
    const t = String(texto || "").trim().replace(/\s+/g, "");
    if (!t) return null;
    const m = t.match(/^(\d{1,4})[\/\-_](\d{2,4})$/);
    if (m) {
      let a = parseInt(m[2], 10); if (a < 100) a += 2000;
      return { num: parseInt(m[1], 10), anio: a };
    }
    const n = t.match(/^\d{1,4}$/);
    return n ? { num: parseInt(n[0], 10), anio: null } : { texto: norm(t) };
  }

  function terminos(q) {
    const out = [];
    const re = /"([^"]+)"|(\S+)/g;
    let m;
    q = String(q || "").replace(/[\u201c\u201d\u201e\u201f\u00ab\u00bb\u2033]/g, '"'); // comillas curvas (móvil) y angulares
    while ((m = re.exec(q)) !== null) out.push(norm(m[1] || m[2]));
    return out.filter(Boolean);
  }

  // Los términos de hasta 3 letras sin espacios (UTE, IVA, PPT) se buscan como palabra entera: como trozo,
  // «iva» casaría con «administrativa». Los demás, como trozo de palabra. Misma regla en alertas/coincidencia.py.
  const corto = (t) => t.length <= 3 && !/\s/.test(t);
  const escRe = (t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  function comparador(t) {
    if (!corto(t)) return (h) => h.includes(t);
    const re = new RegExp("(^|[^a-z0-9])" + escRe(t) + "([^a-z0-9]|$)");
    return (h) => re.test(h);
  }

  const CLASES = { a: "[aáàâä]", e: "[eéèêë]", i: "[iíìîï]", o: "[oóòôö]", u: "[uúùûü]", n: "[nñ]", c: "[cç]" };
  function regexResaltado(terms) {
    if (!terms.length) return null;
    const conLimites = terms.map((t) => {
      const p = escRe(t).replace(/[aeiounc]/g, (c) => CLASES[c]);
      return corto(t) ? "(?<![\\p{L}\\p{N}])" + p + "(?![\\p{L}\\p{N}])" : p;
    });
    try {
      return new RegExp("(" + conLimites.join("|") + ")", "giu");
    } catch (e) { // navegadores sin lookbehind: se resalta sin límites de palabra
      return new RegExp("(" + terms.map((t) => escRe(t).replace(/[aeiounc]/g, (c) => CLASES[c])).join("|") + ")", "gi");
    }
  }
  function resaltar(texto, re) {
    const e = esc(texto);
    return re ? e.replace(re, "<mark>$1</mark>") : e;
  }

  // ------------------------------------------------------------ carga
  async function cargar() {
    const meta = await (await fetch("data/meta.json", { cache: "no-cache" })).json();
    estado.meta = meta;
    pintarTribunales(meta.tribunales);
    const porId = Object.fromEntries(meta.tribunales.map((t) => [t.id, t]));
    const ficheros = meta.tribunales.filter((t) => t.fichero);
    let cargados = 0;
    // Fecha en que cada resolución apareció en el índice (alertas/entradas.py). Si falta, solo se pierde ese filtro.
    const pedirEntradas = fetch("data/entradas.json", { cache: "no-cache" })
      .then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); })
      .catch((e) => { console.error("No se pudo cargar data/entradas.json", e); return null; });
    const partes = await Promise.all(ficheros.map(async (t) => {
      try {
        const datos = await (await fetch(t.fichero, { cache: "no-cache" })).json();
        cargados++;
        $("#subtitulo").textContent = `Cargando el índice… ${cargados}/${ficheros.length} tribunales`;
        return datos;
      } catch (e) {
        console.error("No se pudo cargar", t.fichero, e);
        return [];
      }
    }));
    const entradas = await pedirEntradas;
    if (!entradas) $("#entrada").disabled = true;
    const registros = [];
    for (const parte of partes) for (const r of parte) {
      r._a = anioDe(r.n);
      r._nn = numDe(r.n);
      r._c = clasificar(r.s);
      r._h = norm([r.n, r.r, r.d, r.o, r.a, r.s, r.c, porId[r.t] && porId[r.t].siglas].filter(Boolean).join(" \u0001 "));
      r._rd = soloDigitos(r.r);
      const e = entradas && entradas[`${r.t}|${r.k || "resolucion"}|${r.n}`];
      r._e = e ? e[0] : "";
      registros.push(r);
    }
    estado.registros = registros;
    pintarAnios(registros);
    try { estado.estadoCarga = await (await fetch("data/estado.json", { cache: "no-cache" })).json(); } catch (e) { /* opcional */ }
    pintarEstado();
    const fecha = meta.actualizado ? fechaES(meta.actualizado.slice(0, 10)) : "";
    $("#subtitulo").textContent = `${registros.length.toLocaleString("es-ES")} resoluciones de ${ficheros.length} tribunales. Índice actualizado el ${fecha}.`;
    leerURL();
    buscar();
  }

  function pintarTribunales(tribunales) {
    const fs = $("#tribunales");
    for (const t of tribunales) {
      const lab = document.createElement("label");
      lab.title = t.nombre + (t.ambito ? " · " + t.ambito : "");
      const sin = !t.fichero;
      if (sin) lab.classList.add("sin-datos");
      const nota = sin ? "sin índice" : t.total.toLocaleString("es-ES") + (t.parcial ? " · parcial" : "");
      if (t.parcial) lab.title += " · " + t.parcial;
      lab.innerHTML = `<input type="checkbox" name="t" value="${t.id}" ${sin ? "disabled" : "checked"}> ${esc(t.siglas)} <small>${nota}</small>`;
      fs.appendChild(lab);
    }
  }

  function pintarAnios(registros) {
    const anios = [...new Set(registros.map((r) => r._a).filter(Boolean))].sort((a, b) => b - a);
    const sel = $("#anio");
    for (const a of anios) { const o = document.createElement("option"); o.value = a; o.textContent = a; sel.appendChild(o); }
  }

  function pintarEstado() {
    const e = estado.estadoCarga;
    if (!e) return;
    const problemas = Object.entries(e).filter(([, v]) => v && v.ok === false);
    const porId = Object.fromEntries((estado.meta.tribunales || []).map((t) => [t.id, t]));
    let txt = "";
    if (problemas.length) {
      txt = "Última pasada con incidencias en: " + problemas.map(([k, v]) => `${porId[k] ? porId[k].siglas : k} (${v.error || "error"})`).join("; ") + ".";
    } else {
      txt = "La última actualización nocturna terminó sin incidencias en todos los tribunales.";
    }
    $("#estado").textContent = txt;
  }

  // ------------------------------------------------------------ filtros
  function leerFiltros() {
    const t = [...document.querySelectorAll('#tribunales input[name="t"]:checked')].map((i) => i.value);
    return {
      q: $("#q").value.trim(), num: $("#num").value.trim(), rec: $("#rec").value.trim(),
      anio: $("#anio").value, desde: $("#desde").value, hasta: $("#hasta").value, entrada: $("#entrada").disabled ? "" : $("#entrada").value, sentido: $("#sentido").value, t,
    };
  }

  function escribirURL(f) {
    const p = new URLSearchParams();
    for (const k of ["q", "num", "rec", "anio", "desde", "hasta", "entrada", "sentido"]) if (f[k]) p.set(k, f[k]);
    const todos = document.querySelectorAll('#tribunales input[name="t"]:not(:disabled)').length;
    if (f.t.length && f.t.length < todos) p.set("t", f.t.join(","));
    const qs = p.toString();
    history.replaceState(null, "", qs ? "?" + qs : location.pathname);
  }

  function leerURL() {
    const p = new URLSearchParams(location.search);
    for (const k of ["q", "num", "rec", "anio", "desde", "hasta", "entrada", "sentido"]) if (p.get(k)) $("#" + k).value = p.get(k);
    if (p.get("t")) {
      const set = new Set(p.get("t").split(","));
      document.querySelectorAll('#tribunales input[name="t"]').forEach((i) => { if (!i.disabled) i.checked = set.has(i.value); });
    }
  }

  function filtrar(f) {
    const terms = terminos(f.q).map(comparador);
    const numF = normalizarNumero(f.num);
    const recRaw = norm(f.rec), recDig = soloDigitos(f.rec);
    const anio = parseInt(f.anio, 10) || 0;
    const trib = new Set(f.t);
    return estado.registros.filter((r) => {
      if (!trib.has(r.t)) return false;
      if (anio && r._a !== anio) return false;
      if (f.desde && (!r.f || r.f < f.desde)) return false;
      if (f.hasta && (!r.f || r.f > f.hasta)) return false;
      if (f.entrada && (!r._e || r._e < f.entrada)) return false;
      if (f.sentido && r._c !== f.sentido) return false;
      if (numF) {
        if (numF.texto) { if (!norm(r.n).includes(numF.texto)) return false; }
        else if (r._nn !== numF.num || (numF.anio && r._a !== numF.anio)) return false;
      }
      if (recRaw) {
        const okRaw = r.r && norm(r.r).includes(recRaw);
        const okDig = recDig.length >= 3 && r._rd && (r._rd === recDig || (recDig.length >= 5 && r._rd.includes(recDig)));
        if (!okRaw && !okDig) return false;
      }
      for (const coincide of terms) if (!coincide(r._h)) return false;
      return true;
    });
  }

  function ordenar(lista) {
    const { campo, asc } = estado.orden;
    const sig = asc ? 1 : -1;
    const porId = Object.fromEntries(estado.meta.tribunales.map((t) => [t.id, t.siglas]));
    lista.sort((a, b) => {
      let va, vb;
      if (campo === "n") { va = a._a * 10000 + a._nn; vb = b._a * 10000 + b._nn; }
      else if (campo === "t") { va = porId[a.t] || a.t; vb = porId[b.t] || b.t; }
      else { va = a[campo] || ""; vb = b[campo] || ""; }
      if (va < vb) return -sig;
      if (va > vb) return sig;
      // desempate: fecha desc, número desc
      if ((a.f || "") !== (b.f || "")) return (a.f || "") < (b.f || "") ? 1 : -1;
      return b._a * 10000 + b._nn - (a._a * 10000 + a._nn);
    });
  }

  function buscar() {
    const f = leerFiltros();
    escribirURL(f);
    estado.filtrados = filtrar(f);
    ordenar(estado.filtrados);
    estado.mostrados = 0;
    $("#cuerpo").innerHTML = "";
    mostrarMas(f);
    const n = estado.filtrados.length;
    const hayFiltro = f.q || f.num || f.rec || f.anio || f.desde || f.hasta || f.entrada || f.sentido;
    $("#resumen").textContent = n === 0 ? "Ninguna resolución coincide." : `${n.toLocaleString("es-ES")} resoluciones` + (hayFiltro ? "" : " (las más recientes primero)");
    pintarEnlacesOficiales(f);
    const aviso = $("#aviso-tacrc");
    const parciales = estado.meta.tribunales.filter((t) => t.parcial && f.t.includes(t.id));
    if (hayFiltro && parciales.length) {
      aviso.hidden = false;
      aviso.innerHTML = parciales.map((t) => `<strong>${esc(t.siglas)}</strong>: ${esc(t.parcial)}`).join("<br>");
    } else aviso.hidden = true;
  }

  function mostrarMas(f) {
    f = f || leerFiltros();
    const re = regexResaltado(terminos(f.q));
    const porId = Object.fromEntries(estado.meta.tribunales.map((t) => [t.id, t]));
    const trozo = estado.filtrados.slice(estado.mostrados, estado.mostrados + PAGINA);
    const html = trozo.map((r) => fila(r, porId[r.t], re, !!f.entrada)).join("");
    if (estado.mostrados === 0 && !trozo.length) {
      $("#cuerpo").innerHTML = '<tr class="vacio"><td colspan="7">Sin resultados. Pruebe con menos filtros o busque en las webs oficiales (abajo).</td></tr>';
    } else {
      $("#cuerpo").insertAdjacentHTML("beforeend", html);
    }
    estado.mostrados += trozo.length;
    $("#mas").hidden = estado.mostrados >= estado.filtrados.length;
  }

  const CLASE_DOC = { acuerdo: "Acuerdo", cautelar: "cautelar / desistimiento", rectificacion: "Rectificación", incidente: "Incidente de ejecución" };
  function fila(r, trib, re, conEntrada) {
    let doc = trib ? trib.documento : "Resolución";
    if (r.k === "acuerdo") doc = "Acuerdo";
    if (r.k === "cautelar" || r.k === "rectificacion" || r.k === "incidente") doc = "Resolución";
    const clase = r.k ? ` <span class="marca otros">${CLASE_DOC[r.k] || r.k}</span>` : "";
    const sent = r.s ? `<span class="marca ${r._c}">${esc(ETIQUETA[r._c] || "")}</span><br><small>${resaltar(r.s, re)}</small>` : "";
    const extra = [r.a, r.c].filter(Boolean).join(" · ");
    const enlaces = [];
    if (r.pdf) enlaces.push(`<a href="${esc(r.pdf)}" target="_blank" rel="noopener">PDF${r.p2 ? (r.t === "oarc" ? " (es)" : " (es)") : ""}</a>`);
    if (r.p2) enlaces.push(`<a href="${esc(r.p2)}" target="_blank" rel="noopener">${r.t === "oarc" ? "PDF (eu)" : "PDF (gl)"}</a>`);
    if (r.url) enlaces.push(`<a href="${esc(r.url)}" target="_blank" rel="noopener">Ficha</a>`);
    return `<tr>
      <td class="trib" title="${esc(trib ? trib.nombre : r.t)}">${esc(trib ? trib.siglas : r.t)}</td>
      <td class="num">${doc} ${resaltar(r.n, re)}${clase}</td>
      <td class="fecha">${fechaES(r.f)}${conEntrada ? `<small title="Día en que apareció en este índice">índice: ${fechaES(r._e)}</small>` : ""}</td>
      <td class="rec">${resaltar(r.r || "", re)}</td>
      <td class="sent">${sent}</td>
      <td class="desc">${r.o ? `<span class="org">${resaltar(r.o, re)}</span>` : ""}<span class="obj">${resaltar(r.d || "", re)}</span>${extra ? `<span class="extra">${resaltar(extra, re)}</span>` : ""}</td>
      <td class="enl">${enlaces.join("")}</td>
    </tr>`;
  }

  // ------------------------------------------------------------ enlaces a los buscadores oficiales
  function enlaceOficial(t, f) {
    const numF = normalizarNumero(f.num) || {};
    const num = numF.num || null;
    const anio = numF.anio || parseInt(f.anio, 10) || null;
    const na = num && anio ? `${num}/${anio}` : "";
    const q = f.q || "";
    const u = (base, params) => {
      const p = new URLSearchParams();
      for (const [k, v] of Object.entries(params)) if (v) p.set(k, v);
      const qs = p.toString();
      return base + (qs ? (base.includes("?") ? "&" : "?") + qs : "");
    };
    switch (t.id) {
      case "madrid": return u("https://www.comunidad.madrid/info/tacp/resoluciones", { numero_resolucion: na, numero_expediente: f.rec, search: q, items_per_page: "50" });
      case "cyl": return u("https://www.cccyl.es/es/tribunal-administrativo-recursos-contractuales-castilla-leo/resoluciones.buscar", { formName: "searchForm", S_RES_NUMERO_RES_min: na, S_RES_NUM_RECURSO_min: f.rec, pattern: q });
      case "andalucia": return u("https://www.juntadeandalucia.es/organismos/tarc/servicios/resoluciones.html", { field_res_num_fecha_res: na, field_expediente_oc: f.rec, text: q, items_per_page: "50" });
      case "galicia": return null; // formulario POST (se genera aparte)
      case "navarra": return anio ? `https://portalcontratacion.navarra.es/es/acuerdos-${anio}` : "https://portalcontratacion.navarra.es/es/todos-acuerdos";
      case "cataluna": return u("https://contractacio.gencat.cat/ca/contacte/tccsp/cercador-resolucions/index.html", { numero: num ? String(num) : "", datainf: anio ? `01/01/${anio}` : "", datasup: anio ? `31/12/${anio}` : "", text: q });
      case "aragon": return u("https://gd.aragon.es/cgi-bin/ACTA/BRSCGI?CMD=VERLST&BASE=ACTA&DOCS=1-100&SEC=ACTA_PUBL&SORT=@FEPU&SEPARADOR=", { "NUME-C": na, "@FERE-GE": anio ? `${anio}0101` : "", "@FERE-LE": anio ? `${anio}1231` : "", "TEMA-C": q });
      case "oarc": return na ? `https://www.euskadi.eus/contenidos/resolucion_oarc/${num}_${anio}/es_def/index.shtml` : "https://www.contratacion.euskadi.eus/webkpe00-kpeoarc/es/y96aResolucionesWar/busqueda/listado";
      case "canarias": return u("https://www.gobiernodecanarias.org/hacienda/contratacion/tacp/visor_resoluciones/index.jsp?param_page=1&param_accion=buscar", { chpae_resolucion_numero_resolucion_es: na, chpae_resolucion_numero_expediente_es: f.rec, chpae_resolucion_texto_libre_es: q });
      case "tacrc": return t.buscador;
      default: return t.buscador;
    }
  }

  function pintarEnlacesOficiales(f) {
    const ul = $("#enlaces-oficiales");
    const numF = normalizarNumero(f.num) || {};
    const anio = numF.anio || parseInt(f.anio, 10) || "";
    ul.innerHTML = estado.meta.tribunales.map((t) => {
      const href = enlaceOficial(t, f);
      let cuerpo;
      if (t.id === "galicia") {
        const n4 = numF.num ? String(numF.num).padStart(4, "0") : "";
        cuerpo = `<form method="post" action="https://tacgal.xunta.gal/sixtacweb/resolucions/" target="_blank" style="display:inline">
          <input type="hidden" name="locale" value="es"><input type="hidden" name="numResolucion" value="${esc(n4)}"><input type="hidden" name="anoResolucion" value="${esc(anio)}"><input type="hidden" name="contenido" value="${esc(f.q || "")}">
          <button type="submit" class="enlace">${esc(t.siglas)}</button></form>`;
      } else {
        cuerpo = `<a href="${esc(href)}" target="_blank" rel="noopener">${esc(t.siglas)}</a>`;
      }
      return `<li>${cuerpo}<small>${esc(t.nombre)}${t.idioma && t.idioma !== "es" ? " · " + (t.idioma === "ca" ? "en catalán" : t.idioma === "gl" ? "en gallego y castellano" : "") : ""}</small></li>`;
    }).join("");
  }

  // Solo construye la URL; sin número autonómico sirve únicamente para recursos estatales.
  function urlTACRC(r, suf, rc, s, fechaISO) {
    const [y, m, d] = fechaISO.split("-");
    const antiguo = s.anio <= 2014; // hasta 2014: nº autonómico con tres cifras y año de la fecha con dos
    const aut = suf ? ` ${suf} ${String(rc.num).padStart(antiguo ? 3 : 1, "0")}-${rc.anio || r.anio}` : "";
    const nombre = `Recurso ${String(r.num).padStart(4, "0")}-${r.anio}${aut} (Res ${s.num}) ${d}-${m}-${antiguo ? y.slice(2) : y}.pdf`;
    return `https://www.hacienda.gob.es/TACRC/Resoluciones/${encodeURIComponent("Año " + s.anio)}/${encodeURIComponent(nombre)}`;
  }

  // ------------------------------------------------------------ eventos
  $("#filtros").addEventListener("submit", (e) => { e.preventDefault(); buscar(); });
  for (const id of ["anio", "sentido", "desde", "hasta", "entrada"]) $("#" + id).addEventListener("change", buscar);
  $("#tribunales").addEventListener("change", buscar);
  $("#q").addEventListener("input", debounce(buscar, 250));
  $("#num").addEventListener("input", debounce(buscar, 250));
  $("#rec").addEventListener("input", debounce(buscar, 250));
  $("#todos").addEventListener("click", () => { document.querySelectorAll('#tribunales input:not(:disabled)').forEach((i) => (i.checked = true)); buscar(); });
  $("#ninguno").addEventListener("click", () => { document.querySelectorAll('#tribunales input').forEach((i) => (i.checked = false)); buscar(); });
  $("#limpiar").addEventListener("click", () => {
    for (const id of ["q", "num", "rec", "anio", "desde", "hasta", "entrada", "sentido"]) $("#" + id).value = "";
    document.querySelectorAll('#tribunales input:not(:disabled)').forEach((i) => (i.checked = true));
    buscar();
  });
  $("#mas").addEventListener("click", () => mostrarMas());
  document.querySelectorAll("th[data-orden]").forEach((th) => th.addEventListener("click", () => {
    const campo = th.dataset.orden;
    if (estado.orden.campo === campo) estado.orden.asc = !estado.orden.asc; else estado.orden = { campo, asc: campo !== "f" && campo !== "n" };
    document.querySelectorAll("th[data-orden]").forEach((x) => x.classList.remove("activa", "asc", "desc"));
    th.classList.add("activa", estado.orden.asc ? "asc" : "desc");
    buscar();
  }));
  $("#form-tacrc").addEventListener("submit", (e) => {
    e.preventDefault();
    const p = $("#tacrc-url"), fecha = $("#tacrc-fecha").value, suf = $("#tacrc-suf").value;
    const r = normalizarNumero($("#tacrc-rec").value), s = normalizarNumero($("#tacrc-res").value), rc = normalizarNumero($("#tacrc-recccaa").value);
    if (!r || !r.num || !s || !s.num || !fecha) { p.textContent = "Faltan datos: hacen falta el número de recurso, el de resolución y la fecha."; return; }
    if (rc && rc.num && !suf) { p.textContent = "Ha escrito un número autonómico: indique también la comunidad."; return; }
    r.anio = r.anio || +fecha.slice(0, 4);
    s.anio = s.anio || +fecha.slice(0, 4);
    const enlace = (u, txt) => `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(txt)}</a>`;
    // 1) si está en el índice, su URL es la real
    const reRec = new RegExp(`\\b${r.num}\\b[^(]*/${r.anio}`);
    const reg = estado.registros.find((x) => x.t === "tacrc" && x.n === `${s.num}/${s.anio}` && x.pdf && reRec.test(x.r || ""));
    if (reg) { p.innerHTML = "Está en el índice: " + enlace(reg.pdf, decodeURIComponent(reg.pdf)); return; }
    // 2) con el número autonómico, la URL se construye entera
    if (suf && rc && rc.num) { const u = urlTACRC(r, suf, rc, s, fecha); p.innerHTML = enlace(u, decodeURIComponent(u)); return; }
    // 3) si no, la app comprueba los nombres posibles (el navegador no puede consultar hacienda.gob.es)
    const app = "https://resoluciones-contractuales.streamlit.app/?" + new URLSearchParams({ tacrc_rec: `${r.num}/${r.anio}`, tacrc_res: `${s.num}/${s.anio}`, tacrc_fecha: fecha });
    p.innerHTML = "No está en el índice. " + enlace(app, "Localizar el PDF automáticamente") + " (se abre la aplicación, que prueba los nombres posibles; puede tardar un minuto)."
      + (suf ? "" : "<br><small>Si le consta que el recurso es estatal, sin número autonómico: " + enlace(urlTACRC(r, "", null, s, fecha), "enlace directo") + ".</small>");
  });

  function debounce(fn, ms) { let t; return () => { clearTimeout(t); t = setTimeout(fn, ms); }; }

  cargar().catch((e) => { $("#subtitulo").textContent = "No se pudo cargar el índice: " + e.message; console.error(e); });
})();
