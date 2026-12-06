"""Real documents for the held-out set, chosen by the rules of REAL_RULE.md (no person picks).

Called by `build.py real`. Downloads go to fresh temporary folders; archives are extracted with
tarfile's `data` filter and never executed. Each document lands in `<sealed>/docs/<id>/` with its
`meta/<id>.json` (URL, licence, version, retrieval date, trimming). Prints counts only.
"""

from __future__ import annotations

import gzip
import io
import json
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

from anchors import tokens

UA = "texclaim-holdout/1.0 (evaluation set builder)"
ATOM = "{http://www.w3.org/2005/Atom}"
CC_BY = "http://creativecommons.org/licenses/by/4.0/"
MAX_CANDIDATES = 60
WORD_LIMIT = 6000
DROP_TITLES = re.compile(
    r"^\s*(acknowledg(e)?ments?|agradecimientos|references|referencias|bibliograf[ií]a|"
    r"bibliography|appendix|appendices|anexos?|notes|data sources?|source data|related content|"
    r"other articles|explore further|see also)\b",
    re.I,
)
KEEP_LAST = re.compile(r"conclu|discussion|discusi[oó]n|summary|resumen|outlook|key", re.I)
ES_WORDS = {"de", "la", "el", "en", "los", "las", "del", "para", "con", "una", "que"}
_last = [0.0]


def get(url: str, *, pause: float = 3.0, timeout: int = 60) -> bytes:
    wait = _last[0] + pause - time.time()
    if wait > 0:
        time.sleep(wait)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    finally:
        _last[0] = time.time()


# ---- arXiv -------------------------------------------------------------------------------------
def arxiv_search(query: str, ascending: bool) -> list[dict]:
    q = urllib.parse.urlencode({"search_query": query, "sortBy": "submittedDate",
                                "sortOrder": "ascending" if ascending else "descending",
                                "start": 0, "max_results": MAX_CANDIDATES})  # fmt: skip
    root = ET.fromstring(get(f"http://export.arxiv.org/api/query?{q}"))
    out = []
    for e in root.findall(f"{ATOM}entry"):
        url = e.findtext(f"{ATOM}id") or ""
        m = re.search(r"abs/([^v]+)(v\d+)?$", url)
        if not m:
            continue
        out.append({"id": m.group(1), "version": m.group(2) or "", "url": url,
                    "title": " ".join((e.findtext(f"{ATOM}title") or "").split()),
                    "abstract": " ".join((e.findtext(f"{ATOM}summary") or "").split()),
                    "published": e.findtext(f"{ATOM}published")})  # fmt: skip
    return out


def arxiv_license(aid: str) -> str | None:
    q = urllib.parse.urlencode({"verb": "GetRecord", "identifier": f"oai:arXiv.org:{aid}",
                                "metadataPrefix": "arXiv"})  # fmt: skip
    xml = get(f"http://export.arxiv.org/oai2?{q}").decode("utf-8", "replace")
    m = re.search(r"<license>\s*([^<]+?)\s*</license>", xml)
    return m.group(1) if m else None


_INPUT = re.compile(r"\\(input|include)\s*\{([^}]+)\}")


def _inline(text: str, folder: Path, depth: int = 0) -> str:
    if depth > 5:
        return text

    def rep(m):
        name = m.group(2).strip()
        for cand in (folder / name, folder / f"{name}.tex"):
            try:
                cand.resolve().relative_to(folder.resolve())
            except ValueError:
                continue
            if cand.is_file():
                return _inline(cand.read_text(encoding="utf-8", errors="replace"), folder,
                               depth + 1)  # fmt: skip
        return m.group(0)

    return _INPUT.sub(rep, text)


def arxiv_source(aid: str, tmp: Path) -> tuple[str, list[Path]] | None:
    """(inlined main .tex, .bib files) of an arXiv source, or None if it fails the conditions."""
    raw = get(f"https://arxiv.org/e-print/{aid}", timeout=120)
    folder = tmp / "src"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    try:
        data = gzip.decompress(raw)
    except OSError:
        data = raw
    if data[:4] == b"%PDF":
        return None
    try:
        with tarfile.open(fileobj=io.BytesIO(data)) as tf:
            tf.extractall(folder, filter="data")
    except tarfile.TarError:
        (folder / "main.tex").write_bytes(data)
    mains = []
    for p in folder.rglob("*.tex"):
        t = p.read_text(encoding="utf-8", errors="replace")
        if re.search(r"^[^%\n]*\\documentclass", t, re.M):
            mains.append(p)
    if len(mains) != 1:
        return None
    text = _inline(mains[0].read_text(encoding="utf-8", errors="replace"), mains[0].parent)
    if "\\begin{tabular" not in text or len(text.encode()) > 400_000:
        return None
    return text, sorted(folder.rglob("*.bib"))


