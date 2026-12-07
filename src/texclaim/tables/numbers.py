"""Locale-aware numbers: `11,2` = `11.2`, `1.234,5` = `1234.5`, `1,234.5`, `12 %`, `€ 3.400`.

A table's decimal separator is decided once from its cells (a comma followed by one or two digits
votes for a decimal comma; a dot followed by one or two digits for a decimal point); a
semicolon-separated CSV leans to the decimal comma (INE exports). Statements use the manuscript's
language for ambiguous cases ("1.234" is 1234 in Spanish, 1.234 in English).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MISSING = {"", "..", "...", "-", "--", "—", "–", ":", "x", "n.d.", "nd", "n/a", "na", "s.d.", "*",
           "(x)", "(..)", "."}  # fmt: skip
_CURRENCY = re.compile(r"^(?:US\$|USD|EUR|GBP|[$€£])\s*|\s*(?:€|euros?|USD|EUR|GBP|[$£])$", re.I)
_PERCENT = re.compile(r"\s*(?:%|por ciento|percent|per cent)$", re.I)
_FLAGS = re.compile(r"\s*(?:\((?:[a-z]|\d)\)|[*†‡]+)$", re.I)  # (p) provisional, (e) estimate
_SPACES = re.compile(r"[\s    ']")
_SHAPE = re.compile(r"^(?:\d{1,3}(?:[.,]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?|[.,]\d+)$")


@dataclass(frozen=True)
class Num:
    value: float
    decimals: int  # digits after the decimal separator as written (the rounding tolerance)
    percent: bool = False
    currency: bool = False

    @property
    def half_unit(self) -> float:
        return 0.5 * 10 ** (-self.decimals)


def votes(cells: list[str]) -> str | None:
    """',' or '.' as the decimal separator of these cells, or None when nothing tells."""
    comma = dot = 0
    for s in cells:
        s = _SPACES.sub("", s or "")
        if re.search(r"\d,\d{1,2}%?$", s) or re.search(r"\.\d{3},\d", s):
            comma += 1
        elif re.search(r"\d\.\d{1,2}%?$", s) or re.search(r",\d{3}\.\d", s):
            dot += 1
        elif re.search(r"\d,\d{4,}$", s):
            comma += 1
        elif re.search(r"\d\.\d{4,}$", s):
            dot += 1
    if comma > dot:
        return ","
    if dot > comma:
        return "."
    return None


def parse(s: str | None, decimal: str | None = None, language: str = "en") -> Num | None:
    """A number as written, or None (text, empty, or a missing-value marker such as `..`).
    `decimal` is the table's separator when known; otherwise the language decides ambiguous
    cases ("1.234": 1234 in Spanish, 1.234 in English)."""
    if s is None:
        return None
    t = str(s).strip()
    if t.lower() in MISSING:
        return None
    t = _FLAGS.sub("", t).strip()
    neg = False
    if t.startswith("(") and t.endswith(")"):  # accounting negatives
        t, neg = t[1:-1].strip(), True
    pct = bool(_PERCENT.search(t))
    t = _PERCENT.sub("", t)
    cur = bool(_CURRENCY.search(t))
    t = _CURRENCY.sub("", t).strip()
    t = _SPACES.sub("", t)
    if t[:1] in ("-", "−"):
        neg, t = not neg, t[1:]
    elif t[:1] == "+":
        t = t[1:]
    if not t or not _SHAPE.match(t):
        return None
    v, dec = _to_float(t, decimal, language)
    if v is None:
        return None
    return Num(-v if neg else v, dec, pct, cur)


def _to_float(t: str, decimal: str | None, language: str) -> tuple[float | None, int]:
    if "," in t and "." in t:
        dec: str | None = "," if t.rfind(",") > t.rfind(".") else "."
    elif "," in t or "." in t:
        sep = "," if "," in t else "."
        parts = t.split(sep)
        if len(parts) > 2:  # 1.234.567: thousands
            dec = None
        elif len(parts[1]) != 3 or parts[0] in ("", "0"):
            dec = sep  # 11,2 / 0,123 / ,5
        elif decimal is not None:
            dec = sep if sep == decimal else None
        else:  # 1,234 / 1.234: the language decides
            dec = sep if (sep == ",") == (language == "es") else None
    else:
        dec = None
    if dec is None:
        digits, decimals = t.replace(",", "").replace(".", ""), 0
    else:
        other = "." if dec == "," else ","
        whole, _, frac = t.replace(other, "").partition(dec)
        digits, decimals = f"{whole or '0'}.{frac}", len(frac)
    try:
        return float(digits), decimals
    except ValueError:
        return None, 0


def is_year(s: str) -> bool:
    return bool(re.fullmatch(r"(?:1[89]|20|21)\d{2}(?:\s*\(?[pe]\)?)?", (s or "").strip(), re.I))


SCALES = {
    "mil": 1e3, "miles": 1e3, "thousand": 1e3, "thousands": 1e3, "k": 1e3, "millón": 1e6,
    "millon": 1e6, "millones": 1e6, "million": 1e6, "millions": 1e6, "mn": 1e6, "m": 1e6,
    "mil millones": 1e9, "millardo": 1e9, "millardos": 1e9, "billion": 1e9, "billions": 1e9,
    "bn": 1e9,
}  # fmt: skip


def scale_of(word: str | None) -> float:
    w = " ".join((word or "").lower().replace(" de ", " ").split())
    return SCALES.get(w, 1.0)


_UNIT_SCALE = re.compile(r"\b(mil millones|miles|thousands|millones|millions|billions)\b", re.I)


def table_scale(text: str) -> float | None:
    """'Unidad: miles de personas' / 'Thousands of persons' / '(millones de euros)' -> the
    multiplier, or None when the table does not say."""
    m = _UNIT_SCALE.search(text or "")
    return scale_of(m.group(1)) if m else None


def fmt(v: float, language: str = "en", decimals: int | None = None) -> str:
    """1234.5 -> '1,234.5' (en) / '1234,5' (es; a dot groups thousands from five digits)."""
    if decimals is None:
        decimals = next((d for d in range(0, 4) if abs(v * 10**d - round(v * 10**d)) < 1e-6), 3)
    s = f"{v:,.{max(0, decimals)}f}"
    if language == "es":
        s = s.replace(",", "\x00").replace(".", ",").replace("\x00", ".")
        if re.fullmatch(r"-?\d\.\d{3}(?:,\d+)?", s):  # 1234,5 rather than 1.234,5
            s = s.replace(".", "", 1)
    return s
