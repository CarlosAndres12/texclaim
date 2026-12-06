"""Metadata comparison between a .bib entry and its OpenAlex record."""

from fixtures.oa import oa_work
from texclaim.parser.bib_parser import BibEntry
from texclaim.reporting.bibcheck import compare, surname_matches, venue_matches
from texclaim.sources.openalex_client import parse_work


def entry(authors=("Smith",), year="2020", title="Deep Things", **fields) -> BibEntry:
    return BibEntry(
        key="k", bib_file="r.bib", entry_type="article", title=title,
        authors=[{"first": "A", "last": a} for a in authors], year=year, doi=None,
        arxiv_id=None, pmid=None, local_files=[], entry_hash="", missing_fields=[],
        raw_fields=dict(fields),
    )  # fmt: skip


def work(authors=("Ann Smith",), venue="Physical Review Letters", biblio=None, **kw):
    d = oa_work(**kw)
    d["authorships"] = [{"author": {"display_name": a}} for a in authors]
    d["primary_location"] = {"source": {"display_name": venue}} if venue else {}
    d["biblio"] = biblio or {}
    return parse_work(d)


def codes(e, w):
    return {c: d for c, d in compare(e, w, doi_mismatch=False)}


def test_clean_entry_has_no_issues():
    e = entry(("Smith", "Pérez García"), journal="Phys. Rev. Lett.", volume="12", number="3",
              pages="101--110")  # fmt: skip
    w = work(("Ann Smith", "Juan Pérez"), biblio={"volume": "12", "issue": "3",
             "first_page": "101", "last_page": "110"})  # fmt: skip
    assert codes(e, w) == {}


def test_every_mismatch():
    e = entry(("Smith", "Jones", "Brown"), year="2021", title="Shallow Stuff Entirely",
              journal="Nature", volume="12", pages="101--110")  # fmt: skip
    w = work(("Ann Smith", "Bo Jones"), biblio={"volume": "13", "first_page": "201",
             "last_page": "210"})  # fmt: skip
    c = codes(e, w)
    assert "Shallow Stuff" in c["TITLE_MISMATCH"]
    assert "YEAR_OFF_BY_ONE" in c and "METADATA_MISMATCH" not in c
    assert "Brown" in c["AUTHORS_MISMATCH"] and "3 authors in the entry, 2" in c["AUTHORS_MISMATCH"]
    assert "Nature" in c["VENUE_MISMATCH"]
    assert "volume 12 vs OpenAlex 13" in c["BIBLIO_MISMATCH"]
    assert "pages 101--110 vs OpenAlex 201–210" in c["BIBLIO_MISMATCH"]


def test_et_al_and_first_author():
    e = entry(("Jones", "others"))
    assert codes(e, work(("Ann Smith", "Bo Jones", "C Lee"))) == {
        "METADATA_MISMATCH": "first author Jones vs OpenAlex Ann Smith"
    }


def test_repository_and_missing_fields_say_nothing():
    e = entry(journal="arXiv preprint arXiv:2001.00001", pages="1--2")
    assert codes(e, work(venue="arXiv (Cornell University)")) == {}
    assert codes(entry(journal="Nature"), work(venue="arXiv (Cornell University)")) == {}
    d = oa_work()
    d["primary_location"] = {"source": {"display_name": "ORBi", "type": "repository"}}
    assert parse_work(d).venues == []


def test_helpers():
    assert surname_matches("Pérez García", "J. García")
    assert surname_matches("Du", "Jingfei Du") and surname_matches("de la Cruz", "Ana Cruz")
    assert not surname_matches("Smith", "Ann Smithson")
    assert venue_matches("J. Mach. Learn. Res.", "Journal of Machine Learning Research")
    assert venue_matches(
        "IEEE Transactions on Pattern Analysis and Machine Intelligence",
        "IEEE Transactions on Pattern Analysis and Machine Intelligence",
    )
    assert not venue_matches("Nature", "Science")


def test_short_page_range():
    e = entry(pages="1234-56")
    assert codes(e, work(biblio={"first_page": "1234", "last_page": "1256"})) == {}