def spanish(abstract: str) -> bool:
    words = set(re.findall(r"[a-záéíóúñ]+", abstract.lower()))
    return len(words & ES_WORDS) >= 4


def pick_arxiv(queries: list[tuple[str, bool]], need_spanish: bool, tmp: Path) -> dict | None:
    for qi, (query, ascending) in enumerate(queries):
        for c in arxiv_search(query, ascending):
            if need_spanish and not (spanish(c["abstract"]) and spanish(c["title"] + " de la")):
                continue
            lic = arxiv_license(c["id"])
            if lic != CC_BY:
                continue
            src = arxiv_source(c["id"], tmp)
            if src is None:
                continue
            return {**c, "licence": lic, "query": query, "fallback": qi, "tex": src[0],
                    "bibs": src[1]}  # fmt: skip
    return None


# ---- trimming ----------------------------------------------------------------------------------
def _words(text: str) -> int:
    return len(tokens(text))


def _select(head: str, sections: list[tuple[str, str]]) -> tuple[list[int], int, int]:
    """Indices of the sections kept by REAL_RULE.md step 2, words before and after."""
    total = _words(head) + sum(_words(b) for _t, b in sections)
    if total <= WORD_LIMIT:
        return list(range(len(sections))), total, total
    last = max((i for i, (t, _b) in enumerate(sections) if KEEP_LAST.search(t)), default=None)
    keep = {last} if last is not None else set()
    used = _words(head) + (_words(sections[last][1]) if last is not None else 0)
    for i, (_t, b) in enumerate(sections):
        if i in keep:
            continue
        w = _words(b)
        if used + w <= WORD_LIMIT:
            keep.add(i)
            used += w
    return sorted(keep), total, used


_SEC = re.compile(r"^\\section\*?\s*(?:\[[^\]]*\])?\s*\{", re.M)


def _brace_title(text: str, start: int) -> str:
    depth, i = 1, start
    while i < len(text) and depth:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        i += 1
    return text[start : i - 1]


def trim_latex(tex: str) -> tuple[str, dict]:
    pre, sep, body = tex.partition("\\begin{document}")
    if not sep:
        pre, body = "", tex
    body = body.split("\\end{document}")[0]
    bibcmds = re.findall(r"^[^%\n]*\\bibliography(?:style)?\{[^}]*\}", body, re.M)
    body = re.split(r"^[^%\n]*\\appendix\b", body, maxsplit=1, flags=re.M)[0]
    body = re.sub(r"\\begin\{thebibliography\}.*?\\end\{thebibliography\}", "", body, flags=re.S)
    body = re.sub(r"^[^%\n]*\\bibliography(?:style)?\{[^}]*\}", "", body, flags=re.M)
    starts = [m.start() for m in _SEC.finditer(body)]
    head = body[: starts[0]] if starts else body
    sections = []
    for i, s in enumerate(starts):
        chunk = body[s : starts[i + 1] if i + 1 < len(starts) else len(body)]
        title = _brace_title(chunk, chunk.index("{") + 1)
        sections.append((title, chunk))
    dropped = [t for t, _b in sections if DROP_TITLES.search(t)]
    sections = [(t, b) for t, b in sections if not DROP_TITLES.search(t)]
    keep, before, after = _select(head, sections)
    out = (pre + "\\begin{document}" + head + "".join(sections[i][1] for i in keep)
           + "\n" + "\n".join(bibcmds) + "\n\\end{document}\n")  # fmt: skip
    return out, {"words_before": before, "words_after": after, "sections": len(sections),
                 "sections_kept": len(keep), "sections_dropped_by_title": len(dropped)}  # fmt: skip


def trim_markdown(md: str) -> tuple[str, dict]:
    lines = md.splitlines(keepends=True)
    levels = [len(m.group(1)) for ln in lines if (m := re.match(r"^(#+)\s", ln))]
    if not levels:
        return md, {"words_before": _words(md), "words_after": _words(md), "sections": 0,
                    "sections_kept": 0, "sections_dropped_by_title": 0}  # fmt: skip
    top = min(levels)
    if levels.count(top) == 1 and any(v > top for v in levels):  # Amendment 1.3: a page title
        top = min(v for v in levels if v > top)
    rx = re.compile("^#{" + str(top) + r"}\s+(.*)$")
    head, sections, cur = [], [], None
    for ln in lines:
        m = rx.match(ln)
        if m:
            cur = [m.group(1).strip(), [ln]]
            sections.append(cur)
        elif cur is None:
            head.append(ln)
        else:
            cur[1].append(ln)
    secs = [(t, "".join(b)) for t, b in sections]
    dropped = [t for t, _b in secs if DROP_TITLES.search(t)]
    secs = [(t, b) for t, b in secs if not DROP_TITLES.search(t)]
    h = "".join(head)
    keep, before, after = _select(h, secs)
    return h + "".join(secs[i][1] for i in keep), {
        "words_before": before, "words_after": after, "sections": len(secs),
        "sections_kept": len(keep), "sections_dropped_by_title": len(dropped)}  # fmt: skip


