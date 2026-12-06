"""Figures (PLAN_V4 §15.2): inventory, rendering, references, unit keys, vision routes."""

import asyncio
import base64
import io
import json
import shutil

import pytest

from texclaim.check import CheckOptions, run_check
from texclaim.config import Settings
from texclaim.db.state_store import open_db
from texclaim.figures import STATUS_FAILED, STATUS_OK
from texclaim.figures.render import render_figure
from texclaim.figures.service import figure_rows
from texclaim.verifier.fake import FakeVerifier

PIL = pytest.importorskip("PIL")
from PIL import Image, ImageDraw  # noqa: E402

TEX = r"""\documentclass{article}
\usepackage{graphicx}
\usepackage{pgfplots}
\usepackage{subcaption}
\graphicspath{{img/}}
\begin{document}
\section{Results}
Accuracy grows with depth, as Figure~\ref{fig:depth} shows.
The reward curve in Fig. 2 rises over training.
Figure 3 of \cite{smith} is unrelated to our figures.
Both panels of Figure~\ref{fig:pair} show a rising trend.

\begin{figure}
\centering
\begin{tikzpicture}
\begin{axis}[ybar, symbolic x coords={2,4,8}, xtick=data, ylabel={Accuracy}]
\addplot coordinates {(2,70) (4,78) (8,85)};
\end{axis}
\end{tikzpicture}
\caption{Accuracy for networks of 2, 4 and 8 layers.}
\label{fig:depth}
\end{figure}

\begin{figure}
\includegraphics[width=\linewidth]{reward}
\caption{Reward of the agent over training steps.}
\label{fig:reward}
\end{figure}

\begin{figure}
\begin{subfigure}{0.5\linewidth}\includegraphics{reward}\caption{left}\label{fig:pair-a}\end{subfigure}
\begin{subfigure}{0.5\linewidth}\includegraphics{reward.png}\caption{right}\end{subfigure}
\caption{Two runs of the agent side by side.}
\label{fig:pair}
\end{figure}

\begin{figure}
\includegraphics{unused}
\caption{Spare.}
\label{fig:unused}
\end{figure}
\end{document}
"""
BIB = "@article{smith, title={A Study}, author={Smith, Jane}, year={2020}}\n"


def _png(path, rising=True):
    im = Image.new("RGB", (400, 300), "white")
    d = ImageDraw.Draw(im)
    pts = [(20, 280), (380, 20)] if rising else [(20, 20), (380, 280)]
    d.line(pts, fill="red", width=4)
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)


@pytest.fixture
def paper(tmp_path):
    p = tmp_path / "paper"
    p.mkdir()
    (p / "main.tex").write_text(TEX)
    (p / "refs.bib").write_text(BIB)
    _png(p / "img" / "reward.png")
    _png(p / "img" / "unused.png")
    return p


class Fake(FakeVerifier):
    model = "fake/a"


def check(paper, tmp_path, verifier, **settings):
    kw = {"offline": True, "model": "fake/a", "vision_model": "fake/a"} | settings
    opts = CheckOptions(cache_dir=tmp_path / "gc", concurrency=2)
    return run_check(paper, Settings(**kw), verifier, opts)


def figs(paper):
    conn = open_db(paper)
    try:
        return {r["fig_key"]: dict(r) for r in figure_rows(conn)}
    finally:
        conn.close()


needs_latex = pytest.mark.skipif(not (shutil.which("pdflatex") and shutil.which("pdftoppm")),
                                 reason="pdflatex and pdftoppm are needed")  # fmt: skip


# ---- inventory and references --------------------------------------------------------------


def test_latex_inventory_numbers_and_references(paper, tmp_path):
    v = Fake()
    check(paper, tmp_path, v)
    f = figs(paper)
    assert set(f) == {"@fig:depth", "@fig:reward", "@fig:pair", "@fig:unused"}
    assert [f[k]["number"] for k in ("@fig:depth", "@fig:reward", "@fig:pair", "@fig:unused")] \
        == ["1", "2", "3", "4"]  # fmt: skip
    assert f["@fig:depth"]["kind"] == "tikz" and "Accuracy" in f["@fig:depth"]["caption"]
    assert f["@fig:reward"]["file_path"] == "main.tex"
    assert json.loads(f["@fig:pair"]["aliases_json"]) == ["fig:pair-a"]
    # extension-less name found through \graphicspath; a figure with no statement (no reference
    # and a caption too short to check) is not rendered
    assert f["@fig:reward"]["status"] == STATUS_OK and f["@fig:reward"]["png_sha"]
    assert f["@fig:unused"]["status"] == "UNUSED" and not f["@fig:unused"]["png_sha"]
    keys = {(r.unit.bib_key, r.unit.text_norm[:20]) for r in v.requests}
    assert any(k == "@fig:reward" and t.startswith("The reward curve") for k, t in keys)
    # "Figure 3 of \cite{smith}" is a figure of the cited work, not ours
    assert not any(k == "@fig:pair" and "unrelated" in t for k, t in keys)
    assert all(r.images for r in v.requests if r.unit.bib_key.startswith("@fig:"))
    pngs = list((paper / ".texclaim" / "figures").glob("*.png"))
    assert pngs and all(len(p.stem) == 64 for p in pngs)


