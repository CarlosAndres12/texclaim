"""The fix plan: problems file + agent prompt (texclaim fix-plan, POST .../fixplan)."""

import json

from typer.testing import CliRunner

from texclaim.cli import app
from texclaim.config import Settings
from texclaim.reporting import fixplan


def _unit(i, line, bib, verdict, *, fix=None, review=None, suppressed=False, scope="full_text"):
    return {
        "id": i, "kind": "unit", "file": "main.tex", "line": line, "line_end": line,
        "section": "Intro", "bib_key": bib, "cite_command": f"\\cite{{{bib}}}",
        "claim_latex": f"Sentence on line {line} \\cite{{{bib}}}.", "claim_key": f"K-{line}",
        "verdict": verdict, "effective_verdict": verdict, "verdict_source": "model",
        "reason_code": "OTHER", "what_is_wrong": "it overstates", "what_source_says": "less",
        "quotes": [{"text": "the source text", "page": 3}], "suggested_fix": fix,
        "evidence_scope": scope, "needs_review": False, "review": review,
        "suppressed": suppressed,
    }  # fmt: skip


def _report():
    units = [
        _unit("F-1", 10, "smith", "CONTRADICTED", fix="A fixed sentence \\cite{smith}."),
        _unit("F-2", 10, "jones", "PARTIALLY_SUPPORTED"),  # same sentence: one problem
        _unit("F-3", 20, "lee", "NOT_FOUND", scope="abstract"),
        _unit("F-4", 30, "kim", "CONTRADICTED", review={"status": "dismissed", "note": "ok"}),
        _unit("F-5", 40, "park", "NOT_FOUND", suppressed=True),
    ]
    return {
        "run": {"run_id": "r1", "report_language": "es", "models": ["cli:claude"]},
        "findings": units,
        "claims": [{"key": "K-10", "label": "L10", "role": None, "origin": "cited"}],
        "sources": [
            {
                "bib_key": "smith",
                "title": "Smith",
                "status": "FULL_TEXT",
                "link": "file:///cache/a%20b.pdf",
            }
        ],  # fmt: skip
        "integrity": [
            {
                "id": "I-1",
                "code": "METADATA_MISMATCH",
                "severity": "warning",
                "bib_key": "lee",
                "file": "refs.bib",
                "line": 5,
                "detail": "first author",
                "suppressed": False,
            },
            {
                "id": "I-2",
                "code": "PREPRINT_EVIDENCE",
                "severity": "info",
                "bib_key": "x",
                "file": "main.tex",
                "line": 1,
                "detail": "preprint",
                "suppressed": False,
            },
        ],  # fmt: skip
        "bib_corrections": [
            {
                "bib_key": "lee",
                "bib_file": "refs.bib",
                "line": 5,
                "fields": {"author": ["Lee, A", "Li, A"]},
            }
        ],  # fmt: skip
    }


def test_problems_group_by_sentence_and_skip_closed(tmp_path):
    probs = fixplan.build_problems(_report(), tmp_path)
    assert [p["id"] for p in probs] == ["P01", "P02", "P03"]
    first = probs[0]
    assert first["severity"] == "high" and first["line"] == 10 and first["label"] == "L10"
    assert {i["finding"] for i in first["issues"]} == {"F-1", "F-2"}
    assert first["issues"][0]["source"]["file"] == "/cache/a b.pdf"
    q = first["question"]
    assert q["type"] == "decision" and q["recommended"] == "A"
    assert q["options"][0]["text"] == "A fixed sentence \\cite{smith}."
    # only the abstract was read: the first step is to get the full text
    assert probs[1]["question"]["recommended"] == "E"
    bib = probs[2]
    assert bib["kind"] == "bibliography" and bib["question"]["type"] == "confirm"
    assert "'Lee, A' → 'Li, A'" in bib["question"]["ask"]
    found = {i["finding"] for p in probs for i in p["issues"]}
    assert not found & {"F-4", "F-5", "I-2"}  # dismissed, suppressed, info


def test_plan_has_questions_blind_test_and_cli(tmp_path):
    plan_path, problems_path, doc = fixplan.write(_report(), tmp_path)
    plan = plan_path.read_text()
    assert doc["counts"] == {"problems": 3, "decisions": 2, "confirmations": 1, "high": 1,
                             "medium": 1, "low": 1}  # fmt: skip
    for needle in ("Ask before every change", "blind agent", "texclaim check . --dry-run "
                   "--model cli:claude", "texclaim show . --finding", "**Spanish**",
                   "No answer = unchanged", fixplan.FIX_LOG, "| P01 | high |"):  # fmt: skip
        assert needle in plan, needle
    assert json.loads(problems_path.read_text())["problems"][0]["id"] == "P01"
    assert doc["drafted_by"] is None and "Work order" not in plan


class _Asker:
    def __init__(self, text):
        self.text, self.seen = text, None

    async def ask(self, messages, max_tokens=2000):
        self.seen = messages
        return self.text, 0.12


