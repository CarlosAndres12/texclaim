"""Deterministic alignment of a quotation against transcript turns (PLAN_V4 §6.7).

Words are compared case- and accent-insensitively, punctuation ignored. An ellipsis (`...`, `…`,
`[...]`) lets words be left out between two parts (up to 120 words, same turn); words in square
brackets are the writer's and may stand for up to 6 words of the speaker's. Outcomes:

- `verbatim`: every part found in order in a turn of the quoted speaker → SUPPORTED, no model
  call.
- `wrong_speaker`: found word for word, only in turns of another (named) speaker → CONTRADICTED /
  WRONG_SPEAKER, no model call.
- `unmapped`: found word for word under a label not mapped to a name ("Speaker 2") →
  UNCHECKABLE / SPEAKER_NOT_MAPPED.
- `context`: verbatim, but a short partial quote whose sentence distances the speaker from the
  words ("critics call it …", "it is not …") → model, with the full sentence: OUT_OF_CONTEXT when
  the meaning changes.
- `near`: at least 60% of the words in order (a word diff is given) → model: MISQUOTED when the
  meaning changes.
- `translated`: the quote is in another language than the speaker's transcript → model, as a
  translated quote.
- `not_in_transcript`: the speaker speaks in a transcript in the quote's language, and the words
  are not there → NOT_FOUND / NOT_IN_TRANSCRIPT.
- `none`: the speaker is in no transcript and nobody said the words → no quote check (the
  statement is checked as before).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from texclaim.quotes import names
from texclaim.quotes.transcripts import Transcript, Turn
from texclaim.text_utils import detect_language

NEAR = 0.6
BRACKET_GAP = 6
ELLIPSIS_GAP = 120
BEFORE_WORDS = 5  # distancing words count only this close before a partial quote
_TOKEN = re.compile(r"\d+(?:[.,]\d+)*|[^\W\d_]+(?:['’][^\W\d_]+)*", re.UNICODE)
_ELLIPSIS = re.compile(r"\s*(?:\[\s*(?:\.\.\.|…)\s*\]|\(\s*(?:\.\.\.|…)\s*\)|\.\.\.|…)\s*")
_BRACKET = re.compile(r"\[[^\]]*\]")
_DISTANCE_BEFORE = re.compile(
    r"\b(?:not|never|no|nobody|none|nothing|isn't|wasn't|aren't|don't|doesn't|didn't|won't|"
    r"wouldn't|cannot|can't|some people|some|critics|opponents|others|they|people|call|calls|"
    r"called|say|says|said|claim|claims|claimed|accuse|accused|so-called|wrong|far from|rather "
    r"than|instead of|if|whether|nunca|algunos|algunas|cr[ií]ticos|dicen|llaman|llamaron|"
    r"acusan|lejos de|en lugar de|si)\b",
    re.I,
)
_DISTANCE_AFTER = re.compile(r"^\W*(?:but|however|yet|although|though|pero|sin embargo|aunque)\b",
                             re.I)  # fmt: skip


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(ch for ch in s if not unicodedata.combining(ch)).lower().replace("’", "'")


def words(text: str) -> list[str]:
    return [m.group(0) for m in _TOKEN.finditer(text or "")]


def toks(text: str) -> list[str]:
    return [fold(w).replace(",", ".") for w in words(text)]


@dataclass
class Part:
    kind: str  # seg | gap
    tokens: list[str] = field(default_factory=list)
    max_gap: int = 0


def parts(quote: str) -> list[Part]:
    """The quote as segments and gaps (ellipses and bracketed insertions)."""
    out: list[Part] = []
    pos = 0
    pieces = []
    for m in re.finditer(rf"{_ELLIPSIS.pattern}|{_BRACKET.pattern}", quote):
        pieces.append((quote[pos : m.start()], m.group(0)))
        pos = m.end()
    pieces.append((quote[pos:], ""))
    for text, sep in pieces:
        t = toks(text)
        if t:
            out.append(Part("seg", t))
        if sep:
            gap = BRACKET_GAP if sep.strip().startswith("[") and not re.search(r"\.\.\.|…", sep) \
                else ELLIPSIS_GAP  # fmt: skip
            if out and out[-1].kind == "gap":
                out[-1].max_gap = max(out[-1].max_gap, gap)
            else:
                out.append(Part("gap", max_gap=gap))
    while out and out[-1].kind == "gap":
        out.pop()
    return out


def plain_tokens(quote: str) -> list[str]:
    """The quote's own words (bracketed insertions left out)."""
    return toks(_BRACKET.sub(" ", _ELLIPSIS.sub(" ", quote)))


@dataclass
class TurnWords:
    turn: Turn
    tokens: list[str]
    line_of: list[int]  # token -> index of its line in the turn
    shown: list[str]  # the words as written


