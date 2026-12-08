"""Write `L4.sha256`: for each frozen L4 configuration, the SHA-256 of its file and the
configuration hash `score.py` records in the ledger (it includes the link-check prompt version).

    python evals/holdout/configs/freeze.py

Run once, when the configurations are frozen (PLAN_LINKS L3); tests/test_holdout.py checks that
neither the files nor the prompt version changed since.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    spec = importlib.util.spec_from_file_location("holdout_score", HERE.parent / "score.py")
    score = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(score)
    lines = ["# file sha256, configuration hash (score.py), file"]
    for f in sorted(HERE.glob("*.json")):
        cfg = json.loads(f.read_text(encoding="utf-8"))
        lines.append(f"{score.sha256(f)} {score.config_hash(cfg)} {f.name}")
    (HERE / "L4.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
