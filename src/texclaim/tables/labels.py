"""Header and label matching (English and Spanish): accents, case, punctuation, plurals, INE's
inverted names ("Madrid, Comunidad de"), codes ("01 Andalucía"), abbreviations and synonyms
("Total Nacional" = "España" = "Spain"; "varones" = "hombres" = "men"; "tasa de desempleo" =
"tasa de paro" = "unemployment rate"), and periods ("2024T4" = "4º trimestre de 2024" = "Q4
2024"; "2024M03" = "marzo de 2024")."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

_STOP = {"de", "del", "la", "las", "el", "los", "y", "e", "en", "por", "a", "al", "of", "the",
         "and", "in", "by", "for", "to", "con", "sobre", "para"}  # fmt: skip

# phrase -> canonical phrase (applied longest first, on normalised text)
_SYNONYMS = {
    # geography
    "total nacional": "espana", "nacional": "espana", "spain": "espana", "total espana": "espana",
    "ocupacion": "empleados", "employment": "empleados",
    "national total": "espana", "conjunto nacional": "espana", "media nacional": "espana",
    "promedio nacional": "espana", "media de espana": "espana", "national average": "espana",
    "conjunto de espana": "espana", "conjunto del pais": "espana",
    "andaluz": "andalucia", "andaluza": "andalucia", "andaluces": "andalucia",
    "andaluzas": "andalucia", "catalan": "cataluna", "catalana": "cataluna",
    "catalanes": "cataluna", "madrileno": "comunidad de madrid",
    "madrilena": "comunidad de madrid", "madrilenos": "comunidad de madrid",
    "canario": "canarias", "canaria": "canarias", "extremeno": "extremadura",
    "extremena": "extremadura", "extremenos": "extremadura", "extremenas": "extremadura",
    "canarios": "canarias", "catalanas": "cataluna",
    "comunitat valenciana": "comunidad valenciana", "valencian community": "comunidad valenciana",
    "illes balears": "islas baleares", "balearic islands": "islas baleares",
    "euskadi": "pais vasco", "basque country": "pais vasco",
    "canary islands": "canarias", "catalonia": "cataluna", "andalusia": "andalucia",
    "comunidad autonoma": "ccaa", "comunidades autonomas": "ccaa", "cc aa": "ccaa",
    "union europea": "ue", "european union": "ue", "eu": "ue", "eu27": "ue 27", "ue27": "ue 27",
    "eurozona": "zona euro", "euro area": "zona euro", "eurozone": "zona euro",
    "united kingdom": "reino unido", "uk": "reino unido", "united states": "estados unidos",
    "usa": "estados unidos", "us": "estados unidos", "eeuu": "estados unidos",
    "ee uu": "estados unidos", "germany": "alemania", "france": "francia", "italy": "italia",
    "portugal": "portugal",
    # sex and totals
    "ambos sexos": "total", "both sexes": "total", "all persons": "total", "todos": "total",
    "varones": "hombres", "men": "hombres", "males": "hombres", "male": "hombres",
    "masculino": "hombres", "masculina": "hombres", "women": "mujeres", "females": "mujeres",
    "female": "mujeres", "femenino": "mujeres", "femenina": "mujeres",
    # indicators
    "tasa de desempleo": "tasa de paro", "unemployment rate": "tasa de paro",
    "tasa paro": "tasa de paro", "desempleados": "parados", "unemployed": "parados",
    "unemployed persons": "parados", "activity rate": "tasa de actividad",
    "employment rate": "tasa de empleo", "producto interior bruto": "pib", "gdp": "pib",
    "indice de precios de consumo": "ipc", "consumer price index": "ipc", "cpi": "ipc",
    "inflacion": "ipc", "inflation": "ipc", "population": "poblacion",
    "habitantes": "poblacion", "residents": "poblacion", "ocupados": "empleados",
    "employed": "empleados", "people in employment": "empleados",
    "renta media": "renta media", "average income": "renta media",
    "tasa de riesgo de pobreza": "riesgo de pobreza",
    "at risk of poverty rate": "riesgo de pobreza",
    "at risk of poverty": "riesgo de pobreza",
    # periods
    "primer trimestre": "t1", "segundo trimestre": "t2", "tercer trimestre": "t3",
    "cuarto trimestre": "t4", "first quarter": "t1", "second quarter": "t2",
    "third quarter": "t3", "fourth quarter": "t4",
    # words
    "porcentaje": "%", "percent": "%", "por ciento": "%", "per cent": "%",
}  # fmt: skip
_SYN_RX = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in sorted(_SYNONYMS, key=len, reverse=True)) + r")\b"
)
TOTAL_WORDS = {"total", "espana", "todas las edades", "total edades", "all ages", "todas",
               "total sectores", "todas las actividades", "all", "total ccaa", "media",
               "average", "conjunto"}  # fmt: skip


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(ch for ch in s if not unicodedata.combining(ch)).lower()


@lru_cache(maxsize=20000)
def norm(s: str) -> str:
    """Lower case, no accents, no punctuation, INE codes and inverted names undone."""
    t = (s or "").strip()
    t = re.sub(r"^\d{1,2}\s+(?=[^\d\s])", "", t)  # "01 Andalucía" -> "Andalucía"
    m = re.fullmatch(r"([^,]+),\s*(.+)", t)
    if m and re.search(r"(?:\b(?:de|del|la|las|los|el|illes|les)\s*$)|^(?:la|las|los|el|les)$",
                       m.group(2).strip(), re.I):  # fmt: skip
        t = f"{m.group(2).strip()} {m.group(1).strip()}"  # "Madrid, Comunidad de"
    t = fold(t)
    t = re.sub(r"[%]", " % ", t)
    t = re.sub(r"[^\w%]+|_", " ", t)
    return " ".join(t.split())


@lru_cache(maxsize=20000)
def canon(s: str) -> str:
    t = norm(s)
    return " ".join(_SYN_RX.sub(lambda m: _SYNONYMS[m.group(1)], t).split())


def _stem(w: str) -> str:
    if len(w) > 4 and w.endswith("es"):
        return w[:-2]
    if len(w) > 3 and w.endswith("s"):
        return w[:-1]
    return w


@lru_cache(maxsize=20000)
def tokens(s: str) -> frozenset[str]:
    return frozenset(_stem(w) for w in canon(s).split() if w not in _STOP)


def match(query: str, label: str) -> float:
    """How well a label stands for the query's words (0 to 1)."""
    a, b = canon(query), canon(label)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ta, tb = tokens(query), tokens(label)
    if not ta or not tb:
        return 0.0
    if ta == tb:
        return 0.95
    if ta <= tb:  # every word of the query is in the label
        return 0.7 + 0.2 * len(ta) / len(tb)
    if tb <= ta:  # the label is a shorter name of the query
        return 0.55 + 0.2 * len(tb) / len(ta)
    j = len(ta & tb) / len(ta | tb)
    return 0.5 * j if j >= 0.5 else 0.0


