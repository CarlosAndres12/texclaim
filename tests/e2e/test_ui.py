"""Browser end-to-end tests of the web app (Playwright, Chromium, demo verifier, offline).

Run with `make e2e` (needs the built UI and `playwright install chromium`).
"""

from __future__ import annotations

import io
import os
import re
import shutil
import socket
import threading
import time
import zipfile
from pathlib import Path

import pytest

pytest.importorskip("playwright")
from playwright.sync_api import Page, expect  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "src" / "texclaim" / "web" / "static" / "index.html"
EXAMPLES = ROOT / "examples"

pytestmark = pytest.mark.skipif(not STATIC.exists(), reason="web UI not built (make web)")

SOURCES = {
    "vaswani2017attention": [
        "Attention Is All You Need. Ashish Vaswani, Noam Shazeer.",
        "On the WMT 2014 English-to-German translation task, the big transformer model achieves a "
        "BLEU score of 28.4. Training took 3.5 days on 8 P100 GPUs. On English-to-French we reach "
        "41.8 BLEU.",
    ],
    "he2016deep": [
        "Deep Residual Learning for Image Recognition. Kaiming He, Xiangyu Zhang.",
        "We evaluate residual nets with a depth of up to 152 layers. An ensemble of these residual "
        "nets achieves 3.57% error on the ImageNet test set. This result won the 1st place on the "
        "ILSVRC 2015 classification task.",
    ],
    "devlin2019bert": [
        "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding.",
        "BERT obtains a GLUE score of 80.5, a 7.7 point absolute improvement. BERT large has 340M "
        "parameters.",
    ],
    "kingma2015adam": [
        "Adam: A Method for Stochastic Optimization. Diederik P. Kingma, Jimmy Ba.",
        "The method is straightforward to implement, is computationally efficient, and has little "
        "memory requirements. Good default settings are alpha 0.001, beta1 0.9 and beta2 0.999.",
    ],
    "ioffe2015batch": [
        "Batch Normalization: Accelerating Deep Network Training by Reducing Internal Covariate "
        "Shift. Sergey Ioffe, Christian Szegedy.",
        "Batch Normalization achieves the same accuracy with 14 times fewer training steps.",
    ],
}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    import os

    import uvicorn

    from texclaim.web.app import create_app
    from texclaim.web.projects import ProjectStore

    root = tmp_path_factory.mktemp("web")
    os.environ["TEXCLAIM_CACHE_DIR"] = str(root / "cache")
    os.environ["TEXCLAIM_CONFIG_DIR"] = str(root / "config")
    os.environ["TEXCLAIM_NO_DOTENV"] = "1"
    os.environ["TEXCLAIM_ENV_FILE"] = str(root / "test.env")  # never touch the real keys file
    os.environ.pop("TEXCLAIM_MODEL", None)
    port = _free_port()
    app = create_app(ProjectStore(root / "data"))
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    t.join(timeout=5)


@pytest.fixture(autouse=True)
def isolated_dirs():  # override the unit-test fixture: the server owns its directories
    yield


def _latex_zip() -> bytes:
    from fixtures.make_pdfs import make_pdf

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for f in (EXAMPLES / "latex").iterdir():
            if f.is_file():
                z.write(f, f.name)
        for key, pages in SOURCES.items():
            filler = " This page continues with more detail on the experimental setup." * 6
            z.writestr(f"papers/{key}.pdf", make_pdf([pg + filler for pg in pages]))
    return buf.getvalue()


def _create_latex_project(base: str) -> str:
    import httpx

    r = httpx.post(
        f"{base}/api/projects",
        data={"name": "LaTeX example"},
        files={"files": ("latex.zip", _latex_zip(), "application/zip")},
    )
    r.raise_for_status()
    return r.json()["id"]


def test_home_and_language(server, page: Page):
    page.goto(server + "/?lang=en")
    expect(page.get_by_role("heading", name="Your projects")).to_be_visible()
    page.get_by_test_id("lang-es").click()
    expect(page.get_by_role("heading", name="Sus proyectos")).to_be_visible()
    expect(page.locator("html")).to_have_attribute("lang", "es")
    page.goto(server + "/")  # the choice persists (no ?lang override)
    expect(page.get_by_role("heading", name="Sus proyectos")).to_be_visible()
    page.get_by_test_id("lang-en").click()


def test_create_markdown_project_via_dialog(server, page: Page, tmp_path):
    page.goto(server + "/?lang=en")
    page.get_by_test_id("new-project").click()
    page.get_by_label("Project name").fill("Spanish markdown")
    src = EXAMPLES / "markdown"
    page.get_by_test_id("file-input").set_input_files(
        [str(src / "articulo.md"), str(src / "refs.bib")]
    )
    expect(page.get_by_text("2 files selected")).to_be_visible()
    page.get_by_test_id("create-project").click()
    expect(page).to_have_url(re.compile(r"/settings"))
    expect(page.get_by_text("Introducción").first).to_be_visible()
    page.get_by_test_id("tab-overview").click()
    expect(page.get_by_test_id("manuscript-kind")).to_have_attribute("data-kind", "markdown")


def test_full_check_flow(server, page: Page):
    pid = _create_latex_project(server)
    page.goto(f"{server}/projects/{pid}/settings?lang=en")
    page.get_by_role("combobox", name="Model").click()
    page.get_by_role("option", name="demo", exact=True).click()
    page.get_by_test_id("scope-two").click()
    page.get_by_role("switch", name="Don't look up sources or bibliography online").click()
    # offline stops lookups only: the text still goes to the model
    expect(
        page.get_by_text("Your text is still sent to the model you chose (demo)")
    ).to_be_visible()
    expect(page.get_by_test_id("save-settings")).to_have_text("Saved")  # auto-saved

    page.get_by_test_id("start-run").click()
    expect(page.get_by_test_id("run-state")).to_have_attribute("data-state", "done", timeout=60_000)
    expect(page.get_by_test_id("run-log")).to_contain_text("Check finished")

    page.get_by_test_id("view-results").click()
    page.get_by_test_id("flagged-only").click()  # show all checks
    items = page.get_by_test_id("findings-list").locator("li button")
    expect(items.first).to_be_visible()
    assert items.count() >= 10
    # Pick a cited, supported unit with a PDF and check the viewer renders the page
    page.get_by_test_id("origin-cited").click()
    page.get_by_test_id("findings-search").fill("28.4")
    items.first.click()
    detail = page.get_by_test_id("finding-detail")
    expect(detail).to_contain_text("vaswani2017attention")
    viewer = page.get_by_test_id("pdf-viewer")
    if viewer.count():
        expect(viewer.locator("canvas")).to_be_visible(timeout=15_000)

    # Internal claims: the conclusions are listed
    page.get_by_test_id("findings-search").fill("")
    page.get_by_test_id("origin-conclusions").click()
    expect(page.get_by_test_id("findings-list")).to_contain_text("5 points")

    # Document view highlights claim lines
    page.get_by_test_id("tab-document").click()
    expect(page.get_by_test_id("document-view").locator("[data-verdict]").first).to_be_visible()

    # Sources table and the PDF dialog
    page.get_by_test_id("tab-sources").click()
    expect(page.get_by_test_id("sources-table")).to_contain_text("Attention Is All You Need")
    panel = page.get_by_test_id("integrity-panel")
    expect(panel).to_contain_text("Bibliography checks")
    # offline: no entry could be compared, so they are listed in one summary line
    expect(panel.get_by_test_id("unverified-summary")).to_contain_text("offline")
    if shot := os.environ.get("TEXCLAIM_SHOT"):  # for looking at the page by hand
        page.screenshot(path=shot, full_page=True)
    page.get_by_test_id("view-he2016deep").click()
    expect(page.get_by_role("dialog").locator("canvas")).to_be_visible(timeout=15_000)
    page.keyboard.press("Escape")

    # Knowledge graph renders and search focuses a node
    page.get_by_test_id("tab-graph").click()
    expect(page.get_by_test_id("graph-canvas").locator("canvas").first).to_be_visible()
    page.get_by_test_id("graph-search").fill("accuracy")
    page.locator("ul >> text=accuracy").first.click()
    expect(page.get_by_test_id("graph-panel")).to_contain_text("accuracy")

    # Downloads
    page.get_by_test_id("tab-overview").click()
    with page.expect_download() as d:
        page.get_by_test_id("download-docx").click()
    assert d.value.suggested_filename.endswith(".docx")

    # Spanish UI on the same project
    page.get_by_test_id("lang-es").click()
    expect(page.get_by_test_id("tab-findings")).to_contain_text("Hallazgos")
    page.get_by_test_id("lang-en").click()


def test_word_project_outline(server, page: Page):
    import httpx

    data = (EXAMPLES / "word" / "paper.docx").read_bytes()
    r = httpx.post(
        f"{server}/api/projects",
        files={"files": ("paper.docx", data, "application/octet-stream")},
    )
    pid = r.json()["id"]
    page.goto(f"{server}/projects/{pid}?lang=en")
    expect(page.get_by_test_id("manuscript-kind")).to_have_attribute("data-kind", "docx")
    expect(page.get_by_text("4 cited claims").or_(page.get_by_text("cited claims"))).to_be_visible()
    if shutil.which("pandoc") is None:
        pytest.skip("pandoc missing")


