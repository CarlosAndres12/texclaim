"""One table per fast tier comparing models (PLAN_V4 phase 29), from the fast results files.

    python evals/compare.py cli:codex/gpt-6-luna cli:claude [--date 2026-12-08]

Reads the latest fast result of each model for: example papers and synthetic papers
(`evals/results/fast/`, with the synthetic papers' figure statements), links
(`evals/deps/results/fast/`) and non-academic documents (`evals/docs/results/fast/`, which hold
the folder, tables and quotes parts). Prints Markdown: findings precision, recall, false alarms
and verdict accuracy with Wilson 95 % intervals, and the model requests the scored run used
(answered from the bank or by the model). Wall times are not in the result files: they are the
sums of the `make eval-fast` runs, reported by hand in RESULTS.md.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from metrics import wilson  # noqa: E402


def slug(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9.-]+", "_", model)


def latest(folder: Path, pattern: str) -> dict | None:
    files = sorted(folder.glob(pattern))
    return json.loads(files[-1].read_text(encoding="utf-8")) if files else None


def r(d: dict | None) -> str:
    if not d or not d.get("n"):
        return "-"
    k, n = d["k"], d["n"]
    lo, hi = d.get("ci95") or wilson(k, n)
    return f"{k / n:.2f} ({k}/{n}; {lo:.2f}-{hi:.2f})"


def papers_rows(models: list[str], which: str) -> list[str]:
    out = [
        f"### {'Example' if which == 'papers' else 'Synthetic'} papers (`papers.py --set "
        f"{which}`, fast sample)",
        "",
        "| Model | Findings precision | Findings recall | False alarms | Verdict accuracy | "
        "Not checked | Requests |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    figs = []
    for m in models:
        d = latest(HERE / "results" / "fast", f"*-{which}-{slug(m)}.json")
        if not d:
            continue
        out.append(
            f"| `{m}` | {r(d['findings_precision'])} | {r(d['findings_recall'])} | "
            f"{r(d['false_alarm_rate'])} | {r(d['verdict_accuracy'])} | "
            f"{d['not_checked']} | {d['llm_calls']} |"
        )
        if d.get("figures"):
            f = d["figures"]
            figs.append(
                f"| `{m}` | {r(f['findings_precision'])} | {r(f['findings_recall'])} | "
                f"{r(f['false_alarm_rate'])} | {r(f['verdict_accuracy'])} |"
            )
    if figs:
        out += [
            "",
            "Statements about figures (units `@fig:*` of the sample):",
            "",
            "| Model | Findings precision | Findings recall | False alarms | Verdict accuracy |",
            "| --- | --- | --- | --- | --- |",
            *figs,
        ]
    return out


def deps_rows(models: list[str]) -> list[str]:
    out = [
        "### Dependency links (`deps/score.py`, `gnn_en` and `eficiencia_es`)",
        "",
        "| Model | Checked links: precision | Checked links: recall | All links: precision | "
        "All links: recall | Kind accuracy |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for m in models:
        d = latest(HERE / "deps" / "results" / "fast", f"*-{slug(m)}.json")
        if not d:
            continue
        out.append(
            f"| `{m}` | {r(d['active']['precision'])} | {r(d['active']['recall'])} | "
            f"{r(d['all']['precision'])} | {r(d['all']['recall'])} | "
            f"{r(d['kind_accuracy'])} |"
        )
    return out


def docs_rows(models: list[str]) -> list[str]:
    out = [
        "### Non-academic documents (`docs/run.py`)",
        "",
        "| Model | Part | Statements | Findings precision | Findings recall | False alarms | "
        "Verdict accuracy |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for m in models:
        d = latest(HERE / "docs" / "results" / "fast", f"*-{slug(m)}.json")
        if not d:
            continue
        for part, s in [*d["by_part"].items(), ("**all**", d["overall"])]:
            out.append(
                f"| `{m}` | {part} | {s['statements']} | {r(s['findings_precision'])} | "
                f"{r(s['findings_recall'])} | {r(s['false_alarm_rate'])} | "
                f"{r(s['verdict_accuracy'])} |"
            )
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("models", nargs="+")
    a = ap.parse_args(argv)
    blocks = [
        papers_rows(a.models, "synthetic"),
        papers_rows(a.models, "papers"),
        docs_rows(a.models),
        deps_rows(a.models),
    ]
    print("\n\n".join("\n".join(b) for b in blocks))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
