"""Web scraper for shadowslave.space that exports clean chapter TXT backups and an EPUB."""

from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests
from bs4 import BeautifulSoup, Tag

from epub_builder import ChapterData, build_epub

BASE_URL = "https://shadowslave.space/chapters/{num}/"
COVER_URL = "https://manga.xtdz.top/shadow-slave/cover.webp"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Reference guide shown in interactive mode (user always confirms exact start/end range).
REFERENCE_VOLUMES = [
    ("Vol. 1: Child of Shadows", 1, 95),
    ("Vol. 2: Demon of Change", 96, 350),
    ("Vol. 3: Prince of Nothing", 351, 600),
    ("Vol. 4: Chain Breaker", 601, 750),
    ("Vol. 5: Dread Night", 751, 1060),
    ("Vol. 6: All the Devils Are Here", 1061, 1230),
    ("Vol. 7: The Tomb of Ariel", 1231, 1590),
    ("Vol. 8: Lord of Shadows", 1591, 1840),
    ("Vol. 9: Throne of War", 1841, 2260),
    ("Vol. 10: Dark Lord's Travelogue", 2261, 2720),
    ("Vol. 11: The Song of Ariadne", 2721, 3000),
    ("Vol. 12: Prelude to Apocalypse", 3001, 3160),
]

TITLE_PREFIX_RE = re.compile(
    r"^(?:Shadow Slave\s+Chapter\s+\d+\s*[-–]\s*)?"
    r"(?:Chapter\s+\d+\s*[-–]?\s*)?"
    r"(?:\d+\s*[:\-–]?\s*)?",
    re.IGNORECASE,
)


def clean_chapter_title(raw_title: str, chapter_num: int) -> str:
    """Normalizes redundant site title prefixes into `Chapter N: Subtitle`."""
    collapsed = " ".join(raw_title.split())
    subtitle = TITLE_PREFIX_RE.sub("", collapsed).strip(" -–:")
    if subtitle:
        return f"Chapter {chapter_num}: {subtitle}"
    return f"Chapter {chapter_num}"


def slugify(text: str) -> str:
    """Produces a filesystem-safe folder/file slug."""
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", text.strip())
    return cleaned.strip("._-") or "shadow_slave"


def parse_chapter_html(html_text: str, chapter_num: int) -> ChapterData:
    """Extracts clean story title and blocks from a chapter page."""
    soup = BeautifulSoup(html_text, "lxml")

    h2 = soup.find("h2")
    h1 = soup.find("h1")
    raw_title = (
        h2.get_text(" ", strip=True)
        if h2
        else (h1.get_text(" ", strip=True) if h1 else f"Chapter {chapter_num}")
    )
    title = clean_chapter_title(raw_title, chapter_num)

    prose = soup.select_one("div.prose")
    if prose is None:
        raise ValueError(f"Chapter {chapter_num}: could not find story container (div.prose).")

    for noise in prose.select("div.chapter-source-note, script, style, ins, aside"):
        noise.decompose()

    blocks: list[tuple[str, str]] = []
    for child in prose.children:
        if not isinstance(child, Tag):
            continue
        name = child.name.lower()
        if name == "hr":
            blocks.append(("hr", "***"))
        elif name == "blockquote":
            text = " ".join(child.get_text(" ", strip=True).split())
            if text:
                blocks.append(("blockquote", text))
        elif name in {"p", "h3", "h4"}:
            text = " ".join(child.get_text(" ", strip=True).split())
            if text:
                blocks.append(("p", text))
        elif name == "div":
            for p in child.find_all(["p", "blockquote", "hr"]):
                if p.name == "hr":
                    blocks.append(("hr", "***"))
                else:
                    text = " ".join(p.get_text(" ", strip=True).split())
                    if text:
                        kind = "blockquote" if p.name == "blockquote" else "p"
                        blocks.append((kind, text))

    if not blocks:
        raise ValueError(f"Chapter {chapter_num}: extracted 0 paragraphs.")

    return ChapterData(number=chapter_num, title=title, blocks=blocks)


