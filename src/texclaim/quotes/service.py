"""Attributions and quotations inside a check (phase 28).

`prepare_stage` runs in `texclaim.pipeline.prepare` once the links, cited works and folders are
read, before the claims are written:

- every statement's quotations with a speaker are aligned against the transcripts; a statement
  with at least one quote the transcripts can settle gets a `@quote` unit;
- non-academic statements with a recorded attribution are resolved (texclaim.quotes.resolve);
  a resolved one gets a unit against that source: the linked or cited key itself (with
  cite command `attribution`), or `@att-<hash>` for a folder document or a speaker (whose turns
  become its text). The statement's `@corpus` unit is dropped then: the attribution says where to
  look;
- what was found is kept in `.texclaim/attributions.json` (transcripts and their speakers,
  quotes with their alignment, attributions with their resolution), read by the unit keys, the
  reports, the CLI and the web app.

`attempt` decides a `@quote` unit in code (verbatim, wrong speaker, not in the transcripts,
label not mapped) or gives the model the transcript excerpts and a note (near match with a word
diff, partial quote whose sentence changes it, translated quote).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from texclaim import paths
from texclaim.quotes import ATT_PREFIX, QUOTE_KEY, QUOTE_VERSION, STATE_FILE, detect, names, resolve
from texclaim.quotes import align as al
from texclaim.quotes import transcripts as tr

DETERMINISTIC = {"verbatim", "wrong_speaker", "unmapped", "not_in_transcript"}
MODEL = {"near", "context", "translated"}
EXCERPT_CHARS = 2400
QUOTE_REASONS = {"WRONG_SPEAKER", "MISQUOTED", "OUT_OF_CONTEXT", "NOT_IN_TRANSCRIPT",
                 "SPEAKER_NOT_MAPPED"}  # fmt: skip


def att_key(target: str) -> str:
    return ATT_PREFIX + hashlib.sha256(target.encode()).hexdigest()[:8]


def state_path(paper: Path) -> Path:
    return paths.paper_state_dir(paper) / STATE_FILE


def load_state(paper: Path) -> dict:
    try:
        d = json.loads(state_path(paper).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(paper: Path, state: dict | None) -> None:
    p = state_path(paper)
    if not state:
        p.unlink(missing_ok=True)
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")


def load_attribution_map(paper: Path) -> dict[str, dict]:
    from texclaim.verdicts.store import load_section

    return load_section(paper, "attributions")


# ---- alignment → JSON -------------------------------------------------------------------------
def _slice(t: tr.Transcript, turns: list[tr.Turn]) -> tuple[str, int]:
    """The transcript text from the first line of the first turn to the end of the last (one
    contiguous piece of its full text), and where it starts."""
    first = turns[0].lines[0]
    last = turns[-1].lines[-1]
    a, b = first.offset, last.offset + len(last.raw)
    if b - a > EXCERPT_CHARS:  # a long turn: keep the region around the middle turn
        mid = turns[len(turns) // 2]
        a = max(a, mid.lines[0].offset - EXCERPT_CHARS // 4)
        b = min(b, a + EXCERPT_CHARS)
        a = t.full_text.rfind("\n", 0, a) + 1
    return t.full_text[a:b], a


def _block(t: tr.Transcript, turns: list[tr.Turn], bid: str) -> dict:
    text, start = _slice(t, turns)
    stamp = next((x.timestamp for x in turns if x.timestamp), None)
    return {"id": bid, "text": text, "start": start, "doc": t.doc, "transcript": t.ref,
            "name": t.name, "timestamp": stamp, "page": turns[0].lines[0].page,
            "speakers": {x.label: t.labels.get(x.label, "") for x in turns if x.label},
            "doc_pages": [t.page_starts, {str(k): v for k, v in t.page_labels.items()},
                          t.page_index]}  # fmt: skip


def _neighbours(t: tr.Transcript, turn: tr.Turn) -> list[tr.Turn]:
    i = turn.index
    return t.turns[max(0, i - 1) : i + 2]


def _hit_json(h: al.Hit) -> dict:
    line = h.tw.turn.lines[h.tw.line_of[h.a]] if h.a < len(h.tw.line_of) else h.tw.turn.lines[0]
    return {"transcript": h.transcript.ref, "name": h.transcript.name, "label": h.label,
            "person": h.person or None, "timestamp": line.timestamp or h.tw.turn.timestamp,
            "said": " ".join(h.tw.shown[h.a : h.b]), "score": round(h.score, 3),
            "line_offset": line.offset}  # fmt: skip


def quote_json(q: detect.Quotation, a: al.Alignment) -> dict:
    out = {"quote": q.text, "speaker": q.speaker, "how": q.how, "partial": q.partial,
           "language": q.language, "status": a.status}  # fmt: skip
    blocks = []
    if a.hit is not None:
        out.update(_hit_json(a.hit))
        if a.status in ("near", "context"):
            out["diff"] = al.diff(al.words(al._BRACKET.sub(" ", q.text)), a.hit.tw, a.hit.a,
                                  a.hit.b)  # fmt: skip
            out["diff_text"] = al.diff_text(out["diff"])
        t = a.hit.transcript
        around = _neighbours(t, a.hit.tw.turn)
        out["excerpt"] = [
            {"timestamp": x.timestamp, "label": x.label, "person": t.labels.get(x.label) or None,
             "text": x.text[:900], "match": x is a.hit.tw.turn}
            for x in around
        ]  # fmt: skip
        blocks.append(_block(t, around, "Q1"))
    if a.others:
        out["others"] = [_hit_json(h) for h in a.others[:3]]
    if a.context:
        out["context"] = a.context
    if a.translated_turns:
        out["candidates"] = []
        for i, (t, x) in enumerate(a.translated_turns, 1):
            blocks.append(_block(t, [x], f"Q{i}"))
            out["candidates"].append({"transcript": t.ref, "name": t.name, "label": x.label,
                                      "person": t.labels.get(x.label) or None,
                                      "timestamp": x.timestamp, "text": x.text[:900],
                                      "language": t.language})  # fmt: skip
        from texclaim.text_utils import detect_language

        out["transcript_language"] = detect_language(
            " ".join(x.text for _t, x in a.translated_turns))  # fmt: skip
        out["transcript"] = a.translated_turns[0][0].ref
        out["name"] = a.translated_turns[0][0].name
        out["timestamp"] = a.translated_turns[0][1].timestamp
    out["blocks"] = blocks
    return out


def unit_source(quotes: list[dict]) -> str:
    """What a `@quote` unit's key rests on: the alignment, the transcript words and the names."""
    body = [{k: q.get(k) for k in ("quote", "speaker", "status", "transcript", "label", "person",
                                   "timestamp", "said", "context", "partial", "language")}
            | {"blocks": [b["text"] for b in q.get("blocks", [])]}
            for q in quotes if q.get("status") != "none"]  # fmt: skip
    blob = json.dumps([QUOTE_VERSION, body], sort_keys=True, ensure_ascii=False)
    return "quote:" + hashlib.sha256(blob.encode()).hexdigest()[:24]


