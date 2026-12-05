from shadow_scraper import (
    ChapterData,
    clean_chapter_title,
    parse_chapter_html,
    slugify,
)

SAMPLE_HTML = """
<html>
  <body>
    <h2>Chapter 12 - The First Nightmare</h2>
    <div class="prose">
      <div class="chapter-source-note">Read on shadowslave.space</div>
      <p>  First   paragraph.  </p>
      <blockquote> A quoted line. </blockquote>
      <hr>
      <div>
        <p>Nested paragraph.</p>
        <blockquote>Nested quote.</blockquote>
      </div>
      <script>alert('x')</script>
    </div>
  </body>
</html>
"""


def test_clean_chapter_title_strips_prefixes():
    assert clean_chapter_title("Shadow Slave Chapter 5 - The Awakening", 5) == (
        "Chapter 5: The Awakening"
    )
    assert clean_chapter_title("Chapter 7: Alone", 7) == "Chapter 7: Alone"
    assert clean_chapter_title("", 9) == "Chapter 9"


def test_slugify_is_filesystem_safe():
    assert slugify("Shadow Slave - Vol 1") == "Shadow_Slave_-_Vol_1"
    assert slugify("  ...  ") == "shadow_slave"


def test_parse_chapter_html_extracts_blocks():
    chapter = parse_chapter_html(SAMPLE_HTML, 12)

    assert isinstance(chapter, ChapterData)
    assert chapter.number == 12
    assert chapter.title == "Chapter 12: The First Nightmare"

    kinds = [kind for kind, _ in chapter.blocks]
    assert kinds == ["p", "blockquote", "hr", "p", "blockquote"]

    texts = [text for _, text in chapter.blocks]
    assert texts[0] == "First paragraph."
    assert texts[1] == "A quoted line."
    assert texts[2] == "***"
    assert texts[3] == "Nested paragraph."
    assert texts[4] == "Nested quote."
    assert not any("Read on shadowslave" in t for t in texts)
    assert not any("alert" in t for t in texts)
