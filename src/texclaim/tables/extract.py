"""What a statement states, as data: one model call per statement, cached by its text.

The model copies; it never computes or corrects (a wrong figure must come through as written).
The demo model, and any verifier that cannot answer a plain request, uses `heuristic` instead: a
small reader of Spanish and English statistics sentences, good enough to try the feature.
"""

from __future__ import annotations

import hashlib
import json
import re

from texclaim.tables import TABLE_VERSION, labels
from texclaim.tables.lookup import Extraction, FigureSpec, Spec

EXTRACT_VERSION = f"{TABLE_VERSION}.2"

EXTRACT_SYSTEM = """You read one statement of a document and list the figures it states that \
could be looked up in a statistics table (a value, a rise or fall, a difference, a ratio). Copy \
what the statement says, never what you think is right, and compute nothing.

For each figure give:
- text: the words of the statement that state it, copied exactly.
- indicator: what is measured, short, without place, period or group ("tasa de paro", \
"población", "PIB", "unemployment rate", "parados"). Use the context to name it when the \
statement only says "it" or "the rate".
- geography: the place as written, or null.
- period: the period as written ("2024", "cuarto trimestre de 2024", "marzo de 2024"), or null. \
Use the context when the statement leaves it out.
- breakdown: other groups the figure is for (sex, age group, sector, nationality), as written; \
[] when none.
- value: the number as written, without its unit ("11,2", "1,2", "0,9", "120.000").
- unit: "%" when the number is written as a percent; "pp" when written as points or percentage \
points ("puntos", "p.p."); otherwise the unit as written ("€", "personas", "euros") or "".
- scale: "mil", "millones", "thousand", "million", "mil millones" … as written, or "".
- measure: "level" (a value); "change" (a rise, fall or difference: "bajó 0,9 puntos", "creció \
un 2,7 %", "120.000 más", "3 puntos por encima de la media"); "ratio" ("el doble", "1,5 veces").
- direction: for a change, "up" or "down" as the statement says it; null otherwise.
- base: for a change or ratio, what it is compared with: an object with only the parts that \
differ from the figure (indicator, geography, period, breakdown). "Interanual", "year on \
year", "respecto al año anterior" or "than in 2023" give the earlier period; "que la media \
nacional" gives the geography. A gap between two groups or places is a change of the first \
against the second ("brecha de género" = women against men; "X puntos más que Cataluña"). \
"En el último año" with no period named: period and base null. null for a level.
- qualifier: "approx" for about, almost, around, casi, cerca de, alrededor de, en torno a, \
unos; "more_than", "less_than", "at_least", "at_most" when the statement says so; else "exact".

Do not list numbers that are not statistics: dates, years on their own, article or law \
numbers ("Ley 7/2024"), table or figure numbers, ages that only name a group.

Reply with one JSON object only: {"figures": [...]}, or {"figures": []} when there is none."""


def cache_key(statement: str, context: str, model: str | None) -> str:
    blob = json.dumps([EXTRACT_VERSION, model or "", statement, context], ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()


def messages(statement: str, context: str, language: str) -> list[dict]:
    user = f"Document language: {language}\nContext: {context or '-'}\nStatement: {statement}"
    return [{"role": "system", "content": EXTRACT_SYSTEM}, {"role": "user", "content": user}]


def parse(raw: str) -> Extraction | None:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip(), flags=re.M).strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    if isinstance(data, list):
        data = {"figures": data}
    figs = []
    for f in data.get("figures") or []:
        if not isinstance(f, dict):
            continue
        base = f.get("base")
        if isinstance(base, str):
            f["base"] = {"period": base} if labels.find_period(base) else {"geography": base}
        elif base is not None and not isinstance(base, dict):
            f["base"] = None
        for k in ("indicator", "geography", "period", "unit", "scale", "text"):
            if isinstance(f.get(k), (int, float)):
                f[k] = str(f[k])
            if f.get(k) is None and k in ("unit", "scale", "text"):
                f[k] = ""
        if f.get("measure") not in ("level", "change", "pct_change", "ratio", None):
            f["measure"] = "change" if "change" in str(f.get("measure")) else "level"
        if f.get("direction") not in ("up", "down", "none", None):
            f["direction"] = None
        if f.get("qualifier") not in ("exact", "approx", "more_than", "less_than", "at_least",
                                      "at_most", None):  # fmt: skip
            f["qualifier"] = "exact"
        f = {k: v for k, v in f.items() if v is not None}
        try:
            figs.append(FigureSpec.model_validate(f))
        except ValueError:
            continue
    return Extraction(figures=figs)


