# texclaim for AI agents

This file tells an AI agent (Claude Code, pi, Antigravity, Codex, …) how to install, configure and
run texclaim for a user. Humans: see `docs/GUIDE.md` (English) or `docs/GUIA.md` (español), or
open the web app's **Help → Setup guide**.

## Ground rules

- **Never print, log or commit secret values.** Read only whether a key is set
  (`texclaim config show --json` or `GET /api/config`). Keys live in a `.env` file with mode 0600.
- **Ask the user before** storing a key they have not given you, choosing a paid model, or running
  a full check (it calls a model once per citation; ~$0.02-0.05 per short paper with a small model).
- Prefer `--dry-run` / `texclaim config test` before a real run.
- Do not edit the user's manuscript; texclaim never modifies `.tex`, `.md`, `.docx` or `.bib` files.
- **Set a verdict only when the user decides it** (`texclaim verdict`, `PUT /api/projects/{id}/verdicts`).
  A verdict is the user's judgement, never yours or the model's; do not confirm or delete
  re-anchored verdicts (`texclaim reanchor`) unless the user says so.

## 1. Check the installation

```bash
texclaim --version
texclaim doctor          # install, keys present (never printed), agent CLIs, model
texclaim config show     # keys set / not set, defaults, available agent CLIs
```

If `texclaim` is missing: `pipx install --editable <texclaim folder>` (or `make install-global`).
Manuscript formats: LaTeX, Markdown (`.md`), Word (`.docx`), OpenDocument (`.odt`), RTF,
EPUB, HTML (`.html`, `.htm`, `.xhtml`), plain text (`.txt`, headings inferred) and a PDF with a
text layer (only with `--main report.pdf`; a folder's PDFs are cited works; locations are pages,
two-column pages are flagged; scans are refused). `--main https://...` checks a web page: it is
fetched once (no private, loopback or single-label hosts, every redirect checked, 10 MB, 20 s,
generic user agent) and the archived copy in `.texclaim/archive/` is checked from then on.
Markdown, Word, ODT, RTF and EPUB need `pandoc`.

## Document profiles and non-academic documents

texclaim also checks documents without citations (reports, policies, memos, news articles). A
**profile** says what kind of document a project is: `academic`, `report`, `compliance`,
`contract`, `news` or `statistics`. It decides which sections count as the summary and the
conclusions (Executive summary, Key findings, Recommendations, Resumen ejecutivo, Conclusiones;
for news the headline, standfirst and first paragraph, and the closing paragraph), which kinds
of statement are checked, and the verdict labels (compliance: Compliant / Partial / Non-compliant /
Gap (no evidence) / N/A; contract: Accurate / Overstated / Misstated / Not in contract; the
others use the usual words).

- `auto` (the default) decides once, on the first check, and stores the decision in
  `.texclaim/profile.json` (kept by `texclaim clean`, can be committed): academic for LaTeX, a
  `.bib` or a reference list; news for an HTML article; otherwise report. A project checked
  before profiles existed stays academic, so its results are reused.
- Set it with `texclaim check PAPER --profile compliance`, `texclaim profile PAPER compliance`,
  the project setting `profile`, or `profile = "compliance"` in `<paper>/.texclaim/config.toml`.
  There is no environment variable for it. Changing it re-checks the statements once.
- Outside academic, each statement gets a type: fact, number, date, quote, entity, definition,
  obligation, procedure, opinion. All but opinion are checked by default; choose with
  `--claim-types number,obligation` or the project setting `claim_types`. A kind the user set
  (`texclaim kind`) replaces the detected type. Checked opinions and forecasts are answered
  Uncheckable (reason OPINION); Not applicable is Uncheckable with reason NOT_APPLICABLE.
- Reports carry `profile` at the top and `claim_type` on non-academic claims and units.
- Outside academic, a body statement (no summary or conclusion role) that the rest of the
  document neither repeats nor contradicts gets `@self` UNCHECKABLE `INSUFFICIENT_EVIDENCE`, not
  NOT_FOUND, and no finding: it is the document's own evidence.

### Links, footnotes and a reference document (outside academic)

- Without a `.bib`, hyperlinks and source footnotes (a URL, DOI, "Source:"/"Fuente:", a short
  note with a year or a file name) become citations with keys `lnk-<hash>` / `fn-<hash>`. DOI and
  arXiv links are looked up like academic works; links to files of the project (or of folders
  mapped with `[links] folders` in `config.toml`) are read as sources; other footnotes stay
  claims. "According to X" / "según X" is recorded as `attribution` on the claim. Bibliography
  checks skip links and notes without a DOI.
- Linked web pages are fetched with the same guarded client as web manuscripts, by default only
  for news articles; `--fetch-links/--no-fetch-links` or the project setting `web_fetch`
  (auto|on|off) changes it. **Ask the user before turning it on**: it contacts third-party sites.
