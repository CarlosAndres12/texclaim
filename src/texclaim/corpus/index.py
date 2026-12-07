"""The index of one folder of documents (PLAN_V4 §6.5).

Location: `<cache>/corpora/<sha16(absolute folder path)>/corpus.db`. The index stores the text
extracted from every document (pages, passages and an FTS5 full-text index), so it holds a copy
of what the documents say; `texclaim corpus forget DIR` deletes it.

Indexing is incremental: a file whose size, modification time and reader version are unchanged
is skipped; a file whose time changed but whose SHA-256 did not is only re-stamped; everything
else is read again, in parallel worker processes, with progress. Errors are recorded per file and
never stop the index. One process at a time indexes a folder (a file lock).
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from filelock import FileLock, Timeout

from texclaim import paths
from texclaim.config import ConfigError
from texclaim.corpus import readers
from texclaim.versions import EXTRACTOR_VERSION

INDEX_VERSION = 1  # the database layout
SKIP_DIRS = {".git", ".svn", ".hg", ".texclaim", "node_modules", "__pycache__", ".venv", "venv",
             "__MACOSX"}  # fmt: skip
UNREADABLE = ("scanned", "error", "empty", "unsupported", "too_large")

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS files(
  path TEXT PRIMARY KEY, size INTEGER, mtime_ns INTEGER, sha256 TEXT, reader TEXT,
  status TEXT, error TEXT, indexed_at TEXT);
CREATE TABLE IF NOT EXISTS documents(
  doc_id INTEGER PRIMARY KEY, path TEXT UNIQUE, file TEXT, file_sha256 TEXT, text_sha256 TEXT,
  format TEXT, title TEXT, status TEXT, error TEXT, n_pages INTEGER, n_chars INTEGER,
  language TEXT, meta_json TEXT, duplicate_of TEXT, indexed_at TEXT);
CREATE INDEX IF NOT EXISTS documents_file ON documents(file);
CREATE INDEX IF NOT EXISTS documents_text ON documents(text_sha256);
CREATE TABLE IF NOT EXISTS pages(
  doc_id INTEGER, page_index INTEGER, label TEXT, text TEXT, PRIMARY KEY(doc_id, page_index));
CREATE TABLE IF NOT EXISTS chunks(
  chunk_id TEXT PRIMARY KEY, doc_id INTEGER, page_start INTEGER, page_end INTEGER,
  char_start INTEGER, char_end INTEGER, text TEXT, text_hash TEXT, suspicious INTEGER);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks(doc_id);
CREATE TABLE IF NOT EXISTS email_fp(fp TEXT, doc_id INTEGER);
CREATE TABLE IF NOT EXISTS doc_tables(doc_id INTEGER PRIMARY KEY, json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS email_fp_fp ON email_fp(fp);
"""
FTS = ("CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5(chunk_id UNINDEXED, "
       "doc_id UNINDEXED, text, tokenize='unicode61 remove_diacritics 2')")  # fmt: skip


LOCK_TIMEOUT = 600.0  # seconds to wait for another process indexing the same folder


def reader_version() -> str:
    return f"{readers.READER_VERSION}.{EXTRACTOR_VERSION}"


def folder_id(root: Path) -> str:
    return hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:16]


def index_dir(root: Path, cache_dir: Path | None = None, scope: str = "") -> Path:
    """`scope` "pages": the index of a multi-document project's own documents (phase 30), kept
    apart from an index of the whole folder."""
    name = folder_id(root) + (f"-{scope}" if scope else "")
    return paths.global_cache_dir(cache_dir) / "corpora" / name


def require_fts5() -> None:
    c = sqlite3.connect(":memory:")
    try:
        c.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
    except sqlite3.OperationalError as e:
        raise ConfigError(
            "folder checks need SQLite with FTS5, which this Python's sqlite3 lacks; install a "
            "Python built with a recent SQLite"
        ) from e
    finally:
        c.close()