# ---- the stage in prepare ---------------------------------------------------------------------
@dataclass
class StageResult:
    notices: list[str] = field(default_factory=list)
    quotes: int = 0
    quote_units: int = 0
    attributions: int = 0
    resolved: int = 0
    ties: int = 0
    keys: list[str] = field(default_factory=list)  # pseudo-sources added (popped after)


def _source_texts(conn, results: dict) -> list[tr.Transcript]:
    out = []
    for key, r in sorted(results.items()):
        if key.startswith("@") or not r.text_sha256:
            continue
        pages = [(p[0], p[1], p[2]) for p in conn.execute(
            "SELECT page_index, page_label, text FROM source_pages WHERE text_sha256=?"
            " ORDER BY page_index", (r.text_sha256,))]  # fmt: skip
        if not pages or not tr.is_transcript_text(pages):
            continue
        name = r.version or key
        doc = {"ref": f"key:{key}", "path": name, "key": key, "transcript": True}
        out.append(tr.build(f"key:{key}", Path(str(name)).name, pages, r.language, doc))
    return out


def _citation(key: str, c):
    from texclaim.models import CitationRec

    return CitationRec(key, "attribution", None, None, [key], c.text_norm, c.char_start,
                       c.char_start)  # fmt: skip


def _folder_doc(conn, lib, ref: str):
    from texclaim.db.source_store import store_doc
    from texclaim.sources.extractor import ExtractedDoc, Page

    f, row = lib.rows[ref]
    pages = [Page(p["page_index"], p["label"], p["text"]) for p in f.corpus.pages(row["doc_id"])]
    return store_doc(conn, ExtractedDoc(pages, {"file": row["path"]})), row["language"]


