"""Table lookups inside a check: which tables a unit has, the lookup, and what it becomes.

- A cited table file, a linked one or the reference document (`--against`): the tables stored
  with its text (`source_tables`, by text fingerprint).
- A folder (`@corpus`): the table documents among the chosen passages, plus the ones whose file
  name, title or labels share most words with the statement (`corpus_tables`, at planning time,
  so the unit key holds them).
- The manuscript's own tables (`@tab:N`, texclaim.tables.manuscript).

`attempt` extracts the statement's figures (one cached model call) and looks them up. Found
unambiguously: a finished result with origin `table` (no verifier call). Several rows possible:
the rows as evidence blocks and a note for the model. Nothing matched: the usual check (rows as
text)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from texclaim.tables import labels, numbers
from texclaim.tables.extract import extract
from texclaim.tables.lookup import FigureResult, Outcome, check
from texclaim.tables.table import Record, Table

MAX_ROWS = 40  # candidate rows shown to the model
_SKIP_TYPES = {"opinion", "quote", "definition", "procedure", "obligation"}


@dataclass
class UnitTables:
    tables: list[Table] = field(default_factory=list)
    docs: dict[int, dict] = field(default_factory=dict)  # id(table) -> provenance
    texts: dict[int, str] = field(default_factory=dict)  # id(table) -> its source's full text

    def add(self, items: list[dict], doc: dict, text: str = "") -> None:
        for d in items:
            t = Table.from_json(d)
            self.tables.append(t)
            self.docs[id(t)] = doc
            self.texts[id(t)] = text

    def __bool__(self) -> bool:
        return bool(self.tables)


def wants(unit) -> bool:
    """A statement with a figure in it, of a kind a table can settle."""
    if not re.search(r"\d", unit.text_norm or ""):
        return False
    kind = unit.claim_kind or unit.claim_type
    return kind not in _SKIP_TYPES


def unit_tables(conn, unit) -> UnitTables:
    out = UnitTables()
    if unit.bib_key == "@corpus":
        for _ref, doc, items in getattr(unit, "corpus_tables", None) or []:
            out.add(items, doc)
        return out
    from texclaim.db.source_store import source_tables

    items = source_tables(conn, unit.text_sha256)
    if not items:
        return out
    text = "\n\n".join(r[0] for r in conn.execute(
        "SELECT text FROM source_pages WHERE text_sha256=? ORDER BY page_index",
        (unit.text_sha256,)))  # fmt: skip
    name = unit.source_version or items[0].get("source") or unit.bib_key
    from texclaim.tables import is_table_key

    doc = {"ref": name, "path": name, "table": True}
    if is_table_key(unit.bib_key):
        doc["manuscript"] = True
    out.add(items, doc, text)
    return out


def has_tables(conn, text_sha256: str | None) -> bool:
    from texclaim.db.source_store import source_tables

    return bool(source_tables(conn, text_sha256))


# ---- folders ----------------------------------------------------------------------------------
def corpus_tables(lib, statement: str, picked_refs: list[str], limit: int = 6) -> list[tuple]:
    """The folder's table documents a statement may be about: those among its passages, then
    those sharing the most words with it (file name, title, headers and labels). Returns (ref,
    provenance, tables JSON, text fingerprint) in a stable order."""
    docs = lib.table_docs()
    if not docs:
        return []
    want = labels.tokens(statement)
    scored = []
    for ref, row, f in docs:
        items = f.corpus.tables(row["doc_id"])
        if not items:
            continue
        words: set[str] = set(labels.tokens(f"{ref} {row['title'] or ''}"))
        for d in items:
            t = Table.from_json(d)
            words |= labels.tokens(t.context())
            lay = t.layout()
            for vals in lay["heads"].values():
                words |= labels.tokens(" ".join(vals))
            for r in lay["data"][:400]:
                for c in lay["label_cols"]:
                    words |= labels.tokens(t.text(r, c))
        overlap = len(want & words)
        scored.append((ref in picked_refs, overlap, ref, row, f, items))
    scored.sort(key=lambda x: (not x[0], -x[1], x[2]))
    out = []
    for picked, overlap, ref, row, f, items in scored:
        if not picked and overlap < 2:
            continue
        m = lib.metas.get(ref)
        doc = {"folder": f.path, "path": row["path"], "ref": ref,
               "file_sha256": row["file_sha256"], "date": (m.date if m else "") or None,
               "title": row["title"] or None, "indexed_at": row["indexed_at"],
               "table": True}  # fmt: skip
        out.append((ref, doc, items, row["text_sha256"]))
        if len(out) >= limit:
            break
    return out


# ---- the attempt ------------------------------------------------------------------------------
@dataclass
class Attempt:
    record: object = None  # texclaim.verifier.engine.Record when decided in code
    blocks: list = field(default_factory=list)  # candidate rows for the model
    note: str = ""  # TABLE LOOKUP note for the model
    info: dict | None = None  # stored as the result's table_json
    cost: float = 0.0
    calls: int = 0


def context_for(unit) -> str:
    parts = [unit.section_path or "", unit.prev_norm or ""]
    return " · ".join(p for p in parts if p)[:600]


async def attempt(unit, conn, verifier, cache, report_language: str = "en",
                  manuscript_language: str = "en") -> Attempt:  # fmt: skip
    """Look the statement's figures up. Never raises for a table problem: the usual check runs."""
    ut = unit_tables(conn, unit)
    if not ut or not wants(unit):
        return Attempt()
    statement = re.sub(r"\s*\[@[^\]]*\]", "", unit.text_norm or "").strip()
    ex, cost, calls, how = await extract(statement, context_for(unit), manuscript_language,
                                         verifier, cache)  # fmt: skip
    if ex is None:
        return Attempt(info={"status": "extraction_failed"}, cost=cost, calls=calls)
    out = check(ex, ut.tables, manuscript_language)
    info = {
        "status": out.status,
        "verdict": out.verdict,
        "extraction": how,
        "figures": [f.to_json() for f in out.figures],
    }
    for f, fj in zip(out.figures, info["figures"], strict=True):
        for r, cj in zip(f.cells, fj["cells"], strict=True):
            cj["doc"] = ut.docs.get(id(r.table))
            cj["what"] = what(r)
    res = Attempt(info=info, cost=cost, calls=calls)
    if out.status == "resolved":
        res.record = _record(unit, out, ut, report_language, cost)
    elif out.status == "ambiguous":
        res.blocks = candidate_blocks(out.candidates, ut)
        res.note = model_note(out, report_language)
        info["candidates"] = [r.ref for r in out.candidates[:MAX_ROWS]]
    return res


