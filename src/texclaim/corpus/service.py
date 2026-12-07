"""The folders attached to a project, their documents' metadata and precedence (PLAN_V4 §6.5).

A document is named by its *reference*: the folder as written in the settings, a slash, and its
path in the folder (`evidence/audit/IA-2023-final.pdf`; members of archives and emails after `!`).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from texclaim.config import ConfigError, Settings
from texclaim.corpus import meta as dm
from texclaim.corpus.index import Corpus, Progress, folder_id, index_dir


def folder_root(paper: Path, path: str) -> Path:
    p = Path(path).expanduser()
    return (p if p.is_absolute() else paper / p).resolve()


def ref_of(folder: str, path: str) -> str:
    """A document's reference; the documents of a multi-document project (folder "") are named
    by their path in the project."""
    return f"{folder.rstrip('/')}/{path}" if folder else path


@dataclass
class Folder:
    path: str  # as written in the settings
    privacy: str
    root: Path
    corpus: Corpus
    pages: bool = False  # the other documents of a multi-document project (phase 30)

    @property
    def id(self) -> str:
        return folder_id(self.root) + ("-pages" if self.pages else "")


@dataclass
class Library:
    """Every attached folder of one project, opened, with document metadata."""

    paper: Path
    folders: list[Folder] = field(default_factory=list)
    metas: dict[str, dm.DocMeta] = field(default_factory=dict)  # by reference
    rows: dict[str, tuple[Folder, object]] = field(default_factory=dict)  # ref -> (folder, row)
    missing: list[str] = field(default_factory=list)  # folders without an index yet

    def close(self) -> None:
        for f in self.folders:
            f.corpus.close()

    def __enter__(self) -> Library:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def refresh_meta(self) -> None:
        """Infer each document's metadata, then apply the person's choices and the precedence
        rules (texclaim.corpus.meta)."""
        from texclaim.verdicts.store import load_section

        docs = []
        own: dict[str, dm.DocMeta] = {}
        self.rows = {}
        for f in self.folders:
            for r in f.corpus.documents():
                if r["status"] != "ok":
                    continue
                ref = ref_of(f.path, r["path"])
                if f.pages:  # the project's own documents never supersede one another
                    own[ref] = dm.DocMeta(ref)
                    self.rows[ref] = (f, r)
                    continue
                first = f.corpus.conn.execute(
                    "SELECT text FROM pages WHERE doc_id=? ORDER BY page_index LIMIT 1",
                    (r["doc_id"],),
                ).fetchone()
                m = dm.infer(ref, json.loads(r["meta_json"] or "{}"), first[0] if first else "")
                docs.append(m)
                self.rows[ref] = (f, r)
        self.metas = dm.apply_precedence(docs, load_section(self.paper, "documents"))
        self.metas.update(own)

    def used(self, ref: str) -> bool:
        m = self.metas.get(ref)
        return m is None or m.used

    def folder_of(self, ref: str) -> Folder | None:
        got = self.rows.get(ref)
        return got[0] if got else None

    def find_chunk(self, chunk_id: str):
        """(folder, chunk row) of a passage in any attached folder."""
        for f in self.folders:
            row = f.corpus.chunk(chunk_id)
            if row is not None:
                return f, row
        return None, None

    def table_docs(self) -> list[tuple[str, object, Folder]]:
        """(ref, document row, folder) of every usable table document (texclaim.tables)."""
        out = []
        for f in self.folders:
            for row in f.corpus.table_documents():
                ref = ref_of(f.path, row["path"])
                if self.used(ref):
                    out.append((ref, row, f))
        return out

    @property
    def has_folders(self) -> bool:
        """Folders the user attached (not only the project's own documents)."""
        return any(not f.pages for f in self.folders)

    def language(self) -> str | None:
        langs = [f.corpus.language() for f in self.folders]
        langs = [x for x in langs if x]
        return langs[0] if langs else None


def open_library(
    paper: Path,
    settings: Settings,
    cache_dir: Path | None = None,
    *,
    index: bool = False,
    on_progress: Callable[[str, Progress], None] | None = None,
    stop: Callable[[], bool] | None = None,
    pages: list[str] | None = None,
) -> Library:
    """Open (and with `index`, bring up to date) every attached folder. Folders without an index
    are listed in `missing` when `index` is False. `pages`: the documents of a multi-document
    project, indexed as one more folder (last, named "") so each document's statements can be
    checked against the best passages of the others."""
    paper = paper.resolve()
    lib = Library(paper)
    try:
        for spec in settings.corpus.folders:
            root = folder_root(paper, spec.path)
            if not root.is_dir():
                raise ConfigError(f"folder of documents not found: {spec.path}")
            if root == paper:
                raise ConfigError(
                    "the folder of documents cannot be the project folder itself; put the "
                    "documents in a subfolder (for example evidence/)"
                )
            if not index and not (index_dir(root, cache_dir) / "corpus.db").exists():
                lib.missing.append(spec.path)
                continue
            c = Corpus(root, cache_dir)
            lib.folders.append(Folder(spec.path, spec.privacy, root, c))
            if index:
                cb = (lambda p, _s=spec.path: on_progress(_s, p)) if on_progress else None
                c.index(on_progress=cb, workers=settings.corpus.workers, stop=stop)
        if pages:
            c = Corpus(paper, cache_dir, files=list(pages), scope="pages")
            lib.folders.append(Folder("", "public", paper, c, pages=True))
            if index:
                cb = (lambda p: on_progress("documents", p)) if on_progress else None
                c.index(on_progress=cb, workers=settings.corpus.workers, stop=stop)
        lib.refresh_meta()
    except BaseException:
        lib.close()
        raise
    return lib


def corpus_dirs(paper: Path, settings: Settings) -> list[Path]:
    """Attached folders that sit inside the project: they are never the manuscript."""
    paper = paper.resolve()
    out = []
    for spec in settings.corpus.folders:
        root = folder_root(paper, spec.path)
        if root != paper and root.is_relative_to(paper):
            out.append(root)
    return out


def set_document(paper: Path, lib: Library | None, ref: str, changes: dict) -> dict | None:
    """Record a person's metadata for a document (date, version, authoritative, exclude,
    supersedes); a value of None removes that choice. Returns the new record."""
    from texclaim.verdicts.store import load_section, set_section_item

    if lib is not None and ref not in lib.rows:
        raise ConfigError(f"no such document in the attached folders: {ref}")
    cur = dict(load_section(paper, "documents").get(ref) or {})
    for k, v in changes.items():
        if k not in ("date", "version", "authoritative", "exclude", "supersedes"):
            raise ConfigError(f"unknown document field: {k}")
        if v is None:
            cur.pop(k, None)
        elif k in ("authoritative", "exclude"):
            cur[k] = bool(v)
        elif k == "supersedes":
            vals = v if isinstance(v, list) else [x.strip() for x in str(v).split(",")]
            vals = [str(x) for x in vals if str(x).strip()]
            if lib is not None:
                bad = [x for x in vals if x not in lib.rows]
                if bad:
                    raise ConfigError(f"no such document in the attached folders: {bad[0]}")
            cur[k] = vals
        else:
            if k == "date":
                import re

                if v and not re.fullmatch(r"\d{4}(-\d{2}(-\d{2})?)?", str(v)):
                    raise ConfigError("date must be YYYY, YYYY-MM or YYYY-MM-DD")
            cur[k] = str(v)[:40]
    set_section_item(paper, "documents", ref, cur or None)
    return cur or None


def documents_json(lib: Library) -> list[dict]:
    """Every readable document with its metadata and precedence, for reports and the web app."""
    out = []
    for ref, (f, r) in sorted(lib.rows.items()):
        if f.pages:
            continue
        m = lib.metas.get(ref)
        out.append({
            "ref": ref, "folder": f.path, "path": r["path"], "title": r["title"] or "",
            "format": r["format"], "pages": r["n_pages"], "chars": r["n_chars"],
            "language": r["language"], "file_sha256": r["file_sha256"],
            "indexed_at": r["indexed_at"], "duplicate_of": r["duplicate_of"],
            **(m.to_json() if m else {}), "used": bool(m.used) if m else True,
        })  # fmt: skip
    return out


def folders_json(lib: Library, settings: Settings) -> list[dict]:
    out = []
    by_path = {f.path: f for f in lib.folders}
    for spec in settings.corpus.folders:
        f = by_path.get(spec.path)
        if f is None:
            out.append({"path": spec.path, "privacy": spec.privacy, "indexed": False})
            continue
        st = f.corpus.status()
        out.append({"path": spec.path, "privacy": spec.privacy, "indexed": True,
                    "root": str(f.root), **st, "unreadable": f.corpus.unreadable()})  # fmt: skip
    return out


def coverage(lib: Library) -> dict:
    """Files and documents read, and what could not be read (summary warning)."""
    files = docs = bad_files = bad_docs = 0
    for f in lib.folders:
        if f.pages:  # the project's own documents are not a folder of evidence
            continue
        st = f.corpus.status()
        files += st["files"]
        bad_files += st["unreadable_files"]
        rows = f.corpus.conn.execute(
            "SELECT status, COUNT(*) FROM documents GROUP BY status"
        ).fetchall()
        for s, n in rows:
            docs += n
            bad_docs += n if s != "ok" else 0
    return {"files": files, "unreadable_files": bad_files, "documents": docs,
            "unreadable_documents": bad_docs}  # fmt: skip


def with_recorded_folders(paper: Path, settings: Settings) -> Settings:
    """`settings`, or, when they attach no folder, the folders the last check used (a report
    rebuilt after a verdict change, the CLI next to a web project)."""
    if settings.corpus.folders:
        return settings
    from texclaim.corpus.match import load_state

    recorded = load_state(paper).get("folders") or []
    if not recorded:
        return settings
    corpus = settings.corpus.model_copy(
        update={"folders": type(settings.corpus).model_validate({"folders": recorded}).folders}
    )
    return settings.model_copy(update={"corpus": corpus})