- `texclaim check memo/ --against contract.pdf` checks every statement against one document
  (PDF, Word, ODT, RTF, EPUB, HTML, Markdown, text, CSV/TSV, XLSX, ODS, PC-Axis). Reports get
  `reference_document`; those checks have `bib_key` `@doc`. A contract checked this way uses the
  contract profile.
- Free document checks go into `integrity[]` with `group: "document"`: `CLAUSE_NOT_FOUND`,
  `UNDEFINED_TERM`, `AMOUNT_NOT_IN_SOURCE`, `DATE_NOT_IN_SOURCE`, `ARITHMETIC_MISMATCH`,
  `DATE_ARITHMETIC`, `BROKEN_LINK`, `BROKEN_ANCHOR`. They never change a verdict.

### Tables (statistics and other numbers)

Outside academic profiles, CSV/TSV, XLSX, ODS and PC-Axis (`.px`) files are read as tables, not
only as text: in folders, as cited (linked) files, as the `--against` document, and the
manuscript's own tables (LaTeX `tabular`, Markdown pipe tables, Word tables) when a statement
refers to one ("Tabla 2", `\ref{tab:x}`; pseudo-source `@tab:<n>`).

- The model extracts each statement's figures once (indicator, place, period, value, unit,
  change, difference, percentage points, ratio) into JSON, cached by statement text. The lookup,
  rounding tolerance and arithmetic are code: `11,2` = `11.2`, thousands separators, `%`, `€`,
  "miles"/"millones", accents, abbreviations and INE codes ("01 Andalucía") in labels.
- One matching cell: the verdict is decided in code (`origin: "table"`, no model call for the
  verdict): Supported within the stated rounding, Contradicted otherwise, with the cells and the
  computation in `what_is_wrong`. Several matching rows: the model decides with those rows as
  evidence. No match: the usual check over the rows as text.
- Report JSON: `units[].table_lookup` (`status`, `verdict`, `figures[]` with `measure`,
  `stated`, `computed`, `why` (`percent_vs_pp`, `direction`…) and `cells[]` with `source`,
  `sheet`, `cell` (`Sheet1!C12`), `value`, `labels`, `doc`); quotes carry `cell`.
- `[tables] enabled = false` in `config.toml` turns it off (tables are then rows as text). Academic
  projects are unchanged.

### A folder of documents (evidence)

`texclaim check memo/ --corpus evidence/` (repeatable; or `[corpus] folders = ["evidence"]` in
`config.toml`, or the project setting `corpus_folders`) checks the statements against a folder
of documents: PDF (scans are listed as unreadable, no OCR), Word, ODT, RTF, EPUB, HTML,
Markdown, text, tables (CSV/TSV, XLSX, ODS, PC-Axis `.px`; see "Tables"), PowerPoint, email (`.eml`, `.mbox`; `.msg` needs
`pip install 'texclaim[msg]'`), zip archives, transcripts (`.vtt`, `.srt`, speaker-labelled
text), YAML/JSON/TOML and source files.

- The folder is read into an index in the global cache (`<cache>/corpora/<id>/corpus.db`). **It
  stores the documents' extracted text**; `texclaim corpus forget DIR` deletes it. Re-indexing
  reads only new or changed files. `texclaim corpus index|status|search DIR` work without a model.
- Uncited statements get a check with `bib_key` `@corpus` (origin internal): up to 6 documents ×
  3 passages; superseded and excluded documents are never shown to the model. Cited works found
  in the folder (DOI, link file name, key = file name, title) are read from it (provider
  `folder`). Several equally good matches are a tie: `texclaim corpus match KEY DOC` settles it,
  **only when the user decides**.
- Not found in the folders is reason `NOT_IN_CORPUS`; it fails only with `--fail-on
  not_in_corpus`. Conflicting documents give reason `SOURCES_CONFLICT`.
- Precedence: dates, versions and stages come from file names (`audit-2023-final.pdf` supersedes
  `audit-2023-draft.pdf`; amendments prevail over the agreement but do not replace it). Change it
  **only when the user decides**: `texclaim doc set DOC paper/ --date 2024-03 --authoritative
  --exclude --supersedes OTHER`, or `PUT /api/projects/{id}/corpus/documents`
  (`{"document": "evidence/x.pdf", "changes": {"exclude": true}}`; null removes a value).
  `texclaim doc list|show` (what a document supports or contradicts).
- **Privacy**: a folder is `public` (default; a warning names hosted models before passages are
  sent) or `confidential` (`--corpus-privacy confidential`): then only models matching
  `privacy.allowed_providers` (`TEXCLAIM_ALLOWED_PROVIDERS`, default `llamacpp/*`, `ollama/*`,
  `ollama_chat/*`, `demo`; `cli:*` counts as hosted) may read it, for every model call
  (verification, screening, translation, link checks, figures), and linked web pages are not
  fetched. `cli:codex` and `cli:agy` cannot turn their tools off and are refused for folders
  unless `--allow-tool-cli` (setting `tool_cli_consent`). **Ask the user** before choosing a
  hosted model for a folder, and before `--allow-tool-cli`.
