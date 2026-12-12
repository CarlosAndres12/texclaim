import io
import json
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from texclaim.graph.mcp_server import GraphTools, handle
from texclaim.web.app import create_app
from texclaim.web.projects import ProjectError, ProjectStore, safe_relpath

TEX = r"""\documentclass{article}
\begin{document}
\begin{abstract}
We show that our model improves accuracy by 12 points over the baseline.
\end{abstract}
\section{Introduction}
Transformers reach 28.4 BLEU on translation \cite{vaswani}. Residual networks are deep \cite{he}.
\section{Results}
Our model reaches 85\% accuracy while the baseline reaches 80\% on the test set.
\section{Conclusions}
Our model improves accuracy by 12 points, which is a large gain overall.
\end{document}
"""
BIB = """@article{vaswani, title={Attention is all you need}, author={Vaswani, Ashish}, year={2017}}
@article{he, title={Deep residual learning}, author={He, Kaiming}, year={2016}}
"""


@pytest.fixture
def client(tmp_path):
    store = ProjectStore(tmp_path / "data")
    with TestClient(create_app(store), base_url="http://127.0.0.1") as c:
        yield c


def _zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("paper/main.tex", TEX)
        z.writestr("paper/refs.bib", BIB)
        z.writestr("paper/../evil.tex", "x")
        z.writestr("__MACOSX/._main.tex", "x")
    return buf.getvalue()


