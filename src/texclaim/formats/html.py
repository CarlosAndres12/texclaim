"""HTML to Markdown with the standard library (PLAN_V4 §6.3).

Keeps the article (the largest `<article>`, else `<main>`, else `<body>`), drops navigation,
advertising, scripts, forms and sharing widgets, and moves the headline, byline, date and
standfirst to front matter. The headline and standfirst become the summary (abstract role).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from texclaim.formats.text import md_escape, md_lead

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
        "source", "track", "wbr"}  # fmt: skip
DROP = {"script", "style", "noscript", "nav", "aside", "form", "iframe", "svg", "button",
        "select", "template", "object", "embed", "canvas", "video", "audio", "input", "textarea",
        "dialog", "menu", "head"}  # fmt: skip
_JUNK = re.compile(
    r"(?:^|[\s_-])(?:ad|ads|advert\w*|sponsor\w*|promo\w*|share|sharing|social|related|"
    r"newsletter|subscribe|subscription|cookie\w*|comments?|sidebar|nav\w*|menu|footer|"
    r"breadcrumbs?|paywall|recommend\w*|most-?read|outbrain|taboola|banner|popup|modal|"
    r"skip-link|visually-hidden|sr-only|print-only|tags?|author-bio|signup)(?:$|[\s_-])",
    re.I,
)
_JUNK_ROLES = {"navigation", "banner", "contentinfo", "complementary", "search", "dialog"}
_STANDFIRST = re.compile(r"(?:^|[\s_-])(?:standfirst|dek|subtitle|sub-?headline|summary|"
                         r"lede|lead|intro|kicker-summary|entradilla|subtitulo)(?:$|[\s_-])",
                         re.I)  # fmt: skip
_BYLINE = re.compile(r"(?:^|[\s_-])(?:byline|author|autor|firma)(?:$|[\s_-])", re.I)
BLOCKS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "figcaption", "pre",
          "dt", "dd", "tr", "caption"}  # fmt: skip
CONTAINERS = {"div", "section", "article", "main", "body", "html", "header", "footer", "ul",
              "ol", "dl", "table", "thead", "tbody", "tfoot", "figure", "details", "summary",
              "center", "span"}  # fmt: skip


@dataclass
class Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list = field(default_factory=list)  # Node | str
    parent: Node | None = None

    def text(self) -> str:
        out: list[str] = []
        for c in self.children:
            if isinstance(c, str):
                out.append(c)
            elif c.tag == "br":
                out.append(" ")
            elif c.tag not in DROP:
                out.append(c.text())
        return " ".join("".join(out).split())

    def iter(self):
        yield self
        for c in self.children:
            if isinstance(c, Node):
                yield from c.iter()

    def find_all(self, tag: str) -> list[Node]:
        return [n for n in self.iter() if n.tag == tag]


class _Builder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("#root")
        self.cur = self.root

    def handle_starttag(self, tag, attrs) -> None:
        node = Node(tag, {k: (v or "") for k, v in attrs}, [], self.cur)
        self.cur.children.append(node)
        if tag not in VOID:
            self.cur = node

    def handle_startendtag(self, tag, attrs) -> None:
        self.cur.children.append(Node(tag, {k: (v or "") for k, v in attrs}, [], self.cur))

    def handle_endtag(self, tag) -> None:
        n = self.cur
        while n is not None and n.tag != tag:
            n = n.parent
        if n is not None and n.parent is not None:  # close it and anything left open inside
            self.cur = n.parent

    def handle_data(self, data) -> None:
        self.cur.children.append(data)


def parse(html: str) -> Node:
    b = _Builder()
    b.feed(html)
    b.close()
    return b.root


def _inside(n: Node, tag: str) -> bool:
    p = n.parent
    while p is not None:
        if p.tag == tag:
            return True
        p = p.parent
    return False


def _junk(n: Node) -> bool:
    if n.tag in DROP:
        return True
    a = n.attrs
    if "hidden" in a or a.get("aria-hidden") == "true":
        return True
    if n.tag in ("header", "footer") and not _inside(n, "article"):
        return True  # the site's header and footer; an article's own header stays
    if a.get("role", "").lower() in _JUNK_ROLES:
        return True
    names = f"{a.get('class', '')} {a.get('id', '')}"
    return bool(_JUNK.search(names)) and not _STANDFIRST.search(names) and n.tag != "article"


@dataclass
class Meta:
    title: str = ""
    byline: str = ""
    date: str = ""
    standfirst: str = ""
    article: bool = False
    lang: str = ""


def _meta(root: Node) -> Meta:
    m = Meta()
    props: dict[str, str] = {}
    for n in root.find_all("meta"):
        k = (n.attrs.get("property") or n.attrs.get("name") or "").lower()
        if k and n.attrs.get("content"):
            props.setdefault(k, " ".join(n.attrs["content"].split()))
    for n in root.find_all("script"):
        if n.attrs.get("type", "").lower() != "application/ld+json":
            continue
        try:
            data = json.loads("".join(c for c in n.children if isinstance(c, str)))
        except ValueError:
            continue
        for d in data if isinstance(data, list) else data.get("@graph", [data]):
            if not isinstance(d, dict):
                continue
            t = d.get("@type")
            types = t if isinstance(t, list) else [t]
            if any(str(x).endswith("Article") or x == "Report" for x in types if x):
                m.article = True
                m.title = m.title or str(d.get("headline") or "")
                m.date = m.date or str(d.get("datePublished") or "")
                a = d.get("author")
                a = a[0] if isinstance(a, list) and a else a
                if isinstance(a, dict):
                    m.byline = m.byline or str(a.get("name") or "")
    if props.get("og:type", "").lower() == "article" or "article:published_time" in props:
        m.article = True
    if root.find_all("article"):
        m.article = True
    m.title = m.title or props.get("og:title", "")
    if not m.title and (t := root.find_all("title")):
        m.title = t[0].text()
    m.byline = m.byline or props.get("author", "") or props.get("article:author", "")
    m.date = m.date or props.get("article:published_time", "") or props.get("date", "")
    if not m.date and (t := [x for x in root.find_all("time") if x.attrs.get("datetime")]):
        m.date = t[0].attrs["datetime"]
    html = root.find_all("html")
    m.lang = (html[0].attrs.get("lang", "") if html else "")[:2].lower()
    return m


def _region(root: Node) -> Node:
    arts = [a for a in root.find_all("article") if not _junk(a)]
    if arts:
        return max(arts, key=lambda a: len(a.text()))
    for tag in ("main", "body"):
        if found := root.find_all(tag):
            return found[0]
    return root


def _inline(n: Node, links: list | None = None) -> str:
    """Text of a block, escaped for Markdown. Links keep their text only, unless `links` is a
    list: then they become Markdown links (non-academic profiles turn them into citations)."""
    out: list[str] = []
    for c in n.children:
        if isinstance(c, str):
            out.append(c)
        elif c.tag == "br":
            out.append(" ")
        elif not _junk(c):  # wrapped, so that a link directly in the block is seen as one
            out.append(_inline_raw(Node("span", {}, [c]), links))
    text = md_escape(" ".join("".join(out).split()))
    if links:
        text = re.sub(r"\x00L(\d+)\x00", lambda m: links[int(m.group(1))], text)
    return text


def _inline_raw(n: Node, links: list | None = None) -> str:
    parts = []
    for c in n.children:
        if isinstance(c, str):
            parts.append(c)
        elif c.tag == "br":
            parts.append(" ")
        elif not _junk(c):
            inner = _inline_raw(c, links)
            href = (c.attrs.get("href") or "").strip() if c.tag == "a" else ""
            if (
                links is not None
                and href
                and inner.strip()
                and not href.lower().startswith(("javascript:", "mailto:", "tel:"))
            ):
                label = md_escape(" ".join(inner.split()))
                links.append(f"[{label}]({href.replace(' ', '%20').replace(')', '%29')})")
                parts.append(f"\x00L{len(links) - 1}\x00")
            else:
                parts.append(inner)
    return "".join(parts)


def _blocks(
    n: Node, out: list[tuple[str, str, Node]], base: Path | None, links: list | None = None
) -> None:
    """(kind, markdown, node) for each block in reading order."""
    for c in n.children:
        if isinstance(c, str):
            if c.strip() and n.tag not in ("ul", "ol", "table", "tr", "tbody", "thead"):
                out.append(("p", md_escape(" ".join(c.split())), n))
            continue
        if _junk(c):
            continue
        tag = c.tag
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            out.append((tag, _inline(c, links), c))
        elif tag == "p" or tag == "dd" or tag == "dt" or tag == "caption":
            if not [x for x in c.children if isinstance(x, Node) and x.tag in BLOCKS]:
                out.append(("p", _inline(c, links), c))
            else:
                _blocks(c, out, base, links)
        elif tag == "li":
            nested = [x for x in c.children if isinstance(x, Node) and x.tag in ("ul", "ol")]
            text = _inline(Node("li", {}, [x for x in c.children if x not in nested]), links)
            out.append(("li", text, c))
            for x in nested:
                _blocks(x, out, base, links)
        elif tag == "blockquote":
            inner: list[tuple[str, str, Node]] = []
            _blocks(c, inner, base, links)
            for _k, t, node in inner or [("p", _inline(c, links), c)]:
                out.append(("quote", t, node))
        elif tag == "figure":
            cap = c.find_all("figcaption")
            caption = _inline(cap[0], links) if cap else ""
            img = [x for x in c.find_all("img") if x.attrs.get("src")]
            local = _local_image(img[0].attrs["src"], base) if img and base else None
            if local:
                out.append(("img", f"![{caption}]({local})", c))
            elif caption:
                out.append(("p", caption, c))
        elif tag == "tr":
            cells = [
                _inline(x, links)
                for x in c.children
                if isinstance(x, Node) and x.tag in ("td", "th")
            ]
            if any(cells):
                out.append(("p", " \\| ".join(cells), c))
        elif tag == "pre":
            out.append(("p", md_escape(" ".join(c.text().split())), c))
        elif tag == "img":
            continue
        else:
            _blocks(c, out, base, links)


def _local_image(src: str, base: Path) -> str | None:
    if re.match(r"^[a-z][a-z0-9+.-]*:", src, re.I) or src.startswith("//"):
        return None
    p = (base / src.split("?")[0].split("#")[0]).resolve()
    try:
        p.relative_to(base.resolve())
    except ValueError:
        return None
    return src if p.is_file() else None


@dataclass
class Converted:
    markdown: str
    units: list[str]  # the document's paragraphs as shown, in order (locations)
    meta: dict


def html_to_markdown(html: str, base: Path | None = None, links: bool = False) -> Converted:
    """`links`: keep hyperlinks as Markdown links (they become citations outside academic)."""
    root = parse(html)
    meta = _meta(root)
    region = _region(root)
    blocks: list[tuple[str, str, Node]] = []
    _blocks(region, blocks, base, [] if links else None)
    blocks = [b for b in blocks if b[1].strip()]
    headline = ""
    if blocks and blocks[0][0] == "h1":
        headline = blocks.pop(0)[1]
    elif h1 := [b for b in blocks if b[0] == "h1"]:
        headline = h1[0][1]
        blocks.remove(h1[0])
    headline = headline or md_escape(meta.title)
    # the standfirst: an element marked as such, near the top of the article
    for i, (kind, text, node) in enumerate(blocks[:4]):
        names = f"{node.attrs.get('class', '')} {node.attrs.get('id', '')}"
        if kind in ("p", "h2") and _STANDFIRST.search(names):
            meta.standfirst = text
            blocks.pop(i)
            break
    # the byline line ("By Maya Okafor · 30 November 2026") is front matter, not a statement
    for kind, text, node in blocks[:6]:
        a = node.attrs
        names = f"{a.get('class', '')} {a.get('id', '')} {a.get('rel', '')}"
        if kind == "p" and len(text) < 160 and (
            _BYLINE.search(names) or (meta.byline and re.match(
                rf"(?:by|por)\s+{re.escape(meta.byline)}\b", _plain(text), re.I))
        ):  # fmt: skip
            meta.byline = meta.byline or re.sub(r"^(?:by|por)\s+", "", _plain(text), flags=re.I)
            blocks.remove((kind, text, node))
            break
    blocks = [b for b in blocks if not (b[0] == "p" and b[1] == meta.byline)]
    body: list[str] = []
    prev = ""
    for kind, text, _node in blocks:
        if kind.startswith("h"):
            level = max(1, int(kind[1]) - 1)
            body.append("#" * level + " " + text)
        elif kind == "li":
            if prev != "li":
                body.append("")
            body.append("- " + text)
            prev = kind
            continue
        elif kind == "quote":
            body.append("> " + text)
        elif kind == "img":
            body.append(text)
        else:
            body.append(md_lead(text))
        body.append("")
        prev = kind
    if meta.date and re.match(r"\d{4}-\d{2}-\d{2}T", meta.date):
        meta.date = meta.date[:10]  # an ISO timestamp: the day is what the reader needs
    summary = [x for x in (headline, meta.standfirst) if x]
    if summary and blocks and not blocks[0][0].startswith("h"):
        # the body gets a heading of its own, else it would read as part of the summary
        body.insert(0, "# " + (headline or "Article"))
        body.insert(1, "")
    front = ["---"]
    if meta.title or headline:
        front.append("title: " + json.dumps(meta.title or headline, ensure_ascii=False))
    if meta.byline:
        front.append("author: " + json.dumps(meta.byline, ensure_ascii=False))
    if meta.date:
        front.append("date: " + json.dumps(meta.date, ensure_ascii=False))
    if summary:
        front.append("abstract: |")
        front += ["  " + s + ("\n" if i < len(summary) - 1 else "") for i, s in
                  enumerate(summary)]  # fmt: skip
    front.append("---")
    md = "\n".join(front) + "\n\n" + "\n".join(body).strip() + "\n"
    units = [_plain(s) for s in summary] + [_plain(b[1]) for b in blocks if b[0] != "img"]
    return Converted(md, units, {
        "title": meta.title or _plain(headline), "byline": meta.byline, "date": meta.date,
        "article": meta.article, "lang": meta.lang,
    })  # fmt: skip


def _plain(md: str) -> str:
    md = re.sub(r"(?<!\\)\[((?:[^\]\\]|\\.)*)\]\([^)\s]*\)", r"\1", md)  # links: their text
    return re.sub(r"\\(.)", r"\1", md)
