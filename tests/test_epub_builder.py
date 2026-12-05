import zipfile

import pytest

from epub_builder import ChapterData, build_epub


def _chapters():
    return [
        ChapterData(number=1, title="Chapter 1: Start", blocks=[("p", "Hello"), ("hr", "***")]),
        ChapterData(number=2, title="Chapter 2: End", blocks=[("blockquote", "Quote")]),
    ]


def test_build_epub_creates_valid_archive(tmp_path):
    out = build_epub(
        output_path=tmp_path / "book.epub",
        book_title="Test Book",
        chapters=_chapters(),
        author="Author",
        language="es",
    )

    assert out.exists()

    with zipfile.ZipFile(out) as zf:
        names = zf.namelist()
        first = zf.infolist()[0]
        assert first.filename == "mimetype"
        assert first.compress_type == zipfile.ZIP_STORED
        assert zf.read("mimetype") == b"application/epub+zip"

        assert "META-INF/container.xml" in names
        assert "OEBPS/content.opf" in names
        assert "OEBPS/nav.xhtml" in names
        assert "OEBPS/chapters/ch_0001.xhtml" in names
        assert "OEBPS/chapters/ch_0002.xhtml" in names

        opf = zf.read("OEBPS/content.opf").decode("utf-8")
        assert "<dc:language>es</dc:language>" in opf
        assert "<dc:title>Test Book</dc:title>" in opf

        ch1 = zf.read("OEBPS/chapters/ch_0001.xhtml").decode("utf-8")
        assert "Chapter 1: Start" in ch1
        assert "Hello" in ch1
        assert 'class="scene-break"' in ch1


def test_build_epub_without_cover_has_no_cover_entries(tmp_path):
    out = build_epub(
        output_path=tmp_path / "nocover.epub",
        book_title="No Cover",
        chapters=_chapters(),
    )
    with zipfile.ZipFile(out) as zf:
        opf = zf.read("OEBPS/content.opf").decode("utf-8")
        assert "cover-image" not in opf
        assert "OEBPS/cover.xhtml" not in zf.namelist()


def test_build_epub_requires_chapters(tmp_path):
    with pytest.raises(ValueError):
        build_epub(output_path=tmp_path / "empty.epub", book_title="Empty", chapters=[])
