"""Look a statement's figures up in tables and compute in code.

The model's extraction (`Extraction`) says what each figure is: indicator, geography, period,
breakdown (sex, age…), the value as written, its unit and scale, and the measure: a level, a
change (absolute: points, persons, euros), a percent change, or a ratio, against a base (the same
figure a year earlier, another region…). Each figure is matched to the records of the tables
(`Table.records`): every named part must match a label of the row, a header of the column or the
table's own words (title, file, units); a period must be the same period. Among the records that
match, those whose other labels are totals ("Total", "Ambos sexos", "España") win; when one value
remains the cell is found unambiguously. Values are intervals (a cell written `11,2` is
11.15–11.25; a statement's `0,9` is 0.85–0.95), so the stated rounding is the tolerance and
differences of rounded cells are not over-precise.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from texclaim.tables import labels, numbers
from texclaim.tables.table import Record, Table


class Spec(BaseModel):
    indicator: str | None = None
    geography: str | None = None
    period: str | None = None
    breakdown: list[str] = Field(default_factory=list)

    @field_validator("breakdown", mode="before")
    @classmethod
    def _list(cls, v):
        if v is None:
            return []
        return [v] if isinstance(v, str) else v


class FigureSpec(Spec):
    text: str = ""  # the words of the statement that give the figure
    value: str = ""  # as written: "11,2", "1,2", "-0,9"
    unit: str = ""  # "%", "pp", "points", "€", "persons", "" …
    scale: str = ""  # "mil", "millones", "thousand", "million" …
    measure: Literal["level", "change", "pct_change", "ratio"] = "level"
    direction: Literal["up", "down", "none"] | None = None
    base: Spec | None = None
    qualifier: Literal["exact", "approx", "more_than", "less_than", "at_least", "at_most"] = "exact"

    @field_validator("value", mode="before")
    @classmethod
    def _value(cls, v):
        return "" if v is None else str(v)

    @field_validator("direction", "qualifier", "measure", mode="before")
    @classmethod
    def _lower(cls, v):
        return v.lower() if isinstance(v, str) else v


class Extraction(BaseModel):
    figures: list[FigureSpec] = Field(default_factory=list)


# ---- matching -------------------------------------------------------------------------------
IND_MIN = 0.55
DIM_MIN = 0.7


@dataclass
class Match:
    record: Record
    score: float
    penalty: int
    weak_period: bool = False


def _unit(u: str) -> str:
    c = labels.fold(u or "").strip()
    if c in ("%", "por ciento", "percent", "per cent", "porcentaje", "percentage"):
        return "%"
    if any(w in c for w in ("punto", "point", "pp", "p.p")):
        return "pp"
    return c


_SOURCE_NOTE = re.compile(r"\s*(?:fuente|source|fuentes|sources|nota|note|notas|notes)\s*:", re.I)


def _ctx_cache(t: Table, cache: dict) -> tuple[str, set[str], frozenset[str]]:
    """The table's own words (file, sheet, title, units), the period they name, their tokens."""
    if id(t) not in cache:
        ctx = t.context()
        # a source note ("Fuente: INE, Encuesta de Población Activa") names no indicator
        own = " · ".join(p for p in ctx.split(" · ")
                         if not _SOURCE_NOTE.match(p))  # fmt: skip
        periods = {p for p in (labels.find_period(own),) if p}
        cache[id(t)] = (ctx, periods, labels.tokens(own))
    return cache[id(t)]


def _record_periods(r: Record) -> set[str]:
    return {p for p in (labels.period(x) for x in r.label_texts()) if p}


def _best(q: str, texts: list[str], ctx_tokens: frozenset[str]) -> float:
    """The best label for `q`; the table's title or file name counts when it holds every word."""
    s = max((labels.match(q, x) for x in texts), default=0.0)
    tq = labels.tokens(q)
    if tq and tq <= ctx_tokens:
        s = max(s, 0.75)
    return s