def _speaker_doc(conn, ts: list[tr.Transcript], person: str):
    """What a person said, transcript by transcript: one page per transcript, a line per turn."""
    from texclaim.db.source_store import store_doc
    from texclaim.sources.extractor import ExtractedDoc, Page

    pages = []
    lang = None
    for t in ts:
        lines = [ln.raw for x in t.turns if t.labels.get(x.label) == person for ln in x.lines]
        if lines:
            pages.append(Page(len(pages) + 1, t.name, "\n".join(lines)))
            lang = lang or t.language
    if not pages:
        return None, None
    return store_doc(conn, ExtractedDoc(pages, {"file": person})), lang


def prepare_stage(paper: Path, conn, parsed, results: dict, library, links: list,
                  link_docs: dict, bibdb, profile: str) -> StageResult:  # fmt: skip
    from texclaim import profiles
    from texclaim.sources.locator import SourceResult

    out = StageResult()
    academic = profiles.is_academic(profile)
    ts = tr.from_library(library) + ([] if academic else _source_texts(conn, results))
    claims = parsed.claims
    seen: list[str] = []
    found = detect.statement_quotes(claims, seen) if (ts or not academic) else {}
    people = [q.speaker for qs in found.values() for q in qs if q.speaker] + seen
    people += [
        c.attribution for c in claims if c.attribution and resolve.person_like(c.attribution)
    ]
    people = [p for p in dict.fromkeys(people) if not names.is_pronoun(p)]
    mapping = tr.load_mapping(paper)
    tr.map_speakers(ts, people, mapping)
    state: dict = {"version": 1, "transcripts": [], "quotes": {}, "attributions": {}}
    quoted: set[int] = set()
    for i, qs in sorted(found.items()):
        c = claims[i]
        items = []
        for q in qs:
            if not q.speaker or names.is_pronoun(q.speaker):
                items.append({"quote": q.text, "speaker": "", "status": "no_speaker",
                              "partial": q.partial, "language": q.language})  # fmt: skip
                continue
            items.append(quote_json(q, al.align(q.text, q.speaker, q.language, ts)))
        out.quotes += len(items)
        if not items:
            continue
        state["quotes"][c.claim_hash] = items
        if any(x["status"] in DETERMINISTIC | MODEL for x in items):
            quoted.add(i)
            if not any(k.bib_key == QUOTE_KEY for k in c.citations):
                from texclaim.models import CitationRec

                rec = CitationRec(
                    QUOTE_KEY,
                    "quote",
                    None,
                    None,
                    [QUOTE_KEY],
                    c.text_norm,
                    c.char_start,
                    c.char_start,
                )
                c.citations.append(rec)
                if c.origin == "uncited":
                    c.origin = "internal"
            out.quote_units += 1
    if any(i in quoted for i in found):
        results[QUOTE_KEY] = SourceResult(QUOTE_KEY, "FULL_TEXT", provider="transcripts",
                                          version=", ".join(t.name for t in ts)[:200])  # fmt: skip
        out.keys.append(QUOTE_KEY)
    if not academic:
        linked = set()
        for x in links:
            if getattr(x, "path", None) and getattr(x, "key", ""):
                p = Path(x.path)
                linked.add((p if p.is_absolute() else paper / p).resolve())
        cands = (resolve.link_candidates(links, link_docs, results, bibdb)
                 + resolve.folder_candidates(library, linked)
                 + resolve.speaker_candidates(ts))  # fmt: skip
        amap = load_attribution_map(paper)
        state["targets"] = [c.to_json() for c in cands]
        for i, c in enumerate(claims):
            if not c.attribution or i in quoted:
                continue
            cited = [k.bib_key for k in c.citations]
            res = resolve.resolve(c.attribution, cands, cited, amap)
            out.attributions += 1
            rec = res.to_json()
            if res.status == "tie":
                out.ties += 1
            if res.target and res.status in ("resolved", "yours"):
                key = _attach(conn, c, res.target, library, ts, results, out)
                if key:
                    rec["key"] = key
                    out.resolved += 1
            elif res.status == "cited_here":
                rec["key"] = res.target[4:]
                out.resolved += 1
            state["attributions"][c.claim_hash] = rec
    state["transcripts"] = [
        {"ref": t.ref, "name": t.name, "language": t.language, "turns": len(t.turns),
         "fingerprint": tr.fingerprint(t)} for t in ts
    ]  # fmt: skip
    state["speakers"] = tr.speakers_json(ts, mapping)
    if not ts and not state["attributions"]:
        state = {}
    elif not state["quotes"] and not state["attributions"] and not ts:
        state = {}
    _save_state(paper, state)
    if out.quote_units:
        out.notices.append(f"quotations: {out.quote_units} statement(s) with a quote checked "
                           f"against {len(ts)} transcript(s)")  # fmt: skip
    unmapped = [s for s in state.get("speakers", []) if not s["person"]
                and names.is_numbered_label(s["label"])] if state else []  # fmt: skip
    if unmapped:
        out.notices.append(
            f"transcripts: {len(unmapped)} speaker label(s) are not mapped to a name ("
            + ", ".join(f"{s['label']} in {s['name']}" for s in unmapped[:4])
            + "); map them with `texclaim attribution speaker`"
        )
    if out.attributions:
        out.notices.append(
            f"attributions: {out.resolved} of {out.attributions} resolved to a source"
            + (f"; {out.ties} tie(s) to settle with `texclaim attribution map`" if out.ties
               else "")
        )  # fmt: skip
    return out


