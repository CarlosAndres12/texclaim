"""Internal claims: uncited statements checked against the manuscript itself.

The manuscript becomes a pseudo-source with key `@self` (pages = top-level sections), so units,
evidence retrieval, quote verification and reports work exactly as for cited works. Candidate
sentences are screened for check-worthiness (by the model in batches, or by heuristics) and the
verdicts are cached in `internal_screen`.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Iterable

from texclaim.config import InternalSettings
from texclaim.parser import ParseResult
from texclaim.parser.claim_extractor import SELF_KEY
from texclaim.sources.extractor import ExtractedDoc, Page
from texclaim.sources.locator import SourceResult

__all__ = ["SELF_KEY", "build_self_doc", "self_result", "heuristic_worthy", "section_selected"]

SCREEN_VERSION = 1

_WORTHY = re.compile(
    r"\d|%|\b(we (show|find|found|demonstrate|prove|observe|obtain|achieve|report|conclude)"
    r"|our (results|method|model|approach|experiments|analysis|findings)"
    r"|outperform|improv|increase|decrease|reduc|higher|lower|better|worse|faster|slower"
    r"|significant|first|best|state[- ]of[- ]the[- ]art|always|never|all|every|consistently"
    r"|demonstrat|confirm|prove|evidence|shows?|suggests?|indicates?|leads? to|causes?"
    r"|mostramos|demostramos|encontramos|obtenemos|nuestro|nuestros|nuestra|mejora|aument"
    r"|disminu|reduc|mayor|menor|mejor|peor|significativ|primer|siempre|nunca|todos"
    r"|concluimos|confirma|evidencia|muestra|sugiere|indica)\b",
    re.I,
)
_NOT_WORTHY = re.compile(
    r"^(in this (paper|work|section|article)|the rest of|this (paper|section) is organized"
    r"|en este (trabajo|art[ií]culo|cap[ií]tulo)|el resto|section \d|la secci[oó]n)",
    re.I,
)


# Non-academic documents (reports, policies, contracts, news, statistics; PLAN_V4 §6.2): amounts,
# dates, changes, obligations, definitions, procedures, attributions, in English and Spanish.
_DOC_WORTHY = re.compile(
    r"\d|%|€|\$|£|\b(rose|fell|grew|declined|increased|decreased|reduced|doubled|halved|"
    r"reached|exceeded|peaked|dropped|climbed|remained|accounted for|compared with|year[- ]on[- ]"
    r"year|according to|reported|announced|approved|signed|appointed|must|shall|required|"
    r"prohibited|responsible for|means|is defined as|refers to|procedure|process|step|"
    r"always|never|all|every|none|only|first|largest|highest|lowest|record|"
    r"se redujo|redujo|aument[oó]|creci[oó]|cay[oó]|baj[oó]|subi[oó]|alcanz[oó]|super[oó]|"
    r"disminuy[oó]|se duplic[oó]|variaci[oó]n interanual|interanual|tasa|seg[uú]n|"
    r"inform[oó]|anunci[oó]|aprob[oó]|firm[oó]|deber[aá]n?|debe|deben|obligatori\w*|prohib\w*|"
    r"se entiende por|se define|procedimiento|plazo|siempre|nunca|todos|ninguno|s[oó]lo|"
    r"primer\w*|mayor|menor|r[eé]cord|millones|mill[oó]n)\b",
    re.I,
)
_DOC_NOT_WORTHY = re.compile(
    r"^(this (report|document|policy|memo|section|brief|article) (is organi[sz]ed|describes|"
    r"sets out)|the (rest|remainder) of|see (section|annex|appendix)|for more information|"
    r"contact|click|subscribe|este (informe|documento) (se organiza|describe)|para m[aá]s "
    r"informaci[oó]n|v[eé]ase)",
    re.I,
)


def heuristic_worthy(text: str, profile: str | None = None) -> bool:
    t = text.strip()
    if profile and profile != "academic":
        return not _DOC_NOT_WORTHY.search(t) and bool(_DOC_WORTHY.search(t))
    if _NOT_WORTHY.search(t):
        return False
    return bool(_WORTHY.search(t))


def section_selected(section_path: str, role: str, wanted: Iterable[str]) -> bool:
    wanted = [w.strip().lower() for w in wanted if w.strip()]
    if not wanted:
        return True
    path = (section_path or "").lower()
    for w in wanted:
        if w in ("abstract", "resumen") and role == "abstract":
            return True
        if w in ("conclusion", "conclusions", "conclusiones", "conclusión") and (
            role == "conclusion"
        ):
            return True
        if w in path:
            return True
    return False


def top_section(path: str, role: str) -> str:
    if role == "abstract" and not path:
        return "Abstract"
    return (path or "").split(" > ")[0].strip() or "Front matter"


DOC_SEP = " › "  # "pricing.md › Tariffs": a section of one document of a multi-document project


def self_title(path: str, role: str, document: str = "") -> str:
    """The `@self` page a statement's section is: its top-level section, prefixed with its
    document in a multi-document project (each document is checked against its own pages)."""
    top = top_section(path, role)
    return f"{document}{DOC_SEP}{top}" if document else top


def page_document(title: str) -> str:
    """The document of a `@self` page title ('' in a project with one manuscript)."""
    return title.split(DOC_SEP, 1)[0] if DOC_SEP in title else ""


def build_self_doc(parsed: ParseResult, spans: list | None = None) -> ExtractedDoc | None:
    """One page per top-level section, holding each paragraph once, in manuscript order.

    `spans`, when given, receives (claim, char_start, char_end): where each sentence sits in the
    document's full text (phase 24 maps the quotes of internal checks back to sentences with it).
    The text is the same with or without it, so unit keys do not change."""
    sections: dict[str, list[str]] = {}
    seen: set[tuple[str, str]] = set()
    where: dict[tuple[str, str], tuple[str, int]] = {}  # paragraph -> (section, index in it)
    claims = sorted(parsed.claims, key=lambda c: (c.file_path, c.char_start))
    order = {f.path: i for i, f in enumerate(parsed.files)}
    claims.sort(key=lambda c: (order.get(c.file_path, 1 << 30), c.char_start))
    placed: list[tuple[object, str]] = []
    for c in claims:
        if c.origin == "uncited":  # inventory only (table rows): never part of `@self`
            continue
        if c.origin == "internal" and not any(k.bib_key == SELF_KEY for k in c.citations):
            continue  # checked against a folder only (phase 27): not part of `@self` either
        para = _clean(c.para_norm or c.text_norm)
        if not para:
            continue
        placed.append((c, para))
        if (c.document, para) in seen:
            continue
        seen.add((c.document, para))
        sec = self_title(c.section_path, c.role, c.document)
        sections.setdefault(sec, []).append(para)
        where[(c.document, para)] = (sec, len(sections[sec]) - 1)
    if not sections:
        return None
    multi = any(c.document for c in parsed.claims)  # full titles: they name the document
    pages = [
        Page(i, title if multi else title[:40], f"{title}\n\n" + "\n\n".join(paras))
        for i, (title, paras) in enumerate(sections.items(), start=1)
    ]
    if spans is not None:
        para_start: dict[tuple[str, int], int] = {}
        pos = 0
        for title, paras in sections.items():
            off = pos + len(title) + 2
            for j, para in enumerate(paras):
                para_start[(title, j)] = off
                off += len(para) + 2
            pos += len(title) + 2 + sum(len(x) for x in paras) + 2 * max(len(paras) - 1, 0) + 2
        for c, para in placed:
            sentence = _clean(c.text_norm)
            at = para.find(sentence) if sentence else -1
            if at < 0:
                continue
            start = para_start[where[(c.document, para)]] + at
            spans.append((c, start, start + len(sentence)))
    return ExtractedDoc(pages, {"manuscript": True})


def _clean(text: str) -> str:
    """Citation markers out: the model should judge the manuscript's own statements."""
    return " ".join(re.sub(r"\s*\[@[^\]]*\]", "", text).split())