def _indicator(q: str, texts: list[str], ctx_tokens: frozenset[str]) -> float:
    """An indicator is often only in the title or a header ("Tasa de paro por comunidad"), and a
    statement's indicator may carry a group ("tasa de paro femenina"): most of its words found
    among the row's labels and the table's words is enough."""
    s = _best(q, texts, ctx_tokens)
    if s >= IND_MIN:
        return s
    tq = labels.tokens(q)
    if not tq:
        return 0.0
    pool = set(ctx_tokens).union(*(labels.tokens(x) for x in texts))
    cover = len(tq & pool) / len(tq)
    return 0.4 + 0.3 * cover if cover >= 0.6 else 0.0


def match_spec(spec: Spec, tables: list[Table], cache: dict | None = None) -> list[Match]:
    """Records that match every named part of the spec, best first."""
    cache = cache if cache is not None else {}
    want_p = labels.period(spec.period or "") or labels.find_period(spec.period or "")
    dims = [x for x in [spec.geography, *spec.breakdown] if x and x.strip()]
    out: list[Match] = []
    for t in tables:
        _ctx, ctx_periods, ctx_tokens = _ctx_cache(t, cache)
        for r in t.records():
            texts = r.label_texts()
            score = 0.0
            ok = True
            used: list[str] = []
            if spec.indicator:
                s = _indicator(spec.indicator, texts, ctx_tokens)
                if not s:
                    continue
                score += s
                used.append(spec.indicator)
            for d in dims:
                s = _best(d, texts, ctx_tokens)
                if s < DIM_MIN:
                    ok = False
                    break
                score += s
                used.append(d)
            if not ok:
                continue
            weak = False
            if want_p:
                have = _record_periods(r)
                if want_p in have:
                    score += 1.0
                elif not have and (not ctx_periods or want_p in ctx_periods):
                    weak = not ctx_periods
                    score += 0.6 if weak else 0.9
                else:
                    continue
            penalty = 0
            for x in texts:
                if labels.period(x) and want_p:
                    continue
                if any(labels.match(q, x) >= IND_MIN for q in used) or labels.is_total(x):
                    continue
                penalty += 1
            out.append(Match(r, score, penalty, weak))
    out.sort(key=lambda m: (m.penalty, -round(m.score, 6), m.record.table.source, m.record.row,
                            m.record.col))  # fmt: skip
    return out


@dataclass
class Resolved:
    status: str  # found | ambiguous | none
    record: Record | None = None
    candidates: list[Record] = field(default_factory=list)
    tied: list[Record] = field(default_factory=list)  # the equally good rows when ambiguous


def resolve(spec: Spec, tables: list[Table], cache: dict | None = None) -> Resolved:
    ms = match_spec(spec, tables, cache)
    if not ms:
        return Resolved("none")
    top = ms[0]
    tied = [m for m in ms if m.penalty == top.penalty and abs(m.score - top.score) < 1e-6]
    vals = {round(m.record.num.value, 9) for m in tied}
    cands = [m.record for m in ms[:30]]
    if len(vals) == 1 and not any(m.weak_period for m in tied):
        return Resolved("found", top.record, cands)
    return Resolved("ambiguous", None, cands, [m.record for m in tied])


# ---- intervals ------------------------------------------------------------------------------
def _cell_interval(r: Record, factor: float) -> tuple[float, float]:
    d = r.num.half_unit if r.num.decimals <= 3 else 0.0
    return ((r.num.value - d) * factor, (r.num.value + d) * factor)


def _div(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float] | None:
    if b[0] <= 0 <= b[1]:
        return None
    qs = [a[0] / b[0], a[0] / b[1], a[1] / b[0], a[1] / b[1]]
    return (min(qs), max(qs))


def _overlap(a: tuple[float, float], b: tuple[float, float], eps: float = 1e-9) -> bool:
    return a[0] <= b[1] + eps and b[0] <= a[1] + eps


