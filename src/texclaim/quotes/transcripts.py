"""Speaker turns of transcripts (PLAN_V4 §6.5, §6.7).

Transcripts are the folder documents read as WebVTT, SRT or speaker-labelled text (their lines are
`[hh:mm:ss] Speaker: words`, texclaim.corpus.readers), and cited or linked sources whose text
reads the same way. A line without a speaker label continues the turn before it. Consecutive lines
of one speaker make one turn, so a quotation may run across cues.

Speaker labels are mapped to names: first your mapping (`texclaim attribution speaker`, kept in
`.texclaim/verdicts.json`, section `speakers`: per transcript, or `*` for all), then a label that
is itself a name written another way ("REYES", "Daniel Reyes") of a person the document quotes.
Generic labels ("Speaker 2", "Interviewer", "Q") stay unmapped until you map them.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from texclaim.quotes import names

_LINE = re.compile(
    r"^\s*(?:\[(?P<ts>(?:\d{1,2}:)?\d{1,2}:\d{2})(?:[.,]\d+)?\]\s*|(?P<ts2>(?:\d{1,2}:)?\d{1,2}:\d{2})"
    r"(?:[.,]\d+)?\s+)?(?:(?P<who>[A-ZÁÉÍÓÚÑÜ][\w.'’\-]*(?: [A-ZÁÉÍÓÚÑÜ0-9][\w.'’\-]*){0,4}|"
    r"[A-ZÁÉÍÓÚÑÜ][A-ZÁÉÍÓÚÑÜ .'’\-]{1,40}|Speaker \d+|SPEAKER \d+|Q|A)\s*:\s+)?(?P<text>\S.*)$"
)
TRANSCRIPT_FORMATS = {"vtt", "srt", "transcript"}
MIN_TURNS = 3


@dataclass
class Line:
    timestamp: str | None
    text: str  # the words, without timestamp and label
    raw: str  # the line as stored
    page: int
    offset: int  # of the raw line in the document's full text (pages joined by two newlines)


@dataclass
class Turn:
    doc: str  # the transcript's reference (folder reference or cited key)
    label: str  # the speaker label as written in the transcript ("" when none)
    lines: list[Line] = field(default_factory=list)
    index: int = 0

    @property
    def text(self) -> str:
        return " ".join(x.text for x in self.lines)

    @property
    def timestamp(self) -> str | None:
        return next((x.timestamp for x in self.lines if x.timestamp), None)


@dataclass
class Transcript:
    ref: str  # folder reference (`sources/interview.vtt`) or `key:<bib key>`
    name: str  # file name or title, for people
    turns: list[Turn]
    language: str = "en"
    doc: dict = field(default_factory=dict)  # provenance (folder, path, sha, date, title)
    labels: dict[str, str] = field(default_factory=dict)  # label -> name (mapped)
    page_starts: list[int] = field(default_factory=list)
    page_labels: dict[int, str | None] = field(default_factory=dict)
    page_index: list[int] = field(default_factory=list)
    full_text: str = ""

    def speakers(self) -> list[str]:
        return list(dict.fromkeys(t.label for t in self.turns if t.label))

    def name_of(self, label: str) -> str:
        return self.labels.get(label, "")


def hms(stamp: str) -> str:
    parts = [int(x) for x in stamp.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    h, m, s = parts[-3:]
    return f"{h:02d}:{m:02d}:{s:02d}"


def parse(ref: str, pages: list[tuple[int, str | None, str]]) -> list[Turn]:
    """Turns from a document's pages `(page_index, label, text)`."""
    turns: list[Turn] = []
    pos = 0
    cur: Turn | None = None
    for page, _label, text in pages:
        off = pos
        for raw in text.split("\n"):
            m = _LINE.match(raw) if raw.strip() else None
            if m:
                ts = m.group("ts") or m.group("ts2")
                who = (m.group("who") or "").strip()
                words = m.group("text").strip()
                line = Line(hms(ts) if ts else None, words, raw, page, off)
                if who and (cur is None or who != cur.label):
                    cur = Turn(ref, who, [line], len(turns))
                    turns.append(cur)
                elif cur is None:
                    cur = Turn(ref, "", [line], len(turns))
                    turns.append(cur)
                else:
                    cur.lines.append(line)
            off += len(raw) + 1
        pos += len(text) + 2
    return turns


def is_transcript_text(pages: list[tuple[int, str | None, str]]) -> bool:
    """Speaker-labelled text: at least five labelled turns by two or more speakers, and most
    lines labelled or time-stamped (a report's "Table 1: …" lines are not enough)."""
    lines = [ln for _p, _l, text in pages for ln in text.split("\n") if ln.strip()]
    if len(lines) < 5:
        return False
    marked = 0
    for ln in lines:
        m = _LINE.match(ln)
        if m and (m.group("who") or m.group("ts") or m.group("ts2")):
            marked += 1
    turns = [t for t in parse("", pages) if t.label]
    return (len(turns) >= 5 and len({t.label for t in turns}) >= 2
            and marked >= 0.6 * len(lines))  # fmt: skip


