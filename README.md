# texclaim

Checks that each cited statement in a LaTeX, Markdown or Word manuscript (or a report, policy,
memo or news article in ODT, RTF, EPUB, HTML, text or PDF) is supported by the work
it cites, checks uncited statements, the abstract and the conclusions against the manuscript's own
results, and on later runs re-checks only what changed. Use it from the command line or from a web
app in English or Spanish.

```text
texclaim check path/to/paper        # command line
texclaim serve --open               # web app at http://127.0.0.1:8765
```

**Guides:** [docs/GUIDE.md](docs/GUIDE.md) (English), [docs/GUIA.md](docs/GUIA.md) (español),
[AGENTS.md](AGENTS.md) (for AI agents that set texclaim up for you).

## Web app

`texclaim serve` starts a local web app (no login, bound to 127.0.0.1). Create a project by
uploading a folder, a `.zip` or single files (or by opening a local folder in place), pick the
model, claim length and which sections to check, then run. Results update live. Then you can:

- **Overview**: verdict breakdown for citations and for internal claims, source coverage, cost,
  and downloads (HTML, Word, Markdown, JSON reports; a Word copy of the manuscript with a comment
  at each finding; all source files as a `.zip`).
- **Findings**: filter by verdict, kind (citations, internal claims, abstract and conclusions) and
  text. Each finding shows the explanation and suggested fix, and the cited PDF opens next to it at
  the quoted page with the quote highlighted (keys: <kbd>j</kbd>/<kbd>k</kbd>).
- **Your verdict**: in a finding (or in **Claims**), *Your verdict* sets your own judgement (True,
  Partly true, False, Not supported, Can't tell, N/A; compliance and contract documents use their
  own words). It is shown as "yours" next to the model's verdict, never replaces it, and the toast
  offers **Undo**; *Clear* removes it.
- **Dependencies**: which statements rest on which ("rests on" / "used by"). Links found
  automatically are suggestions (dashed) until you confirm one (✓) or reject it (✕); a confirmed
  link passes your verdicts on to the statements that rest on it.
- **Document**: the manuscript with each claim coloured by its verdict.
- **Sources**: each cited work's status. View or download its PDF (or the extracted text or
  abstract), and upload the PDF of a closed-access work.
- **Graph**: a knowledge graph of sections, claims, cited works and the entities they mention
  (methods, datasets, metrics, results), coloured by verdict, with search, layouts and PNG/JSON export.

The UI language follows the browser and can be switched (EN/ES); there are light and dark themes.

**Settings** (top bar) configures everything without editing files: the default model, agent CLIs
(test or use one as default), API keys (write-only: the browser never receives them), OpenAlex and
Asta keys, contact email, and defaults for language, claim length and budget. Each project has its
own settings with an **Advanced** section: evidence, token limits, parallel checks, source order,
download limits, PDF folders, citation macros and screening. The same configuration is available as
`texclaim config show|set|unset|test` and over HTTP (`/api/config`).

## Formats

| Format | Citations | Bibliography |
| --- | --- | --- |
| LaTeX | `\cite`, natbib, biblatex | `.bib` |
| Markdown | pandoc `[@key]`, `@key`; or `[1]`, `[2-4]`, `(He et al., 2016)` | YAML `bibliography:`, any `.bib`, or a final "References" list |
| Word (`.docx`) | Zotero/Mendeley/EndNote fields, typed `[@key]`, numeric or author-year | embedded citation data, a `.bib`, or the "References" list |