async def extract(statement: str, context: str, language: str, verifier, cache) -> tuple[
    Extraction | None, float, int, str]:  # fmt: skip
    """(extraction or None, cost, model calls, how: cached | model | heuristic | failed)."""
    model = getattr(verifier, "model", None)
    ask = getattr(verifier, "ask", None)
    if model == "demo" or ask is None:
        return heuristic(statement, context), 0.0, 0, "heuristic"
    key = cache_key(statement, context, model)
    if cache is not None:
        got = cache.get_extraction(key)
        if got is not None:
            return Extraction.model_validate(got), 0.0, 0, "cached"
    raw, cost = await ask(messages(statement, context, language), max_tokens=1500)
    ex = parse(raw) if raw else None
    if ex is None:  # one more try: the answer was not JSON
        raw, cost2 = await ask(
            messages(statement, context, language)
            + [
                {"role": "assistant", "content": raw or ""},
                {"role": "user", "content": "Reply with the JSON object only."},
            ],
            max_tokens=1500,
        )
        cost += cost2 or 0.0
        ex = parse(raw) if raw else None
        if ex is None:
            return None, cost or 0.0, 2, "failed"
        calls = 2
    else:
        calls = 1
    if cache is not None:
        cache.put_extraction(key, ex.model_dump(), model)
    return ex, cost or 0.0, calls, "model"


# ---- the heuristic reader (demo model) -----------------------------------------------------------
_NUM = r"[+\-−]?\d{1,3}(?:[.  ]\d{3})+(?:,\d+)?|[+\-−]?\d+(?:[.,]\d+)?"
_FIG = re.compile(
    rf"(?P<q>casi|cerca de|alrededor de|en torno a|unos|unas|about|around|almost|nearly|m[aá]s "
    rf"de|more than|over|menos de|less than|under)?\s*(?P<v>{_NUM})\s*(?P<s>mil millones|millones|"
    rf"mill[oó]n|mil|million|billion|thousand)?\s*(?:de\s+)?(?P<u>%|por ciento|percent|puntos "
    rf"porcentuales|puntos|percentage points|points|p\.\s?p\.|pp|€|euros|personas|people|"
    rf"habitantes|ocupados|parados|residentes)?",
    re.I,
)
_DOWN = re.compile(r"\b(?:baj[oóa]|cay[oóe]|descend|disminu|redu[cj]|retroced|perdi|fell|fall|"
                   r"drop|declin|decreas|lower|menos|inferior|below|por debajo)", re.I)  # fmt: skip
_UP = re.compile(r"\b(?:subi|aument|creci|aliment|ascend|gan[oó]|rose|rise|grew|grow|increas|"
                 r"higher|m[aá]s que|superior|above|por encima)", re.I)  # fmt: skip
_CHANGE = re.compile(r"\b(?:baj|cay|descend|disminu|redu|retroced|subi|aument|creci|ascend|"
                     r"fell|rose|grew|increas|decreas|drop|declin|variaci[oó]n|diferencia|"
                     r"difference|change|por encima|por debajo|above|below|m[aá]s que|menos que)",
                     re.I)  # fmt: skip
_INDICATORS = ["tasa de paro", "tasa de desempleo", "tasa de actividad", "tasa de empleo",
               "unemployment rate", "activity rate", "employment rate", "parados", "ocupados",
               "ocupación", "ocupacion",
               "población", "poblacion", "population", "pib", "gdp", "ipc", "inflación",
               "riesgo de pobreza", "renta media", "afiliados", "salario medio",
               "esperanza de vida", "nacimientos", "defunciones"]  # fmt: skip
_CAPS = re.compile(r"[A-ZÁÉÍÓÚÑ][\wáéíóúñ]+(?:\s+(?:de\s+|del\s+|la\s+)?[A-ZÁÉÍÓÚÑ][\wáéíóúñ]+)*")
_NOT_GEO = {"Tabla", "Table", "Figura", "Figure", "Según", "El", "La", "Los", "Las", "En",
            "INE", "EPA", "The", "Como", "Entre", "Creemos", "Encuesta", "Población", "Activa",
            "In", "According", "Cuadro"}  # fmt: skip
_REGIONS = ["comunidad de madrid", "andalucia", "cataluna", "canarias", "extremadura",
            "comunidad valenciana", "galicia", "pais vasco", "espana"]  # fmt: skip
_GROUPS = {"mujeres": "mujeres", "hombres": "hombres"}
_AGE = re.compile(r"\b(?:(?:menores|mayores) de \d+ años|de \d+ a \d+ años|j[oó]venes|"
                  r"(?:under|over|aged) \d+(?: to \d+)?)", re.I)  # fmt: skip
_ABOVE = re.compile(r"\b(?:super[oóa]|superaba|rebas[oóa]|exceeded|exceeds|topped)\s+(?:los|las|"
                    r"el|la)?\s*$", re.I)  # fmt: skip
_GAP = re.compile(r"\bbrecha de g[eé]nero|gender gap", re.I)


def _geography(t: str) -> str | None:
    for m in _CAPS.finditer(t):
        words = m.group(0).split()
        while words and (words[0] in _NOT_GEO or words[0].islower()):
            words = words[1:]
        if any(w in _NOT_GEO for w in words):
            continue
        g = " ".join(words)
        if g and not labels.period(g) and g not in _NOT_GEO:
            return g
    c = labels.canon(t)
    return next((r for r in _REGIONS if re.search(rf"\b{r}\b", c)), None)


