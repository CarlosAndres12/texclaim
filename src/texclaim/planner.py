"""Unit keys and the work list (PLAN §10)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from texclaim.config import Settings
from texclaim.models import Unit
from texclaim.text_utils import detect_language
from texclaim.verifier.evidence import (
    choose_strategy,
    effective_full_max,
    estimate_tokens,
    source_chars,
)
from texclaim.versions import PROMPT_MAJOR

DETERMINISTIC = {
    "FIGURE_NOT_RENDERED",
    "MISSING_BIB_ENTRY",
    "MALFORMED_BIB_ENTRY",
    "NO_SOURCE",
    "SOURCE_IDENTITY_MISMATCH",
    "SCANNED_PDF",
    "EXTRACTION_FAILED",
}


def unit_key(
    *,
    claim_hash: str,
    bib_key: str,
    prenote: str | None,
    postnote: str | None,
    group_keys: list[str],
    attributed_span: str,
    source: str,
    strategy: str,
    claim_scope: str = "auto",
    scope_text: str = "",
    kind: str | None = None,
    profile: str | None = None,
    ctype: str | None = None,
    attribution: str | None = None,
) -> str:
    """Changes exactly when something the verifier would see changes (D1). `profile` and
    `ctype` (the detected claim type) enter the key only outside the academic profile, so
    academic projects keep their keys."""
    payload = {
        "claim": claim_hash,
        "cite": {
            "key": bib_key, "pre": prenote, "post": postnote,
            "group": sorted(group_keys), "span": attributed_span,
        },
        "source": source,  # text hash, or the source status such as "NO_SOURCE"
        "scope": strategy,
        "prompt": PROMPT_MAJOR,
    }  # fmt: skip
    if claim_scope != "auto":  # auto keeps the original key so existing results stay valid
        payload["claim_scope"] = claim_scope
        payload["scope_text"] = hashlib.sha256(scope_text.encode()).hexdigest()
    if kind and kind != "fact":  # a kind set by a person changes the prompt rules (R22 a)
        payload["kind"] = kind
    if profile and profile != "academic":  # non-academic prompts and type rules (PLAN_V4 §6)
        payload["profile"] = profile
        if ctype:
            payload["type"] = ctype
    if attribution:  # a unit an attribution resolved to: the prompt names the attribution
        payload["attribution"] = attribution
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()


def scope_text(scope: str, r) -> str:
    if scope == "two":
        return r["prev_norm"]
    if scope == "paragraph":
        return r["para_norm"]
    return ""


def is_deterministic(u: Unit) -> bool:
    if u.bib_key == "@quote":  # decided by the alignment (no call) or the model
        return False
    if u.bib_key == "@corpus":  # passages from the folder, or none at all (NOT_IN_CORPUS)
        return u.source_status == "CORPUS_EMPTY"
    return u.source_status in DETERMINISTIC or (
        u.source_status in ("FULL_TEXT", "ABSTRACT_ONLY") and not u.text_sha256
    )


def load_units(
    conn: sqlite3.Connection,
    settings: Settings,
    context_window: int | None = None,
    write_keys: bool = True,
    paper: Path | None = None,
    profile: str | None = None,
) -> list[Unit]:
    """Distinct units in manuscript order, with unit keys and evidence strategy. `@self` units
    are keyed by the sections and premises they are given (texclaim.selfkeys); `paper` gives
    the claim kinds and the links a person added (from .texclaim/verdicts.json)."""
    from texclaim import profiles, selfkeys
    from texclaim.internal import self_title
    from texclaim.verdicts.keys import key_text

    full_max = effective_full_max(settings.evidence.full_text_max_tokens, context_window)
    if profile is None:
        stored = profiles.stored(paper) if paper is not None else None
        profile = stored["profile"] if stored else profiles.ACADEMIC
    academic = profiles.is_academic(profile)
    kinds: dict[str, str] = {}
    if paper is not None:
        from texclaim.verdicts.store import kind_map

        kinds = kind_map(paper)
    claim_info = {
        r["claim_key"]: (self_title(r["section_path"] or "", r["role"] or "", r["document"]),
                         key_text(r["text_norm"]))
        for r in conn.execute(
            "SELECT claim_key, section_path, role, text_norm, document FROM claims")
    }  # fmt: skip
    from texclaim.figures import is_figure_key
    from texclaim.figures.service import figure_rows

    fig_rows = {r["fig_key"]: r for r in figure_rows(conn)}
    from texclaim.quotes.service import load_state as quote_state
    from texclaim.quotes.service import unit_source as quote_source
    from texclaim.tables import TABLE_VERSION, is_table_key
    from texclaim.tables.service import has_tables

    qstate = quote_state(paper) if paper is not None else {}
    tables_on = settings.tables.enabled
    table_srcs: dict[str, bool] = {}
    layouts: dict[str, selfkeys.SelfLayout | None] = {}
    premises: dict[str, list[str]] | None = None
    rows = conn.execute(
        "SELECT c.citation_pk, c.bib_key, c.cite_command, c.prenote, c.postnote, c.group_keys,"
        " c.attributed_span, cl.claim_pk, cl.claim_hash, cl.text_norm, cl.context_norm,"
        " cl.unit_kind, cl.section_path, cl.file_path, cl.line_start, cl.prev_norm, cl.para_norm,"
        " cl.origin, cl.role, cl.claim_key, cl.document,"
        " r.source_status, r.text_sha256, r.source_language, r.source_provider, r.source_version"
        " FROM citations c JOIN claims cl ON cl.claim_pk = c.claim_pk"
        " LEFT JOIN references_catalog r ON r.bib_key = c.bib_key"
        " ORDER BY cl.claim_pk, c.citation_pk"
    ).fetchall()
    keys_by_claim: dict[int, list[str]] = {}
    for r in rows:
        keys_by_claim.setdefault(r["claim_pk"], []).append(r["bib_key"])
    units: dict[str, Unit] = {}
    sizes: dict[str, int] = {}
    updates = []
    scope = settings.claim_scope
    for r in rows:
        status = r["source_status"] or "MISSING_BIB_ENTRY"
        sha = r["text_sha256"]
        if sha and sha not in sizes:
            sizes[sha] = estimate_tokens(source_chars(conn, sha))
        strategy = choose_strategy(
            status, sizes.get(sha, 0) if sha else 0, settings.evidence.strategy, full_max
        )
        if sha is None:
            strategy = "none"
        figure = is_figure_key(r["bib_key"])
        if figure and status == "FULL_TEXT":
            strategy = "full"  # one short page: the caption and the figure's data
        kind = kinds.get(r["claim_key"])
        # outside academic, the detected type (a person's kind replaces it)
        ctype = None if academic or kind else profiles.classify(r["text_norm"], profile)
        common = dict(
            claim_hash=r["claim_hash"], bib_key=r["bib_key"], prenote=r["prenote"],
            postnote=r["postnote"], group_keys=json.loads(r["group_keys"]),
            attributed_span=r["attributed_span"], claim_scope=scope,
            scope_text=scope_text(scope, r),
        )  # fmt: skip
        choice = legacy = None
        if r["bib_key"] == "@self" and sha:
            if sha not in layouts:
                layouts[sha] = selfkeys.layout(conn, sha)
            lay = layouts[sha]
            if lay is not None:
                if premises is None:
                    premises = selfkeys.key_premises(conn, paper)
                prem = [p for p in premises.get(r["claim_key"], []) if p in claim_info]
                query = " ".join(filter(None, [r["text_norm"], r["attributed_span"],
                                               r["prenote"], r["postnote"]]))  # fmt: skip
                choice = selfkeys.choose(
                    conn, lay, claim_text=key_text(r["text_norm"]),
                    own_title=claim_info.get(r["claim_key"], ("", ""))[0],
                    premise_titles=[claim_info[p][0] for p in prem],
                    premise_texts=[claim_info[p][1] for p in prem], full_max=full_max,
                    strategy_setting=settings.evidence.strategy, query=query,
                    passage_budget=settings.evidence.passage_budget_tokens,
                )  # fmt: skip
                legacy = unit_key(**common, source=sha, strategy=strategy)
                strategy = choice.strategy
        source = choice.source if choice else (sha or status)
        quotes = attr = None
        if r["bib_key"] == "@quote":  # quotations against the transcripts (phase 28)
            quotes = (qstate.get("quotes") or {}).get(r["claim_hash"]) or []
            source, strategy = quote_source(quotes), "quote"
        elif r["cite_command"] == "attribution":  # the source an attribution names
            attr = (qstate.get("attributions") or {}).get(r["claim_hash"]) or {
                "phrase": r["attributed_span"]}  # fmt: skip
        if figure and r["bib_key"] in fig_rows:  # the image, as well as the caption and data
            source = f"{source}:{fig_rows[r['bib_key']]['render_key']}"
        tabled = False
        if tables_on and sha and r["bib_key"] != "@self":  # figures looked up in its tables
            if sha not in table_srcs:
                table_srcs[sha] = has_tables(conn, sha)
            tabled = table_srcs[sha]
            if tabled:
                source = f"{source}|tables:{TABLE_VERSION}"
        key = unit_key(**common, source=source, strategy=strategy, kind=kind,
                       profile=None if academic else profile, ctype=ctype,
                       attribution=attr.get("phrase") if attr else None)  # fmt: skip
        updates.append((key, r["citation_pk"]))
        if key in units:
            if r["claim_key"] and r["claim_key"] not in units[key].claim_keys:
                units[key].claim_keys.append(r["claim_key"])
            continue
        units[key] = Unit(
            unit_key=key, bib_key=r["bib_key"], claim_hash=r["claim_hash"],
            text_norm=r["text_norm"], context_norm=r["context_norm"], unit_kind=r["unit_kind"],
            section_path=r["section_path"] or "", file_path=r["file_path"],
            line_start=r["line_start"], cite_command=r["cite_command"], prenote=r["prenote"],
            postnote=r["postnote"], group_keys=json.loads(r["group_keys"]),
            attributed_span=r["attributed_span"],
            other_keys=[
                k for k in dict.fromkeys(keys_by_claim[r["claim_pk"]])
                if k != r["bib_key"] and not k.startswith("@")
            ],
            source_status=status, text_sha256=sha, source_language=r["source_language"],
            source_provider=r["source_provider"], source_version=r["source_version"],
            strategy=strategy, order=len(units), claim_scope=scope,
            prev_norm=r["prev_norm"], para_norm=r["para_norm"],
            origin="figure" if figure else "against" if r["bib_key"] == "@doc" else (
                "table" if is_table_key(r["bib_key"]) else "quote" if quotes is not None
                else "attribution" if attr is not None else r["origin"]),
            role=r["role"], claim_keys=[r["claim_key"]] if r["claim_key"] else [],
            claim_kind=kind, profile=profile, claim_type=ctype,
            self_pages=choice.pages if choice else None,
            self_paras=choice.paras if choice else None,
            self_chunks=choice.chunks if choice else None, legacy_key=legacy,
            source_note=fig_rows[r["bib_key"]]["reason"] if r["bib_key"] in fig_rows else "",
            has_tables=tabled, quote=quotes,
            quote_speakers=qstate.get("speakers") if quotes is not None else None,
            attribution={k: attr.get(k) for k in ("phrase", "label", "kind", "target")}
            if attr is not None else None, document=r["document"] or "",
        )  # fmt: skip
    if write_keys:
        conn.executemany("UPDATE citations SET unit_key=? WHERE citation_pk=?", updates)
    return list(units.values())


def claim_language(unit: Unit) -> str:
    return detect_language(unit.text_norm)