# ---- the check ------------------------------------------------------------------------------
@dataclass
class FigureResult:
    spec: FigureSpec
    status: str  # ok | wrong | ambiguous | none | unparsed
    cells: list[Record] = field(default_factory=list)
    candidates: list[Record] = field(default_factory=list)
    computed: float | None = None
    computed_range: tuple[float, float] | None = None
    stated: float | None = None
    stated_range: tuple[float, float] | None = None
    kind: str = "level"  # level | abs_change | pct_change | ratio
    note: str = ""  # an assumption made (the base period, the table's units)
    why: str = ""  # direction | pp_vs_percent | percent_vs_pp | value
    alt: float | None = None  # the other reading (points for percent, percent for points)

    def to_json(self) -> dict:
        return {
            "text": self.spec.text, "value": self.spec.value, "unit": self.spec.unit,
            "measure": self.kind, "status": self.status, "stated": self.stated,
            "computed": self.computed, "note": self.note, "why": self.why, "alt": self.alt,
            "cells": [cell_json(r) for r in self.cells],
            "spec": self.spec.model_dump(exclude_none=True),
        }  # fmt: skip


def cell_json(r: Record) -> dict:
    return {"source": r.table.source, "sheet": r.table.sheet, "cell": r.ref,
            "value": r.table.text(r.row, r.col), "labels": r.label_texts()}  # fmt: skip


@dataclass
class Outcome:
    status: str  # resolved | ambiguous | none | no_figures
    verdict: str | None = None  # SUPPORTED | CONTRADICTED when resolved
    figures: list[FigureResult] = field(default_factory=list)

    @property
    def candidates(self) -> list[Record]:
        seen: dict[tuple, Record] = {}
        for f in self.figures:
            for r in f.cells + f.candidates:
                seen.setdefault((r.table.source, r.table.sheet, r.row, r.col), r)
        return list(seen.values())


def _merged(f: FigureSpec, base: Spec | None) -> Spec:
    d = Spec(indicator=f.indicator, geography=f.geography, period=f.period,
             breakdown=list(f.breakdown))  # fmt: skip
    if base is None:
        return d
    for k in ("indicator", "geography", "period"):
        v = getattr(base, k)
        if v and v.strip():
            setattr(d, k, v)
    if base.breakdown:
        d.breakdown = list(base.breakdown)
    return d


def _same(a: Spec, b: Spec) -> bool:
    return (labels.canon(a.indicator or ""), labels.canon(a.geography or ""),
            labels.period(a.period or "") or a.period, sorted(map(labels.canon, a.breakdown))) == (
        labels.canon(b.indicator or ""), labels.canon(b.geography or ""),
        labels.period(b.period or "") or b.period,
        sorted(map(labels.canon, b.breakdown)))  # fmt: skip


def _canon_period(p: str | None) -> str | None:
    return (labels.period(p) or labels.find_period(p)) if p and p.strip() else None


def _align_periods(f: FigureSpec) -> FigureSpec:
    """A change's two periods at the same grain: 'cuarto trimestre de 2024' against '2023' means
    2023Q4; a base period that names no period ('el año anterior') is left to the default."""
    if f.base is not None and len(f.base.breakdown) == 2 and not f.breakdown:
        # "the gap between women and men": the first group against the second
        f = f.model_copy(deep=True)
        f.breakdown, f.base.breakdown = [f.base.breakdown[0]], [f.base.breakdown[1]]
    if f.base is None or not f.base.period:
        return f
    p, bp = _canon_period(f.period), _canon_period(f.base.period)
    if p and p == bp:  # the base period given as the figure's own: the figure's is unknown
        f = f.model_copy(deep=True)
        f.period, f.base.period = None, bp
        return f
    if bp is None:
        f = f.model_copy(deep=True)
        f.base.period = None
        return f
    if p and len(p) > 4 and len(bp) == 4:
        bp = bp + p[4:]
    elif p and len(p) == 4 and len(bp) > 4:
        p = p + bp[4:]
    f = f.model_copy(deep=True)
    f.period, f.base.period = p or f.period, bp
    return f


_FROM_TO = r"(?:\bdel?|\bfrom)\s+[\d.,]+\s*(?:%|por ciento|per ?cent)?\s+(?:\bal?|\bto)\s+"