def test_markdown_inventory(tmp_path):
    from texclaim.figures.inventory import markdown_figures

    md = (
        "# R\n\nThe loss falls (see @fig:loss).\n\n![Training loss over epochs.](l.png){#fig:loss}"
        "\n\nAs Figure 2 shows, data is cleaned first.\n\n```mermaid\ngraph LR\n A-->B\n```\n\n"
        'Figure 2: The data pipeline.\n\n```{.dot #fig:g caption="Three nodes."}\n'
        "digraph { a -> b -> c }\n```\n"
    )
    _png(tmp_path / "l.png")
    out = markdown_figures(md, "p.md", tmp_path, tmp_path)
    assert [(f.label, f.number, f.kind) for f in out] == [
        ("fig:loss", "1", "raster"), (None, "2", "mermaid"), ("fig:g", "3", "dot")]  # fmt: skip
    assert out[1].caption == "The data pipeline." and out[2].caption == "Three nodes."


def test_figure_unit_key_is_stable_and_follows_the_image(paper, tmp_path):
    check(paper, tmp_path, Fake())
    v = Fake()
    out = check(paper, tmp_path, v)
    assert v.calls == 0 and out.queue == []  # unchanged: 0 model calls
    _png(paper / "img" / "reward.png", rising=False)  # the picture changed, the text did not
    v = Fake()
    check(paper, tmp_path, v)
    assert {r.unit.bib_key for r in v.requests} == {"@fig:reward", "@fig:pair"}


def test_no_vision_model_then_replaced(paper, tmp_path, monkeypatch):
    v = Fake()
    out = check(paper, tmp_path, v, vision_model="none")
    assert all(not r.unit.bib_key.startswith("@fig:") for r in v.requests)
    assert any("NO_VISION_MODEL" in n or "read figures" in n.lower() for n in out.notices)
    conn = open_db(paper)
    rows = conn.execute(
        "SELECT reason_code FROM current_results r JOIN citations c"
        " ON c.unit_key = r.unit_key WHERE c.bib_key LIKE '@fig:%'"
    ).fetchall()
    conn.close()
    assert rows and {r[0] for r in rows} == {"NO_VISION_MODEL"}
    v = Fake()
    check(paper, tmp_path, v, vision_model="none")
    assert v.calls == 0  # stored, not re-sent
    v = Fake()
    check(paper, tmp_path, v)  # a vision model now: only the figure units are sent
    assert v.calls and all(r.unit.bib_key.startswith("@fig:") for r in v.requests)


def test_dry_run_counts_images(paper, tmp_path):
    from typer.testing import CliRunner

    from texclaim.cli import app

    r = CliRunner().invoke(app, ["check", str(paper), "--dry-run", "--offline", "--model",
                                 "demo", "--cache-dir", str(tmp_path / "gc")])  # fmt: skip
    assert r.exit_code == 0, r.output
    assert "figure check(s) queued" in r.output and "@fig:reward" in r.output


def test_project_without_figures_has_no_figure_units(sample_paper, tmp_path):
    v = Fake()
    check(sample_paper, tmp_path, v)
    assert not any(r.unit.bib_key.startswith("@fig:") for r in v.requests)
    v = Fake()
    check(sample_paper, tmp_path, v)
    assert v.calls == 0


# ---- rendering per format ------------------------------------------------------------------


def _render(tmp_path, fig):
    render_figure(fig, "", tmp_path, tmp_path / "gc", tmp_path / "out")
    return fig


