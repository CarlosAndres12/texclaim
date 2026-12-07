"""Which passages of the folder a statement is checked against (`@corpus` units, PLAN_V4 §6.5).

FTS5 (BM25) over every attached folder with the statement's words, its numbers (also written
other ways: "1,200" = "1200", "3.2" = "3 2"), the source it names ("according to the 2023
audit") and, when the folder is in another language, translated search terms. Documents a person
excluded and documents superseded by a successor in the folder are left out. Documents are ranked
by their best passage, with a bonus for a document the statement names by title, file name or
date; the top documents (6) give their best passages (3), taken round by round (every
document's best passage first) until the token budget is spent. Ties are broken by chunk id, so the
choice is the same on every run, and the unit key holds only the chosen chunk ids, their text
hashes and the precedence facts shown with them.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from texclaim.corpus import meta as dm
from texclaim.corpus.service import Library, ref_of
from texclaim.text_utils import STOPWORDS, content_tokens
from texclaim.verifier.evidence import Block, Evidence, estimate_tokens

MAX_TERMS = 60
_NUMBER = re.compile(r"(?<![\w.,])\d{1,3}(?:[.,  ]\d{3})+(?:[.,]\d+)?(?![\w])|\d+(?:[.,]\d+)?")


@dataclass
class Pick:
    chunk_id: str
    text_hash: str
    ref: str
    score: float
    doc_rank: int = 0


@dataclass
class Selection:
    picks: list[Pick] = field(default_factory=list)
    query: str = ""

    def key_source(self, lib: Library) -> str:
        """The unit key's source: chunk ids and text hashes in prompt order, and the precedence
        facts shown with each document (not its path: moving a file re-checks nothing)."""
        items = []
        for p in self.picks:
            m = lib.metas.get(p.ref)
            facts = dm.describe(m) if m else []
            items.append([p.chunk_id, p.text_hash, facts])
        blob = json.dumps(items, separators=(",", ":"), ensure_ascii=False)
        return "corpus:" + hashlib.sha256(blob.encode()).hexdigest()


def number_variants(text: str) -> list[str]:
    """FTS phrases and tokens for the numbers of a statement: '1,200' -> '1200' and "1 200";
    '3.2' -> "3 2"; '14%' -> '14'."""
    out: list[str] = []
    for m in _NUMBER.finditer(text):
        s = m.group(0)
        parts = re.split(r"[.,  ]", s)
        if len(parts) == 1:
            out.append(s)
            continue
        out.append('"' + " ".join(parts) + '"')
        if all(len(p) == 3 for p in parts[1:]) or (len(parts) > 2):
            out.append("".join(parts))
    return list(dict.fromkeys(out))


def fts_match(text: str, extra: str = "") -> str | None:
    """A safe FTS5 MATCH expression: every term quoted, OR-ed."""
    terms: list[str] = []
    for t in content_tokens(text + " " + extra):
        if t.isdigit() and len(t) < 2:
            continue
        terms.append('"' + t.replace('"', "") + '"')
    for v in number_variants(text):
        terms.append(v if v.startswith('"') else f'"{v}"')
    terms = list(dict.fromkeys(terms))[:MAX_TERMS]
    return " OR ".join(terms) if terms else None


def _name_words(ref: str, title: str) -> set[str]:
    name = ref.rsplit("!", 1)[-1].rsplit("/", 1)[-1]
    name = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", name)
    words = re.split(r"[^a-záéíóúñ0-9]+", (name + " " + (title or "")[:120]).lower())
    return {w for w in words if len(w) >= 4 and w not in STOPWORDS and not w.isdigit()}


def names_document(statement: str, ref: str, title: str, m: dm.DocMeta | None) -> float:
    """How strongly the statement points at this document: its file name or title words, and
    its year or date (0 to 1)."""
    low = statement.lower()
    toks = set(re.findall(r"[a-záéíóúñ0-9]+", low))
    words = _name_words(ref, title)
    hit = len(words & toks) / max(3, len(words)) if words else 0.0
    if ref.rsplit("/", 1)[-1].lower() in low:
        hit = 1.0
    if m and m.date:
        year = m.date[:4]
        if year in toks:
            hit += 0.3
    return min(1.0, hit)


def select(
    lib: Library,
    statement: str,
    *,
    extra: str = "",
    documents: int = 6,
    passages: int = 3,
    budget_tokens: int = 6000,
    limit: int = 400,
    exclude: set[str] | None = None,
) -> Selection:
    """`exclude`: documents never to take passages from (in a multi-document project, the
    statement's own document: its own check covers it). Passages of the project's other
    documents count only when they share a number with the statement or most of its words, so a
    statement no other document talks about costs no model call."""
    q = fts_match(statement, extra)
    sel = Selection(query=q or "")
    if not q:
        return sel
    exclude = exclude or set()
    hits: list[tuple[float, str, str, object]] = []  # (score, chunk id, ref, row)
    words = set(content_tokens(statement))
    nums = _plain_numbers(statement)
    for f in lib.folders:
        rows = f.corpus.conn.execute(
            "SELECT f.chunk_id, f.doc_id, bm25(chunk_fts) AS s, c.text_hash, c.text, d.path,"
            " d.title FROM chunk_fts f JOIN chunks c ON c.chunk_id = f.chunk_id"
            " JOIN documents d ON d.doc_id = c.doc_id"
            " WHERE chunk_fts MATCH ? ORDER BY s, f.chunk_id LIMIT ?",
            (q, limit),
        ).fetchall()
        for r in rows:
            ref = ref_of(f.path, r["path"])
            if not lib.used(ref) or ref in exclude:
                continue
            if f.pages and not related(words, nums, r["text"]):
                continue
            hits.append((-r["s"], r["chunk_id"], ref, r))
    if not hits:
        return sel
    best: dict[str, float] = {}
    for s, _cid, ref, _r in hits:
        best[ref] = max(best.get(ref, float("-inf")), s)
    top = max(best.values()) or 1.0
    named_in = statement + " " + extra
    score: dict[str, float] = {}
    first: dict[str, str] = {}
    for ref, s in best.items():
        f_row = lib.rows.get(ref)
        title = f_row[1]["title"] if f_row else ""
        bonus = names_document(named_in, ref, title, lib.metas.get(ref))
        m = lib.metas.get(ref)
        score[ref] = s / top + 0.35 * bonus + (0.05 if m and m.authoritative else 0.0)
    for _s, cid, ref, _r in sorted(hits, key=lambda h: (-h[0], h[1])):
        first.setdefault(ref, cid)
    ranked = sorted(score, key=lambda r: (-round(score[r], 9), first[r]))[:documents]
    rank = {r: i for i, r in enumerate(ranked)}
    per_doc: dict[str, list[tuple[float, str, object]]] = {r: [] for r in ranked}
    for s, cid, ref, r in hits:
        if ref in per_doc:
            per_doc[ref].append((s, cid, r))
    for ref in per_doc:
        per_doc[ref] = sorted(per_doc[ref], key=lambda x: (-round(x[0], 9), x[1]))[:passages]
    used = 0
    chosen: list[Pick] = []
    for k in range(passages):  # round by round: each document's best passage first
        for ref in ranked:
            lst = per_doc[ref]
            if k >= len(lst):
                continue
            s, cid, r = lst[k]
            cost = estimate_tokens(r["text"])
            if used + cost > budget_tokens and chosen:
                continue
            chosen.append(Pick(cid, r["text_hash"], ref, s, rank[ref]))
            used += cost
    chosen.sort(key=lambda p: (p.doc_rank, _start(lib, p)))
    sel.picks = chosen
    return sel


PAGE_SHARE = 0.5  # share of a statement's content words a passage of another document holds


def _plain_numbers(text: str) -> set[tuple[str, str]]:
    """(number, unit) pairs, years left out: a year alone does not make two statements about
    the same fact."""
    from texclaim.deps.detect import numbers

    out = set()
    for n, u in numbers(text or ""):
        if not u and re.fullmatch(r"(19|20)\d\d", n):
            continue
        if u or len(n.replace(".", "")) >= 2:
            out.add((n, u))
    return out


def related(words: set[str], nums: set[tuple[str, str]], passage: str) -> bool:
    """Whether a passage of another document of the project talks about the statement: a
    shared number (not a year) and two shared words, or half of its content words."""
    have = set(content_tokens(passage))
    shared = len(words & have)
    if nums and nums & _plain_numbers(passage) and shared >= 2:
        return True
    return bool(words) and shared >= max(3, PAGE_SHARE * len(words))


def _start(lib: Library, p: Pick) -> int:
    f, row = lib.find_chunk(p.chunk_id)
    return row["char_start"] if row is not None else 0


# ---- evidence ---------------------------------------------------------------------------------
_STAMP = re.compile(r"\[(\d{2}:\d{2}:\d{2})\]")
_CELL = re.compile(r"([^\s|!]+![A-Z]{1,3}\d+):")


def build_evidence(lib: Library, chunk_ids: list[str]) -> Evidence:
    """A multi-document Evidence: one block per passage, tagged with its document (`D2.1` is the
    second document's first passage), and each block carries the document's provenance so quotes
    record folder, path, file SHA-256, date, page, sheet cell or timestamp, offsets and index
    time."""
    blocks: list[Block] = []
    doc_no: dict[str, int] = {}
    per_doc: dict[str, int] = {}
    starts_cache: dict[tuple[str, int], tuple[list[int], dict[int, str | None]]] = {}
    for cid in chunk_ids:
        f, row = lib.find_chunk(cid)
        if row is None:
            continue
        ref = ref_of(f.path, row["path"])
        n = doc_no.setdefault(ref, len(doc_no) + 1)
        per_doc[ref] = per_doc.get(ref, 0) + 1
        bid = f"D{n}.{per_doc[ref]}"
        key = (f.id, row["doc_id"])
        if key not in starts_cache:
            pages = f.corpus.pages(row["doc_id"])
            starts, pos = [], 0
            for p in pages:
                starts.append(pos)
                pos += len(p["text"]) + 2
            starts_cache[key] = (starts, {p["page_index"]: p["label"] for p in pages},
                                 [p["page_index"] for p in pages])  # fmt: skip
        starts, labels, idx = starts_cache[key]
        m = lib.metas.get(ref)
        facts = dm.describe(m) if m else []
        pg = row["page_start"]
        lab = labels.get(pg)
        where = f"p.{lab}" if lab and not str(lab).startswith("slide") else (lab or f"p.{pg}")
        tag = " · ".join([bid, row["path"], *facts, where])
        meta = json.loads(row["meta_json"] or "{}")
        doc = {
            "folder": f.path, "path": row["path"], "ref": ref, "file_sha256": row["file_sha256"],
            "date": (m.date if m else "") or None, "title": row["title"] or None,
            "indexed_at": row["indexed_at"], "transcript": bool(meta.get("transcript")),
            "table": bool(meta.get("table")),
        }  # fmt: skip
        b = Block(bid, f"[[{tag}]]", row["text"], pg, cid,
                  [(0, len(row["text"]), row["char_start"])])  # fmt: skip
        b.doc = doc
        b.doc_pages = (starts, labels, idx)
        blocks.append(b)
    return Evidence("passages", "corpus", blocks)


def locate_in_doc(block: Block, f0: int, f1: int) -> dict:
    """Page (the document's own page number or label), sheet cell or timestamp of a quote."""
    import bisect

    starts, labels, idx = block.doc_pages
    pos = max(0, bisect.bisect_right(starts, f0) - 1)
    page = idx[pos] if idx else block.page
    out = {"page": page, "page_label": labels.get(page)}
    off = f0 - block.segments[0][2]
    doc = block.doc or {}
    if doc.get("transcript"):
        stamps = [m.group(1) for m in _STAMP.finditer(block.text) if m.start() <= max(0, off)]
        if stamps:
            out["timestamp"] = stamps[-1]
        elif labels.get(page):
            out["timestamp"] = labels.get(page)
    if doc.get("table"):
        cells = _CELL.findall(block.text[: max(0, off) + 40])
        if cells:
            out["cell"] = cells[-1]
    return out