def test_model_drafts_questions_and_missing_ids_are_listed(tmp_path):
    _, _, doc = fixplan.write(_report(), tmp_path)
    asker = _Asker("```markdown\n## Work order and questions\n\n### Round 1\nP01 … P02\n```")
    text, cost, missing = fixplan.run_sync(fixplan.draft_questions(asker, doc))
    assert text.startswith(fixplan.DRAFT_HEADING) and cost == 0.12 and missing == ["P03"]
    assert "Spanish" in asker.seen[0]["content"] and '"P01"' in asker.seen[1]["content"]
    doc["draft"] = {"model": "m", "missing": missing}
    plan = fixplan.render_plan(doc, drafted=text)
    assert "Drafted by m" in plan and "Not covered above" in plan and "P03" in plan
    assert "Use the questions drafted in *Work order and questions*" in plan


def test_write_with_a_model_and_fallback(tmp_path, monkeypatch):
    drafted = "## Work order and questions\nP01 P02 P03\n"
    monkeypatch.setattr(fixplan, "run_draft", lambda m, s, d, e=None: (drafted, 0.0, [], None))
    plan_path, _, doc = fixplan.write(_report(), tmp_path, model="x/y", settings=Settings())
    assert doc["drafted_by"] == "x/y" and "Work order and questions" in plan_path.read_text()
    monkeypatch.setattr(
        fixplan, "run_draft", lambda m, s, d, e=None: (None, 0.0, [], "not installed")
    )
    _, _, doc = fixplan.write(_report(), tmp_path, model="x/y", settings=Settings())
    assert doc["drafted_by"] is None and doc["draft"]["error"] == "not installed"


def test_resolve_fix_model():
    assert fixplan.resolve_fix_model(Settings()) == fixplan.DEFAULT_FIX_MODEL == "cli:claude/opus"
    assert fixplan.resolve_fix_model(Settings(fix_model="cli:codex")) == "cli:codex"
    assert fixplan.resolve_fix_model(Settings(fix_model="cli:codex"), "a/b") == "a/b"
    assert fixplan.resolve_fix_model(Settings(fix_model="none")) is None


def test_fix_effort():
    import pytest

    assert fixplan.resolve_fix_effort(Settings()) == "high"
    assert fixplan.resolve_fix_effort(Settings(fix_effort="max")) == "max"
    assert fixplan.resolve_fix_effort(Settings(fix_effort="low"), "xhigh") == "xhigh"
    with pytest.raises(ValueError):
        fixplan.resolve_fix_effort(Settings(), "huge")

    class V:
        effort, timeout, extra = None, 120, {}

    v = V()
    fixplan._set_effort(v, "max")
    assert v.effort == "max" and v.timeout == fixplan.FIX_TIMEOUT
    assert v.extra["reasoning_effort"] == "high"  # API models: low|medium|high


def test_cli_fix_plan(tmp_path):
    (tmp_path / "texclaim_report.json").write_text(json.dumps(_report()))
    r = CliRunner().invoke(app, ["fix-plan", str(tmp_path), "--no-model"])
    assert r.exit_code == 0, r.output
    assert "open problems" in r.output  # reviews come from .texclaim/review.json here
    assert (tmp_path / fixplan.PLAN_MD).exists() and (tmp_path / fixplan.PROBLEMS_JSON).exists()
    r = CliRunner().invoke(app, ["fix-plan", str(tmp_path / "missing")])
    assert r.exit_code == 2
    r = CliRunner().invoke(app, ["fix-plan", str(tmp_path), "--effort", "huge"])
    assert r.exit_code == 2 and "effort must be one of" in r.output


def test_history_keeps_every_plan_and_tracks_progress(tmp_path):
    rep = _report()
    # a plan written before the history existed is archived on the next write
    plan, doc = fixplan.build(rep, tmp_path)
    (tmp_path / fixplan.PLAN_MD).write_text(plan)
    (tmp_path / fixplan.PROBLEMS_JSON).write_text(json.dumps(doc))
    fixplan.write(rep, tmp_path)
    fixplan.write(rep, tmp_path)  # same second: a distinct id
    plans = fixplan.history(tmp_path, rep)
    assert len(plans) == 3 and len({p["id"] for p in plans}) == 3
    assert sum(p["current"] for p in plans) == 1 and plans[0]["current"]
    assert plans[0]["progress"] == {"total": 3, "open": 3, "resolved": 0,
                                    "open_ids": ["P01", "P02", "P03"]}  # fmt: skip
    # F-1 and F-2 (P01) reviewed as fixed: resolved now
    for f in rep["findings"]:
        if f.get("id") in ("F-1", "F-2"):
            f["review"] = {"status": "fixed"}
    pr = fixplan.history(tmp_path, rep)[1]["progress"]
    assert pr["resolved"] == 1 and pr["open_ids"] == ["P02", "P03"]
    old = plans[-1]["id"]
    text, d = fixplan.load(tmp_path, old)
    assert "blind agent" in text and d["counts"]["problems"] == 3
    assert fixplan.load(tmp_path, "../x") is None and fixplan.load(tmp_path, "nope") is None
    assert fixplan.delete(tmp_path, old) and len(fixplan.history(tmp_path)) == 2
    # the CLI lists and prints them
    (tmp_path / "texclaim_report.json").write_text(json.dumps(rep))
    r = CliRunner().invoke(app, ["fix-plan", str(tmp_path), "--history"])
    assert r.exit_code == 0 and "*current" in r.output and "resolved now" in r.output
    r = CliRunner().invoke(app, ["fix-plan", str(tmp_path), "--show", plans[0]["id"]])
    assert r.exit_code == 0 and "blind agent" in r.output
    assert CliRunner().invoke(app, ["fix-plan", str(tmp_path), "--show", "nope"]).exit_code == 2
