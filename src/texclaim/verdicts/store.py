"""Human verdicts: `<paper>/.texclaim/verdicts.json` (PLAN_V4 §3).

A verdict is set by a person on a claim (`claim` scope: "this statement holds") or on one of its
units (`source` scope: "this source does or does not support it"). Targets are `K-...` for claim
scope and `K-...|<bib key>` for source scope. The file survives `texclaim clean`, can be committed
(the `.texclaim/.gitignore` allows it) and is written atomically under a file lock. Every change is
appended to `verdicts.log.jsonl` (not committed), which is trimmed when it grows past a size cap.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from filelock import FileLock

from texclaim import paths

FILE = "verdicts.json"
LOG = "verdicts.log.jsonl"
LOG_MAX_BYTES = 512 * 1024
NOT_APPLICABLE = "NOT_APPLICABLE"

# label -> (stored verdict, reason); "clear" removes the verdict
LABELS: dict[str, tuple[str, str | None]] = {
    "true": ("SUPPORTED", None),
    "partly": ("PARTIALLY_SUPPORTED", None),
    "false": ("CONTRADICTED", None),
    "not-supported": ("NOT_FOUND", None),
    "cant-tell": ("UNCHECKABLE", None),
    "not-applicable": ("UNCHECKABLE", NOT_APPLICABLE),
}
CLEAR = "clear"
ALL_LABELS = (*LABELS, CLEAR)


class VerdictError(ValueError):
    pass


# sections other modules keep in verdicts.json: document metadata and precedence, and the folder
# document chosen for a cited key when two matched equally well (texclaim.corpus), the source an
# attribution names and the names of transcript speaker labels (texclaim.quotes)
EXTRA_SECTIONS = ("documents", "matches", "attributions", "speakers")


def load_section(paper: Path, name: str) -> dict[str, dict]:
    items = _read_doc(paper).get(name)
    if not isinstance(items, dict):
        return {}
    return {str(k): v for k, v in items.items() if isinstance(v, dict)}


def set_section_item(paper: Path, name: str, key: str, rec: dict | None) -> dict | None:
    """Set (or remove with None) one item of an extra section, under the lock, logged.
    Returns the previous item."""
    if name not in EXTRA_SECTIONS:
        raise VerdictError(f"unknown section {name}")
    from texclaim.init_project import ensure_gitignore

    with _lock(paper):
        if not _readable(paper):
            raise VerdictError(f"{path(paper)} cannot be read; fix or remove it first")
        doc = _read_doc(paper)
        sec = load_section(paper, name)
        prev = sec.get(key)
        if rec is None:
            sec.pop(key, None)
        else:
            sec[key] = rec
        _log(paper, {
            "at": datetime.now(UTC).isoformat(timespec="seconds"), "by": reviewer(),
            "action": name, "target": key, "from": prev, "to": rec, "note": None,
        })  # fmt: skip
        ensure_gitignore(paper)
        body = {"version": 1, **{k: v for k, v in doc.items() if k != "version"}}
        body.setdefault("verdicts", {})
        if sec:
            body[name] = dict(sorted(sec.items()))
        else:
            body.pop(name, None)
        p = path(paper)
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".verdicts.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(body, indent=2, ensure_ascii=False) + "\n")
            os.replace(tmp, p)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    return prev


def label_of(verdict: str, reason: str | None = None) -> str:
    for label, (v, r) in LABELS.items():
        if v == verdict and r == reason:
            return label
    return "cant-tell" if verdict == "UNCHECKABLE" else verdict.lower()


def target(claim_key: str, source: str | None = None) -> str:
    return f"{claim_key}|{source}" if source else claim_key


def path(paper: Path) -> Path:
    return paths.paper_state_dir(paper) / FILE


def log_path(paper: Path) -> Path:
    return paths.paper_state_dir(paper) / LOG


def _lock(paper: Path) -> FileLock:
    d = paths.paper_state_dir(paper)
    d.mkdir(parents=True, exist_ok=True)
    return FileLock(str(d / (FILE + ".lock")), timeout=10)


def _read_doc(paper: Path) -> dict:
    p = path(paper)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load(paper: Path) -> dict[str, dict]:
    """Every stored verdict by target. A damaged file reads as empty (and is never overwritten
    silently: `save` refuses to replace a file it could not read)."""
    items = _read_doc(paper).get("verdicts")
    if not isinstance(items, dict):
        return {}
    return {str(k): v for k, v in items.items() if isinstance(v, dict) and v.get("verdict")}


def load_links(paper: Path) -> dict[str, dict]:
    """Human link edits by pair (`K-dependent>K-premise`): added, confirmed, re-kinded or
    rejected links (phase 24)."""
    items = _read_doc(paper).get("links")
    if not isinstance(items, dict):
        return {}
    return {
        str(k): v for k, v in items.items()
        if isinstance(v, dict) and v.get("dependent") and v.get("premise")
        and v.get("status") in ("active", "rejected", "kind")
    }  # fmt: skip


def load_kinds(paper: Path) -> dict[str, dict]:
    """Claim kinds set by a person, by claim key (phase 25, R22 a)."""
    items = _read_doc(paper).get("kinds")
    if not isinstance(items, dict):
        return {}
    return {str(k): v for k, v in items.items() if isinstance(v, dict) and v.get("kind")}


def kind_map(paper: Path) -> dict[str, str]:
    return {k: v["kind"] for k, v in load_kinds(paper).items()}


def _readable(paper: Path) -> bool:
    p = path(paper)
    if not p.exists():
        return True
    try:
        json.loads(p.read_text(encoding="utf-8"))
        return True
    except (OSError, ValueError):
        return False


def _write(
    paper: Path,
    items: dict[str, dict],
    links: dict[str, dict] | None = None,
    kinds: dict[str, dict] | None = None,
) -> None:
    """Write the verdicts (and the links and kinds, when given; else the stored ones are kept)."""
    from texclaim.init_project import ensure_gitignore

    ensure_gitignore(paper)
    p = path(paper)
    if links is None:
        links = load_links(paper)
    if kinds is None:
        kinds = load_kinds(paper)
    body: dict = {"version": 1, "verdicts": dict(sorted(items.items()))}
    if links:
        body["links"] = dict(sorted(links.items()))
    if kinds:
        body["kinds"] = dict(sorted(kinds.items()))
    for name, value in _read_doc(paper).items():  # documents, matches (phase 27) are kept
        if name in EXTRA_SECTIONS and value and name not in body:
            body[name] = value
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".verdicts.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(body, indent=2, ensure_ascii=False) + "\n")
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _log(paper: Path, entry: dict) -> None:
    p = log_path(paper)
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    with p.open("a", encoding="utf-8") as f:
        f.write(line)
    if p.stat().st_size > LOG_MAX_BYTES:  # keep the newest half
        lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
        p.write_text("".join(lines[len(lines) // 2 :]), encoding="utf-8")


def parse_evidence(value: str | dict | None) -> dict | None:
    """`DOC#PAGE` (or a dict with doc/page/quote/type/date) -> {"doc", "page"?, ...}."""
    if not value:
        return None
    if isinstance(value, dict):
        out = {k: str(value[k])[:500] for k in ("doc", "page", "quote", "type", "date", "sha")
               if value.get(k)}  # fmt: skip
        return out or None
    doc, _, page = str(value).partition("#")
    out = {"doc": doc.strip()[:500]}
    if page.strip():
        out["page"] = page.strip()[:20]
    return out if out["doc"] else None


def reviewer() -> str | None:
    by = (os.environ.get("TEXCLAIM_REVIEWER") or "").strip()
    return by[:200] or None


def apply_change(
    paper: Path, changes: list[tuple[str, dict | None]], *, action: str = "set"
) -> list[dict | None]:
    """Set (record) or remove (None) several targets in one locked write. Returns the previous
    records, in order."""
    with _lock(paper):
        if not _readable(paper):
            raise VerdictError(f"{path(paper)} cannot be read; fix or remove it first")
        items = load(paper)
        before = []
        now = datetime.now(UTC).isoformat(timespec="seconds")
        for tgt, rec in changes:
            prev = items.get(tgt)
            before.append(prev)
            if rec is None:
                items.pop(tgt, None)
            else:
                items[tgt] = rec
            _log(paper, {
                "at": now, "by": reviewer(), "action": action, "target": tgt,
                "from": prev.get("label") if prev else None,
                "to": rec.get("label") if rec else None,
                "note": (rec or {}).get("note") or None,
            })  # fmt: skip
        _write(paper, items)
    return before


def pair(dependent: str, premise: str) -> str:
    return f"{dependent}>{premise}"


def apply_link_change(
    paper: Path, changes: list[tuple[str, dict | None]], *, action: str = "link"
) -> list[dict | None]:
    """Set or remove (None) human link records by pair, in one locked write. Returns the previous
    records, in order."""
    with _lock(paper):
        if not _readable(paper):
            raise VerdictError(f"{path(paper)} cannot be read; fix or remove it first")
        links = load_links(paper)
        before = []
        now = datetime.now(UTC).isoformat(timespec="seconds")
        for key, rec in changes:
            prev = links.get(key)
            before.append(prev)
            if rec is None:
                links.pop(key, None)
            else:
                links[key] = rec
            _log(paper, {
                "at": now, "by": reviewer(), "action": action, "target": key,
                "from": _link_label(prev), "to": _link_label(rec),
                "note": (rec or {}).get("note") or None,
            })  # fmt: skip
        _write(paper, load(paper), links)
    return before


def _link_label(rec: dict | None) -> str | None:
    if not rec:
        return None
    if rec.get("status") == "kind":
        return f"kind {rec.get('kind')}"
    return "rejected" if rec.get("status") == "rejected" else rec.get("kind")


def make_record(
    *,
    claim: dict,
    label: str,
    source: str | None = None,
    note: str = "",
    evidence: str | dict | None = None,
) -> dict:
    """A verdict record for `claim` (a report claim: key, text, file, line, prev, next)."""
    if label not in LABELS:
        raise VerdictError(f"label must be one of {', '.join(ALL_LABELS)}")
    verdict, reason = LABELS[label]
    rec = {
        "claim": claim["key"],
        "scope": "source" if source else "claim",
        "verdict": verdict,
        "label": label,
        "text": claim.get("text") or "",
        "file": claim.get("file"),
        "line": claim.get("line"),
        "prev": claim.get("prev") or "",
        "next": claim.get("next") or "",
        "copies": claim.get("copies") or 1,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    if source:
        rec["source"] = source
    if reason:
        rec["reason"] = reason
    if note.strip():
        rec["note"] = note.strip()[:2000]
    ev = parse_evidence(evidence)
    if ev:
        rec["evidence"] = ev
    by = reviewer()
    if by:
        rec["by"] = by
    return rec


def set_verdict(
    paper: Path,
    claim: dict,
    label: str,
    *,
    source: str | None = None,
    note: str = "",
    evidence: str | dict | None = None,
) -> tuple[dict | None, dict | None]:
    """Set or clear one verdict. Returns (previous record, new record)."""
    label = (label or "").strip().lower()
    if label not in ALL_LABELS:
        raise VerdictError(f"label must be one of {', '.join(ALL_LABELS)}")
    if source and source not in (claim.get("keys") or []):
        raise VerdictError(f"{claim['key']} does not cite {source}")
    tgt = target(claim["key"], source)
    rec = None
    if label != CLEAR:
        rec = make_record(claim=claim, label=label, source=source, note=note, evidence=evidence)
    (prev,) = apply_change(paper, [(tgt, rec)], action="clear" if rec is None else "set")
    return prev, rec


def set_kind(paper: Path, claim: dict, kind: str) -> tuple[dict | None, dict | None]:
    """Set (or clear, with "clear") the kind of a claim (R22 a). Returns (previous, new)."""
    from texclaim.deps.cascade import KINDS

    kind = (kind or "").strip().lower()
    if kind not in (*KINDS, CLEAR):
        raise VerdictError(f"kind must be one of {', '.join((*KINDS, CLEAR))}")
    rec = None
    if kind != CLEAR:
        rec = {
            "kind": kind, "text": claim.get("text") or "", "file": claim.get("file"),
            "line": claim.get("line"), "at": datetime.now(UTC).isoformat(timespec="seconds"),
        }  # fmt: skip
        by = reviewer()
        if by:
            rec["by"] = by
    with _lock(paper):
        if not _readable(paper):
            raise VerdictError(f"{path(paper)} cannot be read; fix or remove it first")
        kinds = load_kinds(paper)
        prev = kinds.get(claim["key"])
        if rec is None:
            kinds.pop(claim["key"], None)
        else:
            kinds[claim["key"]] = rec
        _log(paper, {
            "at": datetime.now(UTC).isoformat(timespec="seconds"), "by": reviewer(),
            "action": "kind", "target": claim["key"], "from": (prev or {}).get("kind"),
            "to": kind if rec else None, "note": None,
        })  # fmt: skip
        _write(paper, load(paper), None, kinds)
    return prev, rec