def _attach(conn, c, target: str, lib, ts, results: dict, out: StageResult) -> str | None:
    """Add the unit against `target` to statement `c`; returns its key."""
    from texclaim.sources.locator import SourceResult

    kind, _, what = target.partition(":")
    if kind == "key":
        key = what
        if key not in results:
            return None
    else:
        key = att_key(target)
        if key not in results:
            if kind == "doc" and lib is not None and what in lib.rows:
                sha, lang = _folder_doc(conn, lib, what)
                results[key] = SourceResult(key, "FULL_TEXT", provider="folder", version=what,
                                            text_sha256=sha, language=lang)  # fmt: skip
            elif kind == "speaker":
                sha, lang = _speaker_doc(conn, ts, what)
                if sha is None:
                    return None
                results[key] = SourceResult(key, "FULL_TEXT", provider="transcript",
                                            version=what, text_sha256=sha,
                                            language=lang)  # fmt: skip
            else:
                return None
            out.keys.append(key)
        c.citations = [k for k in c.citations if k.bib_key != "@corpus"]
    if not any(k.bib_key == key for k in c.citations):
        c.citations.append(_citation(key, c))
        if c.origin == "uncited":
            c.origin = "internal"
    return key


# ---- deciding a @quote unit -------------------------------------------------------------------
MSG = {
    "en": {
        "verbatim": "{person} said these words at {ts} ({name}).",
        "wrong_speaker": "These words were said by {other} at {ts} ({name}), not by {speaker}.",
        "wrong_says": "{other} said: “{said}”",
        "unmapped": "Found word for word under the label “{label}” at {ts} ({name}), which is not "
        "mapped to a name; map it with `texclaim attribution speaker` (or Sources → "
        "Attributions) to settle who said it.",
        "not_in": "{speaker} speaks in {names}, but these words are not there.",
        "not_in_says": "The transcripts of {speaker} do not contain these words.",
        "analysis_v": "Quotation found word for word in {name} at {ts}, said by {label}{person}.",
        "analysis_w": "Quotation found word for word in {name} at {ts}, said by {label}{person}; "
        "the article gives it to {speaker}.",
    },
    "es": {
        "verbatim": "{person} dijo estas palabras en {ts} ({name}).",
        "wrong_speaker": "Estas palabras las dijo {other} en {ts} ({name}), no {speaker}.",
        "wrong_says": "{other} dijo: «{said}»",
        "unmapped": "Encontrada palabra por palabra con la etiqueta «{label}» en {ts} ({name}), "
        "que no está asignada a un nombre; asígnela con `texclaim attribution speaker` (o "
        "Fuentes → Atribuciones) para saber quién lo dijo.",
        "not_in": "{speaker} habla en {names}, pero estas palabras no están.",
        "not_in_says": "Las transcripciones de {speaker} no contienen estas palabras.",
        "analysis_v": "Cita encontrada palabra por palabra en {name} en {ts}, dicha por "
        "{label}{person}.",
        "analysis_w": "Cita encontrada palabra por palabra en {name} en {ts}, dicha por "
        "{label}{person}; el artículo se la atribuye a {speaker}.",
    },
}
_RANK = {"CONTRADICTED": 0, "NOT_FOUND": 1, "UNCHECKABLE": 2, "PARTIALLY_SUPPORTED": 1,
         "SUPPORTED": 3}  # fmt: skip