def test_not_found_page(server, page: Page):
    page.goto(server + "/nowhere?lang=en")
    expect(page.get_by_text("Page not found")).to_be_visible()
    page.goto(server + "/projects/doesnotexist?lang=en")
    expect(page.get_by_text("Page not found")).to_be_visible()


def test_unsaved_settings_apply_to_the_run(server, page: Page):
    pid = _create_latex_project(server)
    page.goto(f"{server}/projects/{pid}/settings?lang=en")
    page.get_by_role("switch", name="Don't look up sources or bibliography online").click()
    page.get_by_role("combobox", name="Model").click()
    page.get_by_role("option", name="demo", exact=True).click()
    page.get_by_test_id("start-run").click()  # immediately, before the auto-save delay
    expect(page.get_by_test_id("run-log")).to_contain_text("model demo", timeout=20_000)


def test_no_horizontal_overflow(server, page: Page):
    pid = _create_latex_project(server)
    import httpx

    httpx.put(f"{server}/api/projects/{pid}/settings", json={"model": "demo", "offline": True})
    httpx.post(f"{server}/api/projects/{pid}/runs", json={})
    for _ in range(100):
        if httpx.get(f"{server}/api/projects/{pid}/runs/current").json()["state"] != "running":
            break
        time.sleep(0.2)
    for width in (1440, 390):
        page.set_viewport_size({"width": width, "height": 900})
        for tab in ("", "run", "findings", "document", "sources", "graph", "settings"):
            page.goto(f"{server}/projects/{pid}/{tab}?lang=en")
            page.wait_for_timeout(700)
            sw = page.evaluate("document.documentElement.scrollWidth")
            assert sw <= width + 1, f"{tab or 'overview'} at {width}px is {sw}px wide"


def test_recheck_everything_asks_first(server, page: Page):
    import httpx

    pid = _create_latex_project(server)
    httpx.put(f"{server}/api/projects/{pid}/settings", json={"model": "demo", "offline": True})
    httpx.post(f"{server}/api/projects/{pid}/runs", json={})
    for _ in range(100):
        if httpx.get(f"{server}/api/projects/{pid}/runs/current").json()["state"] != "running":
            break
        time.sleep(0.2)
    page.goto(f"{server}/projects/{pid}/run?lang=en")
    page.get_by_test_id("recheck-all").click()
    expect(page.get_by_role("dialog")).to_contain_text("Re-check everything?")
    page.get_by_role("button", name="Cancel").click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    page.get_by_test_id("run-start").click()  # estimate wording is checked via a dry run below
    expect(page.get_by_test_id("run-state")).to_have_attribute("data-state", "done", timeout=30_000)
    page.get_by_role("button", name="Estimate (dry run)").click()
    expect(page.get_by_test_id("run-state")).to_contain_text("Estimate finished", timeout=30_000)


FAKE_PI = """#!/bin/sh
case "$*" in
  *--list-models*) printf 'provider  model                    context  max-out  thinking  images\\n'
    printf 'anthropic claude-haiku-5-5         1M       128K     yes       yes\\n'
    printf 'omlx      Inkling-2-Mini-MLX-8bit  786.4K   32.8K    yes       yes\\n' ;;
  *) echo 'the fake pi only lists models' >&2; exit 1 ;;
esac
"""


@pytest.fixture
def fake_agent_clis(tmp_path):
    """Only a fake pi on PATH: its model list is mocked and no real agent CLI is run."""
    from texclaim.verifier import cli_models

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "pi").write_text(FAKE_PI)
    (bin_dir / "pi").chmod(0o755)
    old = os.environ["PATH"]
    os.environ["PATH"] = os.pathsep.join([str(bin_dir), "/usr/bin", "/bin"])
    cli_models.clear_cache()
    yield
    os.environ["PATH"] = old
    cli_models.clear_cache()


def test_global_settings_page(server, page: Page, tmp_path, fake_agent_clis):
    page.goto(f"{server}/settings?lang=en")
    expect(page.get_by_role("heading", name="Settings", exact=True)).to_be_visible()
    # default model: demo, saved and tested
    page.get_by_role("combobox", name="Default model").click()
    page.get_by_role("option", name="demo", exact=True).click()
    page.get_by_test_id("save-default-model").click()
    expect(page.get_by_test_id("health")).to_contain_text("demo")
    page.get_by_test_id("test-default-model").click()
    expect(page.get_by_test_id("test-result").first).to_contain_text("Works")
    # a key is write-only: after saving it shows "Set" and never the value
    row = page.get_by_test_id("secret-OPENAI_API_KEY")
    row.get_by_label("OpenAI OPENAI_API_KEY").fill("sk-e2e-secret-value")
    row.get_by_role("button", name="Save").click()
    expect(row).to_contain_text("Set")
    expect(page.locator("body")).not_to_contain_text("sk-e2e-secret-value")
    assert "sk-e2e-secret-value" not in page.content()
    row.get_by_role("button", name="Remove").click()
    expect(row).to_contain_text("Not set")
    # agent CLI cards are listed; an installed CLI's own models can be picked from a list
    expect(page.get_by_test_id("agent-claude")).to_be_visible()
    pi = page.get_by_test_id("agent-pi")
    expect(pi.get_by_test_id("agent-models-pi")).to_contain_text("2 models listed by pi")
    pi.get_by_role("combobox", name="Model name for cli:pi").click()
    pi.get_by_role("option", name="omlx/Inkling-2-Mini-MLX-8bit").click()
    expect(pi.get_by_role("combobox", name="Model name for cli:pi")).to_have_value(
        "omlx/Inkling-2-Mini-MLX-8bit"
    )
    pi.get_by_role("button", name="Use as default").click()
    expect(page.get_by_test_id("health")).to_contain_text("cli:pi/omlx/Inkling-2-Mini-MLX-8bit")
    # typing filters the list and any other name can still be typed
    pi.get_by_role("combobox", name="Model name for cli:pi").fill("haiku")
    expect(pi.get_by_role("option")).to_have_count(1)
    pi.get_by_role("combobox", name="Model name for cli:pi").fill("my-provider/my-model")
    expect(pi).to_contain_text("Not in the list")
    # every kind of model can be chosen here: a provider's model ...
    row.get_by_label("Model name for openai").fill("gpt-5")
    # Enter keeps the name typed and closes the suggestions
    row.get_by_label("Model name for openai").press("Enter")
    expect(row.get_by_label("Model name for openai")).to_have_value("gpt-5")
    with page.expect_response(lambda r: "/api/config" in r.url and r.request.method == "PUT"):
        row.get_by_role("button", name="Use as default").click()
    expect(page.get_by_test_id("health")).to_contain_text("openai/gpt-5")
    # ... a local server's URL and settings ...
    local = page.get_by_test_id("local-llamacpp")
    local.get_by_label("LLAMACPP_PARALLEL", exact=True).fill("2")
    local.get_by_label("LLAMACPP_PARALLEL", exact=True).press("Enter")
    expect(page.get_by_label("LLAMACPP_PARALLEL", exact=True)).to_have_value("2")
    expect(local.get_by_role("button", name="Remove LLAMACPP_PARALLEL")).to_be_visible()
    # a server without /props (oMLX, LM Studio) takes its context size and answer limit here
    local.get_by_label("LLAMACPP_CONTEXT", exact=True).fill("262144")
    local.get_by_label("LLAMACPP_CONTEXT", exact=True).press("Enter")
    expect(local.get_by_role("button", name="Remove LLAMACPP_CONTEXT")).to_be_visible()
    local.get_by_role("button", name="Remove LLAMACPP_CONTEXT").click()
    expect(page.get_by_label("LLAMACPP_CONTEXT", exact=True)).to_have_value("")
    local.get_by_label("LLAMACPP_API_BASE", exact=True).fill("http://127.0.0.1:9")
    local.get_by_role("button", name="Save").first.click()
    page.get_by_test_id("find-llamacpp").click()
    expect(local).to_contain_text("Could not reach http://127.0.0.1:9/v1")
    local.get_by_role("button", name="Remove LLAMACPP_API_BASE").click()
    local.get_by_role("button", name="Remove LLAMACPP_PARALLEL").click()
    expect(page.get_by_label("LLAMACPP_PARALLEL", exact=True)).to_have_value("")
    # ... and Azure's endpoint
    page.get_by_label("AZURE_API_VERSION", exact=True).fill("2024-10-21")
    page.get_by_label("AZURE_API_VERSION", exact=True).press("Enter")
    expect(page.get_by_role("button", name="Remove AZURE_API_VERSION")).to_be_visible()
    page.get_by_role("button", name="Remove AZURE_API_VERSION").click()
    # Spanish
    page.get_by_test_id("lang-es").click()
    expect(page.get_by_role("heading", name="Configuración", exact=True)).to_be_visible()
    page.get_by_test_id("lang-en").click()
    import os

    os.environ.pop("TEXCLAIM_MODEL", None)