def build(ref: str, name: str, pages: list[tuple[int, str | None, str]], language: str | None,
          doc: dict) -> Transcript:  # fmt: skip
    from texclaim.text_utils import detect_language

    turns = parse(ref, pages)
    starts, pos = [], 0
    for _p, _l, text in pages:
        starts.append(pos)
        pos += len(text) + 2
    lang = language or detect_language(" ".join(t.text for t in turns)[:5000])
    return Transcript(ref, name, turns, (lang or "en").split("-")[0], doc, {}, starts,
                      {p: lab for p, lab, _t in pages}, [p for p, _l, _t in pages],
                      "\n\n".join(t for _p, _l, t in pages))  # fmt: skip


# ---- loading ----------------------------------------------------------------------------------
def from_library(lib) -> list[Transcript]:
    """The transcripts among the attached folders' documents (superseded or excluded ones are
    left out)."""
    out = []
    if lib is None:
        return out
    for ref, (f, row) in sorted(lib.rows.items()):
        if (row["format"] or "") not in TRANSCRIPT_FORMATS or not lib.used(ref):
            continue
        pages = [(p["page_index"], p["label"], p["text"]) for p in f.corpus.pages(row["doc_id"])]
        m = lib.metas.get(ref)
        doc = {"folder": f.path, "path": row["path"], "ref": ref,
               "file_sha256": row["file_sha256"], "date": (m.date if m else "") or None,
               "title": row["title"] or None, "indexed_at": row["indexed_at"],
               "transcript": True}  # fmt: skip
        t = build(ref, Path(row["path"]).name, pages, row["language"], doc)
        if t.turns:
            out.append(t)
    return out


def from_sources(conn, keys: list[str]) -> list[Transcript]:
    """Cited or linked sources whose stored text reads as a transcript."""
    out = []
    for key in keys:
        r = conn.execute(
            "SELECT text_sha256, source_version, title, source_language FROM references_catalog"
            " WHERE bib_key=? AND text_sha256 IS NOT NULL", (key,)).fetchone()  # fmt: skip
        if r is None:
            continue
        pages = [(p[0], p[1], p[2]) for p in conn.execute(
            "SELECT page_index, page_label, text FROM source_pages WHERE text_sha256=?"
            " ORDER BY page_index", (r[0],))]  # fmt: skip
        if not pages or not is_transcript_text(pages):
            continue
        name = r[1] or r[2] or key
        doc = {"ref": f"key:{key}", "path": name, "key": key, "title": r[2],
               "text_sha256": r[0], "transcript": True}  # fmt: skip
        out.append(build(f"key:{key}", Path(str(name)).name, pages, r[3], doc))
    return out


def load_mapping(paper: Path) -> dict[str, dict[str, str]]:
    """Your speaker mapping: {transcript ref or '*': {label: name}}."""
    from texclaim.verdicts.store import load_section

    out: dict[str, dict[str, str]] = {}
    for ref, items in load_section(paper, "speakers").items():
        out[ref] = {str(k): str(v) for k, v in items.items() if isinstance(v, str)}
    return out


def map_speakers(transcripts: list[Transcript], people: list[str],
                 mapping: dict[str, dict[str, str]]) -> None:  # fmt: skip
    """Set each transcript's label → name: your mapping, else a person the document names whose
    name the label is ("REYES" → "Councillor Daniel Reyes"), else the label itself when it is a
    name (not "Speaker 2")."""
    for t in transcripts:
        mine = {**mapping.get("*", {}), **mapping.get(t.ref, {})}
        for label in t.speakers():
            if label in mine:
                t.labels[label] = mine[label]
                continue
            if names.is_generic_label(label):
                continue
            found = [p for p in people if names.same_person(label, p)]
            match = max(found, key=lambda p: (len(names.canon(p)), len(p))) if found else None
            t.labels[label] = match or names.display(label)


def speakers_json(transcripts: list[Transcript], mapping: dict[str, dict[str, str]]) -> list:
    out = []
    for t in transcripts:
        mine = {**mapping.get("*", {}), **mapping.get(t.ref, {})}
        for label in t.speakers():
            n_turns = sum(1 for x in t.turns if x.label == label)
            first = next((x.timestamp for x in t.turns if x.label == label and x.timestamp), None)
            out.append({"transcript": t.ref, "name": t.name, "label": label,
                        "person": t.labels.get(label) or None, "set_by_you": label in mine,
                        "turns": n_turns, "first": first, "language": t.language})  # fmt: skip
    return out


def fingerprint(t: Transcript) -> str:
    import hashlib

    body = json.dumps([[x.label, [ln.raw for ln in x.lines]] for x in t.turns], ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()[:16]
