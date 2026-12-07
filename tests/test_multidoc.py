"""Multi-document projects (PLAN_V4 phase 30): every document a manuscript, the others its
folder; keys, cross-document links and cascades, contradictions, reports, CLI and API."""

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from test_web import _wait, client  # noqa: F401 - the fixture
from texclaim import documents
from texclaim.check import CheckOptions, run_check
from texclaim.cli import app
from texclaim.config import ConfigError, Settings
from texclaim.db.state_store import open_db
from texclaim.models import ClaimRec
from texclaim.reporting.json_report import fail_matches
from texclaim.verdicts.keys import assign_keys, base_key
from texclaim.verifier.demo import DemoVerifier

EXAMPLE = Path(__file__).parents[1] / "examples" / "multi_en"
needs_pandoc = pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc not installed")


class Demo(DemoVerifier):
    def __init__(self):
        super().__init__(delay=0)
        self.calls = 0

    async def verify(self, request):
        self.calls += 1
        return await super().verify(request)


def _claim(text: str, doc: str = "") -> ClaimRec:
    return ClaimRec("h", doc or "main.tex", 1, 1, 0, 1, "", "sentence", text, text, text,
                    document=doc)  # fmt: skip


def test_single_document_keys_are_unchanged():
    cs = [_claim("Costs fell 14% in 2025."), _claim("Costs fell 14% in 2025.")]
    assign_keys(cs)
    b = base_key("Costs fell 14% in 2025.")
    assert [c.claim_key for c in cs] == [b, f"{b}#2"]


def test_multi_document_keys_are_unique_and_tag_only_later_copies():
    t = "Costs fell 14% in 2025."
    cs = [_claim(t, "a.md"), _claim("Only in a.", "a.md"), _claim(t, "b.md"), _claim(t, "b.md")]
    assign_keys(cs)
    b, tb = base_key(t), documents.tag("b.md")
    assert [c.claim_key for c in cs] == [b, base_key("Only in a."), f"{b}@{tb}", f"{b}@{tb}#2"]
    assert len({c.claim_key for c in cs}) == 4
    assert [c.ordinal for c in cs] == [1, 1, 1, 2]


def _project(tmp_path) -> Path:
    p = tmp_path / "multi"
    shutil.copytree(EXAMPLE, p)
    return p


def test_discover_and_choice(tmp_path):
    p = _project(tmp_path)
    (p / "README.md").write_text("# Read me\n\nNot a document.\n")
    (p / "evidence").mkdir()
    (p / "evidence" / "note.md").write_text("# Note\n\nEvidence, not a document.\n")
    s = Settings(corpus={"folders": ["evidence"]})
    assert documents.discover(p, s) == ["about-us.md", "annual-report-2025.md",
                                        "news-2026-01.md", "tariffs-2026.md"]  # fmt: skip
    assert documents.resolve(p, s) is None  # one manuscript until chosen
    s2 = Settings(documents="all", corpus={"folders": ["evidence"]})
    assert len(documents.resolve(p, s2)) == 4
    assert documents.resolve(p, Settings(documents=["news-*.md", "about-us.md"])) == [
        "news-2026-01.md", "about-us.md"]  # fmt: skip
    assert documents.resolve(p, Settings(documents=["about-us.md"])) is None  # one document
    with pytest.raises(ConfigError):
        documents.resolve(p, Settings(documents=["missing.md"]))
    assert documents.resolve(p, Settings(documents="all", main="about-us.md")) is None


def _check(p, verifier=None, **kw):
    v = verifier or Demo()
    out = run_check(p, Settings(offline=True, model="demo", documents="all", **kw), v,
                    CheckOptions(concurrency=2))  # fmt: skip
    return out, v


def _report(p):
    from texclaim.reporting.write import rebuild_reports

    rebuild_reports(p, Settings(offline=True, model="demo"))
    return json.loads((p / "texclaim_report.json").read_text())


