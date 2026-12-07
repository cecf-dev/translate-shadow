# AGENTS.md — Shadow Slave Scraper / Traductor / Sitio

Guía operativa para trabajar en este repo. Lee esto antes de tocar código.

## Qué es este proyecto

Pipeline en Python para trabajar con la novela web *Shadow Slave* (Guiltythree, fuente: `https://shadowslave.space/chapters/<n>/`):

1. **Scrapear** capítulos en inglés → caché JSON + TXT + EPUB (`shadow_scraper.py`).
2. **Traducir** EN→ES con Gemini API, glosario estricto y contexto rodante → caché JSON ES + TXT + EPUB (`translate_novel.py`).
3. **Generar sitio estático** de lectura EN/ES (sin backend) desde las cachés (`build_site.py` + plantilla en `web/`).

El sitio/resultados son para uso fan/no comercial; el texto original tiene copyright.

## Estructura clave

- `shadow_scraper.py` — descarga y parseo HTML (`div.prose`), normaliza títulos, guarda caché EN y TXT, arma EPUB.
- `translate_novel.py` — traducción con Gemini (`generateContent` REST), validación de bloques/comillas, chunking ante `RECITATION/MAX_TOKENS`, rotación de API keys, contexto/caché ES.
- `epub_builder.py` — builder EPUB 3/2 mínimo (mimetype primero, nav.xhtml + toc.ncx, portada JPEG opcional via Pillow).
- `build_site.py` — construye `site/` (o `docs/`) desde cachés; incremental por defecto (solo escribe capítulos nuevos/cambiados y no reescribe `data/index.json` si no cambió el contenido).
- `volumes.py` — **fuente de verdad** de volúmenes (rangos, ids, nombres EN/ES). Usado por scraper/translator/site.
- `glossary.json` — glosario canónico (términos, rangos, personajes, lugares). La traducción lo inyecta por relevancia + reglas `always_include`.
- `web/` — plantilla estática del lector (`index.html`, `assets/app.js`, `assets/style.css`). `build_site.py` la copia a la salida.
- `site/` — salida generada del sitio (incluye `data/index.json` y `data/ch/{en,es}/*.json`). Hay mucho contenido generado/tracked aquí.
- `output/.cache/` — caché EN scrapeada (`ch_0001.json`, ...). **No versionar** (ignorada por `.gitignore` vía `output/`).
- `output_es/.cache/` — caché ES traducida (`ch_0001_es.json`, ...). **No versionar**.
- `output_es/context_state.json` — memoria rodante (resúmenes recientes + entidades descubiertas). Generado.
- `tests/` — pytest (`test_shadow_scraper.py`, `test_translate.py`, `test_translate_robustness.py`, `test_build_site.py`, `test_epub_builder.py`, `conftest.py`).
- `.env.example` — plantilla de claves; `.env` real está ignorado.

## Comandos

```powershell
# Instalar deps
pip install -r requirements.txt
pip install -r requirements-dev.txt

# Tests (rápidos, no requieren red/API)
python -m pytest -q

# Scraper (interactivo o directo)
python shadow_scraper.py
python shadow_scraper.py --start 1 --end 95 --title "Shadow Slave - Vol 1 Child of Shadows"

# Traducción (requiere GEMINI_API_KEY en .env o entorno)
python translate_novel.py --start 1 --end 95 --title "Shadow Slave - Vol 1 ES"
python translate_novel.py --only-vol0                 # solo Volumen 0
python translate_novel.py --start 1 --end 10 --no-epub --force

# Sitio estático
python build_site.py                                  # incremental -> ./site
python build_site.py --output docs                    # para GitHub Pages
python build_site.py --full                           # regenera desde cero
python build_site.py --prune                          # elimina capítulos huérfanos
python -m http.server -d site                         # preview local
```

## Detalles de implementación importantes

