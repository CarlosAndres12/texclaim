"""Build the sealed held-out set for the link checks (PLAN_LINKS.md §4, phase L2).

The documents, labels and gold live outside the repository in `~/texclaim-holdout/` (or
`$TEXCLAIM_HOLDOUT`); tranche B in its `tranche-b/` subfolder. This script prints counts and
aggregate agreement only, never document text, labels or per-link results.

    python evals/holdout/build.py freeze              # hash the frozen texts (FROZEN.sha256)
    python evals/holdout/build.py calibrate --round 1 # two labelers + adjudicator on 2 dev papers
    python evals/holdout/build.py write [IDS...]      # writers (natural, stress, tranche B)
    python evals/holdout/build.py real                # real documents by REAL_RULE.md
    python evals/holdout/build.py label [IDS...]      # two labelers + adjudicator per document
    python evals/holdout/build.py check [IDS...]      # one full check (internal checks on)
    python evals/holdout/build.py gold                # gold, hard negatives, agreement
    python evals/holdout/build.py manifest            # evals/holdout/MANIFEST.sha256

Writers, labelers and the adjudicator are Gemini models through `agy` (`agents.py`), each call
from an empty temporary folder with the frozen prompt filled in verbatim. The full checks use
`cli:codex/gpt-6-luna` with the texclaim cache inside the sealed folder.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(HERE))

import agents  # noqa: E402
import stats  # noqa: E402
from anchors import Index, load_claims  # noqa: E402

SEALED = Path(os.environ.get("TEXCLAIM_HOLDOUT") or Path.home() / "texclaim-holdout")
CHECK_MODEL = "cli:codex/gpt-6-luna"
FROZEN_FILES = [
    "GUIDELINES.md",
    "REAL_RULE.md",
    "prompts/preamble.md",
    "specs.json",
    "prompts/writer_natural.md",
    "prompts/writer_stress.md",
    "prompts/writer_intent.md",
    "prompts/labeler.md",
    "prompts/adjudicator.md",
    "calibration/suncast_en/main.tex",
    "calibration/suncast_en/refs.bib",
]
DECISION = ("natural", "real")
NEG_TARGET = 40
NEG_MIN = 30


# ---- frozen texts --------------------------------------------------------------------------
def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_freeze(_a) -> None:
    lines = [f"{sha256(HERE / f)}  {f}" for f in FROZEN_FILES]
    (HERE / "FROZEN.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"froze {len(lines)} texts")


def check_frozen() -> None:
    want = {}
    for ln in (HERE / "FROZEN.sha256").read_text(encoding="utf-8").splitlines():
        if ln.strip():
            h, f = ln.split(None, 1)
            want[f.strip()] = h
    bad = [f for f, h in want.items() if sha256(HERE / f) != h]
    if bad or set(want) != set(FROZEN_FILES):
        raise SystemExit(f"frozen texts changed since FROZEN.sha256: {bad}; re-freeze first")


def frozen(name: str) -> str:
    return (HERE / name).read_text(encoding="utf-8")


def prompt_of(template: str, **values: str) -> str:
    """The frozen preamble, then the frozen template with its placeholders filled verbatim."""
    return frozen("prompts/preamble.md") + agents.fill(frozen(template), **values)


def specs() -> dict:
    return json.loads(frozen("specs.json"))


# ---- sealed layout ---------------------------------------------------------------------------
def area(stratum: str) -> Path:
    return SEALED / "tranche-b" if stratum == "tranche-b" else SEALED


def meta_path(base: Path, doc: str) -> Path:
    return base / "meta" / f"{doc}.json"


def load_meta(base: Path, doc: str) -> dict:
    p = meta_path(base, doc)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def save_meta(base: Path, doc: str, **upd) -> dict:
    m = load_meta(base, doc)
    m.update(upd)
    p = meta_path(base, doc)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(m, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return m


def all_docs(include_b: bool = True) -> list[tuple[str, str, Path]]:
    """(doc id, stratum, base folder) of every document built so far."""
    out = []
    bases = [SEALED] + ([SEALED / "tranche-b"] if include_b else [])
    for base in bases:
        for p in sorted((base / "meta").glob("*.json")):
            m = json.loads(p.read_text(encoding="utf-8"))
            out.append((p.stem, m.get("stratum", "?"), base))
    return out


def calls_log(base: Path) -> Path:
    return base / "calls.jsonl"


def document_text(folder: Path) -> tuple[str, str]:
    """The text the labelers see, and its format: the main file as texclaim reads it."""
    from texclaim.formats import docx_to_markdown

    for name, fmt in (("main.tex", "LaTeX"), ("main.md", "Markdown"), ("main.docx", "Word")):
        p = folder / name
        if p.exists():
            if fmt == "Word":
                return docx_to_markdown(p), "Word document, converted to Markdown"
            return p.read_text(encoding="utf-8"), fmt
    raise FileNotFoundError(f"no main file in {folder}")


# ---- writers ---------------------------------------------------------------------------------
def write_one(spec: dict, roles: dict, notes: dict) -> str:
    base = area(spec["stratum"])
    doc = spec["id"]
    if (base / "docs" / doc).is_dir() and load_meta(base, doc).get("written"):
        return f"{doc}: already written"
    template = "prompts/writer_stress.md" if spec.get("stress") else "prompts/writer_natural.md"
    prompt = prompt_of(template, genre=spec["genre"], topic=spec["topic"],
                       language=spec["language"], format=spec["format"],
                       length=spec["length"], format_note=notes[spec["note"]])  # fmt: skip
    model = roles["writer"]
    log = calls_log(base)

    def attempt():
        res = agents.call(prompt, model, log=log, role="writer", doc=doc, timeout=3600)
        files = agents.parse_files(res["text"])
        for ext in (".tex", ".md"):  # one main file under another name
            named = [n for n in files if n.endswith(ext)]
            if f"main{ext}" not in files and len(named) == 1:
                files[f"main{ext}"] = files.pop(named[0])
        if not any(n in files for n in ("main.tex", "main.md")):
            raise ValueError("the writer gave no main file")
        return res, files

    res, files = agents.with_retries(attempt)
    src = base / "source" / doc
    shutil.rmtree(src, ignore_errors=True)
    src.mkdir(parents=True)
    for name, body in files.items():
        (src / name).write_text(body, encoding="utf-8")
    dst = base / "docs" / doc
    shutil.rmtree(dst, ignore_errors=True)
    dst.mkdir(parents=True)
    if spec.get("convert") == "docx":
        subprocess.run(["pandoc", str(src / "main.md"), "-f", "markdown", "-o",
                        str(dst / "main.docx")], check=True)  # fmt: skip
    else:
        for name in files:
            shutil.copy2(src / name, dst / name)
    save_meta(base, doc, id=doc, stratum=spec["stratum"], spec=spec, writer_model=model,
              written=datetime.now(UTC).isoformat(timespec="seconds"),
              writer_seconds=res["seconds"], files=sorted(os.listdir(dst)),
              writer_conversation=res["conversation_id"], intent=False)  # fmt: skip
    print(f"{doc}: written ({len(files)} files, {res['seconds']:.0f} s)", flush=True)
    intent_one(base, doc)
    return f"{doc}: written ({len(files)} files, {res['seconds']:.0f} s)"


def intent_one(base: Path, doc: str) -> str:
    """The writer's intended links: a second turn of the writer's own conversation."""
    m = load_meta(base, doc)
    if m.get("intent") or not m.get("writer_conversation"):
        return f"{doc}: intent {'present' if m.get('intent') else 'impossible (no conversation)'}"
    try:
        r2 = agents.with_retries(lambda: agents.call(
            prompt_of("prompts/writer_intent.md"), m["writer_model"], log=calls_log(base),
            role="writer-intent", doc=doc, conversation=m["writer_conversation"],
            timeout=1800))  # fmt: skip
        intent = agents.parse_json(r2["text"])
    except (agents.AgentError, ValueError) as e:
        return f"{doc}: intended links not obtained ({e})"
    p = base / "intent" / f"{doc}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(intent, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    save_meta(base, doc, intent=True)
    return f"{doc}: intent saved"


def cmd_intent(a) -> None:
    for doc, s, base in all_docs():
        if s != "real" and (not a.ids or doc in a.ids):
            print(intent_one(base, doc), flush=True)


def cmd_write(a) -> None:
    check_frozen()
    sp = specs()
    todo = [d for d in sp["documents"] if not a.ids or d["id"] in a.ids]
    with ThreadPoolExecutor(a.jobs) as ex:
        for msg in ex.map(lambda d: _safe(write_one, d, sp["roles"], sp["format_notes"]), todo):
            print(msg, flush=True)


def _safe(fn, *args):
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001 - report and go on with the other documents
        return f"{args[0]['id'] if isinstance(args[0], dict) else args[0]}: FAILED {e}"


# ---- labelers and adjudicator ----------------------------------------------------------------
def run_role(prompt: str, role: str, roles: dict, log: Path, doc: str, check) -> dict:
    """One role's call (with retries); if the reply hits the output limit, once more with the
    role's fallback model from specs.json. `check` parses and validates the reply text."""
    models = [roles[role]] + ([roles["fallback"][role]] if roles.get("fallback", {}).get(role)
                              else [])  # fmt: skip
    last = None
    for model in models:

        def attempt(model=model):
            res = agents.call(prompt, model, log=log, role=role, doc=doc)
            d = check(res["text"])
            d["_model"] = model
            d["_seconds"] = res["seconds"]
            return d

        try:
            return agents.with_retries(attempt)
        except agents.OutputLimitError as e:
            last = e
    raise last or agents.AgentError("no model")


