"""Attributions and quotations (PLAN_V4 §6.4, §6.5, §6.7; phase 28).

- `detect`: quotations with their speaker in a statement ("…," said X; X said "…"; dijo X;
  «…»), EN and ES quotation marks, partial quotes, brackets and ellipses.
- `transcripts`: speaker turns of transcripts (WebVTT, SRT, speaker-labelled text) with
  timestamps, and the mapping of speaker labels to names (editable).
- `align`: deterministic alignment of a quotation against the turns: verbatim, by another
  speaker, near (with a word diff), out of context, translated, not in the transcripts.
- `resolve`: the source an attribution names ("according to the council's annual report",
  "según el INE", "the CEO said"): a linked or cited document, a folder document, or a speaker.
- `service`: the stage inside `prepare` (units, sources, the state file) and the deterministic
  quote results inside the verifier.
"""

QUOTE_KEY = "@quote"  # one unit per quotation with a speaker, checked against the transcripts
ATT_PREFIX = "@att-"  # a folder document or a speaker an attribution resolved to
QUOTE_VERSION = "1"  # bump when the alignment rules change what a unit is given
STATE_FILE = "attributions.json"


def is_quote_key(key: str | None) -> bool:
    return key == QUOTE_KEY


def is_att_key(key: str | None) -> bool:
    return bool(key) and key.startswith(ATT_PREFIX)