def _end_of_move(f: FigureSpec) -> bool:
    """A change whose stated value is the end of "del 10,53 % al 9,48 %" / "from 17.9% to 16.6%":
    a level (the value it ended at), not the size of the change. Models extract it as a change
    with that value (evals/docs, phase 29), which compared the end level with the change."""
    if f.measure == "level" or not f.value:
        return False
    text = " ".join((f.text or "").split())
    return re.search(_FROM_TO + re.escape(f.value.strip()) + r"(?![\d,.]*\d)", text) is not None


def check_figure(f: FigureSpec, tables: list[Table], language: str, cache: dict) -> FigureResult:
    f = _align_periods(f)
    if _end_of_move(f):
        f = f.model_copy(update={"measure": "level", "direction": None, "base": None})
    num = numbers.parse(f.value, None, language)
    if num is None:
        return FigureResult(f, "unparsed")
    unit = _unit(f.unit) or ("%" if num.percent else "")
    if f.measure == "level":
        kind = "level"
    elif f.measure == "ratio":
        kind = "ratio"
    elif unit == "%":
        kind = "pct_change"  # "fell 0.9%": a relative change, whatever the indicator
    elif unit == "pp":
        kind = "abs_change"
    else:
        kind = "pct_change" if f.measure == "pct_change" else "abs_change"
    res = FigureResult(f, "none", kind=kind)
    s_scale = numbers.scale_of(f.scale)
    d_s = num.half_unit
    if f.qualifier == "approx":
        d_s = max(d_s, 0.03 * abs(num.value), 10 ** (-num.decimals))
    sv = num.value
    if kind != "level" and f.direction == "down" and sv > 0:
        sv = -sv
    res.stated = sv * s_scale
    res.stated_range = ((sv - d_s) * s_scale, (sv + d_s) * s_scale)
    target = resolve(_merged(f, None), tables, cache)
    if target.status == "ambiguous" and kind == "level" and f.qualifier == "exact":
        # the statement does not say which row (its period or group): the one row whose value
        # it gives is the one it means
        fits = []
        for r in target.tied:
            factor, _n = _level_factor(r, res.stated, s_scale != 1.0, unit)
            if factor is not None and _overlap(_cell_interval(r, factor), res.stated_range):
                fits.append(r)
        if len(fits) == 1:
            target = Resolved("found", fits[0], target.candidates)
            res.note = f"chosen by its value among {len(target.candidates)} rows"
    if target.status != "found":
        res.status, res.candidates = target.status, target.candidates
        return res
    t = target.record
    if kind == "level":
        res.cells = [t]
        factor, note = _level_factor(t, sv * s_scale, s_scale != 1.0, unit)
        if factor is None:
            res.status, res.candidates = "ambiguous", target.candidates
            res.note = note
            return res
        res.note = "; ".join(x for x in (res.note, note) if x)
        rng = _cell_interval(t, factor)
        res.computed, res.computed_range = t.num.value * factor, rng
        res.status = "ok" if _qualified(f.qualifier, rng, res.stated_range) else "wrong"
        if res.status == "wrong" and not res.note and t.table.scale() not in (None, 1.0):
            raw = _cell_interval(t, 1.0)  # the table's own units ("3.450,2" thousands)
            if _overlap(raw, res.stated_range):
                res.status, res.note = "ok", "in the table's units"
        return res
    base_spec = f.base
    merged = _merged(f, base_spec)
    if base_spec is None or _same(merged, _merged(f, None)):
        if kind == "ratio":
            res.status = "none"
            return res
        prev = labels.shift(labels.period(f.period or "") or labels.find_period(f.period or ""))
        if not prev:
            res.status = "none"
            return res
        merged.period = prev
        res.note = "base: the same period a year earlier"
    base = resolve(merged, tables, cache)
    if base.status != "found":
        res.status = base.status
        res.cells = [t]
        res.candidates = target.candidates + base.candidates
        return res
    b = base.record
    if b is t or (b.table is t.table and b.row == t.row and b.col == t.col):
        # a change against itself: the statement's two terms were not told apart
        res.status, res.candidates = "ambiguous", target.candidates
        return res
    res.cells = [t, b]
    ti, bi = _cell_interval(t, 1.0), _cell_interval(b, 1.0)
    if kind == "abs_change":
        ts = t.table.scale()
        factor = ts if ts and ts != 1.0 else 1.0
        d = abs(t.num.value - b.num.value)
        if s_scale == 1.0 and factor != 1.0 and d and sv:  # "rose 120,5": the table's own units
            near = abs(math.log(abs(sv) / d)) <= abs(math.log(abs(sv) / (d * factor)))
            factor = 1.0 if near else factor
        elif s_scale != 1.0 and not ts and d:  # "1,2 millones más", the table's units unknown
            fits = [f for f in (1.0, 1e3, 1e6, 1e9) if 0.5 <= abs(sv * s_scale) / (d * f) <= 2.0]
            factor = fits[0] if len(fits) == 1 else 1.0
        ti, bi = _cell_interval(t, factor), _cell_interval(b, factor)
        rng = (ti[0] - bi[1], ti[1] - bi[0])
        comp = (t.num.value - b.num.value) * factor
        if factor != 1.0:
            res.note = "in the table's units × " + numbers.fmt(factor)
        alt_r = _div(ti, bi)
        res.alt = (t.num.value / b.num.value - 1) * 100 if b.num.value else None
        alt_rng = None if alt_r is None else ((alt_r[0] - 1) * 100, (alt_r[1] - 1) * 100)
    elif kind == "pct_change":
        q = _div(ti, bi)
        if q is None or not b.num.value:
            res.status = "none"
            return res
        rng = ((q[0] - 1) * 100, (q[1] - 1) * 100)
        comp = (t.num.value / b.num.value - 1) * 100
        res.alt = t.num.value - b.num.value
        alt_rng = (ti[0] - bi[1], ti[1] - bi[0])
    else:
        q = _div(ti, bi)
        if q is None:
            res.status = "none"
            return res
        rng, comp, alt_rng = q, t.num.value / b.num.value, None
    res.computed, res.computed_range = comp, rng
    stated = res.stated_range
    if f.direction in (None, "none") and kind != "ratio" and sv >= 0:
        rng_abs = (0.0 if rng[0] <= 0 <= rng[1] else min(abs(rng[0]), abs(rng[1])),
                   max(abs(rng[0]), abs(rng[1])))  # fmt: skip
        ok = _qualified(f.qualifier, rng_abs, stated)
    else:
        ok = _qualified(f.qualifier, rng, stated)
    res.status = "ok" if ok else "wrong"
    if not ok:
        if f.direction in ("up", "down") and (rng[0] > 0 or rng[1] < 0) and (
                (rng[0] > 0) != (f.direction == "up")):  # fmt: skip
            res.why = "direction"
        elif alt_rng is not None and kind in ("abs_change", "pct_change"):
            alt_ok = _overlap(alt_rng, stated) or (
                f.direction in (None, "none") and _overlap((-alt_rng[1], -alt_rng[0]), stated)
            )
            if alt_ok and unit in ("%", "pp"):
                res.why = "percent_vs_pp" if kind == "pct_change" else "pp_vs_percent"
            else:
                res.why = "value"
        else:
            res.why = "value"
    return res