def _links_json(text: str) -> dict:
    d = agents.parse_json(text)
    if not isinstance(d.get("links"), list):
        raise ValueError("no links list")
    return d


def label_doc(text: str, fmt: str, doc: str, roles: dict, log: Path, out: Path) -> str:
    """Two labelers in parallel, then the adjudicator; results in out/{l1,l2,adj}.json."""
    out.mkdir(parents=True, exist_ok=True)
    guideline = frozen("GUIDELINES.md")
    prompt = prompt_of("prompts/labeler.md", guideline=guideline, format=fmt, document=text)

    def labeler(role: str) -> dict:
        p = out / f"{role}.json"
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))

        d = run_role(prompt, f"labeler_{role[-1]}", roles, log, doc, _links_json)
        p.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return d

    with ThreadPoolExecutor(2) as ex:
        l1, l2 = ex.map(labeler, ["l1", "l2"])
    p = out / "adj.json"
    if not p.exists():
        swap = int(hashlib.sha256(doc.encode()).hexdigest(), 16) % 2 == 1
        la, lb = (l2, l1) if swap else (l1, l2)

        def strip(d: dict) -> str:
            return json.dumps({"links": d.get("links", []), "non_links": d.get("non_links", [])},
                              ensure_ascii=False, indent=1)  # fmt: skip

        aprompt = prompt_of("prompts/adjudicator.md", guideline=guideline, format=fmt,
                            document=text, labeling_a=strip(la), labeling_b=strip(lb))  # fmt: skip

        d = run_role(aprompt, "adjudicator", roles, log, doc, _links_json)
        d["_a_is"] = "l2" if swap else "l1"
        p.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return f"{doc}: labelled"