def candidate_blocks(cands: list[Record], ut: UnitTables) -> list:
    from texclaim.verifier.evidence import Block

    by_table: dict[int, list[Record]] = {}
    order: list[Table] = []
    for r in cands[:MAX_ROWS]:
        if id(r.table) not in by_table:
            order.append(r.table)
        by_table.setdefault(id(r.table), []).append(r)
    blocks = []
    for i, t in enumerate(order, 1):
        rows = list(dict.fromkeys(r.row for r in by_table[id(t)]))
        lines = [x for x in [t.title, t.header_line()] if x]
        lines += [Record(t, r, 0, None, [], []).row_text() for r in rows]  # type: ignore[arg-type]
        if t.notes:
            lines.append(t.notes)
        text = "\n".join(lines)
        doc = dict(ut.docs.get(id(t)) or {"ref": t.source, "path": t.source, "table": True})
        b = Block(f"T{i}", f"[[T{i} · {doc.get('ref') or t.source} · {t.sheet}]]", text, 1, None,
                  [(0, len(text), 0)])  # fmt: skip
        b.doc = {**doc, "table": True}
        b.doc_pages = ([0], {1: t.sheet}, [1])
        blocks.append(b)
    return blocks


NOTE = (
    "TABLE LOOKUP: the figures of this statement match several rows of the tables in blocks "
    "T1... (shown first). Decide which row the statement means from its place, period and "
    "group; when the statement does not say, the total row is meant. Compute differences, "
    "percentage points and percent changes exactly from the cells: a value outside the "
    "statement's rounding is CONTRADICTED; a change in percentage points written as percent (or "
    "the reverse) is CONTRADICTED. What the statement states: {figs}"
)


