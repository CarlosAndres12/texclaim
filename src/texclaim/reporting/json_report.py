"""Build the report data once; Markdown and JSON are two renderings of it (PLAN §13)."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

import texclaim
from texclaim.config import Settings
from texclaim.deps import detect as dd
from texclaim.deps import report as dr
from texclaim.deps import state as ds
from texclaim.deps import view as dv
from texclaim.reporting import review as rv
from texclaim.reporting import suppressions as sup
from texclaim.sources.global_cache import GlobalCache
from texclaim.verdicts import view as vw
from texclaim.verifier.validate import claim_outcome
from texclaim.versions import PROMPT_VERSION, REPORT_SCHEMA_VERSION

FLAG_ORDER = {"CONTRADICTED": 0, "PARTIALLY_SUPPORTED": 1, "NOT_FOUND": 2}
FLAGGED = set(FLAG_ORDER)
FIXES = {
    "MISSING_BIB_ENTRY": "add an entry for `{key}` to your .bib file",
    "MALFORMED_BIB_ENTRY": "fix the syntax of the .bib entry for `{key}`",
    "NO_SOURCE": "add `{pdf_dir}/{key}.pdf` (no open-access copy was found)",
    "SOURCE_IDENTITY_MISMATCH": "the file found is not the cited work; check the DOI or add the "
    "right PDF at `{pdf_dir}/{key}.pdf`",
    "SCANNED_PDF": "the PDF has no text layer (OCR is not supported); add a text PDF at "
    "`{pdf_dir}/{key}.pdf`",
    "EXTRACTION_FAILED": "the PDF could not be read; add another copy at `{pdf_dir}/{key}.pdf`",
    "INSUFFICIENT_EVIDENCE": "only the abstract or retrieved passages were available; add the "
    "full PDF at `{pdf_dir}/{key}.pdf` or use --evidence full",
    "UNVERIFIABLE_EVIDENCE": "the model's quotes could not be found in the source; check by hand "
    "or run --recheck flagged",
    "EVIDENCE_IN_FIGURE_OR_TABLE": "the evidence seems to be in a figure or table; check by hand",
    "OFF_TOPIC_SOURCE": "the cited work does not seem related to the claim; check the citation",
    "OTHER": "the model could not decide; check by hand",
    "FIGURE_NOT_RENDERED": "the figure could not be turned into an image; install the tool "
    "named, or check the figure by hand",
    "NO_VISION_MODEL": "no model that reads images is set; set TEXCLAIM_VISION_MODEL (for "
    "example cli:claude or cli:codex) and run again",
    "FIGURE_UNREADABLE": "the value cannot be read reliably from the figure; check by hand, or "
    "give the data in the figure's source (pgfplots coordinates or a table)",
    "NOT_IN_CORPUS": "the attached folders do not say this; add the document that does, or "
    "check by hand",
    "SOURCES_CONFLICT": "documents in the folder disagree; the verdict follows the preferred one "
    "(see the analysis)",
    "WRONG_SPEAKER": "another person said these words; correct the name or the quote",
    "MISQUOTED": "the quoted words differ from what was said in a way that changes the meaning; "
    "quote the transcript's words",
    "OUT_OF_CONTEXT": "the words were said, but their sentence gives them another meaning; quote "
    "more of it or paraphrase",
    "NOT_IN_TRANSCRIPT": "the speaker's transcripts do not contain these words; check your notes "
    "or add the recording's transcript",
    "SPEAKER_NOT_MAPPED": "the words were found under a speaker label that is not mapped to a "
    "name; map it with `texclaim attribution speaker`",
    "MISATTRIBUTED": "the source the statement names does not say this; name the right source or "
    "correct the statement",
    "NONE": "",
}


def _clean_hint(text: str | None) -> str | None:
    if not text:
        return None
    t = _smallcaps(text.strip())
    letters = sum(ch.isalpha() for ch in t)
    if letters < 4 or letters < 0.6 * len(t.replace(" ", "")) or len(t) > 80:
        return None
    if re.search(r"\b(19|20)\d\d\.", t):  # reference-list fragment
        return None
    return t


def _smallcaps(text: str) -> str:
    """'7.2 T EMPORAL AVERAGING' -> '7.2 TEMPORAL AVERAGING' (PDF small caps split words)."""
    return re.sub(r"\b([A-Z]) (?=[A-Z]{2,}\b)", r"\1", text)


def _link(cache: GlobalCache | None, row, page: int | None) -> str | None:
    sha = row["blob_sha256"]
    if cache and sha:
        p = cache.get_blob(sha)
        if p:
            return p.resolve().as_uri() + (f"#page={page}" if page else "")
    if row["doi"]:
        return f"https://doi.org/{row['doi']}"
    if row["openalex_id"]:
        return f"https://openalex.org/{row['openalex_id']}"
    return None


def build_report(
    conn: sqlite3.Connection,
    paper: Path,
    settings: Settings,
    *,
    run_id: str | None = None,
    cache: GlobalCache | None = None,
    notes: list[str] | None = None,
    includeonly: bool = False,
    report_language: str = "en",
    list_uncited: bool = False,
) -> dict:
    run = (
        conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if run_id
        else conn.execute("SELECT * FROM runs ORDER BY run_id DESC LIMIT 1").fetchone()
    )
    items = sup.load(paper)
    reviews = rv.load(paper)
    from texclaim.quotes.service import load_state as quote_state

    qstate = quote_state(paper)
    rows = conn.execute(
        "SELECT c.unit_key, c.bib_key, c.cite_command, c.prenote, c.postnote, c.group_keys,"
        " cl.claim_pk, cl.claim_hash, cl.file_path, cl.line_start, cl.line_end, cl.char_start,"
        " cl.char_end, cl.section_path, cl.unit_kind, cl.raw_latex, cl.text_norm, cl.origin AS"
        " claim_origin, cl.role, cl.claim_key,"
        " res.result_id, res.run_id AS result_run, res.origin, res.verdict, res.reason_code,"
        " res.citation_function, res.evidence_scope, res.claim_scope, res.analysis,"
        " res.what_is_wrong, res.what_source_says, res.suggested_fix, res.confidence,"
        " res.evidence_json, res.needs_review, res.model, res.prompt_version, res.table_json,"
        " cl.attribution AS claim_attribution,"
        " r.blob_sha256, r.doi, r.openalex_id, r.source_version, r.text_sha256, r.source_status,"
        " r.source_provider"
        " FROM citations c JOIN claims cl ON cl.claim_pk = c.claim_pk"
        " LEFT JOIN references_catalog r ON r.bib_key = c.bib_key"
        " LEFT JOIN current_results res ON res.unit_key = c.unit_key"
        " ORDER BY cl.claim_pk, c.citation_pk"
    ).fetchall()
    units: dict[str, dict] = {}
    units_by_claim: dict[int, list[dict]] = {}
    for r in rows:
        if r["verdict"] is None:
            continue
        if r["unit_key"] in units:
            if units[r["unit_key"]] not in units_by_claim.setdefault(r["claim_pk"], []):
                units_by_claim[r["claim_pk"]].append(units[r["unit_key"]])
            continue
        quotes = []
        for q in json.loads(r["evidence_json"] or "[]"):
            hint = None
            if r["text_sha256"] and r["bib_key"] != "@self":  # @self pages are sections
                h = conn.execute(
                    "SELECT section_hint FROM chunks WHERE text_sha256=? AND char_start<=?"
                    " AND char_end>? ORDER BY char_start DESC LIMIT 1",
                    (r["text_sha256"], q["char_start"], q["char_start"]),
                ).fetchone()
                hint = _clean_hint(h[0]) if h else None
            quotes.append({**q, "section": hint, "link": _link(cache, r, q.get("page"))})
        file_reason = sup.file_reason(items, r["claim_hash"], r["bib_key"])
        reason = file_reason or sup.pragma_reason(
            paper, r["file_path"], r["line_start"], r["line_end"], r["bib_key"]
        )
        source = "file" if file_reason else ("pragma" if reason else None)
        units[r["unit_key"]] = {
            "id": "F-" + r["unit_key"][:8], "unit_key": r["unit_key"],
            "file": r["file_path"], "line": r["line_start"], "line_end": r["line_end"],
            "char_start": r["char_start"], "char_end": r["char_end"],
            "section": r["section_path"], "unit_kind": r["unit_kind"], "bib_key": r["bib_key"],
            "cite_command": r["cite_command"], "prenote": r["prenote"], "postnote": r["postnote"],
            "claim_latex": r["raw_latex"], "claim_text": r["text_norm"],
            "claim_origin": r["claim_origin"], "role": r["role"],
            "verdict": r["verdict"], "reason_code": r["reason_code"], "origin": r["origin"],
            "evidence_scope": r["evidence_scope"], "citation_function": r["citation_function"],
            "claim_scope": r["claim_scope"], "analysis": r["analysis"],
            "what_is_wrong": r["what_is_wrong"], "what_source_says": r["what_source_says"],
            "suggested_fix": r["suggested_fix"], "confidence": r["confidence"],
            "needs_review": bool(r["needs_review"]), "model": r["model"],
            "prompt_version": r["prompt_version"], "source_version": r["source_version"],
            "source_provider": r["source_provider"], "quotes": quotes,
            "verified_this_run": bool(run)
            and r["result_run"] == run["run_id"]
            and r["origin"] in ("llm", "table"),
            "suppressed": reason is not None, "suppression_reason": reason,
            "suppression_source": source, "claim_hash": r["claim_hash"],
            "review": rv.get(reviews, r["claim_hash"], r["bib_key"]), "claim_key": r["claim_key"],
        }  # fmt: skip
        if r["table_json"]:  # figures looked up in tables (only units with tables have it)
            units[r["unit_key"]]["table_lookup"] = json.loads(r["table_json"])
        if r["bib_key"] == "@quote" or r["cite_command"] == "attribution":  # phase 28
            _quote_fields(units[r["unit_key"]], qstate, r)
        units_by_claim.setdefault(r["claim_pk"], []).append(units[r["unit_key"]])
    unit_list = list(units.values())
    figures = _figures(conn, unit_list)
    from texclaim import documents as mdocs
    from texclaim.reporting import crossdoc

    doc_of = mdocs.of_claims(conn)  # multi-document projects (phase 30); {} otherwise
    if doc_of:
        for u in unit_list:
            u["document"] = doc_of.get(u["claim_key"] or "", "")

    crows = vw.claim_rows(conn)
    view = vw.human_view(paper, crows)
    vw.apply_to_units(unit_list, view)
    claims = vw.build_claims(crows, units_by_claim, view)
    links = dv.build(paper, crows, dd.load(conn))
    overstated = dv.overstated(links.links)  # a note only: never a cap or a finding
    for c in claims:
        c["premises"], c["dependents"] = links.for_claim(c["key"])
        c["link_notes"] = list(links.notes.get(c["key"], []))
        if c["key"] in overstated:
            c["link_notes"].append("overstates_premise")
            c["overstates_premises"] = overstated[c["key"]]
        if doc_of:
            c["document"] = doc_of.get(c["key"], "")
    for u in unit_list:  # units[].link_notes: the note on the statement the unit checks
        k = u.get("claim_key")
        if k in overstated:
            u["link_notes"] = [{"code": "overstates_premise", "premises": overstated[k]}]
    cross_links = crossdoc.link_documents(links.links, doc_of) if doc_of else 0
    cstate = ds.load_state(conn, paper, rows=crows, view=view, links=links.links)
    dr.apply(cstate, claims, units_by_claim, run["run_id"] if run else None, links.notes)
    pages_only = False
    if doc_of:
        from texclaim.corpus.service import with_recorded_folders

        crossdoc.other_locations(unit_list, claims)
        pages_only = not with_recorded_folders(paper, settings).corpus.folders
    findings = compute_findings(unit_list, claims, crows, units_by_claim, pages_only=pages_only)
    docs_section = None
    if doc_of:
        findings += crossdoc.contradictions(conn)
        for f in findings:
            if not f.get("document"):
                f["document"] = doc_of.get(f.get("claim_key") or "", "")
        docs = mdocs.in_db(conn)
        docs_section = {
            "documents": crossdoc.documents_section(docs, unit_list, claims, findings),
            "contradictions": sum(1 for f in findings if f.get("kind") == "contradiction"),
            "cross_document_links": cross_links,
            "folder": "the other documents of the project (best passages)",
        }  # fmt: skip
    from texclaim import profiles

    profile = (profiles.stored(paper) or {}).get("profile") or profiles.ACADEMIC
    if not profiles.is_academic(profile):  # the detected claim type (a person's kind wins)
        for c in claims:
            c["claim_type"] = profiles.classify(c["text"] or "", profile)
        types = {c["key"]: c["claim_type"] for c in claims}
        for u in unit_list:
            u["claim_type"] = types.get(u["claim_key"])

    from texclaim.reporting.doccheck import DOC_CODES

    issues = []
    for i in conn.execute("SELECT * FROM integrity_issues"):
        issues.append(
            {"id": i["issue_id"], "code": i["code"], "severity": i["severity"],
             "bib_key": i["bib_key"], "file": i["file_path"], "line": i["line"],
             "detail": i["detail"],
             "group": "document" if i["code"] in DOC_CODES else "bibliography",
             "suppressed": sup.issue_reason(items, i["issue_id"]) is not None}
        )  # fmt: skip
    attributions = {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT claim_key, attribution, claim_hash FROM claims WHERE attribution != ''"
    )}  # fmt: skip
    resolved = qstate.get("attributions") or {}
    for c in claims:
        if attributions.get(c["key"]):
            c["attribution"], h = attributions[c["key"]]
            if h in resolved:  # the source it names (phase 28)
                c["attribution_source"] = {k: v for k, v in resolved[h].items() if k != "phrase"}
    att_section = attribution_section(conn, qstate, unit_list) if qstate else None
    ref = conn.execute(
        "SELECT source_version, text_sha256 FROM references_catalog WHERE bib_key='@doc'"
    ).fetchone()
    reference = None
    if ref is not None:
        n_pages = conn.execute("SELECT COUNT(*) FROM source_pages WHERE text_sha256=?",
                               (ref["text_sha256"],)).fetchone()[0]  # fmt: skip
        reference = {"name": ref["source_version"], "file": settings.against,
                     "pages": n_pages}  # fmt: skip
    from texclaim.corpus.report import build as corpus_build

    corpus = corpus_build(paper, settings, unit_list, claims, cache.root if cache else None)
    order = {"error": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda i: (order[i["severity"]], i["code"], i["file"] or "", i["line"] or 0))

    sources = []
    cov = {"full_text": 0, "abstract_only": 0, "none": 0}
    for r in conn.execute("SELECT * FROM references_catalog ORDER BY bib_key"):
        if r["bib_key"].startswith("@"):  # the manuscript and its figures are not cited works
            continue
        st = r["source_status"]
        cov[
            "full_text"
            if st == "FULL_TEXT"
            else "abstract_only"
            if st == "ABSTRACT_ONLY"
            else "none"
        ] += 1
        sources.append(
            {"bib_key": r["bib_key"], "openalex_id": r["openalex_id"], "doi": r["doi"],
             "title": r["title"], "provider": r["source_provider"], "version": r["source_version"],
             "status": st, "blob_sha256": r["blob_sha256"], "link": _link(cache, r, None)}
        )  # fmt: skip

    models = sorted({u["model"] for u in unit_list if u["model"]})
    this_run = sum(u["verified_this_run"] for u in unit_list)
    n_claims = sum(1 for c in crows if c.origin != "uncited")
    run_info = {
        "run_id": run["run_id"] if run else None,
        "started_at": run["started_at"] if run else None,
        "finished_at": run["finished_at"] if run else None,
        "status": run["status"] if run else None,
        "tool_version": texclaim.__version__,
        "models": models,
        "prompt_version": PROMPT_VERSION,
        "report_language": report_language,
        "llm_calls": run["llm_calls"] if run else 0,
        "llm_cost_usd": run["llm_cost_usd"] if run else 0.0,
        "openalex_cost_usd": run["openalex_cost_usd"] if run else 0.0,
        "counts": {
            "claims": n_claims, "units": len(unit_list), "verified_this_run": this_run,
            "reused": len(unit_list) - this_run, "inventory": len(crows),
            "human_verdicts": sum(1 for c in claims if c["human"])
            + sum(len(c["source_verdicts"]) for c in claims),
            "links": {st: sum(1 for x in links.links if x["status"] == st)
                      for st in ("active", "suggested", "rejected")},
            "cascade": dr.summary(cstate),
            **({"documents": len(docs_section["documents"])} if docs_section else {}),
        },
        "source_coverage": cov,
        "notes": list(notes or []) + (["\\includeonly is ignored: every included file was checked"]
                                       if includeonly else []),
    }  # fmt: skip
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "profile": profile,
        "run": run_info,
        "findings": findings,
        "units": unit_list,
        "claims": claims,
        "reanchor": [p.to_json() for p in view.placements],
        "links": links.links,
        "link_orphans": links.orphans,
        "figures": figures,
        "integrity": issues,
        "sources": sources,
        **({"reference_document": reference} if reference else {}),
        **({"corpus": corpus} if corpus else {}),
        **({"attributions": att_section} if att_section else {}),
        **({"documents": docs_section} if docs_section else {}),
        "pdf_dir": settings.pdf_dirs[0] if settings.pdf_dirs else "papers",
        "list_uncited": list_uncited,
    }


# An outside source addressed the statement: it supports it, or it is itself a finding
ADDRESSED = {"SUPPORTED", "PARTIALLY_SUPPORTED", "CONTRADICTED"}


def outside_source(bib_key: str) -> bool:
    """Cited works, links, footnotes, the reference document (`@doc`), folders (`@corpus`) and
    tables a statement names (`@tab:n`); not `@self` and not figures (`@fig:x`)."""
    return (
        not bib_key.startswith("@") or bib_key in ("@doc", "@corpus") or bib_key.startswith("@tab:")
    )


def covered_self(units_by_claim: dict[int, list[dict]]) -> set[int]:
    """`@self` units (by `id`) whose model verdict Not found, or a Can't tell that needs review,
    is no finding: an outside source addressed the statement (a table lookup, a folder, the
    reference document, a cited source). Such a statement is a primary statement of that source,
    so the document need not say it again; the outside unit's verdict is its check (Supported
    stands; Partly true or False is its own finding). Contradicted and Partly supported `@self`
    verdicts stay findings (the document disagreeing with itself is an error whatever the source
    says), and so does a person's verdict. A unit shared by several statements is covered only
    when all of them are. Each covered unit gets `covered_by` (the outside source's key)."""
    claims_of: dict[int, int] = {}
    covered_in: dict[int, int] = {}
    by_id: dict[int, tuple[dict, str]] = {}
    for group in units_by_claim.values():
        source = min((u["bib_key"] for u in group if outside_source(u["bib_key"])
                      and u["effective_verdict"] in ADDRESSED), default=None)  # fmt: skip
        for u in group:
            if u["bib_key"] != "@self":
                continue
            claims_of[id(u)] = claims_of.get(id(u), 0) + 1
            if (source is not None and u["verdict_source"] == "model"
                    and u["effective_verdict"] in ("NOT_FOUND", "UNCHECKABLE")):  # fmt: skip
                covered_in[id(u)] = covered_in.get(id(u), 0) + 1
                by_id[id(u)] = (u, source)
    out = {i for i, n in covered_in.items() if n == claims_of[i]}
    for i in out:
        u, source = by_id[i]
        u["covered_by"] = source
    return out


def compute_findings(
    units: list[dict],
    claims: list[dict],
    crows: list[vw.ClaimRow],
    units_by_claim: dict[int, list[dict]],
    *,
    pages_only: bool = False,
) -> list[dict]:
    """Unit findings from each unit's own verdict (source-scope human, else the model's; claim
    scope also on `@self`/`@corpus` units), claim flags over cited units, and `human` findings.
    `pages_only`: a multi-document project whose `@corpus` checks read only the other documents
    of the project; there "not in the other documents" is normal and no finding."""
    findings: list[dict] = []
    covered = covered_self(units_by_claim)
    if pages_only:
        covered |= {id(u) for u in units if u["bib_key"] == "@corpus"
                    and u["verdict_source"] == "model"
                    and u["effective_verdict"] in ("NOT_FOUND", "UNCHECKABLE")}  # fmt: skip
    flagged = [u for u in units if u["effective_verdict"] in FLAGGED and id(u) not in covered]
    for u in sorted(flagged, key=lambda u: FLAG_ORDER[u["effective_verdict"]]):
        findings.append({**u, "kind": "unit"})
    for c in crows:
        if c.origin != "cited":  # claim-level flags apply to cited claims only
            continue
        verdicts = {
            u["bib_key"]: u["effective_verdict"]
            for u in units_by_claim.get(c.pk, [])
            if not u["bib_key"].startswith("@")
        }  # figures are not cited sources
        if not verdicts:
            continue
        flags = claim_outcome(verdicts)
        if flags["no_support"]:
            findings.append(
                {"kind": "claim", "id": f"C-{c.pk}", "flag": "no_support", "file": c.file,
                 "line": c.line, "claim_latex": c.latex, "suppressed": False,
                 "detail": "no cited source supports this claim", "claim_key": c.key,
                 "keys": sorted(verdicts)}
            )  # fmt: skip
        if flags["padding"]:
            findings.append(
                {"kind": "claim", "id": f"C-{c.pk}", "flag": "padding", "file": c.file,
                 "line": c.line, "claim_latex": c.latex, "suppressed": False,
                 "detail": "possible padding citation: " + ", ".join(flags["padding"]),
                 "claim_key": c.key, "keys": flags["padding"]}
            )  # fmt: skip
    for u in units:
        if id(u) in covered:
            continue
        if u["needs_review"] and u["verdict_source"] == "model" and u["verdict"] not in FLAGGED:
            findings.append({**u, "kind": "unit"})
    findings += vw.human_findings(claims)
    findings += dr.findings(claims)
    return findings


def fail_matches(report: dict, fail_on: list[str]) -> list[str]:
    """Unsuppressed findings that match `--fail-on`, by finding kind: verdicts (unit findings,
    on the unit's verdict, a person's source-scope verdict first), claim flags, `human`,
    `cascade` or a cascade code (premise_failed, premise_weak, premise_conflict,
    restatement_contradicted), and integrity codes."""
    wanted = {x.strip().lower() for x in fail_on}
    hit = []
    for f in report["findings"]:
        if f["suppressed"]:
            continue
        kind = f.get("kind", "unit")
        if kind == "claim":
            if f["flag"] in wanted:
                hit.append(f["id"])
        elif kind == "human":
            if "human" in wanted:
                hit.append(f["id"])
        elif kind == "cascade":
            if "cascade" in wanted or f["code"] in wanted:
                hit.append(f["id"])
        elif kind == "contradiction":  # across documents (phase 30)
            if "contradiction" in wanted or f["code"].lower() in wanted:
                hit.append(f["id"])
        elif kind == "unit":
            verdict = f.get("effective_verdict") or f["verdict"]
            human = f.get("verdict_source") == "human"
            reason = f.get("reason_code")
            if (verdict == "NOT_FOUND" and reason in ("NOT_IN_CORPUS", "NOT_IN_TRANSCRIPT")
                    and not human):  # fmt: skip
                if reason.lower() in wanted:  # "not in the folder" is not "not found"
                    hit.append(f["id"])
                continue
            if verdict.lower() in wanted or (
                f["needs_review"] and not human and "needs_review" in wanted
            ):
                hit.append(f["id"])
    for u in report["units"]:
        verdict = u.get("effective_verdict") or u["verdict"]
        if verdict == "UNCHECKABLE" and not u["suppressed"] and "uncheckable" in wanted:
            hit.append(u["id"])
    for i in report["integrity"]:
        if not i["suppressed"] and i["code"].lower() in wanted:
            hit.append(i["id"])
    return hit


def _figures(conn: sqlite3.Connection, units: list[dict]) -> list[dict]:
    """The manuscript's figures (PLAN_V4 §15.2); figure units get `figure` (number, caption,
    image path relative to the paper folder, render status)."""
    from texclaim.figures.service import figure_info, figure_rows

    out = []
    by_key = {}
    for row in figure_rows(conn):
        info = figure_info(row)
        by_key[info["key"]] = info
        out.append(info)
    for u in units:
        info = by_key.get(u["bib_key"])
        if info is not None:
            u["figure"] = {
                k: info[k]
                for k in (
                    "key",
                    "label",
                    "number",
                    "caption",
                    "kind",
                    "image",
                    "status",
                    "reason",
                    "file",
                    "line",
                )
            }
            info.setdefault("checks", 0)
            info["checks"] += 1
    for info in out:
        info.setdefault("checks", 0)
    return out


def _quote_fields(u: dict, qstate: dict, r) -> None:
    """A quotation unit's alignment, or the attribution a unit checks (phase 28)."""
    from texclaim.quotes.service import report_info

    if r["bib_key"] == "@quote":
        info = report_info(qstate, r["claim_hash"])
        if info:
            u["quote_check"] = info
        return
    att = (qstate.get("attributions") or {}).get(r["claim_hash"]) or {}
    u["attribution"] = {"phrase": att.get("phrase") or r["claim_attribution"] or "",
                        "status": att.get("status"), "label": att.get("label") or r["bib_key"],
                        "kind": att.get("kind"), "target": att.get("target")}  # fmt: skip


def attribution_section(conn: sqlite3.Connection, qstate: dict, units: list[dict]) -> dict:
    """The report's view of attributions and quotations: every attribution with the source it
    resolved to (or why not), every quotation with its alignment, and the transcripts' speakers."""
    rows = conn.execute(
        "SELECT claim_key, claim_hash, file_path, line_start, text_norm, attribution FROM claims"
        " ORDER BY claim_pk").fetchall()  # fmt: skip
    by_claim: dict[str, list[dict]] = {}
    for u in units:
        if u.get("claim_key"):
            by_claim.setdefault(u["claim_key"], []).append(u)
    atts, quotes = [], []
    seen_q: set[str] = set()
    for r in rows:
        a = (qstate.get("attributions") or {}).get(r["claim_hash"])
        mine = by_claim.get(r["claim_key"], [])
        if a and r["attribution"]:
            key = a.get("key")
            unit = next((u for u in mine if key and u["bib_key"] == key), None)
            atts.append({"claim_key": r["claim_key"], "file": r["file_path"],
                         "line": r["line_start"], "text": r["text_norm"],
                         **{k: a.get(k) for k in ("phrase", "status", "target", "label", "kind",
                                                  "score", "candidates", "key")},
                         "verdict": (unit or {}).get("effective_verdict") or (unit or {}).get(
                             "verdict"),
                         "reason_code": (unit or {}).get("reason_code"),
                         "unit_id": (unit or {}).get("id")})  # fmt: skip
        qs = (qstate.get("quotes") or {}).get(r["claim_hash"])
        if qs and r["claim_hash"] not in seen_q:
            seen_q.add(r["claim_hash"])
            unit = next((u for u in mine if u["bib_key"] == "@quote"), None)
            for q in qs:
                quotes.append({"claim_key": r["claim_key"], "file": r["file_path"],
                               "line": r["line_start"],
                               **{k: q.get(k) for k in ("quote", "speaker", "status", "partial",
                                                        "language", "transcript", "name",
                                                        "label", "person", "timestamp")},
                               "verdict": (unit or {}).get("effective_verdict") or (
                                   unit or {}).get("verdict"),
                               "reason_code": (unit or {}).get("reason_code"),
                               "unit_id": (unit or {}).get("id")})  # fmt: skip
    return {"items": atts, "quotes": quotes, "transcripts": qstate.get("transcripts") or [],
            "speakers": qstate.get("speakers") or []}  # fmt: skip
