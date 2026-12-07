"""People's names and roles: one person written several ways ("Councillor Daniel Reyes", "Reyes",
"DANIEL REYES", "the councillor"), in English and Spanish."""

from __future__ import annotations

import re
import unicodedata

ROLES = (
    "councillor", "councilor", "mayor", "minister", "secretary", "president", "chair", "chairman",
    "chairwoman", "chairperson", "director", "spokesperson", "spokesman", "spokeswoman", "ceo",
    "chief executive", "executive", "manager", "governor", "senator", "deputy", "commissioner",
    "professor", "officer", "head", "founder", "leader", "coordinator", "inspector", "chief",
    "alcalde", "alcaldesa", "ministro", "ministra", "concejal", "concejala", "consejero",
    "consejera", "presidente", "presidenta", "directora", "portavoz", "secretario", "secretaria",
    "delegado", "delegada", "gerente", "jefe", "jefa", "responsable", "teniente de alcalde",
)  # fmt: skip
ROLE_WORDS = "|".join(sorted((re.escape(r) for r in ROLES), key=len, reverse=True))
TITLES = {
    "mr", "mrs", "ms", "miss", "dr", "prof", "sir", "dame", "lord", "lady", "sr", "sra", "srta",
    "don", "dona", "doña", "hon", "rev", "cllr", "the", "el", "la", "a", "an",
} | {w for r in ROLES for w in r.split()}  # fmt: skip
PRONOUNS = {"he", "she", "they", "él", "ella", "ellos", "ellas", "el"}
_GENERIC = {"speaker", "interviewer", "moderator", "host", "reporter", "journalist", "question",
            "q", "a", "unknown", "audience", "voice", "male", "female", "orador", "oradora",
            "periodista", "entrevistador", "entrevistadora", "moderador", "moderadora",
            "pregunta"}  # fmt: skip


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(ch for ch in s if not unicodedata.combining(ch)).lower()


def tokens(name: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:['’][a-z]+)?", fold(name))


def canon(name: str) -> list[str]:
    """The name's own words, titles and roles left out ("Councillor Daniel Reyes" → daniel,
    reyes). A phrase after "of"/"de" (an organisation) is left out too."""
    t = tokens(re.split(r"\s+(?:of|from|at|for)\s+|,", name or "", maxsplit=1)[0])
    out = [w for w in t if w not in TITLES and w not in ("de", "del", "y", "van", "von", "da")]
    return out


def is_pronoun(name: str) -> bool:
    return fold(name).strip() in PRONOUNS


def roles_in(name: str) -> set[str]:
    f = " " + " ".join(tokens(name)) + " "
    return {r for r in ROLES if f" {r} " in f}


def is_role(name: str) -> bool:
    """A role without a name ("the mayor", "la portavoz del ministerio")."""
    return bool(roles_in(name)) and not canon(re.sub(r"\s+(?:of|de|del)\s+.*$", "", name))


def is_generic_label(label: str) -> bool:
    t = tokens(label)
    return not t or all(w in _GENERIC or w.isdigit() for w in t)


def same_person(a: str, b: str) -> bool:
    """Whether two ways of writing a name are the same person: the surname (last own word) of the
    shorter appears in the longer, and first names, when both have one, agree (an initial is
    enough)."""
    ca, cb = canon(a), canon(b)
    if not ca or not cb:
        ra, rb = roles_in(a), roles_in(b)
        return bool(ra & rb) and (not ca or not cb)
    short, long_ = (ca, cb) if len(ca) <= len(cb) else (cb, ca)
    if short[-1] not in long_:
        return False
    if len(short) >= 2:
        f1 = short[0]
        if f1 not in long_ and not any(
            (len(f1) == 1 and w.startswith(f1)) or (len(w) == 1 and f1.startswith(w)) for w in long_
        ):
            return False
    return True


def display(name: str) -> str:
    """'DANIEL REYES' → 'Daniel Reyes'; others unchanged."""
    if name.isupper() and len(name) > 3:
        return " ".join(w.capitalize() for w in name.split())
    return name


def is_numbered_label(label: str) -> bool:
    """ "Speaker 2", "SPEAKER_03", "S1", "Unknown": a label that only a person can name."""
    return bool(
        re.fullmatch(
            r"(?:speaker|orador|oradora|hablante|voice|voz|s)[\s_-]*\d+|"
            r"\d+|unknown|desconocido",
            fold(label).strip(),
        )
    )
