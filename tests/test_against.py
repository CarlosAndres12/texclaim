"""Phase 26b: citations without a .bib, pinpoints, reference-document mode, document checks and
the Word copy with comments."""

import json
import shutil
import zipfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from texclaim.config import Settings
from texclaim.formats import fetch as F
from texclaim.formats.citations import attribution, is_generated, rewrite
from texclaim.reporting import doccheck as D
from texclaim.sources.links import resolve_links
from texclaim.sources.structure import infer, pinpoints

EXAMPLES = Path(__file__).parent.parent / "examples"
needs_pandoc = pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc not installed")


# ---- citations without a .bib ----------------------------------------------------------------
def test_links_and_source_footnotes_become_citations_line_for_line(tmp_path):
    (tmp_path / "audit.md").write_text("# Audit\n\n## Section 4\n\nFindings.\n")
    md = (
        "# Report\n\n"
        "Sales rose 4% last year [as reported](https://example.org/news/sales).\n\n"
        "See the [audit](audit.md#section-4) and the [method](#method).\n\n"
        "The model is described elsewhere.[^1] It was tuned twice.[^2]\n\n"
        "## Method\n\n"
        "[^1]: Source: https://doi.org/10.1000/xyz123\n"
        "[^2]: The tuning was done by hand.\n"
    )
    out = rewrite(md, doc_dir=tmp_path, paper=tmp_path)
    assert out is not None
    assert out.markdown.count("\n") == md.count("\n")  # line numbers never move
    kinds = {link.kind: link for link in out.links}
    assert {"web", "file", "xref", "footnote"} <= set(kinds)
    web = kinds["web"]
    assert web.key.startswith("lnk-") and is_generated(web.key) and f"[@{web.key}]" in out.markdown
    assert kinds["file"].exists and kinds["file"].anchor == "section-4"
    assert kinds["xref"].exists  # #method is a heading of the document
    assert "10.1000/xyz123" in out.bibtex  # a DOI note is an academic citation
    # a note that is not a source stays text (a claim), not a citation
    assert "[^2]" in out.markdown or "tuned twice" in out.markdown
    # keys come from the content: the same document gives the same keys
    again = rewrite(md, doc_dir=tmp_path, paper=tmp_path)
    assert [x.key for x in again.links] == [x.key for x in out.links]


def test_attributions_en_es():
    assert attribution("According to the Central Bank, inflation fell.") == "the Central Bank"
    assert "Ministerio" in attribution("Según el Ministerio de Salud, los casos bajaron.")
    assert attribution("Inflation fell in May.") == ""


# ---- structure and pinpoints -------------------------------------------------------------------
CONTRACT = """1. Definitions
1.1 "Monthly Fee" means EUR 18,500.
1.2 "Effective Date" means 1 April 2025.
2. Term
2.1 This Agreement starts on the Effective Date and continues for thirty-six (36) months.
7. Liability
7.1 Liability is limited to the fees paid in the previous twelve (12) months.
7.2 The limit in clause 7.1 does not apply to fraud.
Schedule A Services
Managed hosting.
"""


def test_structure_finds_clauses_definitions_and_pinpoints():
    st = infer(CONTRACT)
    assert {"1", "1.1", "2.1", "7.1", "7.2"} <= set(st.clause_numbers)
    assert {"Monthly Fee", "Effective Date"} <= set(st.definitions)
    assert st.find("annex", "A") is not None and st.find("clause", "11.2") is None
    ps = pinpoints("as clause 7.2 and art. 23.2 say; see Table 3, Sheet1!B12 and 00:14:32")
    got = {(p.kind, p.number) for p in ps}
    assert {("clause", "7.2"), ("clause", "23.2"), ("table", "3"), ("cell", "Sheet1!B12"),
            ("time", "00:14:32")} <= got  # fmt: skip


