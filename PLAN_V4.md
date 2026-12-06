# texclaim v4 plan: human verdicts, claim dependencies with cascades, folders of documents, non-academic documents

Status: draft v2 with the author's first answers (2026-12-06):

- **Order**: verdicts and cascade first (phases 23 → 24 → 25), then non-academic documents and
  folders (26a → 26b → 27 → 27b → 28), then evaluation (29) and multi-document projects (30).
- **"Claim type"** means both the verdict and the kind of statement, and a change to a claim's
  text must also be re-checked and cascade (rule R22).
- **Users**: all of them (reports and policies, contracts, news and quotes, statistics and wikis),
  and general documents in general. Phases 27b (tables) and 30 (multi-document wikis) are in scope.
- **False premise**: the plan's rule (repeats → False; derives or restates → Not supported, with a
  re-check offered).
- The remaining questions (section 13, 5–13) take the proposed defaults unless the author says
  otherwise.

Made from three independent plans (a complete design, a user-scenario design and a minimal design)
written without seeing each other, then revised after three independent reviews (engineering
feasibility against the code, an adversarial review of the cascade rules, and five non-academic
users walked through the plan). Section 14 lists what the reviews changed. Phase numbers continue
PLAN_V3.md. Every phase ends with `make test lint` and `make e2e`, a DECISIONS.md row per choice,
and GUIDE/GUIA/AGENTS updates.

## 0. The request

1. Check claims against a folder ("database") of documents.
2. Claims that rest on statements made elsewhere in the same document, earlier or later.
3. A person can set any verdict on a claim.
4. When a claim's verdict changes, the change cascades to the claims that depend on it, with
   written rules.
5. All of it must work for non-academic documents (reports, policies, contracts, news articles,
   statistics briefs, wikis; Word, PDF, HTML, Markdown, text; citations as links, footnotes,
   "according to X", clause references, or none).

## 1. Users the design is checked against

| User | Document | Checked against | What they need most |
| --- | --- | --- | --- |
| Researcher | LaTeX paper | cited papers, its own results | mark a result false and see what falls with it, undo for free |
| Compliance analyst | Word security policy | ~200 PDFs, spreadsheets, emails; local or approved model only | obligations checked against evidence, evidence attached to her verdicts, an evidence matrix for the auditor, coverage of unreadable files |
| Journalist | HTML article | transcripts, public reports, linked pages | quotes and speakers checked, headline vs body, links as they were at publication |
| Contract manager | summary memo (Word) | one contract PDF and amendments | "check everything against this contract", clause references, defined terms, amounts and dates |
| Government analyst | Spanish policy brief (PDF) | statistics tables (CSV/XLSX/PC-Axis), laws | figures looked up in tables and arithmetic done in code, Spanish text handled correctly |
| Wiki maintainer | many Markdown pages | each other, linked docs, config files | pages checked against each other (multi-document; a later phase, see Q3) |

## 2. Concepts

| Term | Meaning |
| --- | --- |
| Claim | One extracted statement. Key `K-` + hash of the text **without citation markers and without the cited/uncited prefix**, plus `#n` for the n-th identical text in reading order. Stable while its words are unchanged, also when a citation is added. |
| Claim inventory | All sentences of the document, including uncited ones, table rows and caption sentences, extracted whether or not internal checks are on. Only the inventory is extracted unconditionally; `@self` units are still created only when internal checks are on, and still go through screening and `max_claims`. Sentences under 6 words and questions are not claims. |
| Unit | Claim × source key (`@self`, `@corpus`, a cited key, a link, a footnote, an attribution, or the reference document). Unchanged. |
| Model verdict | The result in `verification_results`; never rewritten. Reports keep `verdict` = the model's verdict (v1 meaning). |
| Human verdict | Set by a person at claim scope ("this statement holds") or source scope ("this source does/does not support it"). |
| Own verdict O(c) | From the claim's unit verdicts (rule R4). |
| Effective verdict E(c) | After human verdicts and the cascade (section 5). New report field `effective_verdict`. |
| Link | `dependent ← premise`, kind `derives`, `restates` or `repeats`, within one document. |
| Claim type | What kind of statement it is: fact, number, date, quote, entity, definition, obligation, procedure, opinion. Decides which prompt rules apply and how verdicts are labelled (6.3). |

Human verdict labels map to the stored verdicts; the label set depends on the profile:

| Stored | General | Compliance | Contract |
| --- | --- | --- | --- |
| SUPPORTED | True | Compliant | Accurate |
| PARTIALLY_SUPPORTED | Partly true | Partial | Overstated |
| CONTRADICTED | False | Non-compliant | Misstated |
| NOT_FOUND | Not supported | Gap (no evidence) | Not in contract |
| UNCHECKABLE | Can't tell | — | — |
| UNCHECKABLE + reason `NOT_APPLICABLE` | Not applicable | N/A | N/A |
| (none) | Clear | Clear | Clear |

## 3. Human verdicts (request 3)

### 3.1 Scopes and effect

- **Claim scope** replaces the verdict of the claim's `@self`, `@corpus` and reference-document
  units only (the units that judge truth). Cited-work, link, footnote and attribution units keep
  their verdicts and findings: a true statement can still cite a source that does not say it.
- **Source scope** corrects the model on one unit; it is that unit's verdict.
- **Unit findings stay per unit**, from the unit's verdict (source-scope human, else model), as
  today. A wrong citation is never hidden by a claim-level verdict. Claim-level findings are added:
  `human` (a ranked human verdict that differs from O) and `cascade` (section 5).
- A human-set unit is not sent to the model (`human.skip_model`), except a carried, unconfirmed
  verdict (3.3). `--force` never overrides a human verdict.
- **Evidence on a verdict** (optional): a corpus document, page and quote (picked from a search),
  or an external note with a type (call, email, document, site visit) and date. Shown in reports
  and the evidence matrix.