def _fig(tmp_path, kind, name="", code=None):
    from texclaim.figures import Figure, FigureSource

    src = FigureSource(kind=kind, path=str(tmp_path / name) if name else None, code=code,
                       name=name, base_dir=str(tmp_path))  # fmt: skip
    return Figure(fid="x", label=None, number="1", caption="c", file_path="m.tex", line=1,
                  sources=[src])  # fmt: skip


def _png_size(tmp_path, fig):
    return Image.open(tmp_path / "out" / f"{fig.png_sha}.png").size


def test_render_raster_is_resized(tmp_path):
    Image.new("RGB", (4000, 1000), "white").save(tmp_path / "big.png")
    f = _render(tmp_path, _fig(tmp_path, "raster", "big.png"))
    assert f.status == STATUS_OK and max(_png_size(tmp_path, f)) <= 1568


@pytest.mark.skipif(not (shutil.which("rsvg-convert") or shutil.which("magick")), reason="no SVG")
def test_render_svg(tmp_path):
    (tmp_path / "a.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="80" '
                                    'height="40"><text x="5" y="20">Loss</text></svg>')  # fmt: skip
    f = _render(tmp_path, _fig(tmp_path, "svg", "a.svg"))
    assert f.status == STATUS_OK


@pytest.mark.skipif(not shutil.which("dot"), reason="graphviz is not installed")
def test_render_dot(tmp_path):
    f = _render(tmp_path, _fig(tmp_path, "dot", code="digraph { a -> b }"))
    assert f.status == STATUS_OK


@needs_latex
def test_render_tikz_and_compile_error_is_cached(tmp_path):
    ok = _render(tmp_path, _fig(tmp_path, "tikz", code=r"\begin{tikzpicture}\draw (0,0) -- (1,1);"
                                r"\end{tikzpicture}"))  # fmt: skip
    assert ok.status == STATUS_OK
    bad = _render(tmp_path, _fig(tmp_path, "tikz", code=r"\begin{tikzpicture}\undefinedmacro"
                                 r"\end{tikzpicture}"))  # fmt: skip
    assert bad.status == STATUS_FAILED and bad.reason
    assert list((tmp_path / "gc" / "figures").glob("*.fail"))


@pytest.mark.skipif(not shutil.which("pdftoppm"), reason="pdftoppm is not installed")
def test_render_pdf(tmp_path):
    from fixtures.make_pdfs import paper_pdf

    (tmp_path / "f.pdf").write_bytes(paper_pdf("T", "A", ["Body"]))
    f = _render(tmp_path, _fig(tmp_path, "pdf", "f.pdf"))
    assert f.status == STATUS_OK


def test_mermaid_without_mmdc_is_not_rendered(tmp_path, monkeypatch):
    import texclaim.figures.render as render

    monkeypatch.setattr(render, "tool", lambda name: None)
    f = _render(tmp_path, _fig(tmp_path, "mermaid", code="graph LR\n A-->B"))
    assert f.status == STATUS_FAILED and "not installed" in f.reason


def test_shell_escape_is_off(tmp_path, monkeypatch):
    import texclaim.figures.render as render

    seen = {}

    def fake_run(cmd, cwd, stdin=None):
        seen.setdefault("cmds", []).append(cmd)
        raise FileNotFoundError

    monkeypatch.setattr(render, "_run", fake_run)
    monkeypatch.setattr(render, "tool", lambda name: f"/usr/bin/{name}")
    _render(tmp_path, _fig(tmp_path, "tikz", code=r"\begin{tikzpicture}\end{tikzpicture}"))
    latex = [c for c in seen.get("cmds", []) if "latex" in c[0]]
    assert latex and all("-no-shell-escape" in c for c in latex)


# ---- vision request building per route -----------------------------------------------------

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAFklEQVR42mO8w0AaYGIY1TCqYdhqAADVEgD8wugkwQ"
    "AAAABJRU5ErkJggg=="
)


