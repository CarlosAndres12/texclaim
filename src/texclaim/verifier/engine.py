"""Run verification units: evidence, model call, validation, persistence (PLAN §10.4, §11)."""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from texclaim.config import Settings
from texclaim.models import Unit
from texclaim.planner import claim_language
from texclaim.sources.global_cache import GlobalCache
from texclaim.verifier.evidence import Evidence, build_evidence
from texclaim.verifier.llm_client import ProviderError, Verifier, VerifyRequest
from texclaim.verifier.prompts import build_messages
from texclaim.verifier.validate import finalize
from texclaim.versions import PROMPT_VERSION


def _structured(unit: Unit) -> bool:
    """Pinpoint-aware passages: the reference document and non-academic sources (academic
    evidence is assembled exactly as before)."""
    from texclaim.verifier.prompts import is_document

    return unit.bib_key == "@doc" or (is_document(unit) and not unit.bib_key.startswith("@"))


def corpus_free(unit: Unit) -> bool:
    """`@corpus` passages were chosen at planning time (texclaim.corpus.units)."""
    return unit.bib_key != "@corpus"


@dataclass
class Record:
    origin: str
    verdict: str
    reason_code: str
    evidence_scope: str
    citation_function: str | None = None
    claim_scope: str | None = None
    analysis: str | None = None
    what_is_wrong: str | None = None
    what_source_says: str | None = None
    suggested_fix: str | None = None
    confidence: str | None = None
    evidence: list[dict] = field(default_factory=list)
    needs_review: bool = False
    model: str | None = None
    prompt_version: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    raw_response: str | None = None
    table_json: str = ""  # the table lookup the result rests on (texclaim.tables), JSON
    calls: int = 1  # model calls it took (0: decided in code with a cached extraction)


def deterministic_record(unit: Unit) -> Record:
    """No usable source: UNCHECKABLE with the source status as reason (no LLM call)."""
    reason = unit.source_status
    if reason == "CORPUS_EMPTY":  # no passage of the folder shares a word with the statement
        return Record("deterministic", "NOT_FOUND", "NOT_IN_CORPUS", "corpus",
                      analysis="no passage of the attached folders mentions this statement",
                      what_source_says="the folder has nothing on this",
                      prompt_version=PROMPT_VERSION)  # fmt: skip
    if reason not in {
        "MISSING_BIB_ENTRY", "MALFORMED_BIB_ENTRY", "NO_SOURCE", "SOURCE_IDENTITY_MISMATCH",
        "SCANNED_PDF", "EXTRACTION_FAILED", "FIGURE_NOT_RENDERED",
    }:  # fmt: skip
        reason = "EXTRACTION_FAILED"
    return Record("deterministic", "UNCHECKABLE", reason, "none",
                  analysis=getattr(unit, "source_note", "") or None,
                  prompt_version=PROMPT_VERSION)  # fmt: skip


def no_vision_record(why: str) -> Record:
    """A figure unit when no model can read images (stored, replaced once one can)."""
    return Record("deterministic", "UNCHECKABLE", "NO_VISION_MODEL", "none", analysis=why or None,
                  prompt_version=PROMPT_VERSION)  # fmt: skip


def store_result(
    conn: sqlite3.Connection, run_id: str, unit_key: str, r: Record, context_hash: str = ""
) -> int:
    """Store one result; `context_hash` is '' for a plain check and the PREMISE STATUS hash for
    a re-check under a premise context (R13), which `current_results` never reads."""
    cur = conn.execute(
        "INSERT INTO verification_results(unit_key, run_id, created_at, origin, verdict,"
        " reason_code, citation_function, evidence_scope, claim_scope, analysis, what_is_wrong,"
        " what_source_says, suggested_fix, confidence, evidence_json, needs_review, model,"
        " prompt_version, input_tokens, output_tokens, cost_usd, raw_response, context_hash,"
        " table_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            unit_key, run_id, datetime.now(UTC).isoformat(), r.origin, r.verdict, r.reason_code,
            r.citation_function, r.evidence_scope, r.claim_scope, r.analysis, r.what_is_wrong,
            r.what_source_says, r.suggested_fix, r.confidence,
            json.dumps(r.evidence, ensure_ascii=False), int(r.needs_review), r.model,
            r.prompt_version, r.input_tokens, r.output_tokens, r.cost_usd, r.raw_response,
            context_hash, r.table_json or "",
        ),
    )  # fmt: skip
    return cur.lastrowid


