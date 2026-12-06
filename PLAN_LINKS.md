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
- **After L5**: cause analysis of errors (only now may anyone read per-link rows); the set is declared
  used and moves to development; any further tuning needs a new set.
- Per-genre and per-detector numbers are descriptive only (a few dozen links each).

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
