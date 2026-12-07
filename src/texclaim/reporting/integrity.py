"""Deterministic bibliography and source integrity checks (PLAN §13.1)."""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass

from rapidfuzz import fuzz

from texclaim.db.state_store import transaction
from texclaim.formats.citations import is_generated
from texclaim.parser.bib_parser import arxiv_doi
from texclaim.parser.claim_extractor import SELF_KEY
from texclaim.pipeline import Prepared
from texclaim.reporting.bibcheck import (
    compare,
    corrections,
    raw_fields,
    render_corrected,
    unprotected_caps,
)
from texclaim.sources.identity import norm

SEVERITY = {
    "MISSING_BIB_ENTRY": "error", "MALFORMED_BIB_ENTRY": "error", "DUPLICATE_BIB_KEY": "warning",
    "MISSING_FIELDS": "warning", "DOI_MISMATCH": "error", "METADATA_MISMATCH": "warning",
    "DOI_AVAILABLE": "info", "RETRACTED": "error", "PREPRINT_EVIDENCE": "info",
    "SUSPICIOUS_SOURCE_TEXT": "warning", "SOURCE_IDENTITY_MISMATCH": "warning",
    "UNCITED_ENTRIES": "info", "TITLE_MISMATCH": "warning", "AUTHORS_MISMATCH": "warning",
    "VENUE_MISMATCH": "warning", "BIBLIO_MISMATCH": "warning", "YEAR_OFF_BY_ONE": "info",
    "METADATA_UNVERIFIED": "info", "PUBLISHED_VERSION": "info", "DUPLICATE_ENTRY": "warning",
    "UNPROTECTED_CAPS": "info",
}  # fmt: skip


@dataclass
class Issue:
    code: str
    severity: str
    detail: str
    bib_key: str | None = None
    file: str | None = None
    line: int | None = None

    @property
    def issue_id(self) -> str:
        raw = f"{self.code}|{self.bib_key}|{self.file}|{self.line}|{self.detail}"
        return "I-" + hashlib.sha256(raw.encode()).hexdigest()[:8]


