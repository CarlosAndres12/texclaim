"""Phase 28: quotations (detection, alignment against transcripts) and attributions."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from typer.testing import CliRunner

from texclaim.formats.citations import attribution
from texclaim.quotes import align as al
from texclaim.quotes import detect, resolve
from texclaim.quotes import transcripts as tr

ROOT = Path(__file__).resolve().parents[1]
NEWS = ROOT / "examples" / "news_en"

PRESS = """[00:00:05] MODERATOR: Good morning and welcome to the press conference on the scheme.
[00:00:40] REYES: We will not raise fares next year, and the scheme stays free for students.
[00:01:10] FERRER: Hemos reducido el tráfico en el centro un veinte por ciento desde que abrimos.
[00:02:09] BECKER: Cycling in Riverside is finally safe enough for children, and parents agree.
[00:02:44] Speaker 3: The waiting list for annual passes is down to 200 people this week.
[00:03:01] REYES: Critics call it a vanity project, but the numbers say otherwise.
"""


def _transcript(text=PRESS, ref="sources/press.txt", people=("Daniel Reyes", "Lucía Ferrer")):
    t = tr.build(ref, Path(ref).name, [(0, None, text)], None, {})
    tr.map_speakers([t], list(people), {})
    return t


# ---- detection ---------------------------------------------------------------------------------
def test_detects_english_and_spanish_marks_with_speakers():
    qs = detect.find('"We will not raise fares next year," Reyes said on Friday.')
    assert [(q.text, q.speaker) for q in qs] == [("We will not raise fares next year,", "Reyes")]
    qs = detect.find("«Hemos reducido el tráfico en el centro», dijo Lucía Ferrer.")
    assert qs[0].speaker == "Lucía Ferrer" and qs[0].text.startswith("Hemos reducido")
    qs = detect.find("Daniel Reyes said: “The scheme has paid for itself in fewer accidents.”")
    assert qs[0].speaker == "Daniel Reyes"
    qs = detect.find("According to Ana Ruiz, ‘the waiting list is down to 200 people’ this week.")
    assert qs and qs[0].speaker == "Ana Ruiz"


def test_short_quotes_and_apostrophes():
    assert detect.find("He called it 'great' and left.") == []  # under three words
    assert detect.find("Riverside's scheme isn't Reyes' project.") == []  # apostrophes


def test_partial_quote_is_marked_partial():
    qs = detect.find('The plan is "a vanity project", Reyes said in the interview.')
    assert qs and qs[0].partial and qs[0].speaker == "Reyes"


# ---- transcripts --------------------------------------------------------------------------------
def test_transcript_turns_and_mapping():
    t = _transcript()
    assert [x.label for x in t.turns][:3] == ["MODERATOR", "REYES", "FERRER"]
    assert t.turns[1].timestamp == "00:00:40"
    assert t.labels["REYES"] == "Daniel Reyes" and t.labels["FERRER"] == "Lucía Ferrer"
    assert "Speaker 3" not in t.labels  # a numbered label is never guessed
    mine = {"sources/press.txt": {"Speaker 3": "Ana Ruiz"}}
    tr.map_speakers([t], [], mine)
    assert t.labels["Speaker 3"] == "Ana Ruiz"


def test_report_lines_are_not_a_transcript():
    text = "Table 1: fares\nTable 2: trips\nSummary of the year\nNote: provisional\nEnd"
    assert not tr.is_transcript_text([(0, None, text)])
    assert tr.is_transcript_text([(0, None, PRESS)])


# ---- alignment ----------------------------------------------------------------------------------
def test_verbatim_with_brackets_and_ellipsis():
    t = _transcript()
    a = al.align("We will not raise fares … free for students", "Reyes", "en", [t])
    assert a.status == "verbatim" and a.hit.tw.turn.timestamp == "00:00:40"
    a = al.align("[The scheme] stays free for students", "Daniel Reyes", "en", [t])
    assert a.status == "verbatim"


def test_wrong_speaker_is_decided_in_code():
    a = al.align("Cycling in Riverside is finally safe enough for children", "Reyes", "en",
                 [_transcript()])  # fmt: skip
    assert a.status == "wrong_speaker" and a.hit.label == "BECKER"


def test_near_match_gives_a_word_diff():
    t = _transcript()
    a = al.align("We will raise fares next year", "Reyes", "en", [t])
    assert a.status == "near"
    d = al.diff_text(al.diff(al.words("We will raise fares next year"), a.hit.tw, a.hit.a,
                             a.hit.b))  # fmt: skip
    assert "[-not-]" in d


def test_out_of_context_partial_quote():
    a = al.align("a vanity project", "Reyes", "en", [_transcript()])
    assert a.status == "context" and "Critics call it" in (a.context or "")


def test_unmapped_label_and_translation_and_missing():
    t = _transcript()
    a = al.align("The waiting list for annual passes is down to 200 people", "Ana Ruiz", "en", [t])
    assert a.status == "unmapped"
    a = al.align("We have cut traffic in the centre by twenty per cent", "Lucía Ferrer", "en", [t])
    assert a.status == "translated"
    a = al.align("The trams will be free from next month onwards", "Reyes", "en", [t])
    assert a.status == "not_in_transcript"
    a = al.align("The trams will be free from next month onwards", "Priya Shah", "en", [t])
    assert a.status == "none"


# ---- attributions -------------------------------------------------------------------------------
def test_loose_attribution_patterns():
    assert attribution("Accidents fell by 34%, according to the council's annual report.") == (
        "the council's annual report"
    )
    assert "informe anual" in attribution("Los accidentes bajaron, según el informe anual del INE.")
    assert attribution("The council says the scheme cost 2 million.") == "The council"
    assert attribution("Accidents fell by 34% last year.") == ""


def _cands():
    return [
        resolve.Candidate("key:lnk-aaa", "link", "Bike Share Annual Report 2026",
                          "riverside city council bike share annual report 2026", "2026-11"),
        resolve.Candidate("doc:sources/budget-2025.pdf", "document", "budget-2025.pdf",
                          "riverside city council budget 2025", "2025-03"),
        resolve.Candidate("speaker:Daniel Reyes", "speaker", "Daniel Reyes", "daniel reyes",
                          roles={"councillor"}),
    ]  # fmt: skip


def test_resolution_rules():
    c = _cands()
    r = resolve.resolve("the council's annual report", c)
    assert r.status == "resolved" and r.target == "key:lnk-aaa"
    r = resolve.resolve("Reyes", c)
    assert r.status == "resolved" and r.target == "speaker:Daniel Reyes"
    assert resolve.resolve("the Riverside Cyclists' Alliance", c).status == "unresolved"
    r = resolve.resolve("the council", c, cited=["lnk-aaa"])
    assert r.status == "cited_here"


def test_ties_and_the_map():
    c = _cands() + [
        resolve.Candidate("doc:sources/report-b.pdf", "document", "report-b.pdf",
                          "riverside city council bike share annual report 2026", "2026-11")
    ]  # fmt: skip
    r = resolve.resolve("the council's annual report", c)
    assert r.status == "tie" and len(r.candidates) >= 2
    m = {resolve.norm_phrase("The council's annual report"): {"target": "doc:sources/report-b.pdf"}}
    r = resolve.resolve("the council's annual report", c, mapping=m)
    assert r.status == "yours" and r.target == "doc:sources/report-b.pdf"
    m = {resolve.norm_phrase("the council's annual report"): {"target": "none"}}
    assert resolve.resolve("the council's annual report", c, mapping=m).status == "none_by_you"


# ---- HTML links directly inside a paragraph become citations -----
def test_html_paragraph_links_are_citations():
    from texclaim.formats.html import html_to_markdown

    out = html_to_markdown(
        "<html><body><article><h1>Title</h1><p>Accidents fell by 34% according to "
        '<a href="https://example.org/report">the annual report</a>.</p></article></body></html>',
        links=True,
    )
    assert "[the annual report](https://example.org/report)" in out.markdown


# ---- the news example, offline with the demo model -----
def test_news_example_quotes_are_caught_offline(tmp_path):
    from texclaim.cli import app

    paper = tmp_path / "news"
    shutil.copytree(NEWS, paper)
    runner = CliRunner()
    res = runner.invoke(app, ["check", str(paper), "--corpus", "sources", "--model", "demo",
                              "--offline", "--no-fetch-links"])  # fmt: skip
    assert res.exit_code in (0, 1), res.output
    rep = json.loads((paper / "texclaim_report.json").read_text())
    quotes = [q for u in rep["units"] for q in (u.get("quote_check") or [])]
    by = {q["status"] for q in quotes}
    assert {"verbatim", "wrong_speaker", "near", "context", "translated", "unmapped"} <= by
    wrong = [u for u in rep["units"] if u.get("reason_code") == "WRONG_SPEAKER"]
    assert wrong and wrong[0]["verdict"] == "CONTRADICTED" and wrong[0]["model"] is None
    assert wrong[0]["quote_check"][0]["timestamp"] == "00:02:09"
    assert any(f.get("reason_code") == "WRONG_SPEAKER" for f in rep["findings"])
    items = rep["attributions"]["items"]
    assert any(a["phrase"] == "Mayor Ferrer" and a["status"] == "resolved" for a in items)
    assert any(a["status"] == "unresolved" for a in items)
    md = (paper / "texclaim_report.md").read_text()
    assert "00:02:09" in md

    # the map and the speaker names, through the CLI
    res = runner.invoke(app, ["attribution", "speaker", "press-conference-2026-11-28.txt",
                              "Speaker 3", "Ana Ruiz", "--paper", str(paper)])  # fmt: skip
    assert res.exit_code == 0, res.output
    res = runner.invoke(app, ["attribution", "map", "Mayor Ferrer", "none", "--paper", str(paper)])
    assert res.exit_code == 0, res.output
    vj = json.loads((paper / ".texclaim" / "verdicts.json").read_text())
    assert vj["attributions"][resolve.norm_phrase("Mayor Ferrer")]["target"] == "none"
    runner.invoke(app, ["check", str(paper), "--corpus", "sources", "--model", "demo",
                        "--offline", "--no-fetch-links"])  # fmt: skip
    res = runner.invoke(app, ["attribution", "list", str(paper), "--json"])
    v = json.loads(res.output)
    ruiz = [q for q in v["quotes"] if "waiting list" in q["quote"]]
    assert ruiz and ruiz[0]["status"] == "verbatim"
    assert any(a["phrase"] == "Mayor Ferrer" and a["status"] == "none_by_you" for a in v["items"])
