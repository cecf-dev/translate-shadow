import json
from pathlib import Path

import pytest

from build_site import build_site

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


def _write_chapter(path: Path, number: int, title: str, text: str, summary: str = "") -> None:
    payload = {
        "number": number,
        "title": title,
        "blocks": [["p", text], ["hr", "***"]],
    }
    if summary:
        payload["chapter_summary"] = summary
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


@pytest.fixture()
def caches(tmp_path):
    en = tmp_path / "en"
    es = tmp_path / "es"
    en.mkdir()
    es.mkdir()

    _write_chapter(en / "ch_0001.json", 1, "Chapter 1: Start", "English one.")
    _write_chapter(en / "ch_0002.json", 2, "Chapter 2: Two", "English two.")
    _write_chapter(en / "ch_0096.json", 96, "Chapter 96: Three", "English 96.")
    _write_chapter(en / "ch_0400.json", 400, "Chapter 400: Four", "English 400.")
    _write_chapter(en / "ch_3161.json", 3161, "Chapter 3161: Extra", "English extra.")

    _write_chapter(es / "ch_0000_es.json", 0, "Volumen Auxiliar", "Contenido auxiliar.", "Resumen 0.")
    _write_chapter(es / "ch_0001_es.json", 1, "Capítulo 1: Inicio", "Uno en español.")
    _write_chapter(es / "ch_0096_es.json", 96, "Capítulo 96: Tres", "Noventa y seis.")
    return en, es


def _build(tmp_path, caches, **kwargs):
    en, es = caches
    out = tmp_path / "site"
    index = build_site(
        en_cache=en,
        es_cache=es,
        output_dir=out,
        web_dir=WEB_DIR,
        cover_path=tmp_path / "no-cover.webp",
        **kwargs,
    )
    return out, index


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_generates_site_and_assets(tmp_path, caches):
    out, index = _build(tmp_path, caches)

    assert (out / "index.html").exists()
    assert (out / "assets" / "style.css").exists()
    assert (out / "assets" / "app.js").exists()
    assert (out / "data" / "index.json").exists()
    assert (out / "data" / "ch" / "en" / "0001.json").exists()
    assert (out / "data" / "ch" / "es" / "0000.json").exists()

    written = json.loads((out / "data" / "index.json").read_text(encoding="utf-8"))
    assert written["meta"]["counts"] == {"en": 5, "es": 3}


def test_disclaimer_present(tmp_path, caches):
    out, index = _build(tmp_path, caches)
    assert "traducción de fans" in index["meta"]["disclaimer"].lower()
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "traducción de fans" in html.lower()


def test_language_availability(tmp_path, caches):
    _, index = _build(tmp_path, caches)
    chapters = {c["n"]: c for c in index["chapters"]}

    assert chapters[1]["en"] == "Chapter 1: Start"
    assert chapters[1]["es"] == "Capítulo 1: Inicio"
    assert chapters[2]["es"] is None
    assert chapters[0]["en"] is None
    assert chapters[0]["es"] == "Volumen Auxiliar"


def test_volume_mapping(tmp_path, caches):
    _, index = _build(tmp_path, caches)
    volumes = {v["id"]: v for v in index["volumes"]}

    assert volumes["vol-0"]["chapters"] == [0]
    assert volumes["vol-1"]["chapters"] == [1, 2]
    assert volumes["vol-2"]["chapters"] == [96]
    assert volumes["vol-3"]["chapters"] == [400]
    assert volumes["vol-extra"]["chapters"] == [3161]
    assert volumes["vol-1"]["es_count"] == 1


def test_chapter_files_keep_blocks(tmp_path, caches):
    out, _ = _build(tmp_path, caches)
    payload = json.loads((out / "data" / "ch" / "es" / "0001.json").read_text(encoding="utf-8"))
    assert payload["title"] == "Capítulo 1: Inicio"
    assert payload["blocks"][0] == ["p", "Uno en español."]

    vol0 = json.loads((out / "data" / "ch" / "es" / "0000.json").read_text(encoding="utf-8"))
    assert vol0["chapter_summary"] == "Resumen 0."


def test_incremental_is_idempotent(tmp_path, caches):
    out, _ = _build(tmp_path, caches)
    first = _snapshot(out)

    _build(tmp_path, caches)

    assert _snapshot(out) == first


def test_incremental_rewrites_only_changed_chapter(tmp_path, caches):
    out, _ = _build(tmp_path, caches)
    first = _snapshot(out)

    en, _ = caches
    _write_chapter(en / "ch_0001.json", 1, "Chapter 1: Renamed", "English one.")
    _build(tmp_path, caches)
    second = _snapshot(out)

    changed = {name for name in first if first[name] != second.get(name)}
    assert changed == {"data/ch/en/0001.json", "data/index.json"}


def test_incremental_adds_new_chapter(tmp_path, caches):
    out, _ = _build(tmp_path, caches)
    en, _ = caches
    _write_chapter(en / "ch_0003.json", 3, "Chapter 3: New", "New one.")

    _, index = _build(tmp_path, caches)

    assert (out / "data" / "ch" / "en" / "0003.json").exists()
    assert index["meta"]["counts"]["en"] == 6


def test_full_rebuild_removes_stray_files(tmp_path, caches):
    out, _ = _build(tmp_path, caches)
    stray = out / "data" / "ch" / "en" / "9999.json"
    stray.write_text("{}", encoding="utf-8")

    _build(tmp_path, caches, full=True)

    assert not stray.exists()


def test_prune_removes_stale_chapter(tmp_path, caches):
    out, _ = _build(tmp_path, caches)
    en, _ = caches
    (en / "ch_0002.json").unlink()
    stale = out / "data" / "ch" / "en" / "0002.json"
    assert stale.exists()

    _build(tmp_path, caches)
    assert stale.exists()

    _build(tmp_path, caches, prune=True)
    assert not stale.exists()


def test_no_caches_raises(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ValueError):
        build_site(
            en_cache=empty / "en",
            es_cache=empty / "es",
            output_dir=tmp_path / "site",
            web_dir=WEB_DIR,
            cover_path=tmp_path / "no-cover.webp",
        )