def model_note(out: Outcome, language: str) -> str:
    figs = "; ".join(
        f"{f.spec.text or f.spec.value} = {f.spec.indicator or '?'}, {f.spec.geography or '-'}, "
        f"{f.spec.period or '-'}" + (f", {', '.join(f.spec.breakdown)}" if f.spec.breakdown else "")
        + (f" ({f.kind}, {f.spec.direction})" if f.kind != "level" else "")
        for f in out.figures
    )  # fmt: skip
    return NOTE.format(figs=figs)


# ---- a result decided in code --------------------------------------------------------------------
MSG = {
    "en": {
        "level": "{cell} gives {got} for {what}; the statement says {said}.",
        "change": "{what}: {calc} = {got}; the statement says {said}.",
        "direction": "{what}: from {b} to {t} it {real}; the statement says it {said}.",
        "pp": "{said} % is a percent change, but from {b} to {t} the change is {pp} percentage "
        "points (a {pct} % change): percentage points were written as percent.",
        "pct": "{said} points is a change in percentage points, but from {b} to {t} the change "
        "is {pp} points ({pct} %): a percent change was written as points.",
        "rose": "rose", "fell": "fell", "points": "points", "ok": "matches",
        "not_ok": "does not match", "lookup": "Table lookup", "stated": "stated",
        "within": "within the statement's rounding", "found": "found",
        "unresolved": "{n} other figure(s) of the statement could not be looked up.",
        "abs_change": "change", "pct_change": "percent change", "ratio": "ratio",
        "level_w": "value",
    },
    "es": {
        "level": "{cell} da {got} para {what}; la oración dice {said}.",
        "change": "{what}: {calc} = {got}; la oración dice {said}.",
        "direction": "{what}: de {b} a {t} {real}; la oración dice que {said}.",
        "pp": "Un {said} % es una variación relativa, pero de {b} a {t} la variación es de {pp} "
        "puntos porcentuales (un {pct} %): se escribieron puntos porcentuales como porcentaje.",
        "pct": "{said} puntos es una variación en puntos porcentuales, pero de {b} a {t} la "
        "variación es de {pp} puntos ({pct} %): se escribió una variación relativa como puntos.",
        "rose": "subió", "fell": "bajó", "points": "puntos", "ok": "coincide",
        "not_ok": "no coincide", "lookup": "Búsqueda en tabla", "stated": "dice",
        "within": "dentro del redondeo de la oración", "found": "encontrado",
        "unresolved": "{n} cifra(s) más de la oración no se pudieron buscar.",
        "abs_change": "variación", "pct_change": "variación relativa", "ratio": "cociente",
        "level_w": "valor",
    },
}  # fmt: skip


def _where(r: Record) -> str:
    return f"{r.ref} ({r.table.source})" if r.table.source not in r.ref else r.ref


def _f(v: float | None, lang: str, decimals: int = 1) -> str:
    if v is None:
        return "?"
    return numbers.fmt(round(v, decimals), lang, decimals)


_INVERTED = re.compile(r"^(.+?),\s*((?:Comunidad|Comunitat|Regi[oó]n|Principado|Ciudad Aut[oó]noma|"
                       r"Islas|Illes)(?: de| del)?)$")  # fmt: skip