@dataclass
class QuoteAttempt:
    record: object = None  # texclaim.verifier.engine.Record when decided in code
    evidence: object = None  # texclaim.verifier.evidence.Evidence for the model
    note: str = ""


def evidence_of(quotes: list[dict]):
    from texclaim.verifier.evidence import Block, Evidence

    blocks = []
    seen = set()
    n = 0
    for q in quotes:
        for b in q.get("blocks", []):
            k = (b["transcript"], b["start"])
            if k in seen:
                continue
            seen.add(k)
            n += 1
            bid = f"Q{n}"
            b["shown_id"] = bid
            who = ", ".join(f"{lab} = {p}" if p else lab for lab, p in b["speakers"].items())
            tag = " · ".join(x for x in (bid, b["name"], b.get("timestamp") or "", who) if x)
            blk = Block(bid, f"[[{tag}]]", b["text"], b.get("page") or 1, None,
                        [(0, len(b["text"]), b["start"])])  # fmt: skip
            blk.doc = b["doc"]
            starts, labels, idx = b["doc_pages"]
            blk.doc_pages = (starts, {int(k): v for k, v in labels.items()}, idx)
            blocks.append(blk)
    return Evidence("passages", "transcript", blocks)


def _quote_evidence(q: dict, ev) -> list[dict]:
    """The transcript line a deterministic result rests on, located like a model's quote."""
    said = q.get("said")
    if not said or not ev.blocks or q.get("line_offset") is None:
        return []
    for b in ev.blocks:
        if (b.doc or {}).get("ref") != q.get("transcript"):
            continue
        off = q["line_offset"] - b.segments[0][2]
        if not 0 <= off < len(b.text):
            continue
        end = b.text.find("\n", off)
        end = len(b.text) if end < 0 else end
        end = min(end, off + 300)
        loc = ev.locate(b, off, end)
        if q.get("timestamp"):  # the line's own time
            loc["timestamp"] = q["timestamp"]
        return [{**loc, "text": b.text[off:end], "score": 100.0}]
    return []


