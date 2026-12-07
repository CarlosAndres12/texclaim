"""A folder of documents checked against (PLAN_V4 §6.5, phase 27).

Each attached folder gets an index in the global cache (`<cache>/corpora/<sha16(path)>/corpus.db`)
holding the documents' extracted text, their pages, passages (chunks) and an FTS5 index. Uncited
statements get a `@corpus` unit: the passages a deterministic retrieval picks from the folder
(top documents x passages, within a token budget). Cited works, links and footnotes that are
documents of the folder are read from it (`texclaim.corpus.match`).
"""

from __future__ import annotations

CORPUS_KEY = "@corpus"


def is_corpus_key(key: str | None) -> bool:
    return key == CORPUS_KEY