def turn_words(turn: Turn) -> TurnWords:
    tk, line_of, shown = [], [], []
    for i, ln in enumerate(turn.lines):
        for w in words(ln.text):
            tk.append(fold(w).replace(",", "."))
            line_of.append(i)
            shown.append(w)
    return TurnWords(turn, tk, line_of, shown)


def _find(seq: list[str], sub: list[str], lo: int, hi: int) -> list[int]:
    n = len(sub)
    return [p for p in range(lo, min(hi, len(seq) - n) + 1) if seq[p : p + n] == sub]


def exact(ps: list[Part], tw: TurnWords) -> tuple[int, int] | None:
    """(first, last+1) token positions of the quote in the turn, or None."""
    segs = [p for p in ps if p.kind == "seg"]
    if not segs:
        return None

    def rec(i: int, lo: int, hi: int, first: int | None) -> tuple[int, int] | None:
        part = ps[i]
        if part.kind == "gap":  # a leading bracket may stand anywhere before the first words
            return rec(i + 1, lo, len(tw.tokens) if i == 0 else lo + part.max_gap, first)
        for p in _find(tw.tokens, part.tokens, lo, hi):
            f = p if first is None else first
            end = p + len(part.tokens)
            if i + 1 == len(ps):
                return f, end
            got = rec(i + 1, end, end, f)
            if got:
                return got
        return None

    return rec(0, 0, len(tw.tokens), None)


def fuzzy(q: list[str], tw: TurnWords) -> tuple[float, int, int]:
    """(ratio, first, last+1) of the best window of the turn for the quote's words."""
    t = tw.tokens
    if not q or not t:
        return 0.0, 0, 0
    if len(set(q) & set(t)) < max(2, 0.4 * len(set(q))):
        return 0.0, 0, 0
    best = (0.0, 0, 0)
    n = len(q)
    for size in range(max(1, n - 3), n + 4):
        for p in range(0, max(1, len(t) - size + 1)):
            w = t[p : p + size]
            sm = SequenceMatcher(None, q, w, autojunk=False)
            if sm.real_quick_ratio() <= best[0] or sm.quick_ratio() <= best[0]:
                continue
            r = sm.ratio()
            if r > best[0]:
                best = (r, p, p + len(w))
    return best


def diff(quote_words: list[str], tw: TurnWords, a: int, b: int) -> list[dict]:
    """Word diff from the transcript's words (`said`) to the quote's (`quoted`)."""
    q = [fold(w).replace(",", ".") for w in quote_words]
    t = tw.tokens[a:b]
    out = []
    for op, i1, i2, j1, j2 in SequenceMatcher(None, t, q, autojunk=False).get_opcodes():
        out.append({"op": op, "said": " ".join(tw.shown[a + i1 : a + i2]),
                    "quoted": " ".join(quote_words[j1:j2])})  # fmt: skip
    return out


def diff_text(ops: list[dict]) -> str:
    """'the scheme [-will not-] {+will+} raise fares' (said → quoted)."""
    out = []
    for o in ops:
        if o["op"] == "equal":
            out.append(o["said"])
            continue
        if o["said"]:
            out.append(f"[-{o['said']}-]")
        if o["quoted"]:
            out.append(f"{{+{o['quoted']}+}}")
    return " ".join(out)


def sentence_around(tw: TurnWords, a: int, b: int) -> tuple[str, str, str, int]:
    """(before, matched, after) words of the speaker's sentence holding tokens a..b, and the
    sentence's length in words."""
    text = tw.turn.text
    bounds = [0] + [m.end() for m in re.finditer(r"[.!?]+(?=\s|$)", text)] + [len(text)]
    # map token positions to character offsets of the joined turn text
    offs = [m.start() for m in _TOKEN.finditer(text)]
    if not offs or a >= len(offs):
        return "", "", "", 0
    c0, c1 = offs[a], offs[min(b, len(offs)) - 1]
    s0 = max(x for x in bounds if x <= c0)
    s1 = min((x for x in bounds if x > c1), default=len(text))
    sentence = text[s0:s1]
    before = text[s0:c0]
    end = offs[b - 1] + len(words(text[offs[b - 1] :])[0]) if b - 1 < len(offs) else s1
    after = text[end:s1]
    return before, text[c0:end], after, len(words(sentence))


def out_of_context(tw: TurnWords, a: int, b: int, n_quote: int) -> str | None:
    """Why a verbatim partial quote may be out of context (the speaker's full sentence), or None."""
    before, _m, after, n_sentence = sentence_around(tw, a, b)
    if n_sentence <= n_quote + 2:
        return None
    near = " ".join(before.split()[-BEFORE_WORDS:])  # the words just before the quote
    if _DISTANCE_BEFORE.search(near) or _DISTANCE_AFTER.search(after) or after.strip(
            ).endswith("?"):  # fmt: skip
        return (before + _m + after).strip()
    return None