@dataclass
class Progress:
    done: int
    total: int
    path: str
    status: str


@dataclass
class IndexStats:
    files: int = 0
    read: int = 0  # files read this time
    unchanged: int = 0
    restamped: int = 0
    removed: int = 0
    errors: int = 0
    seconds: float = 0.0
    documents: int = 0
    unreadable: int = 0
    notes: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        return dict(self.__dict__)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def walk(root: Path) -> list[tuple[str, Path, int, int]]:
    """(relative path, path, size, mtime_ns) of every file, skipping hidden and VCS folders and
    symbolic links that leave the folder."""
    root = root.resolve()
    out = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for f in sorted(filenames):
            if readers.ignored(f):
                continue
            p = Path(dirpath) / f
            try:
                if p.is_symlink() and not p.resolve().is_relative_to(root):
                    continue
                st = p.stat()
            except OSError:
                continue
            if not p.is_file():
                continue
            out.append((p.relative_to(root).as_posix(), p, st.st_size, st.st_mtime_ns))
    return out


def _work(args: tuple[str, str, str | None]) -> tuple[str, str, list[readers.Read]]:
    """Worker: (relative path, sha256, documents) — or nothing to read when the content is the
    same as `known_sha`."""
    rel, path, known_sha = args
    p = Path(path)
    try:
        sha = _sha(p)
    except OSError as e:
        return rel, "", [readers.Read(rel, "error", error=e.strerror or str(e))]
    if known_sha and sha == known_sha:
        return rel, sha, []
    return rel, sha, readers.read_file(p, rel)