def cmd_label(a) -> None:
    check_frozen()
    roles = specs()["roles"]
    todo = [(d, s, b) for d, s, b in all_docs() if not a.ids or d in a.ids]
    if not a.ids:
        todo = [(d, s, b) for d, s, b in todo if s != "tranche-b" or a.tranche_b]

    def one(item):
        doc, _s, base = item
        try:
            text, fmt = document_text(base / "docs" / doc)
            msg = label_doc(text, fmt, doc, roles, calls_log(base), base / "labels" / doc)
            save_meta(base, doc, labelled=datetime.now(UTC).isoformat(timespec="seconds"),
                      labeler_models=[roles["labeler_1"], roles["labeler_2"]],
                      adjudicator_model=roles["adjudicator"])  # fmt: skip
            return msg
        except Exception as e:  # noqa: BLE001
            return f"{doc}: FAILED {e}"

    with ThreadPoolExecutor(a.jobs) as ex:
        for msg in ex.map(one, todo):
            print(msg, flush=True)


# ---- full texclaim checks ----------------------------------------------------------------------
CHECK_CONFIG = """# Full check for the held-out set (evals/holdout/build.py): no link checks here.
[dependencies]
detect = "off"
verify = "off"
"""


def texclaim_cmd() -> list[str]:
    return [sys.executable, "-c", "from texclaim.cli import app; app()"]


def check_doc(doc: str, base: Path, model: str) -> str:
    work = base / "work" / doc
    rep = work / "texclaim_report.json"
    if rep.exists():
        return f"{doc}: already checked"
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(base / "docs" / doc, work)
    (work / ".texclaim").mkdir(exist_ok=True)
    (work / ".texclaim" / "config.toml").write_text(CHECK_CONFIG, encoding="utf-8")
    env = {**os.environ, "TEXCLAIM_CACHE_DIR": str(SEALED / "cache"),
           "PYTHONPATH": str(REPO / "src")}  # fmt: skip
    t0 = time.time()
    p = subprocess.run(texclaim_cmd() + ["check", str(work), "--model", model, "--internal",
                                         "--offline", "--fail-on", "none"],
                       capture_output=True, text=True, env=env)  # fmt: skip
    secs = time.time() - t0
    if not rep.exists():
        return f"{doc}: check FAILED (exit {p.returncode}); see {work}/.texclaim/logs"
    r = json.loads(rep.read_text(encoding="utf-8"))
    run = r.get("run", {})
    n = len(r.get("claims", []))
    save_meta(base, doc, checked=datetime.now(UTC).isoformat(timespec="seconds"),
              check_model=model, check_seconds=round(secs), check_calls=run.get("llm_calls"),
              check_status=run.get("status"), statements=n,
              tool_version=run.get("tool_version"))  # fmt: skip
    return f"{doc}: checked ({n} statements, {run.get('llm_calls')} calls, {secs / 60:.0f} min)"


