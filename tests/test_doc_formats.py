"""Phase 26a formats: HTML, ODT, RTF, EPUB, TXT and PDF manuscripts (PLAN_V4 §6.3-6.4)."""

import shutil
import subprocess
from pathlib import Path

import pytest

from fixtures.make_pdfs import make_pdf, make_scanned_pdf
from texclaim import formats, profiles
from texclaim.config import ConfigError, Settings
from texclaim.formats.html import html_to_markdown
from texclaim.formats.text import heading_level, md_lead, txt_to_markdown

needs_pandoc = pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc not installed")
EXAMPLES = Path(__file__).parents[1] / "examples"

ARTICLE = """<!DOCTYPE html><html lang="en"><head><title>Bridge reopens | Courier</title>
<meta property="og:type" content="article"><meta name="author" content="Ana Ruiz">
<meta property="article:published_time" content="2026-10-02T09:00:00Z">
<script>var x = 1;</script></head><body>
<header class="site-header"><nav>Home Local</nav></header>
<article><h1>Bridge reopens after repairs</h1>
<p class="standfirst">The bridge reopened on Monday after six months of work.</p>
<p class="byline">By Ana Ruiz</p>
<p>The repairs cost 3.2 million euros, the city said.</p>
<div class="share-buttons">Share on social</div>
<p>"Traffic will be back to normal within a week," said the mayor, Luis Gómez.</p>
<figure><img src="bridge.png"><figcaption>The bridge on Monday</figcaption></figure>
<p>Cyclists asked for a separate lane.</p></article>
<footer class="site-footer">Copyright</footer></body></html>
"""


def test_html_article_cleaned_with_front_matter(tmp_path):
    (tmp_path / "bridge.png").write_bytes(b"\x89PNG")
    c = html_to_markdown(ARTICLE, tmp_path)
    md = c.markdown
    assert md.startswith('---\ntitle: "Bridge reopens | Courier"')
    assert 'author: "Ana Ruiz"' in md and 'date: "2026-10-02"' in md
    assert "abstract: |" in md and "six months of work" in md.split("---")[1]
    for junk in ("var x", "Home Local", "Share on social", "Copyright", "By Ana Ruiz"):
        assert junk not in md
    assert "# Bridge reopens after repairs" in md  # the body has a heading of its own
    assert "![The bridge on Monday](bridge.png)" in md
    assert c.meta["article"] is True and c.units[0] == "Bridge reopens after repairs"
    assert "The repairs cost 3.2 million euros, the city said." in c.units


def test_html_project_is_news_with_roles(tmp_path):
    (tmp_path / "story.html").write_text(ARTICLE)
    prep, parsed, profile = formats.parse(tmp_path, Settings())
    assert prep.kind == "html" and profile == "news"
    assert profiles.stored(tmp_path)["reason"] == "an HTML article"
    roles = {c.text_norm[:20]: c.role for c in parsed.claims}
    assert roles["The bridge reopened "] == "abstract"  # standfirst
    assert roles["The repairs cost 3.2"] == "abstract"  # lede
    assert roles["Cyclists asked for a"] == "conclusion"  # closing paragraph
    formats.remap(prep, parsed)
    c = next(c for c in parsed.claims if c.text_norm.startswith("The repairs"))
    assert prep.units[c.line_start - 1].startswith("The repairs")


def test_plain_html_page_without_article_markup_is_a_report(tmp_path):
    (tmp_path / "page.html").write_text(
        "<html><body><h1>Annual report</h1><h2>Key findings</h2>"
        "<p>Our sales rose 4% over the year 2025.</p>"
        "<h2>Details</h2><p>Sales were 104 units against 100 in 2024.</p></body></html>"
    )
    prep, parsed, profile = formats.parse(tmp_path, Settings())
    assert profile == "report"
    c = next(c for c in parsed.claims if c.text_norm.startswith("Our sales rose"))
    assert c.role == "abstract"  # "Key findings" is the report's summary


MEMO = """BUDGET MEMO
===========

Executive summary

Total spending fell 5% in the year 2025. The new office opened in May.

1. Spending

1.1 Total spending was 9.5 million euros, against 10 million in 2024.

* Travel fell by half.
* Rent stayed the same.

RECOMMENDATIONS

The board should approve the 2026 plan.
"""