def test_project_advanced_settings(server, page: Page):
    pid = _create_latex_project(server)
    page.goto(f"{server}/projects/{pid}/settings?lang=en")
    page.get_by_test_id("advanced").locator("summary").click()
    order = page.get_by_test_id("source-order")
    expect(order).to_contain_text("arXiv")
    order.get_by_role("checkbox", name="Disable arxiv").click()
    page.get_by_role("spinbutton", name="Parallel checks").fill("2")
    page.get_by_role("spinbutton", name="Parallel checks").blur()
    expect(page.get_by_test_id("save-settings")).to_have_text("Saved", timeout=5000)
    import httpx

    s = httpx.get(f"{server}/api/projects/{pid}/settings").json()
    assert "arxiv" not in s["source_order"] and s["concurrency"] == 2


def test_choose_check_models_in_settings(server, page: Page):
    """PLAN_LINKS L3: the rule (one, two, two + tie-break, three) and one model per check are
    chosen in Settings, saved to the project and shown as measured or not."""
    import httpx

    pid = _create_latex_project(server)
    httpx.put(f"{server}/api/projects/{pid}/settings", json={"model": "cli:codex/gpt-6-luna"})
    page.goto(f"{server}/projects/{pid}/settings?lang=en")
    page.get_by_test_id("advanced").locator("summary").click()
    rule = page.get_by_role("combobox", name="How links are checked")
    expect(rule).to_contain_text("a third decides when they disagree")  # the default
    rule.click()
    page.get_by_role("option", name="Three checks must all agree (stricter)").click()
    models = page.get_by_test_id("check-models")
    expect(models.get_by_test_id("check-model-1")).to_have_attribute(
        "placeholder", "cli:codex/gpt-6-luna")  # fmt: skip
    models.get_by_test_id("check-model-2").fill("cli:claude")
    models.get_by_test_id("check-model-3").fill("openai/some-new-model")
    expect(models.get_by_test_id("check-model-3-unmeasured")).to_contain_text(
        "Not on the measured list")  # fmt: skip
    expect(models.get_by_test_id("check-model-2-unmeasured")).to_have_count(0)
    expect(page.get_by_test_id("save-settings")).to_have_text("Saved", timeout=5000)
    s = httpx.get(f"{server}/api/projects/{pid}/settings").json()
    assert s["links_verify_checks"] == 3 and s["links_verify_tiebreak"] is False
    assert s["links_verify_models"] == [None, "cli:claude", "openai/some-new-model"]
    # back to two checks with the tie-break, the stronger model deciding the ties
    page.reload()
    page.get_by_test_id("advanced").locator("summary").click()
    expect(page.get_by_test_id("check-model-2")).to_have_value("cli:claude")
    page.get_by_role("combobox", name="How links are checked").click()
    page.get_by_role(
        "option", name="Two checks; a third decides when they disagree", exact=True
    ).click()
    page.get_by_test_id("check-model-3").fill("cli:claude")
    page.get_by_test_id("check-model-2").fill("")
    expect(page.get_by_test_id("save-settings")).to_have_text("Saved", timeout=5000)
    s = httpx.get(f"{server}/api/projects/{pid}/settings").json()
    assert s["links_verify_checks"] == 2 and s["links_verify_tiebreak"] is True
    assert s["links_verify_models"] == [None, None, "cli:claude"]


def test_overview_hero_and_project_model_badge(server, page: Page):
    import httpx

    pid = _create_latex_project(server)
    httpx.put(
        f"{server}/api/projects/{pid}/settings", json={"model": "demo", "offline": True}
    ).raise_for_status()
    httpx.post(f"{server}/api/projects/{pid}/runs", json={}).raise_for_status()
    for _ in range(300):
        if httpx.get(f"{server}/api/projects/{pid}/runs/current").json().get("state") != "running":
            break
        time.sleep(0.2)
    page.goto(f"{server}/projects/{pid}?lang=en")
    expect(page.get_by_test_id("overview-hero")).to_contain_text("need your attention")
    # The header names the model this project uses, not only the global default
    expect(page.get_by_test_id("header-model")).to_have_text("This project: demo")
    page.goto(f"{server}/?lang=en")
    expect(page.get_by_test_id("header-model")).not_to_contain_text("This project")


def test_review_a_finding(server, page: Page):
    import httpx

    pid = _create_latex_project(server)
    httpx.put(
        f"{server}/api/projects/{pid}/settings", json={"model": "demo", "offline": True}
    ).raise_for_status()
    httpx.post(f"{server}/api/projects/{pid}/runs", json={}).raise_for_status()
    for _ in range(300):
        if httpx.get(f"{server}/api/projects/{pid}/runs/current").json().get("state") != "running":
            break
        time.sleep(0.2)
    page.goto(f"{server}/projects/{pid}/findings?lang=en")
    items = page.get_by_test_id("findings-list").locator("li")
    expect(items.first).to_be_visible()
    n = items.count()
    assert n > 1
    first = items.first.inner_text()
    page.get_by_test_id("review-add-note").click()
    page.get_by_test_id("review-note").fill("checked the table; the source agrees")
    page.get_by_test_id("review-dismissed").click()
    expect(items).to_have_count(n - 1)  # dismissed findings leave the list
    expect(page.get_by_test_id("review-box")).to_have_attribute("data-status", "open")
    page.get_by_test_id("show-dismissed").click()
    expect(items).to_have_count(n)
    expect(page.get_by_test_id("review-chip")).to_have_text("Dismissed")
    page.reload()  # kept on the server
    page.get_by_test_id("show-dismissed").click()
    items.filter(has_text=first.splitlines()[-2]).first.click()
    expect(page.get_by_test_id("review-box")).to_have_attribute("data-status", "dismissed")
    expect(page.get_by_test_id("review-note")).to_have_value("checked the table; the source agrees")


def test_set_a_verdict_see_it_in_claims_and_report_then_undo(server, page: Page):
    import httpx

    pid = _create_latex_project(server)
    httpx.put(
        f"{server}/api/projects/{pid}/settings", json={"model": "demo", "offline": True}
    ).raise_for_status()
    httpx.post(f"{server}/api/projects/{pid}/runs", json={}).raise_for_status()
    for _ in range(300):
        if httpx.get(f"{server}/api/projects/{pid}/runs/current").json().get("state") != "running":
            break
        time.sleep(0.2)
    page.goto(f"{server}/projects/{pid}/findings?lang=en&all=1")
    page.get_by_test_id("findings-search").fill("2.1 hours")
    items = page.get_by_test_id("findings-list").locator("li button")
    items.first.click()
    picker = page.get_by_test_id("verdict-picker")
    expect(picker).to_have_attribute("data-scope", "claim")  # a check against the manuscript
    page.get_by_test_id("verdict-false").click()
    expect(picker).to_have_attribute("data-label", "false")
    expect(page.get_by_test_id("yours-chip").first).to_be_visible()
    expect(page.get_by_test_id("finding-detail")).to_contain_text("your verdict: False · model:")

    # the Claims tab lists it under "Your verdicts"
    page.get_by_test_id("tab-claims").click()
    page.get_by_test_id("claims-mine").click()
    rows = page.get_by_test_id("claim-row")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("2.1 hours")
    expect(rows.first).to_have_attribute("data-source", "human")
    expect(rows.first.get_by_test_id("claim-yours")).to_contain_text("False")

    # the report files were rewritten (no new check): JSON and Markdown agree with the UI
    rep = httpx.get(f"{server}/api/projects/{pid}/report.json").json()
    mine = [c for c in rep["claims"] if c["human"]]
    assert len(mine) == 1 and mine[0]["human"]["label"] == "false"
    assert "## Your verdicts" in httpx.get(f"{server}/api/projects/{pid}/report.md").text

    # change it, then Undo from the toast
    rows.first.locator("button").first.click()
    detail = page.get_by_test_id("claim-detail")
    detail.get_by_test_id("verdict-partly").click()
    expect(detail.get_by_test_id("verdict-picker")).to_have_attribute("data-label", "partly")
    page.get_by_role("button", name="Undo").first.click()
    expect(detail.get_by_test_id("verdict-picker")).to_have_attribute("data-label", "false")
    detail.get_by_test_id("verdict-clear").click()
    expect(rows).to_have_count(0)
    rep = httpx.get(f"{server}/api/projects/{pid}/report.json").json()
    assert not [c for c in rep["claims"] if c["human"]]


