"""Non-academic documents (PLAN_V4 phase 29, `evals/docs`): one fast-tier evaluation over every
document kind texclaim checks outside academic papers.

    python evals/docs/run.py --model cli:codex/gpt-6-luna      # fast tier (default), 300 s
    python evals/docs/run.py --model M --parts own,tables      # some parts only
    python evals/docs/run.py --rescore evals/docs/results/fast/<file>.json   # no model

Parts, run side by side within one deadline, each answering from an answer bank first:

- `own`: five projects checked with the `texclaim check` command line, as a user would, scored
  against `gold.jsonl` (every statement of each document is labelled):
  `policy` (examples/policy_en, a plain-text policy, compliance profile), `contract`
  (examples/contract_en, a Word memo `--against` the contract PDF, contract profile), `multi`
  (examples/multi_en, four Markdown pages, `--all`), `memo` (memo_en, a plain-text annual review,
  report profile; written for this evaluation) and `nota` (nota_es/nota.pdf, a Spanish PDF brief,
  statistics profile, `--corpus datos` with the INE-style tables of examples/statistics_es;
  written for this evaluation). Bank: `evals/docs/results/bank/answers.db`.
- `folder`, `tables`, `quotes`: the phase-27, 27b and 28 evaluations (`evals/corpus/run.py check`,
  `evals/tables/run.py`, `evals/quotes/run.py`, a Word compliance statement against a 40-file
  folder, the Spanish statistics brief against its tables, the HTML news article with its
  transcripts), run as they are with their own banks (so their tiers and this one share
  answers), their rows read back and scored the same way.

Every statement is scored on what a reader is shown: `flagged` = it has an open finding (a unit
finding, a contradiction across documents, or a free document check such as
ARITHMETIC_MISMATCH at its line); its verdict = the most severe verdict among its
findings, else Supported when one of its checks supports it, else Can't tell, else NONE (not
checked). Findings precision counts flagged statements that are errors among all flagged
statements, **including findings on statements the gold does not list** (`unlabelled`, also
printed); recall counts errors with a finding; false alarms are correct statements with a
finding. `either_side` statements (the other side of a contradiction between two pages, where a
person must decide which page is wrong) count in neither. Intervals are Wilson 95 %.

The plan's bar (PLAN_V4 section 9): findings precision >= 0.8 and false alarms <= 10 %.
Results: `results/fast/<date>-<model>.json` (fast) or `results/<date>-<model>.json` (full).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EVALS = HERE.parent
EX = ROOT / "examples"
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(EVALS))
import fasttier  # noqa: E402
from metrics import wilson  # noqa: E402

RESULTS = HERE / "results"
FLAG = {"CONTRADICTED", "PARTIALLY_SUPPORTED", "NOT_FOUND"}
SEVERITY = ["CONTRADICTED", "PARTIALLY_SUPPORTED", "NOT_FOUND", "UNCHECKABLE", "SUPPORTED"]
FINDING_KINDS = {"unit", "contradiction", "cascade", "claim"}

# name -> (source folder, files to leave out, extra folders to copy in, check arguments, kind)
PROJECTS: dict[str, tuple[Path, tuple[str, ...], dict[str, Path], list[str], str]] = {
    "policy": (EX / "policy_en", (), {}, ["--profile", "compliance"], "compliance"),
    "contract": (EX / "contract_en", (), {}, ["--against", "contract.pdf"], "contract"),
    "multi": (EX / "multi_en", (), {}, ["--all"], "multi-document"),
    "memo": (HERE / "memo_en", (), {}, ["--profile", "report"], "report"),
    "nota": (
        HERE / "nota_es",
        ("nota.md",),
        {"datos": EX / "statistics_es" / "datos"},
        ["--main", "nota.pdf", "--corpus", "datos", "--profile", "statistics"],
        "statistics (PDF)",
    ),
}
SUBEVALS = {  # part -> (script and arguments, kind)
    "folder": ([str(EVALS / "corpus" / "run.py"), "check"], "folder of documents"),
    "tables": ([str(EVALS / "tables" / "run.py")], "statistics (tables)"),
    "quotes": ([str(EVALS / "quotes" / "run.py")], "news (quotes)"),
}
PARTS = ("own", *SUBEVALS)


def gold() -> list[dict]:
    lines = (HERE / "gold.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(x) for x in lines if x.strip() and not x.startswith("#")]


def norm(s: str) -> str:
    s = (s or "").replace("’", "'").replace("“", '"').replace("”", '"')
    return " ".join(re.sub(r"\[@[^\]]*\]", "", s).split()).lower()


def _slug(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9.-]+", "_", model)


def _cli() -> list[str]:
    return [sys.executable, "-c", "from texclaim.cli import app; app()"]


# ---- own projects ---------------------------------------------------------------------------


def _copy(name: str, tmp: Path) -> Path:
    src, leave_out, extra, _args, _kind = PROJECTS[name]
    dst = tmp / name / src.name
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".texclaim", "texclaim_*", *leave_out))
    for sub, folder in extra.items():
        shutil.copytree(folder, dst / sub)
    return dst


def check_project(name: str, tmp: Path, model: str, concurrency: int) -> dict:
    paper = _copy(name, tmp)
    _src, _lo, _ex, args, _kind = PROJECTS[name]
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "src"),
        "TEXCLAIM_CACHE_DIR": str(tmp / name / "cache"),
    }
    cmd = [
        *_cli(),
        "check",
        str(paper),
        *args,
        "--model",
        model,
        "--offline",
        "--allow-tool-cli",
        "--concurrency",
        str(concurrency),
    ]
    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=tmp)
    rep_path = paper / "texclaim_report.json"
    rep = json.loads(rep_path.read_text(encoding="utf-8")) if rep_path.exists() else None
    return {
        "name": name,
        "exit": p.returncode,
        "seconds": round(time.time() - t0, 1),
        "report": rep,
        "stderr": (p.stderr or "")[-1500:],
    }


def _slim(rep: dict) -> dict:
    """What `score_project` reads, kept with the results (`--rescore` needs no model)."""
    ckeys = ("key", "text", "file", "line", "document", "effective_verdict")
    ukeys = (
        "claim_key",
        "claim_text",
        "bib_key",
        "verdict",
        "effective_verdict",
        "reason_code",
        "covered_by",
        "suppressed",
        "what_is_wrong",
        "document",
    )
    fkeys = (
        "kind",
        "id",
        "claim_key",
        "claim_text",
        "suppressed",
        "bib_key",
        "verdict",
        "effective_verdict",
        "code",
        "file",
        "line",
        "reason_code",
    )
    return {
        "run": {k: rep["run"].get(k) for k in ("status", "llm_calls", "llm_cost_usd")},
        "claims": [{k: c.get(k) for k in ckeys} for c in rep["claims"]],
        "units": [{k: u.get(k) for k in ukeys} for u in rep["units"]],
        "findings": [{k: f.get(k) for k in fkeys} for f in rep["findings"]],
        "integrity": [
            {k: i.get(k) for k in ("code", "file", "line", "group", "suppressed")}
            for i in rep.get("integrity", [])
            if i.get("group") == "document"
        ],
    }


def _worst(verdicts) -> str | None:
    vs = [v for v in verdicts if v]
    return min(vs, key=SEVERITY.index) if vs else None


def score_project(name: str, rep: dict) -> tuple[list[dict], list[dict]]:
    """(rows for the gold statements, unlabelled flagged statements)."""
    items = [g for g in gold() if g["doc"] == name]
    findings = [
        f
        for f in rep["findings"]
        if not f.get("suppressed") and f.get("kind", "unit") in FINDING_KINDS
    ]
    rows, seen = [], set()
    for g in items:
        want = norm(g["contains"])
        keys = {c["key"] for c in rep["claims"] if want in norm(c["text"])}
        units = [
            u
            for u in rep["units"]
            if u.get("claim_key") in keys or want in norm(u.get("claim_text"))
        ]
        keys |= {u["claim_key"] for u in units if u.get("claim_key")}
        seen |= keys
        mine = [
            f
            for f in findings
            if f.get("claim_key") in keys or (f.get("claim_text") and want in norm(f["claim_text"]))
        ]
        # the free document checks (amounts, dates, clauses, arithmetic) at the statement's line
        # are shown to the reader too; they never change a verdict, so they count as a flag only
        where = {(c["file"], c["line"]) for c in rep["claims"] if c["key"] in keys}
        docs = sorted(
            {
                i["code"]
                for i in rep.get("integrity", [])
                if i.get("group") == "document"
                and not i.get("suppressed")
                and (i.get("file"), i.get("line")) in where
            }
        )
        flagged = bool(mine) or bool(docs)
        if mine:
            got = (
                _worst(
                    f.get("effective_verdict") or f.get("verdict")
                    for f in mine
                    if f["kind"] == "unit"
                )
                or "CONTRADICTED"
            )
        elif any((u.get("effective_verdict") or u["verdict"]) == "SUPPORTED" for u in units):
            got = "SUPPORTED"
        elif units:
            got = "UNCHECKABLE"
        else:
            got = "NONE"
        rows.append(
            {
                "part": "own",
                "doc": name,
                "id": g["id"],
                "error": g["error"],
                "either_side": bool(g.get("either_side")),
                "flagged": flagged,
                "got": got,
                "ok": got in g["accept"],
                "accept": g["accept"],
                "units": [
                    (
                        u["bib_key"],
                        u.get("effective_verdict") or u["verdict"],
                        u.get("reason_code"),
                        bool(u.get("covered_by")),
                    )
                    for u in units
                ],
                "findings": [
                    f.get("kind") + ":" + str(f.get("bib_key") or f.get("code")) for f in mine
                ]
                + [f"document:{c}" for c in docs],
            }
        )
    extra: dict[str, dict] = {}
    for f in findings:
        k = f.get("claim_key")
        if k and k not in seen:
            text = next(
                (c["text"] for c in rep["claims"] if c["key"] == k), f.get("claim_text") or ""
            )
            extra.setdefault(
                k, {"part": "own", "doc": name, "key": k, "text": text[:160], "findings": []}
            )["findings"].append(f.get("kind") + ":" + str(f.get("bib_key") or f.get("code")))
    return rows, list(extra.values())


# ---- the folder, tables and quotes evaluations ---------------------------------------------


def run_subeval(part: str, model: str, args, concurrency: int, left: float) -> dict:
    script, _kind = SUBEVALS[part]
    cmd = [sys.executable, *script, "--model", model, "--concurrency", str(concurrency)]
    if args.full:
        cmd.append("--full")
    else:
        cmd += ["--deadline", f"{max(1.0, left):.0f}", "--margin", str(args.margin)]
    env = {k: v for k, v in os.environ.items() if not k.startswith("TEXCLAIM_ANSWER_BANK")}
    env["PYTHONPATH"] = str(ROOT / "src")
    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=ROOT)
    summary = {}
    for ln in reversed(p.stdout.splitlines()):
        if ln.startswith("FAST_SUMMARY "):
            summary = json.loads(ln[len("FAST_SUMMARY ") :])
            break
    folder = {"folder": "corpus", "tables": "tables", "quotes": "quotes"}[part]
    label = "" if args.full else "-fast"
    path = EVALS / folder / "results" / f"{date.today().isoformat()}-{_slug(model)}{label}.json"
    res = (
        json.loads(path.read_text(encoding="utf-8"))
        if path.exists() and p.returncode in (0, 3)
        else None
    )
    return {
        "name": part,
        "exit": p.returncode,
        "seconds": round(time.time() - t0, 1),
        "summary": summary,
        "result": res,
        "result_file": str(path),
        "stderr": (p.stderr or p.stdout or "")[-1500:],
    }


def rows_of_subeval(part: str, res: dict) -> list[dict]:
    """The sub-evaluation's rows in the common shape."""
    out = []
    for r in res.get("rows", []):
        if part == "folder":
            err, flagged, got, ok = r["want"] in FLAG, r["finding"], r["got"], r["ok"]
        elif part == "tables":
            err = bool(r["error"]) or r["want"] == "NO_DATA"
            flagged, got, ok = r["finding"], r["got"], r["ok"]
        else:  # quotes: verdict items only (attribution targets are scored separately)
            if "verdict_ok" not in r:
                continue
            err, got, ok = bool(r["error"]), r["verdict"], r["verdict_ok"]
            flagged = got in FLAG
        out.append(
            {
                "part": part,
                "doc": part,
                "id": r["id"],
                "error": err or None,
                "either_side": False,
                "flagged": bool(flagged),
                "got": got,
                "ok": bool(ok),
            }
        )
    return out


