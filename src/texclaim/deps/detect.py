"""Automatic dependency links (PLAN_V4 §4.2), cheapest first, no model calls except step 4.

1. Duplicates: near-identical sentences in different sections -> `repeats` (active).
2. Evidence links: the quotes of a claim's context-free `@self` result, mapped back to sentences
   through `self_spans`. SUPPORTED / PARTIALLY_SUPPORTED -> `derives` (`restates` when the two
   share a number with its unit or are near-equal); CONTRADICTED / NOT_FOUND -> `basis` (never
   caps; used by the cascade of phase 25 to offer re-checks). Active only when the model that
   wrote the result is trusted (`dependencies.evidence_links`, `MEASURED_ACCURACY`).
3. Cue links (always suggested): discourse markers ("therefore", "these results", "por lo tanto"),
   references to a table or figure, and a repeated number with its unit.
4. Model links (`dependencies.detect = "llm"`): see `texclaim.deps.llm`.

Direction of automatic links: summary -> conclusion -> body -> tables and captions (the summary
depends on the body, never the reverse); within one of these, the later sentence depends on the
earlier one unless the earlier one announces it ("below", "más adelante"). Evidence links keep the
direction the check gives them (a premise may come later), except that a summary or conclusion is
never a premise of the body: such links are only suggested.

Multi-document projects (phase 30): links may cross documents. Copies in different documents
are `repeats`; a statement whose check against the other documents (`@corpus`) quotes a
statement of another document gets an evidence link to it, as for `@self`; a repeated number
with its unit is a cue. Between two documents, the sentence that names the other document ("as
our annual report shows") rests on it; otherwise the later document rests on the earlier one
(the blind link checks may say it runs the other way).

Links are recomputed on every check and stored in `claim_links`; human edits (verdicts.json)
are applied on top when reports are built (`texclaim.deps.view`).
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from texclaim.verdicts.anchor import protected, score, tokens
from texclaim.verdicts.keys import key_text

KINDS = ("repeats", "restates", "derives")
ALL_KINDS = (*KINDS, "basis")
PRECEDENCE = {"repeats": 0, "restates": 1, "derives": 2, "basis": 3}
SUPPORTING = {"SUPPORTED", "PARTIALLY_SUPPORTED"}
COUNTER = {"CONTRADICTED", "NOT_FOUND"}

# Verdict accuracy measured on evals/papers (evals/RESULTS.md, 2026-12-06). Evidence links from a
# model at or above TRUSTED_ACCURACY are active; any other model's are suggested until measured.
MEASURED_ACCURACY = {
    "cli:claude": 1.00,
    "anthropic/claude-haiku-5-5": 0.98,
    "cli:codex": 0.98,
    "cli:codex/gpt-6-luna": 0.92,  # 0.96 on the synthetic papers
    "llamacpp/qwen3.5-2b": 0.57,
    "demo": 0.37,
}
TRUSTED_ACCURACY = 0.85
DUPLICATE_SCORE = 85.0  # token similarity (0-100) for `repeats`
NEAR_EQUAL = 80.0  # an evidence link between near-equal texts is `restates`
MIN_WORDS = 6


@dataclass
class Link:
    dependent: str
    premise: str
    kind: str  # repeats | restates | derives | basis
    method: str  # duplicate | evidence | cue | model
    status: str  # active | suggested
    group: str | None = None
    detail: dict = field(default_factory=dict)

    @property
    def pair(self) -> tuple[str, str]:
        return self.dependent, self.premise


@dataclass
class Sent:
    """A claim as link detection sees it."""

    key: str
    text: str
    latex: str
    file: str
    line: int
    order: int
    role: str
    unit_kind: str
    origin: str
    section: str
    para: str = ""
    doc: str = ""  # multi-document projects: the statement's document

    @property
    def top(self) -> str:
        if self.role == "abstract" and not self.section:
            return "Abstract"
        return (self.section or "").split(" > ")[0].strip()

    @property
    def is_data(self) -> bool:
        return self.unit_kind in ("table_row", "caption")


def sentences(conn: sqlite3.Connection) -> list[Sent]:
    rows = conn.execute(
        "SELECT claim_key, text_norm, raw_latex, file_path, line_start, section_path, role,"
        " unit_kind, origin, para_norm, document FROM claims ORDER BY claim_pk"
    ).fetchall()
    return [
        Sent(r["claim_key"], key_text(r["text_norm"]), r["raw_latex"] or "", r["file_path"],
             r["line_start"], i, r["role"] or "", r["unit_kind"], r["origin"],
             r["section_path"] or "", r["para_norm"] or "", r["document"] or "")
        for i, r in enumerate(rows)
        if r["claim_key"]
    ]  # fmt: skip


# ---- sentences that are not claims ------------------------------------------------------------
AIM = re.compile(
    r"^\W*(we (study|investigate|explore|ask|examine) (whether|how|if|what|why)"
    r"|in this (paper|work|article|study)|this (paper|work|article|study) "
    r"(studies|investigates|presents|explores|asks)"
    r"|estudiamos (si|c[oó]mo|qu[eé]|por qu[eé])|investigamos (si|c[oó]mo)"
    r"|en este (trabajo|art[ií]culo|estudio))",
    re.I,
)
FUTURE = re.compile(
    r"\b(in future work|future work will|we (will|plan to) (evaluate|study|explore|investigate"
    r"|extend|test)|en (los )?trabajos? futuros?|evaluaremos|estudiaremos|exploraremos"
    r"|extenderemos)\b",
    re.I,
)
POINTER = re.compile(
    r"^\W*((la|el)\s+)?(table|tabla|figure|figura|fig\.|section|secci[oó]n|cuadro)\s*~?\s*"
    r"(\[ref\]|\d+)",
    re.I,
)


def not_a_claim(s: Sent) -> bool:
    """Aims ("we study whether"), plans ("in future work") and pointers ("Table 2 lists") are
    neither dependents nor premises of automatic links."""
    return bool(AIM.search(s.text) or FUTURE.search(s.text) or POINTER.search(s.text))


# ---- direction ---------------------------------------------------------------------------------
FORWARD = re.compile(
    r"\b(below|later|hereafter|in the (next|following) sections?|as we (will )?show|we show in"
    r"|más adelante|a continuación|como (se )?(verá|veremos|mostraremos)"
    r"|en la (siguiente|próxima) sección)\b",
    re.I,
)


def rank(s: Sent) -> int:
    """Summary 0, conclusion 1, body 2, tables and captions 3: lower ranks depend on higher."""
    if s.is_data:
        return 3
    return {"abstract": 0, "conclusion": 1}.get(s.role, 2)


_DOC_WORD = re.compile(r"[a-záéíóúñü]+")


def names_document(s: Sent, document: str) -> bool:
    """Whether a sentence names another document of the project by its file name ("as our
    annual report shows" names annual-report-2025.md)."""
    from texclaim.text_utils import STOPWORDS

    stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", document.rsplit("/", 1)[-1]).lower()
    words = [w for w in _DOC_WORD.findall(stem) if len(w) >= 3 and w not in STOPWORDS]
    if not words or (len(words) == 1 and len(words[0]) < 6):
        return False
    have = set(_DOC_WORD.findall(s.text.lower()))
    return all(w in have or w.rstrip("s") in have for w in words)


def orient(a: Sent, b: Sent) -> tuple[Sent, Sent]:
    """(dependent, premise) for an automatic link between two sentences."""
    if a.doc and b.doc and a.doc != b.doc:  # two documents of a multi-document project
        na, nb = names_document(a, b.doc), names_document(b, a.doc)
        if na != nb:
            return (a, b) if na else (b, a)
        return (a, b) if a.order > b.order else (b, a)
    ra, rb = rank(a), rank(b)
    if ra != rb:
        return (a, b) if ra < rb else (b, a)
    later, earlier = (a, b) if a.order > b.order else (b, a)
    if FORWARD.search(earlier.text):
        return earlier, later
    return later, earlier


# ---- numbers -----------------------------------------------------------------------------------
_UNITS = {
    "%": "%", "percent": "%", "por ciento": "%", "‰": "‰",
    "ms": "ms", "s": "s", "sec": "s", "second": "s", "seconds": "s", "segundo": "s",
    "segundos": "s", "min": "min", "minute": "min", "minutes": "min", "minuto": "min",
    "minutos": "min", "h": "h", "hour": "h", "hours": "h", "hora": "h", "horas": "h",
    "day": "d", "days": "d", "día": "d", "días": "d",
    "point": "pt", "points": "pt", "punto": "pt", "puntos": "pt", "pp": "pt",
    "x": "x", "×": "x", "times": "x", "veces": "x",
    "k": "k", "thousand": "k", "mil": "k", "m": "M", "million": "M", "millones": "M",
    "millón": "M", "b": "B", "billion": "B",
    "gb": "GB", "mb": "MB", "tb": "TB", "€": "EUR", "eur": "EUR", "euros": "EUR",
    "usd": "USD", "$": "USD", "dollars": "USD", "dólares": "USD",
    "epoch": "epoch", "epochs": "epoch", "época": "epoch", "épocas": "epoch",
    "layer": "layer", "layers": "layer", "capa": "layer", "capas": "layer",
    "step": "step", "steps": "step", "paso": "step", "pasos": "step",
    "parameter": "param", "parameters": "param", "parámetro": "param", "parámetros": "param",
    "trial": "trial", "trials": "trial", "ensayo": "trial", "ensayos": "trial",
    "seed": "seed", "seeds": "seed", "semilla": "seed", "semillas": "seed",
}  # fmt: skip
_UNIT_RX = "|".join(sorted((re.escape(u) for u in _UNITS), key=len, reverse=True))
_NUMBER = re.compile(
    rf"(?<![\w.,])(\d+(?:[.,]\d+)?)(?:\s*({_UNIT_RX})(?![\w]))?", re.I
)  # fmt: skip


def numbers(text: str) -> set[tuple[str, str]]:
    """(number, unit) pairs: `11,2 %` -> ("11.2", "%"); the unit is "" when there is none."""
    out = set()
    for m in _NUMBER.finditer(text or ""):
        n = m.group(1).replace(",", ".")
        u = _UNITS.get((m.group(2) or "").lower(), "")
        out.add((n, u))
    return out


def _row(s: Sent) -> tuple[str, set[str]]:
    """A table row's label (first cell) and the numbers of its other cells."""
    cells = [re.sub(r"\[\w+\]", "", c).strip() for c in s.text.split("|")]
    nums = {n for c in cells[1:] for n, _ in numbers(c)}
    return (cells[0] if len(cells) > 1 else ""), nums


def _names(label: str, text: str) -> bool:
    return (
        bool(label)
        and re.search(r"(?<!\w)" + re.escape(label.lower()) + r"(?!\w)", text.lower()) is not None
    )


def shared_numbers(a: Sent, b: Sent) -> list[str]:
    """Distinctive numbers both sentences state: a number with the same unit, or a decimal with
    three digits or more. Against a table row (no units): any number of the row when the
    sentence names the row ("74 for SAC" and "SAC | 74 | ..."), else such a decimal or two
    numbers."""
    if a.is_data and b.is_data:
        return []
    if a.unit_kind == "table_row" or b.unit_kind == "table_row":
        row, sent = (a, b) if a.unit_kind == "table_row" else (b, a)
        label, rn = _row(row)
        common = sorted(rn & {n for n, _ in numbers(sent.text)})
        if common and _names(label, sent.text):
            return common
        strong = [n for n in common if "." in n and len(n.replace(".", "")) >= 3]
        return strong or (common if len(common) >= 2 else [])
    na, nb = numbers(a.text), numbers(b.text)
    out = []
    for n, u in na & nb:
        if u or ("." in n and len(n.replace(".", "")) >= 3):
            out.append(n + u)
    return sorted(out)


# ---- 1. duplicates -----------------------------------------------------------------------------
def _words(text: str) -> int:
    return len(re.findall(r"\w+", text))


def duplicate_links(sents: list[Sent]) -> list[Link]:
    from rapidfuzz import fuzz

    cands = [s for s in sents if not s.is_data and _words(s.text) >= MIN_WORDS]
    low = [s.text.lower() for s in cands]
    prot = [protected(tokens(s.text)) for s in cands]
    out = []
    for i, a in enumerate(cands):
        for j in range(i + 1, len(cands)):
            b = cands[j]
            if a.doc == b.doc and a.top == b.top and a.role == b.role:
                continue  # copies inside one section are not a summary of anything
            if fuzz.ratio(low[i], low[j]) < DUPLICATE_SCORE - 10:
                continue
            if prot[i] != prot[j]:
                continue  # same numbers, polarity, quantifiers and names, in the same order
            s = score(a.text, b.text)
            if s < DUPLICATE_SCORE:
                continue
            dep, prem = orient(a, b)
            out.append(Link(dep.key, prem.key, "repeats", "duplicate", "active",
                            detail={"score": round(s, 1)}))  # fmt: skip
    return out


# ---- 2. evidence links -------------------------------------------------------------------------
def trusted(model: str | None, setting: str = "auto", extra: list[str] | None = None) -> bool:
    if setting == "active":
        return True
    if setting == "suggested" or not model:
        return False
    if model in (extra or []):
        return True
    return MEASURED_ACCURACY.get(model, 0.0) >= TRUSTED_ACCURACY


def measured_models(extra: list[str] | None = None) -> list[str]:
    """The models on the measured list: their evidence links and the links their blind checks
    verify pass verdicts on (`dependencies.trusted_models` adds more)."""
    out = [m for m, acc in MEASURED_ACCURACY.items() if acc >= TRUSTED_ACCURACY]
    return out + [m for m in extra or [] if m not in out]


def _self_text(conn: sqlite3.Connection) -> tuple[str | None, str]:
    r = conn.execute("SELECT text_sha256 FROM references_catalog WHERE bib_key='@self'").fetchone()
    if not r or not r["text_sha256"]:
        return None, ""
    pages = conn.execute(
        "SELECT text FROM source_pages WHERE text_sha256=? ORDER BY page_index",
        (r["text_sha256"],),
    ).fetchall()
    return r["text_sha256"], "\n\n".join(p["text"] for p in pages)


def _locate(full: str, q: dict) -> tuple[int, int] | None:
    text = q.get("text") or ""
    if not text:
        return None
    a, b = q.get("char_start"), q.get("char_end")
    if isinstance(a, int) and isinstance(b, int) and full[a:b] == text:
        return a, b
    at = full.find(text)
    if at >= 0:
        return at, at + len(text)
    squeezed = " ".join(text.split())
    at = full.find(squeezed)
    return (at, at + len(squeezed)) if at >= 0 else None


def evidence_links(
    conn: sqlite3.Connection,
    sents: list[Sent],
    setting: str = "auto",
    extra_trusted: list[str] | None = None,
) -> list[Link]:
    sha, full = _self_text(conn)
    if not sha:
        return []
    spans = [
        (r["claim_key"], r["char_start"], r["char_end"])
        for r in conn.execute(
            "SELECT claim_key, char_start, char_end FROM self_spans WHERE text_sha256=?"
            " ORDER BY char_start",
            (sha,),
        )
    ]
    by_key = {s.key: s for s in sents}
    # context-free results only (current_results); phase 25 adds context results elsewhere
    rows = conn.execute(
        "SELECT cl.claim_key, res.verdict, res.evidence_json, res.model, res.origin"
        " FROM citations c JOIN claims cl ON cl.claim_pk = c.claim_pk"
        " JOIN current_results res ON res.unit_key = c.unit_key"
        " WHERE c.bib_key = '@self' ORDER BY cl.claim_pk"
    ).fetchall()
    out: list[Link] = []
    for r in rows:
        dep = by_key.get(r["claim_key"])
        if dep is None or r["origin"] != "llm" or not_a_claim(dep):
            continue
        verdict = r["verdict"]
        if verdict not in SUPPORTING | COUNTER:
            continue
        active = trusted(r["model"], setting, extra_trusted)
        seen: set[str] = set()
        for q in json.loads(r["evidence_json"] or "[]"):
            loc = _locate(full, q)
            if loc is None:
                continue
            qs, qe = loc
            for key, a, b in spans:
                if b <= qs or a >= qe or key == dep.key or key in seen:
                    continue
                overlap = min(b, qe) - max(a, qs)
                if overlap < min(20, (qe - qs) / 2, (b - a) / 2):
                    continue
                prem = by_key.get(key)
                if prem is None or prem.text == dep.text or not_a_claim(prem):
                    continue
                seen.add(key)
                detail = {"quote": (q.get("text") or "")[:300], "verdict": verdict,
                          "model": r["model"]}  # fmt: skip
                if verdict in COUNTER:
                    kind = "basis"
                else:
                    shared = shared_numbers(dep, prem)
                    near = score(dep.text, prem.text) >= NEAR_EQUAL
                    kind = "restates" if shared or near else "derives"
                    if shared:
                        detail["numbers"] = shared
                status = "active" if active else "suggested"
                if rank(dep) > rank(prem):  # the body resting on the summary: only suggested
                    status = "suggested"
                    detail["against_direction"] = True
                out.append(Link(dep.key, key, kind, "evidence", status, detail=detail))
    return out


def _squeeze(text: str) -> str:
    return " ".join(re.sub(r"[^\w%.,]+", " ", (text or "").lower()).split())


def page_links(
    conn: sqlite3.Connection,
    sents: list[Sent],
    setting: str = "auto",
    extra_trusted: list[str] | None = None,
) -> list[Link]:
    """Multi-document projects: a statement checked against the other documents (`@corpus`)
    whose quotes hold a statement of another document rests on it, as for `@self` evidence
    links (SUPPORTED / PARTIALLY_SUPPORTED: derives or restates; CONTRADICTED / NOT_FOUND:
    basis)."""
    by_doc: dict[str, list[Sent]] = {}
    for s in sents:
        if s.doc:
            by_doc.setdefault(s.doc, []).append(s)
    if len(by_doc) < 2:
        return []
    by_key = {s.key: s for s in sents}
    rows = conn.execute(
        "SELECT cl.claim_key, res.verdict, res.evidence_json, res.model, res.origin"
        " FROM citations c JOIN claims cl ON cl.claim_pk = c.claim_pk"
        " JOIN current_results res ON res.unit_key = c.unit_key"
        " WHERE c.bib_key = '@corpus' ORDER BY cl.claim_pk"
    ).fetchall()
    squeezed = {s.key: _squeeze(s.text) for s in sents if s.doc}
    out: list[Link] = []
    for r in rows:
        dep = by_key.get(r["claim_key"])
        if dep is None or r["origin"] != "llm" or not_a_claim(dep):
            continue
        verdict = r["verdict"]
        if verdict not in SUPPORTING | COUNTER:
            continue
        active = trusted(r["model"], setting, extra_trusted)
        seen: set[str] = set()
        for q in json.loads(r["evidence_json"] or "[]"):
            d = q.get("doc") or {}
            if d.get("folder") != "" or d.get("path") not in by_doc or d.get("path") == dep.doc:
                continue
            quote = _squeeze(q.get("text") or "")
            if len(quote) < 15:
                continue
            for prem in by_doc[d["path"]]:
                p = squeezed.get(prem.key, "")
                if prem.key in seen or not p or not_a_claim(prem):
                    continue
                if not (p in quote or (len(quote) >= 25 and quote in p)):
                    continue
                seen.add(prem.key)
                detail = {"quote": (q.get("text") or "")[:300], "verdict": verdict,
                          "model": r["model"], "document": d["path"]}  # fmt: skip
                if verdict in COUNTER:
                    kind = "basis"
                else:
                    shared = shared_numbers(dep, prem)
                    near = score(dep.text, prem.text) >= NEAR_EQUAL
                    kind = "restates" if shared or near else "derives"
                    if shared:
                        detail["numbers"] = shared
                out.append(Link(dep.key, prem.key, kind, "evidence",
                                "active" if active else "suggested", detail=detail))  # fmt: skip
    return out


# ---- 3. cue links ------------------------------------------------------------------------------
MARKER = re.compile(
    r"^\W*(therefore|thus|hence|consequently|accordingly|as a (result|consequence)"
    r"|it follows that|this (shows|suggests|indicates|means|implies|confirms|demonstrates)"
    r"|these (results|findings|numbers|experiments|observations|data|gains|improvements)"
    r"|taken together|overall|in (summary|short|sum)|altogether|which (shows|means)"
    r"|por (lo )?tanto|por (ello|eso|consiguiente)|en consecuencia|as[ií] pues|de ah[ií]"
    r"|de modo que|esto (muestra|indica|sugiere|significa|implica|confirma|demuestra)"
    r"|est[oa]s? (resultados|datos|hallazgos|mejoras|cifras)"
    r"|en (resumen|conjunto|definitiva|s[ií]ntesis)|en general|lo que (muestra|indica))\b",
    re.I,
)
PLURAL = re.compile(
    r"^\W*(these|estos|estas|taken together|overall|in summary|en (resumen|conjunto))", re.I
)
_REF = re.compile(r"\\(?:[cC]?ref|autoref|[vV]ref|nameref)\*?\{([^}]+)\}")
_TEXT_REF = re.compile(
    r"\b(Table|Tab\.|Tabla|Figure|Fig\.|Figura)\s*~?\s*(\d+)\b", re.I
)  # fmt: skip
_POINTER = re.compile(r"^(sec|ch|chap|app|appendix|eq|sect|subsec)[:.]", re.I)


def _blocks(sents: list[Sent]) -> list[list[Sent]]:
    """Tables and figures: runs of consecutive table rows and captions in reading order."""
    out: list[list[Sent]] = []
    cur: list[Sent] = []
    for s in sents:
        if s.is_data:
            if cur and (cur[-1].file != s.file or s.order != cur[-1].order + 1):
                out.append(cur)
                cur = []
            cur.append(s)
        elif cur:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def _is_table(block: list[Sent]) -> bool:
    return any(s.unit_kind == "table_row" for s in block) or any(
        re.match(r"^(table|tabla)\b", s.text, re.I) for s in block
    )


def _label_lines(folder: Path | None, files: set[str]) -> dict[str, tuple[str, int]]:
    """`\\label{x}` -> (file, line), read from the manuscript's LaTeX files."""
    out: dict[str, tuple[str, int]] = {}
    if folder is None:
        return out
    for f in files:
        if not f.endswith(".tex"):
            continue
        try:
            text = (folder / f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in re.finditer(r"\\label\{([^}]+)\}", text):
            out.setdefault(m.group(1), (f, text.count("\n", 0, m.start()) + 1))
    return out


def cue_links(sents: list[Sent], folder: Path | None = None) -> list[Link]:
    out: list[Link] = []
    body = [s for s in sents if not s.is_data]
    # discourse markers: the previous sentence (or the paragraph so far, for "these results")
    for i, s in enumerate(body):
        m = MARKER.search(s.text)
        if not m or i == 0 or not_a_claim(s):
            continue
        prev = [p for p in body[max(0, i - 4) : i]
                if p.file == s.file and p.top == s.top and not not_a_claim(p)]  # fmt: skip
        if not prev:
            continue
        take = [prev[-1]]
        if PLURAL.search(s.text):
            same_para = [p for p in prev if s.para and p.para == s.para]
            take = same_para[-3:] or take
        for p in take:
            out.append(Link(s.key, p.key, "derives", "cue", "suggested",
                            detail={"cue": m.group(0).strip()}))  # fmt: skip
    # references to a table or a figure (sections and equations are pointers, not links)
    blocks = _blocks(sents)
    tables = [b for b in blocks if _is_table(b)]
    figures = [b for b in blocks if not _is_table(b)]
    refs = any(_REF.search(s.latex) for s in body)
    labels = _label_lines(folder, {s.file for s in sents}) if refs else {}
    for s in body:
        if not_a_claim(s):
            continue
        targets: list[tuple[str, list[Sent]]] = []
        for m in _REF.finditer(s.latex):
            for label in m.group(1).split(","):
                label = label.strip()
                if _POINTER.match(label) or label not in labels:
                    continue
                f, line = labels[label]
                near = [b for b in blocks if b[0].file == f
                        and min(abs(x.line - line) for x in b) <= 3]  # fmt: skip
                if near:
                    targets.append((label, near[0]))
        for m in _TEXT_REF.finditer(s.text):
            group = tables if m.group(1).lower().startswith("tab") else figures
            n = int(m.group(2))
            if 1 <= n <= len(group):
                targets.append((m.group(0), group[n - 1]))
        for label, block in targets:
            hits = [p for p in block if shared_numbers(s, p)]
            caption = [p for p in block if p.unit_kind == "caption"]
            for p in hits or caption[:1]:
                if p.key != s.key:
                    out.append(Link(s.key, p.key, "derives", "cue", "suggested",
                                    detail={"cue": label}))  # fmt: skip
    # a repeated number with its unit (a cited statement's numbers belong to its source)
    pool = [s for s in sents if s.origin != "cited" and numbers(s.text) and not not_a_claim(s)]
    by_number: dict[str, set[int]] = {}  # only sentences sharing a number are compared
    for i, s in enumerate(pool):
        for n, _u in numbers(s.text):
            by_number.setdefault(n, set()).add(i)
    for i, a in enumerate(pool):
        near = sorted({j for n, _u in numbers(a.text) for j in by_number.get(n, ()) if j > i})
        for b in (pool[j] for j in near):
            if a.text == b.text or (a.is_data and b.is_data):
                continue
            if a.doc != b.doc and len(_shared_words(a, b)) < 2:
                continue  # across documents a number alone is too weak a cue
            shared = shared_numbers(a, b)
            if not shared:
                continue
            dep, prem = orient(a, b)
            if dep.is_data:
                continue
            out.append(Link(dep.key, prem.key, "restates", "cue", "suggested",
                            detail={"numbers": shared}))  # fmt: skip
    return out


def _shared_words(a: Sent, b: Sent) -> set[str]:
    from texclaim.text_utils import content_tokens

    def words(t: str) -> set[str]:
        return {w for w in content_tokens(t, 3) if not w.isdigit()}

    return words(a.text) & words(b.text)


# ---- merge and store ---------------------------------------------------------------------------
def merge(links: list[Link], sents: list[Sent]) -> list[Link]:
    """One link per ordered pair: the strongest kind (repeats > restates > derives > basis), active
    if any detector made it active; a pair found both ways keeps the direction of `orient`."""
    by_key = {s.key: s for s in sents}
    best: dict[tuple[str, str], Link] = {}
    for ln in links:
        if ln.dependent == ln.premise:
            continue
        cur = best.get(ln.pair)
        if cur is None:
            best[ln.pair] = Link(ln.dependent, ln.premise, ln.kind, ln.method, ln.status,
                                 ln.group, dict(ln.detail))  # fmt: skip
            best[ln.pair].detail["methods"] = [ln.method]
            continue
        methods = cur.detail.get("methods", [cur.method])
        if ln.method not in methods:
            methods.append(ln.method)
        if PRECEDENCE[ln.kind] < PRECEDENCE[cur.kind]:
            cur.kind, cur.method, cur.group = ln.kind, ln.method, ln.group
            cur.detail = {**cur.detail, **ln.detail}
        else:
            cur.detail = {**ln.detail, **cur.detail}
        cur.detail["methods"] = methods
        if ln.status == "active":
            cur.status = "active"
    for d, p in list(best):
        if (d, p) not in best or (p, d) not in best:
            continue
        x, y = best[(d, p)], best[(p, d)]
        if x.status != y.status:  # an active link beats a suggestion the other way
            drop = (p, d) if x.status == "active" else (d, p)
        else:
            a, b = by_key.get(d), by_key.get(p)
            keep_dp = a is None or b is None or orient(a, b)[0].key == d
            drop = (p, d) if keep_dp else (d, p)
        best.pop(drop)
    return sorted(best.values(), key=lambda x: (x.dependent, x.premise))


def detect(
    conn: sqlite3.Connection,
    folder: Path | None = None,
    *,
    evidence_setting: str = "auto",
    extra_trusted: list[str] | None = None,
    extra: list[Link] | None = None,
) -> list[Link]:
    sents = sentences(conn)
    links = duplicate_links(sents)
    links += evidence_links(conn, sents, evidence_setting, extra_trusted)
    links += page_links(conn, sents, evidence_setting, extra_trusted)
    links += cue_links(sents, folder)
    links += extra or []
    return merge(links, sents)


def store(conn: sqlite3.Connection, links: list[Link]) -> None:
    from texclaim.db.state_store import transaction

    with transaction(conn):
        conn.execute("DELETE FROM claim_links")
        conn.executemany(
            "INSERT OR REPLACE INTO claim_links VALUES (?,?,?,?,?,?,?)",
            [(ln.dependent, ln.premise, ln.kind, ln.method, ln.status, ln.group,
              json.dumps(ln.detail, ensure_ascii=False)) for ln in links],
        )  # fmt: skip


def load(conn: sqlite3.Connection) -> list[Link]:
    try:
        rows = conn.execute("SELECT * FROM claim_links ORDER BY dependent, premise").fetchall()
    except sqlite3.OperationalError:
        return []
    return [
        Link(r["dependent"], r["premise"], r["kind"], r["method"], r["status"], r["grp"],
             json.loads(r["detail"] or "{}"))
        for r in rows
    ]  # fmt: skip