def test_dependency_links_confirm_reject_add_and_reload(server, page: Page):
    import httpx

    pid = _create_latex_project(server)
    httpx.put(
        f"{server}/api/projects/{pid}/settings", json={"model": "demo", "offline": True}
    ).raise_for_status()
    httpx.post(f"{server}/api/projects/{pid}/runs", json={}).raise_for_status()
    for _ in range(300):
        if httpx.get(f"{server}/api/projects/{pid}/runs/current").json().get("state") != "running":
            break
        time.sleep(0.2)
    page.goto(f"{server}/projects/{pid}/claims?lang=en")
    page.get_by_test_id("claims-search").fill("compact model reaches 91.2")
    row = page.get_by_test_id("claim-row").first
    row.locator("button").first.click()
    panel = page.get_by_test_id("claim-detail").get_by_test_id("dependency-panel")
    relies = panel.get_by_test_id("relies-on").get_by_test_id("link-row")
    # the demo model is not trusted: links from its checks and from cues are only suggested
    expect(relies.first).to_have_attribute("data-status", "suggested")
    ours = relies.filter(has_text="Ours | 91.2")
    base = relies.filter(has_text="Baseline | 88.0")
    expect(ours).to_have_count(1)
    expect(base).to_have_count(1)
    ours.get_by_test_id("link-confirm").click()
    expect(ours).to_have_attribute("data-status", "active")
    expect(ours).to_have_attribute("data-origin", "human")
    base.get_by_test_id("link-reject").click()
    expect(base).to_have_count(0)
    expect(panel.get_by_test_id("links-rejected-toggle")).to_contain_text("1 link you rejected")

    # add a premise by hand: pick another claim
    panel.get_by_test_id("link-add-open").click()
    panel.get_by_test_id("link-add-search").fill("2.1 hours")
    panel.get_by_test_id("link-add-option").first.click()
    panel.get_by_test_id("link-add-submit").click()
    added = relies.filter(has_text="2.1 hours")
    expect(added).to_have_attribute("data-status", "active")
    expect(added).to_have_attribute("data-kind", "derives")

    # the report files agree with the panel
    rep = httpx.get(f"{server}/api/projects/{pid}/report.json").json()
    states = {
        (x["premise_at"]["text"][:4], x["status"])
        for x in rep["links"]
        if "91.2%" in x["dependent_at"]["text"]
    }
    assert ("Ours", "active") in states and ("Base", "rejected") in states
    assert "## Dependencies" in httpx.get(f"{server}/api/projects/{pid}/report.md").text

    # after a new detection and a reload, the reject and the additions persist
    httpx.post(f"{server}/api/projects/{pid}/links/detect", json={}).raise_for_status()
    page.reload()
    panel = page.get_by_test_id("claim-detail").get_by_test_id("dependency-panel")
    relies = panel.get_by_test_id("relies-on").get_by_test_id("link-row")
    expect(relies.filter(has_text="Ours | 91.2")).to_have_attribute("data-status", "active")
    expect(relies.filter(has_text="Baseline | 88.0")).to_have_count(0)
    expect(relies.filter(has_text="2.1 hours")).to_have_attribute("data-status", "active")
    panel.get_by_test_id("links-rejected-toggle").click()
    expect(panel.get_by_test_id("rejected-links").get_by_test_id("link-row")).to_have_count(1)

    # the Graph page has a dependency layer
    page.goto(f"{server}/projects/{pid}/graph?lang=en")
    expect(page.get_by_test_id("graph-deps")).to_be_visible()


class _LinkChecker:
    """A fake model for the blind link checks: the sentence about 91.2% rests on the "Ours" row
    of the table; nothing else rests on anything."""

    def __init__(self, model: str) -> None:
        self.model = model

    async def ask(self, messages, max_tokens=2000):
        import json

        out, n, a = [], 0, ""
        lines = messages[-1]["content"].splitlines()
        for i, ln in enumerate(lines):
            if ln.startswith("ITEM "):
                n = int(ln[5:])
            elif ln.startswith("Statement A "):
                a = lines[i + 1].strip()
            elif ln.startswith("Statement B "):
                b = lines[i + 1].strip()
                rel, kind, why = "none", None, "They report different things."
                if a.startswith("Our compact model reaches 91.2") and b.startswith("Ours |"):
                    rel, kind, why = "A_rests_on_B", "restates", "Both give 91.2 for our model."
                elif b.startswith("Our compact model reaches 91.2") and a.startswith("Ours |"):
                    rel, kind, why = "B_rests_on_A", "restates", "Both give 91.2 for our model."
                out.append({"item": n, "relation": rel, "kind": kind, "reason": why,
                            "confidence": "high"})  # fmt: skip
        return json.dumps({"items": out}), 0.0


def test_link_checks_verified_with_reasons_and_not_confirmed(server, page: Page, monkeypatch):
    import httpx

    pid = _checked_project(server)
    # these cover what the checks let cascade, not the default hold (auto_cascade = confirmed)
    httpx.put(f"{server}/api/projects/{pid}/settings", json={"links_auto_cascade": "checked"})
    monkeypatch.setattr("texclaim.check.make_verifier",
                        lambda s, api_key=None: _LinkChecker(s.model))  # fmt: skip
    # a model on the measured list: links its checks verify pass verdicts on
    r = httpx.post(f"{server}/api/projects/{pid}/links/verify",
                   json={"model": "cli:codex/gpt-6-luna"}, timeout=60)  # fmt: skip
    assert r.status_code == 200, r.text
    v = r.json()["verify"]
    assert v["verified"] >= 1 and v["rejected"] >= 1 and v["checks"] == 2 and not v["unmeasured"]
    # the demo model cannot check links
    assert httpx.post(f"{server}/api/projects/{pid}/links/verify", json={}).status_code == 400

    page.goto(f"{server}/projects/{pid}/claims?lang=en")
    page.get_by_test_id("claims-search").fill("compact model reaches 91.2")
    page.get_by_test_id("claim-row").first.locator("button").first.click()
    panel = page.get_by_test_id("claim-detail").get_by_test_id("dependency-panel")
    relies = panel.get_by_test_id("relies-on").get_by_test_id("link-row")
    ours = relies.filter(has_text="Ours | 91.2")
    expect(ours).to_have_attribute("data-status", "active")
    expect(ours).to_have_attribute("data-kind", "restates")
    expect(ours).to_contain_text("Says the same in other words")  # read from this side
    expect(ours).to_contain_text("passes verdicts on")
    checks = ours.get_by_test_id("link-checks")
    expect(checks).to_have_attribute("data-outcome", "verified")
    expect(checks).to_contain_text("Confirmed by 2 separate model checks")
    checks.get_by_test_id("link-checks-toggle").click()
    reasons = ours.get_by_test_id("link-check-reasons")
    expect(reasons.locator("li")).to_have_count(2)
    expect(reasons).to_contain_text("Check 1:")
    expect(reasons).to_contain_text("Both give 91.2 for our model.")
    expect(reasons).to_contain_text("cli:codex/gpt-6-luna")

    # the Baseline row was not confirmed by the checks: shown with the suggestions, dashed,
    # never struck through; the collapsed list holds only links a person rejected
    base = relies.filter(has_text="Baseline | 88.0")
    expect(base).to_have_count(1)
    expect(base).to_have_attribute("data-shown", "suggested")
    expect(base).to_have_class(re.compile("border-dashed"))
    expect(base.locator(".line-through")).to_have_count(0)
    expect(base).to_contain_text("Not confirmed by the model's checks")
    expect(base.get_by_test_id("link-checks")).to_have_attribute("data-outcome", "rejected")
    expect(panel.get_by_test_id("links-rejected-toggle")).to_have_count(0)
    base.get_by_test_id("link-confirm").click()
    expect(base).to_have_attribute("data-status", "active")
    expect(base).to_have_attribute("data-origin", "human")

    # the CLI-facing report agrees
    rep = httpx.get(f"{server}/api/projects/{pid}/report.json").json()
    link = next(x for x in rep["links"] if x["premise_at"]["text"].startswith("Ours | 91.2")
                and "91.2%" in x["dependent_at"]["text"])  # fmt: skip
    assert link["checks"]["outcome"] == "verified" and link["status"] == "active"
    assert "checked by 2 independent checks" in httpx.get(
        f"{server}/api/projects/{pid}/report.md").text  # fmt: skip

    # a model not on the measured list: the checks agree, but the link waits for the person
    r = httpx.post(f"{server}/api/projects/{pid}/links/verify", json={"model": "fake/links"},
                   timeout=60)  # fmt: skip
    assert r.status_code == 200 and r.json()["verify"]["unmeasured"] >= 1, r.text
    page.reload()
    panel = page.get_by_test_id("claim-detail").get_by_test_id("dependency-panel")
    ours = (
        panel.get_by_test_id("relies-on").get_by_test_id("link-row").filter(has_text="Ours | 91.2")
    )
    expect(ours).to_have_attribute("data-status", "suggested")
    expect(ours.get_by_test_id("link-checks")).to_contain_text("The checks agree; confirm to apply")