def compute_integrity(
    prep: Prepared, conn: sqlite3.Connection, *, list_uncited: bool = False
) -> list[Issue]:
    parsed, bibdb, results = prep.parsed, prep.bibdb, prep.results
    first_use: dict[str, tuple[str, int]] = {}
    for c in parsed.claims:
        for cit in c.citations:
            first_use.setdefault(cit.bib_key, (c.file_path, c.line_start))
    nocite = {k for k, *_ in parsed.nocite_keys}
    issues: list[Issue] = []

    for d in [*parsed.diagnostics, *bibdb.diagnostics]:
        issues.append(Issue(d.code, d.severity, d.detail, None, d.file, d.line))

    for key, (f, ln) in first_use.items():
        if key == SELF_KEY:
            continue
        r = results.get(key)
        e = bibdb.entries.get(key)
        if r is None:
            continue
        if r.status == "MISSING_BIB_ENTRY":
            issues.append(
                Issue("MISSING_BIB_ENTRY", "error", f"no .bib entry for `{key}`", key, f, ln)
            )
            continue
        if r.status == "MALFORMED_BIB_ENTRY":
            issues.append(
                Issue("MALFORMED_BIB_ENTRY", "error", f"`{key}` cannot be parsed", key, f, ln)
            )
            continue
        assert e is not None
        if is_generated(key) and not e.doi and not e.arxiv_id:
            continue  # a link or footnote without a DOI: no bibliography to check (§6.4)
        # OpenAlex first; Crossref when OpenAlex has no record
        w = r.work or r.metadata
        src = "OpenAlex" if r.work else (r.metadata_source or "Crossref")
        if e.missing_fields:
            issues.append(
                Issue("MISSING_FIELDS", "warning", f"`{key}` lacks {', '.join(e.missing_fields)}",
                      key, e.bib_file, e.line)
            )  # fmt: skip
        doi_mismatch = False
        if w and e.doi and w.doi == e.doi and e.title and w.title:
            score = fuzz.token_set_ratio(norm(e.title), norm(w.title))
            if score < 80:
                doi_mismatch = True
                issues.append(
                    Issue("DOI_MISMATCH", "error",
                          f"DOI {e.doi} resolves to “{w.title}” in {src}, not “{e.title}” "
                          f"(match {score:.0f})",
                          key, e.bib_file, e.line)
                )  # fmt: skip
        if not w:
            issues.append(
                Issue("METADATA_UNVERIFIED", "info",
                      "not found in OpenAlex or Crossref (or offline): title, authors, year, "
                      "journal and pages were not checked", key, e.bib_file, e.line)
            )  # fmt: skip
        if w:
            by_code: dict[str, list[str]] = {}
            # a DOI pointing at another work: comparing with that work says nothing more
            for code, detail in (
                [] if doi_mismatch else compare(e, w, doi_mismatch=False, source=src)
            ):
                by_code.setdefault(code, []).append(detail)
            for code, details in by_code.items():
                issues.append(
                    Issue(code, SEVERITY[code], "; ".join(details), key, e.bib_file, e.line)
                )
            journal = (e.raw_fields.get("journal") or "").lower()
            arxiv_only = (  # an arXiv DOI is no fix for a journal article
                w.doi and w.doi.startswith("10.48550/") and journal and "arxiv" not in journal
            )
            if (
                not e.doi
                and w.doi
                and not arxiv_only
                and w.doi != (arxiv_doi(e.arxiv_id) if e.arxiv_id else None)
            ):
                issues.append(
                    Issue(
                        "DOI_AVAILABLE", "info", f"add doi = {{{w.doi}}}", key, e.bib_file, e.line
                    )
                )
            if w.is_retracted:
                issues.append(
                    Issue("RETRACTED", "error", f"{src} marks this work as retracted", key, f, ln)
                )
        p = r.published
        if p and p.doi and p.doi != e.doi and not doi_mismatch:
            venue = p.venues[0] if p.venues else "a journal"
            issues.append(
                Issue("PUBLISHED_VERSION", "info",
                      f"the entry cites a preprint; it was published in {venue} ({p.year}), "
                      f"doi = {{{p.doi}}}", key, e.bib_file, e.line)
            )  # fmt: skip
        raw_title = dict(raw_fields(e.raw_text)).get("title") if e.raw_text else None
        caps = unprotected_caps(raw_title) if raw_title else []
        if caps:
            shown = ", ".join("{" + c + "}" for c in caps[:5]) + (" …" if len(caps) > 5 else "")
            issues.append(
                Issue("UNPROTECTED_CAPS", "info",
                      f"most BibTeX styles lower-case these title words; protect them with "
                      f"braces: {shown}", key, e.bib_file, e.line)
            )  # fmt: skip
        if r.status == "FULL_TEXT" and r.version == "submittedVersion":
            issues.append(
                Issue(
                    "PREPRINT_EVIDENCE",
                    "info",
                    "evidence taken from a preprint version",
                    key,
                    f,
                    ln,
                )
            )
        if any(x.get("code") == "SOURCE_IDENTITY_MISMATCH" for x in r.failures):
            issues.append(
                Issue("SOURCE_IDENTITY_MISMATCH", "warning",
                      "a file found for this entry is not the cited work (often a wrong DOI)",
                      key, e.bib_file, e.line)
            )  # fmt: skip
        if (
            r.text_sha256
            and conn.execute(
                "SELECT 1 FROM chunks WHERE text_sha256=? AND is_suspicious=1 LIMIT 1",
                (r.text_sha256,),
            ).fetchone()
        ):
            issues.append(
                Issue("SUSPICIOUS_SOURCE_TEXT", "warning",
                      "the source contains instructions aimed at AI readers", key, f, ln)
            )  # fmt: skip

    # The same work under two keys (same DOI, or same title and year)
    seen: dict[tuple[str, str], str] = {}
    for key in first_use:
        e = bibdb.entries.get(key)
        if not e or (is_generated(key) and not e.doi):
            continue
        ids = [("doi", e.doi)] if e.doi else []
        if e.title and len(norm(e.title)) > 20:
            ids.append(("title", f"{norm(e.title)}|{e.year}"))
        for kind, value in ids:
            other = seen.setdefault((kind, value), key)
            if other != key:
                what = f"DOI {e.doi}" if kind == "doi" else "title and year"
                issues.append(
                    Issue("DUPLICATE_ENTRY", "warning",
                          f"`{key}` and `{other}` are the same work ({what}); cite one key",
                          key, e.bib_file, e.line)
                )  # fmt: skip
                break

    for key, files in bibdb.duplicates.items():
        if key in first_use or key in nocite:
            issues.append(
                Issue("DUPLICATE_BIB_KEY", "warning",
                      f"`{key}` is defined in {', '.join(dict.fromkeys(files))}; the first wins",
                      key, files[0])
            )  # fmt: skip

    if "*" not in nocite:
        uncited = sorted(set(bibdb.entries) - set(first_use) - nocite
                         - {k for k in bibdb.entries if is_generated(k)})  # fmt: skip
        if uncited:
            detail = f"{len(uncited)} .bib entries are never cited"
            if list_uncited:
                detail += ": " + ", ".join(uncited)
            issues.append(Issue("UNCITED_ENTRIES", "info", detail))
    order = {"error": 0, "warning": 1, "info": 2}
    issues.sort(
        key=lambda i: (order[i.severity], i.code, i.file or "", i.line or 0, i.bib_key or "")
    )
    return issues


