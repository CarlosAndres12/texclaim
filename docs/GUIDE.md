# texclaim user guide

texclaim checks whether the works you cite support what your manuscript says. It also checks your
own uncited statements, abstract and conclusions against your results. It reads LaTeX, Markdown
and Word, and has a web app in English and Spanish. *Versión en español: [GUIA.md](GUIA.md).*
For AI agents: [../AGENTS.md](../AGENTS.md).

## 1. Start the web app

```bash
texclaim serve --open          # http://127.0.0.1:8765
```

Everything in this guide can be done from the web app. Nothing requires editing files.

The app answers only on this computer's own names (`localhost`, `127.0.0.1`) and IP addresses.
With `--host 0.0.0.0` it also answers on this computer's network names (such as `mybox.lan`);
add any other name with `--allow-host NAME` (or `TEXCLAIM_ALLOW_HOSTS=a,b`). Requests that change
something must come from the app's own page. There is no login: only open it to a network you
trust.

## 2. Connect a model (Settings page)

Open **Settings** in the top bar. Everything about the model is set there; you never need to edit
a file. There are four options:

1. **An agent CLI you are logged in to: no API key.** If Claude Code, Codex (ChatGPT
   subscription), pi or Antigravity is installed on this computer, it appears under *Agent CLIs*.
   Optionally type a model in its box (for example `haiku` for Claude Code, a provider/model for
   pi; empty = the CLI's default), press **Test**, then **Use as default**. Model strings:
   `cli:claude`, `cli:codex`, `cli:pi`, `cli:agy`, plus `/model`, e.g. `cli:claude/haiku`. These
   bill your subscription, so costs show as $0. Claude Code and pi run with all tools disabled,
   which makes them the safest choice.
2. **A local model: no API key, nothing leaves your network.** Under *Local models*, for a
   llama.cpp `llama-server` or Ollama: set the server URL if it is not the default (and, for
   llama.cpp, its `--api-key` and how many requests to send at once), press **Find models**, then
   **Test** and **Use as default** next to a model (`llamacpp/<name>` or `local/<name>`, `ollama/<name>`).
3. **An API key.** Under *Model provider API keys* (Anthropic, OpenAI, Gemini, Mistral, DeepSeek,
   Groq, OpenRouter, Azure) paste the key and press **Save**. Each key has a model box below it:
   pick or type that provider's model (for example `claude-haiku-5-5`), press **Test**, then
   **Use as default**. For Azure, also fill the endpoint (and optionally the API version) and use
   your deployment name as the model. Any [LiteLLM](https://docs.litellm.ai/docs/providers) model
   string also works in *Default model* → *Custom*.
4. **Demo.** `demo` gives fake verdicts so you can explore the interface for free.

Keys are stored on this computer in a `.env` file that only you can read. The browser never
receives them; the page only shows *Set* or *Not set*.

**Sources (optional).** An OpenAlex key and an Asta (Semantic Scholar) key let texclaim find more
full texts with higher limits. A contact email identifies you politely to OpenAlex and arXiv.

**Defaults.** Explanation language, claim length and the cost limit per run. Each project can
override them.

## 3. Create a project

**New project** → drag a folder, a `.zip` or files (`.tex` + `.bib`, `.md`, `.docx`, `.odt`,
`.rtf`, `.epub`, `.html`, `.txt`, and PDFs of cited works if you have them). A PDF uploaded on its
own is the document to check (it needs a text layer). The *Web page* tab fetches an article from
its address once and keeps a copy; local and private addresses are refused. Or open a local folder in place; reports are then written next to
your manuscript.

## 4. Project settings

| Setting | Meaning |
| --- | --- |
| Model | Overrides the default model for this project |
| Document profile | What kind of document this is: academic paper, report, policy or compliance, contract memo, news article, statistics brief. *Automatic* decides once on the first check and keeps it. It sets the summary and conclusion sections, the statements checked and the verdict names |
| Statements to check | Outside academic papers: facts, numbers, dates, quotes, names, definitions, obligations, procedures, opinions (all but opinions by default) |
| Claim length | `auto` (the model decides what each citation covers), 1 sentence, 2 sentences, or the whole paragraph |
| Check uncited claims and conclusions | Uncited statements, the abstract and the conclusions are compared with your own results; pick sections or leave all unticked for the whole document |
| Explanation language | Language of explanations and reports (auto follows the manuscript) |
| Maximum cost | The run stops before exceeding it |
| Don't look up sources or bibliography online | Uses only the PDFs you provided and the cache, and skips the bibliography lookups. Your text is still sent to the model you chose; to keep everything on this computer, use a local model |
| Re-checks after your verdicts | When your verdict or link changes what a statement rests on: *Re-check at once* (the default; uses the model, within the budget), *Ask* (a button offers the re-check, with its cost), or *Never* |
| Check statements about figures | Sentences that refer to a figure, and captions, are checked against the figure's image (on by default) |
| Model that reads figures | Empty: the main model when it reads images (`cli:claude`, `cli:codex`, `cli:pi`, most API models); `none`: off |
| Reference document | On the Overview: pick a file of the project (a contract, a policy, a report) and **Check everything against this document**. Every statement is checked against it, and clause numbers, amounts, dates and defined terms are also compared without a model. *Stop using it* returns to normal checks |
| Re-check when files change | Local folders only: checks again 5 seconds after you (or an agent) save a file; only changed statements and those resting on them go to the model; stops at the maximum cost |
| **Advanced** | Evidence (full text or passages), token limits, parallel checks, which sources to try and in what order, OpenAlex/arXiv limits, PDF folders, extra citation macros, how uncited statements are screened, how dependency links are found |

Changes save automatically.

## 5. Run and review

**Figures.** A sentence such as "Accuracy grows with depth (Figure 2)" and each figure caption are
checked against the figure itself: texclaim renders the figure (TikZ and pgfplots with your
preamble and no shell escape, PDF, EPS, SVG, PNG/JPG, Graphviz; Mermaid only when `mmdc` is
installed) and sends the image to the model that reads figures. The finding shows the thumbnail;
the *Figures* filter lists only these checks. *Can't tell* with "Figure could not be rendered"
gives the reason (a missing tool or a LaTeX error); "No model that reads images" means you should
set *Model that reads figures* in Settings. Each image costs about 1-2k input tokens.

Press **Check now**. The *Run* tab shows each step and each verdict as it arrives. Then:

- **Overview**: verdicts for citations and internal claims, source coverage, cost, downloads
  (HTML, Word, Markdown, JSON reports; all source files as `.zip`).
- **Findings**: filter and search. Each finding shows what is wrong, what the source says, a
  suggested fix, and the cited PDF opened at the quoted page with the quote highlighted.
  **Your review** marks a finding open, accepted, dismissed or fixed, with a note; it is kept
  across checks while the sentence is unchanged. Dismissed findings leave the report (*Show
  dismissed* brings them back). A red dot marks findings that are new since the last check.
  **Your verdict** (above the review) records what *you* know: True, Partly true, False, Not
  supported, Can't tell or N/A. On a check against a cited work you choose whether you judge
  *this source* (does it support the sentence?) or *the statement* itself. Your verdict counts
  instead of the model's, the model never re-checks it (not even with *Re-check everything*),
  and the report files are rewritten at once without calling the model. *Undo* appears after
  each change. A verdict on the statement does not hide a citation problem: a true sentence can
  still cite a source that does not say it.
- **Claims**: every statement of the document, including uncited ones and table rows, with the
  verdict from the checks and yours. Set or change your verdict here; *Your verdicts* lists them
  all. When you rewrite a sentence that has your verdict, the verdict follows it only after you
  confirm: *Verdicts on rewritten text* shows the old and new wording. A verdict moves by itself
  to the new wording only for punctuation, capitals or typos; if a number, a negation, a
  quantifier (always, usually), a modal (may, must) or a comparison changed, texclaim suggests
  deleting it, because you probably fixed the sentence.
  Below each claim, **Relies on / Used by** lists the dependency links described below.
- **Dependencies**: a map of which claims rest on which, coloured by verdict (see *The
  Dependencies tab* below).
- **Document**: your manuscript coloured by verdict.
- **Sources**: each cited work's status. View or download its PDF, or upload one that is missing.
  **Bibliography checks** at the top compares every `.bib` entry with OpenAlex, without a model:
  a DOI that points to another work, title, authors (each one, and how many), year, journal,
  volume, issue and pages, retractions and DOIs you could add, the same work under two keys,
  preprints that have since been published, and title capitals that BibTeX would lower-case.
  When OpenAlex does not know an entry, Crossref is asked instead. Click a key to find the work in
  the table. **Suggested corrections** shows, for each entry that disagrees, your value and the
  suggested one; *Download corrections.bib* saves them all. Your `.bib` file is never changed.
- **Graph**: a knowledge graph of sections, claims, cited works and the entities they mention.
  The *Dependencies* switch draws the links between claims (solid when active, faint when
  suggested).

### Dependency links

A conclusion usually rests on a result, and an abstract sentence often repeats a sentence from the
body. texclaim records these links in three kinds: **repeats** (the same statement), **restates**
(the same fact in other words or numbers) and **derives from** (follows from it; premises with the
same *group* are alternatives, any one is enough). Links are proposed at every check:

- sentences repeated word for word;
- the quotes the internal checks used from your own text;
- words such as "therefore", "por lo tanto", "Table 2", a `\ref`, or the same number with its
  unit;
- the model (*Dependency links* in **Advanced**: one call per eight statements, cached per
  statement, so an edit re-asks only the statements it touches). By default (*Automatic*) the
  model is asked only when link checks are on and the project's model is a measured remote or
  subscription model; *Free* never asks it. These requests count within the run's maximum cost.

**Link checks.** A proposed link only passes verdicts on after the model has checked it *blind*,
twice: each check sees just the two sentences (with their section titles and the sentence before
and after each), not how the link was found, and the second check sees them in the other order and
is asked in other words. When both checks say the same sentence rests on the other, the panel says
*Confirmed by 2 separate model checks* (click it for each check's reason) and the link **passes
verdicts on**. Its kind is the weaker of the two answers, so a sentence is treated as an exact copy
only if both checks say so. This happens only with a model on the **measured list** (the models
whose accuracy was measured; **Advanced** names them, and `cli:codex/gpt-6-luna` is one). With any
other model the link stays suggested and says *The checks agree; confirm to apply*.

When the two checks disagree, one finding the link and the other finding none, a third check (asked
in yet other words) decides by default: the link is verified when 2 of the 3 say it holds and none
says it runs the other way, and the panel says *2 of 3 model checks agree*. A check can also answer
that a statement rests on the other but claims more than it shows; the link then says *Claims more
than this statement shows*. That is only a note: it never changes a verdict and is not a finding.

The other answers leave the link a suggestion: *The model's checks disagree; your call*; *The
checks think it runs the other way* (with **Reverse**, which turns the link round); *Not checked
(no model, or the budget ran out)*; and *Not confirmed by the model's checks* when both checks find
no link. The checks miss real links too (a sentence reporting several table rows, or a conclusion
that claims more than its results), so links they did not confirm stay in the list with the other
suggestions, dashed, and you can confirm them.

**Check links** at the top of the Claims page runs the checks now, in the background: it first
shows what it will do ("Check 8 links with the model: 2 requests, about 1 min, billed to your
Codex subscription"), then the progress, with **Stop** (links not checked stay suggestions). Answers
are cached, so a second click asks the model nothing. It waits while a check or re-check is
running. With the demo or without a model nothing is checked and automatic links stay suggested.
`--dry-run` counts the checks a run would need, and they are paid from the run's maximum cost.
*Link checks*, *How links are checked* (one check, two that must agree, two with a third deciding
when they disagree, or three that must all agree) and *Model of each check* (check 1, check 2, and
the tie-break or third check; empty uses the project's model, so a stronger model can be chosen for
any of them) are in **Advanced**. A model not on the measured list only suggests the links its
checks agree on. When the check prompt changes in a new version, `--dry-run` says how many links
will be checked again. With link checks off, the detectors
decide as before (repeated sentences, and quotes from measured models, are active). The evaluation
behind the default is in `evals/deps/RESULTS.md`.

Suggested links (dashed) do nothing until you confirm them. Each link is described from the
statement you are looking at: under **Relies on**, *Based on it*, *Says the same in other words*,
*Repeats it word for word*; under **Used by**, *Based on this*, *Says this in other words*,
*Repeats this word for word*. In the panel you can confirm, reject, change the kind (on a
suggested link this changes only the kind; confirming is a separate click), or add a link by
picking the claim it relies on. A link you reject is never suggested again, whatever the checks
say; *N links you rejected* lists them. Your links are kept in `.texclaim/verdicts.json` and follow
a rewritten sentence the same way verdicts do.

### When a premise is wrong

Active links pass verdicts on (suggested links never do). If you mark a statement **False**, a
conclusion that derives from it can be at most *Not supported*, and a sentence that repeats it word
for word is *False* too. A paraphrase of a false sentence is capped at *Not supported* (rewording
may have fixed it). A *Partly true* premise caps what rests on it at *Partly true*. Verdicts never
go up this way, and only you or a new check raise them.

- Before you save, hovering a verdict shows **"Will affect 3 claims"**.
- Statements linked to it only by a suggestion are not affected. When you mark a statement False,
  Partly true or Not supported, the preview and the result say so: *2 more may rest on this; they
  are not affected until you confirm the link*. **Review** lists them, each with **Confirm**
  (no model call); a confirmed link passes the verdict on at once.
- An inherited verdict has a hatched mark and a **Why?** line such as
  `L90 ← L88 ← L52 (False, set by you)`. The *Inherited* filter lists them. Undo restores
  everything at once, with no model call.
- A statement with its own independent support (a cited source that fully supports exactly that
  sentence) keeps its verdict, with the note *your verdict differs from what its premises allow*.
- **Re-check N affected claims** (with its cost) asks the model again, telling it which premises are
  false or weak. That answer is kept with those premise values: if you later undo your verdict, the
  original result comes back without a new call.
- The *Kind* of a statement can be set in the Claims detail. Assumptions, opinions and forecasts are
  not checked as facts. The statements resting on them get a note (*rests on an assumption*)
  instead of a cap. The other kinds (result, definition, obligation, procedure) change the rules
  the model is given.
- When you edit a sentence, the statements resting on it are checked again with the new text.
- If the manuscript changed since the report, a banner says how many statements changed.

Later runs check only what changed. **Re-check everything** asks before replacing results.

### The Dependencies tab

**Dependencies** draws the links between claims as a map: what a claim rests on is above it, and
what rests on it is below. Each box is a claim (its line, such as `L88`, and the start of its
text) coloured by its verdict; the mark is hatched when the verdict is inherited from a premise,
and a pencil means you set it. Lines that pass verdicts on are solid; suggested links, and links
the model's checks did not confirm, are dashed and change nothing until you confirm them. A single
line means *Based on it*, a double line *Says the same in other words*, a triple line *Repeats it
word for word*. Claims that rest on each other in a circle get a red circular arrow, and the link
that closes the circle is drawn round the side.

- Click a claim to light up its whole chain: everything it rests on, step by step, and everything
  that rests on it. The rest fades. The pane on the right shows the claim, its verdict and where it
  comes from, the **Why?** line, your verdict (with Undo) and the **Relies on / Used by** panel,
  where you confirm, reject or reverse links. The map is redrawn at once, with no model call.
- *Claims with links* (the default) or *All claims*; *Only flagged chains* keeps the claims that
  are false, partly true, not supported or inherited, with their chains; *Links you rejected*
  shows those too (dotted). The search box marks matching claims; Enter jumps to the next one.
- Drag to move and scroll to zoom; the corner buttons zoom and fit the map to the view. With a
  claim focused, ↑ goes to what it rests on, ↓ to what rests on it, ← → along the row, Escape
  clears the selection.
- With no links yet, the tab says so: run a check, or add a link in a claim's Relies on / Used by
  panel. **Check links** is at the top of the tab, as on the Claims page.

### Links, footnotes and document checks

Outside academic papers, a document without a bibliography still has sources: its links and
its source footnotes ("Source: ...", a URL, a DOI, a short note with a year or a file name)
become citations. Links to files of the project are read as sources, with the anchor
(`audit.pdf#page=4`, `contract.md#clause-7-2`) as the place to look. Linked web pages are fetched
only for news articles unless you turn fetching on (`--fetch-links`, or `web_fetch` in the
project settings API); they are fetched with the same safety checks as a web page manuscript
and, for news, archived. "According to X" is noted on the statement.

The Overview lists **document checks**, found without a model: a clause or article that does not
exist in the reference document, a capitalised term the source never defines, an amount or a date
that appears nowhere in the source (and cannot be computed from its amounts, terms and dates), a
change that does not match its two values ("fell 0.8 points, from 12.4% to 11.8%"), a date that
does not follow from a stated term, and broken links. They are also in the reports and do not
change verdicts.

**Manuscript in Word with comments** (Overview → Downloads, or
`texclaim export PAPER --format docx-comments`) writes a Word copy of the manuscript with a
comment at each open finding and document check. Your file is not changed.

### A folder of documents

When the evidence is a folder of files (an audit, policies, emails, meeting recordings'
transcripts, spreadsheets, slides), attach it in **Settings → Folders of documents**: type the
folder's path (a folder on this computer, or a subfolder of the project) and **Attach**. Choose
its privacy:

- **Public**: any model may read passages from it. Before a hosted model does, texclaim warns you.
- **Confidential**: only the *allowed providers* may read it (by default local models and the
  demo; agent CLIs count as hosted), for every request texclaim makes, and linked web pages are
  not fetched.

Codex and Antigravity cannot turn their tools off, so they never read folder passages unless you
switch on *Let Codex or Antigravity read folder passages*.

**Sources → Folder of documents** shows each folder, where its index is (texclaim keeps the
documents' extracted text there; *texclaim corpus forget* deletes it), how many documents were
read, and a warning when some could not be read (scanned PDFs and images need OCR first). *Index
the folders* reads them now with a progress count; a check also does it, and later only new or
changed files are read.

Each statement without a citation is checked against the best passages of up to six documents.
Cited sources that are in the folder (by DOI, file name or title) are read from it; when several
documents match equally well, choose the right one in the panel. Superseded documents are left
out: `audit-2023-final.pdf` replaces `audit-2023-draft.pdf`, version 2 replaces version 1, and
an amendment prevails over the agreement it amends. If texclaim guessed wrong, edit a document's
date, or use **Prefer** or **Exclude**; the next check uses your choice, and checks that quoted a
document you excluded or that changed are marked *evidence changed*.

The eye button shows **what a document supports or contradicts**. Quotes say which file, page,
slide, spreadsheet cell or timestamp they come from. A statement the folders do not settle is
*Not found* with reason "not in the folder"; it is not counted as a failure unless you ask for it
(`--fail-on not_in_corpus`). **Overview → Downloads → Evidence matrix** gives one row per quote:
claim, verdict, document, location, quote, reviewer and date, for Excel or as CSV.

From the command line: `texclaim check memo/ --corpus evidence/`, `texclaim corpus index|status|
search|forget DIR`, `texclaim doc list|show|set`, `texclaim export memo/ --format matrix`.

### Tables

Outside academic papers, spreadsheets and statistical tables (CSV, TSV, XLSX, ODS and PC-Axis
`.px` files, as published by INE and other statistical offices) are read as tables wherever they
appear: in a folder of documents, as a linked source, as the reference document, and the tables
of your own document when a sentence refers to one ("as Table 1 shows").

For each statement with a number, the model copies its figures into a short form (what is
measured, where, when, the value and its unit, and whether it is a change, a difference, a
percentage-point change or a ratio). texclaim then finds the cell itself: it reads `11,2` and
`11.2` alike, thousands separators, `%` and `€`, "thousands" and "millions" in titles, and
matches labels without caring about accents, capitals, codes ("01 Andalucía") or common
abbreviations, in English and Spanish. It allows the rounding the statement uses (15.8 matches
15.75) and computes changes, differences, percentage points and ratios.

When exactly one cell fits, the verdict is decided there and then, without asking the model:
*True* or *False*, with the file, sheet and cell (for example `Sheet1!C12`) and the computation.
A typical catch is a change in percentage points written as a percent. When several rows fit,
the model decides with those rows in front of it; when none does, the table is checked as text
like any other document. The finding shows a **Table lookup** box with each figure, its cells
and whether they match. To turn this off, set `[tables] enabled = false` in the project's
`.texclaim/config.toml`.

### Quotations and attributions

News articles, reports and minutes quote people and name their sources ("according to the
council's annual report", "Reyes said"). texclaim finds both and checks them against what the
project holds: the documents the text links to, a folder of documents, and **transcripts** of
interviews, press conferences or meetings in that folder (`.vtt`, `.srt`, or text with speaker
labels such as `[00:02:09] BECKER: ...`).

**Quotations.** A quotation is the words between quotation marks (“ ”, « », ‘ ’, " ") with the
person who said them, found next to it ("Reyes said", "dijo Ferrer", "according to Ana Ruiz") or,
for "he said" and "the councillor said", the person named last. Partial quotes, words in square
brackets (`[The scheme]`) and ellipses (`…`) are allowed. Each quotation is compared word for word
with that person's turns in the transcripts:

| What the transcripts show | Result |
| --- | --- |
| The words, said by that person | *True*, without asking the model |
| The words, said by someone else | *False* (said by someone else), without asking the model |
| The words, under a label with no name ("Speaker 3") | *Can't tell* until you name the label |
| Almost the words (a word changed, added or missing) | the model decides with a word diff: *False* (misquoted) when the meaning changes |
| The words, but their sentence says something else ("Critics call it a vanity project, but…") | the model decides with the full sentence: *False* (out of context) when it does |
| The quote is in another language than the transcript | the model checks it as a translation |
| The person speaks in the transcripts but never says this | *Not found* (not in the transcripts) |

The finding shows the transcript, the time stamp (for example `00:02:09`) and the lines around it.

**Attributions.** "According to X" is matched to a source: a linked page or document (by its
title, date and the words of the phrase), a document in the folder (by organisation, date, title
or indicator), or a speaker in the transcripts. The statement is then checked against that
source; when the source does not say it, the result is *Not found* (misattributed). When no
source fits, the statement is checked as before and the attribution is listed as not found;
when two fit equally well, it is a tie.

**Sources → Attributions and quotations** lists every attribution with the source it was matched
to, every quotation with where it was said, and the transcripts' speakers. Choose the source for
a tie (or a wrong match, or *No source*), and type the name behind a label like "Speaker 3".
Your choices are kept in `.texclaim/verdicts.json` and used from the next check for every
statement with the same attribution. Make these choices yourself; texclaim never makes them.

### Several documents in one project

Some projects are not one document but several: the pages of a website, a set of policies, a
report series, or chapters kept in separate files. Open the folder (or upload the files) and
texclaim notices that it holds several documents: the project then checks **every document as a
manuscript**, and the other documents are its folder of evidence. You can also switch this on or
off in **Settings → Documents** (*Check every document*).

- Each statement is checked against its own document, as usual, and against the **best passages
  of the other documents** (never their full text, so the cost grows with the passages, not with
  the number of documents). A statement that no other document talks about costs no extra model
  call, and "not in the other documents" is never a finding.
- **Contradictions across documents** are found without a model: two statements in different
  documents about the same thing that give different values ("We serve 1.2 million customers" on
  one page, "1.5 million customers" on another). Statements that name different years are left
  alone. They are listed at the top of **Findings**, with both places; they never change a
  verdict.
- **Links can cross documents**: a statement that restates or rests on a statement of another
  page ("Because operating costs fell 40%, as our annual report shows, …") is linked to it, and
  when that statement is wrong the verdict passes on along the link like any other (once the
  link is active: confirmed by you, or verified by the blind link checks). **Dependencies →
  Across documents only** shows these links.
- **Overview → Documents** lists every document with its statements, findings and
  contradictions; click one to see only its findings. **Findings** and **Claims** have a
  document filter.
- The report has a **Documents** table, a **Contradictions across documents** section, and
  groups each list of findings by document.

Claim keys stay the same for statements that only one document holds. A sentence copied word for
word into a later document gets that document's tag in its key (`K-3fa9c2e1b0@a1b2c3`).
Figures and the manuscript's own tables are not checked in a project with several documents yet.

From the command line: `texclaim check site/ --all` (remembered for the project) or `--document
FILE` (repeat, or a pattern such as `"pages/*.md"`); `texclaim documents site/` shows the
documents and `texclaim documents site/ --clear` goes back to one manuscript. `--dry-run` shows
the checks per document and the cost estimate. `examples/multi_en` has four pages of a water
company's site with a contradiction, a page restating another's figure wrongly, and a tariff
that rests on a wrong summary.

### A plan to fix the problems

The **Fix plan** tab (also *Make a plan to fix them* on the Overview, or `texclaim fix-plan PAPER`) writes two files into the project folder:
`texclaim_fix_problems.json`, every open problem (all the checks of one sentence together, with
what is wrong, what the source says, the suggested rewrite, the source file and a drafted
question for you), and `texclaim_fix_plan.md`, a prompt for an AI agent (Claude Code, Codex,
pi…) to fix them all. The agent is told to ask you before every change, with one decision per
question, the sentence quoted, lettered options showing the exact new wording and a
recommendation; never to invent sources; to test each rewrite with a *blind* agent that sees
only the new sentence and its source; to re-check with `texclaim check` (after a `--dry-run`
estimate you approve); and to keep a log in `texclaim_fix_log.md`. Dismissed and fixed findings
are left out.

A strong model writes the work order and the questions (one call; default `cli:claude/opus`).
Change it in the panel, in the project setting *Model that writes fix plans*, with
`TEXCLAIM_FIX_MODEL`, or `texclaim fix-plan PAPER --model M` (the box lists every model of
your agent tools, e.g. `cli:codex/gpt-6.2-astra`; next to it the thinking effort, low to max,
default high: `--effort`, `TEXCLAIM_FIX_EFFORT`); `--no-model` (*Without a model*)
uses the questions texclaim drafts from the report. The tab lists the problems with their
questions, shows the prompt (*Copy prompt*) and the commands to run, each with a copy button: go
to the folder, make the plan, start your agent with it (`claude "$(cat texclaim_fix_plan.md)"`,
`codex ...`, `pi ...`), re-check, read the results, and undo a review or a verdict. Run `texclaim fix-plan` again
after a check to list what is still open.

Every plan is also kept in `.texclaim/fixplans/`. The **Plan history** card lists them with the
date, the model and a bar of how many of that plan's problems are resolved now (by a later check
or by your reviews). Click one to see its problems, each marked *Resolved* or still open, its
prompt, and to download or delete it. On the command line: `texclaim fix-plan PAPER --history`
and `texclaim fix-plan PAPER --show ID`.

## 6. Verdicts

| Verdict | Meaning |
| --- | --- |
| Supported | The source states or directly implies the claim |
| Partially supported | The core holds, but the claim overstates, rounds or widens it |
| Contradicted | The source (or your own results) say something different |
| Not found | The whole source was read and does not address the claim |
| Uncheckable | The available text cannot settle it (no PDF, abstract only, a primary measurement) |

With the **compliance** profile the same verdicts read Compliant, Partial, Non-compliant, Gap (no
evidence), Can't tell and N/A; with **contract**: Accurate, Overstated, Misstated, Not in contract.
Opinions and forecasts that are checked come back as Uncheckable.

Outside academic papers, a fact the body of a document states once (a clause of a policy, a
figure in a report's body, a line of a web page) is the document's own evidence: when nothing
else in the document repeats or contradicts it, its own check comes back Uncheckable, not Not
found, and is not a finding. The summary, key findings and conclusions are still checked against
the body, and a body sentence that disagrees with another part is still Contradicted.

Your verdicts are kept in `.texclaim/verdicts.json`, which `texclaim clean` keeps and which you
can commit with the paper (the history goes to `verdicts.log.jsonl`, which is not committed). Set
`TEXCLAIM_REVIEWER` (in Settings or with `texclaim config set`) to sign them. Your review
(*Accepted*, *Dismissed*…) is separate: dismissing a finding does not change any verdict. To find
what you reviewed, turn on **Reviewed by you** in Findings (set one back to *Open* to undo it);
the Claims tab's **Your verdicts** filter lists your verdicts (*Clear* removes one).

## 7. Command line equivalents

```bash
texclaim config show | set NAME=VALUE | set SECRET_NAME | unset NAME | test [--model M] [--openalex] [--asta]
texclaim check PAPER [--model M] [--claim-scope auto|sentence|two|paragraph] [--internal-section S] [--dry-run]
texclaim export PAPER --format html|docx|pdf|docx-comments
texclaim fix-plan PAPER [--model M] [--effort high] [--no-model]  # agent prompt + problems file
texclaim fix-plan PAPER --history | --show ID   # earlier plans and how much of each is resolved
texclaim check PAPER --against contract.pdf [--fetch-links|--no-fetch-links]
texclaim check PAPER --profile compliance [--claim-types number,obligation] [--main policy.pdf|https://...]
texclaim profile PAPER [academic|report|compliance|contract|news|statistics]
texclaim check SITE --all | --document FILE ...               # several documents, each a manuscript
texclaim documents SITE [all|FILE ...] [--clear] [--json]       # show or set the documents
texclaim claims PAPER [--mine] [--flagged] [--json]           # keys K-..., verdicts, rewritten text
texclaim verdict K-3fa9c2e1b0|L88|main.tex:88 true|partly|false|not-supported|cant-tell|not-applicable|clear PAPER \
    [--source BIBKEY] [--note "why"] [--evidence report.pdf#4]
texclaim reanchor K-old confirm|attach|delete PAPER [--to K-new]
texclaim links list PAPER [--claim L88] [--status active|suggested|rejected] [--json]
texclaim links add|confirm|reject|clear DEPENDENT PREMISE PAPER [--kind derives|restates|repeats] [--group A]
texclaim links kind DEPENDENT PREMISE restates PAPER         # only the kind; a suggested link stays suggested
texclaim links reverse DEPENDENT PREMISE PAPER               # turn a link round (rejects it, adds the other way)
texclaim links detect PAPER [--llm]
texclaim links verify PAPER [--model MODEL] [--checks 2] [--models M1,M2,M3] [--no-tiebreak]
texclaim cascade explain L90 PAPER [--json]                  # why a claim has its verdict
texclaim cascade preview L52 false PAPER                     # what would change (nothing saved)
texclaim kind L52 assumption PAPER                           # fact, result, assumption, definition, opinion, forecast, obligation, procedure, clear
texclaim check PAPER --recheck cascaded                      # re-check statements whose premises changed
texclaim check PAPER --watch                                 # re-check 5 s after each save (Ctrl+C to stop)
texclaim attribution list PAPER [--json]                    # attributions, quotations, speakers
texclaim attribution map "the council" key:lnk-ab12cd --paper PAPER   # or doc:sources/x.pdf, speaker:NAME, none; omit to forget
texclaim attribution speaker sources/press.txt "Speaker 3" "Ana Ruiz" --paper PAPER
texclaim sources export PAPER
texclaim doctor
```

## 8. Privacy

Manuscript sentences and source passages are sent to the model you choose: an agent CLI, a
provider API, or a local model (Ollama, llama.cpp). For confidential work, use a local model.
*Don't look up sources or bibliography online* (`--offline`) only stops the source and
bibliography lookups; it does not keep your text on this computer.

A folder of documents marked **Confidential** is read only by the models in *Allowed providers*
(local models by default), and texclaim then fetches no linked web page. The folder's index in
texclaim's cache holds the documents' extracted text; delete it with
`texclaim corpus forget DIR`.
