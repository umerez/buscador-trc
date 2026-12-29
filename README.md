# Buscador de resoluciones de los tribunales de recursos contractuales

Página estática (GitHub Pages) que permite buscar, desde un único formulario, las resoluciones de los
tribunales y órganos de recursos contractuales de España: número de resolución, número de recurso,
fecha, sentido y texto libre sobre el objeto del contrato, el órgano de contratación y el acto recurrido.
Cada resultado enlaza al PDF y a la ficha oficial del tribunal.

No es una fuente oficial. Es un índice que se reconstruye cada noche a partir de los repositorios
públicos de cada tribunal; la resolución hay que comprobarla siempre en la web del tribunal, a la que
la página enlaza en todos los casos.

## Cómo funciona

```
scrapers/<tribunal>.py   →  construir_indice.py  →  docs/data/<tribunal>.json  →  docs/index.html + app.js
   (uno por tribunal)        (GitHub Actions,          (metadatos: nº, fecha,         (búsqueda en el navegador,
                              cada noche)               recurso, sentido, objeto,       sin servidor)
                                                        órgano, URL del PDF)
```

- Los scrapers solo recogen metadatos, nunca el texto completo de las resoluciones. El índice entero pesa
  unos pocos megabytes y se carga al abrir la página; a partir de ahí todo ocurre en el navegador.
- La pasada nocturna (`ops/actualizar_nocturno.sh`, lanzada por launchd en el Mac del autor a las 03:30) ejecuta
  `construir_indice.py --actual` (año en curso), hace commit de `docs/data/` y lo sube; GitHub Pages y Streamlit
  Cloud se actualizan solos con ese commit. El workflow `.github/workflows/actualizar.yml` hace lo mismo desde
  GitHub Actions, pero solo a mano: desde las IP de GitHub el portal de Navarra no responde y el de Madrid corta
  el listado.
- `docs/data/meta.json` lleva los recuentos por tribunal y año; `docs/data/estado.json`, el resultado de la
  última pasada (la página lo muestra en el pie).

## Operación en Yoda (Mac Mini)

La pasada nocturna corre en Yoda, que está siempre encendido. Tres scripts en `ops/`:

```
ops/instalar_launchd.sh            # instala el agente com.umerez.buscador-trc y comprueba que queda cargado
ops/instalar_launchd.sh --probar   # además lanza una pasada ahora (10-15 min)
ops/comprobar_estado.sh            # ¿está cargado?, ¿corrió esta noche?, ¿hay avisos?, ¿tiene gh el token de umerez?
```

Antes de construir el índice, la pasada lee los avisos de novedades de hacienda.gob.es (`python3 -m scrapers.tacrc_avisos`):
abre en solo lectura la carpeta del buzón donde llegan y añade las resoluciones nuevas del TACRC a `scrapers/tacrc_avisos.tsv`.
Después, `python3 -m scrapers.tacrc_resumenes` abre el PDF de cada resolución nueva y saca con Claude el resumen, el
sentido, el órgano, el acto y el tipo de contrato, que se guardan en `scrapers/tacrc_resumenes.json`. Lo que no pasa las
comprobaciones queda sin resumen y se reintenta la noche siguiente. Necesita `pdftotext` y `claude`.
Los datos del buzón no están en el repositorio: van en `~/.config/buscador-trc/avisos.json` (servidor, usuario y, si se
quiere, carpeta) y la contraseña en el Llavero, como entrada de Internet de ese servidor y usuario.

`actualizar_nocturno.sh` deja el resultado de cada pasada en `logs/ultimo_estado.txt`, evita pasadas simultáneas,
busca un Python con las dependencias y avisa con una notificación del escritorio si falla. Los avisos de cada
tribunal quedan en `docs/data/estado.json`. Para volver a recorrer un tribunal a mano:
`python3 construir_indice.py --tribunal madrid --actual`.

## Registro de entradas (alertas por correo)

`docs/data/entradas.json` guarda, para cada resolución, la fecha de la primera noche en que apareció en el índice y
su origen: `n` (pasada nocturna, puede avisarse), `m` (pasada a mano, no se avisa nunca) o `i` (carga inicial). No se
borra nunca, así que una resolución que desaparece una noche y vuelve no cuenta como nueva. La pasada nocturna lo
actualiza en dos pasos: antes de construir el índice da por visto lo que se haya commiteado a mano desde la última
pasada, y después apunta lo que trae la pasada. Si se pierde o se estropea: `python3 -m alertas.entradas --reconstruir`.

El buscador web lo usa en el filtro «Nuevas en el índice desde» (`?entrada=AAAA-MM-DD` en la dirección), que incluye
también lo que entró a mano y no aplica las reglas de novedad de las alertas. Empieza el 12/10/2026: lo anterior es la
carga inicial.

Una pasada a mano que no se commitea antes de la nocturna se sube con ella y cuenta como nocturna: para que no
avise, hay que commitearla. Las reglas de novedad (12 meses, freno, etiqueta) están en `alertas/reglas.py`; los
temas y el glosario castellano-catalán de las alertas, en `alertas/temas.json` y `alertas/glosario.tsv`.
`python3 -m alertas.simular --informe informe.md` mide temas y alertas de ejemplo sobre el historial real.

En la búsqueda por texto, los términos de hasta tres letras sin espacios (UTE, IVA, PPT) se buscan como palabra
entera, en la página, en Streamlit y en las alertas.

### Envío semanal (fase 4)

