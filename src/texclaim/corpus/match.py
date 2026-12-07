"""Cited works, links and source footnotes that are documents of an attached folder (PLAN_V4
§6.5, `_p_corpus`).

A cited key without full text from elsewhere is matched to a folder document by, in order of
strength: the person's choice (`texclaim corpus match`), DOI on the first page, the link's address
or file name, the file name equal to the key or named in a footnote, the title, and the
organisation, period and indicator words a footnote gives ("Source: Internal Audit 2023"). When
two documents match equally well the key is left unmatched and listed as a tie, to be settled once
with `texclaim corpus match KEY DOCUMENT` (remembered in `.texclaim/verdicts.json`).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlparse

from rapidfuzz import fuzz

from texclaim import paths
from texclaim.corpus.retrieve import names_document
from texclaim.corpus.service import Library
from texclaim.sources.extractor import ExtractedDoc, Page

THRESHOLD = 70
MARGIN = 5
_FILE = re.compile(r"[\w.\-()]+\.(?:pdf|docx?|odt|rtf|epub|html?|md|txt|csv|tsv|xlsx|pptx|eml|"
                   r"mbox|msg|json|ya?ml|toml|vtt|srt|zip)\b", re.I)  # fmt: skip
STATE_FILE = "corpus.json"


@dataclass
class MatchResult:
    matched: dict[str, str] = field(default_factory=dict)  # key -> document reference
    ties: list[dict] = field(default_factory=list)  # {"key", "candidates": [refs], "why"}


def _norm(s: str) -> str:
    return " ".join(re.findall(r"\w+", (s or "").lower()))


def candidates(lib: Library, key: str, entry=None, link=None) -> list[tuple[float, str, str]]:
    """(score, reference, why) of every document that could be this cited key."""
    out: dict[str, tuple[float, str]] = {}

    def add(ref: str, score: float, why: str) -> None:
        if score > out.get(ref, (0.0, ""))[0]:
            out[ref] = (score, why)

    title = getattr(entry, "title", None) or ""
    doi = (getattr(entry, "doi", None) or (link.doi if link is not None else None) or "").lower()
    files = {Path(x).name.lower() for x in (getattr(entry, "local_files", None) or [])}
    url = link.url if link is not None else None
    text = link.text if link is not None else ""
    if url:
        files.add(unquote(Path(urlparse(url).path).name).lower())
    if link is not None and link.path:
        files.add(Path(link.path).name.lower())
    files |= {m.group(0).lower() for m in _FILE.finditer(text or "")}
    files.discard("")
    for ref, (_f, row) in lib.rows.items():
        name = ref.rsplit("!", 1)[-1].rsplit("/", 1)[-1].lower()
        stem = name.rsplit(".", 1)[0]
        meta = json.loads(row["meta_json"] or "{}")
        if name in files:
            add(ref, 90, "file name")
        if stem == key.lower():
            add(ref, 88, "file name equals the key")
        if url and meta.get("url") and meta["url"].rstrip("/") == url.rstrip("/"):
            add(ref, 95, "address")
        head = ""
        if doi or title:
            first = _f.corpus.conn.execute(
                "SELECT text FROM pages WHERE doc_id=? ORDER BY page_index LIMIT 2",
                (row["doc_id"],),
            ).fetchall()
            head = " ".join(x[0] for x in first)[:6000]
        if doi and doi in head.lower():
            add(ref, 95, "DOI")
        if title and len(_norm(title).split()) >= 3:
            cand = _norm((row["title"] or "") + " " + head[:400])
            r = fuzz.partial_ratio(_norm(title), cand)
            if r >= 90:
                add(ref, r - 5, "title")
        if text and link is not None and link.kind == "footnote":
            s = names_document(text, ref, row["title"] or "", lib.metas.get(ref))
            if s >= 0.6:
                add(ref, 60 + 30 * s, "organisation, period and indicator")
    return sorted(((s, r, w) for r, (s, w) in out.items()), key=lambda x: (-x[0], x[1]))


def match_sources(
    lib: Library,
    paper: Path,
    results: dict,
    bibdb,
    links: list,
    conn,
) -> MatchResult:
    """Read unmatched cited keys from the folder (non-PDF route); returns what matched and the
    ties to settle."""
    from texclaim.db.source_store import store_doc
    from texclaim.sources.locator import SourceResult
    from texclaim.verdicts.store import load_section

    chosen = {k: v.get("ref") for k, v in load_section(paper, "matches").items()}
    by_key = {x.key: x for x in links if getattr(x, "key", "")}
    res = MatchResult()
    for key, r in list(results.items()):
        if key.startswith("@") or r.status == "FULL_TEXT":
            continue
        ref = chosen.get(key)
        why = "your choice"
        if not ref or ref not in lib.rows:
            cands = candidates(lib, key, bibdb.entries.get(key), by_key.get(key))
            if not cands or cands[0][0] < THRESHOLD:
                continue
            if len(cands) > 1 and cands[0][0] - cands[1][0] < MARGIN:
                tied = [c[1] for c in cands if cands[0][0] - c[0] < MARGIN]
                res.ties.append({"key": key, "candidates": tied[:5], "why": cands[0][2]})
                continue
            _s, ref, why = cands[0]
        f, row = lib.rows[ref]
        pages = [
            Page(p["page_index"], p["label"], p["text"]) for p in f.corpus.pages(row["doc_id"])
        ]
        doc = ExtractedDoc(pages, {"file": row["path"]})
        sha = store_doc(conn, doc)
        new = SourceResult(key, "FULL_TEXT", provider="folder", version=ref, text_sha256=sha,
                           language=row["language"], work=r.work, abstract=r.abstract)  # fmt: skip
        new.trail = [*r.trail, {"provider": "folder", "outcome": "hit", "detail": f"{ref} ({why})"}]
        new.metadata, new.metadata_source, new.published = (
            r.metadata,
            r.metadata_source,
            r.published,
        )
        results[key] = new
        res.matched[key] = ref
    return res


def save_state(paper: Path, res: MatchResult | None, folders: list[dict] | None = None) -> None:
    """What the last check used: the attached folders, the cited keys read from them and the
    ties to settle (reports rebuilt after a verdict change read it). No folders: removed."""
    p = paths.paper_state_dir(paper) / STATE_FILE
    if res is None:
        p.unlink(missing_ok=True)
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    body = {"folders": folders or [], "matched": res.matched, "ties": res.ties}
    p.write_text(json.dumps(body, indent=1), encoding="utf-8")


def load_state(paper: Path) -> dict:
    p = paths.paper_state_dir(paper) / STATE_FILE
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"matched": {}, "ties": []}


def set_match(paper: Path, lib: Library, key: str, ref: str | None) -> None:
    """Remember which folder document a cited key is (None forgets the choice)."""
    from texclaim.config import ConfigError
    from texclaim.verdicts.store import set_section_item

    if ref is not None and ref not in lib.rows:
        raise ConfigError(f"no such document in the attached folders: {ref}")
    set_section_item(paper, "matches", key, {"ref": ref} if ref else None)