- Reports: `corpus` (folders, index location, `coverage`, `documents` consulted with their
  counts and precedence, `unreadable`, `ties`), quotes with `doc` (folder, path, ref,
  `file_sha256`, date, `indexed_at`) and `timestamp` / `cell` when relevant, `evidence_changed`
  on checks whose document changed since. `texclaim export paper/ --format matrix` (or
  `matrix-csv`) writes the evidence matrix: claim, verdict, document, location, quote, reviewer,
  date.
- API: `GET /api/projects/{id}/corpus`, `POST .../corpus/index` (job of kind `index`; follow
  `/events`: `index` events with `done`, `total`, `path`), `PUT .../corpus/documents`, `PUT
  .../corpus/matches` (`{"key": "smith2020", "document": "evidence/x.pdf"}`), `GET
  .../corpus/search?q=`, `GET .../corpus/view?document=` (per-document view), `POST
  .../corpus/forget` (`{"path": "evidence"}`), `GET .../matrix.xlsx|csv`. Project settings:
  `corpus_folders` (`[{"path": "evidence", "privacy": "public"}]`), `corpus_uncited`,
  `allowed_providers`, `tool_cli_consent`. MCP: read-only `corpus_search`.

### Quotations and attributions (transcripts)

Outside academic profiles (and for quotes, whenever a folder holds transcripts), texclaim checks
quotations and attributions against the project's transcripts (`.vtt`, `.srt`, speaker-labelled
text such as `[00:02:09] BECKER: ...`), linked documents and folder documents.

- Quotations (“ ”, « », ‘ ’, " "; partial quotes, `[brackets]`, ellipses) with a speaker named
  next to them ("said X", "dijo X", "according to X"; pronouns and roles resolve to the last
  person named) become a unit with `bib_key` `@quote`. Alignment is word for word, in code:
  verbatim by the speaker → SUPPORTED with no model call; verbatim by another named speaker →
  CONTRADICTED `WRONG_SPEAKER` with no model call; under an unnamed label ("Speaker 3") →
  UNCHECKABLE `SPEAKER_NOT_MAPPED`; the speaker's transcripts in that language lack the words →
  NOT_FOUND `NOT_IN_TRANSCRIPT`. A near match (word diff), a partial quote whose sentence may
  change its meaning, and a quote in another language go to the model, which answers
  `MISQUOTED` / `OUT_OF_CONTEXT` when the meaning changes.
- Report JSON: `units[].quote_check[]` (`quote`, `speaker`, `status`
  verbatim|wrong_speaker|unmapped|near|context|translated|not_in_transcript, `transcript`, `label`,
  `person`, `timestamp`, `diff_text`, `context`, `excerpt[]`); evidence quotes carry `timestamp`.
- Attributions ("according to X", "X says") resolve to a cited or linked source (`key:<key>`), a
  folder document (`doc:<folder>/<path>`) or a transcript speaker (`speaker:<name>`). A resolved
  attribution becomes a unit against that source (linked keys keep their key; folder documents
  and speakers get `bib_key` `@att-<hash>`), replacing the `@corpus` check; when the source does
  not say it the reason is `MISATTRIBUTED`. Unresolved attributions are listed and the statement
  is checked as before; equally good candidates are a `tie`.
- Report JSON: top-level `attributions` (`items[]` with `phrase`, `status`
  resolved|cited_here|tie|unresolved|yours|none_by_you, `target`, `candidates`, `verdict`;
  `quotes[]`; `transcripts[]`; `speakers[]`), `units[].attribution`, `claims[].attribution_source`.
- `NOT_IN_TRANSCRIPT` fails only with `--fail-on not_in_transcript`.
- **Only when the user decides it**: `texclaim attribution map "PHRASE" TARGET --paper P` (TARGET
  `key:K`, `doc:REF`, `speaker:NAME`, `none`; omit to forget), `texclaim attribution speaker
  TRANSCRIPT LABEL NAME --paper P` (`*` for every transcript), `PUT
  /api/projects/{id}/attributions/map` (`{"phrase": "the council", "target": "key:lnk-ab12cd"}`,
  null forgets) and `PUT /api/projects/{id}/attributions/speakers` (`{"transcript":
  "sources/press.txt", "label": "Speaker 3", "name": "Ana Ruiz"}`). Both are kept in
  `.texclaim/verdicts.json` (`attributions`, `speakers`) and used by the next check. Read them
  with `texclaim attribution list P [--json]` or `GET /api/projects/{id}/attributions`.

### Several documents in one project (multi-document)

A project may hold several manuscripts: a website's pages, a set of policies, a report series,
chapters in separate files. `texclaim check site/ --all` (or `--document FILE`, repeatable, glob
patterns allowed; or `documents = "all"` in `config.toml`; or the project setting `documents`)
checks **every document as a manuscript**: each statement against its own document (`@self`)
and, as `@corpus`, against the best passages of the other documents (the folder retrieval above,
never their full text; a statement no other document talks about gets no model call). The
choice is stored in `.texclaim/documents.json` (kept by `texclaim clean`, committable);
`texclaim documents DIR [all|FILE...] [--clear] [--json]` shows or changes it; `--main FILE`
checks one document. The web app opens a folder (or upload) with several manuscripts this way.

