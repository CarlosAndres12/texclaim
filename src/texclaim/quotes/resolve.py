"""Which source an attribution names (PLAN_V4 §6.4, §6.5).

"According to the council's annual report", "según el INE", "the CEO said": the phrase is
compared with every source the document could mean:

- the documents it links or cites (link text, page title, file name, address words);
- the documents of the attached folders (title, file name, date; transcripts too);
- the people who speak in the transcripts (a name written another way, or a role such as "the
  mayor" when the transcript names it).

A phrase that names a person only matches people. Words such as "report", "survey", "data",
"informe" prefer documents, "press conference", "interview", "rueda de prensa" prefer
transcripts. Months and years in the phrase must agree with a document's date. The best
candidate scoring at least 0.5 wins unless another is within 0.1: that is a tie, asked once and
remembered in the attribution map (`texclaim attribution map PHRASE TARGET`, section
`attributions` of `.texclaim/verdicts.json`). A statement that already cites the source it
attributes to keeps that citation (status `cited_here`).

Targets are written `key:<citation key>`, `doc:<folder reference>`, `speaker:<name>` or `none`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from texclaim.quotes import names
from texclaim.quotes.align import fold

THRESHOLD = 0.5
MARGIN = 0.1
_STOP = {
    "the", "a", "an", "of", "its", "their", "his", "her", "our", "on", "in", "by", "for", "and",
    "to", "from", "at", "with", "this", "that", "these", "those", "new", "latest", "last",
    "recent", "published", "released", "issued", "figures", "data", "numbers", "statistics",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "week",
    "yesterday", "today", "el", "la", "los", "las", "de", "del", "y", "en", "por", "su", "sus",
    "datos", "cifras", "publicado", "publicados", "publicadas", "publicada", "ultimo", "ultimos",
    "ultima", "lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo", "ayer",
    "hoy", "un", "una", "s", "said", "says", "say",
}  # fmt: skip
_DOC_WORDS = {
    "report", "reports", "survey", "study", "data", "figures", "statistics", "statement",
    "document", "minutes", "audit", "review", "analysis", "paper", "bulletin", "release",
    "accounts", "budget", "plan", "informe", "encuesta", "estudio", "datos", "cifras",
    "estadistica", "estadisticas", "nota", "comunicado", "memoria", "balance", "boletin", "acta",
    "presupuesto", "auditoria",
}  # fmt: skip
_SPOKEN = re.compile(
    r"\b(?:press conference|news conference|briefing|interview|hearing|speech|podcast|"
    r"broadcast|told|rueda de prensa|entrevista|comparecencia|discurso|declaraciones)\b",
    re.I,
)
_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12, "enero": 1,
    "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
    "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
}  # fmt: skip


def norm_phrase(phrase: str) -> str:
    """The attribution map's key: lower case, accents kept out, leading articles dropped."""
    p = " ".join(fold(phrase).split()).strip(" ,.;:")
    p = re.sub(r"^(?:the|el|la|los|las|a|an)\s+", "", p)
    return p


def _stem(w: str) -> str:
    w = w.replace("'", "")
    if w.endswith("s") and len(w) > 4 and not w.endswith("ss"):
        w = w[:-1]
    return w