def label(s: str) -> str:
    """A label as a reader writes it: '13 Madrid, Comunidad de' -> 'Comunidad de Madrid'."""
    s = re.sub(r"^\s*\d{1,3}\s+(?=\D)", "", s.strip())
    m = _INVERTED.match(s)
    return f"{m.group(2)} {m.group(1)}" if m else s


def what(r: Record) -> str:
    """The cell's labels, without codes and without a bare 'Total' value header."""
    col = {labels.fold(c) for c in r.col_labels if c}
    parts = [label(x) for x in r.label_texts()
             if not (labels.fold(x) == "total" and labels.fold(x) in col)]  # fmt: skip
    return " · ".join(p for p in parts if p) or r.ref


def value(r: Record, lang: str) -> str:
    """The cell as the table shows it; numbers stored as numbers (XLSX, PC-Axis) in the report's
    language."""
    if [r.row, r.col] in r.table.machine or (r.row, r.col) in r.table.machine:
        return numbers.fmt(r.num.value, lang, r.num.decimals) + ("%" if r.num.percent else "")
    return r.table.text(r.row, r.col)


def _decimals(f: FigureResult) -> int:
    n = numbers.parse(f.spec.value, None, "es" if "," in f.spec.value else "en")
    d = n.decimals if n else 1
    return max(d, max((c.num.decimals for c in f.cells), default=0) if f.kind == "level" else d)


def explain(f: FigureResult, lang: str) -> tuple[str, str]:
    """(what is wrong or how it was found, what the table says) for one figure."""
    m = MSG.get(lang, MSG["en"])
    d = _decimals(f)
    said = (f.spec.text or f.spec.value).strip()
    t = f.cells[0]
    tw, tv = what(t), value(t, lang)
    says = f"{tw}: {tv} ({t.ref})"
    if f.kind == "level":
        return m["level"].format(cell=_where(t), got=tv, what=tw, said=said), says
    b = f.cells[1]
    bw, bv = what(b), value(b, lang)
    says += f"; {bw}: {bv} ({b.ref})"
    if f.why == "direction":
        real = m["rose"] if (f.computed or 0) > 0 else m["fell"]
        said_dir = m["fell"] if real == m["rose"] else m["rose"]
        return m["direction"].format(what=tw, b=bv, t=tv, real=real, said=said_dir), says
    if f.why in ("percent_vs_pp", "pp_vs_percent"):
        pp = f.computed if f.kind == "abs_change" else f.alt
        pct = f.alt if f.kind == "abs_change" else f.computed
        key = "pp" if f.why == "percent_vs_pp" else "pct"
        return m[key].format(said=numbers.fmt(abs(f.stated or 0), lang, d), b=bv, t=tv,
                             pp=_f(abs(pp or 0), lang, 2), pct=_f(pct, lang, 1)), says  # fmt: skip
    if abs(f.computed or 0) >= 1000:
        d = 0
    tr, br = t.ref.split("!")[-1], b.ref.split("!")[-1]
    if f.kind == "abs_change":
        calc, got = f"{tv} ({tr}) − {bv} ({br})", _f(f.computed, lang, d)
        raw = t.num.value - b.num.value
        if raw and f.computed and abs(f.computed / raw - 1) > 0.01:
            calc = f"({calc}) × {numbers.fmt(round(f.computed / raw), lang, 0)}"
    elif f.kind == "pct_change":
        calc, got = f"({tv} ({tr}) / {bv} ({br}) − 1) × 100", _f(f.computed, lang, d) + " %"
    else:
        calc, got = f"{tv} ({tr}) / {bv} ({br})", _f(f.computed, lang, max(d, 2))
    return m["change"].format(what=f"{tw} / {bw}", calc=calc, got=got, said=said), says