`python3 -m alertas.enviar` reúne cada martes lo que entró en el índice desde el martes anterior (pasadas del
miércoles al martes), aplica las alertas de cada persona confirmada y le envía un solo correo por Brevo, con su
enlace para cambiar las alertas, su enlace de baja y la baja «en un clic» (cabeceras `List-Unsubscribe`, RFC 8058).
Quien no tiene resultados no recibe nada. Personas y alertas están en el proyecto de Supabase de la newsletter
(tablas `alertas_personas` y `alertas_alertas`, función `alertas`; ver `newsletter-umerez/docs` en el repo de Clara);
cada envío se anota en `alertas_envios`, así que repetir la ejecución no duplica nada. Antes de enviar cuenta lo
que ha salido por Brevo en 24 horas (newsletter, confirmaciones y alertas) y deja libre una reserva de 20 bajo
`TOPE_DIARIO`; lo que no quepa queda pendiente y se avisa en `logs/alertas.log`. La configuración se lee de
`~/.config/newsletter-umerez/config.env`. Opciones: `--simular RUTA.html` (no envía ni anota), `--solo CORREO`,
`--prueba --solo CORREO` (envía ya, sin anotar) y `--martes AAAA-MM-DD`.

Lo lanza launchd los martes a las 7:30 (`ops/com.umerez.buscador-trc-alertas.plist`, copiado a
`~/Library/LaunchAgents/` y cargado con `launchctl load`).

## Tribunales

| Tribunal | Id | Cobertura | Fuente |
| --- | --- | --- | --- |
| Tribunal Administrativo Central de Recursos Contractuales (TACRC) | `tacrc` | parcial, 2011- | Su buscador exige Cloudflare Turnstile. Índice parcial con los PDF que conservan la Wayback Machine y Common Crawl, más las resoluciones nuevas que anuncian los avisos de novedades de hacienda.gob.es (desde diciembre de 2026). El resumen y los demás datos salen de cada PDF (`scrapers/tacrc_resumenes.py`). Para las demás, `localizar_tacrc.py` (en la app Streamlit) localiza el PDF a partir de recurso, resolución y fecha: si el recurso es autonómico, deduce el número que falta de los ya indexados y comprueba los candidatos en hacienda.gob.es. |
| TACP Comunidad de Madrid | `madrid` | 2011- | Buscador Drupal |
| TARCCYL Castilla y León | `cyl` | 2012- | Listados anuales de cccyl.es |
| TARCJA Andalucía | `andalucia` | 2011- | Buscador Drupal |
| TACGal Galicia | `galicia` | 2018- | Buscador Spring (POST); PDF en castellano y original gallego |
| TACPN Navarra | `navarra` | 2013- | Listados Liferay por año |
| TCCSP Cataluña | `cataluna` | 2017- | Buscador OpenCms (solo catalán) |
| TACPA Aragón | `aragon` | 2011- | CGI BRS de gd.aragon.es |
| OARC / KEAO Euskadi | `oarc` | 2011- | Catálogo Open Data Euskadi (castellano y euskera) |
| TACP Canarias | `canarias` | 2015- | Visor JSP (Solr) |

Castilla-La Mancha, Comunitat Valenciana, Murcia, Illes Balears, Asturias, Extremadura, Cantabria,
La Rioja, Ceuta y Melilla tienen atribuida la competencia al TACRC por convenio, así que sus resoluciones
tampoco están en el índice.

El detalle de cada repositorio (URLs, parámetros, formatos de las cabeceras, trampas) está en
`scrapers/REPOSITORIOS.md`.

## Uso local

```bash
pip install -r requirements-scrapers.txt
python3 construir_indice.py --tribunal oarc --completo      # un tribunal, todos los años
python3 construir_indice.py --actual                        # todos los tribunales, año en curso
python3 -m scrapers.madrid 2024                             # probar un scraper suelto
python3 -m http.server -d docs 8000                         # abrir http://localhost:8000
```

## Esquema de los datos

Cada registro de `docs/data/<tribunal>.json` tiene estas claves (las vacías se omiten):

| Clave | Contenido |
| --- | --- |
| `t` | id del tribunal |
| `n` | nº de resolución normalizado, `400/2025` |
| `f` | fecha ISO de la resolución |
| `r` | nº de recurso o expediente, tal como lo cita el tribunal |
| `s` | sentido o tipo de resolución, tal como lo publica el tribunal |
| `o` | órgano de contratación o poder adjudicador |
| `d` | objeto del contrato, resumen o título |
| `a` | acto recurrido |
| `c` | tipo de contrato |
| `k` | clase de documento cuando no es la serie principal: `acuerdo`, `cautelar`, `rectificacion`, `incidente` |
| `pdf` | URL del PDF (castellano si el tribunal lo ofrece) |
| `p2` | URL del PDF en el otro idioma oficial (gallego, euskera) |
| `url` | URL de la ficha HTML |

## Licencia

Código bajo licencia MIT. Los datos pertenecen a los tribunales que los publican y se reproducen aquí solo
como índice de acceso a las fuentes oficiales.

## Versión Streamlit

`app_streamlit.py` es la misma herramienta como aplicación Streamlit, sobre el mismo índice `docs/data/`.
Sirve para desplegarla en Streamlit Community Cloud (como la calculadora de plazos) y enlazarla desde umerez.eu.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/streamlit run app_streamlit.py          # http://localhost:8501
```

En Streamlit Community Cloud: «New app» → repositorio `umerez/buscador-trc`, rama `main`, fichero `app_streamlit.py`.
La aplicación relee el índice en cada despliegue; como el workflow nocturno hace commit de los JSON en el mismo
repositorio, Streamlit Cloud redespliega sola con los datos nuevos.

Streamlit Cloud instala `requirements.txt`, que lleva solo lo que usa la aplicación (Streamlit y pandas, con
versión fijada) para que arranque antes al despertar. Las dependencias de los scrapers están en
`requirements-scrapers.txt`; en local, para tener las dos cosas, instala ambos ficheros.
