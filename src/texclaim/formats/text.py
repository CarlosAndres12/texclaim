"""Plain text to Markdown (PLAN_V4 §6.3): escaping and heading inference, line for line."""

from __future__ import annotations

import re

_INLINE = re.compile(r"([\\`*_\[\]<>$~^@{}|])")
# "12. ", "a) ", "(iv) ", "B. " at the start of a line: pandoc would make them a list
_LEAD_LIST = re.compile(r"^(\s*)(\(?)(\d+|[a-zA-Z]|[ivxlcdmIVXLCDM]+)([.)])(\s)")
_LEAD_SYM = re.compile(r"^(\s*)([#>+=-])")


def md_escape(text: str) -> str:
    """Text that pandoc reads back as the same words: no emphasis, citations (@), math ($),
    raw HTML or LaTeX. List markers at the start of a line are escaped by `md_line`."""
    return _INLINE.sub(r"\\\1", text)


def md_line(text: str, keep_list: bool = False) -> str:
    """One escaped line; a leading "12." stays a list marker only with `keep_list`."""
    return md_lead(md_escape(text), keep_list)


def _unlist(m: re.Match) -> str:
    paren = "\\(" if m.group(2) else ""
    return f"{m.group(1)}{paren}{m.group(3)}\\{m.group(4)}{m.group(5)}"


def md_lead(s: str, keep_list: bool = False) -> str:
    """Escape what would start a list, heading or quote in an already escaped line."""
    if not keep_list:
        s = _LEAD_LIST.sub(_unlist, s)
    return _LEAD_SYM.sub(lambda m: f"{m.group(1)}\\{m.group(2)}", s)


_UNDERLINE = re.compile(r"^\s*(=+|-+)\s*$")
_NUMBERED_HEADING = re.compile(r"^\s*((?:\d+\.)*\d+\.?|[IVX]+\.|[A-Z]\.)\s+\S")
_BULLET = re.compile(r"^(\s*)[-*•–▪]\s+(.*)$")
_TERMINAL = re.compile(r"[.,;:!?\"”)]\s*$")


def heading_level(line: str, prev_blank: bool, next_line: str | None) -> int:
    """0 = not a heading; else the Markdown level. A heading is a short standalone line without
    closing punctuation: numbered ("2. Scope", "4.1 Costs"), ALL CAPS, or Title Case."""
    s = line.strip()
    if not s or not prev_blank or len(s) > 80 or _TERMINAL.search(s):
        return 0
    words = s.split()
    if len(words) > 12:
        return 0
    if next_line is not None and next_line.strip() and not _UNDERLINE.match(next_line):
        return 0  # a heading stands alone (a blank line or an underline follows)
    m = _NUMBERED_HEADING.match(s)
    if m:
        return min(3, m.group(1).rstrip(".").count(".") + 1)
    letters = [c for c in s if c.isalpha()]
    if letters and all(c.isupper() for c in letters) and len(letters) >= 3:
        return 1
    caps = [w for w in words if w[0].isupper()]
    small = {"of", "and", "the", "for", "to", "in", "on", "a", "an", "de", "del", "la", "y",
             "el", "los", "las", "en", "por", "para", "con"}  # fmt: skip
    if len(words) <= 8 and all(w[0].isupper() or w.lower() in small for w in words) and caps:
        return 1
    if len(words) <= 4 and s[0].isupper() and not re.search(r"\d", s):
        return 1  # "Executive summary", "Next steps": a short sentence-case title
    return 0


def txt_to_markdown(text: str) -> str:
    """A plain-text document as Markdown with the same number of lines (locations stay line
    numbers). Headings are inferred; bullets stay lists; everything else is escaped text."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    n = len(lines)
    for i, line in enumerate(lines):
        nxt = lines[i + 1] if i + 1 < n else None
        prev_blank = i == 0 or not lines[i - 1].strip() or bool(_UNDERLINE.match(lines[i - 1]))
        if _UNDERLINE.match(line) and i > 0 and out and out[-1].startswith("#"):
            out.append("")  # the underline of a heading
            continue
        if nxt is not None and _UNDERLINE.match(nxt) and line.strip() and prev_blank:
            level = 1 if nxt.strip()[0] == "=" else 2
            out.append("#" * level + " " + md_escape(line.strip()))
            continue
        level = heading_level(line, prev_blank, nxt)
        if level:
            out.append("#" * level + " " + md_escape(line.strip()))
            continue
        b = _BULLET.match(line)
        if b:
            out.append(f"{b.group(1)}- {md_escape(b.group(2))}")
            continue
        out.append(md_line(line.strip(), keep_list=True))  # indentation would be code
    return "\n".join(out)