def _fix(statement: str, f: FigureResult, lang: str) -> str | None:
    """The statement with the figure corrected, when its value is written once."""
    v = f.spec.value.strip()
    if not v or statement.count(v) != 1:
        return None
    d = _decimals(f)
    if f.why == "percent_vs_pp":
        word = "puntos porcentuales" if lang == "es" else "percentage points"
        new = re.sub(re.escape(v) + r"\s*(?:%|por ciento|percent)", f"{v} {word}", statement,
                     count=1)  # fmt: skip
        return new if new != statement else None
    if f.why == "pp_vs_percent":
        return None
    if f.computed is None:
        return None
    if f.why == "direction":
        return None
    val = abs(f.computed) if f.kind != "level" else f.computed
    s_scale = numbers.scale_of(f.spec.scale)
    val = val / s_scale if s_scale != 1.0 else val
    return statement.replace(v, numbers.fmt(round(val, d), lang, d), 1)


def _quotes(out: Outcome, ut: UnitTables) -> list[dict]:
    qs = []
    seen = set()
    for f in out.figures:
        for r in f.cells:
            key = (id(r.table), r.row, r.col)
            if key in seen:
                continue
            seen.add(key)
            doc = ut.docs.get(id(r.table)) or {"ref": r.table.source, "path": r.table.source,
                                               "table": True}  # fmt: skip
            text = f"{' · '.join(r.label_texts())}: {r.table.text(r.row, r.col)}"
            full = ut.texts.get(id(r.table), "")
            i = full.find(f"{r.ref}: ")
            qs.append({
                "block_id": f"T{len(qs) + 1}", "chunk_id": None, "page": 1,
                "page_label": r.table.sheet, "cell": r.ref, "labels": r.label_texts(),
                "text": text, "score": 100.0, "char_start": max(0, i),
                "char_end": max(0, i) + len(r.ref) + 2 + len(r.table.text(r.row, r.col)),
                "doc": {**doc, "table": True},
            })  # fmt: skip
    return qs


def _record(unit, out: Outcome, ut: UnitTables, lang: str, cost: float):
    from texclaim.verifier.engine import Record as Result
    from texclaim.versions import PROMPT_VERSION

    m = MSG.get(lang, MSG["en"])
    wrong = [f for f in out.figures if f.status == "wrong"]
    okf = [f for f in out.figures if f.status == "ok"]
    other = [f for f in out.figures if f.status not in ("ok", "wrong")]
    lines = []
    for f in out.figures:
        if not f.cells:
            continue
        expl, _ = explain(f, lang)
        mark = m["ok"] if f.status == "ok" else m["not_ok"]
        kind = m["level_w"] if f.kind == "level" else m[f.kind]
        where = " · ".join(_where(c) for c in f.cells)
        detail = (expl if f.status == "wrong" else "") + (f" ({f.note})" if f.note else "")
        lines.append(f"{m['lookup']} ({kind}): {f.spec.text or f.spec.value} → {where}: {mark}. "
                     + detail)  # fmt: skip
    if other:
        lines.append(m["unresolved"].format(n=len(other)))
    statement = re.sub(r"\s*\[@[^\]]*\]", "", unit.text_norm or "").strip()
    rec = Result("table", out.verdict or "UNCHECKABLE", "NONE", "table",
                 analysis=" ".join(lines)[:2000], confidence="high",
                 prompt_version=PROMPT_VERSION, cost_usd=cost,
                 evidence=_quotes(out, ut))  # fmt: skip
    if wrong:
        parts = [explain(f, lang) for f in wrong]
        rec.what_is_wrong = " ".join(p[0] for p in parts)
        rec.what_source_says = "; ".join(p[1] for p in parts)
        fixed = unit.text_norm or ""
        for f in wrong:
            new = _fix(fixed, f, lang)
            if new:
                fixed = new
        rec.suggested_fix = fixed if fixed != (unit.text_norm or "") else None
    elif okf:
        rec.what_source_says = "; ".join(explain(f, lang)[1] for f in okf)
    rec.claim_scope = statement[:200]
    rec.citation_function = "SUPPORTS_CLAIM"
    return rec


def info_json(info: dict | None) -> str:
    return json.dumps(info, ensure_ascii=False) if info else ""
