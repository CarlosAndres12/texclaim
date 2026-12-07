"""Selective `@self` keys (PLAN_V4 §15.1).

Before phase 25 an internal check's unit key held the hash of the whole manuscript, so a typo
anywhere re-checked every internal claim. Now an internal check is given, and keyed by:

- every section except the summary sections (abstract, introduction, related work, background,
  conclusions, future work, acknowledgements), in full;
- from the summary sections, only the paragraphs that share the most words with the claim (at
  most `SUMMARY_PARAGRAPHS`; a restatement there is never support, but a cited fact in the
  introduction can be);
- the claim's own section and the sections of its direct premises (links a person added or
  confirmed, and repeated sentences, which the texts alone decide), in full;
- the texts of those direct premises.

So a typo fixed in the introduction re-checks only the claims of the introduction and those
whose chosen paragraphs include it. Links found from the checks' own quotes (evidence links) are
not part of the key: they are an output of the check, and keying on them would re-check every
claim once more after each run. The paragraph choice uses only the claim and the paragraph (shared
content words), so editing one paragraph cannot move another claim's choice. When the chosen text
does not fit in `full_text_max_tokens`, passages are retrieved from the chosen sections instead and
their hashes are the key.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from texclaim.text_utils import content_tokens
from texclaim.verifier.evidence import estimate_tokens

SUMMARY_PARAGRAPHS = 3
MIN_SHARED = 2  # content words a summary paragraph must share with the claim
SUMMARY_TITLE = re.compile(
    r"^\W*(?:[\dIVX]+(?:\.\d+)*\.?\s+)?(abstract|resumen|summary|executive summary"
    r"|introduction|introducci[oó]n|related work|trabajos? relacionados?|background"
    r"|antecedentes|estado del arte|conclusions?|conclusiones|conclusi[oó]n|future work"
    r"|trabajo futuro|acknowledge?ments?|agradecimientos)\b",
    re.I,
)


@dataclass
class SelfLayout:
    sha: str
    titles: dict[int, str]  # page index -> section title
    hashes: dict[int, str]  # page index -> sha256 of the page text
    tokens: dict[int, int]
    summary: set[int] = field(default_factory=set)
    # summary pages: (page, paragraph number) -> (sha256, content words, tokens)
    paras: dict[tuple[int, int], tuple[str, set[str], int]] = field(default_factory=dict)

    def page_of(self, title: str) -> int | None:
        for i, t in self.titles.items():
            if t == title[:40] or t == title:
                return i
        return None


def paragraphs(page_text: str) -> list[str]:
    """A `@self` page is "title\\n\\npara\\n\\npara...": paragraph j (1-based) is item j."""
    return page_text.split("\n\n")


def layout(conn: sqlite3.Connection, sha: str) -> SelfLayout | None:
    from texclaim.internal import DOC_SEP, self_title

    rows = conn.execute(
        "SELECT page_index, page_label, text FROM source_pages WHERE text_sha256=?"
        " ORDER BY page_index",
        (sha,),
    ).fetchall()
    if not rows:
        return None
    out = SelfLayout(sha, {}, {}, {})
    roles = conn.execute(
        "SELECT DISTINCT section_path, role, document FROM claims"
        " WHERE role IN ('abstract','conclusion')"
    ).fetchall()
    summary_titles = set()
    for r in roles:
        t = self_title(r["section_path"] or "", r["role"], r["document"] or "")
        summary_titles.add(t if r["document"] else t[:40])
    for r in rows:
        i, text = r["page_index"], r["text"]
        head = text.split("\n", 1)[0].strip().split(DOC_SEP, 1)[-1]
        title = (r["page_label"] or head).strip()
        out.titles[i] = title
        out.hashes[i] = hashlib.sha256(text.encode()).hexdigest()
        out.tokens[i] = estimate_tokens(text)
        if SUMMARY_TITLE.match(head) or title in summary_titles:
            out.summary.add(i)
            for j, para in enumerate(paragraphs(text)[1:], start=1):
                digest = hashlib.sha256(para.encode()).hexdigest()
                out.paras[(i, j)] = (digest, set(content_tokens(para, 3)), estimate_tokens(para))
    return out


def key_premises(conn: sqlite3.Connection, paper: Path | None) -> dict[str, list[str]]:
    """Direct premises that are known before any check runs: links a person added or confirmed,
    and repeated sentences (free, from the texts)."""
    from texclaim.deps import detect as dd

    out: dict[str, list[str]] = {}
    sents = dd.sentences(conn)
    present = {s.key for s in sents}
    for ln in dd.duplicate_links(sents):
        out.setdefault(ln.dependent, []).append(ln.premise)
    if paper is not None:
        from texclaim.verdicts import store

        for rec in store.load_links(paper).values():
            if rec.get("status") != "active":
                continue
            d, p = rec["dependent"], rec["premise"]
            if d in present and p in present and p not in out.get(d, []):
                out.setdefault(d, []).append(p)
    return out


@dataclass
class SelfChoice:
    pages: list[int]  # sections given in full
    paras: list[list[int]]  # [page, paragraph] from summary sections
    chunks: list[str] | None  # passages, when the chosen text is too long
    strategy: str
    source: str  # what the unit key holds instead of the manuscript hash


def choose(
    conn: sqlite3.Connection,
    lay: SelfLayout,
    *,
    claim_text: str,
    own_title: str,
    premise_titles: list[str],
    premise_texts: list[str],
    full_max: int,
    strategy_setting: str,
    query: str,
    passage_budget: int,
) -> SelfChoice:
    from texclaim.internal import page_document

    doc = page_document(own_title)  # a multi-document project: only the statement's document
    mine = {i for i, t in lay.titles.items() if page_document(t) == doc}
    wanted = {i for i in mine if i not in lay.summary}
    for t in [own_title, *premise_titles]:
        i = lay.page_of(t)
        if i is not None:
            wanted.add(i)
    if not wanted:
        wanted = set(mine or lay.titles)
    pages = sorted(wanted)
    words = set(content_tokens(claim_text, 3))
    scored = sorted(
        ((len(words & w), pos) for pos, (_h, w, _t) in lay.paras.items()
         if pos[0] not in wanted and pos[0] in mine and len(words & w) >= MIN_SHARED),
        key=lambda x: (-x[0], x[1]),
    )  # fmt: skip
    paras = sorted(pos for _n, pos in scored[:SUMMARY_PARAGRAPHS])
    prem = sorted(hashlib.sha256(t.encode()).hexdigest() for t in premise_texts)
    total = sum(lay.tokens[i] for i in pages) + sum(lay.paras[p][2] for p in paras)
    full = strategy_setting == "full" or (strategy_setting != "passages" and total <= full_max)
    para_h = [lay.paras[p][0] for p in paras]
    if full:
        payload = {"pages": [lay.hashes[i] for i in pages], "paras": para_h, "premises": prem}
        return SelfChoice(pages, [list(p) for p in paras], None, "full", "self:" + _h(payload))
    chunks = _passages(conn, lay.sha, pages, query, passage_budget)
    texts = {r["chunk_id"]: r["text"] for r in conn.execute(
        "SELECT chunk_id, text FROM chunks WHERE text_sha256=?", (lay.sha,))}  # fmt: skip
    payload = {"chunks": [hashlib.sha256(texts[c].encode()).hexdigest() for c in chunks],
               "premises": prem}  # fmt: skip
    return SelfChoice(pages, [], chunks, "passages", "self:" + _h(payload))


def _h(payload: dict) -> str:
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


def _passages(conn, sha: str, pages: list[int], query: str, budget: int) -> list[str]:
    from texclaim.db.source_store import search_chunks

    rows = conn.execute(
        "SELECT chunk_id, page_start, char_start, text FROM chunks WHERE text_sha256=?"
        " AND is_bibliography=0 ORDER BY char_start",
        (sha,),
    ).fetchall()
    allowed = {r["chunk_id"]: r for r in rows if r["page_start"] in pages}
    order = [h.chunk_id for h in search_chunks(conn, sha, query, limit=60)]
    chosen, used = [], 0
    for cid in dict.fromkeys(order):
        if cid not in allowed:
            continue
        cost = estimate_tokens(allowed[cid]["text"])
        if used + cost > budget and chosen:
            continue
        chosen.append(cid)
        used += cost
    chosen.sort(key=lambda c: allowed[c]["char_start"])
    return chosen