# ---- metrics --------------------------------------------------------------------------------


def ratio(k: int, n: int) -> dict:
    lo, hi = wilson(k, n)
    return {
        "value": round(k / n, 3) if n else None,
        "k": k,
        "n": n,
        "ci95": [round(lo, 3), round(hi, 3)],
    }


def summarize(rows: list[dict], unlabelled: int = 0) -> dict:
    scored = [r for r in rows if not r["either_side"]]
    errs = [r for r in scored if r["error"]]
    good = [r for r in scored if not r["error"]]
    flagged = [r for r in scored if r["flagged"]]
    return {
        "statements": len(rows),
        "errors": len(errs),
        "findings_precision": ratio(
            sum(1 for r in flagged if r["error"]), len(flagged) + unlabelled
        ),
        "findings_recall": ratio(sum(r["flagged"] for r in errs), len(errs)),
        "false_alarm_rate": ratio(sum(r["flagged"] for r in good), len(good)),
        "verdict_accuracy": ratio(sum(r["ok"] for r in rows), len(rows)),
        "unlabelled_findings": unlabelled,
    }


def _fmt(d: dict) -> str:
    if d["value"] is None:
        return "-"
    return f"{d['value']:.2f} ({d['k']}/{d['n']}; {d['ci95'][0]:.2f}-{d['ci95'][1]:.2f})"


