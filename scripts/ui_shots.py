"""Screenshot every screen of the web app with a checked example project (demo model, offline).

    python scripts/ui_shots.py OUT_DIR [--dark] [--lang en|es] [--width 1440]

Starts a throwaway server with temporary cache, config and data folders, so the real keys and
projects are never touched. For looking at the UI by hand while designing it.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tests" / "e2e"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--dark", action="store_true")
    ap.add_argument("--lang", default="en")
    ap.add_argument("--width", type=int, default=1440)
    ap.add_argument("--only", default="", help="comma-separated screen names")
    ap.add_argument("--folder", type=Path, help="open this checked paper folder instead")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)

    tmp = Path(tempfile.mkdtemp(prefix="texclaim-shots-"))
    os.environ.update(
        TEXCLAIM_CACHE_DIR=str(tmp / "cache"),
        TEXCLAIM_CONFIG_DIR=str(tmp / "config"),
        TEXCLAIM_NO_DOTENV="1",
        TEXCLAIM_ENV_FILE=str(tmp / "test.env"),
    )
    os.environ.pop("TEXCLAIM_MODEL", None)

    import httpx
    import uvicorn
    from playwright.sync_api import sync_playwright
    from test_ui import _create_latex_project, _free_port

    from texclaim.web.app import create_app
    from texclaim.web.projects import ProjectStore

    port = _free_port()
    srv = uvicorn.Server(
        uvicorn.Config(
            create_app(ProjectStore(tmp / "data")), host="127.0.0.1", port=port, log_level="warning"
        )
    )
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started:
        time.sleep(0.05)
    base = f"http://127.0.0.1:{port}"

    if a.folder:  # an existing paper folder with its texclaim_report.json
        r = httpx.post(f"{base}/api/projects/local", json={"path": str(a.folder.resolve())})
        r.raise_for_status()
        pid = r.json()["id"]
    else:
        pid = _create_latex_project(base)
        httpx.put(
            f"{base}/api/projects/{pid}/settings", json={"model": "demo", "offline": True}
        ).raise_for_status()
        httpx.post(f"{base}/api/projects/{pid}/runs", json={}).raise_for_status()
        for _ in range(600):
            state = httpx.get(f"{base}/api/projects/{pid}/runs/current").json().get("state")
            if state != "running":
                break
            time.sleep(0.2)

    screens = {
        "home": "/",
        "global-settings": "/settings",
        "help": "/help",
        "overview": f"/projects/{pid}",
        "run": f"/projects/{pid}/run",
        "findings": f"/projects/{pid}/findings",
        "document": f"/projects/{pid}/document",
        "sources": f"/projects/{pid}/sources",
        "graph": f"/projects/{pid}/graph",
        "settings": f"/projects/{pid}/settings",
    }
    only = {s for s in a.only.split(",") if s}
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(
            viewport={"width": a.width, "height": 900}, color_scheme="dark" if a.dark else "light"
        )
        page = ctx.new_page()
        for name, path in screens.items():
            if only and name not in only:
                continue
            page.goto(f"{base}{path}?lang={a.lang}")
            page.wait_for_load_state("networkidle")
            if name == "findings":
                items = page.get_by_test_id("findings-list").locator("li button")
                if items.count():
                    items.first.click()
                    page.wait_for_timeout(1500)
            page.wait_for_timeout(400)
            page.screenshot(path=str(a.out / f"{name}.png"), full_page=True)
            print(a.out / f"{name}.png")
        b.close()
    srv.should_exit = True


if __name__ == "__main__":
    main()
