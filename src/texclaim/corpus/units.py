"""`@corpus` units: uncited statements checked against the attached folders (PLAN_V4 §6.5).

They are internal units (screening and `internal.max_claims` apply). Once the units of a run are
chosen, each one's passages are selected (texclaim.corpus.retrieve) and its key is recomputed
from them, so adding unrelated files to a folder re-checks nothing. A `@corpus` unit never takes
a premise context (cascade rule R13).
"""

from __future__ import annotations

import asyncio
import hashlib
import sqlite3

from texclaim.config import Settings
from texclaim.corpus import CORPUS_KEY
from texclaim.corpus.retrieve import build_evidence, select
from texclaim.corpus.service import Library
from texclaim.models import CitationRec, Unit
from texclaim.planner import claim_language, unit_key
from texclaim.tables import TABLE_VERSION
from texclaim.tables.service import corpus_tables, wants


def attach(claims) -> int:
    """A `@corpus` citation on every uncited statement (inventory statements included).
    Returns the number of statements."""
    n = 0
    for c in claims:
        if c.origin not in ("internal", "uncited"):
            continue
        if any(k.bib_key == CORPUS_KEY for k in c.citations):
            continue
        c.origin = "internal"
        c.citations.append(
            CitationRec(
                CORPUS_KEY, "", None, None, [CORPUS_KEY], c.text_norm, c.char_start, c.char_start
            )  # fmt: skip
        )
        n += 1
    return n


def source_result(settings: Settings):
    from texclaim.sources.locator import SourceResult

    names = ", ".join(f.path for f in settings.corpus.folders)
    return SourceResult(CORPUS_KEY, "FULL_TEXT", provider="folder", version=names[:200])


async def _terms(units: list[Unit], lang: str, verifier, cache) -> dict[str, str]:
    out: dict[str, str] = {}
    todo = []
    for u in units:
        t = cache.get_terms(u.claim_hash, lang) if cache else None
        if t is not None:
            out[u.claim_hash] = t
        elif verifier is not None and hasattr(verifier, "translate"):
            todo.append(u)
    sem = asyncio.Semaphore(4)

    async def one(u: Unit) -> None:
        async with sem:
            try:
                t = await verifier.translate(u.text_norm, lang)
            except Exception:  # noqa: BLE001 - untranslated search still works on numbers, names
                return
            out[u.claim_hash] = t
            if cache:
                cache.put_terms(u.claim_hash, lang, t)

    await asyncio.gather(*(one(u) for u in todo))
    return out


def assign(
    conn: sqlite3.Connection,
    units: list[Unit],
    lib: Library,
    settings: Settings,
    *,
    verifier=None,
    cache=None,
    attributions: dict[str, str] | None = None,
) -> dict:
    """Select each `@corpus` unit's passages, re-key it and store the key on its citations.
    Units with no passage at all become NOT_IN_CORPUS without a model call."""
    corpus = [u for u in units if u.bib_key == CORPUS_KEY]
    stats = {"units": len(corpus), "empty": 0, "translated": 0}
    if not corpus:
        return stats
    lang = lib.language()
    terms: dict[str, str] = {}
    if lang:
        other = [u for u in corpus if claim_language(u) != lang]
        if other:
            terms = asyncio.run(_terms(other, lang, verifier, cache))
            stats["translated"] = len(terms)
    attributions = attributions or {}
    cs = settings.corpus
    for u in corpus:
        named = " ".join(attributions.get(k, "") for k in u.claim_keys).strip()
        sel = select(
            lib, u.text_norm, extra=" ".join(x for x in (named, terms.get(u.claim_hash, "")) if x),
            documents=cs.documents, passages=cs.passages, budget_tokens=cs.passage_budget_tokens,
            exclude={u.document} if u.document else None,
        )  # fmt: skip
        u.corpus_chunks = [p.chunk_id for p in sel.picks]
        u.strategy = "passages"
        if not sel.picks:
            u.source_status = "CORPUS_EMPTY"
            source = "CORPUS_EMPTY"
            stats["empty"] += 1
        else:
            u.source_status = "FULL_TEXT"
            source = sel.key_source(lib)
            u.corpus_evidence = build_evidence(lib, u.corpus_chunks)
            if settings.tables.enabled and wants(u):  # figures looked up in the folder's tables
                found = corpus_tables(lib, u.text_norm, [p.ref for p in sel.picks])
                if found:
                    u.corpus_tables = [(ref, doc, items) for ref, doc, items, _sha in found]
                    u.has_tables = True
                    shas = ",".join(f"{ref}={sha}" for ref, _d, _i, sha in found)
                    source += f"|tables:{TABLE_VERSION}:" + hashlib.sha256(
                        shas.encode()).hexdigest()[:16]  # fmt: skip
                    stats["tables"] = stats.get("tables", 0) + 1
        old = u.unit_key
        u.unit_key = unit_key(
            claim_hash=u.claim_hash, bib_key=u.bib_key, prenote=u.prenote, postnote=u.postnote,
            group_keys=u.group_keys, attributed_span=u.attributed_span, source=source,
            strategy="corpus", claim_scope=u.claim_scope,
            scope_text=_scope_text(u), kind=u.claim_kind,
            profile=None if u.profile == "academic" else u.profile, ctype=u.claim_type,
        )  # fmt: skip
        if u.unit_key != old:
            q = ",".join("?" * len(u.claim_keys))
            conn.execute(
                f"UPDATE citations SET unit_key=? WHERE bib_key=? AND claim_pk IN (SELECT claim_pk"
                f" FROM claims WHERE claim_key IN ({q}))",
                (u.unit_key, CORPUS_KEY, *u.claim_keys),
            )
    conn.commit()
    return stats


def _scope_text(u: Unit) -> str:
    if u.claim_scope == "two":
        return u.prev_norm
    if u.claim_scope == "paragraph":
        return u.para_norm
    return ""