- Documents: Markdown, Word, ODT, RTF, EPUB, HTML, text and LaTeX roots (a `\documentclass`
  and `\begin{document}`); PDFs only when named; attached folders, the `--against` file, the PDF
  folders and README-like files never. Fewer than two documents found: one manuscript, keys
  unchanged.
- Claim keys stay `K-<hash>[#n]` (ordinals per document); a text an earlier document already
  holds gets the later document's tag: `K-<hash>@<tag>[#n]`.
- Dependency links may cross documents (copies are `repeats`; a `@corpus` quote holding another
  document's statement gives an evidence link; a number with its unit plus two shared words is a
  cue); between documents the sentence that names the other document rests on it, else the later
  document on the earlier. The cascade follows active links across documents.
- **Contradictions across documents** are found in code when reports are written: findings of
  kind `contradiction`, code `CROSS_DOC_CONTRADICTION`, with `file`/`line`/`claim_key`/`document`
  and `other` (the second location), `values` (`unit`, `here`, `there`), `detail`. They never
  change a verdict and fail only with `--fail-on contradiction`.
- Reports: `documents` (`documents[]` rows with `statements`, `checks`, `findings`,
  `contradictions`; `contradictions`; `cross_document_links`), `document` on units, claims and
  findings, `other_location` on `@corpus` units whose quote holds another document's statement,
  `cross_document`/`dependent_document`/`premise_document` on links. Without folders of its own,
  a `@corpus` Not found is no finding ("not in the other documents" is normal).
- Deferred: figures and the manuscript's own tables are not checked in a multi-document project.
- API: `GET /api/projects/{id}/documents` (`choice`, `documents`, `found`, `multi`, `rows`,
  `contradictions`, `cross_document_links`); project setting `documents` (`["all"]`, a list, or
  null for one manuscript; also written to `.texclaim/documents.json`).

## 2. Choose a model (one of three ways)

| Way | Model string | Needs |
| --- | --- | --- |
| Agent CLI already logged in | `cli:claude`, `cli:claude/haiku`, `cli:codex`, `cli:codex/<model>`, `cli:pi`, `cli:pi/<provider/model>`, `cli:agy`, `cli:agy/<model>` | The CLI installed and logged in; **no API key** |
| Provider API key | `anthropic/claude-haiku-5-5`, `openai/gpt-5-mini`, `gemini/gemini-2.5-flash`, `ollama/qwen3`, `llamacpp/<name>` (alias `local/<name>`: any OpenAI-compatible local server), … (any LiteLLM string) | The provider's key (not needed for Ollama or a llama.cpp `llama-server`) |
| Demo | `demo` | Nothing; fake verdicts for trying the UI |

`texclaim config show` lists which agent CLIs are installed. Prefer `cli:claude` or `cli:pi`:
they run with all tools disabled. `cli:codex` (Codex CLI logged in with a ChatGPT subscription)
cannot disable its tools and runs with a read-only sandbox, no approvals, no web search and without
the user's Codex config. `cli:agy` cannot disable its tools and runs sandboxed in plan
mode. The prompts contain text from third-party papers, so tools are a prompt-injection risk.

## 3. Configure (CLI)

```bash
texclaim config set TEXCLAIM_MODEL=cli:claude            # default model for every project
texclaim config set ANTHROPIC_API_KEY                    # no value: prompts without echo (user types it)
texclaim config set OPENALEX_API_KEY ASTA_API_KEY        # optional source keys (prompted)
texclaim config set TEXCLAIM_CONTACT_EMAIL=user@uni.edu  # polite identification for OpenAlex/arXiv
texclaim config set TEXCLAIM_REPORT_LANGUAGE=es TEXCLAIM_CLAIM_SCOPE=auto TEXCLAIM_MAX_USD=5
texclaim config unset OPENAI_API_KEY
texclaim config test                                     # tiny request to the default model
texclaim config test --model cli:agy --openalex --asta
texclaim config test --vision                            # can the figure model read an image?
texclaim config path                                     # which .env file is used
```

