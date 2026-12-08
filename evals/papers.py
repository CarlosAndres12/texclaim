"""End-to-end evaluation on the example papers: `make eval-papers MODEL=<model>`.

Runs the whole pipeline (parsing, source retrieval, evidence, verification) on examples/latex,
examples/markdown and examples/demo_atencion, then on a copy of each with planted errors
(papers_gold.jsonl `perturb`), and scores every labelled unit:

- findings precision: flagged units that should be flagged, among labelled flagged units;
- findings recall: units that should be flagged and were (a unit not checked counts as missed);
- false alarms: units that should not be flagged and were;
- verdict accuracy: the verdict is one of the expected ones.

`--set synthetic` runs the papers in evals/papers/<name>/ instead (each with its own gold.jsonl):
fictional manuscripts written for this evaluation, citing less famous arXiv papers, whose labels
were checked against the cited papers' text. `--set all` runs both.

The perturbed copy starts from the original's state, so only the changed claims call the model.
Results go to evals/results/<date>-<set>-<model>.json; `--table` prints the comparison of every
results file as Markdown (also written to evals/RESULTS.md).

`--fast` (the default) checks a fixed sample (`fast_sample`: one or two gold items per paper and
intended verdict, every unit of their keys, original and planted copy), the papers side by side,
within a 300-s deadline, answers from the answer bank `evals/results/bank/answers.db`; results
go to evals/results/fast/ (never into the comparison table). `--full` checks everything
(`fasttier.py` lists the shared options).
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import fasttier
from metrics import FLAGGING, wilson

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PAPERS = ["latex", "markdown", "demo_atencion"]
SYNTHETIC = HERE / "papers"
SETS = ("papers", "synthetic")  # "papers" = the example manuscripts (the name of older results)


def papers(which: str) -> dict[str, Path]:
    """Name -> manuscript folder for a set."""
    if which == "papers":
        return {name: ROOT / "examples" / name for name in PAPERS}
    return {d.name: d for d in sorted(SYNTHETIC.iterdir()) if (d / "gold.jsonl").exists()}


def load_gold(path: Path | str = HERE / "papers_gold.jsonl") -> list[dict]:
    if path == "synthetic":
        return [g for d in papers("synthetic").values() for g in load_gold(d / "gold.jsonl")]
    if path == "papers":
        path = HERE / "papers_gold.jsonl"
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            out.append(json.loads(line))
    return out


def _main_file(folder: Path) -> Path:
    for pat in ("main.tex", "*.md"):
        hits = sorted(p for p in folder.glob(pat) if not p.name.startswith("texclaim_"))
        if hits:
            return hits[0]
    raise FileNotFoundError(f"no manuscript in {folder}")


def plant(folder: Path, items: list[dict]) -> int:
    """Apply the `perturb` edits of `items` to the manuscript in `folder`; returns how many."""
    f = _main_file(folder)
    lines = f.read_text(encoding="utf-8").split("\n")
    n = 0
    for it in items:
        p = it.get("perturb")
        if not p:
            continue
        i = it["line"] - 1
        if p["from"] not in lines[i]:
            raise ValueError(f"{it['paper']}:{it['line']}: {p['from']!r} not in the line")
        lines[i] = lines[i].replace(p["from"], p["to"], 1)
        n += 1
    f.write_text("\n".join(lines), encoding="utf-8")
    return n


def check(folder: Path, model: str, max_cost: float, offline: bool,
          keys: list[str] | None = None, concurrency: int | None = None
          ) -> tuple[dict, float, int]:  # fmt: skip
    """`texclaim check` in a subprocess (it inherits the answer bank and deadline from the
    environment); `keys`: only the units citing them (`--only-key`)."""
    cmd = [sys.executable, "-c", "from texclaim.cli import app; app()", "check", str(folder),
           "--model", model, "--max-cost", str(max_cost), "--fail-on", "none"]  # fmt: skip
    if offline:
        cmd.append("--offline")
    for k in keys or []:
        cmd += ["--only-key", k]
    if concurrency:
        cmd += ["--concurrency", str(concurrency)]
    t0 = time.perf_counter()
    p = subprocess.run(cmd, capture_output=True, text=True)
    secs = time.perf_counter() - t0
    rep_path = folder / "texclaim_report.json"
    if not rep_path.exists():
        raise RuntimeError(f"check failed ({p.returncode}): {p.stderr[-800:]}")
    return json.loads(rep_path.read_text(encoding="utf-8")), secs, p.returncode


def score(rep: dict, items: list[dict], perturbed: bool) -> list[dict]:
    units = {(u["line"], u["bib_key"]): u for u in rep["units"]}
    rows = []
    for it in items:
        if perturbed and not it.get("perturb"):
            continue
        expect = ["CONTRADICTED", "PARTIALLY_SUPPORTED"] if perturbed else it["expect"]
        flag = True if perturbed else it["flag"]
        u = units.get((it["line"], it["key"]))
        pred = u["verdict"] if u else None
        rows.append({
            "paper": it["paper"] + ("+planted" if perturbed else ""), "line": it["line"],
            "key": it["key"], "expect": expect, "flag": flag, "pred": pred,
            "flagged": pred in FLAGGING, "correct": pred in expect,
        })  # fmt: skip
    return rows


def _ratio(k: int, n: int) -> dict:
    lo, hi = wilson(k, n)
    return {"value": round(k / n, 4) if n else None, "k": k, "n": n,
            "ci95": [round(lo, 3), round(hi, 3)]}  # fmt: skip


def summarize(rows: list[dict]) -> dict:
    should = [r for r in rows if r["flag"] is True]
    clean = [r for r in rows if r["flag"] is False]
    labelled_flags = [r for r in rows if r["flagged"] and r["flag"] is not None]
    return {
        "findings_precision": _ratio(sum(r["flag"] for r in labelled_flags), len(labelled_flags)),
        "findings_recall": _ratio(sum(r["flagged"] for r in should), len(should)),
        "false_alarm_rate": _ratio(sum(r["flagged"] for r in clean), len(clean)),
        "verdict_accuracy": _ratio(sum(r["correct"] for r in rows), len(rows)),
        "not_checked": sum(r["pred"] is None for r in rows),
        # verdict accuracy per intended verdict (the first expected one), e.g. UNCHECKABLE
        "by_verdict": {
            v: _ratio(
                sum(r["correct"] for r in rows if r["expect"][0] == v),
                sum(1 for r in rows if r["expect"][0] == v),
            )
            for v in sorted({r["expect"][0] for r in rows})
        },  # fmt: skip
    }


def _fresh_copy(src: Path, dst: Path, carry_state: bool = False) -> None:
    """Copy the manuscript `src` to `dst`. With --keep, a `dst` left by an earlier, interrupted
    run keeps its .texclaim state, so finished checks are reused instead of paid for again."""
    ignore = shutil.ignore_patterns(
        "gold.jsonl", "texclaim_*", *(() if carry_state else (".texclaim",))
    )
    saved = dst.parent / f".{dst.name}.state"
    if (dst / ".texclaim").is_dir():
        shutil.rmtree(saved, ignore_errors=True)
        shutil.move(dst / ".texclaim", saved)
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=ignore)
    if saved.exists():
        shutil.rmtree(dst / ".texclaim", ignore_errors=True)
        shutil.move(saved, dst / ".texclaim")


FAST_HEADING = "## Fast tiers"  # RESULTS.md from this heading on is kept by --table
# fast tier: gold items per paper and intended verdict (their keys checked), per set; sized so a
# cold run fits 300 s at 12 calls in flight (synthetic: 2 per verdict needed about 220 calls)
FAST_PER_VERDICT = {"papers": 2, "synthetic": 1}
SAMPLE_RULE = "papers-fast-v1"


def fast_sample(
    items: list[dict], name: str, which: str = "papers"
) -> tuple[list[str], list[dict]]:
    """The fast tier's fixed sample of one paper: `FAST_PER_VERDICT[which]` gold items per intended
    verdict, drawn by a seeded hash of (line, key); every gold item citing a drawn key is scored
    (the check covers whole keys, `--only-key`). Never chosen by an answer."""
    from fasttier import stratified

    drawn = stratified(items, FAST_PER_VERDICT[which], lambda g: f"{g['line']}:{g['key']}",
                       lambda g: g["expect"][0], f"{SAMPLE_RULE}:{name}")  # fmt: skip
    keys = sorted({g["key"] for g in drawn})
    return keys, [g for g in items if g["key"] in keys]


def run(model: str, max_cost: float, offline: bool, keep: Path | None,
        which: str = "papers", fast: bool = False,
        concurrency: int | None = None) -> dict:  # fmt: skip
    """Check every paper and its planted copy (fast: the fixed sample's keys only, the papers
    side by side)."""
    from concurrent.futures import ThreadPoolExecutor

    gold = load_gold(which)
    sets = papers(which)
    per = max(2, (concurrency or 4) // max(1, len(sets))) if fast else concurrency

    def one(base: Path, name: str, src: Path) -> tuple[list[dict], list[dict]]:
        items = [g for g in gold if g["paper"] == name]
        keys = None
        if fast:
            keys, items = fast_sample(items, name, which)
        rows, runs = [], []
        orig = base / name
        _fresh_copy(src, orig)
        rep, secs, code = check(orig, model, max_cost, offline, keys, per)
        rows += score(rep, items, perturbed=False)
        runs.append(_run_info(name, rep, secs, code))
        planted = base / f"{name}+planted"
        _fresh_copy(orig, planted, carry_state=True)  # unchanged claims are reused
        plant(planted, items)
        rep, secs, code = check(planted, model, max_cost, offline, keys, per)
        rows += score(rep, items, perturbed=True)
        runs.append(_run_info(f"{name}+planted", rep, secs, code))
        return rows, runs

    rows: list[dict] = []
    runs = []
    with tempfile.TemporaryDirectory() as tmp:
        base = keep or Path(tmp)
        with ThreadPoolExecutor(max_workers=len(sets) if fast else 1) as ex:
            for r, u in ex.map(lambda kv: one(base, *kv), sets.items()):
                rows += r
                runs += u
    figs = [r for r in rows if r["key"].startswith("@fig:")]  # statements about figures
    return {
        "model": model, "set": which, "date": datetime.now(UTC).isoformat(), **summarize(rows),
        **({"figures": summarize(figs)} if figs else {}),
        "cost_usd": round(sum(r["llm_cost_usd"] for r in runs), 4),
        "llm_calls": sum(r["llm_calls"] for r in runs),
        "seconds": round(sum(r["seconds"] for r in runs), 1),
        "runs": runs, "rows": rows,
    }  # fmt: skip


def _run_info(name: str, rep: dict, secs: float, code: int) -> dict:
    run = rep["run"]
    return {"paper": name, "status": run["status"], "exit": code,
            "llm_cost_usd": run["llm_cost_usd"], "llm_calls": run["llm_calls"],
            "verified": run["counts"]["verified_this_run"], "reused": run["counts"]["reused"],
            "seconds": round(secs, 1)}  # fmt: skip


def _fmt(r: dict) -> str:
    if r["value"] is None:
        return "n/a"
    return f"{r['value']:.2f} ({r['k']}/{r['n']})"


def _cost(model: str, d: dict) -> str:
    if model.startswith("cli:"):
        return "subscription"
    if model.split("/")[0] in ("llamacpp", "ollama") or model == "demo":
        return "local"
    return f"{d['cost_usd']:.4f}"


def table(results_dir: Path = HERE / "results", which: str = "papers") -> str:
    latest: dict[str, dict] = {}
    for f in sorted(results_dir.glob(f"*-{which}-*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        latest[d["model"]] = d  # files sort by date: the last one wins
    head = ("| Model | Findings precision | Findings recall | False alarms | Verdict accuracy "
            "| Not checked | Cost (USD) | Model calls | Time (s) | Date |")  # fmt: skip
    lines = [head, "| " + " | ".join(["---"] * 10) + " |"]
    for m, d in sorted(latest.items(), key=lambda kv: -(kv[1]["verdict_accuracy"]["value"] or 0)):
        lines.append(
            f"| `{m}` | {_fmt(d['findings_precision'])} | {_fmt(d['findings_recall'])} | "
            f"{_fmt(d['false_alarm_rate'])} | {_fmt(d['verdict_accuracy'])} | {d['not_checked']} "
            f"| {_cost(m, d)} | {d['llm_calls']} | {d['seconds']:.0f} | {d['date'][:10]} |"
        )
    return "\n".join(lines)


def figure_table(results_dir: Path = HERE / "results", which: str = "synthetic") -> str:
    """Statements about the manuscripts' own figures (units `@fig:*`), per intended verdict."""
    latest: dict[str, dict] = {}
    for f in sorted(results_dir.glob(f"*-{which}-*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        if "figures" in d:
            latest[d["model"]] = d
    verdicts = sorted({v for d in latest.values() for v in d["figures"]["by_verdict"]})
    head = ("| Model | Findings precision | Findings recall | False alarms | Verdict accuracy | "
            + " | ".join(verdicts) + " | Date |")  # fmt: skip
    lines = [head, "| " + " | ".join(["---"] * (6 + len(verdicts))) + " |"]
    for m, d in sorted(latest.items()):
        f = d["figures"]
        cells = [_fmt(f[k]) for k in ("findings_precision", "findings_recall", "false_alarm_rate",
                                      "verdict_accuracy")]  # fmt: skip
        cells += [_fmt(f["by_verdict"][v]) if v in f["by_verdict"] else "" for v in verdicts]
        lines.append(f"| `{m}` | " + " | ".join(cells) + f" | {d['date'][:10]} |")
    return "\n".join(lines) if latest else ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--model", help="any texclaim model string (demo, cli:claude, provider/model)")
    ap.add_argument("--max-cost", type=float, default=0.5, help="USD per check run (default 0.5)")
    ap.add_argument("--offline", action="store_true", help="no network (sources from the cache)")
    ap.add_argument("--keep", type=Path, help="keep the checked copies in this folder; running "
                    "again with the same folder resumes, reusing finished checks")  # fmt: skip
    ap.add_argument("--out", type=Path, default=HERE / "results")
    ap.add_argument(
        "--set",
        choices=[*SETS, "all"],
        default="papers",
        help="papers: the example manuscripts (default); synthetic: evals/papers/",
    )
    ap.add_argument("--table", action="store_true", help="print and save the comparison table")
    fasttier.add_args(ap, HERE / "results" / "bank" / "answers.db")
    a = ap.parse_args(argv)
    tier = fasttier.setup(a, a.model, f"papers-{a.set}") if a.model else None
    complete = True
    for which in (SETS if a.set == "all" else (a.set,)) if a.model else ():
        res = run(a.model, a.max_cost, a.offline, a.keep, which, fast=not a.full,
                  concurrency=tier.concurrency)  # fmt: skip
        res["mode"] = "full" if a.full else "fast"
        complete = complete and all(r["status"] == "completed" for r in res["runs"])
        # fast results (a sample) go apart, so the comparison table keeps full runs only
        out = a.out if a.full else a.out / "fast"
        out.mkdir(parents=True, exist_ok=True)
        safe = a.model.replace("/", "_").replace(":", "_")
        path = out / f"{datetime.now(UTC):%Y-%m-%d}-{which}-{safe}.json"
        path.write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {path}")
        for k in ("findings_precision", "findings_recall", "false_alarm_rate", "verdict_accuracy"):
            print(f"{k}: {_fmt(res[k])}  95% CI {res[k]['ci95']}")
        if "figures" in res:
            f = res["figures"]
            print(
                "figures: "
                + " · ".join(
                    f"{k} {_fmt(f[k])}"
                    for k in (
                        "findings_precision",
                        "findings_recall",
                        "false_alarm_rate",
                        "verdict_accuracy",
                    )
                )
            )
            for v, r in f["by_verdict"].items():
                print(f"  figures {v}: {_fmt(r)}")
        print(f"cost ${res['cost_usd']:.4f} · {res['llm_calls']} calls · {res['seconds']:.0f} s")
    if tier is not None:
        tier.finish(complete=complete)
    if a.table:
        t = table(a.out)
        syn = table(a.out, "synthetic")
        fig = figure_table(a.out)
        res_md = HERE / "RESULTS.md"
        old = res_md.read_text(encoding="utf-8") if res_md.exists() else ""
        kept = old[old.index(FAST_HEADING) :] if FAST_HEADING in old else ""
        (HERE / "RESULTS.md").write_text(
            "# Model comparison\n\n"
            "Generated by `python evals/papers.py --table` from `evals/results/*.json`. "
            "See `evals/papers.py` for the definitions; 95% intervals are in the JSON files.\n\n"
            "## Example papers (`--set papers`)\n\n" + t + "\n\n"
            "## Synthetic papers (`--set synthetic`, evals/papers/)\n\n" + syn + "\n"
            + ("\n### Statements about figures (synthetic papers, units `@fig:*`)\n\n"
               "The rows of the table above whose source is one of the manuscript's own figures "
               "(pgfplots bar and line charts, TikZ diagrams, a PNG plot, an SVG line chart and a "
               "Mermaid flowchart that cannot be rendered here), read by the same model as "
               "vision model. Columns after Verdict accuracy: accuracy per intended verdict "
               "(CONTRADICTED = planted errors: trend reversed, wrong order, value misread).\n\n"
               + fig + "\n" if fig else "")
            + ("\n" + kept if kept else ""),
            encoding="utf-8",
        )  # fmt: skip
        print(t + "\n\n" + syn)
    if not a.model and not a.table:
        ap.error("give --model and/or --table")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
