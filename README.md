# Shadow Slave Scraper & Traductor IA (EPUB + TXT)

Herramientas en Python para:
1. Descargar capítulos de `https://shadowslave.space/chapters/<num>` por rango elegido (`shadow_scraper.py`).
2. Traducir los capítulos al español con **Gemini API** manteniendo un glosario estricto y contexto rodante entre capítulos (`translate_novel.py`).

## Requisitos

Python 3.10+ con:
- `requests`
- `beautifulsoup4`
- `lxml`
- `Pillow` (para convertir la portada WebP a JPEG)

Instala las dependencias con:
```powershell
pip install -r requirements.txt
# Para ejecutar los tests:
pip install -r requirements-dev.txt
```

## 1. Scraper en inglés (`shadow_scraper.py`)

```powershell
# Modo interactivo (pide capítulo inicial, final y título)
python shadow_scraper.py

# Modo directo
python shadow_scraper.py --start 1 --end 95 --title "Shadow Slave - Vol 1 Child of Shadows"
```

## 2. Traductor con IA (`translate_novel.py`)

### Configurar API Key de Google AI Studio (Gemini)
Opción A — crea un archivo `.env` en esta carpeta (puedes copiar `.env.example`):
```env
GEMINI_API_KEY=tu_clave_aqui
```
Opción B — variable de entorno en PowerShell:
```powershell
$env:GEMINI_API_KEY="tu_clave_aqui"
```

Puedes configurar **varias claves** y el traductor las alternará en cada intento
(útil si una agota su cuota); acepta `GEMINI_API_KEY`, `GEMINI_API_KEY2`,
`GEMINI_API_KEY_3`, etc. o una lista separada por comas:
```env
GEMINI_API_KEY=primera_clave
GEMINI_API_KEY2=segunda_clave
GEMINI_API_KEYS=tercera_clave,cuarta_clave
```
También puedes pasar `--api-key` varias veces. Las claves se ordenan y deduplican
automáticamente; nunca se muestran en los logs.

Si una clave alcanza su **cuota diaria** (HTTP 429), se desactiva y se pasa de
inmediato a la siguiente, sin gastar reintentos. Si todas se agotan, el lote se
detiene y se puede reanudar después con el mismo rango: los capítulos ya
traducidos se omiten desde la caché.

### Revisar o ajustar el glosario
Antes de traducir, puedes editar [glossary.json](glossary.json) para cambiar cualquier equivalencia (por ejemplo, si prefieres algún término distinto) o agregar personajes.

### Ejecutar traducción

```powershell
# Modo interactivo (te pide rango, título y si incluir Volumen 0)
python translate_novel.py

# Ejemplo: traducir Volumen 1 incluyendo el Volumen 0 al inicio
python translate_novel.py --start 1 --end 95 --title "Shadow Slave - Vol 1 ES" --include-vol0

# Traducir solo el Volumen 0 a TXT primero para probar
python translate_novel.py --only-vol0
```

### Salida en español
- `output_es/<titulo>/<titulo>.epub` — EPUB en español (`<dc:language>es</dc:language>`) listo para TTS.
- `output_es/<titulo>/txt/Capitulo_XXXX.txt` — Respaldo limpio en texto plano.
- `output_es/.cache/` y `output_es/context_state.json` — Caché reanudable y memoria de contexto/personajes.

## 3. Sitio web de lectura EN/ES (`build_site.py`)

Genera un sitio estático (HTML/CSS/JS/JSON) para leer la novela en el navegador,
con lector bilingüe, modo oscuro/claro, tipografía ajustable, progreso guardado,
búsqueda, atajos de teclado y lectura en voz alta (TTS).

```powershell
# Genera la carpeta site/ lista para publicar
python build_site.py

# Previsualizar en local
python -m http.server -d site
# Abre http://localhost:8000
```

Opciones útiles:
```powershell
python build_site.py --output docs   # para GitHub Pages (rama principal /docs)
python build_site.py --cover ruta/a/portada.webp
python build_site.py --full          # regenera todo desde cero (borra la salida)
python build_site.py --prune         # elimina capítulos que ya no están en las cachés
```

El build es **incremental por defecto**: solo escribe los JSON de capítulos nuevos o
modificados y no reescribe `data/index.json` si su contenido no cambió (ignora el
timestamp `generated`). Así, ejecutar el build sin cambios deja `site/` intacto y no
genera diffs en git ni re-subidas innecesarias a Netlify. Usa `--full` para forzar una
regeneración completa y `--prune` para limpiar capítulos obsoletos.

### Publicar gratis
- **Netlify (más simple):** arrastra la carpeta `site/` a https://app.netlify.com/drop y obtienes una URL pública.
- **GitHub Pages:** genera con `--output docs`, sube el repo y configura *Settings → Pages → Deploy from branch → main /docs*.
- **Cloudflare Pages / Vercel / Firebase Hosting:** publica la carpeta `site/` como sitio estático.

Cada vez que agregues capítulos en inglés o nuevas traducciones, vuelve a ejecutar
`python build_site.py` y republica. El sitio solo necesita hosting estático: no usa backend.

> **Aviso legal:** Shadow Slave es una obra de Guiltythree. El sitio se presenta como una
> traducción de fans para fans, sin fines de lucro ni afiliación con el autor o la editorial.
> Si lo publicas en una URL pública e indexable, ten en cuenta que el texto original está
> protegido por derechos de autor; considera un despliegue no listado o privado.

### Tests del sitio
```powershell
python -m pytest -q
```