def table(res: dict) -> str:
    lines = [
        "| Part | Kind | Statements | Errors | Findings precision | Findings recall | "
        "False alarms | Verdict accuracy | Unlabelled findings |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name, s in [*res["by_part"].items(), ("all", res["overall"])]:
        kind = KIND.get(name, "")
        lines.append(
            f"| {name} | {kind} | {s['statements']} | {s['errors']} | "
            f"{_fmt(s['findings_precision'])} | {_fmt(s['findings_recall'])} | "
            f"{_fmt(s['false_alarm_rate'])} | {_fmt(s['verdict_accuracy'])} | "
            f"{s['unlabelled_findings']} |"
        )
    return "\n".join(lines)


KIND = {n: p[4] for n, p in PROJECTS.items()} | {n: s[1] for n, s in SUBEVALS.items()}


def assemble(model: str, rows: list[dict], unlabelled: list[dict], runs: list[dict]) -> dict:
    parts = sorted({r["doc"] for r in rows}, key=list(KIND).index)
    by_part = {
        p: summarize(
            [r for r in rows if r["doc"] == p], sum(1 for u in unlabelled if u["doc"] == p)
        )
        for p in parts
    }
    overall = summarize(rows, len(unlabelled))
    fp, fa = overall["findings_precision"]["value"], overall["false_alarm_rate"]["value"]
    return {
        "model": model,
        "date": date.today().isoformat(),
        "by_part": by_part,
        "overall": overall,
        "bar": {
            "findings_precision>=0.8": fp is not None and fp >= 0.8,
            "false_alarms<=0.10": fa is not None and fa <= 0.10,
        },
        "runs": runs,
        "rows": rows,
        "unlabelled": unlabelled,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--model", default="")
    fasttier.add_args(ap, RESULTS / "bank" / "answers.db")
    ap.add_argument("--parts", default=",".join(PARTS), help="own,folder,tables,quotes")
    ap.add_argument("--projects", default=",".join(PROJECTS), help="the `own` projects")
    ap.add_argument("--rescore", default="", help="score a saved results file again (no model)")
    ap.add_argument(
        "--keep",
        type=Path,
        default=None,
        help="check the projects in this folder and keep it (full reports)",
    )
    a = ap.parse_args(argv)
    if a.rescore:
        old = json.loads(Path(a.rescore).read_text(encoding="utf-8"))
        rows = [r for r in old["rows"] if r["part"] != "own"]
        unl: list[dict] = []
        for name, rep in old.get("reports", {}).items():
            r, u = score_project(name, rep)
            rows += r
            unl += u
        res = assemble(old["model"], rows, unl, old["runs"])
        print(table(res))
        return 0
    if not a.model:
        ap.error("--model is required")
    parts = [p for p in a.parts.split(",") if p]
    projects = [p for p in a.projects.split(",") if p] if "own" in parts else []
    tier = fasttier.setup(a, a.model, "docs")
    # calls in flight: `--concurrency` split evenly over the projects and parts, at least 3 each
    # (a part whose answers are all banked asks nothing, so the split only matters cold)
    n_sub = sum(p in SUBEVALS for p in parts)
    share = max(3, tier.concurrency // max(1, len(projects) + n_sub))
    per_project = per_sub = share
    end = tier.deadline.end
    rows: list[dict] = []
    unlabelled: list[dict] = []
    reports: dict[str, dict] = {}
    runs: list[dict] = []
    with tempfile.TemporaryDirectory() as d, ThreadPoolExecutor(max_workers=8) as ex:
        tmp = Path(d)
        if a.keep:
            shutil.rmtree(a.keep, ignore_errors=True)
            a.keep.mkdir(parents=True)
            tmp = a.keep.resolve()
        futs = [ex.submit(check_project, n, tmp, a.model, per_project) for n in projects]
        futs += [
            ex.submit(run_subeval, p, a.model, a, per_sub, (end - time.time()) if end else 0)
            for p in parts
            if p in SUBEVALS
        ]
        for f in futs:
            out = f.result()
            name = out["name"]
            info = {"part": name, "exit": out["exit"], "seconds": out["seconds"]}
            if name in PROJECTS:
                rep = out["report"]
                if rep is None:
                    info["error"] = out["stderr"]
                else:
                    info |= {"status": rep["run"]["status"], "llm_calls": rep["run"]["llm_calls"]}
                    reports[name] = _slim(rep)
                    r, u = score_project(name, rep)
                    rows += r
                    unlabelled += u
            else:
                s = out["summary"]
                info |= {
                    "status": "completed" if s.get("complete") else "incomplete",
                    "llm_calls": s.get("calls"),
                    "hits": s.get("hits"),
                    "misses": s.get("misses"),
                }
                if out["result"] is None:
                    info["error"] = out["stderr"]
                else:
                    rows += rows_of_subeval(name, out["result"])
            runs.append(info)
    res = assemble(a.model, rows, unlabelled, runs)
    res["mode"] = "full" if a.full else "fast"
    res["seconds"] = round(time.time() - tier.t0, 1)
    res["reports"] = reports
    out_dir = RESULTS if a.full else RESULTS / "fast"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{res['date']}-{_slug(a.model)}.json"
    path.write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(table(res))
    print()
    for r in runs:
        print(
            f"{r['part']}: {r.get('status', 'failed')}, {r['seconds']} s, "
            f"{r.get('llm_calls')} model calls"
            + (f"; ERROR {r['error'][-300:]}" if r.get("error") else "")
        )
    for r in rows:
        if not r["ok"] or (r["flagged"] != bool(r["error"]) and not r["either_side"]):
            print(
                "miss",
                r["doc"],
                r["id"],
                "error" if r["error"] else "correct",
                "flagged" if r["flagged"] else "-",
                r["got"],
                r.get("units", ""),
            )
    for u in unlabelled:
        print("unlabelled finding", u["doc"], u["key"], u["findings"], u["text"])
    print(f"bar: {res['bar']}; results: {path}")
    complete = all(r.get("status") == "completed" for r in runs)
    # the model calls of the whole tier: this run's own and those of the folder, tables and
    # quotes parts (each counts its own bank)
    use = tier.usage()
    sub = [r for r in runs if r["part"] in SUBEVALS]
    tier.finish(
        complete=complete,
        calls=use["calls"] + sum(r.get("misses") or 0 for r in sub),
        hits=use["hits"] + sum(r.get("hits") or 0 for r in sub),
        misses=use["misses"] + sum(r.get("misses") or 0 for r in sub),
    )
    return 0 if complete else 3


if __name__ == "__main__":
    raise SystemExit(main())