def test_litellm_messages_carry_a_data_url():
    from texclaim.verifier.vision import with_images

    msgs = with_images([{"role": "system", "content": "s"}, {"role": "user", "content": "u"}],
                       [PNG])  # fmt: skip
    parts = msgs[1]["content"]
    assert parts[0] == {"type": "text", "text": "u"}
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_cli_commands_with_images(monkeypatch, tmp_path):
    from texclaim.verifier.cli_agent import CliAgentVerifier
    from texclaim.verifier.llm_client import ProviderError

    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    img = tmp_path / "figure-1.png"
    img.write_bytes(PNG)

    cmd, stdin = CliAgentVerifier("cli:claude")._command("SYS", "PROMPT", tmp_path, [img])
    assert cmd[cmd.index("--input-format") + 1] == "stream-json" and "--tools" in cmd
    msg = json.loads(stdin.decode())
    blocks = msg["message"]["content"]
    assert blocks[0]["text"] == "PROMPT" and blocks[1]["type"] == "image"
    assert base64.b64decode(blocks[1]["source"]["data"]) == PNG

    cmd, stdin = CliAgentVerifier("cli:codex")._command("SYS", "PROMPT", tmp_path, [img])
    assert f"--image={img}" in cmd and cmd[-1] == "-" and "read-only" in cmd

    cmd, stdin = CliAgentVerifier("cli:pi")._command("SYS", "PROMPT", tmp_path, [img])
    assert f"@{img}" in cmd and "--no-tools" in cmd and stdin == b"PROMPT"

    with pytest.raises(ProviderError, match="cannot read images"):
        CliAgentVerifier("cli:agy")._command("SYS", "PROMPT", tmp_path, [img])


def test_fake_claude_cli_receives_the_image(monkeypatch, tmp_path):
    """A fake `claude` stores its stdin and answers with stream-json events."""
    from texclaim.verifier.cli_agent import CliAgentVerifier

    log = tmp_path / "stdin.json"
    events = [{"type": "system"}, {"type": "result", "subtype": "success", "is_error": False,
              "result": "red", "usage": {"input_tokens": 3, "output_tokens": 1}}]  # fmt: skip
    script = tmp_path / "bin" / "claude"
    script.parent.mkdir()
    out = "\n".join(json.dumps(e) for e in events)
    script.write_text(f"#!/bin/sh\ncat > {log}\ncat <<'EOF'\n{out}\nEOF\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{script.parent}:/usr/bin:/bin")
    res = asyncio.run(CliAgentVerifier("cli:claude").run("S", "P", images=[PNG]))
    assert res.text == "red"
    sent = json.loads(log.read_text())
    assert sent["message"]["content"][1]["source"]["media_type"] == "image/png"


def test_vision_resolution(monkeypatch):
    from texclaim.verifier import vision

    assert vision.resolve(Settings(model="cli:claude"))[0] == "cli:claude"
    assert vision.resolve(Settings(model="cli:agy"))[0] is None
    assert vision.resolve(Settings(model="cli:agy", vision_model="cli:codex"))[0] == "cli:codex"
    assert vision.resolve(Settings(model="cli:claude", vision_model="none"))[0] is None
    monkeypatch.setenv("LLAMACPP_VISION", "no")
    assert vision.supports_vision("llamacpp/x") is False
    monkeypatch.setenv("LLAMACPP_VISION", "auto")
    assert vision.supports_vision("llamacpp/x") is None  # only a probe can tell


# ---- web: the image endpoint serves only this project's renders ----------------------------


def test_figure_endpoint_no_traversal(paper, tmp_path):
    from fastapi.testclient import TestClient

    from texclaim.reporting.write import write_reports
    from texclaim.web.app import create_app
    from texclaim.web.projects import ProjectStore

    s = Settings(offline=True, model="fake/a", vision_model="fake/a")
    out = run_check(paper, s, Fake(), CheckOptions(cache_dir=tmp_path / "gc"))
    write_reports(paper, s, out, cache_dir=tmp_path / "gc")
    sha = figs(paper)["@fig:reward"]["png_sha"]
    (paper / "secret.png").write_bytes(b"x")
    with TestClient(create_app(ProjectStore(tmp_path / "data")),
                    base_url="http://127.0.0.1") as c:  # fmt: skip
        pid = c.post("/api/projects/local", json={"path": str(paper)}).json()["id"]
        r = c.get(f"/api/projects/{pid}/figures/{sha}.png")
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"
        assert Image.open(io.BytesIO(r.content)).size[0] > 0
        for bad in ("..%2Fsecret", "0" * 64, "secret", "%2e%2e%2f%2e%2e%2fsecret"):
            assert c.get(f"/api/projects/{pid}/figures/{bad}.png").status_code == 404
        listed = c.get(f"/api/projects/{pid}/figures").json()
        assert {x["key"] for x in listed} >= {"@fig:reward", "@fig:depth"}
        rep = c.get(f"/api/projects/{pid}/report").json()
        u = next(x for x in rep["units"] if x["bib_key"] == "@fig:reward")
        assert u["figure"]["image"].endswith(f"{sha}.png")