def _level_factor(
    r: Record, stated_abs: float, scaled: bool, unit: str
) -> tuple[float | None, str]:
    """How to read the cell in the statement's units: the table's scale ("miles") when the
    statement gives one; when the table does not say, the one power of a thousand that puts
    the two within a factor of two (else unknown)."""
    ts = r.table.scale()
    if scaled:
        if ts:
            return ts, ""
        fits = [f for f in (1.0, 1e3, 1e6, 1e9)
                if r.num.value and 0.5 <= stated_abs / (r.num.value * f) <= 2.0]  # fmt: skip
        if len(fits) == 1:
            return fits[0], "the table's units were taken as " + {1.0: "units", 1e3: "thousands",
                                                                1e6: "millions", 1e9: "billions"}[
                fits[0]]  # fmt: skip
        return None, "the table does not give its units"
    if unit == "%" and abs(r.num.value) <= 1.0 and abs(stated_abs) > 1.0 and not r.num.percent:
        if not any(x.endswith("%") for x in r.label_texts()):
            return 100.0, "the table gives fractions; read as percent"
    if ts and ts != 1.0 and not scaled:
        return ts, ""  # "3.450.200 parados" against a table in thousands
    return 1.0, ""


def _qualified(q: str, value: tuple[float, float], stated: tuple[float, float]) -> bool:
    """A bound ("more than 8 million") is the stated number itself, not its rounding."""
    mid = (stated[0] + stated[1]) / 2
    if q == "more_than":
        return value[1] > mid
    if q == "at_least":
        return value[1] >= mid
    if q == "less_than":
        return value[0] < mid
    if q == "at_most":
        return value[0] <= mid
    return _overlap(value, stated)


