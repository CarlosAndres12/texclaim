"""A sealed-like folder built from the four development papers (never the real sealed set).

    python evals/holdout/devset.py OUT        # build OUT/sealed and OUT/MANIFEST.sha256

The layout is the sealed folder's (`meta/`, `work/`, `gold/`, `negatives/`), so `score.py` runs
on it exactly as on the held-out set: `score.py CONFIG --dev` builds it under
`evals/holdout/results-dev/` once and scores there (its own ledger and answer bank). The
papers are checked with the demo model (no model calls); `eficiencia_es` is the stress stratum,
the other three natural. Used by `tests/test_holdout.py` and `make eval-fast`.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "src"))

import anchors  # noqa: E402
import build  # noqa: E402

PAPERS = ["gnn_en", "rl_en", "vision_es", "eficiencia_es"]
STRESS = {"eficiencia_es"}


def sha256(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def gold_texts(states: dict[str, Path]) -> set[tuple[str, str]]:
    """(dependent text, premise text) of every development gold link (for fake checkers)."""
    from texclaim.deps import detect as dd

    out: set[tuple[str, str]] = set()
    for paper, folder in states.items():
        db = folder / ".texclaim" / "state.db"
        gold_all, _req = build.dev_gold(paper, db)
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        try:
            sents = {s.key: s.text for s in dd.sentences(conn)}
        finally:
            conn.close()
        out |= {(sents[d], sents[p]) for d, p in gold_all}
    return out


def make(out: Path, states: dict[str, Path] | None = None) -> tuple[Path, Path]:
    """Build `out/sealed` and `out/MANIFEST.sha256` (from demo-checked `states`, or checks them
    here). Returns (root, manifest)."""
    root = out / "sealed"
    shutil.rmtree(root, ignore_errors=True)
    tmp = None
    if states is None:
        tmp = Path(tempfile.mkdtemp(prefix="texclaim-devset-"))
        states = {p: build.demo_state(p, tmp) for p in PAPERS}
    try:
        for paper, folder in states.items():
            shutil.copytree(folder, root / "work" / paper,
                            ignore=shutil.ignore_patterns("logs", "*.lock"))  # fmt: skip
            (root / "work" / paper / ".texclaim" / "config.toml").write_text(build.CHECK_CONFIG)
            (root / "meta").mkdir(parents=True, exist_ok=True)
            stratum = "stress" if paper in STRESS else "natural"
            (root / "meta" / f"{paper}.json").write_text(json.dumps({"stratum": stratum}))
            (root / "gold").mkdir(exist_ok=True)
            shutil.copy(HERE / "dev" / f"{paper}.jsonl", root / "gold" / f"{paper}.jsonl")
            db = folder / ".texclaim" / "state.db"
            idx = anchors.Index(anchors.load_claims(db))
            gold_all, req = build.dev_gold(paper, db)
            negs = build.negatives(idx, gold_all, req, [], paper)
            (root / "negatives").mkdir(exist_ok=True)
            with (root / "negatives" / f"{paper}.jsonl").open("w") as f:
                for n in negs:
                    f.write(json.dumps(n) + "\n")
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
    manifest = out / "MANIFEST.sha256"
    lines = [f"{sha256(p)}  sealed/{p.relative_to(root).as_posix()}"
             for p in sorted(root.rglob("*")) if p.is_file()]  # fmt: skip
    manifest.write_text("\n".join(lines) + "\n")
    return root, manifest


def ensure(out: Path) -> tuple[Path, Path]:
    """The development folder under `out`, built once."""
    root, manifest = out / "sealed", out / "MANIFEST.sha256"
    if not manifest.exists() or not (root / "meta").is_dir():
        return make(out)
    return root, manifest


if __name__ == "__main__":
    r, m = make(Path(sys.argv[1]))
    print(f"built {r} and {m}")