class CostBudget:
    """Stops scheduling when spent + in-flight + the next estimate would exceed the cap."""

    def __init__(self, max_usd: float | None) -> None:
        self.max_usd = max_usd
        self.spent = 0.0
        self.reserved = 0.0
        self.completed = 0
        self.unknown_cost_calls = 0

    def estimate(self, initial: float | None = None) -> float:
        if self.completed:
            return self.spent / self.completed
        return initial or 0.0

    def reserve(self, initial: float | None = None) -> float | None:
        est = self.estimate(initial)
        if self.max_usd is not None and self.spent + self.reserved + est > self.max_usd + 1e-12:
            return None
        self.reserved += est
        return est

    def settle(self, est: float, cost: float | None) -> None:
        self.reserved -= est
        self.completed += 1
        if cost is None:
            self.unknown_cost_calls += 1
        else:
            self.spent += cost


async def verify_unit(
    unit: Unit,
    conn: sqlite3.Connection,
    verifier: Verifier,
    settings: Settings,
    *,
    report_language: str = "en",
    cache: GlobalCache | None = None,
) -> Record:
    """One unit end to end. Raises ProviderError if the provider fails or stays unparsable."""
    images: list[bytes] = []
    if unit.is_figure:
        from texclaim.figures.service import unit_images

        files = unit_images(conn, unit.bib_key)
        if not files:
            return Record("deterministic", "UNCHECKABLE", "FIGURE_NOT_RENDERED", "none",
                          analysis=unit.source_note or "the rendered image is missing",
                          prompt_version=PROMPT_VERSION)  # fmt: skip
        images = [f.read_bytes() for f in files]
    query = " ".join(
        filter(None, [unit.text_norm, unit.attributed_span, unit.prenote, unit.postnote])
    )
    mlang = claim_language(unit)
    quote_ev = None
    if unit.bib_key == "@quote":  # quotations against the transcripts (phase 28)
        from dataclasses import replace

        from texclaim.quotes import service as quotes

        qa = quotes.attempt(unit, report_language)
        if qa.record is not None:
            qa.record.model = None
            return qa.record
        if qa.evidence is None or not qa.evidence.blocks:
            return Record("deterministic", "UNCHECKABLE", "EXTRACTION_FAILED", "none",
                          prompt_version=PROMPT_VERSION)  # fmt: skip
        unit = replace(unit, quote_note=qa.note)
        quote_ev = qa.evidence
    table = None
    if getattr(unit, "has_tables", False):  # figures looked up in tables first (phase 27b)
        from texclaim.tables import service as tables

        try:
            table = await tables.attempt(unit, conn, verifier, cache, report_language, mlang)
        except Exception as e:  # noqa: BLE001 - a table problem never stops the usual check
            import logging

            logging.getLogger(__name__).warning("table lookup failed: %s", e)
            table = None
        if table is not None and table.record is not None:
            table.record.table_json = tables.info_json(table.info)
            table.record.calls = table.calls
            table.record.model = getattr(verifier, "model", None)
            return table.record
        if table is not None and table.note:
            from dataclasses import replace

            unit = replace(unit, table_note=table.note)
    slang = (unit.source_language or "").split("-")[0].lower()
    if unit.strategy == "passages" and slang and slang != mlang and corpus_free(unit):
        terms = cache.get_terms(unit.claim_hash, slang) if cache else None
        if terms is None:
            terms = await verifier.translate(unit.attributed_span or unit.text_norm, slang)
            if cache:
                cache.put_terms(unit.claim_hash, slang, terms)
        query += " " + terms
    corpus = unit.corpus_evidence if unit.bib_key == "@corpus" else quote_ev
    ev: Evidence = (
        corpus
        if corpus is not None
        else build_evidence(
            conn,
            strategy=unit.strategy,
            text_sha256=unit.text_sha256,
            query_text=query,
            prenote=unit.prenote,
            postnote=unit.postnote,
            passage_budget_tokens=settings.evidence.passage_budget_tokens,
            pages=unit.self_pages if unit.strategy == "full" else None,
            paras=unit.self_paras if unit.strategy == "full" else None,
            chunk_ids=unit.self_chunks if unit.strategy == "passages" else None,
            statement=unit.text_norm if _structured(unit) else None,
        )
    )
    if table is not None and table.blocks:  # the candidate rows come first
        ev = Evidence(ev.strategy, ev.scope, table.blocks + ev.blocks, ev.page_labels,
                      ev.page_starts)  # fmt: skip
    if not ev.blocks:
        return Record("deterministic", "UNCHECKABLE", "EXTRACTION_FAILED", "none",
                      prompt_version=PROMPT_VERSION)  # fmt: skip

    in_tok = out_tok = 0
    cost: float | None = None
    raw = ""
    feedback: str | None = None
    schema_ok = getattr(verifier, "supports_schema", True)
    cache_src = bool(getattr(verifier, "is_anthropic", False)) and unit.strategy == "full"
    final = None
    out = None
    for attempt in (1, 2):
        messages = build_messages(
            unit, ev, report_language=report_language, manuscript_language=mlang,
            feedback=feedback, json_schema_in_prompt=not schema_ok, cache_source=cache_src,
        )  # fmt: skip
        call = await verifier.verify(
            VerifyRequest(unit, ev, messages, report_language, attempt, images)
        )
        in_tok += call.input_tokens or 0
        out_tok += call.output_tokens or 0
        if call.cost_usd is not None:
            cost = (cost or 0.0) + call.cost_usd
        raw = call.raw
        if call.output is None:
            if attempt == 2:
                raise ProviderError(call.error or "unparsable model output")
            feedback = call.error or "the output was not valid JSON for the schema"
            continue
        out = call.output
        final = finalize(
            out, ev,
            unit.text_norm if getattr(unit, "origin", "cited") in ("internal", "figure")
            and corpus_free(unit) else None,  # a folder document may say it word for word
            figure=unit.is_figure,
        )  # fmt: skip
        if not final.problems:
            break
        feedback = "; ".join(final.problems)
    assert out is not None and final is not None
    if out.suggested_fix:
        out.suggested_fix = tidy_fix(out.suggested_fix, unit.file_path)
    if unit.bib_key == "@quote":
        from texclaim.quotes.service import model_reason

        final.reason_code = model_reason(unit, final.verdict, final.reason_code)
    elif getattr(unit, "attribution", None) and final.verdict == "NOT_FOUND":
        final.reason_code = "MISATTRIBUTED"  # the source the statement names does not say it
    body_self = (
        getattr(unit, "origin", "cited") == "internal"
        and not getattr(unit, "role", "")  # abstract/conclusion overstatements stay findings
        and unit.bib_key != "@corpus"  # a folder that shows only part of it is a real gap
        and final.reason_code == "INSUFFICIENT_EVIDENCE"
    )
    coerce = body_self and (
        final.verdict == "PARTIALLY_SUPPORTED"
        # outside academic papers a fact the body states once is primary evidence (prompt rule
        # 10: "otherwise UNCHECKABLE"); models still answer Not found for lack of a second
        # mention, which flagged most correct body statements of policies, memos and web pages
        # (evals/docs, phase 29). Academic body claims without a citation stay findings.
        or (final.verdict == "NOT_FOUND" and getattr(unit, "profile", "academic") != "academic")
    )  # a body measurement "partially supported for lack of evidence" is not a finding
    if coerce:
        final.verdict, final.reason_code = "UNCHECKABLE", "INSUFFICIENT_EVIDENCE"
        out.what_is_wrong = out.suggested_fix = None
    rec = Record(
        "llm", final.verdict, final.reason_code, ev.scope, out.citation_function, out.claim_scope,
        out.analysis, out.what_is_wrong, out.what_source_says, out.suggested_fix, out.confidence,
        final.quotes, False, getattr(verifier, "model", None), PROMPT_VERSION,
        in_tok, out_tok, cost, raw,
    )  # fmt: skip
    if table is not None and table.info:
        from texclaim.tables.service import info_json

        rec.table_json = info_json(table.info)
        rec.cost_usd = None if rec.cost_usd is None and not table.cost else (
            (rec.cost_usd or 0.0) + table.cost)  # fmt: skip
        rec.calls += table.calls
    if final.problems and not coerce:  # a coerced body fact claims nothing to review
        rec.needs_review = True
        if final.quote_problem:
            rec.verdict, rec.reason_code = "UNCHECKABLE", "UNVERIFIABLE_EVIDENCE"
            rec.what_is_wrong = rec.what_source_says = rec.suggested_fix = None
        elif rec.verdict == "UNCHECKABLE" and rec.reason_code == "NONE":
            rec.reason_code = "OTHER"
    return rec