def cmd_check(a) -> None:
    if a.model != CHECK_MODEL and not a.any_model:
        raise SystemExit(f"the held-out checks use {CHECK_MODEL}")
    todo = [(d, s, b) for d, s, b in all_docs() if (not a.ids or d in a.ids)
            and (s != "tranche-b" or a.tranche_b)]  # fmt: skip
    with ThreadPoolExecutor(a.jobs) as ex:
        for msg in ex.map(lambda x: check_doc(x[0], x[2], a.model), todo):
            print(msg, flush=True)


# ---- gold, hard negatives and agreement ---------------------------------------------------------
KINDS = ("repeats", "restates", "derives")


def norm_link(x: dict) -> dict | None:
    kind = str(x.get("kind") or "derives").strip().lower()
    if kind not in KINDS:
        kind = "derives"
    g = x.get("group")
    return {"dependent": x.get("dependent"), "premise": x.get("premise"), "kind": kind,
            "required": bool(x.get("required", True)), "group": str(g) if g else None,
            "overstates": bool(x.get("overstates")), "uncertain": bool(x.get("uncertain")),
            "source": x.get("source")}  # fmt: skip


def mapped(idx: Index, links: list[dict], a: str = "dependent", b: str = "premise"):
    """[(dep key, premise key, link)], and the number of unreachable ends."""
    out, lost = [], 0
    for x in links or []:
        d, p = idx.end(x.get(a)), idx.end(x.get(b))
        lost += (d is None) + (p is None)
        if d is not None and p is not None and d.key != p.key:
            out.append((d.key, p.key, x))
    return out, lost


def anchor_for(idx: Index, key: str) -> dict:
    """A quote anchor that maps back to this claim."""
    c = idx.by_key[key]
    for occ in range(1, 20):
        hit = idx.find(c.text, occ)
        if hit is not None and hit.key == key:
            return {"quote": c.text, "occurrence": occ}
        if hit is None:
            break
    return {"quote": c.text, "occurrence": 1}


def closure(pairs: set[tuple[str, str]]) -> set[tuple[str, str]]:
    succ: dict[str, set[str]] = {}
    for d, p in pairs:
        succ.setdefault(d, set()).add(p)
    out = set()
    for d in list(succ):
        stack, seen = list(succ[d]), set()
        while stack:
            x = stack.pop()
            if x in seen:
                continue
            seen.add(x)
            out.add((d, x))
            stack.extend(succ.get(x, ()))
    return out


_NUM = re.compile(r"\d+(?:[.,]\d+)?")
_STOP = set("that this with from were have been their there which these those about after "
            "before other than more most also into over under between while where when such "
            "para como entre sobre desde hasta este esta estos estas pero tiene fueron "
            "cuando donde segun según durante".split())  # fmt: skip


def _numbers(text: str) -> set[str]:
    return {n.replace(",", ".") for n in _NUM.findall(text) if len(n.replace(",", "")) >= 2}


def _content(c) -> set[str]:
    return {t for t in c.toks if len(t) >= 4 and not t[0].isdigit() and t not in _STOP}