def test_kind_change_keeps_a_suggested_link_suggested(server, page: Page):
    import httpx

    pid = _checked_project(server)
    page.goto(f"{server}/projects/{pid}/claims?lang=en")
    page.get_by_test_id("claims-search").fill("compact model reaches 91.2")
    page.get_by_test_id("claim-row").first.locator("button").first.click()
    panel = page.get_by_test_id("claim-detail").get_by_test_id("dependency-panel")
    ours = (
        panel.get_by_test_id("relies-on").get_by_test_id("link-row").filter(has_text="Ours | 91.2")
    )
    expect(ours).to_have_attribute("data-status", "suggested")
    expect(ours.get_by_test_id("link-checks")).to_contain_text("Not checked by a model yet")
    ours.get_by_role("combobox", name="Kind of link").click()
    page.get_by_role("option", name="Repeats").click()
    expect(ours).to_have_attribute("data-kind", "repeats")
    expect(ours).to_have_attribute("data-status", "suggested")
    expect(ours).to_contain_text("Repeats it word for word")
    expect(ours).to_contain_text("kind set by you")
    rep = httpx.get(f"{server}/api/projects/{pid}/links").json()
    link = next(x for x in rep["links"] if x["premise_at"]["text"].startswith("Ours | 91.2")
                and "91.2%" in x["dependent_at"]["text"])  # fmt: skip
    assert link["status"] == "suggested" and link["kind"] == "repeats"
    # confirming is a separate action
    ours.get_by_test_id("link-confirm").click()
    expect(ours).to_have_attribute("data-status", "active")
    expect(ours).to_have_attribute("data-kind", "repeats")


def test_false_verdict_shows_what_may_rest_on_it(server, page: Page):
    import httpx

    pid = _checked_project(server)
    httpx.put(f"{server}/api/projects/{pid}/settings",
              json={"cascade_recheck": "never"}).raise_for_status()  # fmt: skip
    links = httpx.get(f"{server}/api/projects/{pid}/links").json()["links"]
    link = next(x for x in links if x["premise_at"]["text"].startswith("Ours | 91.2")
                and "91.2%" in x["dependent_at"]["text"])  # fmt: skip
    assert link["status"] == "suggested"
    page.goto(f"{server}/projects/{pid}/claims?lang=en&c={link['premise']}")
    detail = page.get_by_test_id("claim-detail")
    # the preview already says it
    detail.get_by_test_id("verdict-false").hover()
    expect(detail.get_by_test_id("may-rest")).to_contain_text("may rest on this")
    detail.get_by_test_id("verdict-false").click()
    expect(detail.get_by_test_id("verdict-picker")).to_have_attribute("data-label", "false")
    result = detail.get_by_test_id("verdict-result")
    expect(result).to_contain_text("more may rest on this; they are not affected until you "
                                   "confirm the link")  # fmt: skip
    result.get_by_test_id("may-rest-review").click()
    item = result.locator(f"[data-testid='may-rest-item'][data-key='{link['dependent']}']")
    expect(item).to_contain_text("91.2")
    item.get_by_test_id("may-rest-confirm").click()
    expect(item.get_by_test_id("may-rest-confirmed")).to_be_visible()
    links = httpx.get(f"{server}/api/projects/{pid}/links").json()["links"]
    now = next(x for x in links if x["id"] == link["id"])
    assert now["status"] == "active" and now["origin"] == "human"
    claims = httpx.get(f"{server}/api/projects/{pid}/claims").json()["claims"]
    dep = next(c for c in claims if c["key"] == link["dependent"])
    assert dep["verdict_source"] == "cascade"  # confirmed: the False now passes on


def test_check_links_button_estimate_progress_outcome(server, page: Page, monkeypatch):
    import httpx

    pid = _checked_project(server)
    # these cover what the checks let cascade, not the default hold (auto_cascade = confirmed)
    httpx.put(f"{server}/api/projects/{pid}/settings", json={"links_auto_cascade": "checked"})
    # the demo model cannot check links
    page.goto(f"{server}/projects/{pid}/claims?lang=en")
    page.get_by_test_id("check-links").click()
    expect(page.get_by_test_id("check-links-no-model")).to_contain_text(
        "Choose a model in Settings to check links")  # fmt: skip
    calls = []

    def make(s, api_key=None):
        v = _LinkChecker(s.model)
        ask = v.ask

        async def counted(messages, max_tokens=2000):
            calls.append(1)
            return await ask(messages, max_tokens)

        v.ask = counted
        return v

    monkeypatch.setattr("texclaim.check.make_verifier", make)
    httpx.put(
        f"{server}/api/projects/{pid}/settings", json={"model": "cli:codex"}
    ).raise_for_status()  # another test cached Luna
    page.reload()
    page.get_by_test_id("check-links").click()
    est = page.get_by_test_id("check-links-estimate")
    expect(est).to_contain_text(
        re.compile(
            r"Check \d+ links with the model: \d+ requests?, "
            r"about 1 min, billed to your Codex subscription"
        )
    )
    n = int(est.get_attribute("data-calls") or "0")
    assert n >= 1
    page.get_by_test_id("check-links-start").click()
    outcome = page.get_by_test_id("check-links-outcome")
    expect(outcome).to_contain_text("Links checked:", timeout=20000)
    expect(outcome).to_have_attribute("data-calls", str(n))
    assert len(calls) == n
    log = httpx.get(f"{server}/api/projects/{pid}/runs/current").json()["log"]
    # batch events count the check requests; model links (detect = auto) are the rest
    ml = (httpx.get(f"{server}/api/projects/{pid}/links/estimate").json().get("model_links")
          or {})  # fmt: skip
    assert ml.get("calls", 0) == 0  # now cached
    assert 1 <= [e for e in log if e["type"] == "batch"][-1]["done"] <= n
    # the link the checks verified now passes verdicts on
    page.get_by_test_id("claims-search").fill("compact model reaches 91.2")
    page.get_by_test_id("claim-row").first.locator("button").first.click()
    relies = page.get_by_test_id("claim-detail").get_by_test_id("relies-on")
    expect(relies.get_by_test_id("link-row").filter(has_text="Ours | 91.2")).to_have_attribute(
        "data-status", "active")  # fmt: skip
    # a second click: everything is cached, no model call
    page.get_by_test_id("check-links").click()
    expect(page.get_by_test_id("check-links-estimate")).to_contain_text("already checked")
    page.get_by_test_id("check-links-start").click()
    expect(page.get_by_test_id("check-links-outcome")).to_have_attribute("data-calls", "0",
                                                                         timeout=20000)  # fmt: skip
    assert len(calls) == n


def _checked_project(server: str) -> str:
    import httpx

    pid = _create_latex_project(server)
    httpx.put(
        f"{server}/api/projects/{pid}/settings", json={"model": "demo", "offline": True}
    ).raise_for_status()
    httpx.post(f"{server}/api/projects/{pid}/runs", json={}).raise_for_status()
    for _ in range(300):
        if httpx.get(f"{server}/api/projects/{pid}/runs/current").json().get("state") != "running":
            break
        time.sleep(0.2)
    return pid


def test_false_premise_cascades_with_preview_why_and_undo(server, page: Page):
    import httpx

    pid = _checked_project(server)
    claims = httpx.get(f"{server}/api/projects/{pid}/claims").json()["claims"]
    premise = next(c for c in claims if "2.1 hours" in c["text"])
    dependent = next(
        c for c in claims
        if c["effective_verdict"] == "SUPPORTED" and c["key"] != premise["key"]
        and c["origin"] != "cited"
    )  # fmt: skip
    httpx.put(f"{server}/api/projects/{pid}/links", json={
        "action": "add", "dependent": dependent["key"], "premise": premise["key"],
        "kind": "derives",
    }).raise_for_status()  # fmt: skip

    page.goto(f"{server}/projects/{pid}/claims?lang=en")
    page.get_by_test_id("claims-search").fill("2.1 hours")
    page.get_by_test_id("claim-row").first.locator("button").first.click()
    detail = page.get_by_test_id("claim-detail")
    # what-if: the count is shown before anything is saved
    detail.get_by_test_id("verdict-false").hover()
    preview = detail.get_by_test_id("verdict-preview")
    expect(preview).to_have_attribute("data-count", "1")
    expect(preview).to_contain_text("Will affect 1 claim")
    saved = httpx.get(f"{server}/api/projects/{pid}/claims").json()["claims"]
    assert not [c for c in saved if c["human"]]
    detail.get_by_test_id("verdict-false").click()
    expect(detail.get_by_test_id("verdict-picker")).to_have_attribute("data-label", "false")

    # the dependent shows an inherited (hatched) mark and the Why chain
    page.get_by_test_id("claims-search").fill("")
    page.get_by_test_id("claims-inherited").click()
    rows = page.get_by_test_id("claim-row")
    expect(rows).to_have_count(1)
    expect(rows.first).to_have_attribute("data-source", "cascade")
    expect(rows.first.get_by_test_id("claim-inherited")).to_be_visible()
    expect(rows.first.locator("[data-hatched='1']")).to_have_count(1)
    rows.first.locator("button").first.click()
    chain = page.get_by_test_id("claim-detail").get_by_test_id("cascade-chain")
    expect(chain.first).to_contain_text("(False, set by you)")
    expect(page.get_by_test_id("recheck-offer")).to_have_attribute("data-count", "1")

    # Undo restores everything
    page.get_by_role("button", name="Undo").first.click()
    expect(rows).to_have_count(0)
    rep = httpx.get(f"{server}/api/projects/{pid}/report.json").json()
    dep = next(c for c in rep["claims"] if c["key"] == dependent["key"])
    assert dep["effective_verdict"] == "SUPPORTED" and dep["verdict_source"] == "model"
    expect(page.get_by_test_id("recheck-offer")).to_have_count(0)


