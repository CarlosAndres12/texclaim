"""Development gold (evals/deps/<paper>.jsonl, line numbers) converted to quote anchors.

    python evals/holdout/devgold.py      # writes evals/holdout/dev/<paper>.jsonl

Each end becomes the exact text of its manuscript line (the synthetic papers hold one statement
per line; table rows are written as their cells joined by " | "), with `occurrence` when the
same text appears more than once. These files let `score.py` be tested on the development
papers; they are never used on the held-out set.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(HERE))

from anchors import Index, load_claims, tokens  # noqa: E402

PAPERS = ["gnn_en", "vision_es", "rl_en", "eficiencia_es"]
DEPS = REPO / "evals" / "deps"


def main_file(folder: Path) -> Path:
    for name in ("main.tex", "paper.md", "vision_es.md"):
        if (folder / name).exists():
            return folder / name
    raise FileNotFoundError(folder)


def line_quote(lines: list[str], n: int) -> str:
    raw = lines[n - 1].strip()
    if "&" in raw and raw.rstrip().endswith("\\\\"):  # a LaTeX table row
        cells = [c.strip() for c in raw.rstrip("\\ ").split("&")]
        return " | ".join(cells)
    if raw.startswith("|"):
        return " | ".join(c.strip() for c in raw.strip("|").split("|"))
    return re.sub(r"^\s*(abstract:\s*\|?)?\s*", "", raw)


def anchor(idx: Index, lines: list[str], n: int, want_key: str | None) -> dict:
    q = line_quote(lines, n)
    occ = 1
    if want_key is not None:
        for k in range(1, 10):
            hit = idx.find(q, k)
            if hit is None:
                break
            if hit.key == want_key:
                occ = k
                break
    return {"quote": q, "occurrence": occ}


def convert(paper: str, db: Path, folder: Path) -> list[dict]:
    from build import claim_lines, key_at

    lines = main_file(folder).read_text(encoding="utf-8").splitlines()
    idx = Index(load_claims(db))
    by_line = claim_lines(db)
    out = []
    for ln in (DEPS / f"{paper}.jsonl").read_text(encoding="utf-8").splitlines():
        if not ln.strip() or ln.startswith("#"):
            continue
        g = json.loads(ln)
        d, p = key_at(by_line, g["dependent"]), key_at(by_line, g["premise"])
        out.append({
            "dependent": anchor(idx, lines, g["dependent"], d),
            "premise": anchor(idx, lines, g["premise"], p),
            "kind": g["kind"][0], "required": g["required"], "group": None,
            "overstates": False, "uncertain": False, "source": "dev",
        })  # fmt: skip
    return out


def main() -> int:
    from build import demo_state

    out_dir = HERE / "dev"
    out_dir.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        for paper in PAPERS:
            folder = demo_state(paper, Path(tmp))
            rows = convert(paper, folder / ".texclaim" / "state.db", folder)
            with (out_dir / f"{paper}.jsonl").open("w", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            short = sum(1 for r in rows for e in ("dependent", "premise")
                        if len(tokens(r[e]["quote"])) < 8)  # fmt: skip
            print(f"{paper}: {len(rows)} gold links ({short} ends shorter than 8 words)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
