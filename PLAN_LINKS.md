# Plan: the caveats of the blind link checks

Status: draft v2 (2026-12-06), revised after three independent reviews (evaluation method, feasibility
against the code at 6a93fe1, users). Section 8 lists what each review changed. Follows the blind link
checks (`src/texclaim/deps/verify.py`, `evals/deps/RESULTS.md`, `evals/cascade/RESULTS.md`). Phases
L1–L5 do not clash with PLAN_V4.

## 1. The caveats

| # | Caveat | Measured on the four synthetic papers (`cli:codex/gpt-6-luna`) |
| --- | --- | --- |
| C1 | **Optimistic numbers.** Detector filters and check prompt v2 were written on the same four papers | links that cascade 34/34 correct (Wilson lower bound 0.90); 0 of 49 caps wrong |
| C2 | **The checks turn down correct links.** 15 turned down, 11 of them gold; mostly a sentence reporting several table rows, and conclusions that overstate their results | shown struck through, in the same list as links a person rejected |
| C3 | **Missed cascades.** 30 of 64 required links verified; 35 of 80 implied caps missed; nothing tells the person | 6 of 80 missed once suggested links are confirmed |
| C4 | **Two checks by one model** are not fully independent; one vs two was chosen on the tuning papers | — |
| C5 | **One model, one run**; run-to-run variation unknown | — |
| C6 | **The duplicates detector** has no real examples | unit tests only |
| C7 | **Unmeasured models.** Verified links cascade with any configured model, though only Luna was measured; evidence links already need a measured model | — |
| C8 | **"Offline"** reads as "nothing leaves the computer"; it only stops source and bibliography lookups | — |
| C9 | **Panel issues**: no "Check links" button (CLI/API only, and the endpoint is synchronous); kind labels read backwards on one side ("derives from"); changing a suggested link's kind silently confirms it; a reversed link has no Reverse action | — |

## 2. Principles

- **Develop on the four papers, decide on documents no one tuned on.** The four synthetic papers are the
  development set. The decision set is built and sealed before any fix in L3 and is read only by the
  scoring script.
- **Pre-register** the primary configuration, the bars and the comparisons (section 6) before L3.
- **Gold that does not share a model with the checker**, checked by a person on a sample, plus real
  documents.
- **Intervals by document**: links in one document are not independent; headline numbers use a
  document-level (cluster) bootstrap.
- **Errors in both directions count.** A missed cap (a statement resting on a false premise still shown
  as supported) is weighted as two wrong caps; the decision uses the missed-cap rate, not link recall.

## 3. L1 Product fixes (no evaluation needed)

- **Show what may rest on a verdict** (C3). When a person marks a statement False, Partly true or Not
  supported, the preview and the result list, under "Will affect N statements", the statements linked
  by suggested links or links the checks did not confirm, each with Confirm: EN "{{count}} more may
  rest on this; they are not affected until you confirm the link: Review", ES "{{count}} más podrían
  apoyarse en esta; no cambian hasta que confirme el vínculo: Revisar". No model calls.