def test_watch_toggle_only_for_local_projects(server, page: Page, tmp_path):
    import httpx

    folder = tmp_path / "local"
    shutil.copytree(EXAMPLES / "latex", folder)
    pid = httpx.post(f"{server}/api/projects/local", json={"path": str(folder)}).json()["id"]
    page.goto(f"{server}/projects/{pid}/settings?lang=en")
    toggle = page.get_by_test_id("watch-toggle")
    expect(toggle).to_be_visible()
    toggle.click()
    state = page.get_by_test_id("watch-state")
    expect(state).to_have_attribute("data-state", "watching", timeout=10000)
    assert httpx.get(f"{server}/api/projects/{pid}/watch").json()["state"] == "watching"
    toggle.click()
    for _ in range(50):
        if httpx.get(f"{server}/api/projects/{pid}/watch").json()["state"] == "off":
            break
        time.sleep(0.1)
    assert httpx.get(f"{server}/api/projects/{pid}/watch").json()["state"] == "off"
    uploaded = _create_latex_project(server)
    page.goto(f"{server}/projects/{uploaded}/settings?lang=en")
    expect(page.get_by_test_id("internal-switch")).to_be_visible()
    expect(page.get_by_test_id("watch-toggle")).to_have_count(0)


def test_figure_finding_shows_thumbnail(server, page: Page):
    """A Markdown project with a figure: the figure finding shows the rendered thumbnail."""
    import httpx
    from PIL import Image, ImageDraw

    im = Image.new("RGB", (400, 300), "white")
    ImageDraw.Draw(im).line([(20, 280), (380, 20)], fill="red", width=4)
    png = io.BytesIO()
    im.save(png, format="PNG")
    md = (
        "# Results\n\nThe reward of the agent grows steadily over training, as Figure 1 shows."
        "\n\n![Reward of the agent over training steps.](reward.png){#fig:reward}\n"
    )
    r = httpx.post(f"{server}/api/projects", data={"name": "Figures"}, files=[
        ("files", ("paper.md", md.encode(), "text/markdown")),
        ("files", ("reward.png", png.getvalue(), "image/png")),
    ])  # fmt: skip
    r.raise_for_status()
    pid = r.json()["id"]
    httpx.put(f"{server}/api/projects/{pid}/settings", json={"model": "demo", "offline": True})
    httpx.post(f"{server}/api/projects/{pid}/runs", json={})
    for _ in range(150):
        if httpx.get(f"{server}/api/projects/{pid}/runs/current").json()["state"] != "running":
            break
        time.sleep(0.2)
    page.goto(f"{server}/projects/{pid}/findings?lang=en&all=1")
    page.get_by_test_id("origin-figures").click()
    items = page.get_by_test_id("findings-list").locator("li button")
    expect(items.first).to_contain_text("Figure 1")
    items.first.click()
    thumb = page.get_by_test_id("finding-detail").get_by_test_id("figure-thumb").first
    expect(thumb.locator("img")).to_be_visible()
    page.wait_for_function("() => [...document.querySelectorAll('[data-testid=figure-thumb] img')]"
                           ".some((i) => i.complete && i.naturalWidth > 0)")  # fmt: skip
    expect(thumb).to_contain_text("Reward of the agent")
    page.get_by_test_id("tab-document").click()
    expect(
        page.get_by_test_id("document-view").get_by_test_id("figure-thumb").first
    ).to_be_visible()


def test_dependencies_tab_chain_pane_and_confirm(server, page: Page):
    import httpx

    pid = _checked_project(server)
    links = httpx.get(f"{server}/api/projects/{pid}/links").json()["links"]
    link = next(x for x in links if x["premise_at"]["text"].startswith("Ours | 91.2")
                and "91.2%" in x["dependent_at"]["text"])  # fmt: skip
    assert link["status"] == "suggested"
    page.goto(f"{server}/projects/{pid}/dependencies?lang=en")
    nodes = page.get_by_test_id("dep-node")
    expect(nodes.first).to_be_visible()
    assert nodes.count() >= 2
    edge = page.locator(f"[data-testid='dep-edge'][data-id='{link['id']}']")
    expect(edge).to_have_attribute("data-shown", "suggested")
    expect(page.get_by_test_id("deps-legend")).to_contain_text(
        "Suggested: no effect until you confirm")  # fmt: skip
    expect(page.get_by_test_id("deps-pane-empty")).to_be_visible()

    def node(key):
        return page.locator(f"[data-testid='dep-node'][data-key='{key}']")

    # premises are drawn above the claims that rest on them
    assert node(link["premise"]).bounding_box()["y"] < node(link["dependent"]).bounding_box()["y"]

    # select the claim: its chain lights up, the rest dims, the side pane opens
    dep = node(link["dependent"])
    dep.click()
    expect(dep).to_have_attribute("data-state", "selected")
    expect(node(link["premise"])).to_have_attribute("data-state", "chain")
    expect(edge).to_have_attribute("data-chain", "1")
    pane = page.get_by_test_id("deps-pane")
    expect(pane).to_have_attribute("data-key", link["dependent"])
    expect(pane).to_contain_text("compact model reaches 91.2")
    expect(pane.get_by_test_id("verdict-picker")).to_be_visible()
    premises = {x["premise"] for x in links if x["dependent"] == link["dependent"]}
    chain = {link["dependent"]} | premises
    keys = nodes.evaluate_all("els => els.map(e => [e.dataset.key, e.dataset.state])")
    assert any(state == "dim" for key, state in keys if key not in chain) or len(keys) <= len(chain)

    # confirm the suggested link in the pane: the edge becomes solid (passes verdicts on)
    ours = (
        pane.get_by_test_id("relies-on").get_by_test_id("link-row").filter(has_text="Ours | 91.2")
    )
    ours.get_by_test_id("link-confirm").click()
    expect(ours).to_have_attribute("data-status", "active")
    expect(edge).to_have_attribute("data-shown", "active")
    expect(dep).to_have_attribute("data-state", "selected")  # the selection survives the refresh

    # keyboard: up goes to a statement it rests on, Escape clears
    dep.focus()
    page.keyboard.press("ArrowUp")
    expect(pane).not_to_have_attribute("data-key", link["dependent"])
    assert pane.get_attribute("data-key") in premises
    page.keyboard.press("Escape")
    expect(page.get_by_test_id("deps-pane-empty")).to_be_visible()

    # all claims, and the search box
    page.get_by_test_id("deps-scope-all").click()
    claims = httpx.get(f"{server}/api/projects/{pid}/claims").json()["claims"]
    expect(nodes).to_have_count(len(claims))
    page.get_by_test_id("deps-search").fill("compact model reaches 91.2")
    expect(page.locator("[data-testid='dep-node'][data-match='1']")).to_have_count(1)
    page.get_by_test_id("deps-search").press("Enter")
    expect(pane).to_have_attribute("data-key", link["dependent"])


def _wait_run(base: str, pid: str) -> None:
    import httpx

    for _ in range(300):
        if httpx.get(f"{base}/api/projects/{pid}/runs/current").json().get("state") != "running":
            return
        time.sleep(0.2)