# ---- deterministic document checks -------------------------------------------------------------
def test_amounts_dates_and_arithmetic():
    src_am = D.amounts("EUR 18,500 per month; a cap of 25%", "en")
    du = D.durations("thirty-six (36) months")
    assert du and du[0].value == 36 and du[0].unit == "month"
    assert D._amount_found(D.amounts("EUR 222,000 a year")[0], src_am, du)  # 18,500 x 12
    assert not D._amount_found(D.amounts("EUR 21,500")[0], src_am, du)
    src_d = D.dates("starts on 1 April 2025")
    assert D._date_found(D.dates("31 March 2028")[0], src_d, du)  # start + 36 months - 1 day
    assert not D._date_found(D.dates("31 March 2029")[0], src_d, du)
    assert D.dates("2025-04-01")[0].dates == [date(2025, 4, 1)]
    msg = D.MSG["en"]
    assert D.arithmetic("Unemployment fell 0.8 points, from 12.4% to 11.8%.", "en", msg)
    assert not D.arithmetic("Unemployment fell 0.6 points, from 12.4% to 11.8%.", "en", msg)
    assert D.arithmetic("Unemployment rose 0.6 points, from 12.4% to 11.8%.", "en", msg)
    assert D.date_arithmetic("From 1 March 2025 for 24 months, until 1 March 2028.", msg, "en")
    assert not D.date_arithmetic("From 1 March 2025 for 24 months, until 1 March 2027.", msg,
                                 "en")  # fmt: skip
    es = D.MSG["es"]
    assert D.arithmetic("El paro bajó 0,6 puntos, de 12,4% a 11,8%.", "es", es) == []
    assert "0,6" in D.arithmetic("El paro bajó 0,8 puntos, de 12,4% a 11,8%.", "es", es)[0]


# ---- linked sources ------------------------------------------------------------------------------
def _links(tmp_path, md):
    return rewrite(md, doc_dir=tmp_path, paper=tmp_path).links


def test_file_links_are_confined_and_web_fetching_is_off_by_default(tmp_path):
    outside = tmp_path.parent / "outside_secret.md"
    outside.write_text("# Secret\n\nNot for you.\n")
    paper = tmp_path / "p"
    paper.mkdir()
    (paper / "policy.md").write_text("# Policy\n\n## Retention\n\nRecords are kept 60 days.\n")
    md = ("A [policy](policy.md) and a [secret](../outside_secret.md) and "
          "[a page](https://example.org/a).\n")  # fmt: skip
    links = _links(paper, md)
    keys = {link.key for link in links if link.key}
    called = []
    out = resolve_links(paper, links, keys, Settings(), "report",
                        fetcher=lambda *a, **k: called.append(a))  # fmt: skip
    policy = next(link for link in links if link.path == "policy.md")
    assert out.results[policy.key].status == "FULL_TEXT"
    statuses = {r.status for r in out.results.values()}
    assert "NO_SOURCE" in statuses
    refused = [r for r in out.results.values() if any(t["outcome"] == "refused" for t in r.trail)]
    assert len(refused) == 1  # ../outside_secret.md is outside the project
    assert out.not_fetched == 1 and called == []  # web fetching is off outside news


def test_web_links_use_the_guarded_client(tmp_path):
    """A redirect to a private host is refused hop by hop; the guarded fetch is the only route."""

    def handler(req):
        return httpx.Response(302, headers={"location": "http://inside.example.org/"})

    seen = []
    t = httpx.MockTransport(lambda r: (seen.append(r), handler(r))[1])

    def resolve(host, port):
        return {"news.example.org": ["93.184.216.34"], "inside.example.org": ["10.0.0.7"]}[host]

    def fetcher(url, **kw):
        return F.fetch(url, resolve=resolve, transport=t, **kw)

    links = _links(tmp_path, "Rents rose [a lot](https://news.example.org/a).\n")
    s = Settings.model_validate({"links": {"web_fetch": "on"}})
    cache = SimpleNamespace(root=tmp_path / "c")
    out = resolve_links(tmp_path, links, {links[0].key}, s, "report", cache=cache,
                        fetcher=fetcher)  # fmt: skip
    r = out.results[links[0].key]
    assert r.status == "NO_SOURCE" and out.failed == 1 and len(seen) == 1

    def ok(req):
        return httpx.Response(200, headers={"content-type": "text/html"},
                              content=b"<html><head><title>Rents</title></head><body><article>"
                              b"<p>Rents rose 4% in May.</p></article></body></html>")  # fmt: skip

    t2 = httpx.MockTransport(ok)
    out = resolve_links(
        tmp_path,
        links,
        {links[0].key},
        s,
        "report",
        cache=cache,
        fetcher=lambda u, **kw: F.fetch(u, resolve=resolve, transport=t2, **kw),
    )
    r = out.results[links[0].key]
    assert r.status == "FULL_TEXT" and r.provider == "web" and "Rents" in r.version