def fetch_chapter(
    session: requests.Session,
    chapter_num: int,
    cache_dir: Path,
    delay: float = 0.15,
    retries: int = 4,
    force: bool = False,
) -> ChapterData:
    """Fetches a chapter from local cache or shadowslave.space with retries."""
    cache_file = cache_dir / f"ch_{chapter_num:04d}.json"
    if cache_file.exists() and not force:
        payload = json.loads(cache_file.read_text(encoding="utf-8"))
        return ChapterData(
            number=payload["number"],
            title=payload["title"],
            blocks=[(b[0], b[1]) for b in payload["blocks"]],
        )

    url = BASE_URL.format(num=chapter_num)
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            if delay > 0:
                time.sleep(delay)
            resp = session.get(url, timeout=20)
            if resp.status_code in {429, 500, 502, 503, 504}:
                raise requests.HTTPError(f"HTTP {resp.status_code} for {url}", response=resp)
            resp.raise_for_status()
            chapter = parse_chapter_html(resp.text, chapter_num)
            cache_dir.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps(
                    {
                        "number": chapter.number,
                        "title": chapter.title,
                        "blocks": chapter.blocks,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            return chapter
        except Exception as exc:
            last_err = exc
            if attempt < retries - 1:
                time.sleep(1.5 * (2**attempt))

    raise RuntimeError(f"Failed chapter {chapter_num}: {last_err}")


def save_chapter_txt(chapter: ChapterData, txt_dir: Path) -> Path:
    """Writes a clean plain-text backup file for a single chapter."""
    txt_dir.mkdir(parents=True, exist_ok=True)
    out_file = txt_dir / f"Chapter_{chapter.number:04d}.txt"
    lines = [chapter.title, "=" * len(chapter.title), ""]
    for kind, content in chapter.blocks:
        if kind == "hr":
            lines.append("***")
        else:
            lines.append(content)
        lines.append("")
    out_file.write_text("\n".join(lines), encoding="utf-8")
    return out_file


def fetch_cover_bytes(session: requests.Session) -> bytes | None:
    """Downloads the novel cover image; returns None on failure."""
    try:
        resp = session.get(COVER_URL, timeout=15)
        resp.raise_for_status()
        return resp.content
    except Exception:
        return None


def prompt_range_interactive() -> tuple[int, int, str]:
    """Asks the user for the exact chapter range and title interactively."""
    print("\n=== Shadow Slave Scraper -> EPUB + TXT ===")
    print("Referencia orientativa de volúmenes (tú decides el rango exacto):")
    for label, s, e in REFERENCE_VOLUMES:
        print(f"  - {label:<32} Capítulos {s} - {e}")
    print()

    while True:
        try:
            start = int(input("Capítulo inicial (ej. 1): ").strip())
            end = int(input("Capítulo final (ej. 95): ").strip())
            if start < 1 or end < start:
                print("Rango inválido: el inicial debe ser >= 1 y menor o igual al final.\n")
                continue
            break
        except ValueError:
            print("Por favor ingresa números enteros válidos.\n")

    default_title = f"Shadow Slave (Chapters {start}-{end})"
    custom_title = input(f"Título para el EPUB [{default_title}]: ").strip()
    return start, end, custom_title or default_title


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scrape Shadow Slave chapters by range and build an EPUB + TXT backups."
    )
    parser.add_argument("--start", type=int, help="Starting chapter number (e.g., 1)")
    parser.add_argument("--end", type=int, help="Ending chapter number (e.g., 95)")
    parser.add_argument("--title", type=str, help="EPUB book title")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("output"),
        help="Base output directory (default: ./output)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Concurrent download workers (default: 4)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.1,
        help="Delay in seconds before each HTTP request (default: 0.1)",
    )
    parser.add_argument("--no-cover", action="store_true", help="Skip downloading the cover image")
    parser.add_argument("--force", action="store_true", help="Ignore local cache and re-download")
    return parser.parse_args(argv)


def run(args: argparse.Namespace) -> int:
    if args.start is None or args.end is None:
        start, end, book_title = prompt_range_interactive()
    else:
        if args.start < 1 or args.end < args.start:
            print("Error: --start must be >= 1 and <= --end.", file=sys.stderr)
            return 2
        start, end = args.start, args.end
        book_title = args.title or f"Shadow Slave (Chapters {start}-{end})"

    book_slug = slugify(book_title)
    base_out: Path = args.output_dir
    cache_dir = base_out / ".cache"
    book_dir = base_out / book_slug
    txt_dir = book_dir / "txt"
    epub_path = book_dir / f"{book_slug}.epub"

    total = end - start + 1
    print(f"\nDescargando capítulos {start} al {end} ({total} capítulos) -> {book_dir}")

    thread_local = threading.local()

    def get_session() -> requests.Session:
        sess = getattr(thread_local, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.headers.update({"User-Agent": USER_AGENT})
            thread_local.session = sess
        return sess

    def download_one(num: int) -> ChapterData:
        return fetch_chapter(
            get_session(),
            num,
            cache_dir,
            args.delay,
            4,
            args.force,
        )

    chapters_by_num: dict[int, ChapterData] = {}
    errors: list[tuple[int, str]] = []

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        future_map = {
            pool.submit(download_one, num): num
            for num in range(start, end + 1)
        }
        completed = 0
        for fut in as_completed(future_map):
            num = future_map[fut]
            completed += 1
            try:
                chapter = fut.result()
                chapters_by_num[num] = chapter
                save_chapter_txt(chapter, txt_dir)
                if completed % 10 == 0 or completed == total:
                    print(f"  Progreso: {completed}/{total} ({chapter.title})")
            except Exception as exc:
                errors.append((num, str(exc)))
                print(f"  [ERROR] Capítulo {num}: {exc}", file=sys.stderr)

    ordered_chapters = [chapters_by_num[n] for n in sorted(chapters_by_num)]
    if not ordered_chapters:
        print("No se pudo descargar ningún capítulo. Abortando creación de EPUB.", file=sys.stderr)
        return 1

    cover_bytes = None if args.no_cover else fetch_cover_bytes(get_session())
    build_epub(
        output_path=epub_path,
        book_title=book_title,
        chapters=ordered_chapters,
        author="Guiltythree",
        language="en",
        cover_bytes=cover_bytes,
    )

    print(f"\nListo!")
    print(f"  TXT por capítulo: {txt_dir.resolve()}")
    print(f"  EPUB generado:    {epub_path.resolve()}")
    if errors:
        failed_nums = ", ".join(str(n) for n, _ in sorted(errors))
        print(f"  ADVERTENCIA: Fallaron {len(errors)} capítulos: {failed_nums}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(run(parse_args(sys.argv[1:])))
