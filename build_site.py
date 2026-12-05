"""Builds a static, hostable reading site for Shadow Slave (EN/ES).

Reads the already-scraped/translated chapter caches and emits a self-contained
folder of HTML/CSS/JS/JSON that can be published to any static host
(Netlify, GitHub Pages, Cloudflare Pages, Vercel, etc.).
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent

EN_RE = re.compile(r"^ch_(\d+)\.json$")
ES_RE = re.compile(r"^ch_(\d+)_es\.json$")

VOLUME_DEFS = [
    ("vol-1", "Volume 1: Child of Shadows", "Volumen 1: Hijo de las Sombras", 1, 95),
    ("vol-2", "Volume 2: Demon of Change", "Volumen 2: Demonio del Cambio", 96, 350),
    ("vol-3", "Volume 3: Prince of Nothing", "Volumen 3: Príncipe de la Nada", 351, 600),
    ("vol-4", "Volume 4: Chain Breaker", "Volumen 4: Rompe Cadenas", 601, 750),
    ("vol-5", "Volume 5: Dread Night", "Volumen 5: Noche del Terror", 751, 1060),
    (
        "vol-6",
        "Volume 6: All the Devils Are Here",
        "Volumen 6: Todos los Demonios Están Aquí",
        1061,
        1230,
    ),
    ("vol-7", "Volume 7: The Tomb of Ariel", "Volumen 7: La Tumba de Ariel", 1231, 1590),
    ("vol-8", "Volume 8: Lord of Shadows", "Volumen 8: Señor de las Sombras", 1591, 1840),
    ("vol-9", "Volume 9: Throne of War", "Volumen 9: Trono de Guerra", 1841, 2260),
    (
        "vol-10",
        "Volume 10: Dark Lord's Travelogue",
        "Volumen 10: Bitácora del Señor Oscuro",
        2261,
        2720,
    ),
    ("vol-11", "Volume 11: The Song of Ariadne", "Volumen 11: La Canción de Ariadne", 2721, 3000),
    (
        "vol-12",
        "Volume 12: Prelude to Apocalypse",
        "Volumen 12: Preludio del Apocalipsis",
        3001,
        3160,
    ),
]

EXTRA_LABEL = (
    "vol-extra",
    "Volume 13 (ongoing)",
    "Volumen 13 (en curso)",
)
VOL0_LABEL = ("vol-0", "Volume 0: Auxiliary", "Volumen 0: Auxiliar")

DISCLAIMER = (
    "Shadow Slave es una obra de Guiltythree. Este sitio es una traducción de fans "
    "para fans, sin fines de lucro ni afiliación con el autor o la editorial. "
    "Todos los derechos del texto original pertenecen a su autor."
)
DESCRIPTION = (
    "Novela web de fantasía oscura de Guiltythree. Lee Shadow Slave en inglés o en "
    "español directamente desde tu navegador."
)


def _load_chapters(cache_dir: Path, pattern: re.Pattern[str]) -> dict[int, dict[str, Any]]:
    """Loads every chapter JSON file from a cache directory into `{number: chapter}`."""
    chapters: dict[int, dict[str, Any]] = {}
    if not cache_dir.exists():
        return chapters
    for path in sorted(cache_dir.iterdir()):
        match = pattern.match(path.name)
        if not match:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - keep building on a corrupt file
            print(f"[aviso] No se pudo leer {path}: {exc}", file=sys.stderr)
            continue
        number = int(match.group(1))
        chapter: dict[str, Any] = {
            "number": number,
            "title": str(data.get("title") or f"Chapter {number}").strip(),
            "blocks": [list(block) for block in data.get("blocks", [])],
        }
        summary = str(data.get("chapter_summary") or "").strip()
        if summary:
            chapter["chapter_summary"] = summary
        chapters[number] = chapter
    return chapters


def _make_volume(
    vol_id: str,
    name: str,
    name_es: str,
    start: int,
    end: int,
    numbers: list[int],
    en: dict[int, dict[str, Any]],
    es: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    return {
        "id": vol_id,
        "name": name,
        "name_es": name_es,
        "start": start,
        "end": end,
        "chapters": numbers,
        "en_count": sum(1 for n in numbers if n in en),
        "es_count": sum(1 for n in numbers if n in es),
    }


def build_index(
    en: dict[int, dict[str, Any]],
    es: dict[int, dict[str, Any]],
    cover_rel: str | None,
) -> dict[str, Any]:
    """Builds the `index.json` payload with metadata, volumes and chapter titles."""
    union = sorted(set(en) | set(es))

    chapters: list[dict[str, Any]] = [
        {
            "n": number,
            "en": en[number]["title"] if number in en else None,
            "es": es[number]["title"] if number in es else None,
        }
        for number in union
    ]

    assigned: set[int] = set()
    volumes: list[dict[str, Any]] = []

    if 0 in union:
        volumes.append(
            _make_volume(*VOL0_LABEL, 0, 0, [0], en, es)
        )
        assigned.add(0)

    for vol_id, name, name_es, start, end in VOLUME_DEFS:
        numbers = [n for n in union if start <= n <= end and n not in assigned]
        if not numbers:
            continue
        assigned.update(numbers)
        volumes.append(_make_volume(vol_id, name, name_es, start, end, numbers, en, es))

    leftover = [n for n in union if n not in assigned]
    if leftover:
        volumes.append(
            _make_volume(
                EXTRA_LABEL[0],
                EXTRA_LABEL[1],
                EXTRA_LABEL[2],
                leftover[0],
                leftover[-1],
                leftover,
                en,
                es,
            )
        )

    return {
        "meta": {
            "title": "Shadow Slave",
            "author": "Guiltythree",
            "description": DESCRIPTION,
            "disclaimer": DISCLAIMER,
            "cover": cover_rel,
            "languages": ["en", "es"],
            "counts": {"en": len(en), "es": len(es)},
            "generated": _dt.datetime.now().isoformat(timespec="seconds"),
        },
        "volumes": volumes,
        "chapters": chapters,
    }


def _default_cover() -> Path | None:
    for candidate in (
        PROJECT_ROOT / "output_es" / ".cover.webp",
        PROJECT_ROOT / "output" / ".cover.webp",
        PROJECT_ROOT / "output_es" / ".cover.jpg",
    ):
        if candidate.exists():
            return candidate
    return None


def _eol_normalized(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def _sync_tree(src_dir: Path, dest_dir: Path) -> int:
    """Copies template files only when they differ (EOL-insensitive). Returns count copied."""
    copied = 0
    for src in sorted(src_dir.rglob("*")):
        if not src.is_file():
            continue
        dest = dest_dir / src.relative_to(src_dir)
        if dest.exists() and _eol_normalized(src.read_bytes()) == _eol_normalized(dest.read_bytes()):
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        copied += 1
    return copied


def _chapter_payload(number: int, chapter: dict[str, Any]) -> dict[str, Any]:
    """Builds the per-chapter JSON payload written to the site."""
    payload: dict[str, Any] = {
        "number": number,
        "title": chapter["title"],
        "blocks": chapter["blocks"],
    }
    if chapter.get("chapter_summary"):
        payload["chapter_summary"] = chapter["chapter_summary"]
    return payload


def _sync_chapter_files(
    output_dir: Path,
    en: dict[int, dict[str, Any]],
    es: dict[int, dict[str, Any]],
    full: bool = False,
) -> tuple[int, int]:
    """Writes only new/changed chapter files, comparing content. Returns (written, skipped)."""
    written = 0
    skipped = 0
    for lang, data in (("en", en), ("es", es)):
        lang_dir = output_dir / "data" / "ch" / lang
        lang_dir.mkdir(parents=True, exist_ok=True)
        for number, chapter in data.items():
            dest = lang_dir / f"{number:04d}.json"
            target = json.dumps(
                _chapter_payload(number, chapter),
                ensure_ascii=False,
                separators=(",", ":"),
            )
            if not full and dest.exists() and dest.read_text(encoding="utf-8") == target:
                skipped += 1
                continue
            dest.write_text(target, encoding="utf-8")
            written += 1
    return written, skipped


def _copy_if_changed(src: Path, dest: Path) -> bool:
    """Copies `src` to `dest` only when bytes differ. Returns True if copied."""
    data = src.read_bytes()
    if dest.exists() and dest.read_bytes() == data:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return True


def _prune_stale(
    output_dir: Path,
    en: dict[int, dict[str, Any]],
    es: dict[int, dict[str, Any]],
) -> int:
    """Removes chapter JSON files no longer present in the caches. Returns count removed."""
    removed = 0
    for lang, data in (("en", en), ("es", es)):
        lang_dir = output_dir / "data" / "ch" / lang
        if not lang_dir.exists():
            continue
        keep = {f"{number:04d}.json" for number in data}
        for path in lang_dir.iterdir():
            if path.is_file() and path.suffix == ".json" and path.name not in keep:
                path.unlink()
                removed += 1
    return removed


def _index_comparable(index: dict[str, Any]) -> str:
    """Canonical JSON for index content, ignoring the volatile `generated` timestamp."""
    copy = json.loads(json.dumps(index))
    copy.get("meta", {}).pop("generated", None)
    return json.dumps(copy, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sync_index(data_dir: Path, index: dict[str, Any]) -> bool:
    """Writes index.json only when its content changed. Returns True if it was written."""
    path = data_dir / "index.json"
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - corrupt index is simply regenerated
            existing = None
        if existing is not None and _index_comparable(existing) == _index_comparable(index):
            return False
    data_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(index, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return True


def build_site(
    en_cache: Path,
    es_cache: Path,
    output_dir: Path,
    web_dir: Path,
    cover_path: Path | None = None,
    *,
    full: bool = False,
    prune: bool = False,
    stats: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generates the static site and returns the index payload.

    Incremental by default: only new/changed chapters and a changed index are
    written. Pass ``full=True`` to wipe and regenerate everything, and
    ``prune=True`` to delete chapter files that no longer exist in the caches.
    When ``stats`` is provided it is filled with counters for reporting.
    """
    en = _load_chapters(en_cache, EN_RE)
    es = _load_chapters(es_cache, ES_RE)
    if not en and not es:
        raise ValueError(
            f"No se encontraron capítulos en {en_cache} ni en {es_cache}."
        )

    if full and output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if not web_dir.exists():
        raise FileNotFoundError(f"No existe la carpeta de plantillas web: {web_dir}")
    _sync_tree(web_dir, output_dir)

    assets_dir = output_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    cover_rel: str | None = None
    cover = cover_path if cover_path is not None else _default_cover()
    if cover is not None and cover.exists():
        _copy_if_changed(cover, assets_dir / "cover.webp")
        cover_rel = "assets/cover.webp"

    written, skipped = _sync_chapter_files(output_dir, en, es, full=full)
    pruned = _prune_stale(output_dir, en, es) if prune else 0

    index = build_index(en, es, cover_rel)
    data_dir = output_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    index_updated = _sync_index(data_dir, index)

    if stats is not None:
        stats.update(
            {
                "written": written,
                "skipped": skipped,
                "pruned": pruned,
                "index_updated": index_updated,
            }
        )
    return index


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Genera un sitio web estático de lectura de Shadow Slave (EN/ES)."
    )
    parser.add_argument("--output", type=Path, default=Path("site"), help="Carpeta de salida (default: site)")
    parser.add_argument("--web", type=Path, default=Path("web"), help="Plantillas/estáticos del frontend (default: web)")
    parser.add_argument("--en-cache", type=Path, default=Path("output/.cache"), help="Caché de capítulos en inglés")
    parser.add_argument("--es-cache", type=Path, default=Path("output_es/.cache"), help="Caché de capítulos en español")
    parser.add_argument("--cover", type=Path, default=None, help="Imagen de portada (opcional)")
    parser.add_argument(
        "--full",
        action="store_true",
        help="Regenera todo desde cero (borra la salida y reescribe todos los archivos)",
    )
    parser.add_argument(
        "--prune",
        action="store_true",
        help="Elimina capítulos de la salida que ya no existen en las cachés",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    stats: dict[str, Any] = {}
    try:
        index = build_site(
            args.en_cache,
            args.es_cache,
            args.output,
            args.web,
            args.cover,
            full=args.full,
            prune=args.prune,
            stats=stats,
        )
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    meta = index["meta"]
    print("\nSitio generado:")
    print(f"  Carpeta:        {args.output.resolve()}")
    print(f"  Capítulos EN:   {meta['counts']['en']}")
    print(f"  Capítulos ES:   {meta['counts']['es']}")
    print(f"  Volúmenes:      {len(index['volumes'])}")
    print(f"  Portada:        {'sí' if meta['cover'] else 'no'}")
    files_line = (
        f"  Archivos:       {stats.get('written', 0)} escritos, "
        f"{stats.get('skipped', 0)} sin cambios"
    )
    if stats.get("pruned"):
        files_line += f", {stats['pruned']} podados"
    print(files_line)
    print(f"  index.json:     {'actualizado' if stats.get('index_updated') else 'sin cambios'}")
    print("\nPara previsualizar localmente:")
    print(f"  python -m http.server -d {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