def negatives(idx: Index, gold: set[tuple[str, str]], required: set[tuple[str, str]],
              nonlinks: list[tuple[str, str, str]], doc: str) -> list[dict]:  # fmt: skip
    """Hard negative pairs (dependent, premise) by rule: reversed gold links, labeler-confirmed
    non-links (decoys), same-number and same-topic pairs, and transitive non-links (siblings
    and co-premises). None of them is a gold link or a chain of gold links."""
    t = closure(gold)
    linked = t | {(p, d) for d, p in t}
    rng = random.Random(int(hashlib.sha256(doc.encode()).hexdigest()[:8], 16))
    claims = [c for c in idx.claims if c.unit_kind != "heading"]
    pos = {c.key: c.pos for c in claims}

    def direction(a: str, b: str) -> tuple[str, str]:
        ca, cb = idx.by_key[a], idx.by_key[b]
        ra = ca.role in ("abstract", "conclusion")
        rb = cb.role in ("abstract", "conclusion")
        if ra != rb:
            return (a, b) if ra else (b, a)
        return (a, b) if pos[a] > pos[b] else (b, a)

    pools: dict[str, list[tuple[str, str]]] = {k: [] for k in
                                               ("reversed", "decoy", "same_number", "same_topic",
                                                "transitive")}  # fmt: skip
    for d, p in sorted(required):
        if (p, d) not in t:
            pools["reversed"].append((p, d))
    for a, b, _why in nonlinks:
        if (a, b) not in t and a != b:
            pools["decoy"].append((a, b))
    nums = {c.key: _numbers(c.text) for c in claims}
    cont = {c.key: _content(c) for c in claims}
    keys = [c.key for c in claims]
    for i, a in enumerate(keys):
        for b in keys[i + 1 :]:
            if (a, b) in linked:
                continue
            if nums[a] & nums[b]:
                pools["same_number"].append(direction(a, b))
            ca, cb = cont[a], cont[b]
            if ca and cb and len(ca & cb) / len(ca | cb) >= 0.35:
                pools["same_topic"].append(direction(a, b))
    by_premise: dict[str, list[str]] = {}
    by_dep: dict[str, list[str]] = {}
    for d, p in gold:
        by_premise.setdefault(p, []).append(d)
        by_dep.setdefault(d, []).append(p)
    for group in list(by_premise.values()) + list(by_dep.values()):
        for i, a in enumerate(sorted(group)):
            for b in sorted(group)[i + 1 :]:
                if (a, b) not in linked:
                    pools["transitive"].append(direction(a, b))
    quota = {"reversed": 12, "decoy": 12, "same_number": 8, "same_topic": 8, "transitive": 8}
    chosen: dict[tuple[str, str], str] = {}
    for kind, items in pools.items():
        items = sorted(set(items))
        rng.shuffle(items)
        pools[kind] = items
        for pair in items[: quota[kind]]:
            chosen.setdefault(pair, kind)
    order = ["transitive", "same_topic", "same_number", "decoy", "reversed"]
    while len(chosen) < NEG_TARGET and any(pools[k] for k in order):
        for k in order:
            while pools[k]:
                pair = pools[k].pop()
                if pair not in chosen:
                    chosen[pair] = k
                    break
            if len(chosen) >= NEG_TARGET:
                break
    return [{"dependent": anchor_for(idx, a), "premise": anchor_for(idx, b), "type": k}
            for (a, b), k in chosen.items()]  # fmt: skip


def gold_doc(doc: str, base: Path) -> dict | None:
    labels = base / "labels" / doc
    db = base / "work" / doc / ".texclaim" / "state.db"
    if not (labels / "adj.json").exists() or not db.exists():
        return None
    idx = Index(load_claims(db))
    adj = json.loads((labels / "adj.json").read_text(encoding="utf-8"))
    l1 = json.loads((labels / "l1.json").read_text(encoding="utf-8"))
    l2 = json.loads((labels / "l2.json").read_text(encoding="utf-8"))
    rows, lost = mapped(idx, [x for x in (norm_link(y) for y in adj.get("links", [])) if x])
    best: dict[tuple[str, str], dict] = {}
    for d, p, x in rows:
        cur = best.get((d, p))
        if cur is None or (x["required"] and not cur["required"]):
            best[(d, p)] = x
    gold = list(best.values())
    (base / "gold").mkdir(exist_ok=True)
    with (base / "gold" / f"{doc}.jsonl").open("w", encoding="utf-8") as f:
        for x in gold:
            f.write(json.dumps(x, ensure_ascii=False) + "\n")
    pairs = set(best)
    req = {k for k, x in best.items() if x["required"]}
    nl, lost_nl = mapped(idx, adj.get("non_links", []), "a", "b")
    negs = negatives(idx, pairs, req, [(a, b, x.get("why", "")) for a, b, x in nl], doc)
    (base / "negatives").mkdir(exist_ok=True)
    with (base / "negatives" / f"{doc}.jsonl").open("w", encoding="utf-8") as f:
        for x in negs:
            f.write(json.dumps(x, ensure_ascii=False) + "\n")
    # agreement between the two labelers, on directed links mapped to statements
    m1, lost1 = mapped(idx, [norm_link(y) for y in l1.get("links", [])])
    m2, lost2 = mapped(idx, [norm_link(y) for y in l2.get("links", [])])
    a1 = {(d, p): x for d, p, x in m1}
    a2 = {(d, p): x for d, p, x in m2}
    both = set(a1) & set(a2)
    und1 = {frozenset(k) for k in a1}
    und2 = {frozenset(k) for k in a2}
    flips = sum(1 for u in und1 & und2
                if not ({k for k in a1 if frozenset(k) == u} & {k for k in a2 if frozenset(k) == u})
                )  # fmt: skip
    intent_pairs = None
    ip = base / "intent" / f"{doc}.json"
    if ip.exists():
        it = json.loads(ip.read_text(encoding="utf-8"))
        im, _lost_i = mapped(idx, it.get("links", []))
        intent_pairs = {(d, p) for d, p, _x in im}
    out = {
        "statements": len(idx.claims),
        "gold": len(gold), "required": len(req), "acceptable": len(gold) - len(req),
        "groups": len({x["group"] for x in gold if x["group"]}),
        "overstates": sum(x["overstates"] for x in gold),
        "uncertain": sum(x["uncertain"] for x in gold),
        "unreachable_ends": lost, "adjudicated_links": len(adj.get("links", [])),
        "negatives": len(negs), "negative_types": dict(Counter(x["type"] for x in negs)),
        "nonlinks_unreachable_ends": lost_nl,
        "l1": len(a1), "l2": len(a2), "both": len(both), "lost1": lost1, "lost2": lost2,
        "kind_pairs": [(a1[k]["kind"], a2[k]["kind"]) for k in both],
        "req_pairs": [(str(a1[k]["required"]), str(a2[k]["required"])) for k in both],
        "flips": flips, "undirected": len(und1 | und2),
        "intent": None if intent_pairs is None else {
            "intended": len(intent_pairs), "gold": len(pairs),
            "common": len(intent_pairs & pairs)},
        "sources": dict(Counter(x.get("source") or "?" for x in gold)),
    }  # fmt: skip
    return out