class Corpus:
    """One folder's index. Open with `Corpus.open(root)`; `index()` brings it up to date."""

    def __init__(
        self,
        root: Path,
        cache_dir: Path | None = None,
        *,
        create: bool = True,
        files: list[str] | None = None,
        scope: str = "",
    ) -> None:
        """`files` (with a `scope`): index only these files of the folder (the documents of a
        multi-document project)."""
        self.root = root.resolve()
        self.files = set(files) if files is not None else None
        self.dir = index_dir(self.root, cache_dir, scope)
        self.db_path = self.dir / "corpus.db"
        if not create and not self.db_path.exists():
            raise ConfigError(f"{self.root} has not been indexed; run `texclaim corpus index`")
        require_fts5()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, timeout=30, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.conn.execute(FTS)
        self.conn.execute("INSERT OR IGNORE INTO meta VALUES ('root', ?)", (str(self.root),))
        self.conn.execute("INSERT OR IGNORE INTO meta VALUES ('index_version', ?)",
                          (str(INDEX_VERSION),))  # fmt: skip
        self.conn.commit()
        self.id = folder_id(self.root)

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Corpus:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---- indexing ------------------------------------------------------------------------
    def index(
        self,
        on_progress: Callable[[Progress], None] | None = None,
        workers: int | None = None,
        stop: Callable[[], bool] | None = None,
    ) -> IndexStats:
        if not self.root.is_dir():
            raise ConfigError(f"folder not found: {self.root}")
        lock = FileLock(str(self.dir / "index.lock"), timeout=LOCK_TIMEOUT)
        try:
            with lock:
                return self._index(on_progress, workers, stop)
        except Timeout as e:
            raise ConfigError(f"{self.root} is being indexed by another process") from e

    def _index(self, on_progress, workers, stop) -> IndexStats:
        t0 = time.monotonic()
        st = IndexStats()
        rv = reader_version()
        files = walk(self.root)
        if self.files is not None:
            files = [f for f in files if f[0] in self.files]
        st.files = len(files)
        known = {r["path"]: r for r in self.conn.execute("SELECT * FROM files")}
        present = {rel for rel, *_ in files}
        gone = [p for p in known if p not in present]
        for p in gone:
            self._drop_file(p)
        st.removed = len(gone)
        todo: list[tuple[str, str, str | None]] = []
        stamps: dict[str, tuple[int, int]] = {}
        for rel, p, size, mtime in files:
            row = known.get(rel)
            if row and row["size"] == size and row["mtime_ns"] == mtime and row["reader"] == rv:
                st.unchanged += 1
                continue
            known_sha = row["sha256"] if row and row["reader"] == rv else None
            todo.append((rel, str(p), known_sha))
            stamps[rel] = (size, mtime)
        self.conn.commit()
        total = len(todo)
        done = 0

        def finish(rel: str, sha: str, reads: list[readers.Read]) -> None:
            nonlocal done
            done += 1
            size, mtime = stamps[rel]
            if sha and not reads:  # same content, new time
                self.conn.execute("UPDATE files SET size=?, mtime_ns=? WHERE path=?",
                                  (size, mtime, rel))  # fmt: skip
                st.restamped += 1
                status = "unchanged"
            else:
                status = self._store_file(rel, sha, size, mtime, rv, reads)
                st.read += 1
                st.errors += status in ("error",)
            self.conn.commit()
            if on_progress:
                on_progress(Progress(done, total, rel, status))

        n = workers if workers is not None else min(8, os.cpu_count() or 2)
        if total and (n <= 1 or total < 8):
            for item in todo:
                if stop and stop():
                    st.notes.append("indexing stopped")
                    break
                finish(*_work(item))
        elif total:
            import multiprocessing as mp
            from concurrent.futures.process import BrokenProcessPool

            ctx = mp.get_context("forkserver" if os.name == "posix" else "spawn")
            left = {item[0]: item for item in todo}
            stopped = False
            try:
                with ProcessPoolExecutor(max_workers=n, mp_context=ctx) as pool:
                    futs = {pool.submit(_work, item): item for item in todo}
                    for f in as_completed(futs):
                        if stop and stop():
                            for x in futs:
                                x.cancel()
                            stopped = True
                            break
                        try:
                            res = f.result()
                        except BrokenProcessPool:
                            raise
                        except Exception as e:  # noqa: BLE001 - a worker crash on one file
                            left.pop(futs[f][0], None)
                            st.errors += 1
                            st.notes.append(f"a file could not be read ({type(e).__name__})")
                            continue
                        left.pop(res[0], None)
                        finish(*res)
            except BrokenProcessPool:  # no worker processes here: read the rest in this one
                st.notes.append("reading processes unavailable; read in one process")
            for item in list(left.values()) if not stopped else []:
                if stop and stop():
                    stopped = True
                    break
                finish(*_work(item))
            if stopped:
                st.notes.append("indexing stopped")
        self._dedupe_quotes()
        self.conn.execute("INSERT OR REPLACE INTO meta VALUES ('indexed_at', ?)", (_now(),))
        self.conn.commit()
        st.seconds = round(time.monotonic() - t0, 3)
        s = self.status()
        st.documents, st.unreadable = s["documents"], s["unreadable_files"]
        return st

    def _drop_file(self, rel: str) -> None:
        ids = [r[0] for r in self.conn.execute("SELECT doc_id FROM documents WHERE file=?", (rel,))]
        for d in ids:
            self._drop_doc(d)
        self.conn.execute("DELETE FROM files WHERE path=?", (rel,))

    def _drop_doc(self, doc_id: int) -> None:
        self.conn.execute("DELETE FROM chunk_fts WHERE doc_id=?", (doc_id,))
        self.conn.execute("DELETE FROM chunks WHERE doc_id=?", (doc_id,))
        self.conn.execute("DELETE FROM pages WHERE doc_id=?", (doc_id,))
        self.conn.execute("DELETE FROM email_fp WHERE doc_id=?", (doc_id,))
        self.conn.execute("DELETE FROM doc_tables WHERE doc_id=?", (doc_id,))
        self.conn.execute("DELETE FROM documents WHERE doc_id=?", (doc_id,))

    def _store_file(self, rel: str, sha: str, size: int, mtime: int, rv: str,
                    reads: list[readers.Read]) -> str:  # fmt: skip
        from texclaim.sources.chunker import chunk_text
        from texclaim.text_utils import detect_language

        for d in [r[0] for r in self.conn.execute("SELECT doc_id FROM documents WHERE file=?",
                                                   (rel,))]:  # fmt: skip
            self._drop_doc(d)
        now = _now()
        ok = sum(1 for r in reads if r.status == "ok")
        status = "ok" if ok == len(reads) and reads else ("partial" if ok else (
            reads[0].status if reads else "empty"))  # fmt: skip
        error = "; ".join(f"{r.path.split('!', 1)[-1] if '!' in r.path else ''} {r.error}".strip()
                          for r in reads if r.status != "ok")[:500]  # fmt: skip
        self.conn.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?,?)",
                          (rel, size, mtime, sha, rv, status, error, now))  # fmt: skip
        for r in reads:
            doc = r.doc
            text_sha = doc.text_sha256 if doc is not None else None
            dup = None
            if text_sha:
                row = self.conn.execute(
                    "SELECT path FROM documents WHERE text_sha256=? AND duplicate_of IS NULL"
                    " AND status='ok' LIMIT 1", (text_sha,)).fetchone()  # fmt: skip
                dup = row[0] if row else None
            title = (r.meta.get("title") or "").strip() or (_first_line(doc) if doc else "")
            full = doc.full_text if doc else ""
            meta = dict(r.meta)
            if doc is not None and doc.meta.get("transcript"):
                meta["transcript"] = True
            if doc is not None and doc.meta.get("table"):
                meta["table"] = True
            cur = self.conn.execute(
                "INSERT INTO documents(path, file, file_sha256, text_sha256, format, title, status,"
                " error, n_pages, n_chars, language, meta_json, duplicate_of, indexed_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (r.path, rel, sha, text_sha, r.fmt, title[:300], r.status, r.error or None,
                 len(doc.pages) if doc else 0, len(full), detect_language(full[:5000]) if full
                 else None, json.dumps(meta, ensure_ascii=False), dup, now),
            )  # fmt: skip
            doc_id = cur.lastrowid
            if doc is None or dup:
                continue
            for p in doc.pages:
                self.conn.execute("INSERT INTO pages VALUES (?,?,?,?)",
                                  (doc_id, p.index, p.label, p.text))  # fmt: skip
            if doc.meta.get("tables"):  # tables for lookups (texclaim.tables)
                self.conn.execute(
                    "INSERT OR REPLACE INTO doc_tables VALUES (?,?)",
                    (doc_id, json.dumps(doc.meta["tables"], ensure_ascii=False)),
                )
            chunks = chunk_text(full, doc.page_spans, text_sha)
            # page indexes of the chunker are positions; map them to the pages' own numbers
            idx = [p.index for p in doc.pages]
            rows = []
            for c in chunks:
                ps = idx[min(c.page_start, len(idx)) - 1]
                pe = idx[min(c.page_end, len(idx)) - 1]
                th = hashlib.sha256(c.text.encode()).hexdigest()[:16]
                rows.append((c.chunk_id, doc_id, ps, pe, c.char_start, c.char_end, c.text, th,
                             int(c.is_suspicious)))  # fmt: skip
            self.conn.executemany("INSERT OR IGNORE INTO chunks VALUES (?,?,?,?,?,?,?,?,?)", rows)
            self.conn.executemany("INSERT INTO chunk_fts(chunk_id, doc_id, text) VALUES (?,?,?)",
                                  [(x[0], doc_id, x[6]) for x in rows])  # fmt: skip
            if r.fingerprint:
                self.conn.execute("INSERT INTO email_fp VALUES (?,?)", (r.fingerprint, doc_id))
            if r.quoted:
                self.conn.execute(
                    "UPDATE documents SET meta_json=? WHERE doc_id=?",
                    (json.dumps({**meta, "quoted": [[fp, q] for fp, q in r.quoted]},
                                ensure_ascii=False), doc_id),
                )  # fmt: skip
        return status

    def _dedupe_quotes(self) -> None:
        """Quoted earlier messages: kept as an extra page of the reply ("Quoted message") only
        when the folder does not hold that message itself (same fingerprint)."""
        from texclaim.sources.chunker import chunk_text

        fps = {r[0] for r in self.conn.execute("SELECT fp FROM email_fp")}
        rows = self.conn.execute(
            "SELECT doc_id, meta_json, text_sha256 FROM documents WHERE meta_json LIKE"
            " '%\"quoted\"%' AND status='ok' AND duplicate_of IS NULL"
        ).fetchall()
        for r in rows:
            meta = json.loads(r["meta_json"] or "{}")
            quoted = meta.pop("quoted", [])
            keep = [q for fp, q in quoted if fp not in fps]
            dropped = len(quoted) - len(keep)
            meta["quoted_dropped"] = meta.get("quoted_dropped", 0) + dropped
            if keep:
                pages = [
                    (x["page_index"], x["label"], x["text"])
                    for x in self.conn.execute(
                        "SELECT * FROM pages WHERE doc_id=? ORDER BY page_index", (r["doc_id"],)
                    )
                ]
                for q in keep:
                    pages.append((pages[-1][0] + 1, "quoted", "Quoted earlier message:\n\n" + q))
                    fps.add(readers.fingerprint(q))
                self._rewrite_pages(r["doc_id"], pages, chunk_text)
            self.conn.execute("UPDATE documents SET meta_json=? WHERE doc_id=?",
                              (json.dumps(meta, ensure_ascii=False), r["doc_id"]))  # fmt: skip

    def _rewrite_pages(self, doc_id: int, pages: list[tuple[int, str | None, str]],
                       chunk_text) -> None:  # fmt: skip
        full = "\n\n".join(p[2] for p in pages)
        text_sha = hashlib.sha256(full.encode()).hexdigest()
        self.conn.execute("DELETE FROM chunk_fts WHERE doc_id=?", (doc_id,))
        self.conn.execute("DELETE FROM chunks WHERE doc_id=?", (doc_id,))
        self.conn.execute("DELETE FROM pages WHERE doc_id=?", (doc_id,))
        spans, pos = [], 0
        for i, label, text in pages:
            self.conn.execute("INSERT INTO pages VALUES (?,?,?,?)", (doc_id, i, label, text))
            spans.append((pos, pos + len(text)))
            pos += len(text) + 2
        idx = [p[0] for p in pages]
        rows = []
        for c in chunk_text(full, spans, text_sha):
            rows.append(
                (
                    c.chunk_id,
                    doc_id,
                    idx[c.page_start - 1],
                    idx[c.page_end - 1],
                    c.char_start,
                    c.char_end,
                    c.text,
                    hashlib.sha256(c.text.encode()).hexdigest()[:16],
                    int(c.is_suspicious),
                )
            )
        self.conn.executemany("INSERT OR IGNORE INTO chunks VALUES (?,?,?,?,?,?,?,?,?)", rows)
        self.conn.executemany("INSERT INTO chunk_fts(chunk_id, doc_id, text) VALUES (?,?,?)",
                              [(x[0], doc_id, x[6]) for x in rows])  # fmt: skip
        self.conn.execute(
            "UPDATE documents SET text_sha256=?, n_pages=?, n_chars=? WHERE doc_id=?",
            (text_sha, len(pages), len(full), doc_id),
        )

    # ---- reading -------------------------------------------------------------------------
    def status(self) -> dict:
        c = self.conn
        files = c.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        by = {r[0]: r[1] for r in c.execute("SELECT status, COUNT(*) FROM files GROUP BY status")}
        unreadable = sum(v for k, v in by.items() if k in UNREADABLE)
        docs = c.execute("SELECT COUNT(*) FROM documents WHERE status='ok'").fetchone()[0]
        size = self.db_path.stat().st_size if self.db_path.exists() else 0
        at = c.execute("SELECT value FROM meta WHERE key='indexed_at'").fetchone()
        return {
            "root": str(self.root), "index": str(self.db_path), "index_bytes": size,
            "indexed_at": at[0] if at else None, "files": files, "documents": docs,
            "unreadable_files": unreadable, "by_status": by,
            "chunks": c.execute("SELECT COUNT(*) FROM chunks").fetchone()[0],
            "stores_text": True,
        }  # fmt: skip

    def documents(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM documents ORDER BY path").fetchall()

    def unreadable(self) -> list[dict]:
        """Files and members that could not be read, with the reason."""
        out = []
        for r in self.conn.execute(
            "SELECT path, format, status, error FROM documents WHERE status != 'ok' ORDER BY path"
        ):
            out.append({"path": r["path"], "format": r["format"], "status": r["status"],
                        "reason": r["error"] or r["status"]})  # fmt: skip
        return out

    def doc(self, path: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM documents WHERE path=?", (path,)).fetchone()

    def pages(self, doc_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM pages WHERE doc_id=? ORDER BY page_index", (doc_id,)
        ).fetchall()

    def tables(self, doc_id: int) -> list[dict]:
        """The tables of a table document (JSON of texclaim.tables.Table), or []."""
        row = self.conn.execute("SELECT json FROM doc_tables WHERE doc_id=?", (doc_id,)).fetchone()
        return json.loads(row[0]) if row else []

    def table_documents(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT d.* FROM documents d JOIN doc_tables t ON t.doc_id = d.doc_id"
            " WHERE d.status='ok' AND d.duplicate_of IS NULL ORDER BY d.path"
        ).fetchall()

    def chunk(self, chunk_id: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT c.*, d.path, d.file_sha256, d.title, d.text_sha256, d.indexed_at, d.meta_json"
            " FROM chunks c JOIN documents d ON d.doc_id = c.doc_id WHERE c.chunk_id=?",
            (chunk_id,),
        ).fetchone()

    def search(self, query: str, limit: int = 50) -> list[sqlite3.Row]:
        """Passages for a query (FTS5 BM25 over every quoted token, OR-ed); best first, ties by
        chunk id."""
        from texclaim.db.source_store import fts_query

        q = fts_query(query)
        if q is None:
            return []
        return self.conn.execute(
            "SELECT f.chunk_id, f.doc_id, bm25(chunk_fts) AS score FROM chunk_fts f"
            " WHERE chunk_fts MATCH ? ORDER BY score, f.chunk_id LIMIT ?",
            (q, limit),
        ).fetchall()

    def language(self) -> str | None:
        """The folder's main language (by characters)."""
        r = self.conn.execute(
            "SELECT language, SUM(n_chars) AS n FROM documents WHERE status='ok' AND language"
            " IS NOT NULL GROUP BY language ORDER BY n DESC LIMIT 1"
        ).fetchone()
        return r["language"] if r else None


def _first_line(doc) -> str:
    for p in doc.pages:
        for ln in p.text.split("\n"):
            s = ln.strip().strip("#").strip()
            if len(s) >= 3:
                return s[:200]
    return ""


def forget(root: Path, cache_dir: Path | None = None) -> bool:
    """Delete a folder's index (the extracted text), and the index of its documents when it is a
    multi-document project. Returns whether there was one."""
    import shutil

    found = False
    for d in (index_dir(root, cache_dir), index_dir(root, cache_dir, "pages")):
        if d.exists():
            shutil.rmtree(d)
            found = True
    return found


def open_corpus(root: Path, cache_dir: Path | None = None, create: bool = True) -> Corpus:
    return Corpus(root, cache_dir, create=create)