def test_html_article_and_txt_memo_with_profiles(server, page: Page, tmp_path):
    import httpx

    # an HTML article uploaded through the dialog: decided as news on the first check
    page.goto(server + "/?lang=en")
    page.get_by_test_id("new-project").click()
    page.get_by_label("Project name").fill("Bike news")
    page.get_by_test_id("file-input").set_input_files([str(EXAMPLES / "news_en" / "article.html")])
    page.get_by_test_id("create-project").click()
    expect(page).to_have_url(re.compile(r"/settings"))
    pid = page.url.split("/projects/")[1].split("/")[0]
    expect(page.get_by_test_id("profile-state")).to_have_text("Decided on the first check")
    httpx.put(f"{server}/api/projects/{pid}/settings", json={"model": "demo", "offline": True})
    httpx.post(f"{server}/api/projects/{pid}/runs", json={}).raise_for_status()
    _wait_run(server, pid)
    page.goto(f"{server}/projects/{pid}/settings?lang=en")
    expect(page.get_by_test_id("profile-state")).to_contain_text("an HTML article")
    expect(page.get_by_role("combobox", name="Document profile")).to_contain_text("News article")
    expect(page.get_by_test_id("claim-types")).to_be_visible()
    page.goto(f"{server}/projects/{pid}/document?lang=en")
    view = page.get_by_test_id("document-view")
    expect(view).to_contain_text("Riverside's shared bike scheme")
    expect(view).not_to_contain_text("Sign up for our morning newsletter")
    expect(page.locator("main")).to_contain_text("Supported")  # the general labels

    # a TXT memo: the person chooses the compliance profile; verdicts get its labels
    memo = tmp_path / "retention_policy.txt"
    shutil.copy(EXAMPLES / "policy_en" / "retention_policy.txt", memo)
    page.goto(server + "/?lang=en")
    page.get_by_test_id("new-project").click()
    page.get_by_test_id("file-input").set_input_files([str(memo)])
    page.get_by_test_id("create-project").click()
    expect(page).to_have_url(re.compile(r"/settings"))
    pid2 = page.url.split("/projects/")[1].split("/")[0]
    page.get_by_role("combobox", name="Document profile").click()
    page.get_by_role("option", name=re.compile("^Policy or compliance")).click()
    expect(page.get_by_test_id("profile-state")).to_have_text("Chosen by you")
    expect(page.get_by_test_id("save-settings")).to_contain_text("Saved")
    assert httpx.get(f"{server}/api/projects/{pid2}").json()["settings"]["profile"] == "compliance"
    httpx.put(f"{server}/api/projects/{pid2}/settings",
              json={"profile": "compliance", "model": "demo", "offline": True})  # fmt: skip
    httpx.post(f"{server}/api/projects/{pid2}/runs", json={}).raise_for_status()
    _wait_run(server, pid2)
    assert httpx.get(f"{server}/api/projects/{pid2}/profile").json()["label_set"] == "compliance"
    page.goto(f"{server}/projects/{pid2}/document?lang=en")
    main = page.locator("main")
    expect(main).to_contain_text("Compliant")
    expect(main).to_contain_text("Gap (no evidence)")
    expect(main).not_to_contain_text("Supported")
    # the verdict picker speaks the profile too, without "Can't tell"
    page.goto(f"{server}/projects/{pid2}/findings?lang=en&all=1")
    page.get_by_test_id("findings-list").locator("li button").first.click()
    picker = page.get_by_test_id("verdict-picker")
    expect(picker.get_by_test_id("verdict-true")).to_have_text("Compliant")
    expect(picker.get_by_test_id("verdict-not-supported")).to_have_text("Gap (no evidence)")
    expect(picker.get_by_test_id("verdict-cant-tell")).to_have_count(0)


def test_contract_checked_against_the_reference_document(server, page: Page, tmp_path):
    """Phase 26b: "Check everything against this document", a deterministic document check (a
    clause that does not exist) and the Word copy with comments."""
    import httpx

    page.goto(server + "/?lang=en")
    page.get_by_test_id("new-project").click()
    page.get_by_label("Project name").fill("Hosting memo")
    ex = EXAMPLES / "contract_en"
    page.get_by_test_id("file-input").set_input_files(
        [str(ex / "memo.docx"), str(ex / "contract.pdf")]
    )
    page.get_by_test_id("create-project").click()
    expect(page).to_have_url(re.compile(r"/settings"))
    pid = page.url.split("/projects/")[1].split("/")[0]
    httpx.put(f"{server}/api/projects/{pid}/settings", json={"model": "demo", "offline": True})
    page.goto(f"{server}/projects/{pid}?lang=en")
    box = page.get_by_test_id("reference-doc")
    expect(box.get_by_test_id("against-file")).to_contain_text("contract.pdf")
    box.get_by_test_id("against-run").click()
    expect(box.get_by_test_id("against-current")).to_contain_text("contract.pdf")
    _wait_run(server, pid)
    page.goto(f"{server}/projects/{pid}?lang=en")
    checks = page.get_by_test_id("doc-checks")
    expect(checks.get_by_test_id("doc-check-CLAUSE_NOT_FOUND")).to_contain_text("11.2")
    with page.expect_download() as dl:
        page.get_by_test_id("download-comments-docx").click()
    path = tmp_path / "comments.docx"
    dl.value.save_as(path)
    assert dl.value.suggested_filename == "memo_texclaim_comments.docx"
    import zipfile

    with zipfile.ZipFile(path) as z:
        assert "11.2" in z.read("word/comments.xml").decode()


def test_folder_of_documents_index_check_view_and_matrix(server, page: Page, tmp_path):
    """Phase 27: attach a folder in Settings, index it from Sources (progress and coverage), run a
    check with the demo model, open a document's per-document view, download the evidence
    matrix."""
    import httpx

    from fixtures.make_pdfs import make_pdf, make_scanned_pdf

    paper = tmp_path / "policy"
    ev = paper / "evidence"
    ev.mkdir(parents=True)
    (paper / "policy.md").write_text(
        "# Security policy\n\nBackups are tested every quarter by the IT team.\n\n"
        "Encryption coverage was 87 percent of laptops in the 2023 audit.\n",
        encoding="utf-8",
    )
    (ev / "backup-test-2024Q1.txt").write_text(
        "Backup restore test, Q1 2024. The IT team restored the finance database from backup "
        "on 14 March 2024. The test succeeded.\n", encoding="utf-8")  # fmt: skip
    (ev / "audit-2023-v1.pdf").write_bytes(make_pdf(["Audit 2023 draft. Encryption coverage "
                                                     "was 61 percent of laptops."]))  # fmt: skip
    (ev / "audit-2023-v2.pdf").write_bytes(make_pdf(["Audit 2023. Encryption coverage was 87 "
                                                     "percent of laptops."]))  # fmt: skip
    (ev / "scan.pdf").write_bytes(make_scanned_pdf(1))
    for i in range(30):  # enough files for several progress events
        (ev / f"note-{i:02d}.txt").write_text(f"Unrelated note {i} about the canteen menu.")
    pid = httpx.post(f"{server}/api/projects/local", json={"path": str(paper)}).json()["id"]
    httpx.put(f"{server}/api/projects/{pid}/settings",
              json={"model": "demo", "offline": True, "profile": "compliance"})  # fmt: skip

    page.goto(f"{server}/projects/{pid}/settings?lang=en")
    page.get_by_test_id("folder-path").fill("evidence")
    page.get_by_test_id("folder-add").click()
    expect(page.get_by_test_id("folder-settings")).to_contain_text("evidence")
    expect(page.get_by_test_id("save-settings")).to_contain_text("Saved")
    assert httpx.get(f"{server}/api/projects/{pid}").json()["settings"]["corpus_folders"] == [
        {"path": "evidence", "privacy": "public"}
    ]

    page.goto(f"{server}/projects/{pid}/sources?lang=en")
    panel = page.get_by_test_id("folder-panel")
    expect(panel).to_contain_text("not indexed yet")
    panel.get_by_test_id("index-folders").click()
    expect(panel.get_by_test_id("folder-coverage")).to_contain_text(
        "1 of 34 documents could not be read", timeout=30_000
    )
    expect(panel.get_by_test_id("index-location")).to_contain_text("text extracted")
    events = httpx.get(f"{server}/api/projects/{pid}/runs/current").json()["log"]
    assert any(e["type"] == "index" for e in events)
    expect(panel.get_by_test_id("doc-evidence/audit-2023-v1.pdf")).to_contain_text("superseded")
    panel.get_by_test_id("folder-unreadable").locator("summary").click()
    expect(panel.get_by_test_id("folder-unreadable")).to_contain_text("scan.pdf")

    httpx.post(f"{server}/api/projects/{pid}/runs", json={}).raise_for_status()
    _wait_run(server, pid)
    page.goto(f"{server}/projects/{pid}/sources?lang=en")
    panel = page.get_by_test_id("folder-panel")
    rep = httpx.get(f"{server}/api/projects/{pid}/report").json()
    consulted = rep["corpus"]["documents"][0]["ref"]  # a document a (demo) check quoted
    quote = next(q["text"] for u in rep["units"] for q in u["quotes"]
                 if (q.get("doc") or {}).get("ref") == consulted)  # fmt: skip
    panel.get_by_test_id(f"view-doc-{consulted}").click()
    view = page.get_by_test_id("document-view")
    expect(view).to_contain_text("quote this document")
    expect(view).to_contain_text(" ".join(quote.split())[:40])
    page.keyboard.press("Escape")

    page.goto(f"{server}/projects/{pid}?lang=en")
    with page.expect_download() as dl:
        page.get_by_test_id("download-matrix").click()
    path = tmp_path / "matrix.xlsx"
    dl.value.save_as(path)
    assert dl.value.suggested_filename.endswith("_evidence_matrix.xlsx")
    with zipfile.ZipFile(path) as z:
        assert consulted in z.read("xl/worksheets/sheet1.xml").decode()


