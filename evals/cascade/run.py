"""Cascade scenarios with gold links: `make eval-cascade` (PLAN_V4 §9, phase 25).

Each file in evals/cascade/scenarios/ describes claims (their unit verdicts, optional kind), gold
links and a sequence of steps. A step may set or clear human verdicts (`human`: key -> verdict or
null) and run re-checks (`recheck_results`: [key, verdict] in the order of the topological pass;
each result is stored under the claim's context at that moment, as `check --recheck cascaded`
does). After every step the expected effective verdicts, sources, notes, causes and roots must
match, and so must the set of claims offered for a re-check. Every scenario must pass (the
cascade is deterministic): `make test` runs them through tests/test_cascade.py.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "src"))  # this checkout's texclaim
SCENARIOS = HERE / "scenarios"


def _inputs(data: dict, human: dict, contexts: dict):
    from texclaim.deps.cascade import ClaimIn, ContextResult, LinkIn, UnitIn

    claims, units = [], {}
    for key, c in data["claims"].items():
        claims.append(ClaimIn(key, key, c.get("text", ""), c.get("kind")))
        lst = []
        for bib, spec in c.get("units", {}).items():
            if isinstance(spec, str):
                spec = {"verdict": spec}
            ctx = tuple(
                ContextResult(h, dict(prem), v) for h, (prem, v) in contexts.get(key, {}).items()
            )
            lst.append(UnitIn(bib, spec["verdict"], bool(spec.get("human")),
                              spec.get("function", "SUPPORTS_CLAIM" if bib != "@self" else None),
                              bool(spec.get("covers")), ctx if bib == "@self" else ()))  # fmt: skip
        units[key] = lst
    links = [LinkIn(x[0], x[1], x[2], x[3] if len(x) > 3 else None, bool(x[4:5] and x[4]))
             for x in data["links"]]  # fmt: skip
    return claims, units, {k: v for k, v in human.items() if v}, links


def _compute(data: dict, human: dict, contexts: dict):
    from texclaim.deps.cascade import compute

    return compute(*_inputs(data, human, contexts))


def run_scenario(data: dict) -> list[str]:
    """Failures of one scenario (empty when it passes)."""
    human: dict = {}
    contexts: dict = {}  # claim -> context hash -> (premises, verdict)
    fails: list[str] = []
    history: list[dict] = []
    for i, step in enumerate(data["steps"]):
        human.update(step.get("human") or {})
        out = _compute(data, human, contexts)
        for key, verdict in step.get("recheck_results") or []:
            st = out[key]
            if not st.recheck:
                fails.append(f"step {i}: {key} was not offered for a re-check")
            prem = {p: e["value"] for p, e in st.context.items()}
            contexts.setdefault(key, {})[st.context_hash] = (prem, verdict)
            out = _compute(data, human, contexts)
        for key, want in (step.get("expect") or {}).items():
            st = out[key]
            where = f"step {i} ({step.get('event', '')}): {key}"
            if "effective" in want and st.effective != want["effective"]:
                fails.append(f"{where}: effective {st.effective}, expected {want['effective']}")
            if "source" in want and st.source != want["source"]:
                fails.append(f"{where}: source {st.source}, expected {want['source']}")
            codes = {n["code"] for n in st.notes}
            for code in want.get("notes", []):
                if code not in codes:
                    fails.append(f"{where}: note {code} missing (has {sorted(codes)})")
            for code in want.get("not_notes", []):
                if code in codes:
                    fails.append(f"{where}: unexpected note {code}")
            if "because" in want and [b["premise"] for b in st.because] != want["because"]:
                fails.append(f"{where}: because {[b['premise'] for b in st.because]}, "
                             f"expected {want['because']}")  # fmt: skip
            if "root" in want and sorted(st.root) != sorted(want["root"]):
                fails.append(f"{where}: root {st.root}, expected {want['root']}")
        if "recheck" in step:
            got = sorted(k for k, st in out.items() if st.recheck)
            if got != sorted(step["recheck"]):
                fails.append(f"step {i}: re-check offered for {got}, expected {step['recheck']}")
        if "person" in step:
            got = sorted(k for k, st in out.items() if st.recheck and st.person)
            if got != sorted(step["person"]):
                fails.append(f"step {i}: person-caused offers {got}, expected {step['person']}")
        snap = {k: (st.effective, st.source, sorted(n["code"] for n in st.notes))
                for k, st in out.items()}  # fmt: skip
        if "same_as_step" in step and snap != history[step["same_as_step"]]:
            fails.append(f"step {i}: not the same as step {step['same_as_step']}")
        history.append(snap)
    return fails


def load() -> list[tuple[str, dict]]:
    return [(f.name, json.loads(f.read_text(encoding="utf-8")))
            for f in sorted(SCENARIOS.glob("*.json"))]  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.parse_args(argv)
    total = passed = 0
    for name, data in load():
        total += 1
        fails = run_scenario(data)
        passed += not fails
        print(f"{'PASS' if not fails else 'FAIL'}  {name}: {data['name']}")
        for f in fails:
            print(f"      {f}")
    print(f"{passed}/{total} scenarios pass")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