def self_result(conn: sqlite3.Connection, doc: ExtractedDoc, language: str | None) -> SourceResult:
    from texclaim.db.source_store import store_doc

    sha = store_doc(conn, doc)
    return SourceResult(
        SELF_KEY, "FULL_TEXT", provider="manuscript", version="self", text_sha256=sha,
        language=language,
    )  # fmt: skip


# ---- screening ----------------------------------------------------------------------------
def screen_key(text: str, profile: str | None = None) -> str:
    """The academic key is unchanged; other profiles screen differently, so the profile is part
    of their key."""
    if profile and profile != "academic":
        return hashlib.sha256(f"{SCREEN_VERSION}\0{profile}\0{text}".encode()).hexdigest()
    return hashlib.sha256(f"{SCREEN_VERSION}\0{text}".encode()).hexdigest()


def cached_screen(
    conn: sqlite3.Connection, texts: list[str], profile: str | None = None
) -> dict[str, bool]:
    out: dict[str, bool] = {}
    for t in texts:
        r = conn.execute(
            "SELECT worthy FROM internal_screen WHERE text_hash=?", (screen_key(t, profile),)
        ).fetchone()
        if r is not None:
            out[t] = bool(r["worthy"])
    return out


def store_screen(
    conn: sqlite3.Connection, decisions: dict[str, bool], method: str, profile: str | None = None
) -> None:
    with conn:
        conn.executemany(
            "INSERT OR REPLACE INTO internal_screen(text_hash, worthy, method) VALUES (?,?,?)",
            [(screen_key(t, profile), int(w), method) for t, w in decisions.items()],
        )


SCREEN_SYSTEM = """\
You select statements in a scientific manuscript that make a checkable claim: a result, a number, \
a comparison, a causal or general assertion, or a conclusion that the rest of the manuscript \
should support. Skip roadmap sentences ("In Section 3 we..."), definitions, descriptions of \
what will be done, and generic background. Reply with JSON only: {"worthy": [list of numbers]}."""