def test_txt_headings_lists_and_line_locations(tmp_path):
    md = txt_to_markdown(MEMO)
    assert md.count("\n") == MEMO.count("\n")  # one markdown line per text line
    lines = md.split("\n")
    assert lines[0].startswith("# BUDGET MEMO") and lines[1] == ""
    assert lines[3].startswith("#") and "Executive summary" in lines[3]
    assert lines[11] == "- Travel fell by half."
    assert lines[14].startswith("#") and "RECOMMENDATIONS" in lines[14]
    assert md_lead("12. Not a list") == "12\\. Not a list"
    assert heading_level("Plain sentence that ends with a period.", True, "") == 0
    (tmp_path / "memo.txt").write_text(MEMO)
    prep, parsed, profile = formats.parse(tmp_path, Settings())
    formats.remap(prep, parsed)
    assert prep.kind == "txt" and prep.unit_label == "line" and profile == "report"
    c = next(c for c in parsed.claims if c.text_norm.startswith("Total spending fell"))
    assert c.line_start == 6 and c.role == "abstract"
    assert next(c for c in parsed.claims if "approve" in c.text_norm).role == "conclusion"


def test_txt_policy_example_parses(tmp_path):
    shutil.copytree(EXAMPLES / "policy_en", tmp_path / "p")
    prep, parsed, profile = formats.parse(tmp_path / "p", Settings(profile="compliance"))
    assert profile == "compliance"
    summary = [c.text_norm for c in parsed.claims if c.role == "abstract"]
    assert any("30 days" in t for t in summary) and not any("1.1" in t for t in summary)


@needs_pandoc
@pytest.mark.parametrize("ext", ["odt", "rtf", "epub"])
def test_pandoc_formats(tmp_path, ext):
    src = (
        "# Executive summary\n\nOur total costs fell 5% in 2025.\n\n"
        "# Details\n\nCosts were 95 against 100.\n"
    )
    out = tmp_path / f"report.{ext}"
    subprocess.run(["pandoc", "-f", "markdown", "-o", str(out)], input=src.encode(), check=True)
    prep, parsed, profile = formats.parse(tmp_path, Settings())
    formats.remap(prep, parsed)
    assert prep.kind == ext and prep.unit_label == "paragraph" and profile == "report"
    c = next(c for c in parsed.claims if c.text_norm.startswith("Our total costs fell"))
    assert c.role == "abstract" and prep.units[c.line_start - 1].startswith("Our total costs fell")


def _pdf(tmp_path, pages):
    (tmp_path / "policy.pdf").write_bytes(make_pdf(pages))


POLICY_PAGES = [
    "1. Summary\n\nAll records are deleted within 30 days of closure. "
    "Backups are kept for 90 days.\n\n2. Retention\n\n2.1 Records must be deleted within 60 days.",
    "3. Training\n\n3.1 New staff complete privacy training in their first month.",
]


def test_pdf_with_text_layer_only_via_main(tmp_path):
    _pdf(tmp_path, POLICY_PAGES)
    assert formats.detect(tmp_path, None)[1] is None  # a folder's PDFs are cited works
    prep, parsed, profile = formats.parse(tmp_path, Settings(main="policy.pdf"))
    formats.remap(prep, parsed)
    assert prep.kind == "pdf" and prep.unit_label == "page" and len(prep.units) == 2
    c = next(
        c
        for c in parsed.claims
        if c.text_norm.startswith("New staff") or "New staff" in c.text_norm
    )
    assert c.line_start == 2  # the page
    assert profile == "report"


def test_scanned_pdf_is_refused(tmp_path):
    (tmp_path / "scan.pdf").write_bytes(make_scanned_pdf())
    with pytest.raises(ConfigError, match="text layer"):
        formats.prepare(tmp_path, "scan.pdf")


def test_two_column_pdf_is_flagged(tmp_path):
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=10)
    left = "Left column sentence number {} talks about budgets."
    right = "Right column line {} is about the weather."
    for i in range(40):
        pdf.set_xy(10, 15 + i * 6)
        pdf.cell(85, 6, left.format(i))
        pdf.set_xy(110, 15 + i * 6)
        pdf.cell(85, 6, right.format(i))
    (tmp_path / "two.pdf").write_bytes(bytes(pdf.output()))
    prep = formats.prepare(tmp_path, "two.pdf")
    assert prep.meta["two_column"] == [1]
    assert any("two columns" in n for n in prep.notices)
