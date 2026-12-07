"""Quotations with a speaker in a statement (PLAN_V4 §6.7).

A quotation is text between quotation marks (“ ”, « », ‘ ’, " ", „ “) of at least three words
(shorter quoted words are terms or scare quotes). Its speaker comes from the surrounding text of
the same sentence, nearest first:

- after the quote: `"…," said X`, `"…," X said`, `"…" —dijo X—`, `"…", afirmó X`;
- before it: `X said (that) "…"`, `X, the mayor, told reporters: "…"`, `X of the Alliance said the
  scheme "…"` (a partial quote), `according to X, "…"`, `según X, «…»`, `X: "…"`;
- a pronoun ("he added", "she said", "añadió") or no speaker in the sentence: the last speaker
  named before it in the document.

Speaker names keep their titles as written; `names.canon` strips them for comparison. Partial
quotes (words quoted inside a sentence of the writer's) are marked, since their context matters.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from texclaim.quotes import names
from texclaim.text_utils import detect_language

# opening mark -> closing marks
_PAIRS = {"“": "”", "«": "»", "„": "“”", "‘": "’", '"': '"', "‹": "›", "”": "”"}
MIN_WORDS = 3

_VERBS_EN = (
    r"said|says|say|added|adds|told|tells|explained|explains|insisted|insists|warned|warns|"
    r"stated|states|replied|recalled|noted|notes|declared|admitted|admits|argued|argues|claimed|"
    r"claims|acknowledged|conceded|wrote|writes|asked|promised|announced|remarked|continued|"
    r"commented|stressed|maintained|answered|responded|joked|predicted|suggested|confirmed|"
    r"conceded|went on|put it"
)
_VERBS_ES = (
    r"dijo|dice|afirm[oó]|afirma|añadi[oó]|añade|explic[oó]|explica|asegur[oó]|asegura|"
    r"declar[oó]|declara|señal[oó]|señala|indic[oó]|indica|advirti[oó]|advierte|insisti[oó]|"
    r"respondi[oó]|reconoci[oó]|reconoce|sostuvo|sostiene|admiti[oó]|prometi[oó]|anunci[oó]|"
    r"coment[oó]|subray[oó]|record[oó]|remarc[oó]|apunt[oó]|zanj[oó]|concluy[oó]|precis[oó]"
)
VERB = rf"(?:{_VERBS_EN}|{_VERBS_ES})"
_CAP = r"[A-ZÁÉÍÓÚÑÜ][\w'’\-]*\.?"
_PARTICLE = r"(?:de|del|la|las|los|van|von|da|di|du|le|y|al)"
NAME = rf"{_CAP}(?:\s+(?:{_PARTICLE}\s+)*{_CAP}){{0,4}}"
ROLE = (
    rf"(?i:the|a|an|el|la|los|las|un|una)\s+(?:(?:{_CAP}|[a-záéíóúñ'’\-]+)\s+){{0,2}}"
    rf"(?i:{names.ROLE_WORDS})(?:\s+{NAME})?"
    rf"(?:\s+(?:of|for|de|del)\s+(?:the\s+|la\s+|el\s+)?{NAME})?"
)
PRONOUN = r"(?:he|she|they|él|ella|ellos|ellas)"
_LEAD_WORDS = {"the", "but", "and", "in", "however", "yet", "so", "then", "pero", "y", "sin",
               "embargo", "también", "also", "still", "now", "later", "earlier", "asked",
               "when", "cuando", "while", "mientras"}  # fmt: skip

_AFTER_INVERTED = re.compile(
    rf"^\s*[,.;:!?]?\s*[—–-]?\s*(?:{VERB})\s+(?P<who>{ROLE}|{NAME})", re.UNICODE
)
_AFTER_SUBJECT = re.compile(
    rf"^\s*[,.;:!?]?\s*[—–-]?\s*(?P<who>{ROLE}|{NAME}|{PRONOUN})\s+(?:\w+(?:ly|mente)\s+)?"
    rf"(?:{VERB})\b",
    re.I | re.UNICODE,
)
_AFTER_ES_VERB_ONLY = re.compile(rf"^\s*[,.;:]?\s*[—–-]?\s*(?:{_VERBS_ES})\b", re.I)
_BEFORE_SUBJECT = re.compile(
    rf"(?P<who>{ROLE}|{NAME}|\b{PRONOUN})"
    rf"(?:\s*,(?P<app>[^,]{{1,90}}),|\s+(?:of|from|at|de|del)\s+(?:the\s+|la\s+|el\s+)?[^,.;:“”«»\"]{{1,70}}?)?"
    rf"\s+(?:\w+(?:ly|mente)\s+)?(?:{VERB})\b(?:\s+(?:\w+\s+){{0,2}}?(?:that|que))?",
    re.UNICODE,
)
_BEFORE_ACCORDING = re.compile(
    rf"(?i:according to|in the words of|as|seg[uú]n|en palabras de)\s+(?P<who>{ROLE}|{NAME})",
    re.UNICODE,
)
_BEFORE_COLON = re.compile(rf"(?P<who>{NAME})\s*:\s*$", re.UNICODE)
_PRONOUNS = {"he", "she", "they", "él", "ella", "ellos", "ellas"}
_SENT_END = re.compile(r"(?<=[.!?])\s+(?=[\"“«‘A-ZÁÉÍÓÚÑ¿¡])")


@dataclass
class Quotation:
    text: str  # the quoted words, without the marks
    start: int  # offsets of the quoted words in the statement
    end: int
    speaker: str = ""  # as written, titles kept ("Councillor Daniel Reyes", "the mayor")
    how: str = ""  # after | before | according | colon | previous | pronoun
    partial: bool = False  # words quoted inside the writer's own sentence
    language: str = "en"

    def to_json(self) -> dict:
        return asdict(self)


def spans(text: str) -> list[tuple[int, int, str]]:
    """(start, end, mark) of the quoted parts of a text (offsets of the words inside)."""
    out: list[tuple[int, int, str]] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        closers = _PAIRS.get(ch)
        if closers is None or (ch == "”" and not _straight_like(text, i)):
            i += 1
            continue
        if ch in "‘'" and i > 0 and text[i - 1].isalnum():  # an apostrophe
            i += 1
            continue
        j = i + 1
        while j < n:
            c = text[j]
            if c in closers and not (c == "’" and j + 1 < n and text[j + 1].isalpha()
                                     and text[j - 1].isalpha()):  # fmt: skip
                break
            if c == "\n" and j + 1 < n and text[j + 1] == "\n":
                j = n
                break
            j += 1
        if j >= n:
            if ch in "“«„":  # an unclosed quote runs to the end (it continues in the next one)
                out.append((i + 1, n, ch))
            i += 1
            continue
        out.append((i + 1, j, ch))
        i = j + 1
    return out


def _straight_like(text: str, i: int) -> bool:
    """A right double quote used as an opening mark (some sites use ” on both sides)."""
    return (i == 0 or not text[i - 1].isalnum()) and i + 1 < len(text) and text[i + 1].isalnum()


def _sentence_bounds(text: str, a: int, b: int) -> tuple[int, int]:
    starts = [0] + [m.end() for m in _SENT_END.finditer(text)]
    s0 = max((s for s in starts if s <= a - 1), default=0)
    ends = [m.start() for m in _SENT_END.finditer(text)] + [len(text)]
    s1 = min((e for e in ends if e >= b), default=len(text))
    return s0, s1


def _clean_who(who: str) -> str:
    who = " ".join(who.split()).strip(" ,.;:—–-")
    toks = who.split()
    while toks and toks[0].lower() in _LEAD_WORDS and len(toks) > 1:
        toks = toks[1:]
    who = " ".join(toks)
    if who.lower() in _LEAD_WORDS:
        return ""
    return who


def speaker_of(text: str, a: int, b: int, mark_len: int = 1) -> tuple[str, str]:
    """(speaker as written, how it was found) of the quote text[a:b] (offsets of the words)."""
    s0, s1 = _sentence_bounds(text, a, b)
    after = text[b + mark_len : s1 + 1][:160]
    # another quote right after this one in the same sentence belongs to the same utterance
    m = _AFTER_INVERTED.match(after)
    if m and (who := _clean_who(m.group("who"))):
        return who, "after"
    m = _AFTER_SUBJECT.match(after)
    if m and (who := _clean_who(m.group("who"))):
        return who, "pronoun" if who.lower() in _PRONOUNS else "after"
    before = text[s0 : max(s0, a - mark_len)]
    m = _BEFORE_COLON.search(before)
    if m and (who := _clean_who(m.group("who"))):
        return who, "colon"
    best: tuple[int, str, str] | None = None
    for rx, how in ((_BEFORE_SUBJECT, "before"), (_BEFORE_ACCORDING, "according")):
        for m in rx.finditer(before):
            who = _clean_who(m.group("who"))
            app = _clean_who(m.groupdict().get("app") or "")
            if who and names.is_role(who) and app and re.fullmatch(NAME, app):
                who = app  # "the mayor, Lucía Ferrer, said"
            if who and (best is None or m.start() > best[0]):
                best = (m.start(), who, "pronoun" if who.lower() in _PRONOUNS else how)
    if best is not None:
        return best[1], best[2]
    if _AFTER_ES_VERB_ONLY.match(after):  # «…», añadió.
        return "", "pronoun"
    return "", ""


def find(text: str) -> list[Quotation]:
    """The quotations of one statement (or paragraph), with the speaker named next to them."""
    out = []
    lang = detect_language(text)
    for a, b, _mark in spans(text):
        inner = text[a:b].strip()
        words = re.findall(r"\w+", inner)
        if len(words) < MIN_WORDS:
            continue
        who, how = speaker_of(text, a, b)
        s0, _ = _sentence_bounds(text, a, b)
        lead = text[s0 : a - 1].strip()
        partial = bool(lead) and not re.search(r"[:,]\s*$", lead) and not re.search(
            rf"(?:{VERB})\s*$", lead, re.I) and inner[:1].islower()  # fmt: skip
        out.append(Quotation(inner, a, b, who, how, partial, detect_language(inner) or lang))
    return out


@dataclass
class SpeakerMemory:
    """Speakers named so far in reading order: resolves "he said" and "the mayor" to a name."""

    last: str = ""
    by_role: dict[str, str] | None = None
    seen: list[str] = field(default_factory=list)

    def see(self, name: str) -> None:
        if not name or names.is_pronoun(name):
            return
        if names.is_role(name):
            return
        self.last = name
        if name not in self.seen:
            self.seen.append(name)
        self.by_role = self.by_role or {}
        for r in names.roles_in(name):
            self.by_role[r] = name

    def resolve(self, who: str) -> str:
        if not who or names.is_pronoun(who):
            return self.last
        if names.is_role(who) and self.by_role:
            for r in names.roles_in(who):
                if r in self.by_role:
                    return self.by_role[r]
        return who


def statement_quotes(claims: list, seen: list[str] | None = None) -> dict[int, list[Quotation]]:
    """Quotations per statement (by index), in reading order, with pronouns and roles resolved to
    the last speaker named. A quote's speaker also counts as named for the statements after it;
    so do the subjects of speech verbs ("Reyes said …") without a quote."""
    mem = SpeakerMemory()
    if seen is not None:
        mem.seen = seen
    out: dict[int, list[Quotation]] = {}
    carried: Quotation | None = None  # a quote left open at the end of the previous statement
    for i, c in enumerate(claims):
        text = c.text_norm or ""
        qs = find(text)
        for m in _BEFORE_SUBJECT.finditer(text):  # people named as speakers ("X said …")
            who = _clean_who(m.group("who"))
            if who and not names.is_pronoun(who) and not names.is_role(who) and (
                    not qs or m.start() < qs[0].start):  # fmt: skip
                mem.see(who)
        if carried is not None:  # “… first sentence. Second sentence,” said X.
            k = min((text.find(ch) for ch in "”»" if ch in text), default=-1)
            if k > 0 and not any(q.start < k for q in qs):
                who, how = speaker_of(text, 0, k)
                cont = Quotation(text[:k].strip(), 0, k, who, how, False,
                                 detect_language(text[:k]))  # fmt: skip
                if who and not carried.speaker:
                    carried.speaker, carried.how = who, how
                    mem.see(who)
                if len(re.findall(r"\w+", cont.text)) >= MIN_WORDS:
                    cont.speaker = cont.speaker or carried.speaker
                    qs.insert(0, cont)
            carried = None
        if qs and qs[-1].end >= len(text.rstrip()) and qs[-1].start > 0 and \
                text[qs[-1].start - 1] in "“«„" and not any(ch in text[qs[-1].start:]
                                                         for ch in "”»"):  # fmt: skip
            carried = qs[-1]
            if i + 1 < len(claims):  # the speaker may be named after the closing mark
                nxt = claims[i + 1].text_norm or ""
                k = min((nxt.find(ch) for ch in "”»" if ch in nxt), default=-1)
                if k > 0 and not carried.speaker:
                    who, how = speaker_of(nxt, 0, k)
                    if who:
                        carried.speaker, carried.how = who, how
        if not qs:
            continue
        for q in qs:
            if not q.speaker or names.is_pronoun(q.speaker) or names.is_role(q.speaker):
                resolved = mem.resolve(q.speaker)
                if resolved and resolved != q.speaker:
                    q.how = q.how or "previous"
                    q.speaker = resolved if not q.speaker or names.is_pronoun(q.speaker) else (
                        resolved)  # fmt: skip
            mem.see(q.speaker)
        out[i] = qs
    return out
