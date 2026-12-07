"""Document profiles (PLAN_V4 §6.1-6.2): what kind of document a project is.

A profile decides the summary and conclusion roles, the sentence splitter's abbreviations, the
claim types and their prompt rules, the screening of uncited statements and the verdict labels.
It is decided once per project and stored in `.texclaim/profile.json`, so `auto` cannot flip
between runs and re-key results. Everything non-academic is gated on the profile: an academic
project is parsed, keyed, screened and prompted exactly as before.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

from texclaim import paths

ACADEMIC = "academic"
PROFILES = ("academic", "report", "compliance", "contract", "news", "statistics")
CHOICES = ("auto", *PROFILES)
FILE = "profile.json"

# ---- storage and resolution ---------------------------------------------------------------


def path(paper: Path) -> Path:
    return paths.paper_state_dir(paper) / FILE


def stored(paper: Path) -> dict | None:
    """{"profile", "how", "reason", "at"} or None."""
    try:
        d = json.loads(path(paper).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("profile") in PROFILES else None


def save(paper: Path, profile: str, how: str, reason: str) -> dict:
    d = {"profile": profile, "how": how, "reason": reason,
         "at": datetime.now(UTC).isoformat(timespec="seconds")}  # fmt: skip
    p = path(paper)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
    tmp.replace(p)
    return d


def _checked_before(paper: Path) -> bool:
    """A project with a finished check from before profiles existed (it was academic)."""
    db = paths.paper_db_path(paper)
    if not db.exists():
        return False
    import sqlite3

    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            return conn.execute("SELECT 1 FROM runs LIMIT 1").fetchone() is not None
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def auto_profile(fmt) -> tuple[str, str]:
    """(profile, reason) by the plan's rules: academic for LaTeX, a .bib or a reference list;
    news for an HTML article (or a fetched URL); otherwise report."""
    kind = getattr(fmt, "kind", "latex")
    if kind == "latex":
        return ACADEMIC, "a LaTeX manuscript"
    if getattr(fmt, "has_bibliography", False):
        return ACADEMIC, "the manuscript has a bibliography"
    if kind in ("html", "url") and (getattr(fmt, "meta", None) or {}).get("article"):
        return "news", "an HTML article"
    return "report", "a document without a bibliography"


def peek(paper: Path, setting: str | None) -> str | None:
    """The profile when it is already known (set, stored, or a project checked before profiles
    existed), without deciding or writing anything; None when the first check decides it."""
    if setting and setting != "auto":
        return setting
    current = stored(paper)
    if current is not None:
        return current["profile"]
    return ACADEMIC if _checked_before(paper) else None


_CONTRACT_WORDS = re.compile(
    r"\b(agreement|contract|contrato|convenio|acuerdo|terms and conditions|t[eé]rminos y "
    r"condiciones|addendum|amendment|adenda|lease|arrendamiento)\b",
    re.I,
)


def _looks_like_contract(paper: Path, against: str) -> bool:
    """The reference document of `check --against` is a contract (by its name or first page)."""
    if _CONTRACT_WORDS.search(Path(against).stem.replace("_", " ").replace("-", " ")):
        return True
    try:
        from texclaim.sources.docs import read_document

        p = Path(against)
        doc = read_document(p if p.is_absolute() else paper / p)
        return bool(_CONTRACT_WORDS.search(doc.full_text[:3000]))
    except Exception:  # noqa: BLE001 - unreadable: the check reports it
        return False


def resolve(
    paper: Path, setting: str | None, fmt=None, *, write: bool = True, against: str | None = None
) -> str:
    """The project's profile. An explicit setting wins and is remembered; `auto` uses the stored
    decision, else decides once (academic for projects checked before profiles existed). A
    document checked against a contract (`against`) is decided as contract."""
    setting = setting or "auto"
    current = stored(paper)
    if setting != "auto":
        if write and (current is None or current["profile"] != setting):
            save(paper, setting, "set", "chosen in the settings")
        return setting
    if current is not None:
        return current["profile"]
    if _checked_before(paper):
        profile, reason = ACADEMIC, "checked before document profiles existed"
    elif (against and getattr(fmt, "kind", "latex") != "latex"
          and not getattr(fmt, "has_bibliography", False)
          and _looks_like_contract(paper, against)):  # fmt: skip
        profile, reason = "contract", "checked against a contract"
    else:
        profile, reason = auto_profile(fmt)
    if write:
        save(paper, profile, "auto", reason)
    return profile


def info(paper: Path) -> dict:
    """What the web app and `texclaim profile` show."""
    d = stored(paper)
    return d or {"profile": None, "how": None, "reason": None, "at": None}


def is_academic(profile: str | None) -> bool:
    return (profile or ACADEMIC) == ACADEMIC


# ---- roles (§6.1) ------------------------------------------------------------------------
# Section titles that make a statement part of the summary ("abstract" role) or the conclusions,
# per non-academic profile. The academic patterns live in the claim extractor and are unchanged.
_SUMMARY = {
    "report": r"executive summary|key findings|summary|overview|highlights|resumen ejecutivo"
              r"|resumen|principales (?:conclusiones|resultados|hallazgos)|s[ií]ntesis",
    "compliance": r"purpose|summary|objeto|objetivo|finalidad|resumen",
    "contract": r"summary|key terms|overview|resumen|t[eé]rminos principales",
    "news": r"summary|resumen",
    "statistics": r"resumen|key figures|summary|highlights|main results|cifras clave"
                  r"|datos clave|principales resultados|lo m[aá]s destacado",
}  # fmt: skip
_CONCLUSION = {
    "report": r"recommendations?|next steps|conclusions?|recomendaciones|pr[oó]ximos pasos"
              r"|conclusiones|conclusi[oó]n",
    "compliance": None,
    "contract": None,
    "news": None,
    "statistics": r"conclusions?|conclusiones|conclusi[oó]n",
}  # fmt: skip
_NUM = r"^\W*(?:[\dIVX]+(?:\.\d+)*\.?\s+)?"


def role_patterns(profile: str) -> tuple[tuple[str, re.Pattern], ...] | None:
    """(role, title pattern) pairs for a non-academic profile; None for academic."""
    if is_academic(profile):
        return None
    out = []
    if s := _SUMMARY.get(profile):
        out.append(("abstract", re.compile(_NUM + rf"(?:{s})\b", re.I)))
    if c := _CONCLUSION.get(profile):
        out.append(("conclusion", re.compile(_NUM + rf"(?:{c})\b", re.I)))
    return tuple(out)


# ---- sentence splitting (§6.3) -----------------------------------------------------------
# Spanish administrative and legal abbreviations, only for non-academic profiles.
ES_ADMIN_ABBREVIATIONS = (
    "art.", "arts.", "núm.", "nº.", "n.º", "pág.", "págs.", "sr.", "sra.", "srs.", "sres.",
    "srta.", "d.", "dña.", "dª.", "da.", "dr.", "dra.", "excmo.", "excma.", "ilmo.", "ilma.",
    "p. ej.", "ee.", "ee. uu.", "ee.uu.", "aa.", "op.", "aprox.", "apdo.", "admón.",
    "aptdo.", "avda.", "c/.",
    "cía.", "ctra.", "dcha.", "izq.", "izda.", "dto.", "dpto.", "fig.", "ibíd.",
    "op. cit.", "r.d.", "rd.", "b.o.e.", "boe.", "s.a.", "s.l.", "sec.", "tel.", "vid.",
    "vol.", "vols.", "cap.", "caps.", "disp.", "adic.", "transit.", "ref.", "aa. vv.",
    "ss.", "sig.", "sigs.", "etc.", "inc.", "ltd.", "co.", "corp.", "mr.", "mrs.", "ms.",
    "st.", "jan.", "feb.", "apr.", "aug.", "sept.", "oct.", "nov.", "dec.", "u.s.",
    "u.k.", "e.u.", "a.m.", "p.m.", "paras.", "cl.", "nos.",
)  # fmt: skip


def extra_abbreviations(profile: str | None) -> tuple[str, ...]:
    return () if is_academic(profile) else ES_ADMIN_ABBREVIATIONS


# ---- claim types (§6.2) ------------------------------------------------------------------
TYPES = ("fact", "number", "date", "quote", "entity", "definition", "obligation", "procedure",
         "opinion")  # fmt: skip
# Checked by default: everything except opinions (labelled opinions and forecasts are not facts;
# add "opinion" to have them answered UNCHECKABLE / OPINION instead of skipped).
DEFAULT_TYPES = {p: [t for t in TYPES if t != "opinion"] for p in PROFILES if p != ACADEMIC}

# a quotation: four words or more in quotes (a quoted defined term is not a quote)
_QUOTE = re.compile(r"[\"“«‘]([^\"”»’]*?\S\s+\S+\s+\S+\s+\S[^\"”»’]*)[\"”»’]")
_LEAD_NUMBER = re.compile(r"^\(?(?:\d+(?:\.\d+)*[.)]?|(?:[ivxlc]+|[a-z])[.)])\s+(?=\S)", re.I)
_FORECAST = re.compile(
    r"\b(?:we (?:believe|think|expect|consider|feel)|i (?:believe|think)|in (?:our|my) (?:view|"
    r"opinion)|is (?:likely|unlikely|expected|projected|forecast) to|are (?:likely|unlikely|"
    r"expected|projected|forecast) to|will (?:likely|probably)|forecasts?|projections?|"
    r"predicts?|anticipates?|arguably|en (?:nuestra|mi) opini[oó]n|creemos|consideramos que|"
    r"pensamos que|se (?:espera|prev[eé])|previsiblemente|probablemente|se estima que)\b",
    re.I,
)
_RECOMMEND = re.compile(
    r"\b(?:should|ought to|we recommend|is recommended|deber[ií]a(?:n)?|recomendamos|se "
    r"recomienda|conviene)\b",
    re.I,
)
_OBLIGATION = re.compile(
    r"\b(?:must|shall|is required to|are required to|is obliged to|are obliged to|mandatory|"
    r"may not|is prohibited|are prohibited|is responsible for|are responsible for|"
    r"deber[aá]n?|debe|deben|tiene que|tienen que|est[aá]n? obligad[oa]s?|es obligatori[oa]|"
    r"queda prohibid[oa]|se proh[ií]be|corresponde a)\b",
    re.I,
)
_DEFINITION = re.compile(
    r"(?:\bmeans\b|\bis defined as\b|\bare defined as\b|\brefers to\b|\(?(?:hereinafter|"
    r"hereafter)\b|\bse entiende por\b|\bse define como\b|\bsignifica\b|\ba (?:los )?efectos de\b"
    r"|\bse denomina\b|\(en adelante\b)",
    re.I,
)
_PROCEDURE = re.compile(
    r"\b(?:procedure|process|workflow|steps?|is submitted to|are submitted to|is reviewed by|"
    r"are reviewed by|is approved by|are approved by|procedimiento|proceso|tr[aá]mite|pasos?|"
    r"se remite|se revisa|se aprueba|se presenta ante)\b",
    re.I,
)
_YEAR = r"(?:19|20)\d{2}"
_MONTHS = (
    r"january|february|march|april|may|june|july|august|september|october|november|december|"
    r"enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|"
    r"diciembre"
)
_DATE = re.compile(
    rf"\b(?:\d{{1,2}}(?:st|nd|rd|th)?\s+(?:de\s+)?(?:{_MONTHS})|(?:{_MONTHS})\s+\d{{1,2}}\b|"
    rf"(?:{_MONTHS})\s+(?:de\s+|of\s+)?{_YEAR}|\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}/\d{{1,2}}/"
    rf"\d{{2,4}}|q[1-4]\s+{_YEAR}|{_YEAR})\b",
    re.I,
)
_NUMBER = re.compile(r"\d|%|€|\$|£|\b(?:percent|per cent|por ciento|million|billion|millones)\b",
                     re.I)  # fmt: skip
_CLAUSE_REF = re.compile(
    r"\b(?:clause|section|article|art\.|annex|appendix|schedule|table|figure|cl[aá]usula|"
    r"secci[oó]n|art[ií]culo|anexo|tabla|figura|ley|rd|real decreto)\s*\d+(?:[./]\d+)*",
    re.I,
)
# two or more capitalised words in a row ("Ministry of Health", "Ana García"): names, bodies
_ENTITY = re.compile(r"\b[A-ZÁÉÍÓÚÑ][\w&\-]+(?:\s+(?:of|de|del|la|y|and)?\s*[A-ZÁÉÍÓÚÑ][\w&\-]+)+")


def classify(text: str, profile: str) -> str | None:
    """The type of a statement (a proposal, like a model's kind: a person's kind wins). None for
    the academic profile."""
    if is_academic(profile):
        return None
    t = _LEAD_NUMBER.sub("", " ".join(text.split()))  # "3.1 Records must…": the clause number
    if _QUOTE.search(t):
        return "quote"
    if _FORECAST.search(t):
        return "opinion"
    if _RECOMMEND.search(t):
        # a recommendation is an opinion in a report; in a policy or contract it binds
        return "obligation" if profile in ("compliance", "contract") else "opinion"
    if _OBLIGATION.search(t):
        return "obligation"
    if _DEFINITION.search(t):
        return "definition"
    if _PROCEDURE.search(t):
        return "procedure"
    bare = _CLAUSE_REF.sub(" ", _DATE.sub(" ", t))
    if _NUMBER.search(bare):
        return "number"
    if _DATE.search(t):
        return "date"
    if _ENTITY.search(t):
        return "entity"
    return "fact"


def checked_types(profile: str, setting: list[str] | None) -> set[str]:
    """Which claim types are checked: the setting, else the profile's defaults."""
    if is_academic(profile):
        return set(TYPES)
    if setting:
        return {t for t in setting if t in TYPES}
    return set(DEFAULT_TYPES.get(profile, TYPES))