# ---- v3: raw fields, capitals, corrections, Crossref, preprints, duplicates ------------------
from texclaim.reporting.bibcheck import (  # noqa: E402
    corrections,
    raw_fields,
    render_corrected,
    unprotected_caps,
)

RAW = """@article{k,
  title   = {{BERT} for SQuAD and ImageNet},
  author  = "Smith, Ann and Jones, {Bo}",
  journal = jmlr # " extra",
  volume  = 12,
  pages   = {101--110},
  note    = {keep me}
}"""


def test_raw_fields_keep_values_as_written():
    f = dict(raw_fields(RAW))
    assert f["title"] == "{{BERT} for SQuAD and ImageNet}"
    assert f["author"] == '"Smith, Ann and Jones, {Bo}"'
    assert f["journal"] == 'jmlr # " extra"'
    assert f["volume"] == "12" and f["note"] == "{keep me}"


def test_unprotected_caps():
    assert unprotected_caps("{{BERT} for SQuAD and ImageNet}") == ["SQuAD", "ImageNet"]
    assert unprotected_caps("{{Whole Title in BRACES}}") == []
    assert unprotected_caps("{An $O(N^2)$ method for GPUs on iOS}") == ["GPUs", "iOS"]
    assert unprotected_caps("{Deep Residual Learning}") == []


def test_corrections_and_rendered_entry():
    e = entry(("Smith", "Jones"), journal="Nature", volume="12", pages="101--110")
    e.raw_text = RAW
    w = work(("Ann Smith", "Bo Jones"), venue="Science",
             biblio={"volume": "13", "first_page": "201", "last_page": "210"},
             doi="10.1000/x")  # fmt: skip
    fix = corrections(e, w, {c for c, _ in compare(e, w, doi_mismatch=False)})
    assert fix["journal"] == ('jmlr # " extra"', "Science")  # old value as written
    assert fix["volume"] == ("12", "13") and fix["pages"] == ("101--110", "201--210")
    assert fix["doi"] == (None, "10.1000/x")
    assert "author" not in fix and "title" not in fix
    text = render_corrected(e, fix, "OpenAlex")
    assert "%   volume: 12" in text and "%   doi: (missing)" in text
    assert "volume  = {13}," in text and "note    = {keep me}," in text
    assert "title   = {{BERT} for SQuAD and ImageNet}," in text  # untouched fields as written
    assert text.rstrip().endswith("}")


def test_crossref_record_is_compared_like_openalex():
    from texclaim.sources.crossref_client import parse_crossref

    w = parse_crossref({
        "DOI": "10.1000/ABC", "title": ["A <i>Study</i> of Things"],
        "author": [{"given": "Ann", "family": "Smith"}, {"family": "Doe", "given": "Jo"}],
        "container-title": ["Journal of Things"], "volume": "4", "issue": "2",
        "page": "10-20", "issued": {"date-parts": [[2020, 5]]},
        "updated-by": [{"type": "retraction", "DOI": "10.1/r"}],
    })  # fmt: skip
    assert w.title == "A Study of Things" and w.doi == "10.1000/abc" and w.year == 2020
    assert w.authors == ["Ann Smith", "Jo Doe"] and w.first_page == "10" and w.last_page == "20"
    assert w.is_retracted
    e = entry(("Smith", "Doe"), title="A Study of Things", journal="J. Things", volume="5")
    c = {k: v for k, v in compare(e, w, doi_mismatch=False, source="Crossref")}
    assert c == {"BIBLIO_MISMATCH": "volume 5 vs Crossref 4"}


def test_preprint_detection():
    from texclaim.sources.metadata import is_preprint_entry, is_preprint_work

    assert is_preprint_entry(entry(journal="arXiv preprint arXiv:1810.04805"))
    e = entry()
    e.arxiv_id = "1810.04805"
    assert is_preprint_entry(e)
    assert not is_preprint_entry(entry(journal="Nature"))
    assert is_preprint_work(work(venue="arXiv (Cornell University)"))
    assert not is_preprint_work(work(venue="NAACL"))