# ---- HTML pages --------------------------------------------------------------------------------
_STRIP = re.compile(r"<(script|style|nav|footer|header|form|button|svg|noscript|iframe)\b.*?</\1>",
                    re.S | re.I)  # fmt: skip


def element_by_id(html: str, eid: str) -> str | None:
    """The element with this id, matched by counting nested tags of the same name."""
    m = re.search(r"<([a-zA-Z][\w-]*)\b[^>]*\bid=\"" + re.escape(eid) + r"\"[^>]*>", html)
    if not m:
        return None
    tag = m.group(1)
    rx = re.compile(r"<(/?)" + tag + r"\b[^>]*>", re.I)
    depth = 0
    for t in rx.finditer(html, m.start()):
        depth += -1 if t.group(1) else 1
        if depth == 0:
            return html[m.start() : t.end()]
    return html[m.start() :]


def html_to_markdown(html: str, title: str) -> str:
    html = _STRIP.sub("", html)
    html = re.sub(r"<img\b[^>]*>", "", html, flags=re.I)
    fmt = (
        "markdown-raw_html-native_divs-native_spans-fenced_divs-bracketed_spans"
        "-header_attributes-link_attributes"
    )  # Amendment 1.2
    p = subprocess.run(["pandoc", "-f", "html", "-t", fmt, "--wrap=none"], input=html,
                       capture_output=True, text=True, check=True)  # fmt: skip
    md = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", p.stdout)
    md = re.sub(r"(?<!!)\[\]\([^)]*\)", "", md)
    end = re.search(
        r"^#+\s*(footnotes|notes|references|related content|other articles|"
        r"explore further|see also)\s*$",
        md,
        re.I | re.M,
    )
    if end:
        md = md[: end.start()]
    t = title.replace('"', "'")
    return f'---\ntitle: "{t}"\n---\n\n{md}'


def _recent_changes(api: str, q: str):
    """recentchanges entries, newest first, following the API's continuation."""
    cont = ""
    for _page in range(20):
        d = json.loads(get(f"{api}?{q}{cont}", pause=1))
        yield from d["query"]["recentchanges"]
        nxt = (d.get("continue") or {}).get("rccontinue")
        if not nxt:
            return
        cont = "&" + urllib.parse.urlencode({"rccontinue": nxt})


def pick_eurostat() -> dict | None:
    api = "https://ec.europa.eu/eurostat/statistics-explained/api.php"
    q = urllib.parse.urlencode({"action": "query", "list": "recentchanges", "rcnamespace": 0,
                                "rcstart": "2026-12-01T00:00:00Z", "rcdir": "older",
                                "rclimit": 100, "rctype": "edit|new",
                                "format": "json"})  # fmt: skip
    seen = []
    for ch in _recent_changes(api, q):
        if ch["title"] in seen:
            continue
        seen.append(ch["title"])
        if len(seen) > MAX_CANDIDATES:
            break
        if re.match(r"(test|draft|sandbox)\b", ch["title"], re.I) or "/" in ch["title"]:
            continue  # Amendment 1.1: editors' drafts
        pq = urllib.parse.urlencode({"action": "parse", "page": ch["title"], "prop": "text|revid",
                                     "format": "json", "formatversion": 2})  # fmt: skip
        d = json.loads(get(f"{api}?{pq}", pause=1)).get("parse") or {}
        html = d.get("text") or ""
        if "<table" not in html or _words(re.sub(r"<[^>]+>", " ", html)) < 800:
            continue
        title = d.get("title") or ch["title"]
        url = ("https://ec.europa.eu/eurostat/statistics-explained/index.php?" +
               urllib.parse.urlencode({"title": title, "oldid": d.get("revid")}))  # fmt: skip
        return {"title": title, "url": url, "revid": d.get("revid"), "html": html,
                "licence": "CC BY 4.0 (Eurostat copyright notice)"}  # fmt: skip
    return None


