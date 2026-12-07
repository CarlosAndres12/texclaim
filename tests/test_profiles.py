"""Document profiles (PLAN_V4 §6.1-6.2): decided once, gated, and invisible to academic projects."""

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from fixtures.make_pdfs import paper_pdf
from test_formats import BIB, MD
from texclaim import internal, profiles
from texclaim.check import CheckOptions, run_check
from texclaim.cli import app
from texclaim.config import Settings
from texclaim.db.state_store import open_db
from texclaim.parser.claim_extractor import split_sentences
from texclaim.reporting.markdown import labels
from texclaim.verifier.fake import FakeVerifier

needs_pandoc = pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc not installed")
FIXTURES = Path(__file__).parent / "fixtures"

# sha256 of the sorted unit keys of each academic fixture, computed with texclaim before
# document profiles existed (commit 5475107). Equal keys mean an academic project re-runs with
# zero model calls after the upgrade.
PINNED = {
    "latex": ("01c5d1f09d5ac620", 17),
    "markdown": ("f5ed154e5755eeb7", 5),
    "docx": ("f5ed154e5755eeb7", 5),
}


def _check(folder, cache, verifier=None, **settings):
    v = verifier or FakeVerifier()
    res = run_check(
        folder,
        Settings(offline=True, model="fake/a", **settings),
        v,
        CheckOptions(cache_dir=cache, concurrency=2),
    )
    return res, v


def _digest(folder):
    conn = open_db(folder)
    keys = sorted(r[0] for r in conn.execute("SELECT unit_key FROM verification_results"))
    conn.close()
    return hashlib.sha256("\n".join(keys).encode()).hexdigest()[:16], len(keys)


def _academic_folders(tmp_path):
    latex = tmp_path / "latex"
    shutil.copytree(FIXTURES / "sample_paper", latex)
    md = tmp_path / "markdown"
    md.mkdir()
    (md / "paper.md").write_text(MD)
    (md / "refs.bib").write_text(BIB)
    out = {"latex": latex, "markdown": md}
    if shutil.which("pandoc"):
        docx = tmp_path / "docx"
        docx.mkdir()
        (docx / "refs.bib").write_text(BIB)
        body = MD.replace("bibliography: refs.bib\n", "")
        subprocess.run(
            ["pandoc", "-f", "markdown", "-o", str(docx / "paper.docx")],
            input=body.encode(),
            check=True,
        )
        out["docx"] = docx
    return out


def test_academic_unit_keys_are_unchanged(tmp_path):
    for name, folder in _academic_folders(tmp_path).items():
        _check(folder, tmp_path / "gc")
        assert _digest(folder) == PINNED[name], name
        assert profiles.stored(folder)["profile"] == "academic"


def test_academic_projects_rerun_with_zero_calls(tmp_path):
    folders = _academic_folders(tmp_path)
    latex = folders["latex"]
    (latex / "papers").mkdir()
    for key, title in (
        ("vaswani2017", "Attention Is All You Need"),
        ("he2016", "Deep Residual Learning for Image Recognition"),
    ):
        (latex / "papers" / f"{key}.pdf").write_bytes(
            paper_pdf(title, "A B", ["Careful measurements of widgets under many conditions. " * 8])
        )
    for name, folder in folders.items():
        first, v1 = _check(folder, tmp_path / "gc")
        # a project checked before profiles existed has no profile.json: it stays academic
        profiles.path(folder).unlink()
        second, v2 = _check(folder, tmp_path / "gc")
        assert v2.calls == 0 and second.queue == [], name
        assert profiles.stored(folder)["reason"] == "checked before document profiles existed"
        if name == "latex":
            assert v1.calls > 0


def test_markdown_without_bibliography_checked_before_stays_academic(tmp_path):
    (tmp_path / "notes-paper.md").write_text(
        "# Results\n\nOur method reaches 91.2 percent accuracy on the test set.\n\n"
        "# Conclusions\n\nOur method improves accuracy by more than five points overall.\n"
    )
    _, v1 = _check(tmp_path, tmp_path / "gc", profile="academic")
    profiles.path(tmp_path).unlink()
    _, v2 = _check(tmp_path, tmp_path / "gc")
    assert v1.calls > 0 and v2.calls == 0
    assert profiles.stored(tmp_path)["profile"] == "academic"


def test_resolve_decides_once_and_explicit_setting_wins(tmp_path):
    class Fmt:
        kind, has_bibliography, meta = "txt", False, {}

    assert profiles.resolve(tmp_path, None, Fmt()) == "report"
    Fmt.kind, Fmt.meta = "html", {"article": True}
    assert profiles.resolve(tmp_path, "auto", Fmt()) == "report"  # decided once: kept
    assert profiles.resolve(tmp_path, "compliance", Fmt()) == "compliance"
    assert profiles.stored(tmp_path)["how"] == "set"
    assert profiles.resolve(tmp_path, None, Fmt()) == "compliance"  # remembered
    other = tmp_path / "o"
    other.mkdir()
    assert profiles.resolve(other, None, Fmt(), write=False) == "news"
    assert profiles.stored(other) is None  # readers (outline, stale marker) never decide
    Fmt.kind, Fmt.has_bibliography = "docx", True
    assert profiles.auto_profile(Fmt())[0] == "academic"
    Fmt.kind = "latex"
    assert profiles.auto_profile(Fmt())[0] == "academic"