@dataclass
class Hit:
    transcript: Transcript
    tw: TurnWords
    a: int
    b: int
    score: float
    exact: bool

    @property
    def label(self) -> str:
        return self.tw.turn.label

    @property
    def person(self) -> str:
        return self.transcript.labels.get(self.label, "")


def is_speaker(speaker: str, t: Transcript, label: str) -> bool:
    person = t.labels.get(label, "")
    if person and names.same_person(speaker, person):
        return True
    return bool(label) and not names.is_generic_label(label) and names.same_person(speaker, label)


def speaks_in(speaker: str, t: Transcript) -> bool:
    return any(is_speaker(speaker, t, lab) for lab in t.speakers())


@dataclass
class Alignment:
    status: str
    hit: Hit | None = None
    others: list[Hit] = field(default_factory=list)  # word-for-word matches by other speakers
    context: str | None = None  # the full sentence for `context`
    translated_turns: list[tuple[Transcript, Turn]] = field(default_factory=list)


def align(quote: str, speaker: str, language: str, transcripts: list[Transcript]) -> Alignment:
    ps = parts(quote)
    q = plain_tokens(quote)
    if len(q) < 3 or not transcripts:
        return Alignment("none")
    exact_hits: list[Hit] = []
    near_hits: list[Hit] = []
    for t in transcripts:
        for turn in t.turns:
            tw = turn_words(turn)
            got = exact(ps, tw)
            if got:
                exact_hits.append(Hit(t, tw, got[0], got[1], 1.0, True))
                continue
            r, a, b = fuzzy(q, tw)
            if r >= NEAR and (b - a) >= 3:
                near_hits.append(Hit(t, tw, a, b, r, False))
    mine = [h for h in exact_hits if is_speaker(speaker, h.transcript, h.label)]
    if mine:
        h = mine[0]
        n_quote = len(q)
        ctx = out_of_context(h.tw, h.a, h.b, n_quote) if n_quote <= 12 else None
        if ctx:
            return Alignment("context", h, context=ctx)
        return Alignment("verbatim", h)
    near_mine = sorted((h for h in near_hits if is_speaker(speaker, h.transcript, h.label)),
                       key=lambda h: -h.score)  # fmt: skip
    if exact_hits:
        named = [h for h in exact_hits if h.person or not names.is_generic_label(h.label)]
        if near_mine and near_mine[0].score >= 0.85:
            return Alignment("near", near_mine[0], others=exact_hits)
        if named:
            return Alignment("wrong_speaker", named[0], others=exact_hits)
        return Alignment("unmapped", exact_hits[0], others=exact_hits)
    if near_mine:
        return Alignment("near", near_mine[0])
    if near_hits:  # close words by someone else: the model judges words and speaker
        best = max(near_hits, key=lambda h: h.score)
        if speaker and not any(speaks_in(speaker, t) for t in transcripts):
            return Alignment("near", best)
        if best.score >= 0.8:
            return Alignment("near", best)
    lang = (language or "en")[:2]
    own: dict[str, list[tuple[Transcript, Turn]]] = {}  # the speaker's turns by their language
    for t in transcripts:
        mine_t = [x for x in t.turns if is_speaker(speaker, t, x.label)]
        if mine_t:
            spoken = detect_language(" ".join(x.text for x in mine_t)[:5000]) or t.language
            own.setdefault(spoken[:2], []).extend((t, x) for x in mine_t)
    other = [tx for lg, txs in own.items() if lg != lang for tx in txs]
    if other and lang not in own:
        return Alignment("translated", translated_turns=_rank(quote, other))
    if lang in own:
        return Alignment("not_in_transcript")
    return Alignment("none")


def _rank(quote: str, turns: list[tuple[Transcript, Turn]], keep: int = 4):
    """A speaker's turns most likely to hold a translated quote: shared numbers, names and word
    beginnings (cognates), in transcript order."""
    qn = set(re.findall(r"\d+(?:[.,]\d+)?", quote))
    qc = {w[:5] for w in toks(quote) if len(w) >= 5}
    scored = []
    for i, (t, x) in enumerate(turns):
        text = x.text
        tn = set(re.findall(r"\d+(?:[.,]\d+)?", text))
        tc = {w[:5] for w in toks(text) if len(w) >= 5}
        scored.append((-(3 * len(qn & tn) + len(qc & tc)), i, t, x))
    scored.sort(key=lambda s: (s[0], s[1]))
    best = sorted(scored[:keep], key=lambda s: s[1])
    return [(t, x) for _s, _i, t, x in best]