# ---- verdict labels (§2) -------------------------------------------------------------------
LABEL_SETS = {"compliance": "compliance", "contract": "contract"}

# label set -> language -> stored verdict (or NOT_APPLICABLE) -> word
VERDICT_WORDS: dict[str, dict[str, dict[str, str]]] = {
    "compliance": {
        "en": {"SUPPORTED": "Compliant", "PARTIALLY_SUPPORTED": "Partial",
               "CONTRADICTED": "Non-compliant", "NOT_FOUND": "Gap (no evidence)",
               "UNCHECKABLE": "Can't tell", "NOT_APPLICABLE": "N/A"},
        "es": {"SUPPORTED": "Conforme", "PARTIALLY_SUPPORTED": "Parcial",
               "CONTRADICTED": "No conforme", "NOT_FOUND": "Brecha (sin evidencia)",
               "UNCHECKABLE": "No se puede saber", "NOT_APPLICABLE": "N/A"},
    },
    "contract": {
        "en": {"SUPPORTED": "Accurate", "PARTIALLY_SUPPORTED": "Overstated",
               "CONTRADICTED": "Misstated", "NOT_FOUND": "Not in contract",
               "UNCHECKABLE": "Can't tell", "NOT_APPLICABLE": "N/A"},
        "es": {"SUPPORTED": "Exacta", "PARTIALLY_SUPPORTED": "Exagerada",
               "CONTRADICTED": "Errónea", "NOT_FOUND": "No está en el contrato",
               "UNCHECKABLE": "No se puede saber", "NOT_APPLICABLE": "N/A"},
    },
}  # fmt: skip
# the person's labels (texclaim verdict) in each label set
HUMAN_LABEL_VERDICT = {"true": "SUPPORTED", "partly": "PARTIALLY_SUPPORTED",
                       "false": "CONTRADICTED", "not-supported": "NOT_FOUND",
                       "cant-tell": "UNCHECKABLE", "not-applicable": "NOT_APPLICABLE"}  # fmt: skip


def label_set(profile: str | None) -> str:
    """general | compliance | contract."""
    return LABEL_SETS.get(profile or ACADEMIC, "general")


def verdict_words(profile: str | None, lang: str = "en") -> dict[str, str] | None:
    """Stored verdict -> word for profiles with their own labels, else None (general words)."""
    s = VERDICT_WORDS.get(label_set(profile))
    return None if s is None else s.get((lang or "en")[:2], s["en"])


def human_words(profile: str | None, lang: str = "en") -> dict[str, str] | None:
    """Verdict picker label (true, partly, …) -> word for the profile, else None."""
    w = verdict_words(profile, lang)
    return None if w is None else {k: w[v] for k, v in HUMAN_LABEL_VERDICT.items()}
