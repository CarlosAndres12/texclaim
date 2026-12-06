from pypdf import PdfReader

from fixtures.make_pdfs import make_pdf
from texclaim.reporting.annotate import annotate_pdf, compiled_pdf

PAGE1 = (
    "Introduction. Transformers reach 28.4 BLEU on the WMT translation benchmark [3]. "
    "Residual networks train very deep models without degradation."
)
PAGE2 = "Results. Our model improves accuracy by twelve points over the strongest baseline."


def _f(i, claim, verdict="CONTRADICTED", **kw):
    return {"id": i, "kind": "unit", "claim_text": claim, "verdict": verdict, "file": "main.tex",
            "line": 1, "bib_key": "k", "suppressed": False, **kw}  # fmt: skip


def test_notes_land_on_the_claim_page(tmp_path):
    src = tmp_path / "main.pdf"
    src.write_bytes(make_pdf([PAGE1, PAGE2]))
    before = src.read_bytes()
    rep = {"findings": [
        _f("F-1", "Transformers reach 28.4 BLEU on the WMT translation benchmark",
           what_is_wrong="The source reports 27.3.", suggested_fix="Say 27.3 BLEU."),
        _f("F-2", "Our model improves accuracy by twelve points over the strongest baseline",
           verdict="PARTIALLY_SUPPORTED", line=9,
           review={"status": "accepted", "note": "will rephrase"}),
        _f("F-3", "A sentence that the compiled PDF does not contain anywhere at all", line=20),
        _f("F-4", "Residual networks train very deep models", suppressed=True),
    ], "units": [{"file": "main.tex"}]}  # fmt: skip
    out = tmp_path / "texclaim_annotated.pdf"
    res = annotate_pdf(src, rep, out, "en")
    assert res == {"placed": 2, "unplaced": ["F-3"]}
    assert src.read_bytes() == before  # the source PDF is only read
    r = PdfReader(str(out))
    notes = [[a.get_object() for a in (p.get("/Annots") or [])] for p in r.pages]
    p1 = {a["/T"]: a for a in notes[0]}
    assert "texclaim F-1" in p1 and "27.3" in p1["texclaim F-1"]["/Contents"]
    assert p1["texclaim F-1"]["/Contents"].startswith("texclaim F-1 · Contradicted · Source: k")
    assert [round(float(c), 2) for c in p1["texclaim F-1"]["/C"]] == [0.7, 0.15, 0.12]
    assert "Suggested fix: Say 27.3 BLEU." in p1["texclaim F-1"]["/Contents"]
    assert "F-3" in p1["texclaim"]["/Contents"]  # the unplaced one, listed on page 1
    p2 = notes[1][0]
    assert p2["/T"] == "texclaim F-2" and "will rephrase" in p2["/Contents"]
    assert float(p2["/Rect"][0]) > float(r.pages[1].mediabox.width) - 40  # right margin


def test_compiled_pdf_lookup(tmp_path):
    assert compiled_pdf(tmp_path, {"units": []}) is None
    (tmp_path / "paper.pdf").write_bytes(b"%PDF")
    assert compiled_pdf(tmp_path, {"units": []}).name == "paper.pdf"
    (tmp_path / "main.pdf").write_bytes(b"%PDF")
    assert compiled_pdf(tmp_path, {"units": []}) is None  # two candidates: ambiguous
    assert compiled_pdf(tmp_path, {"units": [{"file": "main.tex"}]}).name == "main.pdf"
