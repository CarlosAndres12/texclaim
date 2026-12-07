"""Plain data records shared across subsystems."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Diagnostic:
    """A parsing or integrity warning that becomes a report line, never a crash."""

    code: str
    detail: str
    severity: str = "warning"
    file: str | None = None
    line: int | None = None


@dataclass
class SourceFile:
    path: str  # relative to the paper folder
    kind: str  # tex | bib
    sha256: str
    size_bytes: int
    text: str = field(default="", repr=False)
    # (offset, section stack after the event); the stack is a tuple of (level, title)
    section_events: list[tuple[int, tuple[tuple[int, str], ...]]] = field(default_factory=list)
    entry_stack: tuple[tuple[int, str], ...] = ()


@dataclass
class Unit:
    """One verification unit: a (claim, cited key) pair plus what is known about its source."""

    unit_key: str
    bib_key: str
    claim_hash: str
    text_norm: str
    context_norm: str
    unit_kind: str
    section_path: str
    file_path: str
    line_start: int
    cite_command: str
    prenote: str | None
    postnote: str | None
    group_keys: list[str]
    attributed_span: str
    other_keys: list[str]
    source_status: str
    text_sha256: str | None
    source_language: str | None
    source_provider: str | None
    source_version: str | None
    strategy: str  # full | passages | abstract | none
    order: int = 0
    claim_scope: str = "auto"  # auto | sentence | two | paragraph
    prev_norm: str = ""
    para_norm: str = ""
    origin: str = "cited"
    role: str = ""
    claim_keys: list[str] = field(default_factory=list)  # every claim (K-...) using this unit
    claim_kind: str | None = None  # set by a person (R22 a); changes the prompt rules
    # the document profile (texclaim.profiles) and, outside academic, the statement's type as
    # detected (a person's kind wins); both change the prompt rules
    profile: str = "academic"
    claim_type: str | None = None
    # `@self` units (phase 25): the sections (page indexes) or passages (chunk ids) the check is
    # given, and the key the unit had before selective keys (to count one-time re-checks)
    self_pages: list[int] | None = None
    self_paras: list[list[int]] | None = None  # [page, paragraph] of summary sections
    self_chunks: list[str] | None = None
    legacy_key: str | None = None
    # a re-check under a premise context (R13): the PREMISE STATUS block and its hash
    context_block: str = ""
    context_hash: str = ""
    # why the source cannot be used (a figure that was not rendered), shown with UNCHECKABLE
    source_note: str = ""
    # `@corpus` units (phase 27): the passages chosen from the attached folders, and the
    # multi-document evidence built from them (texclaim.corpus.retrieve)
    corpus_chunks: list[str] | None = None
    corpus_evidence: object = None
    # tables (phase 27b): the unit's source has tables to look figures up in; for `@corpus`
    # units the folder's table documents chosen at planning time (ref, provenance, tables JSON);
    # the TABLE LOOKUP note for the model when several rows could be meant
    has_tables: bool = False
    corpus_tables: list | None = None
    table_note: str = ""
    # quotations and attributions (phase 28): a `@quote` unit's quotes with their alignment
    # (texclaim.quotes.service), the transcripts' speakers, and the note for the model; a unit
    # an attribution resolved to: {"phrase", "label", "kind"}
    quote: list | None = None
    quote_speakers: list | None = None
    quote_note: str = ""
    attribution: dict | None = None
    document: str = ""  # multi-document projects: the statement's document (phase 30)

    @property
    def is_figure(self) -> bool:
        return self.bib_key.startswith("@fig:")


@dataclass
class CitationRec:
    bib_key: str
    cite_command: str
    prenote: str | None
    postnote: str | None
    group_keys: list[str]
    attributed_span: str
    char_start: int
    char_end: int
    unit_key: str = ""


@dataclass
class ClaimRec:
    claim_hash: str
    file_path: str
    line_start: int
    line_end: int
    char_start: int
    char_end: int
    section_path: str
    unit_kind: str
    raw_latex: str
    text_norm: str
    context_norm: str
    citations: list[CitationRec] = field(default_factory=list)
    prev_norm: str = ""  # previous sentence of the same paragraph
    para_norm: str = ""  # the whole paragraph
    origin: str = "cited"  # cited | internal | uncited (inventory only: no units)
    role: str = ""  # '' | abstract | conclusion
    claim_key: str = ""  # K-<hash>[#n], set when the snapshot is written
    ordinal: int = 1
    attribution: str = ""  # "according to X" → X (non-academic profiles, PLAN_V4 §6.4)
    document: str = ""  # multi-document projects: the manuscript document it belongs to


# ---- verifier contract (PLAN §11.4) -------------------------------------------------------
from typing import Literal  # noqa: E402

from pydantic import BaseModel, Field  # noqa: E402


class Quote(BaseModel):
    block_id: str = Field(description="ID of the SOURCE block the quote is copied from")
    text: str = Field(description="Verbatim excerpt, at most 300 characters")


class VerifierOutput(BaseModel):
    # Reasoning fields come first: models generate fields in schema order.
    citation_function: Literal["SUPPORTS_CLAIM", "ATTRIBUTION", "POINTER"]
    claim_scope: str = Field(description="What this citation is responsible for, in one sentence")
    quotes: list[Quote] = Field(
        description="0 to 3 verbatim quotes that support or refute the claim"
    )
    analysis: str = Field(description="At most 120 words comparing the claim with the quotes")
    verdict: Literal["SUPPORTED", "PARTIALLY_SUPPORTED", "CONTRADICTED", "NOT_FOUND", "UNCHECKABLE"]
    reason_code: Literal[
        "NONE", "INSUFFICIENT_EVIDENCE", "EVIDENCE_IN_FIGURE_OR_TABLE", "OFF_TOPIC_SOURCE", "OTHER"
    ]
    what_is_wrong: str | None
    what_source_says: str | None
    suggested_fix: str | None = Field(
        description="Minimal rewrite of the LaTeX sentence, citation commands kept"
    )
    confidence: Literal["low", "medium", "high"]


class DocOutput(VerifierOutput):
    """The answer for a statement of a non-academic document (texclaim.profiles): opinions and
    forecasts are UNCHECKABLE / OPINION; a requirement that does not apply is NOT_APPLICABLE."""

    reason_code: Literal[
        "NONE", "INSUFFICIENT_EVIDENCE", "EVIDENCE_IN_FIGURE_OR_TABLE", "OFF_TOPIC_SOURCE",
        "OPINION", "NOT_APPLICABLE", "OTHER",
    ]  # fmt: skip


class CorpusOutput(VerifierOutput):
    """The answer for a statement checked against a folder of documents (CORPUS_SYSTEM)."""

    reason_code: Literal[
        "NONE", "INSUFFICIENT_EVIDENCE", "EVIDENCE_IN_FIGURE_OR_TABLE", "SOURCES_CONFLICT",
        "OPINION", "NOT_APPLICABLE", "OTHER",
    ]  # fmt: skip


class FigureOutput(VerifierOutput):
    """The answer for a statement checked against a figure (FIGURE_SYSTEM)."""

    reason_code: Literal[
        "NONE", "INSUFFICIENT_EVIDENCE", "FIGURE_UNREADABLE", "OFF_TOPIC_SOURCE", "OTHER"
    ]


class QuoteOutput(VerifierOutput):
    """The answer for a quotation checked against transcripts (QUOTE_SYSTEM)."""

    reason_code: Literal[
        "NONE", "MISQUOTED", "OUT_OF_CONTEXT", "WRONG_SPEAKER", "INSUFFICIENT_EVIDENCE", "OTHER"
    ]
