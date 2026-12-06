"""Watch mode: re-check when files change (PLAN_V4 §15.1).

Standard-library polling of the manuscript, `.bib`, figure and source files (modification time
and size), debounced: a run starts `DEBOUNCE` seconds after the last change. Each run is an
ordinary incremental check, so only changed units and the statements resting on edited text are
sent to the model. Who made the edit (a person or an agent) makes no difference.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

DEBOUNCE = 5.0
POLL = 1.0
WATCHED = {
    ".tex", ".bib", ".bbl", ".sty", ".cls", ".md", ".markdown", ".docx", ".txt",
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".eps", ".pdf", ".csv", ".tsv", ".json", ".yaml",
    ".yml", ".toml", ".dot", ".mmd",
}  # fmt: skip
SKIP_DIRS = {".texclaim", ".git", ".hg", ".svn", "node_modules", "sources_export", "__pycache__"}
SKIP_FILES = {"texclaim_report.md", "texclaim_report.json", "texclaim_report.html",
              "texclaim_report.docx", "texclaim_corrections.bib"}  # fmt: skip

Snapshot = dict[str, tuple[int, int]]


def snapshot(folder: Path) -> Snapshot:
    """(mtime_ns, size) of every watched file under `folder`. A compiled PDF next to a .tex
    of the same name and texclaim's own outputs are left out."""
    out: Snapshot = {}
    stems = set()
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for f in files:
            if f.endswith(".tex"):
                stems.add(os.path.join(root, f[:-4]))
        for f in sorted(files):
            if f in SKIP_FILES or f.startswith(".") or f.endswith("_texclaim.pdf"):
                continue
            ext = os.path.splitext(f)[1].lower()
            if ext not in WATCHED:
                continue
            path = os.path.join(root, f)
            if ext == ".pdf" and path[:-4] in stems:
                continue
            try:
                st = os.stat(path)
            except OSError:
                continue
            out[os.path.relpath(path, folder)] = (st.st_mtime_ns, st.st_size)
    return out


def changed(before: Snapshot, after: Snapshot) -> list[str]:
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


def wait_for_change(
    folder: Path,
    before: Snapshot,
    *,
    debounce: float = DEBOUNCE,
    poll: float = POLL,
    stop: threading.Event | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[Snapshot, list[str]] | None:
    """Block until files changed and then stayed quiet for `debounce` seconds. Returns the new
    snapshot and the changed paths, or None when `stop` is set."""
    current = before
    last_change: float | None = None
    while not (stop and stop.is_set()):
        sleep(poll)
        now = snapshot(folder)
        if now != current:
            current, last_change = now, clock()
            continue
        if last_change is not None and clock() - last_change >= debounce:
            return current, changed(before, current)
    return None


class Budget:
    """Spending across the runs of one watch session: stops at `max_usd`."""

    def __init__(self, max_usd: float | None) -> None:
        self.max_usd = max_usd
        self.spent = 0.0

    def remaining(self) -> float | None:
        if self.max_usd is None:
            return None
        return max(0.0, self.max_usd - self.spent)

    def add(self, cost: float) -> None:
        self.spent += cost or 0.0

    @property
    def exhausted(self) -> bool:
        return self.max_usd is not None and self.spent >= self.max_usd - 1e-12