- **Reviewer name**: `by` from `TEXCLAIM_REVIEWER` (settable with `config set`); asked once on the
  first verdict in non-academic profiles, off by default in academic ones.
- **Stale verdicts**: a verdict whose evidence document changed (sha) is flagged
  `evidence_changed` and listed for review.

### 3.2 Storage

`.texclaim/verdicts.json`: survives `texclaim clean`; can be committed (the `.texclaim/.gitignore`
is migrated to allow it); atomic write under `filelock`. Human links, attribution maps and
document metadata (6.5) live here too. History goes to an append-only `verdicts.log.jsonl`
(time, reviewer, target, from, to, note), capped by size and kept out of the committed file.
`review.json` (triage) is unchanged and is **not** an input to the cascade: dismissing a finding
does not change any verdict. The Dismiss dialog offers "the model was wrong → set a verdict"
instead.

### 3.3 Rewritten text (re-anchoring)

Computed in memory at report time; written only when the user confirms. For verdicts, link
endpoints and rejected links whose key is gone:

- **RA1 Carry only cosmetic edits.** Compare word by word after removing markup and citation
  markers: every changed token must be punctuation, case, markup, an article, or a typo (edit
  distance ≤ 2 not touching a protected word). Protected tokens must be identical and in the same
  order: numbers with units (locale-normalised: `11,2` = `11.2`), negations (not, no, never,
  without, n't, sin, nunca, ni), quantifiers and hedges (always, usually, all, some, siempre, todos),
  modals (may, must, shall, puede, debe), comparatives and direction words (more, less, increased,
  decreased, aumentó, disminuyó), named entities.
- **RA2** Score against the text recorded when the verdict was set (no drift across edits); search
  all files with a bonus for the same file; neighbours only break ties; carry only to a unique best
  candidate with a margin ≥ 5; ties resolved by reading order.
- **RA3** A carried, unconfirmed verdict applies to E, but the model still checks the edited text;
  both are shown with a diff and Confirm.
- **RA4** A source-scope verdict carries only if that key is still cited.
- **RA5** Anything else is **suggested** (not applied) when similar, with "Delete: you probably
  fixed this" as the default action when numbers or protected words changed; otherwise
  **orphaned** (listed, attach or delete). Splits and merges are suggested, never carried.

## 4. Dependencies (request 2)

### 4.1 Kinds

| Kind | Meaning | A false premise gives |
| --- | --- | --- |
| `repeats` | same proposition: same ordered numbers with units, same polarity, near-identical text | False |
| `restates` | paraphrase, rounding or summary of the premise | Not supported, and a re-check is offered |
| `derives` | concluded or computed from the premise | Not supported |

Premises combine as **all**. `derives` premises may share a `group` id meaning **any** ("replicated
in study 1 or study 2"). Pointers ("see Section 4") are cross-references, not links. Premises may
come later in the document.

### 4.2 Detection (`deps/detect.py`), cheapest first

1. **Duplicates (free, active).** Near-identical sentences across roles (abstract ↔ body ↔
   conclusion; summary ↔ body) → `repeats`. Needed because the internal check rejects quotes that
   restate the statement, so evidence links can never see copies.
2. **Evidence links (free).** `self_spans` records each sentence's span in the `@self` pages at
   build time. Quotes in the **plain** (context-free) `@self` result of D map to sentences: quotes in
   SUPPORTED/PARTIALLY results → `derives`, or `restates` when the texts share a number with its
   unit or are near-equal; quotes in CONTRADICTED/NOT_FOUND results → `basis` links (never cap; they
   trigger re-check offers when the premise changes). Context results never create or remove links.
   Evidence links are **active** for models whose measured verdict accuracy is ≥ 0.85 on
   `evals/papers` and **suggested** otherwise (default for local models until measured).
3. **Cue links (free, suggested).** Discourse markers (therefore, thus, as a result, these results,
   por lo tanto, en consecuencia, estos resultados …), internal cross-references (`\ref`,
   "Section 4", "Table 2"), a repeated number with its unit. Shown dashed; they never cascade until
   confirmed.
4. **Model links (opt-in, `dependencies.detect = llm`).** One batched call per group of dependents
   with numbered candidates from 1–3 and BM25; proposes kind and any-groups (existential conclusions
   such as "wins on at least one dataset"). Cached in the global cache by content.
5. **By hand.** Add, confirm, reject, change kind or group. A rejected pair never comes back.

Direction for automatic links: summary → conclusion → body; within a role, later → earlier unless
a forward marker is present. Human links may go any way; a human link that closes a cycle is
accepted with a warning (R18).

### 4.3 Storage

Automatic links in `claim_links` (state.db, recomputed each run); human edits in `verdicts.json`.
At most one link per ordered pair (precedence repeats > restates > derives). A link whose premise
disappeared is dropped and the dependent gets `premise_removed`.

## 5. Cascade rules (request 4)

`deps/cascade.py: compute(claims, unit_results, human, links) -> {key: Status}` is pure and is run
when reports are rebuilt (5.2). Notation: S, P, N, C = SUPPORTED, PARTIALLY_SUPPORTED, NOT_FOUND,
CONTRADICTED; U = neutral (UNCHECKABLE or not checked); ⊤ = no cap.

- **R1 Identity.** Verdicts and links bind to claim keys (section 2).
- **R2 Values.** C(1) < N(2) < P(3) < S(4). min(U, x) = x; min(x, ⊤) = x.
- **R3 Unit verdict.** Source-scope human verdict if set; else for `@self` the result chosen by R13;
  else the model result.
- **R4 Own verdict.** Over ranked unit verdicts (neutral ignored): any C and any S → P
  (`SOURCES_DISAGREE`); else any C → C; else S, then P, then N; no ranked unit → U. A claim-scope
  human "Can't tell" sets O(c) = U (caps still apply to it).
- **R5 Human claim scope.** A ranked human verdict H gives E(c) = H. If the cascade would have given
  a lower value: note `premise_conflict` ("you marked this True, but it derives from L52, which you
  marked False"). If a `repeats`/`restates` pair carries two different human verdicts: note
  `human_inconsistent`.
- **R6 Links** as in 4.1–4.3.
- **R7 Passed value.** v(p) = E(p). A neutral premise passes ⊤ and the dependent gets
  `premise_unverified`.
- **R8 Cap per link:**

  | v(p) | derives | restates | repeats |
  | --- | --- | --- | --- |
  | S | ⊤ | ⊤ | ⊤ |
  | P | P | P | P |
  | N | N | N | N |
  | C | N | N + `premise_contradicted` | C |
  | U | ⊤ + note | ⊤ + note | ⊤ + note |

- **R9 Groups.** Only `derives` links carry a group; ungrouped premises are their own group. A
  group's cap is its best member's (⊤ if any is ⊤); an empty group gives ⊤; cap(c) = the lowest
  group cap.
- **R10 Shield (independent support).** c is shielded when one of its cited-work, link, footnote,
  attribution, reference-document or `@corpus` units is S, with `citation_function = SUPPORTS_CLAIM`
  (cited works and links) and an attributed span covering the whole claim. Then `derives` caps
  become ⊤ with `premise_conflict` (needs review), and `restates`/`repeats` caps from a premise
  whose root has no human verdict become max(cap, P) with `SOURCES_DISAGREE`.
- **R11 Combine.** E(c) = H(c) if ranked; else the value from R13; if that is U and every cap is
  ⊤, E(c) = O(c). A cap is an upper bound, not evidence: a claim with no ranked result of its own
  takes a cap only when it is N or C (a premise failed), never P (changed after phase 25 review).
- **R12 Never upward.** E(c) ≤ O_plain(c), except a ranked human verdict and an exact-context
  re-check (R13). Only a person or a model check raises a claim.
- **R13 Context results (`@self` only).** The context of c = its direct premises with v(p) ≠ S,
  each with its value and whether it came from a person, a model or inheritance; `context_hash` =
  hash of the rendered PREMISE STATUS block ("L52 was marked FALSE by the author; do not count it as
  support"), `''` when empty. A stored result with context k is *applicable* if every premise in k
  is still a premise of c and is now at most as good as in k. E(c) = min(O_plain, X, every O_k of
  applicable non-exact k), where X = min(O_exact, caps of premises not in the exact context) if a
  ranked result exists for the exact current context, else cap(c). So a re-check can lift the caps
  of the premises it was told about (the model found other support), a neutral re-check keeps
  them, and lowering another premise never raises the claim. `@corpus` and cited units never take a
  context. **Undo is free**: with the premise restored the context is empty and the plain result
  is used.
- **R14 Re-check offers.** Triggered by a person setting or clearing a verdict (either scope),
  adding, rejecting or re-kinding a link, or a model result changing a claim's ranked value. The
  set: the `@self` units of every claim reachable over active and basis links, plus R16 targets,
  minus claims with a ranked human verdict and contexts that already have a result.
  `cascade.recheck = auto|ask|never` (default `auto`, the author's answer) applies to person-caused sets; model-caused
  sets are only offered. One pass in topological order; each claim once, with its final context.
- **R15 Basis links** (4.2) never cap; when their premise changes, the dependent gets
  `counter_evidence_changed` and a re-check offer. This is how raising a premise can help.
- **R16 Reverse note.** If c restates/repeats p and E(c) ≤ N for its own reasons, p gets
  `restatement_contradicted` and its `@self` unit is offered for re-check; E(p) is unchanged.
- **R17 Explanation.** `because` = every premise with a cap below ⊤, binding one first; `root` =
  the claims reached by following binding premises to one whose value is not inherited. Shown as
  "L90 ← L88 ← L52 (False, set by you)".
- **R18 Cycles.** Per strongly connected component: start with E = min(O, caps from outside), then
  repeat E = min(O, all caps) until stable (greatest fixpoint; at most 3·|component| sweeps).
  Members get `dependency_cycle`.
- **R19 Triage** statuses never enter `compute`.
- **R20 Findings.** `human` and `cascade` (`premise_failed` when E ≤ N, `premise_weak` when E = P)
  plus the notes above. `--fail-on` accepts them; the default is unchanged. `fail_matches` switches
  on finding kind.
- **R22 Kind and text changes.** (a) A person can set a claim's **kind** (fact, result, assumption,
  definition, opinion, forecast, obligation, procedure); it changes the prompt rules for that claim
  and is stored with its verdict. An **assumption**, opinion or forecast is neutral for its own
  verdict (not checked as a fact), and every claim that rests on it, directly or through a chain,
  gets the note `rests_on_assumption` (or `rests_on_opinion`) naming it; changing the kind back
  removes the notes. A model can propose a kind; only a person's kind is binding. (b) When a
  claim's **text** changes, its units are new and are re-checked on the next run (as today), and
  every claim that depends on it, directly or through a chain, has its `@self` unit re-checked in
  the same run with the new premise text (a text change always re-checks; it does not wait for
  `cascade.recheck`). Its human verdict follows RA1–RA5: only cosmetic edits carry; any other edit
  is re-checked by the model and the old verdict is offered as a suggestion.
- **R21 Properties** (Hypothesis tests): pure, idempotent, order-independent for the same inputs;
  removing an input restores the previous output; monotone in unit verdicts, human verdicts and
  added links, except exact-context lifts and new any-group members; neutral transitions tested as
  fixtures; E ≤ O_plain except under R12; always terminates.

### 5.1 Worked examples

L40 "PropMix reaches 84.1% vs 81.6%", L52 "Training takes 2.1 h vs 4.0 h" (Results; own U);
L88 "both more accurate and about twice as fast" derives from L40 and L52 (own S); L90 "therefore
well suited to large graphs" derives from L88; L3 (abstract) "trains twice as fast" restates L52
(own S); L95 (conclusion) repeats L3 word for word.

| # | Event | Result |
| --- | --- | --- |
| 1 | Author marks L52 False | L52 C (human). L88 N (`premise_failed`, because L52). L3 N + `premise_contradicted` (a paraphrase of a false statement may still be true). L95 N (repeats an N). L90 N, root L52. 0 calls; re-check of L88, L3, L95, L90 offered |
| 2 | Re-check accepted; the model finds Table 3's wall-clock column also shows the speed-up for L88 | L88 S under context {L52: False}; the cap from L52 is lifted. L90 back to S. L3 re-checked: N (only L52 says it) |
| 3 | Author clears L52 | context empty; plain results reused; everything as before step 1; 0 calls |
| 4 | Author marks L88 True first, then L52 False | L88 stays S with `premise_conflict`; L90 has no cap |
| 5 | "Backups are tested regularly" derives from {Q1 test, Q3 test} as one any-group | Q1 C, Q3 S → no cap; both fail → N |
| 6 | "[@smith] GNNs oversmooth beyond 8 layers" derives from L52 (False); Smith is SUPPORTS_CLAIM and covers the sentence | stays S, `premise_conflict`. A POINTER citation would not shield |
| 7 | Policy ¶14 "Costs fell 40%" contradicted by the ledger (14%); ¶15 "This saved €3M" derives from ¶14; summary repeats ¶15 | ¶15 N; summary N; root ¶14; re-check offered for both |
| 8 | Summary "Costs fell 40% (Audit 2023)" repeats ¶20 "Costs fell 40%"; the audit says 14% | summary C (its own unit); ¶20 gets `restatement_contradicted` and a re-check offer |
| 9 | Author dismisses the finding on ¶14 as "known" | nothing cascades differently; dismissal is triage only |
| 10 | Links A ← B ← A (human), B derives from P, P False | {A, B} fixpoint gives both N; both `dependency_cycle` |

### 5.2 Reports after a verdict or link change

`state.db` keeps every unit result; the report files are rebuilt from it (findings, `claims[]`,
`links[]`, cascade) after every verdict or link change, with no model calls, and the web app serves
those files, so downloads and the UI agree. `current_results` is redefined to read only
context-free results; context results are read only through the R13 resolver. v3 projects open
unchanged and get `claims[]` on their next rebuild.

## 6. Non-academic documents (request 5)

### 6.1 Profiles, applied only where they change something

`profile = auto|academic|report|compliance|contract|news|statistics`, decided once per project and
stored (so `auto` cannot flip between runs and re-key results). `auto`: academic for LaTeX, a `.bib`
or a reference list; news for HTML with article markup; otherwise report. Every non-academic
behaviour (link and footnote citations, new screening, windowed `@self`, new prompts) applies only
to non-academic profiles, so academic projects keep their cached results; a test checks that an
unchanged academic LaTeX, Markdown and Word project re-runs with 0 model calls.

| Profile | Summary role | Conclusion role | Primary evidence | Verdict labels |
| --- | --- | --- | --- | --- |
| academic | Abstract | Conclusions | Results, tables, captions | general |
| report | Executive summary, Key findings, Resumen ejecutivo | Recommendations, Next steps | Findings, data, annexes | general |
| compliance | Purpose/Scope summary | — | evidence folder | compliance |
| contract | memo summary | — | the contract (reference document) | contract |
| news | headline, standfirst, lede | closing paragraph | quotes and named sources | general |
| statistics | Resumen, key figures | Conclusiones | tables | general |

### 6.2 Claim types instead of screening out

`claim_types` (per-profile defaults, user-editable): facts, numbers, dates, quotes, entities,
definitions, obligations, procedures, opinions. Each type has its own prompt rules:
- obligation ("must", "shall", "deberá"): "does the evidence show it is done or required?"
  (compliance) or "does the contract say this?" (contract);
- definition: same term, same meaning in the source;
- procedure: the steps exist and match;
- opinion and labelled forecasts: UNCHECKABLE (`OPINION`), never NOT_FOUND;
- number and date: deterministic checks first (6.6), then the model;
- quote: 6.7.
The screening prompt and heuristics get a non-academic variant (EN and ES vocabulary: amounts,
dates, "rose/fell", "se redujo", "alcanzó", "variación interanual", "según datos del INE"); the
profile is part of the screening cache key, so academic screening is unaffected.

### 6.3 Manuscript formats

All convert to Markdown, then the existing pandoc → shadow-LaTeX route with location mapping.
HTML (stdlib cleaner keeps the article, drops nav, ads, scripts; title, byline, date to front
matter), ODT/RTF/EPUB (pandoc), TXT (headings inferred), PDF with a text layer (`--main x.pdf`;
headings and numbered clauses inferred; page locations; two-column pages flagged as best effort),
and a URL as manuscript for news (fetched with the guards of 6.8, archived copy kept). Upload,
document view and `_manuscript_problem` learn the new extensions. Spanish abbreviations for
administrative and legal text (art., núm., pág., Sr., Dña., etc., p. ej., EE. UU., aprox., RD,
"Ley 7/2024, de …") are added to the sentence splitter, profile-gated.

### 6.4 Citations without a .bib (non-academic profiles only)

Rewritten to `[@key]` with generated BibTeX before pandoc, preserving line counts; keys are
content-derived so they do not shift.
- **Hyperlinks** → `[@lnk-<sha6(url)>]`; `doi.org`/arXiv links become academic citations; relative
  links to local files resolve to that file and anchor; intranet URLs resolve through a URL-prefix →
  folder map; anchors and same-document links are cross-references.
- **Source footnotes** (URL, DOI, "Source:", "Fuente:", short with a year or file name) →
  citations; other footnotes stay claims.
- **Pinpoint references into a source**: "clause 7.2", "art. 23.2", "Section 4 of the audit",
  "Table 3", `Sheet!B12`, "00:14:32" resolve to a location in the reference document or a folder
  document (whose clause/article/section structure is inferred at indexing), and the evidence
  includes that location plus the definitions it uses and the clauses it cross-references.
- **Attributions** ("according to X", "según X", "X reported that") are recorded on the claim and
  resolved in phase 28 (6.5); until then the claim is checked like any uncited statement.
- Bibliography hygiene checks are skipped for links, footnotes and attributions without a DOI.

### 6.5 Folder of documents and reference document (request 1)

- **Reference document mode** (`check --against contract.pdf`; UI "Check everything against this
  document"): every claim gets one unit against that document; full text when it fits the context,
  else clause/section-aware retrieval. Serves the contract manager and "summary vs report" without
  a folder index. First, because it is cheap and covers many users.
- **Folder index** per root in the global cache (`<cache>/corpora/<sha16(path)>/corpus.db`; the
  location is shown; `corpus forget` deletes it; the index stores extracted text, which is said
  plainly). FTS5 required. Incremental by (size, mtime, extractor version), then sha; parallel
  extraction with progress; file lock; per-file errors recorded; coverage reported.
- **Readers**: PDF (scanned → `scanned`; OCR as an optional extra `texclaim[ocr]`), Word/ODT/RTF/EPUB/
  HTML/MD/TXT, email (`.eml`, `.mbox` stdlib, `.msg` extra; quoted replies de-duplicated;
  attachments indexed), zip, transcripts (`.vtt`, `.srt`, speaker-labelled text; speaker labels
  mapped to names; timestamps as locations), YAML/JSON/TOML and source files as text, PPTX, and
  tables (6.6).
- **Non-PDF source route**: an `ExtractedDoc` → `text_sha256` path that skips the PDF blob, the PDF
  identity check and the 10 KB minimum; identity by path, URL or HTML title. `gc_sources` keeps
  texts referenced by folder units.
- **How claims use the folder**: `_p_corpus` matches cited works, links, footnotes and attributions
  to a folder document (DOI, URL or file name, title, organisation + period + indicator); close
  ties are asked once and remembered. Uncited statements get a `@corpus` unit (origin internal, so
  screening and `max_claims` apply): FTS5 over the attached corpus DB with translated terms, top 6
  documents × 3 passages within `corpus.passage_budget_tokens`; deterministic tie-breaking by chunk
  id; the unit key holds only the selected chunk ids and their text hashes (adding files rarely
  re-checks anything). A multi-document `Evidence` carries per-block document, page and offsets.
  `CORPUS_SYSTEM` prompt: prefer the document the statement refers to by date or title and the
  document precedence (below); name conflicts (`SOURCES_CONFLICT`); NOT_FOUND means "not in these
  passages" (`NOT_IN_CORPUS`, not in the default `--fail-on`).
- **Document metadata and precedence**: per document effective date, version, "supersedes",
  authoritative, exclude; inferred from file names (v1/v2/final, dates) and editable. Amendments
  outrank the base agreement; a superseded audit is not used when its successor is present; laws
  are checked as in force at the document's date when both versions are in the folder. A replaced
  document flags verdicts that used it (`evidence_changed`).
- **Provenance and coverage**: every quote records folder, path, file sha, document date, page or
  sheet/cell or timestamp, offsets, index time. Report sections "Documents consulted", "Unreadable
  documents" (a coverage warning in the summary, e.g. "37 of 212 files could not be read"), and a
  per-document view ("what does IA-2023-final.pdf support or contradict?").

### 6.6 Tables and deterministic checks

- **Structured tables** (CSV, TSV, XLSX, ODS, PC-Axis `.px`): loaded as tables, not text. From a
  claim the model extracts (indicator, geography, period, value, unit) once; the value is looked up
  in code with locale-aware numbers and rounding tolerance; differences, percentage points and
  ratios are computed in code; provenance is sheet, row and column. Rows-as-text remains the
  fallback.
- **Deterministic document checks** (free, no model; the non-academic counterpart of the
  bibliography checks): clause or article references that do not exist in the reference
  document; capitalised defined terms the source does not define; amounts and dates in the claim
  that appear nowhere in the source; arithmetic inside the document that does not add up ("fell 0.8
  points" vs the two stated values); date arithmetic from stated terms; broken relative links.

### 6.7 Quotations (news)

Quotes with a speaker, including short and partial quotes, brackets and ellipses: aligned against
transcripts with speaker turns. Verbatim by the right speaker → SUPPORTED with no model call;
verbatim by another speaker → CONTRADICTED (`WRONG_SPEAKER`); near match → model with a word diff
(`MISQUOTED`); a quote in another language than the transcript → model as a translated quote.
Location: transcript and timestamp.

### 6.8 Privacy and security

- **Allowed providers** instead of a local-only switch: a list (e.g. `llamacpp/*`, `ollama/*`,
  `azure/<tenant>`) that covers verification, screening, translation, dependency detection and
  agent CLIs; `cli:*` counts as hosted; tool-capable CLIs (`cli:codex`, `cli:agy`) are refused for
  folder and web units unless the user consents. A privacy class per folder (`confidential` →
  allowed providers only; `public`). A warning before folder passages go to a hosted model.
- **Web fetching**: on for the news profile, otherwise asked; off whenever a confidential folder is
  attached; a separate HTTP client with no automatic redirects, every hop checked (private,
  loopback, link-local, single-label hosts refused), the checked IP pinned, 10 MB / 20 s caps,
  generic User-Agent (never the contact email), cleaned HTML normalised before hashing, a fetch TTL,
  and an archived snapshot of news links (as fetched, with date).
- **Local web server**: Host allow-list and Origin check on state-changing requests (fixes a DNS
  rebinding exposure that exists today); file serving only inside registered roots with
  `resolve()` + `is_relative_to` (no symlink escape); paths in a committed `verdicts.json` treated as
  untrusted.
- **Exports**: untrusted text (quotes, notes, fetched pages) escaped in the Markdown, so the HTML
  export cannot carry script.
- **Quote redaction** option for emails and personal data in reports.

### 6.9 Exports

DOCX copy of the manuscript with Word comments at each finding (new file; the original is never
modified); XLSX/CSV evidence matrix (claim → verdict → document → location → quote → reviewer →
date); per-document view; editor-facing fact-check memo (news).

### 6.10 Cost and time (measured numbers)

| Setting | Per call | 300 claims |
| --- | --- | --- |
| Mac, oMLX, 35B-A3B / Inkling thinking models, 4 parallel (this project, 2026-12-06) | ~27 s wall per call | ~2.3 h |
| CPU only, qwen3.5-2b on llama.cpp (`evals/RESULTS.md`) | ~75 s | ~6 h, at 0.57 verdict accuracy: not fit for compliance or legal use |
| Hosted small model | seconds; ≈ $0.002–0.01 | minutes; ≈ $1–3 |

The docs state a minimum recommended model tier for folder checks; `--dry-run` estimates before
indexing and before checking; runs are resumable and can be prioritised (summary and quotes first).

## 7. Data model and migration

- `0005_v4.sql` (additive; SCHEMA_VERSION 5): claim key, `ordinal`, `loc_label`, `claim_type`,
  `attribution`, `quotation`, `speaker`; catalog `entry_kind`, `url`, `local_path`, `file_sha256`;
  `verification_results.context_hash` (default `''`); `current_results` recreated to read only
  context-free results; tables `self_spans`, `claim_links`, `unit_context`, `corpus_sources`.
  Model link cache in the global cache (survives `clean`).
- Report schema 2 (additive): `verdict` keeps the model's verdict; units gain `effective_verdict`,
  `human_verdict`, `verdict_source`, quote provenance; new `claims[]`, `links[]`, `corpus`,
  `profile`, `coverage`; findings of kinds `human` and `cascade`. Findings construction moves to
  `json_report.compute_findings`.
- PROMPT_VERSION 1.6 (major unchanged); new prompts are profile-gated.

## 8. Interfaces

- **CLI**: `verdict SELECTOR <label> [--source KEY] [--note] [--evidence DOC#PAGE]` (selectors `K-…`,
  `L88`, `main.tex:88`, `p4`, `¶12`; ambiguous selectors list candidates and exit 2); `claims`;
  `links list|add|confirm|reject|detect`; `cascade explain|preview`; `corpus
  index|status|search|forget`; `doc set` (metadata and precedence); `attribution map|list`;
  `export --format docx-comments|matrix`; `check --against DOC --corpus DIR --profile …
  --recheck cascaded`.
- **API**: claims, verdicts, cascade preview, links, orphans, corpus (SSE indexing), document
  metadata, attributions, exports, `POST /runs {"recheck": "cascaded"}`.
- **Web UI** (Reviewer's desk, EN/ES): verdict picker with profile labels, evidence attachment and a
  what-if preview ("will affect 3 claims") plus Undo; Claims tab; "Relies on / Used by" panel;
  inherited verdicts hatched with a "Why?" chain; Sources gain Folder (coverage, documents,
  precedence), Links, Attributions; a per-document view; Settings gain profile, claim types,
  folders, allowed providers, dependencies.
- **MCP**: read-only `claim_status`, `claim_dependencies`, `corpus_search`.
- **AGENTS.md**: "set a verdict, link, attribution or document precedence only when the user
  decides it"; new settable names.

## 9. Testing and evaluation

- **Unit tests**: verdicts (scopes, findings stay per unit, skip-model, `clean`, re-anchoring RA1–RA5
  including the reviewers' counterexamples: "always" → "usually", swapped comparatives, deleted
  neighbour, split and merge); links (duplicates, spans, basis links, direction, rejects persist);
  cascade (every rule and worked example as fixtures, R21 properties with Hypothesis, the reviewers'
  counterexamples A1–A19 as regression tests); context results (free undo byte-identical, no leak
  into `current_results`); formats, tables, deterministic checks, quotes, readers, web-fetch guards
  (redirect to a private host, DNS rebinding), Host/Origin checks, symlink escape, HTML escaping in
  exports; corpus (1,000-file scale test, unit-key stability, coverage).
- **e2e**: mark a premise false → inherited marks and chain → Undo; links; a folder project with
  coverage and provenance; reference-document mode on a contract; an HTML article with a misquote.
- **Gold sets** (written for the evaluation, labels checked against the sources as for
  `evals/papers`): `evals/docs/` with a Word policy + 40-file folder (decoys, superseded audit,
  scanned PDF, emails), an HTML article + transcripts, a contract + memo, a Spanish PDF brief with
  INE-style tables, a plain-text memo; `evals/deps/` (academic papers in phase 24, the others in
  phase 29); `evals/cascade/` scenarios (100% with gold links, in `make test`).
- **Metrics**: findings precision/recall/false alarms and per-verdict accuracy; per claim type;
  active-link precision and recall; over- and under-propagation; retrieval recall@6 (overall and for
  numeric claims); table lookup accuracy; attribution accuracy; quote checks; provenance
  correctness; coverage; time and cost per model including the Mac's models. Proposed bar: findings
  precision ≥ 0.8 and false alarms ≤ 10% on `docs`; active-link precision ≥ 0.85; over-propagation
  ≤ 5%; retrieval recall@6 ≥ 0.9.

## 10. Phases

| Phase | Content | Gate |
| --- | --- | --- |
| 23 Claims and human verdicts | claim keys and inventory, own verdict, `verdicts.json` (scopes, evidence, reviewer, log), re-anchoring RA1–RA5, report rebuild without model calls, `compute_findings`, `claims[]`, schema 2, CLI/API/UI picker and Claims tab; Host/Origin checks and export escaping (security fixes for today's app) | tests + e2e; academic projects re-run with 0 calls; v3 projects open |
| 24 Dependency links | duplicates, `self_spans`, evidence and basis links, cues, human edits, UI panel, graph layer, `evals/deps` for academic papers | link precision recorded; rejects persist |
| 25 Cascade | R1–R22 (claim kinds, text-change re-checks), selective `@self` keys, watch mode, stale marker (15.1), context results and resolver, re-check offers, what-if, findings, chains, Undo, MCP | fixtures and properties green; cascade gold 100% with gold links; free undo byte-identical |
| 25b Figures and graphs | section 15.2: figure inventory, rendering (TikZ, pgfplots, SVG, PDF, EPS, raster, Graphviz, Mermaid), data alongside images, `@fig` units, vision models for every route, thumbnails, synthetic figure gold | render tests; figure gold evaluated with Luna |
| 26a Non-academic documents | profiles (stored), claim types and prompts, screening variant, formats (HTML, ODT, RTF, TXT, PDF, URL), Spanish splitter, labels per profile, examples `policy_en` and `news_en` | academic eval unchanged; format fixtures |
| 26b Citations and reference document | link/footnote citations, pinpoint references, `--against DOC`, non-PDF source route, web fetch with guards, deterministic document checks, DOCX-with-comments export | contract + memo example passes; fetch guards tested |
| 27 Folder of documents | corpus index and readers, privacy (allowed providers, folder classes), `_p_corpus`, `@corpus`, multi-document evidence, precedence and metadata, coverage, per-document view, evidence matrix | 1,000-file scale test; retrieval recall@6 ≥ 0.9 |
| 27b Tables | structured tables, number extraction, lookup and arithmetic in code | table lookup accuracy recorded on the Spanish brief |
| 28 Attributions and quotations | attribution resolution and map, quotes and speakers, transcripts with timestamps | attribution accuracy ≥ 0.9; planted misquotes caught offline |
| 29 Evaluation | `evals/docs`, model comparison including the Mac's local models, tuning, docs, blind usability round | bars met or misses documented |
| 30 Multi-document projects | every page a manuscript, the others its folder; links, cascades and contradictions across pages | — |

Two chains: 23 → 24 → 25 (verdicts and cascade) and 26a → 26b → 27 → 27b → 28 (non-academic and
folders). For non-academic users the reviewers recommend 23 → 26a → 26b → 27 → 28 → 24 → 25 (Q1).

## 11. Risks

| Risk | Mitigation |
| --- | --- |
| Wrong automatic links spread wrong verdicts | Evidence links active only for models with measured accuracy ≥ 0.85; cue links suggested; narrow shield; one-click reject; chains shown; over-propagation measured |
| An inherited verdict read as a model check | Hatched marks, `verdict_source: cascade`, "inherited from …" wording |
| A verdict carried to a sentence whose meaning changed | RA1 protected words, unique-best-candidate rule, the model still checks carried text |
| Silent re-keying of existing projects | Non-academic behaviour profile-gated; stored profile; 0-call re-run test |
| BM25 misses paraphrases, numbers, other languages | Structured tables, pinpoint references, translated terms, coverage disclosure, recall measured; embeddings later if needed |
| Slow or weak local models | Measured estimates, minimum tier stated, deterministic checks first, resumable and prioritised runs |
| Confidential text leaving the machine | Allowed providers, folder privacy classes, tool-capable CLIs refused, fetch off with confidential folders |
| SSRF, DNS rebinding, symlink escape, script in exports | Section 6.8 checks, each tested |

## 12. Out of scope for v4 (unless the author says otherwise)

Omission checks (the summary leaves out a material clause); OCR by default; embeddings by default;
checks across documents in a folder other than through `@corpus` (until phase 30); `.msg` without
the extra.

## 13. Questions for the author

1. ~~Order~~ answered: verdicts and cascade first.
2. ~~"Claim type"~~ answered: the verdict and the kind, and text changes are re-checked (R22).
3. ~~Users in scope~~ answered: all, and general documents.
4. ~~False premise~~ answered: the plan's rule.
5. **Obligations and definitions** checked as their own claim types with compliance and contract
   labels (Compliant / Gap / N/A …), and a stored "Not applicable"?
6. **Re-checks** after your verdicts: ask first with the estimate (proposed), automatic, or never?
7. **Privacy**: a list of allowed providers (e.g. your company's Azure tenant) and a privacy class per
   folder, instead of "local only"?
8. **Web fetching**: on for news, asked otherwise, off with confidential folders (proposed)?
9. **Reviewer names** on verdicts: asked once in non-academic profiles, off for academic (proposed)?
10. **Exports**: a Word copy with comments and an evidence matrix (XLSX)?
11. **OCR and email**: OCR as an optional extra; which email formats (`.eml`, `.mbox`, `.msg`)?
12. **Real examples**: can you share an anonymised real case for the users you keep (a policy with
    its evidence, a contract with a memo, a Spanish brief with INE tables)?
13. **Budget** for live evaluation: the Mac's local models only, plus at most $3 of
    `anthropic/claude-haiku-5-5` if you allow it?

## 14. What the reviews changed

- **Feasibility review**: claim keys no longer collide for copied sentences, and adding a citation
  no longer changes the key; a claim inventory separate from `@self` units, including table rows;
  `current_results` limited to context-free results so undo really is free; report files rebuilt
  from `state.db` after every change instead of patching JSON at serve time; non-academic behaviour
  gated by a stored profile so academic projects are not re-keyed; a non-PDF source route and
  multi-document evidence designed up front; `@corpus` under screening and `max_claims`; measured
  cost numbers; security fixes (redirect-safe fetching, generic User-Agent, Host/Origin checks,
  symlink-safe serving, export escaping, tool-capable CLIs treated as hosted); phase 26 split;
  link cache moved to the global cache; `verdicts.json` committable.
- **Cascade review**: unit findings stay per unit (claim verdicts cannot hide a wrong citation);
  claim scope no longer overrides citation-type units; `repeats` split from `restates`; a narrow
  shield; a model re-check can lift caps, and lowering a premise can never raise a claim (R13);
  evidence links only from context-free results; basis links so that raising a premise can help;
  `@corpus` never takes a premise context; dismissal is not a cascade input; cycles solved as a
  fixpoint instead of ignoring links; groups only on `derives`; strict re-anchoring rules with
  protected words; a question about what "claim type" means.
- **Non-academic review**: claim types (obligations, definitions, procedures checked, not screened
  out); profile-specific verdict labels and "Not applicable"; reference-document mode; pinpoint
  references into sources with definitions pulled in; structured tables with lookup and arithmetic
  in code; deterministic document checks; audit-grade verdicts (evidence, reviewer, log, stale
  flags); allowed providers and per-folder privacy; email, zip, transcript and config readers; OCR
  as an extra; document precedence and versions; Spanish splitting and number locale; quotes
  (short, partial, translated, speakers, timestamps); coverage warnings; Word-with-comments and
  evidence-matrix exports; multi-document projects as a later phase.

## 15. Additions requested after the first answers (2026-12-06)

### 15.1 Re-check gaps (built in phase 25)

Today a changed sentence is re-checked on the next run, but: nothing happens until a run; claims
that depend on an edited claim keep their old result; and any edit anywhere re-checks every
internal claim, because the `@self` source key is the hash of the whole manuscript.

- **Dependents of edited claims** are re-checked in the same run (R22 b).
- **Selective `@self` keys**: an internal unit's key holds the hashes of the passages it was given
  and of its direct premises' texts, not the whole manuscript, so a typo fix in the introduction
  re-checks only the claims whose evidence or premises include it. Existing internal results are
  re-checked once after the upgrade (recorded in DECISIONS.md; `--dry-run` shows the count).
- **Watch mode** (opt-in): `texclaim check --watch` and a web toggle "Re-check when files change"
  for local-folder projects. Stdlib polling of the manuscript, `.bib`, figure and source files;
  debounced (5 s after the last save); runs only changed units and their dependents; respects
  `max_usd` and stops at the budget; one run at a time. Who made the edit (a person or an agent)
  makes no difference.
- **Stale marker**: when files changed since the last run, the report header and the web app say
  "N claims changed since this report; run to re-check" instead of silently showing old results.

### 15.2 Figures and graphs (phase 25b)

Claims about figures ("accuracy rises with depth (Fig. 3)", captions, "la figura 2 muestra …") are
checked against the figure itself with a vision model.

- **Figure inventory**: LaTeX `figure` environments with `\includegraphics` (PNG, JPG, PDF, EPS),
  `\includesvg`, `tikzpicture`/`pgfplots` inline or through `\input`; Markdown `![](…)` images,
  ```` ```mermaid ```` and ```` ```dot ```` blocks; Word images (pandoc `--extract-media`); HTML
  `<img>` and inline `<svg>`. Each figure keeps its label, number, caption, file and location.
- **Rendering to PNG** (cached in the global cache by content hash + renderer version): raster as is,
  resized to at most 1568 px on the long side (Pillow); PDF/EPS → `pdftoppm`/Ghostscript; SVG →
  `rsvg-convert` (fallback `magick`); TikZ/pgfplots → a `standalone` document with the
  manuscript's preamble (packages, TikZ libraries, macros, `\pgfplotsset`), compiled with
  `pdflatex`/`lualatex` in a temporary copy, without shell escape, with a 60 s timeout, then
  `pdftoppm`; Graphviz → `dot -Tpng`; Mermaid → `mmdc` when installed. A figure that cannot be
  rendered gives UNCHECKABLE with `FIGURE_NOT_RENDERED` and the reason (e.g. "pdflatex not
  installed").
- **Text alongside the image**: pgfplots `coordinates {…}` and `table {file.csv}` data, SVG `<text>`
  labels and tick values, and the caption are sent with the image, so values are read from data
  where possible and the model is not left to estimate them from pixels.
- **Which claims**: sentences that reference a figure (`\ref{fig:…}`, `\cref`, "Figure 3", "Fig. 3",
  "figura 3"), and the caption itself (checked against its own figure). Unit = claim × `@fig:<label>`;
  the key includes the image hash, the extracted data and the caption.
- **Prompt** `FIGURE_SYSTEM`: judge only what the figure visibly shows or its data states; trends,
  orderings, crossings, approximate values; a value that cannot be read reliably → UNCHECKABLE
  (`FIGURE_UNREADABLE`), never a guess; mislabelled axes or legends → named in `what_is_wrong`.
- **Vision models**: `TEXCLAIM_VISION_MODEL` (optional; default = the main model when it supports
  images). Supported: LiteLLM models with vision (checked with `litellm.supports_vision`),
  `cli:codex` (`-i`), `cli:claude` (image blocks over `--input-format stream-json`), `cli:pi`
  (`@image`), local servers with `LLAMACPP_VISION=auto|yes|no` (`auto` probes once with a tiny image
  in `config test --vision`). `cli:agy` until verified: no. Without a vision model, figure units are
  UNCHECKABLE (`NO_VISION_MODEL`) and `--dry-run` says so. Settings page and AGENTS.md list it.
- **Figures in cited sources** (second step): "as shown in Fig. 2 of [@x]" renders the source PDF page
  that holds the "Figure 2" caption and sends it with the passage.
- **Reports and UI**: the figure thumbnail in finding cards, the document view and the HTML export;
  figures as nodes in the graph.
- **Cost**: ~1–2k input tokens per image; counted in `--dry-run` estimates.
- **Security**: only the user's own manuscript is compiled, never shell escape; images from
  third-party PDFs are treated like their text (prompt-injection risk, tools disabled).
- **Tests and evaluation**: render tests for each format (skipped when the tool is missing);
  figure-unit keys; the synthetic papers gain figures (a pgfplots bar chart, a TikZ diagram, an SVG
  line chart, a PNG plot, a Mermaid flowchart in Markdown) with gold claims, including planted
  errors (trend reversed, wrong ordering, value misread), evaluated with `cli:codex/gpt-6-luna`.

### 15.3 Order

23 → 24 → 25 (with 15.1) → 25b (figures) → 26a … as before.
