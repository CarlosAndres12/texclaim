"""Web app: new formats, URL projects and document profiles (PLAN_V4 phase 26a)."""

from pathlib import Path

from fixtures.make_pdfs import make_pdf
from test_doc_formats import ARTICLE, MEMO
from test_web import _wait, client  # noqa: F401 - the fixture

EXAMPLES = Path(__file__).parents[1] / "examples"


def _run(client, pid, **settings):  # noqa: F811
    client.put(f"/api/projects/{pid}/settings", json={"model": "demo", "offline": True, **settings})
    client.post(f"/api/projects/{pid}/runs", json={})
    assert _wait(client, pid)["state"] == "done"


def test_html_article_is_news(client):  # noqa: F811
    r = client.post("/api/projects", files={"files": ("story.html", ARTICLE, "text/html")})
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert client.get(f"/api/projects/{pid}/profile").json()["profile"] is None  # not decided yet
    _run(client, pid)
    info = client.get(f"/api/projects/{pid}/profile").json()
    assert info["profile"] == "news" and info["how"] == "auto" and info["label_set"] == "general"
    assert client.get(f"/api/projects/{pid}").json()["profile"] == "news"
    doc = client.get(f"/api/projects/{pid}/document").json()
    f = doc["files"][0]
    assert doc["kind"] == "html" and f["unit"] == "paragraph"
    assert f["lines"][0] == "Bridge reopens after repairs" and f["meta"]["byline"] == "Ana Ruiz"
    rep = client.get(f"/api/projects/{pid}/report").json()
    assert rep["profile"] == "news" and all("claim_type" in u for u in rep["units"])


def test_txt_memo_with_chosen_profile(client):  # noqa: F811
    r = client.post("/api/projects", files={"files": ("budget.txt", MEMO, "text/plain")})
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert r.json()["name"] == "budget"
    _run(client, pid, profile="compliance", claim_types=["number", "obligation"])
    info = client.get(f"/api/projects/{pid}/profile").json()
    assert info["profile"] == "compliance" and info["how"] == "set"
    assert info["label_set"] == "compliance" and info["claim_types"] == ["number", "obligation"]
    doc = client.get(f"/api/projects/{pid}/document").json()["files"][0]
    assert doc["unit"] == "line" and doc["lines"][0] == "BUDGET MEMO"
    md = client.get(f"/api/projects/{pid}/report.md").text
    assert "Document profile: compliance" in md


def test_lone_pdf_upload_is_the_manuscript(client):  # noqa: F811
    pdf = make_pdf(
        [
            "1. Summary\n\nAll records are deleted within thirty days of closure.",
            "2. Retention\n\nRecords must be deleted within sixty days of closure.",
        ]
    )
    r = client.post("/api/projects", files={"files": ("policy.pdf", pdf, "application/pdf")})
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert r.json()["settings"]["main"] == "policy.pdf"
    doc = client.get(f"/api/projects/{pid}/document").json()["files"][0]
    assert doc["unit"] == "page" and len(doc["lines"]) == 2


def test_url_project_refuses_local_addresses(client):  # noqa: F811
    for url in (
        "http://127.0.0.1:8765/api/config",
        "http://localhost/",
        "file:///etc/passwd",
        "http://intranet/",
    ):
        r = client.post("/api/projects/url", json={"url": url})
        assert r.status_code == 400
    assert client.get("/api/projects").json() == []


def test_url_project_keeps_an_archived_copy(client, monkeypatch):  # noqa: F811
    from texclaim.formats import fetch as F

    page = F.Fetched(
        "https://news.example.org/2026/bridge",
        "https://news.example.org/2026/bridge",
        200,
        "text/html",
        ARTICLE.encode(),
        "2026-12-01T10:00:00+00:00",
        [],
    )
    monkeypatch.setattr(F, "fetch", lambda url: page)
    r = client.post("/api/projects/url", json={"url": page.url})
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert r.json()["files"] == ["bridge.html"] and r.json()["name"] == "bridge"
    doc = client.get(f"/api/projects/{pid}/document").json()["files"][0]
    assert doc["meta"]["url"] == page.url and doc["meta"]["fetched_at"]


def test_examples_open_as_projects(client):  # noqa: F811
    for ex in ("policy_en", "news_en", "contract_en"):
        r = client.post("/api/projects/local", json={"path": str(EXAMPLES / ex)})
        assert r.status_code == 200, r.text


def test_attributions_and_speakers_api(client, tmp_path):  # noqa: F811
    """Phase 28: the news example's quotes and attributions; your map and speaker names."""
    import shutil

    paper = tmp_path / "news"
    shutil.copytree(EXAMPLES / "news_en", paper)
    pid = client.post("/api/projects/local", json={"path": str(paper)}).json()["id"]
    _run(client, pid, corpus_folders=[{"path": "sources"}], web_fetch="off")
    info = client.get(f"/api/projects/{pid}/attributions").json()
    wrong = [q for q in info["quotes"] if q["status"] == "wrong_speaker"]
    assert wrong and wrong[0]["timestamp"] == "00:02:09" and wrong[0]["verdict"] == "CONTRADICTED"
    assert any(s["label"] == "Speaker 3" and s["person"] is None for s in info["speakers"])
    bad = client.put(f"/api/projects/{pid}/attributions/map", json={"phrase": "x", "target": "?"})
    assert bad.status_code == 400
    r = client.put(f"/api/projects/{pid}/attributions/map",
                   json={"phrase": "Mayor Ferrer", "target": "none"})  # fmt: skip
    assert r.status_code == 200 and r.json()["record"]["target"] == "none"
    r = client.put(f"/api/projects/{pid}/attributions/speakers",
                   json={"transcript": "press-conference-2026-11-28.txt", "label": "Speaker 3",
                         "name": "Ana Ruiz"})  # fmt: skip
    assert r.status_code == 200, r.text
    info = client.get(f"/api/projects/{pid}/attributions").json()
    assert list(info["map"].values())[0]["target"] == "none"
    assert any(s["label"] == "Speaker 3" and s["person"] == "Ana Ruiz" for s in info["speakers"])


def test_check_everything_against_a_document(client):  # noqa: F811
    """Phase 26b: the contract example, a reference document, document checks, Word comments."""
    import shutil

    import pytest

    if not shutil.which("pandoc"):
        pytest.skip("pandoc not installed")
    files = [("files", (f.name, f.read_bytes()))
             for f in sorted((EXAMPLES / "contract_en").glob("*.*")) if f.is_file()]  # fmt: skip
    pid = client.post("/api/projects", files=files).json()["id"]
    bad = client.put(f"/api/projects/{pid}/settings", json={"against": "../../etc/passwd"})
    assert bad.status_code == 400
    _run(client, pid, against="contract.pdf")
    assert client.get(f"/api/projects/{pid}/settings").json()["against"] == "contract.pdf"
    rep = client.get(f"/api/projects/{pid}/report").json()
    assert rep["reference_document"]["name"] == "contract.pdf" and rep["compiled_pdf"] is None
    doc = [i for i in rep["integrity"] if i["group"] == "document"]
    assert any(i["code"] == "CLAUSE_NOT_FOUND" and "11.2" in i["detail"] for i in doc)
    r = client.get(f"/api/projects/{pid}/comments.docx")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert 'filename="memo_texclaim_comments.docx"' in r.headers["content-disposition"]