def attempt(unit, report_language: str = "en") -> QuoteAttempt:
    """Decide a `@quote` unit in code when every quote is settled by the alignment."""
    from texclaim.verifier.engine import Record
    from texclaim.versions import PROMPT_VERSION

    quotes = [q for q in (getattr(unit, "quote", None) or [])
              if q.get("status") in DETERMINISTIC | MODEL]  # fmt: skip
    ev = evidence_of(quotes)
    if any(q["status"] in MODEL for q in quotes):
        return QuoteAttempt(evidence=ev, note=model_note(quotes, report_language))
    m = MSG.get(report_language, MSG["en"])
    results = []
    for q in quotes:
        args = {"person": q.get("person") or q.get("label") or "", "ts": q.get("timestamp") or "?",
                "name": q.get("name") or "", "speaker": q.get("speaker") or "",
                "label": q.get("label") or "", "said": q.get("said") or ""}  # fmt: skip
        if q["status"] == "verbatim":
            results.append(
                (
                    "SUPPORTED",
                    "NONE",
                    None,
                    m["verbatim"].format(**args),
                    m["analysis_v"].format(**{**args, "person": _paren(q)}),
                    None,
                    q,
                )
            )
        elif q["status"] == "wrong_speaker":
            other = q.get("person") or names.display(q.get("label") or "")
            args["other"] = other
            fix = None
            text = unit.text_norm or ""
            if (
                q["speaker"]
                and q["speaker"] in text
                and other
                and q.get("how") in ("after", "before", "colon", "according")
            ):  # named in this sentence
                fix = text.replace(q["speaker"], other, 1)
            results.append(
                (
                    "CONTRADICTED",
                    "WRONG_SPEAKER",
                    m["wrong_speaker"].format(**args),
                    m["wrong_says"].format(**args),
                    m["analysis_w"].format(**{**args, "person": _paren(q)}),
                    fix,
                    q,
                )
            )
        elif q["status"] == "unmapped":
            results.append(
                (
                    "UNCHECKABLE",
                    "SPEAKER_NOT_MAPPED",
                    None,
                    None,
                    m["unmapped"].format(**args),
                    None,
                    q,
                )
            )
        else:  # not_in_transcript
            ts_names = ", ".join(sorted({s["name"] for s in _speaker_transcripts(unit, q)}))
            results.append(
                (
                    "NOT_FOUND",
                    "NOT_IN_TRANSCRIPT",
                    None,
                    m["not_in_says"].format(**args),
                    m["not_in"].format(**{**args, "names": ts_names or "?"}),
                    None,
                    q,
                )
            )
    if not results:
        return QuoteAttempt()
    results.sort(key=lambda r: _RANK[r[0]])
    verdict, reason, wrong, says, analysis, fix, q0 = results[0]
    evidence = []
    for r in results:
        evidence += _quote_evidence(r[6], ev)
    rec = Record("quote", verdict, reason, "transcript", citation_function="SUPPORTS_CLAIM",
                 claim_scope=(q0.get("quote") or "")[:200],
                 analysis=" ".join(r[4] for r in results)[:2000], what_is_wrong=wrong,
                 what_source_says=says, suggested_fix=fix, confidence="high",
                 evidence=evidence[:3], prompt_version=PROMPT_VERSION, cost_usd=0.0,
                 calls=0)  # fmt: skip
    return QuoteAttempt(record=rec)


def _paren(q: dict) -> str:
    p = q.get("person")
    return f" ({p})" if p and p != q.get("label") else ""


def _speaker_transcripts(unit, q: dict) -> list[dict]:
    return [
        {"name": s.get("name", "")}
        for s in (getattr(unit, "quote_speakers", None) or [])
        if s.get("person") and names.same_person(q.get("speaker", ""), s["person"])
    ]


NOTE = {
    "en": {
        "head": "QUOTATION CHECK. The statement quotes {n} passage(s). The SOURCE blocks are "
        "excerpts of transcripts: each line is “[hh:mm:ss] Label: words”; the block tag says "
        "which name each label is.",
        "near": "Quote {i}: “{quote}”, attributed to {speaker}. The closest words in the "
        "transcripts ({name}, {ts}, said by {who}): “{said}”. Word diff, from what was said to "
        "what is quoted ([-said-] {{+quoted+}}): {diff}.",
        "context": "Quote {i}: “{quote}”, attributed to {speaker}. These words appear word for "
        "word ({name}, {ts}), but the speaker's full sentence is: “{context}”. Judge whether the "
        "statement, read as written, gives the words the meaning they had in that sentence.",
        "translated": "Quote {i}: “{quote}”, attributed to {speaker}, is in {qlang} while "
        "{speaker} spoke in {tlang} ({name}). It is a translated quote: find the passage it "
        "translates and judge whether the translation is faithful.",
        "rules": "Answer SUPPORTED when the quoted words are what the speaker said, or differ "
        "only in ways that keep the meaning (filler words, grammar, punctuation, a faithful "
        "translation). Answer CONTRADICTED with reason MISQUOTED when a changed, added or left-out "
        "word changes the meaning (a number, a negation, a qualifier, who or what it is about); "
        "with reason OUT_OF_CONTEXT when the words are exact but the statement gives them a "
        "meaning the full sentence does not have; with reason WRONG_SPEAKER when another person "
        "said them. Answer NOT_FOUND when the transcripts do not contain the quote at all. Quote "
        "the transcript words you rely on.",
    },
    "es": {
        "head": "COMPROBACIÓN DE CITA. La oración cita {n} pasaje(s). Los bloques SOURCE son "
        "extractos de transcripciones: cada línea es «[hh:mm:ss] Etiqueta: palabras»; la etiqueta "
        "del bloque dice a qué nombre corresponde cada etiqueta.",
        "near": "Cita {i}: «{quote}», atribuida a {speaker}. Las palabras más parecidas en las "
        "transcripciones ({name}, {ts}, dichas por {who}): «{said}». Diferencias, de lo dicho a "
        "lo citado ([-dicho-] {{+citado+}}): {diff}.",
        "context": "Cita {i}: «{quote}», atribuida a {speaker}. Estas palabras aparecen tal cual "
        "({name}, {ts}), pero la frase completa es: «{context}». Juzgue si la oración, tal como "
        "está escrita, les da el sentido que tenían en esa frase.",
        "translated": "Cita {i}: «{quote}», atribuida a {speaker}, está en {qlang} y {speaker} "
        "habló en {tlang} ({name}). Es una cita traducida: busque el pasaje que traduce y juzgue "
        "si la traducción es fiel.",
        "rules": "Responda SUPPORTED cuando las palabras citadas son las dichas o solo cambian en "
        "lo que no altera el sentido (muletillas, gramática, puntuación, una traducción fiel). "
        "Responda CONTRADICTED con motivo MISQUOTED cuando una palabra cambiada, añadida u omitida "
        "cambia el sentido (una cifra, una negación, un matiz, de quién o de qué se habla); con "
        "motivo OUT_OF_CONTEXT cuando las palabras son exactas pero la oración les da un sentido "
        "que la frase completa no tiene; con motivo WRONG_SPEAKER cuando las dijo otra persona. "
        "Responda NOT_FOUND cuando las transcripciones no contienen la cita. Cite las palabras de "
        "la transcripción en que se basa.",
    },
}
LANG_NAMES = {"en": {"en": "English", "es": "Spanish"}, "es": {"en": "inglés", "es": "español"}}


