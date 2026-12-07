"""The attribution map and speaker names, for the CLI, the API and the web app (phase 28).

Both live in `.texclaim/verdicts.json` (sections `attributions` and `speakers`), are set only
when a person decides, and are used by the next check: the map by every statement with the same
attribution phrase, a speaker name by every quote of that transcript label.
"""

from __future__ import annotations

from pathlib import Path

from texclaim.quotes import resolve
from texclaim.quotes import transcripts as tr
from texclaim.quotes.service import load_attribution_map, load_state


def view(paper: Path) -> dict:
    """What the last check found: attributions (with their sources, ties and candidates),
    quotations, transcripts and speakers, the targets one can choose, and the maps."""
    from texclaim.db.state_store import open_db
    from texclaim.reporting.json_report import attribution_section

    state = load_state(paper)
    out = {"items": [], "quotes": [], "transcripts": [], "speakers": [],
           "targets": state.get("targets") or [], "map": load_attribution_map(paper),
           "speaker_map": tr.load_mapping(paper)}  # fmt: skip
    if not state:
        return out
    conn = open_db(paper)
    try:
        out.update(attribution_section(conn, state, _current_units(conn)))
    finally:
        conn.close()
    _overlay(out)
    return out


def _overlay(out: dict) -> None:
    """Show choices made since the last check (the check itself uses them next time)."""
    labels = {c["target"]: c.get("label") or c["target"] for c in out["targets"]}
    for a in out["items"]:
        mine = out["map"].get(resolve.norm_phrase(a["phrase"]))
        if mine and a.get("status") != "cited_here":
            t = mine.get("target")
            a.update(status="none_by_you", target=None, label=None) if t == "none" else a.update(
                status="yours", target=t, label=labels.get(t, t))  # fmt: skip
    smap = out["speaker_map"]
    for s in out["speakers"]:
        mine = {**smap.get("*", {}), **smap.get(s["transcript"], {})}
        if s["label"] in mine:
            s.update(person=mine[s["label"]], set_by_you=True)


def _current_units(conn) -> list[dict]:
    """Minimal unit records (claim, key, verdict, reason) from the current results."""
    rows = conn.execute(
        "SELECT c.unit_key, c.bib_key, cl.claim_key, res.verdict, res.reason_code FROM citations c"
        " JOIN claims cl ON cl.claim_pk = c.claim_pk JOIN current_results res"
        " ON res.unit_key = c.unit_key"
    ).fetchall()
    return [{"id": "F-" + r[0][:8], "bib_key": r[1], "claim_key": r[2], "verdict": r[3],
             "reason_code": r[4]} for r in rows]  # fmt: skip


def normalise_target(target: str, targets: list[dict]) -> str:
    """'none', 'key:K', 'doc:REF', 'speaker:NAME', or a bare key, folder reference or name that
    one of the last check's candidates has."""
    from texclaim.config import ConfigError

    t = (target or "").strip()
    if not t:
        raise ConfigError("give a target: none, key:KEY, doc:DOCUMENT or speaker:NAME")
    if t == "none":
        return t
    known = {c["target"] for c in targets}
    if t in known:
        return t
    for prefix in ("key:", "doc:", "speaker:"):
        if prefix + t in known:
            return prefix + t
    by_label = [c["target"] for c in targets if (c.get("label") or "").lower() == t.lower()]
    if len(by_label) == 1:
        return by_label[0]
    if t.startswith(("key:", "doc:", "speaker:")):
        return t  # not among the last check's candidates: kept, used once it appears
    raise ConfigError(f"unknown target {t!r}; use none, key:KEY, doc:DOCUMENT or speaker:NAME "
                      "(`texclaim attribution list` shows the candidates)")  # fmt: skip


def set_mapping(paper: Path, phrase: str, target: str | None) -> dict | None:
    """Remember which source an attribution phrase names (None forgets the choice)."""
    from texclaim.config import ConfigError
    from texclaim.verdicts.store import set_section_item

    key = resolve.norm_phrase(phrase)
    if not key:
        raise ConfigError("the attribution phrase is empty")
    rec = None
    if target is not None:
        rec = {"target": normalise_target(target, load_state(paper).get("targets") or []),
               "phrase": phrase.strip()}  # fmt: skip
    set_section_item(paper, "attributions", key, rec)
    return rec


def set_speaker(paper: Path, transcript: str, label: str, name: str | None) -> str:
    """Name a transcript's speaker label (`*` for every transcript); None forgets it. Returns
    the transcript reference."""
    from texclaim.config import ConfigError
    from texclaim.verdicts.store import load_section, set_section_item

    if not label.strip():
        raise ConfigError("the speaker label is empty")
    ts = load_state(paper).get("transcripts") or []
    refs = {t["ref"] for t in ts}
    by_name = {t["name"]: t["ref"] for t in ts}
    ref = transcript if transcript in refs or transcript == "*" else by_name.get(transcript)
    if ref is None:
        raise ConfigError(f"no transcript {transcript!r} in the last check; "
                          "`texclaim attribution list` shows them")  # fmt: skip
    items = dict(load_section(paper, "speakers").get(ref) or {})
    if name and name.strip():
        items[label] = name.strip()
    else:
        items.pop(label, None)
    set_section_item(paper, "speakers", ref, items or None)
    return ref
