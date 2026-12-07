"""Phase 27: a folder of documents (corpus index, readers, privacy, precedence, matching,
`@corpus` checks, reports, the evidence matrix, CLI, API, MCP)."""

import io
import json
import os
import time
import zipfile
from pathlib import Path

import pytest
from typer.testing import CliRunner

from fixtures.make_pdfs import make_pdf, make_scanned_pdf
from texclaim.config import ConfigError, Settings, load_settings
from texclaim.corpus import index as ix
from texclaim.corpus import meta as dm
from texclaim.corpus import privacy, readers
from texclaim.corpus.report import document_view, matrix_csv, matrix_rows, matrix_xlsx
from texclaim.corpus.retrieve import select
from texclaim.corpus.service import open_library, set_document


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("TEXCLAIM_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("TEXCLAIM_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("TEXCLAIM_NO_DOTENV", "1")
    for k in ("TEXCLAIM_MODEL", "TEXCLAIM_ALLOWED_PROVIDERS"):
        monkeypatch.delenv(k, raising=False)


def pptx_bytes(slides: list[str], notes: dict[int, str] | None = None) -> bytes:
    a = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for i, text in enumerate(slides, start=1):
            z.writestr(f"ppt/slides/slide{i}.xml", f"<p:sld {a} xmlns:p=\"p\"><a:p><a:r><a:t>"
                       f"{text}</a:t></a:r></a:p></p:sld>")  # fmt: skip
        for i, text in (notes or {}).items():
            z.writestr(f"ppt/notesSlides/notesSlide{i}.xml",
                       f"<p:notes {a} xmlns:p=\"p\"><a:p><a:r><a:t>{text}</a:t></a:r></a:p>"
                       f"<a:p><a:r><a:t>{i}</a:t></a:r></a:p></p:notes>")  # fmt: skip
    return buf.getvalue()


EMAIL = (
    "From: CISO <ciso@example.com>\nTo: board@example.com\n"
    "Date: Mon, 13 May 2024 10:00:00 +0000\nSubject: Incident response plan review\n"
    "MIME-Version: 1.0\nContent-Type: multipart/mixed; boundary=XX\n\n"
    "--XX\nContent-Type: text/plain\n\n"
    "The incident response plan was reviewed on 12 May 2024 and approved by the board.\n\n"
    "On Fri, 10 May 2024, Bob wrote:\n> Please review the incident response plan before Monday.\n"
    "> It has not been reviewed since 2022.\n"
    "--XX\nContent-Type: text/plain; name=minutes.txt\n"
    "Content-Disposition: attachment; filename=minutes.txt\n\n"
    "Minutes: the board approved the revised plan.\n--XX--\n"
)


def evidence_folder(root: Path) -> Path:
    ev = root / "evidence"
    ev.mkdir(parents=True)
    (ev / "backup-test-2024Q1.txt").write_text(
        "Backup restore test, Q1 2024.\n\nThe IT team restored the finance database from "
        "backup on 14 March 2024. The test succeeded.\n", encoding="utf-8")  # fmt: skip
    (ev / "laptops.csv").write_text("asset,encrypted,since\nL-001,yes,2024-03-01\nL-002,no,\n")
    (ev / "irp-review.eml").write_text(EMAIL, encoding="utf-8")
    (ev / "audit-2023-v1.pdf").write_bytes(
        make_pdf(["Internal audit 2023 (draft). Encryption coverage was 61 percent of laptops."])
    )
    (ev / "audit-2023-v2.pdf").write_bytes(
        make_pdf(["Internal audit 2023. Encryption coverage was 87 percent of laptops."])
    )
    (ev / "scan.pdf").write_bytes(make_scanned_pdf(1))
    (ev / "kickoff.pptx").write_bytes(pptx_bytes(
        ["Security roadmap 2024", "Phishing training for all staff by June"],
        {2: "Training completion was 92 percent in the pilot."}))  # fmt: skip
    (ev / "meeting.vtt").write_text(
        "WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n<v Ana>We rotate the root keys every 90 "
        "days.\n\n00:01:05.000 --> 00:01:09.000\n<v Luis>The last rotation was in April.\n"
    )
    (ev / ".hidden.txt").write_text("never indexed")
    return ev


# ---- readers ---------------------------------------------------------------------------------
def test_email_quoted_reply_split_and_attachment(tmp_path):
    p = tmp_path / "m.eml"
    p.write_text(EMAIL)
    reads = readers.read_file(p, "m.eml")
    refs = {r.path: r for r in reads}
    assert "m.eml" in refs and "m.eml!minutes.txt" in refs
    mail = refs["m.eml"]
    body = "\n".join(pg.text for pg in mail.doc.pages)
    assert "reviewed on 12 May 2024" in body
    assert "Please review" not in body  # the quoted reply is kept aside, not in the own text
    assert mail.quoted and "Please review" in mail.quoted[0][1]
    assert "board approved" in refs["m.eml!minutes.txt"].doc.pages[0].text


def test_mbox_zip_pptx_vtt_srt_and_transcript(tmp_path):
    box = (
        b"From a@x Mon May 13 10:00:00 2024\nFrom: a@x\nSubject: one\n\nFirst message.\n\n"
        b"From b@x Mon May 13 11:00:00 2024\nFrom: b@x\nSubject: two\n\nSecond message.\n"
    )
    (tmp_path / "box.mbox").write_bytes(box)
    assert len(readers.read_file(tmp_path / "box.mbox", "box.mbox")) == 2
    zb = io.BytesIO()
    with zipfile.ZipFile(zb, "w") as z:
        z.writestr("inner/note.txt", "Zipped note about retention of 7 years.")
        z.writestr("__MACOSX/._junk", "x")
    (tmp_path / "a.zip").write_bytes(zb.getvalue())
    got = readers.read_file(tmp_path / "a.zip", "a.zip")
    assert [r.path for r in got if r.status == "ok"] == ["a.zip!inner/note.txt"]
    (tmp_path / "s.pptx").write_bytes(pptx_bytes(["Title", "Body"], {2: "A note"}))
    pp = readers.read_file(tmp_path / "s.pptx", "s.pptx")[0]
    assert [pg.label for pg in pp.doc.pages] == ["slide 1", "slide 2"]
    assert "Notes: A note" in pp.doc.pages[1].text
    (tmp_path / "m.vtt").write_text("WEBVTT\n\n00:01:05.000 --> 00:01:09.000\n<v Ana>Hello.\n")
    v = readers.read_file(tmp_path / "m.vtt", "m.vtt")[0]
    assert "[00:01:05] Ana: Hello." in v.doc.pages[0].text
    (tmp_path / "m.srt").write_text("1\n00:00:02,000 --> 00:00:03,000\nLuis: Hola.\n")
    s = readers.read_file(tmp_path / "m.srt", "m.srt")[0]
    assert "[00:00:02]" in s.doc.pages[0].text
    talk = "\n".join(f"[00:0{i}:00] {'Ana' if i % 2 else 'Luis'}: line {i}" for i in range(1, 8))
    (tmp_path / "call.txt").write_text(talk)
    t = readers.read_file(tmp_path / "call.txt", "call.txt")[0]
    assert t.fmt == "transcript"


def test_scanned_pdf_is_reported_not_read(tmp_path):
    (tmp_path / "scan.pdf").write_bytes(make_scanned_pdf(1))
    r = readers.read_file(tmp_path / "scan.pdf", "scan.pdf")[0]
    assert r.status == "scanned"


# ---- index -----------------------------------------------------------------------------------
def test_index_incremental_forget_and_status(tmp_path):
    ev = evidence_folder(tmp_path)
    with ix.Corpus(ev) as c:
        st = c.index(workers=1)
        assert st.read == st.files == 8  # the hidden file is skipped
        status = c.status()
        assert status["stores_text"] and status["index"].startswith(str(tmp_path / "cache"))
        bad = {x["path"]: x["status"] for x in c.unreadable()}
        assert bad == {"scan.pdf": "scanned"}
        again = c.index(workers=1)
        assert again.read == 0 and again.unchanged == 8
        os.utime(ev / "laptops.csv", None)  # touched, same content: re-hashed, not re-read
        (ev / "backup-test-2024Q1.txt").write_text("Changed text about backups.")
        (ev / "meeting.vtt").unlink()
        third = c.index(workers=1)
        assert third.read == 1 and third.restamped == 1 and third.removed == 1
        hits = c.search("rotate root keys")
        assert not hits  # the transcript was removed
    assert ix.forget(ev)
    assert not (ix.index_dir(ev) / "corpus.db").exists()


def test_index_lock_refuses_a_second_indexer(tmp_path, monkeypatch):
    from filelock import FileLock

    monkeypatch.setattr(ix, "LOCK_TIMEOUT", 0.2)
    ev = evidence_folder(tmp_path)
    with ix.Corpus(ev) as c:
        lock = FileLock(str(ix.index_dir(ev) / "index.lock"))
        with lock:
            with pytest.raises(ConfigError, match="index"):
                c.index(workers=1)


def test_email_quotes_deduplicated_against_the_folder(tmp_path):
    ev = tmp_path / "mail"
    ev.mkdir()
    (ev / "reply.eml").write_text(
        "From: a@x\nSubject: Re: plan\n\nAgreed, thanks.\n\nOn Mon, Bob wrote:\n"
        "> The plan covers ransomware recovery within 48 hours of detection by the team.\n"
    )
    with ix.Corpus(ev) as c:
        c.index(workers=1)
        assert c.search("ransomware recovery")  # the only copy: kept as a quoted page
    (ev / "original.eml").write_text(
        "From: bob@x\nSubject: plan\n\nThe plan covers ransomware recovery within 48 hours "
        "of detection by the team.\n")  # fmt: skip
    (ev / "reply.eml").write_text((ev / "reply.eml").read_text() + "\n")  # re-read the reply
    with ix.Corpus(ev) as c:
        c.index(workers=1)
        docs = {r["doc_id"]: r["path"] for r in c.documents()}
        paths = {docs[h["doc_id"]] for h in c.search("ransomware recovery")}
        assert paths == {"original.eml"}


def test_scale_1000_files_and_unchanged_reindex(tmp_path):
    ev = tmp_path / "big"
    ev.mkdir()
    for i in range(1000):
        (ev / f"note-{i:04d}.txt").write_text(
            f"Record {i}. Site {i % 37} reported {i * 3} incidents in quarter {i % 4 + 1}.\n" * 5
        )
    with ix.Corpus(ev) as c:
        t0 = time.perf_counter()
        st = c.index(workers=4)
        first = time.perf_counter() - t0
        assert st.read == 1000 and st.errors == 0
        t0 = time.perf_counter()
        again = c.index(workers=4)
        second = time.perf_counter() - t0
        assert again.unchanged == 1000 and again.read == 0
    assert second < max(2.0, first / 5)  # an unchanged folder is near-instant


# ---- metadata and precedence -------------------------------------------------------------------
def test_precedence_inference_and_overrides():
    a = dm.infer("ev/audit-2023-v1.pdf", {}, "")
    b = dm.infer("ev/audit-2023-v2.pdf", {}, "")
    c = dm.infer("ev/contract.pdf", {}, "")
    d = dm.infer("ev/contract-amendment-2024-02-01.pdf", {}, "")
    e = dm.infer("ev/report-2022.pdf", {}, "")
    f = dm.infer("ev/report-2023.pdf", {}, "")
    got = dm.apply_precedence([a, b, c, d, e, f], {})
    assert got["ev/audit-2023-v1.pdf"].superseded_by == "ev/audit-2023-v2.pdf"
    assert got["ev/audit-2023-v2.pdf"].used
    assert got["ev/contract-amendment-2024-02-01.pdf"].amendment
    assert got["ev/contract.pdf"].used  # an amendment does not replace the agreement
    assert got["ev/report-2022.pdf"].used and got["ev/report-2023.pdf"].used  # yearly reports
    a, b = dm.infer("ev/audit-2023-v1.pdf", {}, ""), dm.infer("ev/audit-2023-v2.pdf", {}, "")
    over = dm.apply_precedence([a, b], {"ev/audit-2023-v1.pdf": {"authoritative": True},
                                        "ev/audit-2023-v2.pdf": {"exclude": True}})  # fmt: skip
    assert over["ev/audit-2023-v1.pdf"].used and not over["ev/audit-2023-v2.pdf"].used


# ---- privacy -----------------------------------------------------------------------------------
def _settings(**kw) -> Settings:
    base = {"corpus": {"folders": [{"path": "ev", "privacy": kw.pop("privacy", "public")}]}}
    base.update(kw)
    return Settings.model_validate(base)


def test_privacy_rules():
    assert privacy.is_hosted("cli:claude") and privacy.is_local("llamacpp/q")
    assert privacy.check(_settings(model="demo")) == []
    notes = privacy.check(_settings(model="anthropic/claude-haiku-5-5"))
    assert notes and "hosted" in notes[0]
    with pytest.raises(ConfigError, match="confidential"):
        privacy.check(_settings(model="cli:claude", privacy="confidential"))
    assert privacy.check(_settings(model="ollama/qwen3", privacy="confidential")) == []
    with pytest.raises(ConfigError, match="tool"):
        privacy.check(_settings(model="cli:codex/gpt-6-luna"))
    consent = Settings.model_validate({"model": "cli:codex/gpt-6-luna",
                                       "corpus": {"folders": ["ev"]},
                                       "privacy": {"tool_cli_consent": True}})  # fmt: skip
    assert privacy.check(consent)
    s = privacy.without_fetching(_settings(model="demo", privacy="confidential"))
    assert s.links.web_fetch == "off"


# ---- checks against a folder (demo model) ------------------------------------------------------
def _paper(tmp_path) -> Path:
    paper = tmp_path / "paper"
    paper.mkdir()
    evidence_folder(paper)
    (paper / "policy.md").write_text(
        "# Security policy\n\nBackups are tested every quarter by the IT team.\n\n"
        "Encryption coverage was 87 percent of laptops in the 2023 audit.\n\n"
        "The incident response plan was reviewed on 12 May 2024.\n\n"
        "Our cafeteria serves vegan lunches on Fridays.\n", encoding="utf-8")  # fmt: skip
    return paper


def _run(paper, **cli):
    from texclaim.check import CheckOptions, make_verifier, run_check
    from texclaim.reporting.write import write_reports

    settings = load_settings(paper, cli={"model": "demo", "corpus.folders": ["evidence"],
                                         "profile": "compliance", **cli})  # fmt: skip
    seen = []
    out = run_check(paper, settings, make_verifier(settings),
                    CheckOptions(on_index=lambda f, p: seen.append(p.done)))  # fmt: skip
    md, js, rep = write_reports(paper, settings, out)
    return out, rep, md.read_text(), seen


def test_corpus_check_end_to_end_with_demo(tmp_path):
    paper = _paper(tmp_path)
    out, rep, md, seen = _run(paper)
    assert out.status == "completed" and seen
    corpus = [u for u in rep["units"] if u["bib_key"] == "@corpus"]
    assert len(corpus) >= 3 and all(u["claim_origin"] == "internal" for u in corpus)
    # the superseded draft audit is never shown to the model
    for u in out.units:
        if u.corpus_evidence is not None:
            assert all("audit-2023-v1" not in b.doc["path"] for b in u.corpus_evidence.blocks)
    quoted = [q for u in corpus for q in u["quotes"]]
    assert quoted and all(q["doc"]["file_sha256"] and q["doc"]["indexed_at"] for q in quoted)
    assert all("audit-2023-v1" not in q["doc"]["path"] for q in quoted)
    c = rep["corpus"]
    assert c["coverage"]["unreadable_documents"] == 1
    assert [x["path"] for x in c["unreadable"]] == ["scan.pdf"]
    assert "Documents consulted" in md and "Unreadable documents" in md
    assert "could not be read" in md
    # re-running an unchanged project calls no model
    out2, _rep2, _md2, _ = _run(paper)
    assert out2.queue_result.verified == 0 and out2.reused == len(out2.units)


def test_not_in_corpus_and_fail_on(tmp_path):
    from texclaim.reporting.json_report import fail_matches

    paper = tmp_path / "paper"
    paper.mkdir()
    (paper / "evidence").mkdir()
    (paper / "evidence" / "a.txt").write_text("Backups are restored every quarter.")
    (paper / "memo.md").write_text(
        "# Memo\n\nThe Lisbon warehouse shipped 4,200 orders in March 2024.\n"
    )
    _out, rep, _md, _ = _run(paper, profile="report")
    u = next(u for u in rep["units"] if u["bib_key"] == "@corpus")
    assert u["verdict"] == "NOT_FOUND" and u["reason_code"] == "NOT_IN_CORPUS"
    assert u["model"] is None  # no passage at all: no model call
    f = {**u, "kind": "unit", "id": "F-x", "suppressed": False}
    assert fail_matches({"findings": [f], "units": [], "integrity": []}, ["not_found"]) == []
    assert fail_matches({"findings": [f], "units": [], "integrity": []}, ["not_in_corpus"]) == [
        "F-x"
    ]


def test_document_metadata_changes_rekey_and_flag(tmp_path):
    paper = _paper(tmp_path)
    _out, rep, _md, _ = _run(paper)
    used = {q["doc"]["ref"] for u in rep["units"] for q in u.get("quotes", []) if q.get("doc")}
    target = sorted(used)[0]
    settings = load_settings(paper, cli={"corpus.folders": ["evidence"]})
    with open_library(paper, settings) as lib:
        set_document(paper, lib, target, {"exclude": True})
    from texclaim.reporting.write import rebuild_reports

    rebuilt = rebuild_reports(paper)
    flagged = [
        u for u in rebuilt["units"] if (u.get("evidence_changed") or {}).get("ref") == target
    ]
    assert flagged and flagged[0]["evidence_changed"]["why"] == "excluded"
    out2, rep2, _md2, _ = _run(paper)
    assert out2.queue_result.verified >= 1  # the excluded document changes those passages
    assert all(q["doc"]["ref"] != target for u in rep2["units"] for q in u.get("quotes", [])
               if q.get("doc"))  # fmt: skip


def test_retrieval_is_deterministic_and_respects_budget(tmp_path):
    paper = _paper(tmp_path)
    settings = load_settings(paper, cli={"corpus.folders": ["evidence"]})
    with open_library(paper, settings, index=True) as lib:
        a = select(lib, "Encryption coverage 87 percent of laptops", budget_tokens=6000)
        b = select(lib, "Encryption coverage 87 percent of laptops", budget_tokens=6000)
        assert [p.chunk_id for p in a.picks] == [p.chunk_id for p in b.picks]
        assert a.key_source(lib) == b.key_source(lib)
        assert a.picks[0].ref == "evidence/audit-2023-v2.pdf"
        assert all(p.ref != "evidence/audit-2023-v1.pdf" for p in a.picks)
        assert len({p.ref for p in a.picks}) <= 6
        tiny = select(lib, "Encryption coverage 87 percent of laptops", budget_tokens=10)
        assert len(tiny.picks) <= 1


def test_cited_file_name_matches_a_folder_document(tmp_path):
    paper = tmp_path / "paper"
    paper.mkdir()
    evidence_folder(paper)
    (paper / "memo.md").write_text(
        "# Memo\n\nCoverage was 87 percent [audit](https://intranet.example/audit-2023-v2.pdf).\n"
    )
    _out, rep, _md, _ = _run(paper, profile="report")
    u = next(u for u in rep["units"] if u["bib_key"].startswith("lnk-"))
    assert u["source_provider"] == "folder"
    assert u["source_version"] == "evidence/audit-2023-v2.pdf"


# ---- report helpers ----------------------------------------------------------------------------
def test_document_view_and_evidence_matrix(tmp_path):
    paper = _paper(tmp_path)
    _out, rep, _md, _ = _run(paper)
    ref = rep["corpus"]["documents"][0]["ref"]
    view = document_view(rep, ref)
    total = sum(len(view[k]) for k in ("supports", "partial", "contradicts", "not_found", "other"))
    assert total == rep["corpus"]["documents"][0]["checks"]
    rows = matrix_rows(rep)
    assert rows and all(len(r) == 11 for r in rows)
    assert any(r[5] == ref for r in rows)
    text = matrix_csv(rep).decode("utf-8-sig")
    assert text.splitlines()[0].startswith("Claim,Location,Statement,Verdict")
    z = zipfile.ZipFile(io.BytesIO(matrix_xlsx(rep)))
    sheet = z.read("xl/worksheets/sheet1.xml").decode()
    assert "Evidence matrix" in z.read("xl/workbook.xml").decode() and ref in sheet
    # the workbook reads back with the same reader texclaim uses for spreadsheets
    from texclaim.sources import docs

    got = docs.read_document(_save(tmp_path / "m.xlsx", matrix_xlsx(rep)))
    assert ref in " ".join(p.text for p in got.pages)


def _save(p: Path, data: bytes) -> Path:
    p.write_bytes(data)
    return p


# ---- CLI, API, MCP -----------------------------------------------------------------------------
def test_cli_corpus_and_doc_commands(tmp_path):
    from texclaim.cli import app

    paper = _paper(tmp_path)
    r = CliRunner()
    res = r.invoke(app, ["corpus", "index", str(paper / "evidence"), "--workers", "1"])
    assert res.exit_code == 0, res.output
    assert "stores the text extracted" in res.output
    res = r.invoke(app, ["corpus", "search", str(paper / "evidence"), "root keys", "--json"])
    assert json.loads(res.output)[0]["path"] == "meeting.vtt"
    res = r.invoke(app, ["check", str(paper), "--model", "demo", "--corpus", "evidence",
                         "--profile", "compliance"])  # fmt: skip
    assert res.exit_code in (0, 1), res.output
    res = r.invoke(app, ["doc", "list", str(paper), "--json"])
    docs = json.loads(res.output)
    assert any(d["superseded_by"] == "evidence/audit-2023-v2.pdf" for d in docs)
    res = r.invoke(app, ["doc", "set", "evidence/laptops.csv", str(paper), "--date", "2024-03"])
    assert res.exit_code == 0, res.output
    res = r.invoke(app, ["doc", "set", "evidence/nope.csv", str(paper), "--exclude"])
    assert res.exit_code == 2
    res = r.invoke(app, ["export", str(paper), "--format", "matrix"])
    assert res.exit_code == 0 and (paper / "texclaim_evidence_matrix.xlsx").exists()
    res = r.invoke(app, ["check", str(paper), "--model", "cli:codex", "--corpus", "evidence",
                         "--dry-run"])  # fmt: skip
    assert res.exit_code == 2 and "--allow-tool-cli" in res.output
    res = r.invoke(app, ["corpus", "forget", str(paper / "evidence")])
    assert "deleted" in res.output


def test_mcp_corpus_search(tmp_path):
    from texclaim.graph.mcp_server import GraphTools

    paper = _paper(tmp_path)
    _run(paper)
    hits = GraphTools(paper).corpus_search("phishing training", 5)
    assert hits and hits[0]["document"] == "evidence/kickoff.pptx"
    assert hits[0]["page_label"].startswith("slide")


def test_web_corpus_api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from texclaim.web.app import create_app
    from texclaim.web.projects import ProjectStore

    monkeypatch.setenv("TEXCLAIM_DATA_DIR", str(tmp_path / "data"))
    paper = _paper(tmp_path)
    store = ProjectStore()
    client = TestClient(create_app(store), base_url="http://127.0.0.1")
    made = client.post("/api/projects/local", json={"path": str(paper)})
    assert made.status_code == 200, made.text
    pid = made.json()["id"]
    bad = client.put(f"/api/projects/{pid}/settings", json={"corpus_folders": [{"path": "."}]})
    assert bad.status_code == 400
    ok = client.put(f"/api/projects/{pid}/settings",
                    json={"corpus_folders": [{"path": "evidence"}], "model": "demo",
                          "profile": "compliance"})  # fmt: skip
    assert ok.status_code == 200, ok.text
    job = client.post(f"/api/projects/{pid}/corpus/index").json()
    assert job["kind"] == "index"
    events = client.get(f"/api/projects/{pid}/events").text
    assert '"type": "index"' in events and "event: end" in events
    c = client.get(f"/api/projects/{pid}/corpus").json()
    assert c["stores_text"] and c["coverage"]["unreadable_documents"] == 1
    assert c["privacy_notice"] == []  # the demo model sends nothing anywhere
    r = client.put(
        f"/api/projects/{pid}/corpus/documents",
        json={"document": "evidence/laptops.csv", "changes": {"date": "2024-03"}},
    )
    assert r.status_code == 200 and r.json()["record"] == {"date": "2024-03"}
    client.post(f"/api/projects/{pid}/runs", json={})
    assert "event: end" in client.get(f"/api/projects/{pid}/events").text
    ref = client.get(f"/api/projects/{pid}/report").json()["corpus"]["documents"][0]["ref"]
    view = client.get(f"/api/projects/{pid}/corpus/view", params={"document": ref}).json()
    assert view["document"]["ref"] == ref
    x = client.get(f"/api/projects/{pid}/matrix.xlsx")
    assert x.status_code == 200 and x.content[:2] == b"PK"
    assert client.get(f"/api/projects/{pid}/matrix.csv").status_code == 200
    hits = client.get(f"/api/projects/{pid}/corpus/search", params={"q": "root keys"}).json()
    assert hits[0]["ref"] == "evidence/meeting.vtt"