def test_statistics_table_lookup_with_cell_provenance(server, page: Page, tmp_path):
    """Phase 27b: the statistics example (Spanish brief, INE-style CSV/XLSX/PC-Axis tables in a
    folder) checked with the demo model: a figure looked up in a table, decided in code, with
    the file and cell it came from."""
    import shutil

    import httpx

    paper = tmp_path / "statistics_es"
    shutil.copytree(EXAMPLES / "statistics_es", paper,
                    ignore=shutil.ignore_patterns(".texclaim", "texclaim_report.*"))  # fmt: skip
    pid = httpx.post(f"{server}/api/projects/local", json={"path": str(paper)}).json()["id"]
    httpx.put(f"{server}/api/projects/{pid}/settings", json={
        "model": "demo", "offline": True, "profile": "statistics", "screening": "none",
        "corpus_folders": [{"path": "datos"}]}).raise_for_status()  # fmt: skip
    httpx.post(f"{server}/api/projects/{pid}/runs", json={}).raise_for_status()
    _wait_run(server, pid)
    rep = httpx.get(f"{server}/api/projects/{pid}/report").json()
    unit = next(u for u in rep["units"] if u["origin"] == "table" and "16,75" in u["claim_text"])
    assert unit["verdict"] == "CONTRADICTED"

    page.goto(f"{server}/projects/{pid}/findings?lang=en&all=1")
    items = page.get_by_test_id("findings-list").locator("li button")
    items.filter(has_text="16,75").first.click()
    detail = page.get_by_test_id("finding-detail")
    lookup = detail.get_by_test_id("table-lookup")
    expect(lookup.get_by_test_id("table-cell").first).to_have_text("epa_tasa_paro_ccaa!D8")
    expect(lookup).to_contain_text("15,75")
    expect(lookup).to_contain_text("epa_tasa_paro_ccaa.csv")
    expect(lookup).to_contain_text("does not match")
    expect(detail.get_by_test_id("what-is-wrong")).to_contain_text("15,75")


def test_news_quotes_wrong_speaker_and_attribution_map(server, page: Page, tmp_path):
    """Phase 28: the news example with its transcripts (a folder) and the demo model: a quote by
    the wrong speaker, decided in code, with the transcript timestamp and excerpt; then an
    attribution mapped and a speaker label named in Sources → Attributions."""
    import shutil

    import httpx

    paper = tmp_path / "news_en"
    shutil.copytree(EXAMPLES / "news_en", paper,
                    ignore=shutil.ignore_patterns(".texclaim", "texclaim_report.*"))  # fmt: skip
    pid = httpx.post(f"{server}/api/projects/local", json={"path": str(paper)}).json()["id"]
    httpx.put(f"{server}/api/projects/{pid}/settings", json={
        "model": "demo", "offline": True, "web_fetch": "off",
        "corpus_folders": [{"path": "sources"}]}).raise_for_status()  # fmt: skip
    httpx.post(f"{server}/api/projects/{pid}/runs", json={}).raise_for_status()
    _wait_run(server, pid)

    page.goto(f"{server}/projects/{pid}/findings?lang=en")
    items = page.get_by_test_id("findings-list").locator("li button")
    items.filter(has_text="safe enough for children").first.click()
    detail = page.get_by_test_id("finding-detail")
    check = detail.get_by_test_id("quote-check")
    expect(check.get_by_test_id("quote-status")).to_have_text("said by someone else")
    expect(check.get_by_test_id("quote-where")).to_contain_text("00:02:09")
    expect(check.get_by_test_id("quote-where")).to_contain_text("Becker")
    expect(check.get_by_test_id("transcript-excerpt")).to_contain_text("[00:02:09]")

    page.goto(f"{server}/projects/{pid}/sources?lang=en")
    panel = page.get_by_test_id("attributions-panel")
    expect(panel.get_by_test_id("quotes-table")).to_contain_text("said by someone else")
    row = panel.get_by_test_id("attributions-table").locator("tr", has_text="Mayor Ferrer")
    row.get_by_role("combobox").click()
    page.get_by_role("option", name="No source (not checked against one)").click()
    expect(row.get_by_test_id("attribution-status")).to_contain_text("no source (your choice)")
    speaker = panel.get_by_test_id("speaker-Speaker 3")
    speaker.get_by_role("textbox").fill("Ana Ruiz")
    speaker.get_by_role("textbox").press("Enter")
    expect(speaker).to_contain_text("set by you")
    info = httpx.get(f"{server}/api/projects/{pid}/attributions").json()
    assert list(info["map"].values())[0]["target"] == "none"
    assert info["speaker_map"]["sources/press-conference-2026-11-28.txt"]["Speaker 3"] == "Ana Ruiz"


def test_multi_document_project_filter_and_contradiction(server, page: Page, tmp_path):
    """Phase 30: open the multi-document example (four pages of a water company's site) as a
    local folder, run with the demo model, see the documents, filter the findings by document,
    see a contradiction across pages with both locations, and the cross-document links in the
    Dependencies view."""
    import shutil

    import httpx

    paper = tmp_path / "multi_en"
    shutil.copytree(EXAMPLES / "multi_en", paper,
                    ignore=shutil.ignore_patterns(".texclaim", "texclaim_report.*"))  # fmt: skip
    created = httpx.post(f"{server}/api/projects/local", json={"path": str(paper)}).json()
    pid = created["id"]
    assert created["settings"]["documents"] == ["all"]
    httpx.put(f"{server}/api/projects/{pid}/settings",
              json={"model": "demo", "offline": True}).raise_for_status()  # fmt: skip
    httpx.post(f"{server}/api/projects/{pid}/runs", json={}).raise_for_status()
    _wait_run(server, pid)

    page.goto(f"{server}/projects/{pid}?lang=en")
    card = page.get_by_test_id("documents-card")
    expect(card).to_contain_text("tariffs-2026.md")
    expect(card.get_by_test_id("documents-contradictions")).to_contain_text("3 contradictions")
    card.get_by_test_id("document-row-news-2026-01.md").click()
    expect(page).to_have_url(re.compile(r"/findings\?doc=news-2026-01\.md"))
    contra = page.get_by_test_id("contradictions")
    expect(contra.get_by_test_id("contradiction")).to_have_count(2)
    first = contra.get_by_test_id("contradiction").filter(has_text="1.5 million")
    expect(first).to_contain_text("about-us.md:8")
    expect(first).to_contain_text("news-2026-01.md:5")
    expect(first.get_by_test_id("contradiction-detail")).to_contain_text("1.2 million")

    page.goto(f"{server}/projects/{pid}/findings?lang=en&all=1&doc=tariffs-2026.md")
    expect(page.get_by_test_id("contradictions").get_by_test_id("contradiction")).to_have_count(1)
    items = page.get_by_test_id("findings-list").locator("li button")
    expect(items.first).to_contain_text("tariffs-2026.md")
    for text in items.all_inner_texts():
        assert "tariffs-2026.md" in text
    page.get_by_test_id("document-filter").get_by_role("combobox").click()
    page.get_by_role("option", name="All documents").click()
    expect(page.get_by_test_id("contradictions").get_by_test_id("contradiction")).to_have_count(3)
    expect(page).not_to_have_url(re.compile(r"doc="))

    page.goto(f"{server}/projects/{pid}/dependencies?lang=en")
    page.get_by_test_id("deps-cross").click()
    expect(page.get_by_test_id("deps-cross-count")).to_contain_text("across documents")
    edges = page.locator('[data-testid="dep-edge"]')
    expect(edges.first).to_be_attached()
    assert edges.count() == page.locator('[data-testid="dep-edge"][data-cross="1"]').count()


def test_copy_buttons_over_plain_http(server, page: Page):
    """Opened as http://machine:8765 there is no navigator.clipboard: the copy buttons must still
    copy, also inside the plan history dialog (which keeps the focus to itself)."""
    import httpx

    pid = _create_latex_project(server)
    httpx.put(f"{server}/api/projects/{pid}/settings", json={"model": "demo", "offline": True})
    httpx.post(f"{server}/api/projects/{pid}/runs", json={})
    for _ in range(150):
        if httpx.get(f"{server}/api/projects/{pid}/runs/current").json()["state"] != "running":
            break
        time.sleep(0.2)
    r = httpx.post(f"{server}/api/projects/{pid}/fixplan", json={"no_model": True})
    r.raise_for_status()
    plan = r.json()["plan"]
    page.add_init_script(
        "Object.defineProperty(window, 'isSecureContext', {value: false});"
        "Object.defineProperty(navigator, 'clipboard', {value: undefined});"
    )

    def pasted() -> str:
        page.evaluate(
            "() => { const a = document.createElement('textarea'); a.id = 'paste-here';"
            " document.body.appendChild(a); a.focus(); }"
        )
        page.keyboard.press("ControlOrMeta+v")
        return page.evaluate(
            "() => { const a = document.getElementById('paste-here'); const v = a.value;"
            " a.remove(); return v; }"
        )

    page.goto(f"{server}/projects/{pid}/fixplan?lang=en")
    page.get_by_role("button", name="Copy command").first.click()
    expect(page.get_by_text("Command copied")).to_be_visible()
    assert pasted().startswith("cd ")
    page.get_by_test_id("fix-past-row").first.click()
    page.get_by_test_id("fix-past-copy").click()
    expect(page.get_by_text("Prompt copied")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_test_id("fix-past-dialog")).to_have_count(0)
    assert pasted() == plan

    page.goto(f"{server}/projects/{pid}/findings?lang=en&all=1")
    items = page.get_by_test_id("findings-list").locator("li button")
    expect(items.first).to_be_visible()
    copy_fix = page.get_by_role("button", name="Copy fix")
    for i in range(items.count()):
        items.nth(i).click()
        page.wait_for_timeout(100)
        if copy_fix.count():
            break
    copy_fix.first.click()
    expect(page.get_by_text("Copied", exact=True)).to_be_visible()
    assert pasted().strip()