def is_total(label: str) -> bool:
    c = canon(label)
    return c in TOTAL_WORDS or c.startswith("total ") or c.endswith(" total")


# ---- periods ---------------------------------------------------------------------------------
_MONTHS = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7,
    "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11,
    "diciembre": 12, "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "ene": 1, "feb": 2, "mar": 3, "abr": 4, "jun": 6, "jul": 7, "ago": 8, "sep": 9, "oct": 10,
    "nov": 11, "dic": 12, "jan": 1, "apr": 4, "aug": 8, "dec": 12,
}  # fmt: skip
_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4}
_Y = r"((?:19|20|21)\d{2})"


@lru_cache(maxsize=20000)
def period(s: str) -> str | None:
    """'2024' -> '2024'; '2024T4', 'T4 2024', '4º trimestre de 2024', 'Q4 2024', 'IV trim.
    2024' -> '2024Q4'; '2024M03', '2024-03', 'marzo de 2024', 'March 2024' -> '2024M03'.
    None when the text is not a period."""
    t = fold(s or "").strip()
    t = re.sub(r"\s*\((?:p|e|a|r|\d)\)\s*$", "", t)  # 2024 (p)
    t = re.sub(r"\s+", " ", t.replace("º", "").replace("ª", ""))
    if re.fullmatch(_Y, t):
        return t
    for rx, qg, yg in (
        (rf"{_Y}\s*[-/ ]?\s*[tq]\s*([1-4])", 2, 1),
        (rf"[tq]\s*([1-4])\s*[-/ ]?\s*(?:de\s+|of\s+)?{_Y}", 1, 2),
        (rf"([1-4])\s*(?:o|er|do|to|st|nd|rd|th)?\s*(?:t|q|trim\.?|trimestre|quarter)\s*(?:de\s+|of\s+)?{_Y}",
         1, 2),
        (rf"(i{{1,3}}|iv)\s*(?:t|trim\.?|trimestre)\s*(?:de\s+)?{_Y}", 1, 2),
        (rf"(?:t|trimestre)\s*(i{{1,3}}|iv)\s*(?:de\s+)?{_Y}", 1, 2),
    ):  # fmt: skip
        m = re.fullmatch(rx, t)
        if m:
            q = m.group(qg)
            q = _ROMAN.get(q, q)
            return f"{m.group(yg)}Q{q}"
    m = re.fullmatch(rf"{_Y}\s*(?:m|-|/)\s*(\d{{1,2}})", t)
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{m.group(1)}M{int(m.group(2)):02d}"
    m = re.fullmatch(rf"(\d{{1,2}})\s*[-/]\s*{_Y}", t)
    if m and 1 <= int(m.group(1)) <= 12:
        return f"{m.group(2)}M{int(m.group(1)):02d}"
    m = re.fullmatch(rf"([a-z]+)\.?\s*(?:de\s+|of\s+)?{_Y}", t)
    if m and m.group(1) in _MONTHS:
        return f"{m.group(2)}M{_MONTHS[m.group(1)]:02d}"
    m = re.fullmatch(rf"{_Y}\s*[-/ ]?\s*([a-z]+)\.?", t)
    if m and m.group(2) in _MONTHS:
        return f"{m.group(1)}M{_MONTHS[m.group(2)]:02d}"
    return None