Settable names: `TEXCLAIM_MODEL`, `TEXCLAIM_CONTACT_EMAIL`, `TEXCLAIM_REPORT_LANGUAGE`
(auto|en|es), `TEXCLAIM_CLAIM_SCOPE` (auto|sentence|two|paragraph), `TEXCLAIM_MAX_USD` (0-1000),
`TEXCLAIM_REVIEWER` (name recorded on the user's verdicts), `TEXCLAIM_ALLOWED_PROVIDERS`
(comma-separated models that may read confidential folders), `TEXCLAIM_VISION_MODEL` (the model
that reads figures; default the main model when it reads images; `none` turns figure checks off), `TEXCLAIM_FIX_MODEL` (the model that writes fix plans; default
`cli:claude/opus`; `none` = no model), `TEXCLAIM_FIX_EFFORT` (its thinking effort: low, medium,
high, xhigh, max; default high),
`AZURE_API_BASE`, `AZURE_API_VERSION`, `OLLAMA_API_BASE`, `LLAMACPP_API_BASE`, `LLAMACPP_PARALLEL`,
`LLAMACPP_CONTEXT`, `LLAMACPP_MAX_OUTPUT`, `LLAMACPP_VISION` (auto|yes|no),
and the secrets `ANTHROPIC_API_KEY`,
`OPENAI_API_KEY`, `GEMINI_API_KEY`, `MISTRAL_API_KEY`, `DEEPSEEK_API_KEY`, `GROQ_API_KEY`,
`OPENROUTER_API_KEY`, `AZURE_API_KEY`, `LLAMACPP_API_KEY`, `OPENALEX_API_KEY`, `ASTA_API_KEY`.

Precedence: command-line flag > environment variable > paper config (`<paper>/.texclaim/config.toml`)
> global config > default. Real environment variables beat the `.env` file.

## 4. Configure (HTTP API of the web app)

With `texclaim serve` running (default `http://127.0.0.1:8765`; the API docs are at `/api/docs`):

```bash
curl -s localhost:8765/api/config                                  # never contains secret values
curl -s -X PUT localhost:8765/api/config -H 'Content-Type: application/json' \
     -d '{"values": {"TEXCLAIM_MODEL": "cli:claude", "OPENAI_API_KEY": null}}'   # null removes
curl -s -X POST localhost:8765/api/config/test -H 'Content-Type: application/json' \
     -d '{"target": "model", "model": "cli:claude"}'                # or {"target": "openalex"|"asta"}
curl -s -X POST localhost:8765/api/config/test -H 'Content-Type: application/json' \
     -d '{"target": "llamacpp"}'          # or "ollama": lists the models the local server serves
curl -s -X POST localhost:8765/api/config/test -H 'Content-Type: application/json' \
     -d '{"target": "vision"}'            # sends a tiny image to the model that reads figures
```

Per-project settings (`GET/PUT /api/projects/{id}/settings`) accept: `model`, `claim_scope`,
`report_language`, `internal_enabled`, `internal_sections`, `max_usd`, `offline` (no source or
bibliography lookups; the text still goes to the chosen model), `main`,
`evidence_strategy` (auto|full|passages), `full_text_max_tokens`, `passage_budget_tokens`,
`concurrency`, `source_order` (subset/order of local, cache, openalex_content, oa_locations,
arxiv, asta, abstract), `openalex_max_usd`, `arxiv_max_downloads`, `pdf_dirs`,
`extra_cite_commands`, `internal_max_claims`, `screening` (auto|llm|heuristic|none),
`links_detect` (auto|free|llm|off; default auto: model links too when link checks are on and
the project's model is a measured remote or subscription model; they are cached per statement and
paid from `max_usd`), `evidence_links` (auto|active|suggested; used only when link
checks are off), `links_verify` (model|off: blind link checks, default model), `links_verify_model`
(default: the project's model), `links_verify_checks` (1-3, default 2), `links_verify_models`
(one model per check: `[check 1, check 2, tie-break or check 3]`, null entries = the check model;
a model not on the measured list only suggests), `links_verify_tiebreak` (default true: with two
checks, a split of "rests on it" and "no link" is decided by a third check), `cascade_recheck`
(auto|ask|never; default auto), `watch` (true only for local-folder projects: re-check when files change),
`vision_model` (the model that reads figures; `none` = off), `figures_enabled`,
`profile` (academic|report|compliance|contract|news|statistics; null = auto, decided once),
`claim_types` (checked statement types outside academic; null = all but opinion),
`against` (a file of the project every statement is checked against; null = off), `web_fetch`
(auto|on|off: fetch linked web pages), `link_folders` (`{"https://intranet/docs/": "/abs/folder"}`),
`documents` (`["all"]` or a list: a multi-document project; null = one manuscript),
`fix_model` (the model that writes fix plans; `none` = no model), `fix_effort` (its thinking
effort, low|medium|high|xhigh|max; null = high).
`null` means the default.

Other endpoints: `POST /api/projects` (multipart `files`, `name`; a lone PDF becomes the
manuscript), `POST /api/projects/local` (`{"path": "/abs/folder"}`), `POST /api/projects/url`
(`{"url": "https://...", "name": ""}`: fetches a web page with the guards above),
`GET /api/projects/{id}/profile` (stored profile, how and why, label set, checked types), `POST /api/projects/{id}/runs` (`{"force": false, "dry_run": false}`),
`GET /api/projects/{id}/events` (SSE progress), `GET /api/projects/{id}/report`,
`GET /api/config/agents/{agent}/models` (models an agent CLI offers), `GET /api/projects/{id}/report.{md,json,html,docx}`, `GET /api/projects/{id}/graph`,
`GET /api/projects/{id}/annotated.pdf`, `GET /api/projects/{id}/comments.docx` (a Word copy of
the manuscript with a comment at each open finding), `GET /api/projects/{id}/fixplan` (the last fix plan: `plan`, `counts`, `drafted_by`, `outdated`),
`POST /api/projects/{id}/fixplan` (`{"model": null, "effort": null}` or `{"no_model": true}`: writes
`texclaim_fix_plan.md` and `texclaim_fix_problems.json` into the project folder; with a model it
makes one call to the fix model), `GET /api/projects/{id}/fixplan.{md,json}`,
`GET /api/projects/{id}/fixplan/history` (every plan, newest first, with `progress`: `total`, `open`,
`resolved` in the current report), `GET .../fixplan/history/{hid}` (one plan; each problem has `open`),
`GET .../fixplan/history/{hid}/download.{md,json}`, `DELETE .../fixplan/history/{hid}` (not the current one),
`GET /api/projects/{id}/figures` (the manuscript's
figures: number, caption, render status, `image`), `GET /api/projects/{id}/figures/{sha}.png`
(a rendered figure), `PUT /api/projects/{id}/review/{finding_id}`
(`{"status": "dismissed", "note": "..."}`). Record a review only when the user decides it.
Claims and verdicts: `GET /api/projects/{id}/claims` (every claim with `key`, `own_verdict`,
`human`, `effective_verdict`; plus `reanchor[]`), `PUT /api/projects/{id}/verdicts`
(`{"claim": "K-...", "label": "false", "source": null, "note": "...", "evidence": "doc.pdf#4"}`;
labels true, partly, false, not-supported, cant-tell, not-applicable, clear; the response has
`previous` for Undo), `GET /api/projects/{id}/verdicts/orphans`, `POST
/api/projects/{id}/verdicts/confirm` (`{"target": "K-old", "action": "confirm|attach|delete",
"claim": "K-new"}`). Every verdict change rewrites the report files without model calls.
Dependency links (claim A rests on claim B): `GET /api/projects/{id}/links` (`links[]`,
`orphans[]`), `PUT /api/projects/{id}/links` (`{"action": "add|confirm|reject|clear|kind|reverse",
"dependent": "K-...", "premise": "K-...", "kind": "derives|restates|repeats", "group": "A", "note":
"..."}`; `kind` changes only the kind of an automatic link (a suggested link stays suggested);
`reverse` rejects the link and adds the other direction; the response has `previous` (and
`previous_all`) for Undo and `warning` when the link closes a cycle), `POST
/api/projects/{id}/links/detect` (`{"llm": false}`; re-detects and checks the links: uncached
checks call the model), `POST /api/projects/{id}/links/verify` (`{"model": null, "checks": 2,
"models": ["cli:codex/gpt-6-luna", "cli:claude"], "tiebreak": true}`: runs the blind link checks
now and waits; calls the model, answers are cached; 400 with no model or the demo), `GET
/api/projects/{id}/links/estimate` (what checking the links would cost now: `links`, `calls` (link checks plus model-link requests), `check_calls`,
`cached`, `cost_usd`/`billing`, `minutes`, `usable`, `measured`, `models`, `tiebreak`,
`tiebreaks` (tie-breaks the cached answers already call for), `prompt_changed` (links checked
with an older prompt, checked again), `model_links`; no model call),
`POST /api/projects/{id}/links/check` (the same checks as a background job of kind `links`: follow
`/events` (`batch` events), stop with `/runs/cancel`; 409 while another run goes). Add, confirm,
reject, re-kind or reverse a link only when the user decides it; a rejected pair is never
suggested again. **By default no automatic link cascades** (`dependencies.auto_cascade = "confirmed"`, since the
held-out scoring of 2026-12-08 found about half of them wrong): a link the checks verify stays
suggested with `held: true` until the user confirms it. With `auto_cascade = "checked"`,
automatic links cascade only when independent blind checks agree **and** the
check model is on the measured list (`measured_models` in `GET /api/config`; extend it with
`dependencies.trusted_models`): each link's `checks` has `outcome` (verified, rejected, split,
reversed, incomplete), `unmeasured` (true: verified by a model not on the list, so it stays
suggested until the user confirms it), `tiebreak` (true: 2 of 3 checks agreed, a tie-break
decided), `overstates_premise` (a note only, never a cap or a finding: the dependent claims more
than the premise shows), `prompt_version` and `items[]` (one per check: `direction`
forward|reverse|none, `kind`, `reason`, `confidence`, `model`, `overstates`, `tiebreak`). A link
with `status` rejected and
`origin` auto was not confirmed by the checks (the checks miss real links); the user can still
confirm it. Cascade (verdicts passed along active links): `POST
/api/projects/{id}/cascade/preview` (`{"claim": "L52", "label": "false", "source": null}`: `count`
and `affected[]` that would change, and `may_rest[]`: statements linked only by a suggested or
not-confirmed link, not affected unless the user confirms that link; nothing saved), `GET /api/projects/{id}/cascade/explain?claim=L90` (`because`, `root`,
`chain_text`, `notes`), `GET /api/projects/{id}/cascade/recheck` (offered re-checks with
`cost_usd`/`billing`), `POST /api/projects/{id}/runs` with `{"recheck": "cascaded"}` runs them,
`PUT /api/projects/{id}/kinds` (`{"claim": "K-...", "kind": "assumption"}`; only when the user
decides it), `GET /api/projects/{id}/stale` (statements changed since the report), `GET
/api/projects/{id}/watch`. Verdict, link and kind responses include `cascade` (the offers) and
`started` (true when `cascade_recheck` is auto and a run began).

The server accepts only loopback names, IP addresses, the `--host` name, this machine's own names
with `--host 0.0.0.0`, and names given with `--allow-host` / `TEXCLAIM_ALLOW_HOSTS`; requests
that change something are refused when their `Origin` is another site.

## 5. Run

```bash
texclaim check paper/ --dry-run            # plan and estimate, no model calls
texclaim check paper/                      # LaTeX, Markdown, Word, ODT, RTF, EPUB, HTML, TXT; writes texclaim_report.{md,json}
texclaim check memo/ --main policy.pdf --profile compliance   # a PDF with a text layer, compliance labels
texclaim check news/ --main https://example.org/story        # a web page (archived copy)
texclaim profile paper/                    # show (or set: `texclaim profile paper/ report`) the profile
texclaim check site/ --all                 # every document a manuscript, the others its folder (remembered)
texclaim documents site/ [all|FILE...] [--clear]   # show or set the documents of the project
texclaim check paper/ --model cli:claude --claim-scope two --internal-section Results
texclaim export paper/ --format docx       # or html; pdf = compiled PDF copy with margin notes
texclaim export memo/ --format docx-comments   # Word copy of the manuscript with a comment per finding
texclaim fix-plan paper/ [--model M] [--effort high] [--no-model] [--print]   # texclaim_fix_plan.md (agent prompt) + texclaim_fix_problems.json
texclaim fix-plan paper/ --history | --show ID   # earlier plans (.texclaim/fixplans/), how many of their problems are resolved now
texclaim check memo/ --against contract.pdf    # every statement against one reference document
texclaim check paper_v2/ --since paper_v1/ # only claims new or rewritten since that report
texclaim review F-1a2b3c4d dismissed --note "the source says so on p. 4"   # open|accepted|dismissed|fixed
texclaim claims paper/ --mine --json        # claims with keys K-..., own / user / effective verdicts
texclaim verdict K-3fa9c2e1b0 false paper/ --note "Table 2 says 83%"   # only when the user decides
texclaim verdict main.tex:88 true paper/ --source smith2020             # judge one cited source
texclaim reanchor K-3fa9c2e1b0 confirm paper/   # a verdict whose sentence was rewritten
texclaim links list paper/ [--claim L88] [--status suggested] [--json]   # what rests on what
texclaim links add L120 L88 paper/ --kind derives   # only when the user decides (also confirm, reject, clear)
texclaim links kind L120 L88 restates paper/  # only the kind; a suggested link stays suggested
texclaim links reverse L120 L88 paper/        # the checks say it runs the other way (user decides)
texclaim links detect paper/ [--llm]          # re-detect and check links; --llm also asks the model for links
texclaim links verify paper/ [--model M] [--checks 2] [--models M1,M2,M3] [--no-tiebreak]   # blind link checks now (calls the model; cached)
texclaim cascade explain L90 paper/ [--json]  # why a claim has its effective verdict
texclaim cascade preview L52 false paper/     # what-if: "will affect N claims"; nothing saved
texclaim kind L52 assumption paper/           # only when the user decides it
texclaim check paper/ --recheck cascaded      # re-check statements whose premises changed (calls the model)
texclaim check paper/ --watch                 # re-check after each save; stops at the budget
texclaim serve --open                      # web app
texclaim attribution list paper/ [--json]  # attributions, quotations, transcript speakers
texclaim attribution map "the council" key:lnk-ab12cd --paper paper/   # only when the user decides
texclaim attribution speaker sources/press.txt "Speaker 3" "Ana Ruiz" --paper paper/   # idem
texclaim mcp paper/                        # knowledge graph over MCP (stdio) for agents
```

Exit codes: 0 no failing findings, 1 findings match `--fail-on`, 2 configuration error (and an
ambiguous selector: `verdict L88` lists the matching claims), 3 incomplete (provider errors,
budget, interruption). Read `texclaim_report.json` for structured
results: `findings[]` (flagged), `units[]` (every check: `verdict`, `claim_text`, `quotes`,
`what_is_wrong`, `suggested_fix`, `claim_origin` cited|internal, `role` abstract|conclusion;
schema 2 adds `claim_key`, `effective_verdict`, `human_verdict`, `verdict_source` human|model:
`verdict` is always the model's), `claims[]` (every statement, uncited ones too: `key`,
`own_verdict`, `human`, `effective_verdict`, `premises`, `dependents`, `link_notes` with
`overstates_premise` and `overstates_premises`; units of such a claim carry `link_notes`
`[{"code": "overstates_premise", "premises": [...]}]`), `reanchor[]` (verdicts on
rewritten text), `links[]` (`dependent`, `premise`, `kind` repeats|restates|derives|basis,
`status` active|suggested|rejected, `origin` auto|human, `method`, `checks`). Active links pass
verdicts on (the cascade); an automatic link is active only when its blind checks agree: claims carry `effective_verdict`, `verdict_source` model|human|cascade, `because`,
`root`, `chain_text` ("L90 ← L88 ← L52 (False, set by you)"), `notes`, `kind`, `recheck`.
Findings of kind `cascade` (codes `premise_failed`, `premise_weak`, `premise_conflict`,
`restatement_contradicted`) are claims an inherited verdict flags; `--fail-on cascade` (or a code)
fails on them, the default does not. The MCP server has `claim_dependencies` and `claim_status`
tools. Findings of kind `human` are claims where the user's verdict differs from the checks
(`--fail-on human`).
Figures: a statement that refers to one of the manuscript's figures, and each caption, is checked
against the figure's image; such units have `bib_key` `@fig:<label>` and a `figure` object
(`number`, `caption`, `file`, `line`, `status`, `image` = `.texclaim/figures/<sha>.png`), and the
report lists all `figures[]`. Reason codes: `FIGURE_NOT_RENDERED` (the figure could not be turned
into an image; `analysis` says why), `NO_VISION_MODEL` (no model reads images; set
`TEXCLAIM_VISION_MODEL`), `FIGURE_UNREADABLE` (the value cannot be read off the figure).
`integrity[]` holds the bibliography checks and `bib_corrections[]` the suggested `.bib` values, also
written to `texclaim_corrections.bib`. Show them to the user; never apply them to their `.bib`.

### Fixing the problems (fix plan)

`texclaim fix-plan PAPER` writes `texclaim_fix_problems.json` (each open problem: one per
statement with every failed check, `question` with lettered `options` and `recommended`,
`needs_decision`) and `texclaim_fix_plan.md`, a prompt for an agent that fixes them. If you are
given that plan: **ask the author before every change** (the questions in the plan), never invent
sources, test each rewrite with a blind agent that sees only the new sentence and its source,
re-check with `texclaim check` only after the author approves the `--dry-run` estimate, log
everything in `texclaim_fix_log.md`, and record reviews or verdicts only when the author says so.
Writing the plan calls the fix model once (`TEXCLAIM_FIX_MODEL`, default `cli:claude/opus`, at
`TEXCLAIM_FIX_EFFORT`, default high: `--effort` for Claude Code and Antigravity, `--thinking` for
pi, `model_reasoning_effort` for Codex, `reasoning_effort` for API models);
`--no-model` makes no call. Each plan is also kept in `.texclaim/fixplans/<id>/` (`plan.md`,
`problems.json`; `texclaim clean` keeps them); `--history` lists them with how many of their
problems are resolved in the current report (by finding id), `--show ID` prints one.

## 6. Troubleshooting

| Symptom | Fix |
| --- | --- |
| `No model configured` | `texclaim config set TEXCLAIM_MODEL=...` |
| `cli:<agent>` "not installed" | install the CLI or choose another model |
| Agent CLI says not logged in / no credit | log in to that CLI (`claude`, `codex login`, `pi auth login`, `agy`) or switch model |
| Provider rejects the key | `texclaim config set <NAME>` again, then `texclaim config test` |
| Many works "Not found" | add `OPENALEX_API_KEY`, put PDFs at `papers/<bibkey>.pdf`, or upload them in Sources |
| Markdown/Word/ODT/RTF/EPUB not read | install pandoc |
| PDF "no text layer" | the PDF is a scan; export the document as text or Word instead |
| Wrong summary sections or labels | the profile; `texclaim profile paper/ report` |
| Folder check refused: model not allowed | the folder is confidential; use a local model or add the model to `TEXCLAIM_ALLOWED_PROVIDERS` (ask the user) |
| Folder check refused: `cli:codex`/`cli:agy` | ask the user; `--allow-tool-cli` or choose `cli:claude` / `cli:pi` |
| Many folder documents unreadable | scans and images need OCR first; `.msg` needs `texclaim[msg]`; see `texclaim corpus status DIR --unreadable` |
| Figure checks say `NO_VISION_MODEL` | `texclaim config set TEXCLAIM_VISION_MODEL=cli:claude` (or another model that reads images) |
| `FIGURE_NOT_RENDERED` | install the tool the reason names (`pdflatex`, `rsvg-convert`, `dot`, `mmdc`, …) or fix the LaTeX error it quotes |
| Quotes not checked | put the transcripts (`.vtt`, `.srt`, speaker-labelled text) in a folder attached with `--corpus`; `texclaim attribution list` shows what was found |
| `SPEAKER_NOT_MAPPED` | ask the user who the label is, then `texclaim attribution speaker TRANSCRIPT LABEL NAME` |
| Attribution `tie` or wrong source | ask the user, then `texclaim attribution map "PHRASE" TARGET` |