- **Links the checks did not confirm** (C2) are shown with the suggestions, dashed, "Not confirmed by the
  model's checks" / "No confirmado por las comprobaciones del modelo", never struck through. Only
  links a person rejected go in the collapsed list ("{{count}} links you rejected" / "{{count}}
  vínculos que usted rechazó"). Storage keeps `rejected`/`origin auto` apart from person rejects as now.
- **Unmeasured models** (C7): verified links cascade only when the check model is on the measured list
  (the gate evidence links use). Otherwise: "The checks agree; confirm to apply" / "Las comprobaciones
  coinciden; confirme para aplicarlo", and the link stays suggested. Settings says which models are
  measured.
- **Check links** (C9) in the Claims page header, as a background job (`Job(kind="links")`, `run_lock`,
  progress per batch, Stop), with `GET …/links/estimate` first: EN "Check 8 links with the model: 2
  requests, about 1 min, billed to your Codex subscription", ES "Comprobar 8 vínculos con el modelo:
  2 peticiones, alrededor de 1 min, con cargo a su suscripción de Codex"; with no or the demo model:
  "Choose a model in Settings to check links" / "Elija un modelo en Ajustes para comprobar los
  vínculos". Disabled while a run is going ("waiting for the re-check").
- **Wording** (C9). Kind labels depend on the side:

  | Kind | Relies on (EN / ES) | Used by (EN / ES) |
  | --- | --- | --- |
  | repeats | Repeats it word for word / La repite literalmente | Repeats this word for word / Repite esta literalmente |
  | restates | Says the same in other words / Dice lo mismo con otras palabras | Says this in other words / Dice esto con otras palabras |
  | derives | Based on it / Se basa en ella | Based on this / Se basa en esta |
  | basis | Checked against it / Se contrastó con ella | (same) |

  Status: "Confirmed by 2 separate model checks" / "Confirmado por 2 comprobaciones separadas del
  modelo"; "The model's checks disagree; your call" / "Las comprobaciones del modelo no coinciden;
  decida usted"; "The checks think it runs the other way" + **Reverse** / "Invertir"; "Not checked (no
  model, or the budget ran out)"; "passes verdicts on" / "transmite veredictos" for active; "word:
  therefore" / "palabra: por lo tanto" for cues.
- **Kind change on a suggested link** only changes the kind; confirming is a separate action.
- **Offline** (C8): EN "Don't look up sources or bibliography online", hint "Your text is still sent to
  the model you chose ({{model}}). To keep everything on this computer, use a local model."; ES "No
  consultar fuentes ni bibliografía en internet", hint "El texto se sigue enviando al modelo elegido
  ({{model}}). Para que nada salga de este equipo, use un modelo local." Same fix for `--offline` help
  in `cli.py` and GUIDE/GUIA. No behaviour change.
- Gate: tests, lint, e2e (verdict shows "may rest on this" with Confirm; not-confirmed links dashed with
  the suggestions; Check links estimate → progress → outcome; a second click makes 0 calls).

## 4. L2 Decision set, built blind and sealed — before L3

- **Composition** (within what texclaim reads today; non-academic genres wait for PLAN_V4 26a, see
  tranche B):
  - *Natural* (6): writers get only genre, topic, language, format and length ("write as a careful
    author of this genre would"); no list of link phenomena. 4 academic (EN LaTeX, ES LaTeX, EN
    Markdown, ES Word) and 2 report-like (an executive summary + findings report, a Spanish statistics
    brief with year-on-year changes computed from two table rows), with Summary/Conclusions headings
    texclaim already recognises. One of them longer than 300 statements.
  - *Real* (≥ 4): permissively licensed documents chosen by a rule fixed in advance (e.g. the first
    CC-BY arXiv papers in EN and ES matching a stated query after a stated date; one INE or Eurostat
    note; one CC-BY report).
  - *Stress* (4): the phenomenon list (several table rows in one sentence, overstated conclusions,
    existential conclusions, word-for-word repeats, forward references, chains, decoys). Reported as
    diagnostics; never in the decision.
  - Writer, labeler and adjudicator prompts and the guidelines are frozen and hashed before L3.
- **Guidelines** (`GUIDELINES.md`, frozen before labelling): unit = sentence or table row anchored by
  an exact quote of ≥ 8 words; definition: A depends on B when, within this document, B is offered as
  a reason, source or computation for A as written (test: if B were false, would A as written lose some
  of its stated support?); exclusions (shared topic or numbers alone, methods, aims, future work,
  content-free pointers, two sentences citing the same outside source); direction rules; kinds with
  decision tests; one link per premise, any-groups for existentials; required = direct link a careful
  reader would cite, acceptable = transitive shortcut, caption, or the table row behind a restated
  sentence; overstatement is still a dependency, flagged; 15 worked examples and 10 hard cases from a
  fifth development-style document; a calibration round on two development papers must reach positive
  agreement ≥ 0.75 before held-out labelling.
- **Who labels**: two labelers per document and an adjudicator, from a model family other than the
  checker's (and other than Claude if the second check is a Claude model; Q3); each one's model is
  recorded. Agents run in an empty folder with no repo, AGENTS.md or memory. A **person** adjudicates
  what the adjudicator marks uncertain and blind-labels a random sample (Q1); human vs model-gold
  agreement is reported, and below 0.8 positive agreement the human labels decide.
- **Hard negatives**: per document, ≥ 30 sealed negative pairs (reversed gold links, decoys, same-number
  or same-topic pairs, transitive non-links) sent to the checks exactly as in the product, to measure
  how often the checks reject wrong links (specificity).
- **Agreement**: positive specific agreement (F1 between labelers) on directed links; κ on kind and on
  required/acceptable over links both marked; direction-flip rate; cluster intervals.
- **Seal** (Q2): documents and gold outside the repo in an encrypted archive; the repo gets only
  `evals/holdout/MANIFEST.sha256` (file hashes and the frozen configuration hash), committed before L3.
  `evals/holdout/score.py` maps quotes to claims (unmatched ends reported as unreachable), runs with its
  own cache folder deleted afterwards, writes per-link rows only inside the sealed folder, prints only
  aggregate tables, appends to `LEDGER.md` itself and refuses a second run of the same configuration
  hash. L4 is started by the author or by a fresh agent told only to run `score.py`.
- **Tranches**: tranche A (the sets above) for L4; tranche B (news, contract memo, policy with
  evidence, grant proposal; written the same way) stays sealed for PLAN_V4 phase 29 (`evals/docs`).
- No verdict gold (over-propagation does not use it); ≈ 45 agent tasks; each document needs one full
  check with internal checks on before the link checks run.

## 5. L3 Fixes on the development set (C2, C4, C5, C6)

- **First, variation** (C5): three fresh collections (per-run cache folder via `--cache DIR`, global
  cache bypassed for model links, link order and batches shuffled), reporting the flip rate. A fix is
  kept only if its recall gain exceeds the run-to-run spread and it adds no wrong verified link in any
  of the three runs. At most 3 fixes.
- **Several table rows** (C2): prompt v3 adds "if X reports several values and Y is the source of one of
  them, X rests on Y (restates)". Only if that fails: show the numbers the two statements share
  (`shared_numbers`). A verified row link keeps the checks' kind and has its group cleared.
- **Overstated conclusions** (C2): a fourth answer, "A rests on B but claims more than B says", counts as
  verified `derives` and stores `overstates_premise` in the check details, shown on the link row ("Claims
  more than this statement shows" / "Afirma más de lo que muestra esta afirmación") and in
  `units[].link_notes`. Not part of any prompt, unit key or context hash; no cap, no finding (Q6).
- **Tie-break** (C4): when one check says forward and the other none, the third framing (`reviewer`,
  model `verify_models[2]` if set) decides; verified if 2 of 3 say forward and none says reverse; kind
  the weakest forward answer; UI "2 of 3 model checks agree". Scored first on stored answers (all three
  framings are already collected), no new calls.
- **Model links by default**: `detect = auto` (new default) means model links when checks are on and a
  measured remote or subscription model is set, else free detectors only. Model-link answers cached per
  dependent (its text and candidates), still 8 per request; model links run within `max_usd`.
- **Second model** (C4, Q3): two collections joined by link, compared framing by framing, on hard
  negatives plus wrong candidates (≥ 200 items): P(check 2 accepts | check 1 accepts, link wrong) vs
  P(check 2 accepts | link wrong); "independent enough" = ≤ 1.5× the marginal.
- **Announcements**: any change of `VERIFY_PROMPT_VERSION` or the `detect` default is shown in
  `--dry-run` with the links to re-check and the re-checks it would cause (re-checks are automatic by
  default); a test checks a second unchanged run makes 0 calls.

### L3 results (2026-12-08, development set only, `cli:codex/gpt-6-luna` unless named)

Development set: the four papers in `evals/papers/` (64 gold links, 80 gold caps), 112 candidates
seen in all three runs, 190 hard negatives (paper 1 of each set). Result files:
`evals/deps/results/2026-12-08-verify-p2-*-v2r{1,2,3}.json` (prompt 2),
`...-p3-*-v3r{1,2,3}.json` (prompt 3, same candidates as the matching prompt-2 run) and
`...-p3-cli_claude-b8-claude3.json`. Tables: `python evals/deps/verify_eval.py variation FILES...`.

**Variation (prompt 2, three fresh collections).** The model often answers differently on a rerun:
the direction differs between runs for 45 % (`if_false`), 56 % (`rests`) and 52 % (`reviewer`) of the
candidates; 41-45 % of candidates are verified in some runs only. Recall of verified links:

| Rule | Recall per run | Spread | Precision per run | Wrong verified per run |
| --- | --- | --- | --- | --- |
| two checks | 0.42, 0.39, 0.48 | 0.09 | 0.91, 0.90, 0.92 | 3, 3, 3 |
| two checks + tie-break | 0.59, 0.47, 0.59 | 0.12 | 0.91, 0.86, 0.88 | 4, 5, 6 |
| one check | 0.73, 0.75, 0.73 | 0.02 | 0.88, 0.91, 0.85 | 7, 5, 9 |
| all three agree | 0.34, 0.31, 0.38 | 0.06 | 0.93, 0.92, 0.93 | 2, 2, 2 |

**Prompt 3** (several values, "claims more" answers), same candidates:

| Rule | Recall per run | Spread | Precision per run | Wrong verified per run |
| --- | --- | --- | --- | --- |
| two checks | 0.64, 0.53, 0.55 | 0.11 | 0.90, 0.90, 0.91 | 5, 4, 4 |
| two checks + tie-break | 0.72, 0.66, 0.66 | 0.06 | 0.87, 0.86, 0.92 | 8, 7, 4 |
| one check | 0.81, 0.72, 0.70 | 0.11 | 0.89, 0.86, 0.83 | 7, 8, 10 |
| all three agree | 0.58, 0.45, 0.55 | 0.12 | 0.93, 0.89, 0.91 | 3, 4, 4 |

Specificity on hard negatives (run 1): 0.98 two checks, 0.97 with tie-break, 0.95 one check, 0.99 all
three (prompt 2 run 1 had no negatives collected; prompt 3 was the first with them).

**What was kept, against the rule** (gain over the spread; no wrong verified link added):

- *Prompt 3*: recall of two checks 0.43 → 0.57 on average (gain 0.14, spread 0.09-0.11); precision
  unchanged (0.90-0.91). It adds 1-2 wrong verified links per run, **all between a sentence about a
  figure and a figure caption** (the earlier wrong links were the same kind); none outside figures.
  Kept, with that exception stated: the strict reading of "no wrong verified link added" is not met.
- *Tie-break*: recall 0.57 → 0.68 (gain 0.11, spread 0.06-0.11, so at the edge of the noise); it adds
  0-3 wrong links per run, again all figure ↔ caption. It is part of the primary named in section 6,
  so it stays on by default (`verify_tiebreak = true`) and alternative (a) measures the other side.
- *"Claims more" note*: 40-57 of 372 answers per collection use it; 13-21 verified links per run carry
  the note, 12-19 of them gold links. A note only (no cap, no finding, no change to the cascade), so it
  cannot move precision; kept.
- Not needed: `shared_numbers` (prompt 3 already raised row recall).

**Second model `cli:claude`** (prompt 3, 124 candidates + 190 negatives, 123 calls): far more stable
and more permissive: two checks recall 0.98, precision 0.88, specificity 0.99. Joined with Luna run 1
by link (239 wrong items: wrong candidates + negatives), P(check 2 accepts | check 1 accepts, wrong) /
P(check 2 accepts | wrong) is about 4 for every pair, across models as well as within one model
(`if_false@luna → rests@claude` 0.25 vs 0.063, ratio 3.98; `if_false@luna → rests@luna` 4.43). So
**not "independent enough"** (bar 1.5×): the wrong links both models accept are the same hard ones
(figure ↔ caption). Mixed, on the same items: Luna `if_false` + Claude `rests` precision 0.93, recall
0.81, specificity 1.00, 4 wrong; + a Luna tie-break: 0.91 / 0.88 / 0.99, 6 wrong; strict (c) all three
with Claude second: 0.96 / 0.70 / 1.00, 2 wrong. This is one run; alternative (b) and fallback (c)
measure it on the sealed set.

**Model links (`detect = auto`)**: 11 requests per collection for the four papers (cached per
dependent, so a rerun with unchanged text makes none).

**Calls used in L3** (counted): 633 model calls: full pipeline runs 104, one `cli:claude` config
test, prompt-2 collections 51 + 48 + 51 checks plus 11 model-link requests each, prompt-3 Luna
collections 123 + 48 + 51 (the first with negatives), `cli:claude` 123. Earlier exploratory
collections (prompt-2 batch comparisons) came before these and are not in this count.

### Frozen L4 configurations

In `evals/holdout/configs/`, with `L4.sha256` (file SHA-256 and the configuration hash `score.py`
writes to the ledger, which includes the check prompt version 3); `tests/test_holdout.py` fails if
either changes. All use `cli:codex/gpt-6-luna`, `detect = auto`, model checks, 8 per request; `score.py`
adds each configuration's check models to `dependencies.trusted_models`.

| File | What |
| --- | --- |
| `primary.json` | two checks (`if_false`, `rests`) + tie-break (`reviewer`) |
| `alt_a_one_check.json` | (a) one check (`if_false`), no tie-break |
| `alt_b_second_model.json` | (b) the primary with the second check on `cli:claude` |
| `fallback_c_strict.json` | (c) all three framings must agree, the second on `cli:claude` |

L4 command lines (run by a fresh agent, from the repository root, in this order; each writes its
ledger row; never rerun a scored configuration):

```bash
PATH=$PWD/.venv/bin:$PATH PYTHONPATH=$PWD/src python evals/holdout/score.py evals/holdout/configs/primary.json --runs 3
PATH=$PWD/.venv/bin:$PATH PYTHONPATH=$PWD/src python evals/holdout/score.py evals/holdout/configs/alt_a_one_check.json --runs 3
PATH=$PWD/.venv/bin:$PATH PYTHONPATH=$PWD/src python evals/holdout/score.py evals/holdout/configs/alt_b_second_model.json --runs 3
# only if the primary fails a bar (section 6, "If the primary fails"):
PATH=$PWD/.venv/bin:$PATH PYTHONPATH=$PWD/src python evals/holdout/score.py evals/holdout/configs/fallback_c_strict.json --runs 3
```

Since the fast tier (section 6b) these lines score the fixed sample within 5 minutes; add `--full`
for the complete measurement the primary had.

## 6. L4 Evaluation once, and L5 the decision (pre-registered)

- **Primary configuration**, named now: two checks + tie-break, 8 per request, `detect = auto`.
  Alternatives, at most two, named now: (a) one check (`if_false`), (b) primary with a second model
  (if Q3). Holm correction across the two.
- **Runs**: each configuration three times fresh on natural + real documents; bars must hold for the
  worst run; CLI version and model id recorded (a change mid-sitting restarts the sitting).
- **Metrics** (cluster bootstrap by document, 10,000 draws; Wilson on pooled counts as a secondary
  column; per-document range and leave-one-document-out minimum): precision of links that cascade
  (strict = required only, lenient = required + acceptable); specificity on hard negatives;
  over-propagation with premises tried = gold premises ∪ premises of every capping link, per cap and per
  wrong link; missed-cap rate; review recall (share of gold caps that are capped or shown in "may rest on
  this"); `repeats` precision and a kind confusion matrix; direction errors; over-propagation after the
  automatic re-check on 10 sampled False premises per document; calls, cost and time per document.
- **Ship rule for the primary**: precision cluster lower bound ≥ 0.90 (if fewer than 150 verified links,
  point estimate ≥ 0.95 and lower bound ≥ 0.85); over-propagation point ≤ 0.05 and upper bound ≤ 0.10;
  specificity ≥ 0.90; no wrong `repeats`; missed-cap rate ≤ development value + 0.15; verified recall ≥
  0.30; link checks ≤ 25 % of a run's model calls (Q5).
- **An alternative replaces the primary** only if a paired cluster bootstrap of the missed-cap
  difference (same documents) has its 95 % bound on the right side of 0, it passes every bar and costs
  ≤ 2× the calls. Its numbers are labelled "selected on this set".
- **If the primary fails** (Q4): the cascade uses only person-confirmed links by default; the checks rank
  suggestions and fill "may rest on this".
- **L4 result (2026-12-08)**: the primary was scored once (3 runs, ledger `d93a792cc5da5ab4`, about
  10 hours) and **failed** 5 of 7 bars on the decision set (worst run): precision of cascading links
  0.50 strict [0.41, 0.60] and 0.54 lenient; over-propagation 0.43; verified recall 0.22; missed-cap
  rate 0.83; link checks 58 % of calls. Specificity 0.92 and "no wrong `repeats`" passed. The author
  stopped the alternatives for speed. **L5, as pre-registered**: the cascade now uses only
  person-confirmed links by default (`dependencies.auto_cascade = "confirmed"`); the checks rank
  suggestions and fill "may rest on this". Fallback (c) and alternative (b) are to be measured on the
  five-minute tier being built; a configuration that passes every bar there would still need a fresh
  set before it may cascade by default.
- **After L5**: cause analysis of errors (only now may anyone read per-link rows); the set is declared
  used and moves to development; any further tuning needs a new set.
- Per-genre and per-detector numbers are descriptive only (a few dozen links each).

## 6b. Fast tier and answer bank (2026-12-08)

The primary's full L4 scoring took about 10 hours: every candidate link and hard negative of 14
documents, two checks and a tie-break, three fresh runs, each `cli:codex` call its own process (20-30
s) with 4 in flight, and every run asked everything again. Evaluations now work differently:

- **Answer bank.** Every model answer an evaluation uses is stored once, under the exact request (model,
  framing or prompt text, inputs) and a **repeat index** (r0, r1, r2). A run looks every answer up
  first and asks only for missing ones. Re-scoring an unchanged configuration makes no call; a prompt
  change re-asks only that prompt; adding a tie-break asks only the tie-break items; a configuration
  that is a subset of another (alternative (a), one check, is the first check of the primary) is
  scored from the bank. Run-to-run variation (C5) comes from the repeat indices, each filled once,
  not from asking again every run. Link checks are banked per item (the check key: model, framing,
  prompt version, the exact rendered pair), so a sample, another batch size or another configuration
  reuses them; other evals bank per request (`TEXCLAIM_ANSWER_BANK`, read by the agent-CLI and
  LiteLLM verifiers only when set). The held-out bank is `~/texclaim-holdout/bank/answers.db`, written
  and read only by `score.py`; other banks are `evals/<eval>/results/bank/answers.db` (not committed).
- **Fast tier** (`score.py` default, `--fast`): a fixed stratified sample per decision document
  (natural and real): 4 required gold links, 2 acceptable gold links, 4 hard negatives and 2 wrong
  candidates of the free detectors, the first in the order of a hash of the two statements' texts,
  the document and the pool (rule version 1; never chosen by looking at answers; stress documents
  not sampled). About 120 items per repeat on 10 decision documents, 3 repeats, 12 calls in
  flight: about 100 calls cold, which fit 300 s at the measured 0.6-0.7 calls per second (p50 16-21
  s, p90 26 s per call, development set). A hard deadline (300 s) stops new calls 30 s before it and
  ends calls still running at it; the run is then reported incomplete with what was scored, and the
  next run continues from the bank. Warm (nothing new to ask): seconds.
- **What the fast tier measures**: the checks themselves on the sample (acceptance of required and
  acceptable gold links, specificity on hard negatives, rejection of wrong free-detector candidates,
  direction errors, an estimated precision over the free detectors' candidates), with document
  bootstrap and Wilson intervals. Per run, with about 40 required links, 20 acceptable, 40 negatives
  and 20 wrong candidates, the 95 % Wilson intervals are about ±0.15 on check recall (0.35-0.65 at
  0.5), 0.80-0.97 on specificity at 0.92, ±0.2 on the acceptable and wrong pools; pooled over the
  three repeats about half as wide (not independent: the same items). It does not run model links,
  the cascade metrics (precision of cascading links, over-propagation, missed caps) or the re-check:
  those need the full tier.
- **Full tier** (`--full`): today's complete measurement, now through the bank (the re-check's
  `texclaim check` requests too) and with 12 calls in flight and model links in parallel.
- **Ledger**: every scoring appends a row with mode (fast/full), sample hash, bank hits and misses and
  whether it was complete (a second table, added by `score.py` the first time). A second complete
  scoring of the same configuration (full) or configuration and sample (fast) is still refused unless
  `--burn`; an incomplete scoring may be continued (its answers are kept, nothing is re-drawn). The
  primary's full L4 row stays the reference. The frozen L4 configurations and `L4.sha256` are
  unchanged.

**How L4/L5 use it.** The L5 decision stands on the primary's full scoring (it failed; the cascade now
waits for a person). Fallback (c) and alternative (b) are measured first on the fast tier
(`score.py configs/fallback_c_strict.json`, `configs/alt_b_second_model.json`; about 5 minutes each
cold, their `cli:claude` checks being new). A configuration that looks able to pass the bars there
gets a full scoring, which reuses every banked answer; as section 6 says, it would still need a fresh
set before it cascades by default. `score.py --dev` runs the same tiers on the development papers
(its own folder, bank and ledger under `evals/holdout/results-dev/`, no refusal); `make eval-fast
MODEL=...` runs every evaluation's fast tier side by side within 300 s (see `evals/RESULTS.md`).

## 7. Order and size

L1 ∥ L2 → L3 (variation first) → L4 → L5. Sizes: L1 1.5–2 days; L2 4–6 days elapsed (≈ 45 agent
tasks, the quote-anchored scorer, the seal, full checks of the documents) plus the person's labelling
time (Q1); L3 4–6 days; L4 0.5–1 day; L5 0.5 day. Model runs use `cli:codex/gpt-6-luna` (Codex
subscription); never the Mac's local models or this PC's CPU.

## 8. What the reviews changed

- **Evaluation method**: natural/real/stress strata with stress excluded from the decision (the writer
  spec carried the development failures into the test); labelers from another model family, a person in
  the loop and real documents (model-written gold measuring a model checker); hard negatives and
  specificity (precision mostly reflected the detectors); cluster bootstrap and a corrected power
  statement (the ±0.03 was wrong: 97/100 gives [0.915, 0.990]); a named primary with paired comparisons
  and a recall floor (picking the best of five on the test set); written guidelines; agreement as
  positive F1, not κ on all pairs; missed caps weighted; `repeats` precision; three fresh runs with the
  worst run deciding; a real seal and a ledger.
- **Feasibility**: the `overstates_premise` hint is not fed into checks (it would change unit keys, break
  0-call re-runs and could oscillate); quote-anchored gold (Word has no lines); the eval tools no longer
  leak gold into the repo or the global cache; an encrypted seal; non-academic genres moved to a later
  tranche (profiles are not built, so they would score "unreachable"); variation first as the noise
  floor; a written tie-break rule scored on stored answers; `detect = auto`, a per-dependent cache and a
  budget for model links (one edit re-asked every batch, and model links ignored `max_usd`); prompt or
  default changes announced (re-checks are automatic); row links keep their kind and lose groups; Check
  links as a background job; verdict gold dropped.
- **Users**: "may rest on this" at the verdict (missed cascades were invisible); links the checks did not
  confirm shown with suggestions, not struck through (11 of 15 were correct); unmeasured models do not
  cascade verified links; tranche B kept for phase 29; over-propagation after automatic re-checks;
  side-dependent kind wording, a Reverse action, kind changes that do not confirm; a clearer Offline
  label about what leaves the computer; the profile changes what is shown, not what cascades.

## 9. The author's answers (2026-12-06)

1. **No person in the gold.** Labelled by models only; results are reported as "model gold". The
   real documents stay in the decision set. Writers, labelers and the adjudicator all use Gemini
   through `cli:agy` (different Gemini models per role), a family neither checker uses.
2. **Seal**: a folder outside the repo (`~/texclaim-holdout/`), never read by agents; only
   `evals/holdout/score.py` reads it, logging every run in `LEDGER.md` and refusing repeats. The repo
   holds only the manifest of hashes.
3. **Second model**: the second check uses `cli:claude` (alternative (b) in section 6 becomes the
   primary's second check if L3 shows it is more independent; otherwise it stays alternative (b)).
4. **If the primary fails**: agents decide instead of a person. The fallback (c) is a stricter agent
   check (all three framings agreeing, the second check on `cli:claude`); it is pre-registered and
   scored in the same L4 sitting, and if it passes, its verified links cascade. If it also fails, only
   person-confirmed links cascade, and the report says so. The check models are **configurable from the
   web app** (one model per check, so a stronger model can be chosen), added to L3; a model not on the
   measured list still only suggests (L1).
   L3–L5 run through without stopping (author's answer).
5. Cost ceiling 25 % of a run's calls and 6. `overstates_premise` as a note only: the proposed defaults.