def pick_eea() -> dict | None:
    root = ET.fromstring(get("https://www.eea.europa.eu/en/analysis/publications/rss.xml"))
    cutoff = datetime(2026, 12, 1, 23, 59, 59, tzinfo=UTC)
    items = []
    for it in root.iter("item"):
        when = parsedate_to_datetime(it.findtext("pubDate") or "")
        desc = (it.findtext("description") or "").strip()
        if when <= cutoff and desc.startswith("This briefing"):
            items.append((when, it))
    items.sort(key=lambda x: x[0], reverse=True)
    for _when, it in items[:MAX_CANDIDATES]:
        link = it.findtext("link") or ""
        path = urllib.parse.urlparse(link).path
        url = f"https://www.eea.europa.eu{path}"
        html = get(url).decode("utf-8", "replace")
        main = element_by_id(html, "page-document")
        if main is None:
            m = re.search(r"<main\b.*?</main>", html, re.S | re.I) or \
                re.search(r"<article\b.*?</article>", html, re.S | re.I)  # fmt: skip
            main = m.group(0) if m else None
        if not main:
            continue
        return {
            "title": it.findtext("title") or "",
            "url": url,
            "html": main,
            "published": it.findtext("pubDate"),
            "licence": "CC BY 4.0 (EEA legal notice)",
        }
    return None


# ---- all four ----------------------------------------------------------------------------------
def _save(sealed: Path, doc: str, files: dict[str, str | Path], meta: dict) -> None:
    dst = sealed / "docs" / doc
    shutil.rmtree(dst, ignore_errors=True)
    dst.mkdir(parents=True)
    for name, body in files.items():
        if isinstance(body, Path):
            shutil.copy2(body, dst / name)
        else:
            (dst / name).write_text(body, encoding="utf-8")
    m = {"id": doc, "stratum": "real", "retrieved": datetime.now(UTC).isoformat(timespec="seconds"),
         "files": sorted(files), "written": "real", **meta}  # fmt: skip
    (sealed / "meta").mkdir(parents=True, exist_ok=True)
    (sealed / "meta" / f"{doc}.json").write_text(json.dumps(m, indent=1, ensure_ascii=False) + "\n",
                                                 encoding="utf-8")  # fmt: skip
    print(f"{doc}: saved ({m.get('trim', {}).get('words_after', '?')} words)", flush=True)


def fetch_all(sealed: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="holdout-real-") as t:
        tmp = Path(t)
        jobs = {
            "real-en-arxiv": ([("cat:stat.AP AND submittedDate:[202611010000 TO 202612012359]",
                                True),
                               ("cat:econ.GN AND submittedDate:[202611010000 TO 202612012359]",
                                True),
                               ("cat:q-bio.PE AND submittedDate:[202611010000 TO 202612012359]",
                                True)], False),
            "real-es-arxiv": ([('(abs:"en este trabajo" OR abs:"en este artículo" OR '
                                'abs:"en este estudio") AND '
                                'submittedDate:[202401010000 TO 202612012359]', False),
                               ('abs:"en este trabajo" OR abs:"en este artículo" OR '
                                'abs:"en este estudio"', False)], True),
        }  # fmt: skip
        for doc, (queries, es) in jobs.items():
            if (sealed / "meta" / f"{doc}.json").exists():
                print(f"{doc}: already fetched")
                continue
            c = pick_arxiv(queries, es, tmp)
            if c is None:
                print(f"{doc}: NO CANDIDATE met the rule")
                continue
            tex, info = trim_latex(c["tex"])
            files: dict[str, str | Path] = {"main.tex": tex}
            for b in c["bibs"]:
                files[b.name] = b
            _save(sealed, doc, files, {
                "source": "arXiv", "arxiv_id": c["id"], "version": c["version"], "url": c["url"],
                "licence": c["licence"], "query": c["query"], "fallback_used": c["fallback"],
                "published": c["published"], "language": "es" if es else "en",
                "trim": info})  # fmt: skip
        if not (sealed / "meta" / "real-en-stats.json").exists():
            e = pick_eurostat()
            if e is None:
                print("real-en-stats: NO CANDIDATE met the rule")
            else:
                md, info = trim_markdown(html_to_markdown(e["html"], e["title"]))
                _save(sealed, "real-en-stats", {"main.md": md}, {
                    "source": "Eurostat Statistics Explained", "url": e["url"],
                    "revid": e["revid"], "licence": e["licence"], "language": "en",
                    "trim": info})  # fmt: skip
        if not (sealed / "meta" / "real-en-report.json").exists():
            r = pick_eea()
            if r is None:
                print("real-en-report: NO CANDIDATE met the rule")
            else:
                md, info = trim_markdown(html_to_markdown(r["html"], r["title"]))
                _save(sealed, "real-en-report", {"main.md": md}, {
                    "source": "European Environment Agency briefing", "url": r["url"],
                    "published": r["published"], "licence": r["licence"], "language": "en",
                    "trim": info})  # fmt: skip
