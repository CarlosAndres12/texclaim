"""Multi-document projects in reports (PLAN_V4 phase 30): contradictions across documents, the
other location of a check that another document contradicts, and the per-document summary.

**Contradictions across documents** are found in code, without a model, when the report is
built: two statements in different documents about the same thing (at least two shared content
words, and half the words of the shorter one) that state different values with the same unit
("1.2 million customers" and "1.5 million customers"; "21%" and "18%") and no common value for
that unit. Statements that name different years are about different periods and are left alone.
Words that name a document of the project ("our annual report") and verbs of change or
reporting ("fell", "shows") do not count as shared words. Each statement is paired at most
once with each other document (its closest statement there).
They are findings of kind `contradiction` with both locations; they never change a verdict.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3

from texclaim.deps.detect import numbers
from texclaim.text_utils import content_tokens
from texclaim.verdicts.keys import key_text

CODE = "CROSS_DOC_CONTRADICTION"
MIN_SHARED = 2
SHARE = 0.5
_YEAR = re.compile(r"\b(19|20)\d\d\b")
DATA_KINDS = ("table_row", "caption")


# stems of verbs of change and reporting: two statements sharing only these are not about the
# same thing ("leakage fell to 18%", "costs fell 40%")
GENERIC = {"fell", "rose", "grew", "reach", "incre", "decre", "decli", "dropp", "climb", "show",
           "shown", "state", "says", "said", "accor", "repor", "becau", "cayó", "subió", "aumen",
           "dismi", "según", "muest"}  # fmt: skip


def _stem(w: str) -> str:
    w = w.lower()
    if len(w) > 4 and w.endswith("s"):
        w = w[:-1]
    return w[:5]


class _Stmt:
    def __init__(self, r, skip: set[str]) -> None:
        self.key = r["claim_key"]
        self.doc = r["document"]
        self.file = r["file_path"]
        self.line = r["line_start"]
        self.latex = r["raw_latex"] or ""
        self.text = key_text(r["text_norm"])
        self.order = r["claim_pk"]
        no_numbers = re.sub(r"\d+(?:[.,]\d+)*", " ", self.text)
        self.stems = {_stem(w) for w in content_tokens(no_numbers, 3)} - skip
        self.values: dict[str, set[str]] = {}
        for n, u in numbers(self.text):
            if u:
                self.values.setdefault(u, set()).add(n)
        self.years = {m.group(0) for m in _YEAR.finditer(self.text)}


def _conflict(a: _Stmt, b: _Stmt) -> tuple[str, list[str], list[str]] | None:
    for u in sorted(set(a.values) & set(b.values)):
        va, vb = a.values[u], b.values[u]
        if va and vb and not (va & vb):
            return u, sorted(va), sorted(vb)
    return None


def _shown(values: list[str], unit: str) -> str:
    words = {"M": " million", "k": " thousand", "B": " billion", "EUR": " €", "USD": " $",
             "pt": " points", "x": "x", "%": "%"}  # fmt: skip
    suffix = words.get(unit, f" {unit}")
    return ", ".join(v + suffix for v in values)


def contradictions(conn: sqlite3.Connection) -> list[dict]:
    """Findings of kind `contradiction` for a multi-document project ([] otherwise)."""
    try:
        rows = conn.execute(
            "SELECT claim_pk, claim_key, document, file_path, line_start, raw_latex, text_norm,"
            " unit_kind FROM claims WHERE document != '' ORDER BY claim_pk"
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    skip = set(GENERIC)
    for d in {r["document"] for r in rows}:  # words naming a document of the project
        stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", d.rsplit("/", 1)[-1])
        skip |= {_stem(w) for w in re.findall(r"[^\W\d_]+", stem) if len(w) >= 3}
    stmts = [_Stmt(r, skip) for r in rows
             if r["claim_key"] and r["unit_kind"] not in DATA_KINDS]  # fmt: skip
    stmts = [s for s in stmts if s.values]
    if len({s.doc for s in stmts}) < 2:
        return []
    by_unit: dict[str, list[int]] = {}
    for i, s in enumerate(stmts):
        for u in s.values:
            by_unit.setdefault(u, []).append(i)
    cands: list[tuple[float, int, int, tuple]] = []
    seen: set[tuple[int, int]] = set()
    for idx in by_unit.values():
        for x, i in enumerate(idx):
            for j in idx[x + 1 :]:
                a, b = stmts[i], stmts[j]
                if a.doc == b.doc or (i, j) in seen or a.text == b.text:
                    continue
                seen.add((i, j))
                if a.years and b.years and not (a.years & b.years):
                    continue  # different periods
                shared = a.stems & b.stems
                small = min(len(a.stems), len(b.stems)) or 1
                if len(shared) < MIN_SHARED or len(shared) < SHARE * small:
                    continue
                c = _conflict(a, b)
                if c is not None:
                    cands.append((len(shared) / small, i, j, c))
    cands.sort(key=lambda t: (-t[0], stmts[t[1]].order, stmts[t[2]].order))
    used: set[tuple[str, str]] = set()  # (statement, other document)
    out = []
    for score, i, j, (unit, va, vb) in cands:
        a, b = stmts[i], stmts[j]
        if (a.key, b.doc) in used or (b.key, a.doc) in used:
            continue
        used.add((a.key, b.doc))
        used.add((b.key, a.doc))
        fid = "D-" + hashlib.sha256(f"{a.key}|{b.key}".encode()).hexdigest()[:8]
        detail = (f"{a.file}:{a.line} says {_shown(va, unit)}; "
                  f"{b.file}:{b.line} says {_shown(vb, unit)}")  # fmt: skip
        out.append({
            "kind": "contradiction", "id": fid, "code": CODE, "origin": "text",
            "file": a.file, "line": a.line, "document": a.doc, "claim_key": a.key,
            "claim_latex": a.latex, "claim_text": a.text,
            "other": {"document": b.doc, "file": b.file, "line": b.line, "claim_key": b.key,
                      "claim_latex": b.latex, "claim_text": b.text},
            "values": {"unit": unit, "here": va, "there": vb}, "score": round(score, 2),
            "detail": detail, "suppressed": False,
        })  # fmt: skip
    out.sort(key=lambda f: (f["document"], f["line"] or 0))
    return out


def _squeeze(text: str) -> str:
    return " ".join(re.sub(r"[^\w%.,]+", " ", (text or "").lower()).split())


def other_locations(units: list[dict], claims: list[dict]) -> None:
    """A check against the other documents (`@corpus`) whose quote holds a statement of another
    document gets `other_location` (that statement's document, file, line and key): the second
    location of a contradiction or a restatement the model found."""
    by_doc: dict[str, list[tuple[str, dict]]] = {}
    for c in claims:
        if c.get("document"):
            by_doc.setdefault(c["document"], []).append((_squeeze(c["text"]), c))
    if len(by_doc) < 2:
        return
    for u in units:
        if u["bib_key"] != "@corpus":
            continue
        for q in u.get("quotes") or []:
            d = q.get("doc") or {}
            if d.get("folder") != "" or d.get("path") not in by_doc:
                continue
            quote = _squeeze(q.get("text") or "")
            hit = next((c for t, c in by_doc[d["path"]] if t and len(quote) >= 15
                        and (t in quote or (len(quote) >= 25 and quote in t))), None)  # fmt: skip
            loc = {"document": d["path"], "file": hit["file"] if hit else d["path"],
                   "line": hit["line"] if hit else None,
                   "claim_key": hit["key"] if hit else None}  # fmt: skip
            q["document"] = d["path"]
            u.setdefault("other_location", loc)


def documents_section(
    docs: list[str], units: list[dict], claims: list[dict], findings: list[dict]
) -> list[dict]:
    """One row per document: statements, checks, findings by verdict, contradictions and links
    to other documents (the project summary of a multi-document report)."""
    out = []
    for d in docs:
        mine = [c for c in claims if c.get("document") == d]
        checks = [u for u in units if u.get("document") == d]
        open_f = [f for f in findings if f.get("document") == d and not f.get("suppressed")
                  and f.get("kind") != "contradiction"]  # fmt: skip
        verdicts: dict[str, int] = {}
        for f in open_f:
            if f.get("kind") == "unit":
                v = f.get("effective_verdict") or f.get("verdict")
                verdicts[v] = verdicts.get(v, 0) + 1
        contra = [f for f in findings if f.get("kind") == "contradiction"
                  and d in (f.get("document"), (f.get("other") or {}).get("document"))]  # fmt: skip
        out.append({
            "document": d, "statements": len(mine),
            "checked": sum(1 for c in mine if c.get("origin") != "uncited"),
            "checks": len(checks), "findings": len(open_f), "finding_verdicts": verdicts,
            "contradictions": len(contra),
        })  # fmt: skip
    return out


def link_documents(links: list[dict], doc_of: dict[str, str]) -> int:
    """Mark links between two documents (`cross_document`, both documents); returns how many."""
    n = 0
    for x in links:
        a, b = doc_of.get(x["dependent"], ""), doc_of.get(x["premise"], "")
        if a and b:
            x["dependent_document"], x["premise_document"] = a, b
            x["cross_document"] = a != b
            n += a != b
    return n