def find_period(text: str) -> str | None:
    """The first period written inside a longer text ("en el cuarto trimestre de 2024")."""
    t = fold(text or "")
    for rx in (
        rf"(?:[1-4]\s*(?:o|er|do|to)?\s*(?:t|trimestre|trim\.?)|cuarto trimestre|tercer trimestre|"
        rf"segundo trimestre|primer trimestre|[tq][1-4])\s*(?:de\s+|del\s+)?(?:ano\s+)?{_Y}",
        rf"{_Y}\s*[tq][1-4]",
        rf"(?:{'|'.join(m for m in _MONTHS if len(m) > 3)})\s+(?:de\s+|of\s+)?{_Y}",
        _Y,
    ):  # fmt: skip
        m = re.search(rx, t)
        if m:
            got = period(canon(m.group(0))) or period(m.group(0))
            if got:
                return got
    return None


def shift(p: str | None, years: int = -1) -> str | None:
    """The same period `years` earlier: '2024Q4' -> '2023Q4'."""
    if not p:
        return None
    m = re.fullmatch(r"(\d{4})(.*)", p)
    return f"{int(m.group(1)) + years}{m.group(2)}" if m else None


def period_name(p: str, language: str = "en") -> str:
    m = re.fullmatch(r"(\d{4})Q([1-4])", p)
    if m:
        return f"{m.group(1)}T{m.group(2)}" if language == "es" else f"{m.group(1)} Q{m.group(2)}"
    return p
