"""Re-anchoring verdicts whose claim was rewritten (PLAN_V4 §3.3, rules RA1-RA5).

Computed in memory when a report is built; nothing is written until the user confirms. A verdict
whose key is gone is *carried* to a new claim only when the edit is cosmetic (RA1) and the new claim
is the unique best candidate (RA2); a source-scope verdict also needs the key still cited (RA4).
Anything else similar is *suggested*, and the rest is *orphaned* (RA5). Carried verdicts count for
the claim's effective verdict, but the model still checks the new text (RA3).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

MARGIN = 5
SAME_FILE_BONUS = 5
SIMILAR = 60  # score (0-100) above which an orphan is suggested rather than listed

_TOKEN = re.compile(r"\d+(?:[.,]\d+)*|[^\W\d_]+(?:['’][^\W\d_]+)*|\w+|[^\w\s]", re.U)
_MARKER = re.compile(r"\[@[^\]]*\]|\[ref\]")

ARTICLES = {"a", "an", "the", "el", "la", "los", "las", "un", "una", "unos", "unas", "lo"}
NEGATIONS = {
    "not", "no", "never", "without", "none", "nor", "cannot", "neither", "nobody", "nothing",
    "sin", "nunca", "ni", "jamás", "ningún", "ninguno", "ninguna", "tampoco", "nada",
}  # fmt: skip
QUANTIFIERS = {
    "always", "usually", "often", "sometimes", "rarely", "seldom", "occasionally", "all",
    "every", "each", "some", "most", "many", "few", "any", "only", "mostly", "generally",
    "typically", "likely", "unlikely", "possibly", "probably", "perhaps", "almost", "nearly",
    "approximately", "roughly",
    "siempre", "normalmente", "generalmente", "habitualmente", "frecuentemente", "todos",
    "todas", "todo", "toda", "algunos", "algunas", "algún", "alguna", "muchos", "muchas",
    "pocos", "pocas", "solo", "sólo", "únicamente", "casi", "quizá", "quizás",
    "probablemente", "posiblemente", "aproximadamente",
}  # fmt: skip
MODALS = {
    "may", "might", "must", "shall", "should", "can", "could", "will", "would",
    "puede", "pueden", "podría", "podrían", "podrá", "podrán", "debe", "deben", "deberá",
    "deberán", "debería", "deberían",
}  # fmt: skip
DIRECTION = {
    "more", "less", "fewer", "greater", "higher", "lower", "larger", "smaller", "better",
    "worse", "faster", "slower", "longer", "shorter", "most", "least", "best", "worst",
    "increase", "increases", "increased", "increasing", "decrease", "decreases", "decreased",
    "decreasing", "rise", "rises", "rose", "risen", "fall", "falls", "fell", "fallen", "grow",
    "grows", "grew", "grown", "decline", "declines", "declined", "improve", "improves",
    "improved", "reduce", "reduces", "reduced", "above", "below", "before", "after", "up",
    "down", "over", "under", "exceed", "exceeds", "exceeded", "outperform", "outperforms",
    "outperformed", "doubled", "halved",
    "más", "menos", "mayor", "menor", "mejor", "peor", "superior", "inferior", "aumenta",
    "aumentó", "aumentan", "aumentaron", "disminuye", "disminuyó", "disminuyen",
    "disminuyeron", "sube", "subió", "baja", "bajó", "crece", "creció", "cae", "cayó",
    "mejora", "mejoró", "empeora", "empeoró", "redujo", "antes", "después",
}  # fmt: skip
PROTECTED_WORDS = NEGATIONS | QUANTIFIERS | MODALS | DIRECTION


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(_MARKER.sub(" ", text or ""))


def _is_number(t: str) -> bool:
    return t[:1].isdigit()


def _norm_number(t: str) -> str:
    return t.replace(",", ".")


def _is_punct(t: str) -> bool:
    return not any(ch.isalnum() for ch in t)


def protected(toks: list[str]) -> list[str]:
    """The tokens that must survive unchanged and in order: numbers with their unit, negations,
    quantifiers and hedges, modals, comparatives and direction words, named entities."""
    out: list[str] = []
    start = True  # sentence start: a capital letter there is not a name
    for i, t in enumerate(toks):
        low = t.lower()
        if _is_number(t):
            unit = toks[i + 1] if i + 1 < len(toks) else ""
            out.append(_norm_number(t))
            if unit and (unit == "%" or (unit.isalpha() and len(unit) <= 4 and unit.lower()
                                         not in ARTICLES | PROTECTED_WORDS)):  # fmt: skip
                out.append("unit:" + unit.lower())
        elif low in PROTECTED_WORDS or low.endswith("n't"):
            out.append(low)
        elif t[:1].isupper() and (not start or (len(t) > 1 and t.isupper())):
            out.append("name:" + low)
        start = t in (".", "!", "?", ":", ";")
    return out


def _edit_distance(a: str, b: str, cap: int = 3) -> int:
    if abs(len(a) - len(b)) > cap:
        return cap
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return min(prev[-1], cap)


def _cosmetic_token(t: str) -> bool:
    return _is_punct(t) or t.lower() in ARTICLES


def is_cosmetic(old: str, new: str) -> bool:
    """RA1: every change is punctuation, case, markup, an article or a small typo, and the
    protected tokens are identical and in the same order."""
    a, b = tokens(old), tokens(new)
    if protected(a) != protected(b):
        return False
    la = [_norm_number(t) if _is_number(t) else t.lower() for t in a]
    lb = [_norm_number(t) if _is_number(t) else t.lower() for t in b]
    for op, i1, i2, j1, j2 in SequenceMatcher(None, la, lb, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        olds, news = la[i1:i2], lb[j1:j2]
        if op == "replace" and len(olds) == len(news):
            for x, y in zip(olds, news, strict=True):
                if _cosmetic_token(x) and _cosmetic_token(y):
                    continue
                if (x in PROTECTED_WORDS or y in PROTECTED_WORDS or _is_number(x)
                        or _is_number(y) or min(len(x), len(y)) < 4
                        or _edit_distance(x, y) > 2):  # fmt: skip
                    return False
            continue
        if not all(_cosmetic_token(t) for t in olds + news):
            return False
    return True


def score(old: str, new: str) -> float:
    a = [t.lower() for t in tokens(old) if not _is_punct(t)]
    b = [t.lower() for t in tokens(new) if not _is_punct(t)]
    if not a or not b:
        return 0.0
    return 100.0 * SequenceMatcher(None, a, b, autojunk=False).ratio()


@dataclass
class Candidate:
    key: str
    text: str
    file: str
    line: int
    order: int
    prev: str = ""
    next: str = ""
    bib_keys: list[str] = field(default_factory=list)


@dataclass
class Placement:
    target: str  # the stored target (old key, or old key|source)
    record: dict
    status: str  # carried | suggested | orphaned
    candidate: str | None = None  # the new claim key
    reason: str = ""  # cosmetic | changed | similar | split | merge | not_cited | moved | none
    score: float = 0.0
    new_text: str = ""

    @property
    def default_action(self) -> str:
        if self.status == "carried":
            return "confirm"
        if self.status == "suggested":
            return "delete" if self.reason == "changed" else "attach"
        return "delete"

    def to_json(self) -> dict:
        r = self.record
        return {
            "target": self.target, "claim": r.get("claim"), "scope": r.get("scope", "claim"),
            "source": r.get("source"), "status": self.status, "candidate": self.candidate,
            "reason": self.reason, "score": round(self.score, 1),
            "default_action": self.default_action, "old_text": r.get("text") or "",
            "new_text": self.new_text, "verdict": r.get("verdict"), "label": r.get("label"),
            "note": r.get("note"), "file": r.get("file"), "line": r.get("line"),
        }  # fmt: skip


def _neighbours_match(rec: dict, c: Candidate) -> int:
    return int(bool(rec.get("prev")) and rec.get("prev") == c.prev) + int(
        bool(rec.get("next")) and rec.get("next") == c.next
    )


def _moved_copy(rec: dict, by_key: dict[str, Candidate], copies: dict[str, list[Candidate]]):
    """For texts that occur several times: the key may now name another copy (an earlier copy was
    deleted, so ordinals shifted). Returns the copy whose neighbours match, if it differs."""
    base = rec["claim"].partition("#")[0]
    group = copies.get(base, [])
    here = by_key.get(rec["claim"])
    if (rec.get("copies") or 1) <= 1 and len(group) <= 1:
        return None
    if here is not None and (_neighbours_match(rec, here) or not (rec.get("prev")
                                                                  or rec.get("next"))):  # fmt: skip
        return None
    best = [c for c in group if _neighbours_match(rec, c)]
    best.sort(key=lambda c: (-_neighbours_match(rec, c), c.order))
    return best[0] if best else ("gone" if here is None else "unsure")


def reanchor(records: dict[str, dict], claims: list[Candidate]) -> tuple[list[Placement], set[str]]:
    """Placements for the records whose claim is gone (or whose copy moved). Returns them and the
    set of targets that still apply where they are."""
    by_key = {c.key: c for c in claims}
    copies: dict[str, list[Candidate]] = {}
    for c in claims:
        copies.setdefault(c.key.partition("#")[0], []).append(c)
    placements: list[Placement] = []
    staying: set[str] = set()
    taken = set(records)
    pending: list[tuple[str, dict]] = []
    for tgt, rec in records.items():
        if not rec.get("claim"):
            continue
        moved = _moved_copy(rec, by_key, copies)
        if moved is None:
            if rec["claim"] in by_key:
                staying.add(tgt)
            else:
                pending.append((tgt, rec))
            continue
        if moved == "gone":
            pending.append((tgt, rec))
        elif moved == "unsure":  # neighbours match no copy: ask
            c = by_key[rec["claim"]]
            placements.append(Placement(tgt, rec, "suggested", c.key, "moved", 100.0, c.text))
        else:
            new_tgt = _retarget(rec, moved.key)
            if new_tgt in taken:
                placements.append(Placement(tgt, rec, "orphaned", None, "none"))
            else:
                placements.append(Placement(tgt, rec, "carried", moved.key, "moved", 100.0,
                                            moved.text))  # fmt: skip
                taken.add(new_tgt)

    best_for: dict[str, list[Placement]] = {}
    for tgt, rec in pending:
        p = _place(tgt, rec, claims, taken)
        placements.append(p)
        if p.candidate and p.status != "orphaned":
            best_for.setdefault(_retarget(rec, p.candidate), []).append(p)
            if p.status == "carried":
                taken.add(_retarget(rec, p.candidate))
    for group in best_for.values():  # two old verdicts on one new claim: a merge, never carried
        if len(group) > 1:
            for p in group:
                p.status, p.reason = "suggested", "merge"
    return placements, staying


def _retarget(rec: dict, key: str) -> str:
    return f"{key}|{rec['source']}" if rec.get("scope") == "source" and rec.get("source") else key


def _place(tgt: str, rec: dict, claims: list[Candidate], taken: set[str]) -> Placement:
    old = rec.get("text") or ""
    scored = []
    for c in claims:
        s = score(old, c.text)
        bonus = SAME_FILE_BONUS if rec.get("file") and rec.get("file") == c.file else 0
        scored.append((s + bonus, s, _neighbours_match(rec, c), -c.order, c))
    if not scored:
        return Placement(tgt, rec, "orphaned")
    scored.sort(key=lambda x: (x[0], x[2], x[3]), reverse=True)
    total, raw, _, _, best = scored[0]
    others = [x for x in scored[1:] if x[4].text != best.text]
    margin = total - (others[0][0] if others else 0.0)
    if raw < SIMILAR:
        split = _split(old, best, claims)
        if split:
            return Placement(tgt, rec, "suggested", best.key, "split", split, best.text)
        return Placement(tgt, rec, "orphaned", None, "none", raw)
    split = _split(old, best, claims)
    if split and split > raw + 10:
        return Placement(tgt, rec, "suggested", best.key, "split", split, best.text)
    if not is_cosmetic(old, best.text):
        changed = protected(tokens(old)) != protected(tokens(best.text))
        return Placement(tgt, rec, "suggested", best.key, "changed" if changed else "similar",
                         raw, best.text)  # fmt: skip
    if rec.get("scope") == "source" and rec.get("source") not in best.bib_keys:
        return Placement(tgt, rec, "suggested", best.key, "not_cited", raw, best.text)
    if margin < MARGIN or _retarget(rec, best.key) in taken:
        return Placement(tgt, rec, "suggested", best.key, "similar", raw, best.text)
    return Placement(tgt, rec, "carried", best.key, "cosmetic", raw, best.text)


def _split(old: str, best: Candidate, claims: list[Candidate]) -> float:
    """Score of `best` joined with its neighbour in reading order, when that explains the old text
    much better than `best` alone (the sentence was split in two)."""
    by_order = {c.order: c for c in claims}
    out = 0.0
    for other in (by_order.get(best.order + 1), by_order.get(best.order - 1)):
        if other is None or other.file != best.file:
            continue
        joined = f"{best.text} {other.text}" if other.order > best.order else (
            f"{other.text} {best.text}")  # fmt: skip
        out = max(out, score(old, joined))
    alone = score(old, best.text)
    return out if out >= 85 and out > alone + 10 else 0.0
