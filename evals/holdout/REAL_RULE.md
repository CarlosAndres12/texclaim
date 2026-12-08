# How the real documents are chosen (written before any is fetched)

Four permissively licensed documents, chosen by fixed rules applied by `build.py real` without a
person picking among candidates. Every document's URL, licence, version and retrieval date go
into its sealed `meta/<id>.json`. If a rule finds nothing, the next rule in its list is tried and
the fallback is recorded; no rule is changed after the first fetch.

| Id | Kind | Rule |
| --- | --- | --- |
| `real-en-arxiv` | academic, English | arXiv API query `cat:stat.AP AND submittedDate:[202611010000 TO 202612012359]`, sorted by submission date **ascending**; take the first paper that meets all the source conditions below. |
| `real-es-arxiv` | academic, Spanish | arXiv API query `abs:"en este trabajo" OR abs:"en este artículo" OR abs:"en este estudio"` restricted to `submittedDate:[202401010000 TO 202612012359]`, sorted by submission date **descending**; take the first paper whose title and abstract are in Spanish (at least 4 of the words *de, la, el, en, los, las, del, para, con, una, que* in the abstract) and that meets the source conditions. |
| `real-en-stats` | statistics note (Eurostat) | Eurostat *Statistics Explained* (MediaWiki API, `ec.europa.eu/eurostat/statistics-explained/api.php`): walk `list=recentchanges` (namespace 0, newest first) starting at 2026-12-01T00:00:00Z backwards; take the first page whose rendered text has at least one table and at least 800 words. The revision id is recorded. |
| `real-en-report` | report (European Environment Agency briefing) | EEA publications RSS (`eea.europa.eu/en/analysis/publications/rss.xml`): the most recent item published on or before 2026-12-01 whose description begins "This briefing"; the main content of its page. |

**Source conditions** (arXiv): licence `http://creativecommons.org/licenses/by/4.0/` in the arXiv
OAI-PMH record (`metadataPrefix=arXiv`); the source is a LaTeX archive (not PDF-only) with exactly
one `.tex` file containing `\documentclass`, after `\input`/`\include` files of the archive are
inlined; the inlined main file contains at least one `tabular` environment; at most 400 KB. At
most 60 candidates are examined per rule; then the fallback is used (for `real-es-arxiv`: the same
query without the date restriction; for `real-en-arxiv`: categories `econ.GN`, then `q-bio.PE`).

**Licences**: arXiv papers CC BY 4.0 (as recorded per paper); Eurostat content: reuse authorised
under CC BY 4.0 (Eurostat copyright notice, Commission Decision 2011/833/EU); EEA content: CC BY 4.0
(EEA legal notice). Attribution is kept in each document's sealed `meta/<id>.json`.

**Conversion**: arXiv sources are kept as LaTeX (inlined main file plus the archive's `.bib`
files; a `.bbl` is converted to nothing, so citations without a `.bib` stay as `\cite{}` and are
checked as missing entries, which does not affect internal claims). HTML pages are converted with
`pandoc -f html -t markdown-raw_html-native_divs-native_spans-fenced_divs-bracketed_spans
--wrap=none` after taking the main content element; images, scripts, navigation and footers are
removed; the page title becomes the YAML `title`.

**Trimming** (applied in this order, by script):
1. Drop everything after `\appendix`, `\begin{thebibliography}` / `\bibliography{...}` (the command
   itself is kept), and sections titled Acknowledg(e)ments, Agradecimientos, References,
   Referencias, Bibliography, Appendix, Anexo, Notes, Data sources, Source data, Related content,
   Other articles, Explore further, See also (case-insensitive).
2. If the remaining text has more than 6,000 words, keep whole top-level sections (LaTeX
   `\section`, Markdown `#`/`##` of the top level used) in document order: always the abstract or
   text before the first section, and the last section whose title contains conclu, discussion,
   summary, outlook or "key" (if any); then the other sections in order, skipping any section that
   would take the total over 6,000 words, until none fits. Kept sections are not shortened.

## Amendment 1 (2026-12-06, after the first fetch, before any labelling)

The first fetch exposed two defects, fixed mechanically for every HTML document; the two arXiv
picks are unchanged.

1. *Statistics Explained* pages whose title begins with "Test", "Draft" or "Sandbox", or that
   contains "/" (sub-pages), are editors' drafts and are skipped (the first pick was a page
   titled "Test SDG E2").
2. HTML conversion: the main content element is `id="page-document"` if present, else `<main>`,
   else `<article>`; pandoc's output format also drops `header_attributes` and
   `link_attributes`, and empty links `[](...)` are removed. A heading (any level) titled
   Footnotes, Notes, References, Related content, Other articles, Explore further or See also
   ends the document: it and everything after it are dropped.
3. Trimming step 2: when the top heading level used has a single heading (the page title),
   sections are taken at the next level (the first EEA pick lost all its text to this).