@needs_pandoc
def test_example_end_to_end_with_the_demo_model(tmp_path):
    p = _project(tmp_path)
    out, v = _check(p)
    assert out.prepared.fmt.kind == "multi" and v.calls > 0
    assert any(n.startswith("documents: 4 documents") for n in out.notices)
    rep = _report(p)
    docs = [d["document"] for d in rep["documents"]["documents"]]
    assert docs == ["about-us.md", "annual-report-2025.md", "news-2026-01.md", "tariffs-2026.md"]
    assert all(c["document"] in docs for c in rep["claims"])
    assert len({c["key"] for c in rep["claims"]}) == len(rep["claims"])

    # the planted contradictions, found in code, and no other
    contra = [f for f in rep["findings"] if f["kind"] == "contradiction"]
    pairs = {(f["file"], f["line"], f["other"]["file"], f["other"]["line"]) for f in contra}
    assert ("about-us.md", 8, "news-2026-01.md", 5) in pairs  # 1.2 vs 1.5 million customers
    assert ("annual-report-2025.md", 6, "news-2026-01.md", 7) in pairs  # leakage 21% vs 18%
    assert ("annual-report-2025.md", 11, "tariffs-2026.md", 3) in pairs  # costs 14% vs 40%
    assert len(contra) == 3
    assert rep["documents"]["contradictions"] == 3
    assert fail_matches(rep, ["contradiction"]) and not any(
        h.startswith("D-") for h in fail_matches(rep, ["contradicted"]))  # fmt: skip

    # the tariffs page rests on the annual report's (wrong) summary: a cross-document link
    by_text = {c["text"]: c for c in rep["claims"]}
    tariff = next(c for t, c in by_text.items() if t.startswith("Because operating costs"))
    summary = by_text["Operating costs fell 40% in 2025."]
    link = next(x for x in rep["links"]
                if x["dependent"] == tariff["key"] and x["premise"] == summary["key"])  # fmt: skip
    assert link["cross_document"] and link["kind"] == "restates"
    assert link["status"] == "suggested"  # the demo model cannot check links

    # each statement's own check reads only its own document
    conn = open_db(p)
    pages = {r["page_index"]: r["page_label"] for r in conn.execute(
        "SELECT page_index, page_label FROM source_pages WHERE text_sha256=(SELECT text_sha256"
        " FROM references_catalog WHERE bib_key='@self')")}  # fmt: skip
    conn.close()
    for u in out.units:
        if u.bib_key == "@self" and u.self_pages:
            assert all(pages[i].startswith(u.document + " › ") for i in u.self_pages), u.document

    md = (p / "texclaim_report.md").read_text()
    assert "## Documents" in md and "## Contradictions across documents" in md
    assert "**tariffs-2026.md**" in md or "**annual-report-2025.md**" in md

    # unchanged documents: nothing is checked again
    _out2, v2 = _check(p)
    assert v2.calls == 0


@needs_pandoc
def test_a_false_premise_page_cascades_to_the_page_resting_on_it(tmp_path):
    from texclaim.deps import service as ds
    from texclaim.verdicts import service as vs

    p = _project(tmp_path)
    _check(p)
    rep = _report(p)
    by_text = {c["text"]: c for c in rep["claims"]}
    tariff = next(c for t, c in by_text.items() if t.startswith("Because operating costs"))
    summary = by_text["Operating costs fell 40% in 2025."]
    vs.set_verdict(p, summary["key"], "false", note="the Finances section says 14%")
    ds.edit(p, "confirm", tariff["key"], summary["key"])
    rep = json.loads((p / "texclaim_report.json").read_text())
    t2 = next(c for c in rep["claims"] if c["key"] == tariff["key"])
    assert t2["effective_verdict"] == "NOT_FOUND" and t2["verdict_source"] == "cascade"
    assert summary["key"] in t2["root"]
    assert "annual-report-2025.md" in " ".join(t2["chain_text"])  # the chain crosses documents


@needs_pandoc
def test_only_one_document_found_stays_a_single_manuscript(tmp_path):
    p = tmp_path / "one"
    p.mkdir()
    (p / "page.md").write_text("# Page\n\nThe Trust employs 820 staff in 2025.\n")
    out, _v = _check(p)
    assert out.prepared.fmt.kind == "markdown"
    rep = _report(p)
    assert "documents" not in rep and all("document" not in c for c in rep["claims"])


@needs_pandoc
def test_cli_all_dry_run_and_documents_command(tmp_path):
    p = _project(tmp_path)
    r = CliRunner().invoke(app, ["check", str(p), "--all", "--dry-run", "--offline",
                                 "--model", "demo"])  # fmt: skip
    assert r.exit_code == 0, r.output
    assert "documents: 4 documents checked as manuscripts" in r.output
    assert documents.load_choice(p) == ["all"]
    r = CliRunner().invoke(app, ["documents", str(p)])
    assert "4 documents" in r.output and "tariffs-2026.md" in r.output
    r = CliRunner().invoke(app, ["documents", str(p), "--clear"])
    assert "one manuscript" in r.output and documents.load_choice(p) is None
    r = CliRunner().invoke(app, ["check", str(p), "--all", "--main", "about-us.md"])
    assert r.exit_code == 2


@needs_pandoc
def test_web_opens_a_folder_of_pages_as_a_multi_document_project(client, tmp_path):  # noqa: F811
    p = _project(tmp_path)
    r = client.post("/api/projects/local", json={"path": str(p)})
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert r.json()["settings"]["documents"] == ["all"]
    info = client.get(f"/api/projects/{pid}/documents").json()
    assert info["multi"] and len(info["documents"]) == 4
    outline = client.get(f"/api/projects/{pid}/outline").json()
    assert outline["kind"] == "multi" and len(outline["documents"]) == 4
    doc = client.get(f"/api/projects/{pid}/document").json()
    assert {f["path"] for f in doc["files"]} == set(info["documents"])
    client.put(f"/api/projects/{pid}/settings", json={"model": "demo", "offline": True})
    client.post(f"/api/projects/{pid}/runs", json={})
    assert _wait(client, pid, timeout=60)["state"] == "done"
    info = client.get(f"/api/projects/{pid}/documents").json()
    assert info["contradictions"] == 3 and len(info["rows"]) == 4
    r = client.put(f"/api/projects/{pid}/settings", json={"documents": None})
    assert r.status_code == 200 and documents.load_choice(p) is None
    r = client.put(f"/api/projects/{pid}/settings", json={"documents": ["nope.md"]})
    assert r.status_code == 400