DOC_SCREEN_SYSTEM = """\
You select statements in a {what} that make a checkable claim: a fact, an amount, a percentage, \
a date, a change ("rose", "fell", "se redujo", "alcanzó", "variación interanual"), a comparison, a \
quote or an attribution ("according to", "según datos del INE"), a named person or body and \
their role, an obligation ("must", "shall", "deberá"), a definition, or the steps of a \
procedure. Skip headings, navigation and contact text, sentences that only say what the \
document will do, and opinions or forecasts that are labelled as such ("we believe", "is \
expected to", "se prevé"). Statements may be in English or Spanish. Reply with JSON only: \
{{"worthy": [list of numbers]}}."""
DOC_WHAT = {"report": "report", "compliance": "policy or compliance document",
            "contract": "contract summary or memo", "news": "news article",
            "statistics": "statistics brief"}  # fmt: skip


def screen_messages(texts: list[str], profile: str = "academic") -> list[dict]:
    body = "\n".join(f"{i}. {t}" for i, t in enumerate(texts, start=1))
    system = SCREEN_SYSTEM
    if profile and profile != "academic":
        system = DOC_SCREEN_SYSTEM.format(what=DOC_WHAT.get(profile, "document"))
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": f"STATEMENTS\n{body}"},
    ]


def parse_screen(raw: str, n: int) -> set[int] | None:
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
        return {int(i) for i in data.get("worthy", []) if 1 <= int(i) <= n}
    except (ValueError, TypeError, AttributeError):
        return None


async def screen(
    conn: sqlite3.Connection,
    texts: list[str],
    settings: InternalSettings,
    verifier=None,
    batch: int = 30,
    profile: str | None = None,
) -> tuple[dict[str, bool], float]:
    """Decisions for `texts` (cached, then model, then heuristics). Returns (decisions, cost).
    Outside the academic profile the document variant is used (its own cache key)."""
    texts = list(dict.fromkeys(texts))
    doc = bool(profile) and profile != "academic"
    if settings.screening == "none":
        return {t: True for t in texts}, 0.0
    decisions = cached_screen(conn, texts, profile)
    todo = [t for t in texts if t not in decisions]
    # Cheap prefilter: sentences with no claim signal at all never reach the model
    pre = {t: heuristic_worthy(t, profile) for t in todo}
    cost = 0.0
    use_llm = settings.screening in ("auto", "llm") and hasattr(verifier, "screen")
    if use_llm:
        candidates = [t for t in todo if pre[t]]
        llm: dict[str, bool] = {t: False for t in todo if not pre[t]}
        for i in range(0, len(candidates), batch):
            chunk = candidates[i : i + batch]
            picked, c = await (verifier.screen(chunk, profile) if doc else verifier.screen(chunk))
            cost += c or 0.0
            if picked is None:  # unparsable: fall back to heuristics for this batch
                llm.update({t: pre[t] for t in chunk})
            else:
                llm.update({t: (j in picked) for j, t in enumerate(chunk, start=1)})
        store_screen(conn, llm, "llm", profile)
        decisions.update(llm)
    else:
        store_screen(conn, pre, "heuristic", profile)
        decisions.update(pre)
    return decisions, cost


_ROLE_RANK = {"conclusion": 0, "abstract": 1, "": 2}


def select_units(
    conn: sqlite3.Connection,
    units: list,
    settings: InternalSettings,
    verifier=None,
    profile: str | None = None,
    claim_types: list[str] | None = None,
) -> tuple[list, dict]:
    """Keep cited units; keep internal units in the chosen sections that pass screening. Outside
    the academic profile, internal units whose claim type is not checked are left out first
    (texclaim.profiles.checked_types); a kind a person set always keeps its unit."""
    import asyncio

    from texclaim.profiles import checked_types, is_academic

    internal = [u for u in units if getattr(u, "origin", "cited") == "internal"]
    if not internal:
        return units, {"candidates": 0, "kept": 0, "cost": 0.0}
    chosen = [u for u in internal if section_selected(u.section_path, u.role, settings.sections)]
    if not is_academic(profile):
        wanted = checked_types(profile, claim_types)
        chosen = [u for u in chosen if u.claim_kind or (u.claim_type or "fact") in wanted]
    # Abstract and conclusion statements are always checked; the body is screened
    body = [u for u in chosen if not u.role]
    decisions, cost = asyncio.run(
        screen(conn, [u.text_norm for u in body], settings, verifier, profile=profile)
    )
    kept = [u for u in chosen if u.role or decisions.get(u.text_norm)]
    kept.sort(key=lambda u: (_ROLE_RANK.get(u.role, 2), u.order))
    # max_claims counts statements: one statement may have a `@self` and a `@corpus` unit
    statements: dict[str, None] = {}
    for u in kept:
        if len(statements) >= settings.max_claims and u.claim_hash not in statements:
            continue
        statements.setdefault(u.claim_hash, None)
    kept = [u for u in kept if u.claim_hash in statements]
    kept_n = len(statements)
    keep_keys = {u.unit_key for u in kept}
    out = [u for u in units if u.origin != "internal" or u.unit_key in keep_keys]
    n_cand = len({u.claim_hash for u in chosen})
    return out, {"candidates": n_cand, "kept": kept_n, "cost": cost}