def model_note(quotes: list[dict], lang: str) -> str:
    m = NOTE.get(lang, NOTE["en"])
    ln = LANG_NAMES.get(lang, LANG_NAMES["en"])
    lines = [m["head"].format(n=len(quotes))]
    for i, q in enumerate(quotes, 1):
        who = q.get("person") or q.get("label") or "?"
        args = {"i": i, "quote": q.get("quote", ""), "speaker": q.get("speaker") or "?",
                "name": q.get("name") or "", "ts": q.get("timestamp") or "?", "who": who,
                "said": q.get("said") or "", "diff": q.get("diff_text") or "",
                "context": q.get("context") or "",
                "qlang": ln.get(q.get("language") or "", q.get("language") or "?"),
                "tlang": ln.get(q.get("transcript_language") or "",
                                q.get("transcript_language") or "?")}  # fmt: skip
        st = q["status"]
        if st in ("near", "context", "translated"):
            lines.append(m[st].format(**args))
        elif st == "verbatim":
            lines.append(f"Quote {i}: “{args['quote']}” — " + MSG["en"]["verbatim"].format(
                person=who, ts=args["ts"], name=args["name"]))  # fmt: skip
        elif st == "wrong_speaker":
            lines.append(f"Quote {i}: “{args['quote']}” — said word for word by {who} "
                         f"({args['name']}, {args['ts']}), not by {args['speaker']}.")  # fmt: skip
    lines.append(m["rules"])
    return "\n".join(lines)


def model_reason(unit, verdict: str, reason: str) -> str:
    """The reason code of a model-checked quote."""
    statuses = {q.get("status") for q in (getattr(unit, "quote", None) or [])}
    if verdict == "SUPPORTED":
        return "NONE"
    if verdict in ("CONTRADICTED", "PARTIALLY_SUPPORTED"):
        if reason in QUOTE_REASONS:
            return reason
        return "OUT_OF_CONTEXT" if statuses == {"context"} else "MISQUOTED"
    if verdict == "NOT_FOUND":
        return "NOT_IN_TRANSCRIPT"
    return reason


# ---- reports ---------------------------------------------------------------------------------
def report_info(state: dict, claim_hash: str) -> list[dict] | None:
    """A statement's quotes for the report (without the evidence blocks)."""
    qs = (state.get("quotes") or {}).get(claim_hash)
    if not qs:
        return None
    return [{k: v for k, v in q.items() if k not in ("blocks", "line_offset")} for q in qs]