def check(ex: Extraction, tables: list[Table], language: str = "en") -> Outcome:
    """Every figure of the statement against the tables. `resolved` when each figure was found
    (or one found figure is wrong); `ambiguous` when some figure matches several rows; `none`
    when no table has the figures."""
    figs = [f for f in ex.figures if (f.value or "").strip()]
    if not figs or not tables:
        return Outcome("no_figures" if not figs else "none")
    cache: dict = {}
    results = [check_figure(f, tables, language, cache) for f in figs]
    # a figure without a period takes the one its sentence's other figures were found in
    known = sorted({p for r in results if r.status in ("ok", "wrong") and r.kind == "level"
                    and not r.spec.period for c in r.cells for p in _record_periods(c)}
                   | {labels.period(r.spec.period or "") or "" for r in results
                      if r.status in ("ok", "wrong") and r.spec.period} - {""})  # fmt: skip
    for i, r in enumerate(results):
        if r.status not in ("ambiguous", "none") or r.spec.period or not known:
            continue
        spec = r.spec.model_copy(deep=True)
        if len(known) == 1:
            spec.period = known[0]
        elif len(known) == 2 and r.kind != "level" and spec.base is None:
            spec.period, spec.base = known[1], Spec(period=known[0])
        else:
            continue
        again = check_figure(spec, tables, language, cache)
        if again.status in ("ok", "wrong"):
            again.note = "; ".join(x for x in (again.note, "period from the sentence's other "
                                               "figures") if x)  # fmt: skip
            results[i] = again
    # a change without a period ("in the last year"): the table's latest period and the year before
    for i, r in enumerate(results):
        if r.status != "ambiguous" or r.spec.period or r.kind == "level" or not r.candidates:
            continue
        best = r.candidates[0].table  # the best-matching table's periods, not another table's
        found = sorted({p for c in r.candidates if c.table is best for p in _record_periods(c)})
        if not found:
            continue
        spec = r.spec.model_copy(deep=True)
        spec.period = found[-1]
        base = spec.base.model_copy() if spec.base is not None else Spec()
        if base.period:  # "since 2023": the latest period after it
            if _canon_period(base.period) == found[-1]:
                continue
        elif not (base.geography or base.breakdown or base.indicator):
            base.period = labels.shift(found[-1])
        spec.base = base
        again = check_figure(spec, tables, language, cache)
        if again.status in ("ok", "wrong"):
            again.note = "; ".join(x for x in (again.note, "the table's latest period") if x)
            results[i] = again
    out = Outcome("none", None, results)
    if any(r.status == "wrong" for r in results):
        out.status, out.verdict = "resolved", "CONTRADICTED"
    elif results and all(r.status == "ok" for r in results):
        out.status, out.verdict = "resolved", "SUPPORTED"
    elif any(r.status == "ambiguous" or (r.status == "none" and r.candidates) for r in results):
        out.status = "ambiguous"
    elif any(r.status == "ok" for r in results):
        out.status = "ambiguous"  # part found: the model decides the rest with these rows
    return out
