"""Minimal, standards-compliant EPUB builder optimized for e-readers and TTS apps."""

from __future__ import annotations

import html
import io
import re
import sys
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class ChapterData:
    """Represents a single chapter to include in an EPUB and TXT export."""

    number: int
    title: str
    blocks: list[tuple[str, str]]  # ("p" | "hr" | "blockquote", text)


EPUB_CSS = """
body {
    font-family: Georgia, "Times New Roman", serif;
    line-height: 1.65;
    margin: 5%;
    color: #1a1a1a;
}
h1.chapter-title {
    font-size: 1.5em;
    margin-top: 1em;
    margin-bottom: 1.2em;
    text-align: center;
    page-break-after: avoid;
}
p {
    margin: 0 0 0.85em 0;
    text-align: justify;
}
blockquote {
    margin: 1em 1.5em;
    font-style: italic;
}
hr.scene-break {
    border: 0;
    border-top: 1px solid #999;
    width: 40%;
    margin: 1.5em auto;
}
.cover-page {
    text-align: center;
    margin: 0;
    padding: 0;
}
.cover-page img {
    max-width: 100%;
    max-height: 100%;
}
""".strip()


_INVALID_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _xml_escape(text: str) -> str:
    cleaned = _INVALID_XML_RE.sub("", text)
    return html.escape(cleaned, quote=True)


def _convert_cover_to_jpeg(cover_bytes: bytes | None) -> bytes | None:
    """Converts raw image bytes (e.g. WebP) to JPEG for broad e-reader support."""
    if not cover_bytes:
        return None
    try:
        from PIL import Image

        with Image.open(io.BytesIO(cover_bytes)) as img:
            rgb = img.convert("RGB")
            out = io.BytesIO()
            rgb.save(out, format="JPEG", quality=90)
            return out.getvalue()
    except ImportError:
        print(
            "  [AVISO] Pillow no está instalado; el EPUB se generará sin portada. "
            "Instálalo con: pip install Pillow",
            file=sys.stderr,
        )
        return None
    except Exception as exc:
        print(f"  [AVISO] No se pudo convertir la portada; el EPUB irá sin ella: {exc}", file=sys.stderr)
        return None


def _render_chapter_xhtml(chapter: ChapterData, language: str) -> str:
    body_parts = [f'  <h1 class="chapter-title">{_xml_escape(chapter.title)}</h1>']
    for kind, content in chapter.blocks:
        if kind == "hr":
            body_parts.append('  <hr class="scene-break" />')
        elif kind == "blockquote":
            body_parts.append(f"  <blockquote><p>{_xml_escape(content)}</p></blockquote>")
        else:
            body_parts.append(f"  <p>{_xml_escape(content)}</p>")

    body_html = "\n".join(body_parts)
    escaped_title = _xml_escape(chapter.title)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        f'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{_xml_escape(language)}" lang="{_xml_escape(language)}">\n'
        "<head>\n"
        f"  <title>{escaped_title}</title>\n"
        '  <meta charset="utf-8" />\n'
        '  <link rel="stylesheet" type="text/css" href="../styles/style.css" />\n'
        "</head>\n"
        "<body>\n"
        f"{body_html}\n"
        "</body>\n"
        "</html>\n"
    )


def _render_cover_xhtml(book_title: str, language: str) -> str:
    escaped_title = _xml_escape(book_title)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        f'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{_xml_escape(language)}" lang="{_xml_escape(language)}">\n'
        "<head>\n"
        f"  <title>{escaped_title}</title>\n"
        '  <meta charset="utf-8" />\n'
        '  <link rel="stylesheet" type="text/css" href="styles/style.css" />\n'
        "</head>\n"
        '<body class="cover-page">\n'
        f'  <div><img src="images/cover.jpg" alt="{escaped_title}" /></div>\n'
        "</body>\n"
        "</html>\n"
    )


def _render_nav_xhtml(book_title: str, chapters: list[ChapterData], language: str) -> str:
    items = "\n".join(
        f'      <li><a href="chapters/ch_{ch.number:04d}.xhtml">{_xml_escape(ch.title)}</a></li>'
        for ch in chapters
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{_xml_escape(language)}" lang="{_xml_escape(language)}">\n'
        "<head>\n"
        f"  <title>{_xml_escape(book_title)} - Table of Contents</title>\n"
        '  <meta charset="utf-8" />\n'
        '  <link rel="stylesheet" type="text/css" href="styles/style.css" />\n'
        "</head>\n"
        "<body>\n"
        '  <nav epub:type="toc" id="toc">\n'
        "    <h1>Table of Contents</h1>\n"
        "    <ol>\n"
        f"{items}\n"
        "    </ol>\n"
        "  </nav>\n"
        "</body>\n"
        "</html>\n"
    )