@pytest.mark.parametrize(
    "text,profile,want",
    [
        ("The council spent 4.1 million euros on the expansion.", "report", "number"),
        ("Stations will open by June 2027 in both districts.", "report", "date"),
        ('"We have shown that people will leave the car at home," said Reyes.', "news", "quote"),
        ("“Customer record” means any personal data about a customer.", "compliance", "definition"),
        ("3.1 Customer records must be deleted within 60 days.", "compliance", "obligation"),
        ("The board should approve the plan.", "report", "opinion"),
        ("The board should approve the plan.", "compliance", "obligation"),
        ("We believe this policy strikes the right balance.", "compliance", "opinion"),
        ("Requests are reviewed by the data team before deletion.", "compliance", "procedure"),
        ("Daniel Reyes chairs the Transport Committee of the council.", "news", "entity"),
        ("Los datos se conservarán durante el plazo que fije la normativa.", "compliance", "fact"),
        ("El responsable deberá suprimir los datos en un mes.", "compliance", "obligation"),
        ("Anything at all.", "academic", None),
    ],
)
def test_classify(text, profile, want):
    assert profiles.classify(text, profile) == want


def test_checked_types_defaults_and_setting():
    assert "opinion" not in profiles.checked_types("report", None)
    assert profiles.checked_types("news", ["quote", "number"]) == {"quote", "number"}


def test_spanish_admin_abbreviations_only_outside_academic():
    s = "Según el art. 5 de la Ley 3/2020 y la pág. 4 del BOE, el Sr. García firmó. Luego se fue."
    plain = [s[a:b] for a, b in split_sentences(s)]
    extra = [
        s[a:b]
        for a, b in split_sentences(s, abbreviations=profiles.extra_abbreviations("compliance"))
    ]
    assert len(extra) == 2 and extra[0].endswith("firmó.")
    assert len(plain) > 2  # the academic splitter is unchanged
    assert profiles.extra_abbreviations("academic") == ()


def test_screen_key_has_profile_only_outside_academic():
    t = "Spending fell five percent over the year."
    assert internal.screen_key(t) == internal.screen_key(t, "academic")
    assert internal.screen_key(t, "report") != internal.screen_key(t)
    assert internal.screen_key(t, "report") != internal.screen_key(t, "news")
    msgs = internal.screen_messages([t], "report")
    assert "academic" not in msgs[0]["content"].lower()
    assert internal.heuristic_worthy("The policy applies to every system.", "compliance")


def test_labels_per_profile():
    assert labels("en", "compliance")["verdicts"]["SUPPORTED"] == "Compliant"
    assert labels("en", "compliance")["verdicts"]["NOT_FOUND"] == "Gap (no evidence)"
    assert labels("es", "contract")["verdicts"]["CONTRADICTED"] == "Errónea"
    assert labels("en", "news")["verdicts"] == labels("en")["verdicts"]
    assert labels("en", "academic") is labels("en")
    assert profiles.verdict_words("compliance")["NOT_APPLICABLE"] == "N/A"
    assert profiles.label_set("news") == "general"


TXT = """POLICY

Summary

All customer records are deleted within thirty days after closure.
We believe this policy strikes the right balance for our customers.

1. Retention

1.1 Customer records must be deleted within sixty days after account closure.
"""


def test_compliance_txt_run_report_and_prompts(tmp_path):
    (tmp_path / "policy.txt").write_text(TXT)
    res, v = _check(tmp_path, tmp_path / "gc", profile="compliance")
    from texclaim.reporting.write import write_reports

    write_reports(
        tmp_path, Settings(offline=True, profile="compliance"), res, cache_dir=tmp_path / "gc"
    )
    rep = json.loads((tmp_path / "texclaim_report.json").read_text())
    assert rep["profile"] == "compliance"
    types = {u["claim_text"][:20]: u.get("claim_type") for u in rep["units"]}
    assert types["1.1 Customer records"] == "obligation"
    assert not any(t.startswith("We believe") for t in types)  # opinions are off by default
    md = (tmp_path / "texclaim_report.md").read_text()
    assert "Document profile: compliance" in md
    word = labels("en", "compliance")["verdicts"]["UNCHECKABLE"]
    assert f"· {word} ·" in md
    # the same project re-runs with zero calls; opinions on → one more check, answered OPINION
    _, v2 = _check(tmp_path, tmp_path / "gc", profile="compliance")
    assert v2.calls == 0
    _, v3 = _check(
        tmp_path,
        tmp_path / "gc",
        profile="compliance",
        claim_types=[*profiles.DEFAULT_TYPES["compliance"], "opinion"],
    )
    assert v3.calls == 1


def test_document_prompt_uses_doc_output():
    from texclaim.models import DocOutput, VerifierOutput
    from texclaim.verifier import prompts

    u = type(
        "U",
        (),
        {
            "profile": "compliance",
            "claim_type": "obligation",
            "claim_kind": None,
            "origin": "internal",
        },
    )()
    assert prompts.is_document(u) and prompts.output_model(u) is DocOutput
    assert "oblig" in prompts.type_rule(u).lower()
    a = type(
        "U", (), {"profile": "academic", "claim_type": None, "claim_kind": None, "origin": "cited"}
    )()
    assert not prompts.is_document(a) and prompts.output_model(a) is VerifierOutput
    assert "NOT_APPLICABLE" in json.dumps(DocOutput.model_json_schema())
    assert "NOT_APPLICABLE" not in json.dumps(VerifierOutput.model_json_schema())


def test_profile_cli(tmp_path):
    r = CliRunner().invoke(app, ["profile", str(tmp_path)])
    assert r.exit_code == 0 and "not decided" in r.output
    r = CliRunner().invoke(app, ["profile", str(tmp_path), "contract"])
    assert r.exit_code == 0 and "contract (set by you)" in r.output
    assert CliRunner().invoke(app, ["profile", str(tmp_path), "poem"]).exit_code != 0