def heuristic(statement: str, context: str = "") -> Extraction:
    """Figures of a statistics sentence without a model (demo): numbers with a unit or scale,
    the indicator from a list, the first capitalised place, the period, and change words."""
    t = statement
    low = labels.fold(t)
    ind = next((i for i in _INDICATORS if labels.fold(i) in low), None)
    if ind is None:
        ind = next((i for i in _INDICATORS if labels.fold(i) in labels.fold(context)), None)
    geo = _geography(t)
    if geo is None and re.search(r"\bnacional|national\b", t, re.I):
        geo = "España"
    groups = [g for g in _GROUPS if re.search(rf"\b{g}\b", labels.canon(t))]
    gap = bool(_GAP.search(t))
    if gap:
        groups = ["mujeres", "hombres"]
    age = _AGE.search(t)
    if age:
        groups = [age.group(0), *groups]
    latest = re.search(r"[uú]ltimo año|[uú]ltimos doce meses|interanual|last year|past year|"
                       r"year[- ]on[- ]year", t, re.I)  # fmt: skip
    per = labels.find_period(t) or (None if latest else labels.find_period(context))
    ctx_per = labels.find_period(context) or ""
    if per and len(per) == 4 and len(ctx_per) > 4 and re.search(
            r"mismo trimestre|same quarter", t, re.I):  # fmt: skip
        per = per + ctx_per[4:]
    years = re.findall(r"\b(?:19|20)\d{2}\b", t)
    span = re.search(r"\bentre\b.*?\b((?:19|20)\d{2})\b.*?\by\b.*?\b((?:19|20)\d{2})\b|"
                     r"\bbetween\b.*?\b((?:19|20)\d{2})\b.*?\band\b.*?\b((?:19|20)\d{2})\b",
                     t, re.I)  # fmt: skip
    figs = []
    for m in _FIG.finditer(t):
        v = m.group("v")
        if not (m.group("u") or m.group("s")) or re.fullmatch(r"(?:19|20)\d{2}", v):
            continue
        unit = (m.group("u") or "").lower()
        unit = "%" if unit in ("%", "por ciento", "percent") else (
            "" if unit in ("personas", "people", "habitantes", "ocupados", "parados",
                           "residentes") else
            "pp" if unit and unit not in ("€", "euros") else unit)  # fmt: skip
        window = t[max(0, m.start() - 60) : m.end() + 20]
        change = bool(_CHANGE.search(window)) and (unit == "pp" or len(figs) > 0 or bool(
            re.search(r"\b(?:un|una|en|by)\s*$", t[: m.start()].strip()[-6:] + " ")))  # fmt: skip
        if unit == "pp":
            change = True
        before = t[: m.start()].rstrip()
        if re.search(r"\b(?:del|de|desde|from)\s*$", before) or (
                re.search(r"\b(?:al|a|hasta|to)\s*$", before) and figs
                and figs[-1].measure == "level"):  # fmt: skip
            change = False  # "del 17,95 % al 16,64 %": two levels
        direction = None
        if change:
            direction = "down" if _DOWN.search(window) else ("up" if _UP.search(window) else None)
        q = (m.group("q") or "").lower()
        qual = "approx" if q in ("casi", "cerca de", "alrededor de", "en torno a", "unos", "unas",
                                 "about", "around", "almost", "nearly") else (
            "more_than" if q.startswith(("más", "mas", "more", "over")) else
            "less_than" if q.startswith(("menos", "less", "under")) else "exact")  # fmt: skip
        if qual == "exact" and not change and _ABOVE.search(t[: m.start()]):
            qual = "more_than"
        base = None
        fig_per = per
        other = re.search(r"\b(?:a|que) (?:la|el) de ([A-ZÁÉÍÓÚÑ][\wáéíóúñ]+(?: de [A-Z]\w+)?)|"
                          r"\b(?:than|to) (?:that of |in )?([A-Z]\w+)", t)  # fmt: skip
        if change and re.search(r"\bmedia nacional|national average|la media\b", t, re.I):
            base = Spec(geography="España")
        elif change and other:
            base = Spec(geography=other.group(1) or other.group(2))
        elif gap or (change and len(groups) == 2):
            change, base = True, Spec(breakdown=[groups[-1]])
        elif change and per and re.search(
            r"\b(?:respecto|frente|desde|compared|than|since)\b[^.]*$",
            t[: t.find(per[:4]) if per[:4] in t else 0], re.I):  # fmt: skip
            # "… respecto al cuarto trimestre de 2023": the period named is the base
            fig_per, base = labels.shift(per, 1), Spec(period=per)
        elif change and span and per:
            a, b = [y for y in span.groups() if y][:2]
            q4 = per[4:] if len(per) > 4 else ""
            fig_per, base = b + q4, Spec(period=a + q4)
        elif change:
            later = [y for y in years if per and y != per[:4]]
            base = Spec(period=later[0] if later else labels.shift(per)) if per else None
        figs.append(FigureSpec(
            text=m.group(0).strip(), indicator=ind, geography=geo, period=fig_per, value=v,
            breakdown=groups[:1],
            unit=unit, scale=m.group("s") or "", measure="change" if change else "level",
            direction=direction, base=base, qualifier=qual,
        ))  # fmt: skip
    return Extraction(figures=figs[:4])