# ---- reference-document mode, end to end with the demo verifier -------------------------------
@needs_pandoc
def test_contract_example_against_the_contract(tmp_path, monkeypatch):
    from texclaim.check import CheckOptions, run_check
    from texclaim.config import load_settings
    from texclaim.reporting.docx_comments import export_comments_docx
    from texclaim.reporting.write import write_reports
    from texclaim.verifier.demo import DemoVerifier

    paper = tmp_path / "contract_en"
    shutil.copytree(EXAMPLES / "contract_en", paper)
    s = load_settings(paper, {"against": "contract.pdf", "offline": True, "model": "demo"})
    out = run_check(paper, s, DemoVerifier(delay=0), CheckOptions(cache_dir=tmp_path / "cache"))
    assert out.status == "completed"
    md, js, _ = write_reports(paper, s, out, cache_dir=tmp_path / "cache")
    rep = json.loads(js.read_text())
    assert rep["profile"] == "contract"
    assert rep["reference_document"]["name"] == "contract.pdf"
    assert all(u["bib_key"] == "@doc" for u in rep["units"]) and len(rep["units"]) >= 12
    codes = {(i["code"], i["line"]) for i in rep["integrity"] if i["group"] == "document"}
    assert ("CLAUSE_NOT_FOUND", 14) in codes  # clause 11.2 does not exist
    assert ("AMOUNT_NOT_IN_SOURCE", 7) in codes  # EUR 21,500 (the contract says 18,500)
    assert ("DATE_NOT_IN_SOURCE", 6) in codes  # 31 March 2029 (36 months from 1 April 2025)
    assert ("UNDEFINED_TERM", 16) in codes  # "Termination Fee"
    lines = {line for _, line in codes}
    assert not lines & {5, 9, 10, 11, 13, 17}  # correct statements raise no document check
    assert "reference document" in md.read_text()
    # the contract PDF is not "the compiled manuscript"
    from texclaim.reporting.annotate import compiled_pdf

    assert compiled_pdf(paper, rep) is None
    before = (paper / "memo.docx").read_bytes()
    path, res = export_comments_docx(paper, rep)
    assert (paper / "memo.docx").read_bytes() == before  # the manuscript is never changed
    assert res["placed"] >= 4
    with zipfile.ZipFile(path) as z:
        comments = z.read("word/comments.xml").decode()
        doc = z.read("word/document.xml").decode()
        assert "11.2" in comments and "commentRangeStart" in doc
        assert "comments.xml" in z.read("word/_rels/document.xml.rels").decode()
        assert "/word/comments.xml" in z.read("[Content_Types].xml").decode()


@needs_pandoc
def test_comments_docx_from_markdown(tmp_path):
    from texclaim.reporting.docx_comments import export_comments_docx

    (tmp_path / "note.md").write_text("# Note\n\nThe fee is EUR 21,500.\n\nAll good.\n")
    rep = {"profile": "contract", "claims": [{"file": "note.md", "line": 3,
                                              "text": "The fee is EUR 21,500."}],
           "findings": [{"kind": "unit", "verdict": "CONTRADICTED", "bib_key": "@doc",
                         "claim_text": "The fee is EUR 21,500.", "what_is_wrong": "18,500",
                         "suppressed": False}],
           "integrity": []}  # fmt: skip
    path, res = export_comments_docx(tmp_path, rep)
    assert path.name == "note_texclaim_comments.docx" and res == {"placed": 1, "unplaced": 0}
    with zipfile.ZipFile(path) as z:
        assert "Misstated" in z.read("word/comments.xml").decode()