def compute_corrections(prep: Prepared) -> list[dict]:
    """Suggested values for cited entries that disagree with OpenAlex or Crossref. Entries whose
    DOI points at another work are left out: the record found is not the cited work."""
    out = []
    for key, r in prep.results.items():
        e = prep.bibdb.entries.get(key)
        w = r.work or r.metadata
        if key == SELF_KEY or not e or not w:
            continue
        if e.doi and w.doi == e.doi and e.title and w.title:
            if fuzz.token_set_ratio(norm(e.title), norm(w.title)) < 80:
                continue
        src = "OpenAlex" if r.work else (r.metadata_source or "Crossref")
        codes = {c for c, _ in compare(e, w, doi_mismatch=False, source=src)}
        if {"TITLE_MISMATCH", "METADATA_MISMATCH"} <= codes:
            continue  # title and year or first author differ: likely another work, not a typo
        fix = corrections(e, w, codes)
        if not fix:
            continue
        out.append({
            "bib_key": key, "bib_file": e.bib_file, "line": e.line, "source": src,
            "fields": {k: [old, new] for k, (old, new) in fix.items()},
            "bibtex": render_corrected(e, fix, src),
        })  # fmt: skip
    return sorted(out, key=lambda c: (c["bib_file"] or "", c["line"] or 0))


def corrections_bib(items: list[dict]) -> str:
    head = (
        "% texclaim: suggested corrections. Nothing here was written to your .bib file.\n"
        "% Each entry lists the old values above it; copy what you agree with.\n\n"
    )
    return head + "\n\n".join(c["bibtex"] for c in items) + "\n"


def write_integrity(conn: sqlite3.Connection, issues: list[Issue]) -> None:
    with transaction(conn):
        conn.execute("DELETE FROM integrity_issues")
        for i in issues:
            conn.execute(
                "INSERT OR REPLACE INTO integrity_issues VALUES (?,?,?,?,?,?,?)",
                (i.issue_id, i.code, i.severity, i.bib_key, i.file, i.line, i.detail),
            )