def _render_toc_ncx(book_uid: str, book_title: str, chapters: list[ChapterData]) -> str:
    nav_points = []
    for idx, ch in enumerate(chapters, start=1):
        nav_points.append(
            f'    <navPoint id="navPoint-{idx}" playOrder="{idx}">\n'
            f"      <navLabel><text>{_xml_escape(ch.title)}</text></navLabel>\n"
            f'      <content src="chapters/ch_{ch.number:04d}.xhtml" />\n'
            "    </navPoint>"
        )
    nav_map = "\n".join(nav_points)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n'
        "  <head>\n"
        f'    <meta name="dtb:uid" content="{_xml_escape(book_uid)}" />\n'
        '    <meta name="dtb:depth" content="1" />\n'
        '    <meta name="dtb:totalPageCount" content="0" />\n'
        '    <meta name="dtb:maxPageNumber" content="0" />\n'
        "  </head>\n"
        f"  <docTitle><text>{_xml_escape(book_title)}</text></docTitle>\n"
        "  <navMap>\n"
        f"{nav_map}\n"
        "  </navMap>\n"
        "</ncx>\n"
    )


def _render_content_opf(
    book_uid: str,
    book_title: str,
    author: str,
    language: str,
    chapters: list[ChapterData],
    has_cover: bool,
) -> str:
    manifest_items = [
        '    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml" />',
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav" />',
        '    <item id="css" href="styles/style.css" media-type="text/css" />',
    ]
    spine_items = []
    cover_meta = ""

    if has_cover:
        manifest_items.append(
            '    <item id="cover-image" href="images/cover.jpg" media-type="image/jpeg" properties="cover-image" />'
        )
        manifest_items.append(
            '    <item id="cover" href="cover.xhtml" media-type="application/xhtml+xml" />'
        )
        spine_items.append('    <itemref idref="cover" />')
        cover_meta = '\n    <meta name="cover" content="cover-image" />'

    for ch in chapters:
        item_id = f"ch_{ch.number:04d}"
        manifest_items.append(
            f'    <item id="{item_id}" href="chapters/{item_id}.xhtml" media-type="application/xhtml+xml" />'
        )
        spine_items.append(f'    <itemref idref="{item_id}" />')

    manifest_xml = "\n".join(manifest_items)
    spine_xml = "\n".join(spine_items)

    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="BookId">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'    <dc:identifier id="BookId">{_xml_escape(book_uid)}</dc:identifier>\n'
        f"    <dc:title>{_xml_escape(book_title)}</dc:title>\n"
        f"    <dc:creator>{_xml_escape(author)}</dc:creator>\n"
        f"    <dc:language>{_xml_escape(language)}</dc:language>{cover_meta}\n"
        "  </metadata>\n"
        "  <manifest>\n"
        f"{manifest_xml}\n"
        "  </manifest>\n"
        '  <spine toc="ncx">\n'
        f"{spine_xml}\n"
        "  </spine>\n"
        "</package>\n"
    )


def build_epub(
    output_path: Path,
    book_title: str,
    chapters: Iterable[ChapterData],
    author: str = "Guiltythree",
    language: str = "en",
    cover_bytes: bytes | None = None,
) -> Path:
    """Writes a valid EPUB 2/3 archive containing all given chapters."""
    chapter_list = list(chapters)
    if not chapter_list:
        raise ValueError("Cannot build an EPUB with zero chapters.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    book_uid = f"urn:uuid:{uuid.uuid4()}"
    cover_jpeg = _convert_cover_to_jpeg(cover_bytes)
    has_cover = cover_jpeg is not None

    container_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        "  <rootfiles>\n"
        '    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml" />\n'
        "  </rootfiles>\n"
        "</container>\n"
    )

    with zipfile.ZipFile(output_path, "w") as zf:
        # EPUB spec requires `mimetype` to be the first entry and uncompressed.
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container_xml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/styles/style.css", EPUB_CSS, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr(
            "OEBPS/nav.xhtml",
            _render_nav_xhtml(book_title, chapter_list, language),
            compress_type=zipfile.ZIP_DEFLATED,
        )
        zf.writestr(
            "OEBPS/toc.ncx",
            _render_toc_ncx(book_uid, book_title, chapter_list),
            compress_type=zipfile.ZIP_DEFLATED,
        )
        zf.writestr(
            "OEBPS/content.opf",
            _render_content_opf(book_uid, book_title, author, language, chapter_list, has_cover),
            compress_type=zipfile.ZIP_DEFLATED,
        )

        if cover_jpeg is not None:
            zf.writestr("OEBPS/images/cover.jpg", cover_jpeg, compress_type=zipfile.ZIP_DEFLATED)
            zf.writestr(
                "OEBPS/cover.xhtml",
                _render_cover_xhtml(book_title, language),
                compress_type=zipfile.ZIP_DEFLATED,
            )

        for ch in chapter_list:
            zf.writestr(
                f"OEBPS/chapters/ch_{ch.number:04d}.xhtml",
                _render_chapter_xhtml(ch, language),
                compress_type=zipfile.ZIP_DEFLATED,
            )

    return output_path