def words(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9]+(?:'[a-z]+)?", fold(text)):
        w = re.sub(r"'s$", "", w)
        if w in _STOP or len(w) < 2:
            continue
        out.add(_stem(w))
    return out


@dataclass
class Candidate:
    target: str  # key:… | doc:… | speaker:…
    kind: str  # link | cited | document | transcript | speaker
    label: str  # for people: file name, title or name
    text: str = ""  # words describing it
    date: str | None = None
    roles: set[str] = field(default_factory=set)

    def to_json(self) -> dict:
        return {"target": self.target, "kind": self.kind, "label": self.label,
                **({"date": self.date} if self.date else {})}  # fmt: skip


def _date_parts(phrase: str) -> tuple[set[int], set[int]]:
    f = fold(phrase)
    years = {int(y) for y in re.findall(r"\b((?:19|20)\d\d)\b", f)}
    months = {n for m, n in _MONTHS.items() if re.search(rf"\b{m}\b", f)}
    return years, months


def person_like(phrase: str) -> bool:
    """A phrase that names a person or a role, not a document ("Daniel Reyes", "the mayor")."""
    if _SPOKEN.search(phrase):
        return False
    w = words(phrase)
    if w & _DOC_WORDS:
        return False
    if names.is_role(phrase):
        return True
    own = names.canon(phrase)
    caps = re.findall(r"\b[A-ZÁÉÍÓÚÑ][a-záéíóúñ'’\-]+", phrase)
    return 1 <= len(own) <= 4 and len(caps) >= 2 and len(caps) >= len(own) - 1


def score(phrase: str, c: Candidate) -> float:
    if c.kind == "speaker":
        if names.same_person(phrase, c.label):
            return 1.0
        r = names.roles_in(phrase)
        return 0.75 if r and r & c.roles else 0.0
    if person_like(phrase):
        return 0.0
    p = words(phrase)
    if not p:
        return 0.0
    cw = words(c.text)
    s = len(p & cw) / len(p)
    if s == 0:
        return 0.0
    years, months = _date_parts(phrase)
    if (years or months) and c.date:
        y = int(c.date[:4]) if c.date[:4].isdigit() else None
        m = int(c.date[5:7]) if len(c.date) >= 7 and c.date[5:7].isdigit() else None
        ok = (not years or y in years) and (not months or m is None or m in months)
        s = s + 0.15 if ok else s * 0.4
    raw = {_stem(w) for w in re.findall(r"[a-z]+", fold(phrase))}
    if raw & _DOC_WORDS and c.kind != "transcript":
        s += 0.2
    if _SPOKEN.search(phrase) and c.kind == "transcript":
        s += 0.2
    return round(min(s, 1.2), 3)


@dataclass
class Resolution:
    phrase: str
    status: str  # resolved | cited_here | tie | unresolved | yours | none_by_you
    target: str | None = None
    label: str = ""
    kind: str = ""
    score: float = 0.0
    candidates: list[dict] = field(default_factory=list)

    def to_json(self) -> dict:
        return {"phrase": self.phrase, "status": self.status, "target": self.target,
                "label": self.label, "kind": self.kind, "score": self.score,
                "candidates": self.candidates}  # fmt: skip


def resolve(phrase: str, cands: list[Candidate], cited: list[str] | None = None,
            mapping: dict[str, dict] | None = None) -> Resolution:  # fmt: skip
    """The source `phrase` names. `cited`: the keys the statement cites itself; `mapping`: your
    attribution map."""
    by_target = {c.target: c for c in cands}
    mine = (mapping or {}).get(norm_phrase(phrase))
    if mine:
        t = mine.get("target")
        if t == "none":
            return Resolution(phrase, "none_by_you")
        c = by_target.get(t)
        if c is not None:
            return Resolution(phrase, "yours", t, c.label, c.kind, 1.0)
    people = [c for c in cands if c.kind == "speaker" and names.same_person(phrase, c.label)]
    if len(people) == 1 and not (words(phrase) & _DOC_WORDS):  # a person who speaks
        c = people[0]
        return Resolution(
            phrase, "resolved", c.target, c.label, c.kind, 1.0, [{**c.to_json(), "score": 1.0}]
        )
    scored = sorted(((score(phrase, c), c) for c in cands), key=lambda x: (-x[0], x[1].target))
    scored = [(s, c) for s, c in scored if s > 0]
    shown = [{**c.to_json(), "score": s} for s, c in scored[:5]]
    for s, c in scored:  # the statement's own citation, when it is a fair match
        if c.kind in ("link", "cited") and c.target[4:] in (cited or []) and s >= 0.3:
            return Resolution(phrase, "cited_here", c.target, c.label, c.kind, s, shown)
    if not scored or scored[0][0] < THRESHOLD:
        return Resolution(phrase, "unresolved", candidates=shown)
    s0, c0 = scored[0]
    if len(scored) > 1 and s0 - scored[1][0] < MARGIN:
        return Resolution(phrase, "tie", score=s0, candidates=shown)
    return Resolution(phrase, "resolved", c0.target, c0.label, c0.kind, s0, shown)


# ---- candidates ------------------------------------------------------------------------------
def link_candidates(links: list, docs: dict, results: dict, bibdb=None) -> list[Candidate]:
    """The documents a manuscript links or cites (one candidate per key)."""
    out: dict[str, Candidate] = {}
    for x in links:
        if not getattr(x, "key", "") or x.kind == "xref":
            continue
        d = docs.get(x.key)
        title = (d.meta.get("title") if d is not None else "") or ""
        path = x.path or x.url or ""
        stem = Path(path.split("#")[0]).stem.replace("-", " ").replace("_", " ") if path else ""
        text = " ".join([x.text or "", title, stem])
        prev = out.get(f"key:{x.key}")
        if prev is not None:
            prev.text += " " + (x.text or "")
            continue
        r = results.get(x.key)
        if r is None or r.status not in ("FULL_TEXT", "ABSTRACT_ONLY"):
            continue
        out[f"key:{x.key}"] = Candidate(f"key:{x.key}", "link", title or x.text or path, text,
                                        _doc_date(d))  # fmt: skip
    if bibdb is not None:
        for key, e in getattr(bibdb, "entries", {}).items():
            if f"key:{key}" in out or key.startswith("@"):
                continue
            r = results.get(key)
            if r is None or r.status not in ("FULL_TEXT", "ABSTRACT_ONLY"):
                continue
            title = getattr(e, "title", "") or ""
            year = getattr(e, "year", None)
            out[f"key:{key}"] = Candidate(f"key:{key}", "cited", title or key,
                                          f"{title} {getattr(e, 'author', '') or ''}",
                                          str(year) if year else None)  # fmt: skip
    return list(out.values())


def _doc_date(d) -> str | None:
    if d is None:
        return None
    v = d.meta.get("date") or d.meta.get("published") or ""
    return str(v)[:10] or None


def folder_candidates(lib, linked: set[Path] | None = None) -> list[Candidate]:
    """The folder documents (`linked`: files the manuscript links to, already candidates)."""
    from texclaim.quotes.transcripts import TRANSCRIPT_FORMATS

    out = []
    if lib is None:
        return out
    for ref, (f, row) in sorted(lib.rows.items()):
        if not lib.used(ref):
            continue
        if linked and "!" not in row["path"] and (f.root / row["path"]).resolve() in linked:
            continue
        m = lib.metas.get(ref)
        name = Path(row["path"]).name
        stem = Path(row["path"]).stem.replace("-", " ").replace("_", " ")
        first = f.corpus.conn.execute(
            "SELECT text FROM pages WHERE doc_id=? ORDER BY page_index LIMIT 1", (row["doc_id"],)
        ).fetchone()  # fmt: skip
        head = (first[0] if first else "")[:300]
        kind = "transcript" if (row["format"] or "") in TRANSCRIPT_FORMATS else "document"
        title = row["title"] or ""
        if kind == "transcript":  # its words (and so its "title") are the speakers'
            head = title = ""
        out.append(Candidate(f"doc:{ref}", kind, title or name, f"{title} {stem} {head}",
                             (m.date if m else "") or None))  # fmt: skip
    return out


def speaker_candidates(transcripts: list) -> list[Candidate]:
    out: dict[str, Candidate] = {}
    for t in transcripts:
        for label in t.speakers():
            person = t.labels.get(label)
            if not person:
                continue
            key = f"speaker:{person}"
            c = out.setdefault(key, Candidate(key, "speaker", person, person))
            c.roles |= names.roles_in(person) | names.roles_in(label)
    return list(out.values())