| OpenDocument (`.odt`), RTF, EPUB | as Word (through pandoc) | as Word |
| HTML (`.html`, `.htm`) | as Markdown; page furniture (menus, ads, share bars) is removed; title, byline and date kept | a reference list |
| Text (`.txt`) | headings inferred (numbered, ALL CAPS, underlined) | a reference list |
| PDF with a text layer | only with `--main report.pdf` (a folder's PDFs are cited works); scans are refused | a reference list |
| Web page | `--main https://...` (or *Web page* in the app): fetched once with safety checks, archived copy checked | - |

Markdown, Word, ODT, RTF and EPUB need [pandoc](https://pandoc.org). Locations in reports are
lines for Markdown and text, paragraphs (`¶`) for Word, ODT, RTF, EPUB and HTML, and pages for
PDF. See `examples/` for one manuscript in each format, including a policy (`policy_en`) and a
news article (`news_en`), and a memo checked against a contract (`contract_en`).

### Document profiles

Documents without citations are checked against themselves: the summary and conclusions against
the body, and (with a profile) obligations, numbers, dates, quotes and definitions. The profile
(`academic`, `report`, `compliance`, `contract`, `news`, `statistics`) is decided once on the first
check (academic for LaTeX or anything with a bibliography, news for an HTML article, otherwise
report) and kept in `.texclaim/profile.json`; set it with `--profile`, `texclaim profile` or the
project settings. Compliance and contract profiles name verdicts in their own words (Compliant /
Gap; Accurate / Misstated).

### Links, footnotes and a reference document

Without a bibliography, links and source footnotes are the citations: links to project files are
read as sources (with their anchors as pinpoints), DOI and arXiv links are looked up like papers,
and linked web pages are fetched with the guarded client (news articles by default,
`--fetch-links` otherwise). `texclaim check memo/ --against contract.pdf` (or *Check everything
against this document* in the app) checks every statement against one document, with
clause-aware evidence. Free **document checks** report clauses that do not exist, undefined
terms, amounts and dates absent from the source, arithmetic that does not add up and broken
links. `texclaim export memo/ --format docx-comments` writes a Word copy of the manuscript with a
comment at each finding. See `examples/contract_en`.

### A folder of documents

`texclaim check memo/ --corpus evidence/` checks the statements against a folder of evidence:
PDFs, Word and other office files, spreadsheets, slides, emails (`.eml`, `.mbox`; `.msg` with
`pip install 'texclaim[msg]'`), zip archives, meeting transcripts (`.vtt`, `.srt`), YAML/JSON and
plain text. The folder is read once into an index in texclaim's cache (it stores the documents'
extracted text; `texclaim corpus forget DIR` deletes it), and later checks read only new or
changed files. Each statement is checked against the best passages of up to six documents;
superseded drafts and versions are left out, amendments prevail over the agreement, and every
quote says which file, page, slide, cell or timestamp it comes from. The report lists the
documents consulted and the ones that could not be read (scans need OCR first);
`texclaim doc show DOC` says what one document supports or contradicts, and `texclaim export
memo/ --format matrix` writes the evidence matrix (claim, verdict, document, location, quote,
reviewer, date) for Excel. A folder marked confidential (`--corpus-privacy confidential`) is read
only by the models you allow (local ones by default).

### Several documents in one project

A website's pages, a set of policies or a report series can be one project: `texclaim check site/
--all` (or open the folder in the web app) checks every document as a manuscript, and the other
documents are its folder of evidence (their best passages, not their full text). Contradictions
across documents (one page says 1.2 million customers, another 1.5 million) are found in code
with both locations, dependency links and cascades cross documents, and the report and the web
app group the findings by document. `examples/multi_en` has four pages with planted errors.

### Tables

Statistics briefs and reports cite tables. Outside academic papers, CSV, TSV, XLSX, ODS and
PC-Axis (`.px`, INE) files are read as tables: in folders, as linked sources, as the
`--against` document, and the manuscript's own tables when a sentence refers to one ("como
muestra la Tabla 1"). The model only copies each statement's figures into a small structured
form; texclaim finds the cell, applies the stated rounding and computes year-on-year changes,
differences, percentage points and ratios itself. A figure that matches one cell is decided in
code, with the file, sheet and cell (`Ocupados!C9`) and the computation in the report, so
"bajó un 1,15 %" written for a fall of 1.15 percentage points is caught. `examples/statistics_es`
is a short Spanish brief with INE-style CSV, XLSX and PC-Axis files and planted errors.

### Quotations and attributions

News articles and reports quote people and name sources. Quotations (“ ”, « », ‘ ’, " ", partial,
with brackets or ellipses) are compared word for word with the speaker's turns in transcripts
(`.vtt`, `.srt`, speaker-labelled text) in a folder of documents: a quote said by that person is
confirmed and a quote said by someone else is flagged, both without a model call, with the
transcript and time stamp (`00:02:09`) in the report. Near matches go to the model with a word
diff (misquoted), partial quotes whose sentence changes their meaning with the full sentence
(out of context), and quotes in another language as translations. "According to X" is matched
to a linked page, a folder document or a speaker, and checked against it (misattributed when it
does not say it). Ties and unnamed speaker labels are yours to settle, once, in Sources →
Attributions or with `texclaim attribution map|speaker`. `examples/news_en` has an interview, a
press conference and planted misquotes.

### Figures

Statements about your own figures are checked against the figure itself: a sentence that refers
to a figure (`\ref`, `\cref`, `\autoref`, `@fig:x`, "Figure 3", "Fig. 3", "figura 3") and each
figure caption become checks with the figure's image as the evidence, read by a model that reads
images. Figures found:

| Manuscript | Figures |
| --- | --- |
| LaTeX | `figure`/`figure*` and subfigures with `\includegraphics` (PNG, JPG, PDF, EPS; `\graphicspath`, names without extension), `\includesvg`, `tikzpicture`/pgfplots inline or through `\input` |
| Markdown | `![caption](file){#fig:x}` alone in its paragraph, ```` ```mermaid ```` and ```` ```dot ```` blocks |
| Word | the document's images (pandoc `--extract-media`) |

Figures are rendered to PNG once and cached (Pillow for images, `pdftoppm` for PDF, `gs`/`magick`
for EPS, `rsvg-convert` or `magick` for SVG, `pdflatex`/`lualatex` for TikZ with your preamble and
**no shell escape**, `dot` for Graphviz, `mmdc` for Mermaid). A figure that cannot be rendered
gives *Can't tell* with `FIGURE_NOT_RENDERED` and the reason. The model that reads figures is
`TEXCLAIM_VISION_MODEL` (default: the main model when it reads images: `cli:claude`, `cli:codex`,
`cli:pi` and most API models; `cli:agy` cannot); without one, figure checks are *Can't tell* with
`NO_VISION_MODEL` and are made as soon as one is set. A local llama.cpp server is asked once with
a tiny image (`LLAMACPP_VISION=auto|yes|no`; `texclaim config test --vision`). Each image adds
about 1-2k input tokens; `--dry-run` lists the figure checks. Thumbnails appear in the findings,
the document view, the HTML export and the graph.

## Bibliography checks

Every run also compares each cited `.bib` entry with its OpenAlex record (or its Crossref record
when OpenAlex has none), without a model, and lists the result in the report and in the web app's
**Sources** tab:

| Code | Severity | Meaning |
| --- | --- | --- |
| `DOI_MISMATCH` | error | the DOI resolves to a work with another title |
| `RETRACTED` | error | OpenAlex or Crossref marks the work as retracted |
| `METADATA_MISMATCH` | warning | year more than one apart, or a different first author |
| `TITLE_MISMATCH` | warning | the title differs (work found by arXiv id, PubMed id or title search) |
| `AUTHORS_MISMATCH` | warning | an author not in OpenAlex's list, or a different number of authors |
| `VENUE_MISMATCH` | warning | the journal differs (abbreviations such as *Phys. Rev. Lett.* match) |
| `BIBLIO_MISMATCH` | warning | volume, issue or pages differ |
| `DUPLICATE_ENTRY` | warning | the same work under two keys (same DOI, or same title and year) |
| `PUBLISHED_VERSION` | info | the entry cites a preprint that has since been published |
| `UNPROTECTED_CAPS` | info | title words such as `BERT` or `ImageNet` that most BibTeX styles lower-case |
| `YEAR_OFF_BY_ONE` | info | one year apart, usually online-first vs print |
| `DOI_AVAILABLE` | info | OpenAlex knows a DOI the entry lacks |
| `METADATA_UNVERIFIED` | info | not found in OpenAlex or Crossref (or `--offline`): nothing compared |

A field is compared only when both sides have it; repositories (arXiv, institutional) are never
compared with a journal name, and `and others` in the authors is respected.

When entries disagree with the record, texclaim writes `texclaim_corrections.bib` next to the
report: each entry with the suggested values and the old ones in a comment above it. Your own
`.bib` file is never changed. The web app shows the same suggestions as a diff (**Sources →
Suggested corrections**) with a download button. Turn the Crossref and published-version lookups
off with `check_metadata = false` under `[sources]`.

## Reviewing the findings

- **Triage.** Mark each finding *open*, *accepted*, *dismissed* or *fixed*, with a note: in the
  Findings tab or with `texclaim review F-1a2b3c4d dismissed --note "..."`. Decisions are kept in
  `.texclaim/review.json` and survive re-runs while the sentence is unchanged. A dismissed finding
  is suppressed: it leaves the report and `--fail-on`.
- **What changed.** Each report compares itself with the previous one: findings resolved (new
  verdict, or sentence rewritten), new and still open (`changes` in the JSON report, a line in the
  Markdown report and on the Overview).
- **Annotated PDF.** `texclaim export paper/ --format pdf` (or *Manuscript PDF with notes* on the
  Overview) writes `texclaim_annotated.pdf`: a copy of the compiled PDF (`main.pdf`, or
  `--pdf PATH`) with a margin note at each open finding. The compiled PDF is only read.
- **Revisions.** `texclaim check paper_v2/ --since paper_v1/` checks only the claims that are new
  or rewritten since the earlier version's report, for example when answering reviewers. Inside
  one project this happens on its own: unchanged claims reuse their stored verdicts.

## Claim length and internal checks

`claim_scope` sets how much text each citation is checked against: `auto` (default; the model
decides from the sentence and its neighbours), `sentence`, `two` (the citing sentence and the one
before it) or `paragraph`.

Internal checks are on by default. Uncited statements are screened for check-worthiness, and the
abstract and conclusions are always checked. Each is then compared with the rest of the manuscript.
A statement backed only by its own restatement in the abstract or conclusions counts as unsupported.
Limit the checks to some sections with `internal.sections` (or the section picker in the web app).

```bash
texclaim check paper --claim-scope two --internal-section Results --internal-section conclusion
texclaim check paper --no-internal
```

texclaim finds the root `.tex` file, walks its includes, extracts every sentence, caption,
footnote and table row that cites something, obtains the cited works' text (your local PDFs, a
global cache, OpenAlex, arXiv), asks an LLM through [LiteLLM](https://docs.litellm.ai) whether each
source supports its statement, verifies the model's quotes against the source text in code, and
writes `texclaim_report.md` and `texclaim_report.json` next to your manuscript. It never modifies
your `.tex` or `.bib` files.

## Install

Needs Python 3.11+ and [pipx](https://pipx.pypa.io).

```bash
make install-global        # pipx install --editable, once, for the whole machine
texclaim --version         # open a new shell first if the command is not found
```

Code edits under `src/texclaim/` take effect immediately. A new dependency, a changed entry point
or a version bump needs `texclaim self-install` (or `make install-global`) again.
On Windows run `pipx install --editable . --force` directly.

**Docker** (web app with pandoc; no agent CLIs inside, so use a provider key, a local server or
`demo`):

```bash
docker build -t texclaim .
docker run --rm -p 8765:8765 -v texclaim-data:/data --env-file .env texclaim
```

Once a version is released, `pipx install texclaim` and `ghcr.io/carlosandres12/texclaim` work
too.

## Configure

A model is required; there is no default. Any LiteLLM model string works:

Copy `.env.example` to `.env` (git-ignored) and fill it in, or export the variables:

```bash
export TEXCLAIM_MODEL="<provider>/<model>"      # or "demo" for fake verdicts without a key
export OPENAI_API_KEY=...        # or ANTHROPIC_API_KEY, GEMINI_API_KEY, ... (LiteLLM reads these)
export OPENALEX_API_KEY=...      # optional: free key, higher limits, full-text downloads
export ASTA_API_KEY=...          # optional: Asta / Semantic Scholar, a further source of PDFs and abstracts
```

### No API key: use an agent CLI you are logged in to

If [Claude Code](https://claude.com/claude-code), [Codex](https://github.com/openai/codex), pi or
Antigravity (`agy`) is installed and logged in, texclaim can use it as the model, with no API key.
This is how a Claude (Pro/Max) or ChatGPT (Plus/Pro/Business) subscription pays for the checks:

```bash
texclaim check paper --model cli:claude          # Claude Code (your subscription)
texclaim check paper --model cli:claude/haiku    # with its --model option
texclaim check paper --model cli:codex           # Codex CLI (your ChatGPT subscription; `codex login`)
texclaim check paper --model cli:codex/gpt-5-mini  # with its --model option
texclaim check paper --model cli:pi              # pi, with its own configured provider
texclaim check paper --model cli:agy             # Antigravity (Gemini)
```

The web app (Settings → Agent CLIs) lists the installed CLIs, lets you type each one's model, test it and make it the default; `texclaim doctor` reports them too.
Each check runs the CLI once in print mode, in an empty temporary folder:
- Claude Code and pi run with all tools disabled.
- Codex cannot disable its tools, so it runs with `--sandbox read-only`, no approvals, no web
  search, `--ignore-user-config` (no MCP servers) and `--ephemeral`.
- Antigravity cannot disable its tools, so it runs with `--sandbox --mode plan`. Prompts include
  text from third-party papers, so prefer `cli:claude` or `cli:pi`.

Costs show as $0 because these CLIs bill your subscription, not per call. For `cli:claude`,
texclaim removes `ANTHROPIC_API_KEY` from the CLI's environment (and `OPENAI_API_KEY` for
`cli:codex`) so that it uses your subscription login; set
`TEXCLAIM_CLI_KEEP_KEYS=1` to keep the key instead. Expect about 30 s per paper with Claude Code
and a few minutes with Antigravity.

`texclaim init <paper>` creates `<paper>/.texclaim/config.toml` and offers to request a free
OpenAlex key. Settings resolve as CLI flag, environment, paper config, global config, default.
**Secrets are never read from the paper config**; texclaim refuses a key-like field there. Keys
belong in the environment, the OS keyring (`pip install texclaim[keyring]`) or the global config
(`~/.config/texclaim/config.toml`, mode 0600).

```toml
# <paper>/.texclaim/config.toml  (safe to commit)
model = "<provider>/<model>"
report_language = "auto"          # auto (follows the manuscript) | en | es
fail_on = ["contradicted", "missing_bib_entry"]
pdf_dirs = ["papers"]

[budget]
max_llm_usd_per_run = 5.00
```

## Daily use

| Command | What it does |
| --- | --- |
| `texclaim check [FOLDER]` | Full pipeline; writes the reports. `--dry-run` plans and estimates cost |
| `texclaim fetch [FOLDER]` | Resolve and download sources, no LLM; prints which PDFs you must add |
| `texclaim status` / `show --at FILE:LINE` | Counts, or one unit in full with quotes and page links |
| `texclaim ignore F-xxxxxxxx --reason "..."` | Suppress a finding (`unignore` reverses it) |
| `texclaim clean` | Delete the paper's state; config and suppressions stay |
| `texclaim cache info\|prune\|path` | Inspect or shrink the global cache |
| `texclaim doctor` | Check the install, FTS5, keys (never printed), OpenAlex, model support |
| `texclaim serve` | The web app (`--host`, `--port`, `--open`) |
| `texclaim export --format html\|docx` | Convert the Markdown report |
| `texclaim sources export` | Copy each cited work's PDF (or text) into `sources_export/` |
| `texclaim graph [--llm]` | Build the knowledge graph (`.texclaim/graph.json`) |
| `texclaim mcp [FOLDER]` | Serve the knowledge graph to agents over MCP (stdio) |

Closed-access papers: put the PDF at `papers/<bibkey>.pdf` (a Zotero storage folder listed in
`pdf_dirs` also works). `texclaim fetch` prints the exact paths still missing.

Only new or changed claims and sources are re-verified; an interrupted run resumes by itself
(`--resume` continues an interrupted `--force`/`--recheck`). Changing the model re-verifies
nothing unless you pass `--recheck stale-model`.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Completed, no finding matches `--fail-on` |
| 1 | Completed, at least one finding matches `--fail-on` |
| 2 | Usage or configuration error (no model, a secret in the paper config, a concurrent run) |
| 3 | Incomplete: provider errors, exhausted budget or interruption (takes precedence over 1) |

Suppress inline with `% texclaim: ignore[bibkey] reason` on the claim's line or the line above.

## Knowledge graph and agents

Every check also builds a knowledge graph. Nodes are sections, claims, cited works and entities;
edges are citations (with their verdicts), evidence links between internal claims and the sections
that back them, and mentions. It is stored in `.texclaim/graph.json`. Entities are extracted by the
model when one is configured, otherwise by heuristics, and are cached per claim. As CodeGraph does
for code, `texclaim mcp` exposes the graph to agents with the tools `graph_search`,
`graph_neighbors`, `claim_detail` and `findings`:

```bash
claude mcp add texclaim -- texclaim mcp /path/to/paper
```

## Confidentiality

texclaim sends manuscript sentences and source passages to the model provider you configure. For
unpublished or confidential work, point `model` at a local backend such as Ollama
(`ollama/qwen3`) or llama.cpp.

### Local models with llama.cpp

Start [llama.cpp](https://github.com/ggml-org/llama.cpp)'s server with a context of at least 16k
tokens, then use the model string `llamacpp/<name>` or, the same thing, `local/<name>` (the name is only a
label for a server that serves one model). Any OpenAI-compatible server works this way, such as
oMLX, LM Studio or vLLM; the settings `LLAMACPP_*` can also be given as `LOCAL_*` environment
variables (`LOCAL_API_BASE`, `LOCAL_API_KEY`, …):

```bash
llama-server -m Qwen3.5-4B-Q4_K_M.gguf -c 32768 --port 8080
texclaim check paper --model llamacpp/qwen3.5-4b
```

- `LLAMACPP_API_BASE` sets another address (default `http://127.0.0.1:8080/v1`), and
  `LLAMACPP_API_KEY` the key if the server was started with `--api-key`. texclaim never sends
  your `OPENAI_API_KEY` to it.
- texclaim reads the server's context size from `/props` and fits the evidence to it, and sends the
  answer schema so llama-server constrains the JSON with a grammar.
- Requests go one at a time, because llama-server's slots share one context and parallel
  long prompts overflow it. With a GPU and a large context, `LLAMACPP_PARALLEL=N` sends N at
  once; each then gets context / N tokens.
- Other OpenAI-compatible servers (oMLX, LM Studio, vLLM) work the same way: set
  `LLAMACPP_API_BASE` to their `/v1` address. They have no `/props`, so set `LLAMACPP_CONTEXT`
  to the model's context size if it is small; otherwise the usual evidence budget applies.
- One answer may use up to 16384 tokens, thinking included (`LLAMACPP_MAX_OUTPUT` changes it).
- Figures need a model that reads images: `LLAMACPP_VISION=auto` (default) asks the server once
  with a tiny image and remembers the answer; `yes` or `no` skips the question.
- For thinking models, start the server with `--reasoning-budget 0` for faster answers.
- In the web app, Settings → Local models sets all of this (also for Ollama), lists the models
  the server serves (**Find models**), tests one and makes it the default.

`<paper>/.texclaim/` holds copyrighted source text in `state.db`. It git-ignores itself, but check
before zipping the folder for arXiv or a journal, or syncing it to Overleaf; run `texclaim clean`
if in doubt. Do not keep `.texclaim/state.db` on network drives or synced folders: SQLite WAL
mode is unreliable there (state can always be rebuilt).

OpenAlex and arXiv are queried only for works your manuscript cites, within their rate limits;
texclaim never bypasses access controls.

## Development

```bash
uv sync --all-extras                    # exact versions from uv.lock
make test lint                          # uses .venv when it exists, otherwise the tools on PATH
make web                                # rebuild the React UI into src/texclaim/web/static
make e2e                                # browser tests (Playwright, Chromium)
TEXCLAIM_LIVE_TESTS=1 pytest -m live    # real network and LLM calls, opt-in
```

The web UI lives in `web/` (Vite, React, TypeScript, Tailwind, Radix). `npm run dev` there proxies
`/api` to a running `texclaim serve`.

CI (`.github/workflows/ci.yml`) runs lint, the unit tests on Python 3.11 and 3.13, the type check,
a check that the committed web build matches the sources, and the browser tests. Pushing a tag
`vX.Y.Z` that matches `__version__` publishes to PyPI (trusted publishing) and to GHCR
(`release.yml`).

`make eval-papers MODEL=<model>` measures accuracy end to end on the example papers (see
`evals/gold/README.md`); `evals/RESULTS.md` compares the models measured so far. `make eval-fast
MODEL=<model>` runs every evaluation's fast tier (a fixed sample) side by side within 5 minutes,
answering from each evaluation's answer bank first, so a run with nothing changed makes no model
call; each eval's `--full` keeps the complete measurement. `evals/docs` measures the non-academic
documents (policies, contract memos, web pages, reports, a PDF statistics brief, a folder of
evidence, tables and quotes; `evals/docs/RESULTS.md`), and `python evals/compare.py MODEL...`
prints one comparison table per fast tier.

See `PROGRESS.md` for build status and `DECISIONS.md` for design choices made along the way.