@dataclass
class QueueOutcome:
    verified: int = 0
    skipped: int = 0
    errors: int = 0
    budget_exhausted: bool = False
    interrupted: bool = False
    llm_calls: int = 0
    cost_usd: float = 0.0


async def run_queue(
    queue: list[Unit],
    conn: sqlite3.Connection,
    verifier: Verifier,
    settings: Settings,
    *,
    run_id: str,
    budget: CostBudget,
    concurrency: int = 4,
    stop: asyncio.Event | None = None,
    report_language: str = "en",
    cache: GlobalCache | None = None,
    on_result: Callable[[Unit, Record], None] | None = None,
    vision: Verifier | None = None,
) -> QueueOutcome:
    """Verify units with bounded concurrency; each result is committed as soon as it arrives.
    Figure units go to `vision` (the model that reads images; the main verifier if None)."""
    out = QueueOutcome()
    sem = asyncio.Semaphore(max(1, concurrency))
    write_lock = asyncio.Lock()
    stop = stop or asyncio.Event()

    def pick(u: Unit) -> Verifier:
        return vision if (vision is not None and u.is_figure) else verifier

    async def one(u: Unit) -> None:
        v = pick(u)
        estimator = getattr(v, "estimate_cost", None)
        async with sem:
            if stop.is_set():
                out.interrupted = True
                out.skipped += 1
                return
            est = budget.reserve(estimator(u) if estimator else None)
            if est is None:
                out.budget_exhausted = True
                out.skipped += 1
                return
            try:
                rec = await verify_unit(
                    u, conn, v, settings, report_language=report_language, cache=cache
                )
            except Exception as e:  # noqa: BLE001 - provider errors are recorded, never cached
                budget.settle(est, 0.0)
                out.errors += 1
                msg = f"{type(e).__name__}: {e}"[:300]
                async with write_lock:
                    conn.execute(
                        "INSERT INTO run_errors VALUES (?,?,?,?,?,?)",
                        (run_id, u.unit_key, "verify", type(e).__name__, msg,
                         datetime.now(UTC).isoformat()),
                    )  # fmt: skip
                return
            budget.settle(est, rec.cost_usd)
            async with write_lock:
                store_result(conn, run_id, u.unit_key, rec, u.context_hash)
                out.verified += 1
                out.llm_calls += rec.calls
                out.cost_usd += rec.cost_usd or 0.0
            if on_result:
                on_result(u, rec)

    await asyncio.gather(*(one(u) for u in queue))
    return out


def write_deterministic(conn: sqlite3.Connection, run_id: str, unit: Unit) -> None:
    store_result(conn, run_id, unit.unit_key, deterministic_record(unit))


_BRACKETED_CITE = re.compile(r"\[\s*(\\[A-Za-z]*cite[A-Za-z]*\*?(?:\[[^\]]*\])*\{[^}]*\})\s*\]")


def tidy_fix(fix: str, file_path: str) -> str:
    """Models sometimes wrap LaTeX citation commands in brackets: '[\\cite{x}]' -> '\\cite{x}'."""
    if file_path.endswith(".tex"):
        fix = _BRACKETED_CITE.sub(r"\1", fix)
    return fix