### Scraper (`shadow_scraper.py`)
- Fuente: `BASE_URL = https://shadowslave.space/chapters/{num}/`.
- Extrae `div.prose`; elimina ruido (`.chapter-source-note`, script/style/ins/aside`); conserva `p`, `blockquote`, `hr` (y los anidados en `div`).
- Título normalizado a `Chapter N: Subtitle`.
- Caché EN por capítulo: `output/.cache/ch_{NNNN}.json` con `{number,title,blocks}`. `--force` re-descarga.
- Descarga concurrente (`ThreadPoolExecutor`, default workers=4) con retries/backoff; errores por capítulo no abortan todo el lote.
- Portada: descarga WebP (`COVER_URL`) y el builder la convierte a JPEG.

### Traductor (`translate_novel.py`)
- Modelo default: `gemini-2.5-flash`; endpoint REST `generativelanguage.googleapis.com/v1beta/...:generateContent`.
- **API keys**: `--api-key` (repetible), o env/.env (`GEMINI_API_KEY`, `GEMINI_API_KEY2`, `GEMINI_API_KEY_3`, `GEMINI_API_KEYS=...`). Se deduplican y rotan round-robin (`ApiKeyRotator`). 429 por cuota diaria desactiva la key y salta a la siguiente; si se agotan todas, se detiene el lote (reanudable).
- **Glosario**: `build_glossary_prompt_section` incluye términos `always_include` + términos/entidades cuyos nombres aparecen en el texto del capítulo (match por palabra). `seed_discovered_from_glossary` normaliza `discovered_entities` del glosario (`es`/`spanish`) al `context_state`.
- **Contexto rodante**: `output_es/context_state.json` guarda `recent_summaries` (últimos 5) y `discovered_entities`. Se actualiza tras cada capítulo no-cacheado.
- **Formato de respuesta**: JSON estructurado (`responseSchema`) con `translated_title`, `translated_blocks[]`, `chapter_summary`, `new_entities[]`.
- **Validaciones**: conteo de bloques exacto; bloques no vacíos; preservación de comillas (dobles para diálogo, simples para pensamiento) — si faltan, reintenta con recordatorio; si persisten, avisa y continúa.
- **Robustez**: ante `MAX_TOKENS/RECITATION` divide el capítulo en chunks (`_translate_in_chunks`, reduce tamaño). Reintentos con backoff para 429/5xx. Errores por capítulo se registran y el lote continúa; capítulos ya en caché ES se omiten (salvo `--force`).
- `--only-vol0` traduce `Volumen 0_ Volumen Auxiliar.txt` (parsea líneas envueltas a párrafos).

### Sitio (`build_site.py` + `web/`)
- Lee cachés EN (`ch_####.json`) y ES (`ch_####_es.json`); construye índice con metadatos, volúmenes y lista de capítulos (título EN/ES por número).
- Volúmenes salen de `volumes.py`; el 0 y los capítulos fuera de rango se sintetizan (`VOL0_LABEL` / `EXTRA_LABEL`).
- Salida: `index.html` + `assets/` + `data/index.json` + `data/ch/{en,es}/{NNNN}.json`.
- **Incremental**: compara bytes normalizando EOL para plantilla; compara JSON canónico para capítulos; para `index.json` ignora `meta.generated` al comparar. `--full` borra salida; `--prune` elimina JSON de capítulos que ya no están en caché.
- Frontend (`web/assets/app.js`): SPA hash-router (`#/`, `#/chapter/N?lang=es|en`, `#/volume/<id>`), preferencia idioma/tema/fuente/escala en `localStorage`, progreso de lectura, búsqueda, TTS (`speechSynthesis`), atajos teclado. Carga capítulos vía `fetch` de `data/ch/<lang>/<NNNN>.json`.

### EPUB (`epub_builder.py`)
- `ChapterData(number,title,blocks)` donde `blocks` son `("p"|"hr"|"blockquote", text)`.
- Escapa XML y elimina chars de control inválidos. Portada opcional (requiere Pillow).

## Convenciones / gotchas

- **Python 3.10+**, código con type hints y dataclasses. Estilo simple, stdlib-first salvo deps listadas.
- **Windows/PowerShell** es el entorno típico (`README` usa comandos PowerShell). Rutas en código usan `pathlib`.
- **No commitear secretos**: `.env` está ignorado; nunca imprimas keys.
- **No borres cachés/salidas por accidente**: `output/`, `output_es/`, `*.epub`, `.cover.webp` están ignorados; `site/` contiene mucho JSON generado (muchos cambios grandes en git son normales cuando se regenera/traducen caps).
- **Estado git actual puede estar sucio**: puede haber cambios en código, glosario y muchos `site/data/ch/es/*.json` nuevos/modificados de sesiones previas. No reviertas trabajo ajeno; entiende el diff antes de tocar.
- **Fuente de verdad de rangos**: edita `volumes.py`, no dupliques rangos en otros módulos.
- **Consistencia de traducción**: si cambias términos, hazlo en `glossary.json` (y considera impacto en caché ES ya traducida; `--force` o regeneración selectiva según el caso).
- **Build del sitio**: es seguro correrlo sin `--full` (idempotente). Usa `--prune` solo si de verdad quieres borrar capítulos removidos de la salida.
- **Tests**: no dependen de red ni de Gemini; los de traducción mockean la sesión/API. Ejecuta `python -m pytest -q` tras cambios.
- **Encoding**: los JSON se escriben UTF-8 (`ensure_ascii=False` en cachés/fuentes; el sitio usa `separators=(",",":")` para capítulos/índice).

## Estado observado (referencia rápida)

- Caché EN: ~3262 capítulos (`output/.cache`).
- Caché ES: ~996 capítulos (`output_es/.cache`).
- Sitio generado: `site/data/ch/en` ~3262, `site/data/ch/es` ~977 (puede diferir de la caché ES si no se re-generó el sitio).
- Volumen 0 auxiliar existe como `Volumen 0_ Volumen Auxiliar.txt` (fuente para `--only-vol0` / `--include-vol0`).

Si necesitas confirmar el estado real, cuenta archivos en `output/.cache`, `output_es/.cache` y `site/data/ch/*`, y revisa `git status`.
