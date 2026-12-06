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