def cmd_gold(a) -> None:
    per: dict[str, dict] = {}
    strata: dict[str, str] = {}
    for doc, stratum, base in all_docs():
        r = gold_doc(doc, base)
        if r is None:
            print(f"{doc}: not ready (labels or check missing)")
            continue
        per[doc] = r
        strata[doc] = stratum
        save_meta(base, doc, gold_built=datetime.now(UTC).isoformat(timespec="seconds"))
    summary = summarise(per, strata)
    (SEALED / "agreement.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print_summary(summary)


def summarise(per: dict[str, dict], strata: dict[str, str]) -> dict:
    out: dict = {"strata": {}, "agreement": {}}
    for s in sorted(set(strata.values())):
        docs = [d for d in per if strata[d] == s]
        out["strata"][s] = {
            "documents": len(docs),
            **{k: sum(per[d][k] for d in docs)
               for k in ("statements", "gold", "required", "acceptable", "groups", "overstates",
                         "uncertain", "unreachable_ends", "negatives")},
            "min_negatives": min((per[d]["negatives"] for d in docs), default=0),
            "max_statements": max((per[d]["statements"] for d in docs), default=0),
        }  # fmt: skip
    for name, sel in (("decision (natural + real)", DECISION), ("all labelled", None)):
        docs = [d for d in per if sel is None or strata[d] in sel]
        if not docs:
            continue
        p = stats.cluster({d: (2 * per[d]["both"], per[d]["l1"] + per[d]["l2"]) for d in docs})
        kinds = [kp for d in docs for kp in per[d]["kind_pairs"]]
        reqs = [rp for d in docs for rp in per[d]["req_pairs"]]
        flips = stats.cluster({d: (per[d]["flips"], per[d]["undirected"]) for d in docs})
        intent_docs = [d for d in docs if per[d]["intent"]]
        dis = stats.cluster({d: (2 * per[d]["intent"]["common"],
                                 per[d]["intent"]["intended"] + per[d]["intent"]["gold"])
                             for d in intent_docs})  # fmt: skip
        lost = sum(per[d]["lost1"] + per[d]["lost2"] for d in docs)
        ends = 2 * sum(per[d]["l1"] + per[d]["l2"] for d in docs) + lost
        out["agreement"][name] = {
            "documents": len(docs), "psa": p, "kappa_kind": stats.kappa(kinds),
            "kappa_required": stats.kappa(reqs), "both_marked": len(kinds),
            "direction_flip_rate": flips,
            "writer_vs_gold_disagreement": None if dis["value"] is None else 1 - dis["value"],
            "writer_docs": len(intent_docs),
            "labeler_unreachable_ends": lost, "labeler_ends": ends,
        }  # fmt: skip
    return out


def print_summary(s: dict) -> None:
    print(
        "\n| Stratum | Documents | Statements | Required | Acceptable | Groups | Overstated "
        "| Uncertain | Unreachable ends | Hard negatives (min per doc) | Longest |"
    )
    print("| " + " | ".join(["---"] * 11) + " |")
    for k, v in s["strata"].items():
        print(f"| {k} | {v['documents']} | {v['statements']} | {v['required']} | "
              f"{v['acceptable']} | {v['groups']} | {v['overstates']} | {v['uncertain']} | "
              f"{v['unreachable_ends']} | {v['negatives']} ({v['min_negatives']}) | "
              f"{v['max_statements']} |")  # fmt: skip
    for name, v in s["agreement"].items():
        kk, kr = v["kappa_kind"], v["kappa_required"]
        wd = v["writer_vs_gold_disagreement"]
        print(f"\n{name}: {v['documents']} documents")
        print(f"  positive agreement between labelers: {stats.fmt(v['psa'])}")
        print(
            f"  kappa on kind: {'n/a' if kk is None else f'{kk:.2f}'}; on required/acceptable: "
            f"{'n/a' if kr is None else f'{kr:.2f}'} ({v['both_marked']} links both marked)"
        )
        print(f"  direction-flip rate: {stats.fmt(v['direction_flip_rate'])}")
        print(
            f"  labeler quote ends unreachable: {v['labeler_unreachable_ends']} of "
            f"{v['labeler_ends']}"
        )
        print(
            f"  writer vs gold disagreement (1 - positive agreement): "
            f"{'n/a' if wd is None else f'{wd:.2f}'} ({v['writer_docs']} documents)"
        )


# ---- calibration on development papers ---------------------------------------------------------
DEV = REPO / "evals" / "papers"
DEV_GOLD = REPO / "evals" / "deps"


def demo_state(paper: str, dst: Path) -> Path:
    """A copy of a development paper with its statements parsed (demo model: no calls)."""
    folder = dst / paper
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(DEV / paper, folder, ignore=shutil.ignore_patterns("gold.jsonl", "texclaim_*"))
    env = {**os.environ, "TEXCLAIM_CACHE_DIR": str(dst / "cache"), "PYTHONPATH": str(REPO / "src")}
    subprocess.run(texclaim_cmd() + ["check", str(folder), "--model", "demo", "--internal",
                                     "--offline", "--fail-on", "none"],
                   capture_output=True, text=True, env=env, check=False)  # fmt: skip
    return folder


def claim_lines(db: Path) -> dict[str, tuple[set[int], set[int]]]:
    """claim key -> (its own lines, plus a slack line after a table row: the parser places some
    rows on the line before)."""
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = conn.execute("SELECT claim_key, line_start, line_end, unit_kind FROM claims "
                            "WHERE claim_key IS NOT NULL").fetchall()  # fmt: skip
    finally:
        conn.close()
    out = {}
    for key, a, b, kind in rows:
        own = set(range(a, max(a, b or a) + 1))
        out[key] = (own, own | ({a + 1} if kind == "table_row" else set()))
    return out


def key_at(by_line: dict[str, tuple[set[int], set[int]]], line: int) -> str | None:
    """The claim on a line: one whose own lines hold it, else one whose slack line does."""
    exact = next((k for k, (own, _s) in by_line.items() if line in own), None)
    return exact or next((k for k, (_o, slack) in by_line.items() if line in slack), None)


def dev_gold(paper: str, db: Path) -> tuple[set, set]:
    """(all gold pairs, required pairs) of a development paper, as claim keys."""
    lines = claim_lines(db)
    gold_all, gold_req = set(), set()
    for ln in (DEV_GOLD / f"{paper}.jsonl").read_text(encoding="utf-8").splitlines():
        if not ln.strip() or ln.startswith("#"):
            continue
        g = json.loads(ln)
        d, p = key_at(lines, g["dependent"]), key_at(lines, g["premise"])
        if d and p and d != p:
            gold_all.add((d, p))
            if g["required"]:
                gold_req.add((d, p))
    return gold_all, gold_req


def vs_gold(found: set, gold_all: set, gold_req: set) -> dict:
    prec = len(found & gold_all) / len(found) if found else None
    rec = len(found & gold_req) / len(gold_req) if gold_req else None
    f1 = 2 * prec * rec / (prec + rec) if prec and rec else 0.0
    return {"links": len(found), "precision": prec, "recall": rec, "f1": f1,
            "k_prec": len(found & gold_all), "k_rec": len(found & gold_req),
            "n_req": len(gold_req)}  # fmt: skip


def cmd_calibrate(a) -> None:
    check_frozen()
    roles = specs()["roles"]
    out = HERE / "calibration" / f"round{a.round}"
    out.mkdir(parents=True, exist_ok=True)
    log = out / "calls.jsonl"
    results = {}
    with tempfile.TemporaryDirectory(prefix="holdout-cal-") as tmp:
        folders = {p: demo_state(p, Path(tmp)) for p in a.papers}

        def one(p):
            text, fmt = document_text(folders[p])
            return label_doc(text, fmt, p, roles, log, out / p)

        with ThreadPoolExecutor(len(a.papers)) as ex:
            for msg in ex.map(one, a.papers):
                print(msg, flush=True)
        for p in a.papers:
            db = folders[p] / ".texclaim" / "state.db"
            idx = Index(load_claims(db))
            gold_all, gold_req = dev_gold(p, db)
            sets, lost = {}, {}
            for role in ("l1", "l2", "adj"):
                d = json.loads((out / p / f"{role}.json").read_text(encoding="utf-8"))
                m, lost[role] = mapped(idx, [norm_link(y) for y in d.get("links", [])])
                sets[role] = {(x, y) for x, y, _z in m}
                req = {(x, y) for x, y, z in m if z["required"]}
                sets[role + "_req"] = req
            results[p] = {
                "l1_vs_l2_psa": stats.psa(sets["l1"], sets["l2"]),
                "l1_vs_l2_psa_required": stats.psa(sets["l1_req"], sets["l2_req"]),
                "l1_vs_l2_counts": [len(sets["l1"] & sets["l2"]), len(sets["l1"]),
                                    len(sets["l2"])],
                "vs_gold": {r: vs_gold(sets[r], gold_all, gold_req) for r in ("l1", "l2", "adj")},
                "unreachable_ends": lost, "gold_all": len(gold_all), "gold_required": len(gold_req),
            }  # fmt: skip
    k = sum(r["l1_vs_l2_counts"][0] for r in results.values())
    n = sum(r["l1_vs_l2_counts"][1] + r["l1_vs_l2_counts"][2] for r in results.values())
    pooled = {"l1_vs_l2_psa": 2 * k / n if n else None}
    for role in ("l1", "l2", "adj"):
        kp = sum(r["vs_gold"][role]["k_prec"] for r in results.values())
        np_ = sum(r["vs_gold"][role]["links"] for r in results.values())
        kr = sum(r["vs_gold"][role]["k_rec"] for r in results.values())
        nr = sum(r["vs_gold"][role]["n_req"] for r in results.values())
        pr, rc = (kp / np_ if np_ else 0.0), (kr / nr if nr else 0.0)
        pooled[f"{role}_vs_gold"] = {"precision": pr, "recall": rc,
                                     "f1": 2 * pr * rc / (pr + rc) if pr + rc else 0.0}  # fmt: skip
    res = {"round": a.round, "date": datetime.now(UTC).isoformat(timespec="seconds"),
           "guideline_sha256": sha256(HERE / "GUIDELINES.md"), "roles": roles,
           "papers": results, "pooled": pooled}  # fmt: skip
    (out / "results.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(pooled, indent=1))
    ok = (
        pooled["l1_vs_l2_psa"]
        and pooled["l1_vs_l2_psa"] >= 0.75
        and pooled["adj_vs_gold"]["f1"] >= 0.75
    )
    print(
        "calibration bar (>= 0.75 between labelers and adjudicated vs dev gold):",
        "PASSED" if ok else "NOT MET",
    )


# ---- manifest ----------------------------------------------------------------------------------
MANIFEST_SKIP = ("cache/", "runs/", "tranche-b/cache/", "tranche-b/runs/")


# Logs and the driver script change as runs append to them; they are not part of the sealed set.
MANIFEST_SKIP_SUFFIXES = (".db-wal", ".db-shm", ".lock", ".log", "calls.jsonl", ".sh")


def sealed_files() -> list[Path]:
    out = []
    for p in sorted(SEALED.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(SEALED).as_posix()
        if rel.startswith(MANIFEST_SKIP) or "/.texclaim/logs/" in f"/{rel}" or \
                rel.endswith(MANIFEST_SKIP_SUFFIXES):  # fmt: skip
            continue
        out.append(p)
    return out


def cmd_manifest(_a) -> None:
    lines = [f"{sha256(HERE / f)}  frozen/{f}" for f in FROZEN_FILES]
    lines += [f"{sha256(p)}  sealed/{p.relative_to(SEALED).as_posix()}" for p in sealed_files()]
    (HERE / "MANIFEST.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"manifest: {len(lines)} files; sha256 {sha256(HERE / 'MANIFEST.sha256')}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("freeze")
    c = sub.add_parser("calibrate")
    c.add_argument("--round", type=int, default=1)
    c.add_argument("--papers", nargs="+", default=["gnn_en", "eficiencia_es"])
    for name in ("write", "label", "check"):
        s = sub.add_parser(name)
        s.add_argument("ids", nargs="*")
        s.add_argument("--jobs", type=int, default=3)
        s.add_argument("--tranche-b", action="store_true", help="include tranche B")
        if name == "check":
            s.add_argument("--model", default=CHECK_MODEL)
            s.add_argument("--any-model", action="store_true")
    s = sub.add_parser("intent")
    s.add_argument("ids", nargs="*")
    sub.add_parser("real")
    sub.add_parser("gold")
    sub.add_parser("manifest")
    a = ap.parse_args(argv)
    if a.cmd == "real":
        import real

        check_frozen()
        real.fetch_all(SEALED)
        return 0
    {"freeze": cmd_freeze, "calibrate": cmd_calibrate, "write": cmd_write, "label": cmd_label,
     "intent": cmd_intent,
     "check": cmd_check, "gold": cmd_gold, "manifest": cmd_manifest}[a.cmd](a)  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
