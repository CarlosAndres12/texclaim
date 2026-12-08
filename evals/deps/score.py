"""Dependency-link evaluation: `make eval-deps MODEL=<model>` (PLAN_V4 §9, phase 24).

Gold links for the synthetic papers in evals/papers/ are in evals/deps/<paper>.jsonl: one line per
(dependent line, premise line, acceptable kinds), written by reading the manuscripts. `required:
true` links are the direct dependencies a reader sees; `required: false` ones are acceptable but
not expected (a sentence linked straight to the table row its premise restates, a caption).

For every paper the script runs `texclaim check` with internal checks on (or reads an existing
report with --reports DIR) and scores the report's `links[]`:

- precision: links that match a gold link (required or acceptable), among the links found;
- recall: required gold links found;
- both for active links, suggested links, and all of them; `kind accuracy` is the share of
  matched links whose kind is one of the gold kinds. Rejected links do not count.

A report claim matches a gold line when the line falls inside the claim's lines (table rows: one
line of slack, the parser places some rows on the line before). Results go to
evals/deps/results/<date>-<model>.json and the table in evals/deps/RESULTS.md.

`--fast` (the default with --model) checks two fixed papers (`FAST_NAMES`) side by side within a
300-s deadline, answers from the answer bank `evals/deps/results/bank/answers.db`, results in
`results/fast/`; `--full` checks all four (`evals/fasttier.py` lists the shared options). The
copies set `auto_cascade = "checked"`, so the links the checks verify pass verdicts on as before
the L5 default.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAPERS = HERE.parent / "papers"
sys.path.insert(0, str(HERE.parent))
import fasttier  # noqa: E402

NAMES = ["gnn_en", "vision_es", "rl_en", "eficiencia_es"]
# the fast tier's fixed papers: the first English and the first Spanish paper by name
FAST_NAMES = ["gnn_en", "eficiencia_es"]
# this eval measures which links pass verdicts on, so the product default that holds every
# automatic link for a person (PLAN_LINKS L5) is turned off in its copies
PAPER_CONFIG = '[dependencies]\nauto_cascade = "checked"\n'


def load_gold(name: str) -> list[dict]:
    out = []
    for line in (HERE / f"{name}.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            out.append(json.loads(line))
    return out


def _lines(c: dict) -> set[int]:
    out = set(range(c["line"], max(c["line"], c.get("line_end") or c["line"]) + 1))
    if c.get("unit_kind") == "table_row":
        out.add(c["line"] + 1)
    return out


def score_report(rep: dict, gold: list[dict]) -> dict:
    claims = {c["key"]: c for c in rep.get("claims", [])}
    links = [x for x in rep.get("links", []) if x["status"] in ("active", "suggested")]
    rows = []
    for x in links:
        d, p = claims.get(x["dependent"]), claims.get(x["premise"])
        if d is None or p is None:
            continue
        dl, pl = _lines(d), _lines(p)
        hit = next((g for g in gold if g["dependent"] in dl and g["premise"] in pl), None)
        rows.append({
            "dependent": d["line"], "premise": p["line"], "kind": x["kind"],
            "status": x["status"], "method": x["method"],
            "gold": None if hit is None else {"dependent": hit["dependent"],
                                              "premise": hit["premise"], "kind": hit["kind"],
                                              "required": hit["required"]},
            "kind_ok": bool(hit) and x["kind"] in hit["kind"],
        })  # fmt: skip
    required = [g for g in gold if g["required"]]

    def found_by(status: str | None) -> set[tuple[int, int]]:
        return {
            (r["gold"]["dependent"], r["gold"]["premise"]) for r in rows
            if r["gold"] and r["gold"]["required"] and (status is None or r["status"] == status)
        }  # fmt: skip

    out = {}
    for name, status in (("active", "active"), ("suggested", "suggested"), ("all", None)):
        mine = [r for r in rows if status is None or r["status"] == status]
        good = sum(1 for r in mine if r["gold"])
        found = found_by(status)
        out[name] = {
            "precision": _ratio(good, len(mine)),
            "recall": _ratio(len(found), len(required)),
            "links": len(mine),
        }
    matched = [r for r in rows if r["gold"]]
    out["kind_accuracy"] = _ratio(sum(r["kind_ok"] for r in matched), len(matched))
    missed = [g for g in required if (g["dependent"], g["premise"]) not in found_by(None)]
    return {"scores": out, "rows": rows, "missed": missed}


def _ratio(k: int, n: int) -> dict:
    return {"value": round(k / n, 4) if n else None, "k": k, "n": n}


def _sum(parts: list[dict]) -> dict:
    out: dict = {}
    for name in ("active", "suggested", "all"):
        p = [x["scores"][name] for x in parts]
        out[name] = {
            "precision": _ratio(sum(x["precision"]["k"] for x in p),
                                sum(x["precision"]["n"] for x in p)),
            "recall": _ratio(sum(x["recall"]["k"] for x in p), sum(x["recall"]["n"] for x in p)),
            "links": sum(x["links"] for x in p),
        }  # fmt: skip
    ka = [x["scores"]["kind_accuracy"] for x in parts]
    out["kind_accuracy"] = _ratio(sum(x["k"] for x in ka), sum(x["n"] for x in ka))
    return out


def check(folder: Path, model: str, llm: bool = False,
          concurrency: int | None = None) -> tuple[dict, float]:  # fmt: skip
    cli = [sys.executable, "-c", "from texclaim.cli import app; app()"]
    cmd = cli + ["check", str(folder), "--model", model, "--internal", "--fail-on", "none"]
    if concurrency:
        cmd += ["--concurrency", str(concurrency)]
    t0 = time.perf_counter()
    p = subprocess.run(cmd, capture_output=True, text=True)
    if llm:  # model links on top of the free ones (cached: a re-run makes no calls)
        env = {**os.environ, "TEXCLAIM_MODEL": model}
        p = subprocess.run(cli + ["links", "detect", str(folder), "--llm"],
                           capture_output=True, text=True, env=env)  # fmt: skip
    rep = folder / "texclaim_report.json"
    if not rep.exists():
        raise RuntimeError(f"check failed ({p.returncode}): {p.stderr[-800:]}")
    return json.loads(rep.read_text(encoding="utf-8")), time.perf_counter() - t0


def run(model: str | None, reports: Path | None, keep: Path | None, llm: bool = False,
        fast: bool = False, concurrency: int | None = None) -> dict:  # fmt: skip
    """Check (or read) every paper and score its links; fast: `FAST_NAMES` side by side."""
    from concurrent.futures import ThreadPoolExecutor

    names = FAST_NAMES if fast else NAMES
    per_check = max(2, (concurrency or 4) // len(names)) if fast else concurrency

    def one(base: Path, name: str) -> dict:
        if reports is not None:
            rep = json.loads((reports / name / "texclaim_report.json").read_text("utf-8"))
            secs = 0.0
        else:
            dst = base / name
            if not (dst / ".texclaim").is_dir():  # --keep: an earlier copy keeps its state
                shutil.rmtree(dst, ignore_errors=True)
                shutil.copytree(
                    PAPERS / name,
                    dst,
                    ignore=shutil.ignore_patterns("gold.jsonl", "texclaim_*"),
                )
            (dst / ".texclaim").mkdir(exist_ok=True)
            (dst / ".texclaim" / "config.toml").write_text(PAPER_CONFIG, encoding="utf-8")
            rep, secs = check(dst, model, llm, per_check)
        res = score_report(rep, load_gold(name))
        res["seconds"] = round(secs, 1)
        res["models"] = rep["run"]["models"]
        res["llm_calls"] = rep["run"]["llm_calls"]
        res["status"] = rep["run"].get("status")
        return res

    with tempfile.TemporaryDirectory() as tmp:
        base = keep or Path(tmp)
        with ThreadPoolExecutor(max_workers=len(names) if fast else 1) as ex:
            per = dict(zip(names, ex.map(lambda n: one(base, n), names), strict=True))
    return {
        "model": model or ",".join(sorted({m for r in per.values() for m in r["models"]})),
        "date": datetime.now(UTC).isoformat(),
        "detect": "llm" if llm else "free",
        "mode": "fast" if fast else "full",
        **_sum(list(per.values())),
        "papers": per,
    }


def _fmt(r: dict) -> str:
    return "n/a" if r["value"] is None else f"{r['value']:.2f} ({r['k']}/{r['n']})"


def table(results: Path = HERE / "results") -> str:
    latest: dict[str, dict] = {}
    for f in sorted(results.glob("*.json")):
        if "-verify-" in f.name:
            continue  # raw answers of evals/deps/verify_eval.py
        d = json.loads(f.read_text(encoding="utf-8"))
        suffix = " + model links" if d.get("detect") == "llm" else ""
        if d.get("label"):
            suffix += f" ({d['label']})"
        latest[d["model"] + suffix] = d
    lines = [
        "| Model | Active precision | Active recall | Suggested precision | Suggested recall "
        "| All precision | All recall | Kind accuracy | Date |",
        "| " + " | ".join(["---"] * 9) + " |",
    ]
    for m, d in sorted(latest.items()):
        lines.append(
            f"| `{d['model']}`{m[len(d['model']) :]} | "
            f"{_fmt(d['active']['precision'])} | {_fmt(d['active']['recall'])} | "
            f"{_fmt(d['suggested']['precision'])} | {_fmt(d['suggested']['recall'])} | "
            f"{_fmt(d['all']['precision'])} | {_fmt(d['all']['recall'])} | "
            f"{_fmt(d['kind_accuracy'])} | {d['date'][:10]} |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--model", help="model for `texclaim check` (internal checks are turned on)")
    ap.add_argument("--reports", type=Path, help="score existing checks: DIR/<paper>/ folders")
    ap.add_argument("--keep", type=Path, help="keep the checked copies here (re-runs reuse them)")
    ap.add_argument("--out", type=Path, default=HERE / "results")
    ap.add_argument("--llm", action="store_true", help="also ask the model for links (--model)")
    ap.add_argument("--table", action="store_true", help="print and save the comparison table")
    ap.add_argument("--label", help="name of this configuration in the table and the file name")
    fasttier.add_args(ap, HERE / "results" / "bank" / "answers.db")
    a = ap.parse_args(argv)
    tier = fasttier.setup(a, a.model, "deps") if a.model else None
    if a.model or a.reports:
        fast = not a.full and a.reports is None
        res = run(a.model, a.reports, a.keep, a.llm, fast=fast,
                  concurrency=tier.concurrency if tier else None)  # fmt: skip
        if fast:
            a.out = a.out / "fast"  # a sample of the papers: never in the comparison table
        if a.reports and a.llm:
            res["detect"] = "llm"  # the reports were made with `links detect --llm`
        a.out.mkdir(parents=True, exist_ok=True)
        if a.label:
            res["label"] = a.label
        safe = res["model"].replace("/", "_").replace(":", "_") + ("-llm" if a.llm else "")
        if a.label:
            safe += "-" + "".join(c if c.isalnum() else "_" for c in a.label)
        path = a.out / f"{datetime.now(UTC):%Y-%m-%d}-{safe}.json"
        path.write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {path}")
        for k in ("active", "suggested", "all"):
            print(f"{k}: precision {_fmt(res[k]['precision'])} · recall {_fmt(res[k]['recall'])}")
        print(f"kind accuracy {_fmt(res['kind_accuracy'])}")
        if tier is not None:
            tier.finish(
                complete=all(r.get("status") == "completed" for r in res["papers"].values())
            )
    if a.table:
        print(table(a.out))
    if not (a.model or a.reports or a.table):
        ap.error("give --model, --reports or --table")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