def _wait(client, pid, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        r = client.get(f"/api/projects/{pid}/runs/current").json()
        if r["state"] != "running":
            return r
        time.sleep(0.1)
    raise AssertionError("run did not finish")


def test_health(client):
    h = client.get("/api/health").json()
    assert "keys" in h and "demo" in h["suggested_models"]
    assert all(isinstance(v, bool) for v in h["keys"].values())


def test_project_effective_model(client, tmp_path, monkeypatch):
    """The header badge shows the model a run would use: project setting > env > paper config."""
    paper = tmp_path / "paper"
    paper.mkdir()
    (paper / "main.tex").write_text(TEX)
    (paper / "refs.bib").write_text(BIB)
    pid = client.post("/api/projects/local", json={"path": str(paper)}).json()["id"]
    assert client.get(f"/api/projects/{pid}").json()["effective_model"] is None

    (paper / ".texclaim").mkdir()
    (paper / ".texclaim" / "config.toml").write_text('model = "paper/model"\n')
    assert client.get(f"/api/projects/{pid}").json()["effective_model"] == "paper/model"

    monkeypatch.setenv("TEXCLAIM_MODEL", "global/model")
    assert client.get("/api/health").json()["default_model"] == "global/model"
    assert client.get(f"/api/projects/{pid}").json()["effective_model"] == "global/model"

    client.put(f"/api/projects/{pid}/settings", json={"model": "demo"})
    assert client.get(f"/api/projects/{pid}").json()["effective_model"] == "demo"
    client.put(f"/api/projects/{pid}/settings", json={"model": None})
    assert client.get(f"/api/projects/{pid}").json()["effective_model"] == "global/model"


def test_full_flow(client):
    r = client.post("/api/projects", files={"files": ("paper.zip", _zip(), "application/zip")})
    assert r.status_code == 200, r.text
    p = r.json()
    assert sorted(p["files"]) == ["main.tex", "refs.bib"]
    assert p["name"] == "main"
    pid = p["id"]

    out = client.get(f"/api/projects/{pid}/outline").json()
    assert out["kind"] == "latex" and out["cited_claims"] == 2
    assert [s["title"] for s in out["sections"]] == [
        "Abstract", "Introduction", "Results", "Conclusions"
    ]  # fmt: skip

    s = client.put(
        f"/api/projects/{pid}/settings",
        json={"model": "demo", "offline": True, "claim_scope": "two", "bogus": 1},
    ).json()
    assert s["model"] == "demo" and s["claim_scope"] == "two"
    bad = client.put(f"/api/projects/{pid}/settings", json={"claim_scope": "huge"})
    assert bad.status_code == 400

    assert client.post(f"/api/projects/{pid}/runs", json={}).status_code == 200
    final = _wait(client, pid)
    assert final["state"] == "done", final
    types = [e["type"] for e in final["log"]]
    assert "plan" in types and "done" in types and "unit" in types

    # SSE replays the finished job's log, then ends
    body = client.get(f"/api/projects/{pid}/events").text
    assert '"type": "done"' in body and "event: end" in body

    rep = client.get(f"/api/projects/{pid}/report").json()
    assert rep["units"]
    assert {u["bib_key"] for u in rep["units"]} >= {"vaswani", "he"}
    proj = client.get(f"/api/projects/{pid}").json()
    assert proj["summary"]["units"] == len(rep["units"])
    assert proj["has_graph"]

    for fmt in ("md", "json", "html", "docx"):
        d = client.get(f"/api/projects/{pid}/report.{fmt}")
        assert d.status_code == 200, (fmt, d.text[:200])
        assert "attachment" in d.headers["content-disposition"]

    g = client.get(f"/api/projects/{pid}/graph").json()
    kinds = {n["kind"] for n in g["nodes"]}
    assert {"document", "section", "claim", "work"} <= kinds

    doc = client.get(f"/api/projects/{pid}/document").json()
    assert doc["files"][0]["path"] == "main.tex"

    src = client.get(f"/api/projects/{pid}/sources").json()
    assert {s["bib_key"] for s in src} == {"vaswani", "he"}
    assert all(s["file_kind"] == "none" for s in src)  # offline, no PDFs
    assert client.get(f"/api/projects/{pid}/sources/he/file").status_code == 404
    fake = client.post(
        f"/api/projects/{pid}/sources/he/pdf",
        files={"file": ("x.pdf", b"%PDF-1.4 fake", "application/pdf")},
    )
    assert fake.status_code == 400  # unreadable PDFs are rejected at upload
    from fixtures.make_pdfs import make_pdf

    pdf = make_pdf(["Deep residual learning for image recognition. " * 12])
    up = client.post(
        f"/api/projects/{pid}/sources/he/pdf", files={"file": ("x.pdf", pdf, "application/pdf")}
    )
    assert up.json()["saved"] == "papers/he.pdf"
    notpdf = client.post(
        f"/api/projects/{pid}/sources/he/pdf", files={"file": ("x.pdf", b"hello", "text/plain")}
    )
    assert notpdf.status_code == 400
    z = client.get(f"/api/projects/{pid}/sources.zip")
    assert z.status_code == 200 and z.content[:2] == b"PK"

    raw = client.get(f"/api/projects/{pid}/files/raw", params={"path": "papers/he.pdf"})
    assert raw.status_code == 200 and raw.headers["content-type"] == "application/pdf"
    assert client.get(
        f"/api/projects/{pid}/files/raw", params={"path": "../project.json"}
    ).status_code == 400  # fmt: skip

    assert client.delete(f"/api/projects/{pid}").json() == {"ok": True}
    assert client.get(f"/api/projects/{pid}").status_code == 404


def test_markdown_project_and_failure(client):
    md = "# Intro\n\nTransformers are good [@a].\n"
    r = client.post(
        "/api/projects",
        data={"name": "MD"},
        files=[("files", ("paper.md", md, "text/markdown")),
               ("files", ("refs.bib", "@article{a, title={A}, year={2017}}", "text/plain"))],
    )  # fmt: skip
    pid = r.json()["id"]
    assert client.get(f"/api/projects/{pid}/outline").json()["kind"] == "markdown"
    # No model configured: the run fails cleanly with a message
    client.post(f"/api/projects/{pid}/runs", json={})
    final = _wait(client, pid)
    assert final["state"] == "failed" and "model" in final["error"].lower()


def test_rejects_bad_uploads(client):
    r = client.post("/api/projects", files={"files": ("x.exe", b"MZ", "application/octet-stream")})
    assert r.status_code == 400
    assert client.post("/api/projects").status_code == 400
    assert client.get("/api/projects/zzzzzzzzzzzz").status_code == 404


def test_safe_relpath():
    assert safe_relpath("a/b.tex").as_posix() == "a/b.tex"
    for bad in ("../x", "a/../../x", ".texclaim/state.db", ""):
        with pytest.raises(ProjectError):
            safe_relpath(bad)


def test_spa_fallback(client):
    r = client.get("/projects/abc")
    assert r.status_code == 200 and "<" in r.text
    assert client.get("/api/nothing").status_code == 404


def test_mcp_tools(client, tmp_path):
    r = client.post("/api/projects", files={"files": ("paper.zip", _zip(), "application/zip")})
    pid = r.json()["id"]
    client.put(f"/api/projects/{pid}/settings", json={"model": "demo", "offline": True})
    client.post(f"/api/projects/{pid}/runs", json={})
    _wait(client, pid)
    folder = client.app.state.store.get(pid).path
    tools = GraphTools(folder)
    init = handle(tools, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init["result"]["serverInfo"]["name"] == "texclaim"
    names = [t["name"] for t in handle(tools, {"id": 2, "method": "tools/list"})["result"]["tools"]]
    assert names == ["graph_search", "graph_neighbors", "claim_detail", "claim_dependencies",
                     "claim_status", "findings", "corpus_search"]  # fmt: skip
    res = handle(
        tools,
        {
            "id": 3,
            "method": "tools/call",
            "params": {"name": "graph_search", "arguments": {"query": "accuracy"}},
        },
    )
    hits = json.loads(res["result"]["content"][0]["text"])
    assert hits and any(h["kind"] == "claim" for h in hits)
    claim = next(h for h in hits if h["kind"] == "claim")
    nb = handle(
        tools,
        {
            "id": 4,
            "method": "tools/call",
            "params": {"name": "graph_neighbors", "arguments": {"id": claim["id"]}},
        },
    )
    assert json.loads(nb["result"]["content"][0]["text"])["edges"]
    det = handle(
        tools,
        {
            "id": 5,
            "method": "tools/call",
            "params": {"name": "claim_detail", "arguments": {"id": claim["id"]}},
        },
    )
    assert "results" in json.loads(det["result"]["content"][0]["text"])
    err = handle(
        tools,
        {
            "id": 6,
            "method": "tools/call",
            "params": {"name": "graph_neighbors", "arguments": {"id": "nope"}},
        },
    )
    assert err["result"]["isError"]
    assert handle(tools, {"method": "notifications/initialized"}) is None


def test_upload_without_manuscript_is_rejected(client):
    r = client.post("/api/projects", files={"files": ("notes.txt", b"hello", "text/plain")})
    assert r.status_code == 400 and "No manuscript" in r.json()["detail"]
    assert client.get("/api/projects").json() == []


def test_word_project_survives_second_run(client):
    from pathlib import Path

    docx = Path(__file__).parents[1] / "examples" / "word" / "paper.docx"
    pid = client.post(
        "/api/projects",
        files={"files": ("paper.docx", docx.read_bytes(), "application/octet-stream")},
    ).json()["id"]
    client.put(f"/api/projects/{pid}/settings", json={"model": "demo", "offline": True})
    for _ in range(2):
        client.post(f"/api/projects/{pid}/runs", json={})
        assert _wait(client, pid)["state"] == "done"
    out = client.get(f"/api/projects/{pid}/outline").json()
    assert out["main"] == "paper.docx"
    assert {s["title"] for s in out["sections"]} >= {"Introduction", "Results", "Conclusions"}


def test_corrupt_docx_rejected(client):
    r = client.post(
        "/api/projects", files={"files": ("broken.docx", b"PK\x03\x04garbage", "application/zip")}
    )
    assert r.status_code == 400 and "damaged" in r.json()["detail"]


def test_config_api_never_returns_secrets(client, tmp_path, monkeypatch):
    env = tmp_path / "test.env"
    env.write_text("# my comment\nOPENAI_API_KEY=old\n")
    monkeypatch.setenv("TEXCLAIM_ENV_FILE", str(env))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    r = client.put(
        "/api/config",
        json={"values": {"OPENAI_API_KEY": "sk-secret-123", "TEXCLAIM_MODEL": "cli:claude"}},
    )
    assert r.status_code == 200
    assert "sk-secret-123" not in r.text
    assert r.json()["secrets"]["OPENAI_API_KEY"]["set"] is True
    assert r.json()["settings"]["TEXCLAIM_MODEL"]["value"] == "cli:claude"
    text = env.read_text()
    assert "# my comment" in text and "OPENAI_API_KEY=sk-secret-123" in text
    assert oct(env.stat().st_mode)[-3:] == "600"
    assert client.get("/api/health").json()["default_model"] == "cli:claude"
    r = client.put("/api/config", json={"values": {"OPENAI_API_KEY": None}})
    assert r.json()["secrets"]["OPENAI_API_KEY"]["set"] is False
    assert client.put("/api/config", json={"values": {"EVIL": "x"}}).status_code == 400
    bad = client.put("/api/config", json={"values": {"TEXCLAIM_CLAIM_SCOPE": "huge"}})
    assert bad.status_code == 400
    import os

    os.environ.pop("TEXCLAIM_MODEL", None)


def test_config_test_demo_and_advanced_settings(client):
    r = client.post("/api/config/test", json={"target": "model", "model": "demo"})
    assert r.json()["ok"] is True
    pid = client.post("/api/projects", files={"files": ("paper.zip", _zip(), "application/zip")})
    pid = pid.json()["id"]
    s = client.put(
        f"/api/projects/{pid}/settings",
        json={"model": "demo", "offline": True, "evidence_strategy": "passages",
              "source_order": ["local", "arxiv"], "concurrency": 2, "pdf_dirs": ["pdfs"]},
    ).json()  # fmt: skip
    assert s["evidence_strategy"] == "passages" and s["source_order"] == ["local", "arxiv"]
    bad = client.put(f"/api/projects/{pid}/settings", json={"evidence_strategy": "magic"})
    assert bad.status_code == 400
    cfg = client.get("/api/config").json()
    assert "local" in cfg["defaults"]["source_order"]


def test_config_local_servers(client, tmp_path, monkeypatch):
    """Every model setting can be done from the GUI: local server URLs, parallel, Azure."""
    from texclaim.verifier import local_server

    monkeypatch.setenv("TEXCLAIM_ENV_FILE", str(tmp_path / "local.env"))
    for k in ("LLAMACPP_API_BASE", "LLAMACPP_PARALLEL", "OLLAMA_API_BASE", "AZURE_API_BASE"):
        monkeypatch.delenv(k, raising=False)
    vals = {"LLAMACPP_API_BASE": "http://gpu-box:9000/v1", "LLAMACPP_PARALLEL": "2",
            "OLLAMA_API_BASE": "http://gpu-box:11434",
            "AZURE_API_BASE": "https://r.openai.azure.com",
            "AZURE_API_VERSION": "2024-10-21"}  # fmt: skip
    cfg = client.put("/api/config", json={"values": vals}).json()
    assert {k: cfg["settings"][k]["value"] for k in vals} == vals
    for bad in ({"LLAMACPP_PARALLEL": "0"}, {"LLAMACPP_PARALLEL": "two"},
                {"OLLAMA_API_BASE": "gpu-box:11434"}):  # fmt: skip
        assert client.put("/api/config", json={"values": bad}).status_code == 400

    async def fake_probe(kind):
        return {"ok": True, "base": "x", "models": [f"{kind}/m"]}

    monkeypatch.setattr(local_server, "probe", fake_probe)
    r = client.post("/api/config/test", json={"target": "llamacpp"}).json()
    assert r["models"] == ["llamacpp/m"]
    client.put("/api/config", json={"values": {k: None for k in vals}})


def test_corrections_download(client):
    r = client.post("/api/projects", files={"files": ("p.zip", _zip(), "application/zip")})
    pid = r.json()["id"]
    assert client.get(f"/api/projects/{pid}/corrections.bib").status_code == 404
    folder = client.app.state.store.get(pid).path
    fix = {
        "bib_key": "he", "bib_file": "refs.bib", "line": 2, "source": "Crossref",
        "fields": {"volume": [None, "8"]}, "bibtex": "@article{he,\n  volume = {8},\n}",
    }  # fmt: skip
    (folder / "texclaim_report.json").write_text(json.dumps({"bib_corrections": [fix]}))
    r = client.get(f"/api/projects/{pid}/corrections.bib")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert "Nothing here was written to your .bib file" in r.text and "@article{he," in r.text


def test_review_survives_rerun_and_dismiss_suppresses(client):
    r = client.post("/api/projects", files={"files": ("p.zip", _zip(), "application/zip")})
    pid = r.json()["id"]
    client.put(f"/api/projects/{pid}/settings", json={"model": "demo", "offline": True})
    client.post(f"/api/projects/{pid}/runs", json={})
    _wait(client, pid)
    rep = client.get(f"/api/projects/{pid}/report").json()
    f = next(f for f in rep["findings"] if f["kind"] == "unit")
    assert f["review"] is None and rep["changes"] is None  # first check: nothing to compare
    bad = client.put(f"/api/projects/{pid}/review/{f['id']}", json={"status": "maybe"})
    assert bad.status_code == 422
    r = client.put(f"/api/projects/{pid}/review/{f['id']}",
                   json={"status": "dismissed", "note": "the source says so on p. 4"})  # fmt: skip
    assert r.json()["review"]["status"] == "dismissed"
    u = next(u for u in client.get(f"/api/projects/{pid}/report").json()["units"]
             if u["id"] == f["id"])  # fmt: skip
    assert u["suppressed"] and u["suppression_reason"] == "the source says so on p. 4"
    client.post(f"/api/projects/{pid}/runs", json={"force": True})
    _wait(client, pid)
    rep = client.get(f"/api/projects/{pid}/report").json()
    u = next(u for u in rep["units"] if u["id"] == f["id"])
    assert u["review"]["status"] == "dismissed" and u["suppressed"]
    assert rep["changes"] is not None and f["id"] not in rep["changes"]["persisting"]
    client.put(f"/api/projects/{pid}/review/{f['id']}", json={"status": "open"})
    u = next(u for u in client.get(f"/api/projects/{pid}/report").json()["units"]
             if u["id"] == f["id"])  # fmt: skip
    assert u["review"] is None and not u["suppressed"]


def test_config_agent_models(client, monkeypatch):
    """Each agent CLI card lists that CLI's models; the listing itself is mocked here."""
    from texclaim.verifier import cli_models

    seen = []

    async def fake(agent, *, refresh=False, timeout=cli_models.TIMEOUT):
        seen.append((agent, refresh))
        if agent not in ("claude", "codex", "pi", "agy"):
            raise ValueError("unknown")
        return {"agent": agent, "installed": True, "source": "cli", "error": None,
                "models": [{"id": "omlx/Inkling-2-Mini-MLX-8bit", "label": ""}]}  # fmt: skip

    monkeypatch.setattr(cli_models, "list_agent_models", fake)
    r = client.get("/api/config/agents/pi/models?refresh=true").json()
    assert r["models"][0]["id"] == "omlx/Inkling-2-Mini-MLX-8bit" and seen == [("pi", True)]
    assert client.get("/api/config/agents/nope/models").status_code == 404


def test_host_allow_list_and_origin_check(tmp_path, monkeypatch):
    from texclaim.web.security import HostPolicy, host_name

    app = create_app(ProjectStore(tmp_path / "d"))
    with TestClient(app, base_url="http://evil.example:8765") as c:
        r = c.get("/api/health")
        assert r.status_code == 403 and "--allow-host" in r.json()["detail"]
    with TestClient(app, base_url="http://192.168.1.20:8765") as c:  # an address, not a name
        assert c.get("/api/health").status_code == 200
    with TestClient(app, base_url="http://localhost:8765") as c:
        ok = c.put("/api/config", json={"values": {}},
                   headers={"Origin": "http://localhost:8765"})  # fmt: skip
        assert ok.status_code == 200
        assert c.put("/api/config", json={"values": {}}).status_code == 200  # curl: no Origin
        for h in ({"Origin": "http://evil.example"}, {"Origin": "null"},
                  {"Sec-Fetch-Site": "cross-site"}):  # fmt: skip
            assert c.put("/api/config", json={"values": {}}, headers=h).status_code == 403
        assert c.get("/api/health", headers={"Origin": "http://evil.example"}).status_code == 200
    assert host_name("[::1]:8765") == "::1" and host_name("Intel2.LAN.:80") == "intel2.lan"
    monkeypatch.setattr("socket.gethostname", lambda: "intel2")
    monkeypatch.setattr("socket.getfqdn", lambda: "intel2")
    assert HostPolicy("0.0.0.0").allowed("intel2.lan:8765")
    assert not HostPolicy("127.0.0.1").allowed("intel2.lan:8765")
    assert not HostPolicy("0.0.0.0").allowed("intel2.evil.example")
    assert HostPolicy("127.0.0.1", ["paper.example.org"]).allowed("paper.example.org")
    monkeypatch.setenv("TEXCLAIM_ALLOW_HOSTS", "a.example,b.example")
    assert HostPolicy(None).allowed("b.example") and HostPolicy("box.lan").allowed("box.lan")


def test_claims_and_verdicts_api(client):
    r = client.post("/api/projects", files={"files": ("p.zip", _zip(), "application/zip")})
    pid = r.json()["id"]
    client.put(f"/api/projects/{pid}/settings", json={"model": "demo", "offline": True})
    assert client.get(f"/api/projects/{pid}/claims").status_code == 404
    client.post(f"/api/projects/{pid}/runs", json={})
    _wait(client, pid)
    claims = client.get(f"/api/projects/{pid}/claims").json()
    assert claims["reanchor"] == [] and all(c["key"].startswith("K-") for c in claims["claims"])
    c = next(c for c in claims["claims"] if c["text"].startswith("Our model reaches 85"))
    bad = client.put(f"/api/projects/{pid}/verdicts", json={"claim": c["key"], "label": "maybe"})
    assert bad.status_code == 422
    amb = client.put(f"/api/projects/{pid}/verdicts", json={"claim": "L7", "label": "true"})
    assert amb.status_code == 409 and len(amb.json()["detail"]["candidates"]) == 2
    r = client.put(f"/api/projects/{pid}/verdicts",
                   json={"claim": c["key"], "label": "false", "note": "it is 83%"})  # fmt: skip
    assert r.status_code == 200 and r.json()["previous"] is None
    rep = client.get(f"/api/projects/{pid}/report").json()
    got = next(x for x in rep["claims"] if x["key"] == c["key"])
    assert got["effective_verdict"] == "CONTRADICTED" and got["human"]["note"] == "it is 83%"
    md = client.get(f"/api/projects/{pid}/report.md").text
    assert "it is 83%" in md  # downloads agree with the UI
    assert client.get(f"/api/projects/{pid}/report.json").json()["claims"] == rep["claims"]
    # Undo: put the previous state back
    client.put(f"/api/projects/{pid}/verdicts", json={"claim": c["key"], "label": "clear"})
    rep = client.get(f"/api/projects/{pid}/report").json()
    assert next(x for x in rep["claims"] if x["key"] == c["key"])["human"] is None
    assert client.get(f"/api/projects/{pid}/verdicts/orphans").json() == []
    r = client.post(f"/api/projects/{pid}/verdicts/confirm",
                    json={"target": "K-none", "action": "delete"})  # fmt: skip
    assert r.status_code == 404


def test_report_from_an_older_texclaim_is_rebuilt(client):
    r = client.post("/api/projects", files={"files": ("p.zip", _zip(), "application/zip")})
    pid = r.json()["id"]
    client.put(f"/api/projects/{pid}/settings", json={"model": "demo", "offline": True})
    client.post(f"/api/projects/{pid}/runs", json={})
    _wait(client, pid)
    f = client.app.state.store.get(pid).path / "texclaim_report.json"
    old = json.loads(f.read_text())
    old["schema_version"] = 1
    for k in ("claims", "reanchor"):
        old.pop(k)
    for u in old["units"]:
        for k in ("effective_verdict", "human_verdict", "verdict_source", "claim_key"):
            u.pop(k)
    f.write_text(json.dumps(old))
    rep = client.get(f"/api/projects/{pid}/report").json()
    assert rep["schema_version"] == 2 and rep["claims"]
    assert all("effective_verdict" in u for u in rep["units"])


def test_links_api(client):
    r = client.post("/api/projects", files={"files": ("p.zip", _zip(), "application/zip")})
    pid = r.json()["id"]
    client.put(f"/api/projects/{pid}/settings", json={"model": "demo", "offline": True})
    assert client.get(f"/api/projects/{pid}/links").status_code == 404
    bad = client.put(f"/api/projects/{pid}/settings", json={"links_detect": "maybe"})
    assert bad.status_code == 400
    ok = client.put(f"/api/projects/{pid}/settings", json={"evidence_links": "suggested"})
    assert ok.status_code == 200 and ok.json()["evidence_links"] == "suggested"
    client.post(f"/api/projects/{pid}/runs", json={})
    _wait(client, pid)
    got = client.get(f"/api/projects/{pid}/links").json()
    assert got["orphans"] == []
    assert all(x["status"] != "active" or x["method"] == "duplicate" for x in got["links"])
    claims = client.get(f"/api/projects/{pid}/claims").json()["claims"]
    concl = next(c for c in claims if c["text"].startswith("Our model improves accuracy by 12"))
    res = next(c for c in claims if c["text"].startswith("Our model reaches 85"))
    url = f"/api/projects/{pid}/links"
    pair = {"dependent": concl["key"], "premise": res["key"]}
    r = client.put(url, json={"action": "add", "kind": "derives", **pair})
    assert r.status_code == 200 and r.json()["previous"] is None
    assert r.json()["link"]["status"] == "active"
    rep = client.get(f"/api/projects/{pid}/report").json()
    assert res["key"] in next(c for c in rep["claims"] if c["key"] == concl["key"])["premises"]
    r = client.put(url, json={"action": "reject", **pair})
    assert r.json()["link"]["status"] == "rejected" and r.json()["previous"]["status"] == "active"
    same = {"dependent": concl["key"], "premise": concl["key"]}
    assert client.put(url, json={"action": "add", **same}).status_code == 422
    amb = {"dependent": "L7", "premise": res["key"]}
    assert client.put(url, json={"action": "add", **amb}).status_code == 409
    assert client.put(url, json={"action": "fly", **pair}).status_code == 422
    _wait(client, pid)  # the edits may start an automatic re-check (cascade.recheck = auto)
    st = client.post(f"/api/projects/{pid}/links/detect", json={})
    assert st.status_code == 200 and st.json()["model_calls"] == 0
    rep = client.get(f"/api/projects/{pid}/report").json()
    assert any(x["status"] == "rejected" for x in rep["links"])  # a reject survives detection
    assert "links" in client.get(f"/api/projects/{pid}/report.json").json()


def test_fix_plan_endpoints(client, monkeypatch):
    from texclaim.reporting import fixplan

    r = client.post("/api/projects", files={"files": ("p.zip", _zip(), "application/zip")})
    pid = r.json()["id"]
    assert client.post(f"/api/projects/{pid}/fixplan", json={}).status_code == 404  # no report
    client.put(f"/api/projects/{pid}/settings", json={"model": "demo", "offline": True,
                                                      "fix_model": "x/strong"})  # fmt: skip
    client.post(f"/api/projects/{pid}/runs", json={})
    _wait(client, pid)
    st = client.get(f"/api/projects/{pid}/fixplan").json()
    assert st == {"exists": False, "default_model": "x/strong", "default_effort": "high"}
    seen = {}

    def fake(model, settings, doc, effort=None):
        seen["model"], seen["effort"] = model, effort
        return (
            "## Work order and questions\n" + " ".join(p["id"] for p in doc["problems"]),
            0.0,
            [],
            None,
        )

    monkeypatch.setattr(fixplan, "run_draft", fake)
    st = client.post(f"/api/projects/{pid}/fixplan", json={}).json()
    assert (
        seen["model"] == "x/strong"
        and seen["effort"] == "high"
        and st["exists"]
        and st["drafted_by"] == "x/strong"
    )
    assert st["counts"]["problems"] >= 1 and "blind agent" in st["plan"] and not st["outdated"]
    client.post(f"/api/projects/{pid}/fixplan", json={"effort": "max"})
    assert seen["effort"] == "max"
    assert client.post(f"/api/projects/{pid}/fixplan", json={"effort": "huge"}).status_code == 400
    st = client.post(f"/api/projects/{pid}/fixplan", json={"no_model": True}).json()
    assert st["drafted_by"] is None
    md = client.get(f"/api/projects/{pid}/fixplan.md")
    assert md.status_code == 200 and "attachment" in md.headers["content-disposition"]
    js = client.get(f"/api/projects/{pid}/fixplan.json").json()
    assert js["problems"][0]["id"].startswith("P")
    hist = client.get(f"/api/projects/{pid}/fixplan/history").json()["plans"]
    assert len(hist) == 3 and hist[0]["current"] and hist[0]["id"] == st["id"]
    assert hist[0]["progress"]["open"] == hist[0]["counts"]["problems"]
    old = hist[-1]["id"]
    past = client.get(f"/api/projects/{pid}/fixplan/history/{old}").json()
    assert not past["current"] and past["drafted_by"] == "x/strong" and past["problems"][0]["open"]
    dl = client.get(f"/api/projects/{pid}/fixplan/history/{old}/download.md")
    assert dl.status_code == 200 and "blind agent" in dl.text
    assert client.delete(f"/api/projects/{pid}/fixplan/history/{st['id']}").status_code == 409
    assert client.delete(f"/api/projects/{pid}/fixplan/history/{old}").status_code == 200
    assert client.get(f"/api/projects/{pid}/fixplan/history/{old}").status_code == 404
    assert client.get(f"/api/projects/{pid}/fixplan.txt").status_code == 400
