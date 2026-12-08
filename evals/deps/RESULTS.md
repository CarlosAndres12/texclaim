# Dependency links: results

Phase 24 (PLAN_V4 §4). Gold links for the four synthetic papers in `evals/papers/` are in
`evals/deps/<paper>.jsonl`: 64 required links (gnn_en 25, rl_en 14, vision_es 13, eficiencia_es 12)
and 91 more that are acceptable but not expected. Score with:

```bash
make eval-deps MODEL=cli:codex/gpt-6-luna              # check with internal checks on, then score
make eval-deps MODEL=cli:codex/gpt-6-luna ARGS=--llm   # also ask the model for links
python evals/deps/score.py --table                     # the table below
```

- **Precision**: the share of links found that match a gold link (required or acceptable).
- **Recall**: the share of required gold links found.
- Rejected links do not count. Active and suggested links are scored on their own and together.

## Table

| Model | Active precision | Active recall | Suggested precision | Suggested recall | All precision | All recall | Kind accuracy | Date |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `cli:codex/gpt-6-luna` (free detection, the default) | 0.84 (31/37) | 0.44 (28/64) | 0.98 (43/44) | 0.55 (35/64) | 0.91 (74/81) | 0.98 (63/64) | 1.00 (74/74) | 2026-12-06 |
| `cli:codex/gpt-6-luna` (blind checks, the default since this change; active includes unchecked `basis` links) | 0.95 (42/44) | 0.59 (38/64) | 0.95 (21/22) | 0.31 (20/64) | 0.95 (63/66) | 0.91 (58/64) | 0.95 (60/63) | 2026-12-06 |
| `cli:codex/gpt-6-luna` + model links (`dependencies.detect = llm`) | 0.77 (68/88) | 0.95 (61/64) | 0.89 (8/9) | 0.03 (2/64) | 0.78 (76/97) | 0.98 (63/64) | 0.89 (68/76) | 2026-12-06 |

The JSON files are in `evals/deps/results/`.

## Free detection, per paper

| Paper | Active P | Active R | All P | All R |
| --- | --- | --- | --- | --- |
| gnn_en | 0.93 (14/15) | 0.48 (12/25) | 0.94 (30/32) | 1.00 (25/25) |
| vision_es | 0.71 (5/7) | 0.38 (5/13) | 0.88 (15/17) | 1.00 (13/13) |
| rl_en | 0.71 (5/7) | 0.36 (5/14) | 0.88 (14/16) | 0.93 (13/14) |
| eficiencia_es | 0.88 (7/8) | 0.50 (6/12) | 0.94 (15/16) | 1.00 (12/12) |

By detector:
- **Evidence links** from the internal (@self) checks: 31 of 37 correct. They are active because
  Luna's measured verdict accuracy (0.92) is above the 0.85 bar.
- **Cue links**: 43 of 44 correct. They are always suggested.
- **Repeated sentences**: none of these papers repeats a sentence word for word.

## How to read it

- **The free detection is a good suggestion list.** It finds 63 of the 64 required links, and 91 %
  of what it proposes is right. Less than half of the required links are active, though. The rest
  wait for the author to confirm them, which takes one click in the "Relies on / Used by" panel.
- **The numbers are optimistic.** The filters that drop aims, future work and "see Section 3"
  pointers, and the table-row matching, were tuned on these same four papers. Before tuning, the
  same run scored active precision 0.69 (31/45) and all-link precision 0.79 with recall 0.86.
  A fresh paper will probably land between the two.
- **Model links** raise active recall from 0.44 to 0.95, for 9 extra model calls over the four
  papers (one call per eight statements, cached in the global cache). Precision falls to 0.77, and
  the links the model proposed on its own were right in only 18 of 32 cases. The 0.77 is below the
  0.85 bar used for evidence links. So model links are now **suggested** unless the project sets
  `dependencies.evidence_links = active`, and a model "repeats" is downgraded to "restates" when
  the two sentences differ in numbers, polarity or names.
- The model-links row was measured before that change, when model links were active. With the
  current code the same links would be suggested: precision and recall over all links stay the
  same, and the active row matches the free detection.
- Only `cli:codex/gpt-6-luna` was run, once, with internal checks on. No local model was used.

## Effect on the cascade (phase 25)

With these active links, marking a gold premise False caps 30 statements, 4 of them wrongly (13 %),
and misses 63 of the 80 caps the gold implies until the suggested links are confirmed. Details in
`evals/cascade/RESULTS.md`. With the blind link checks below: 49 capped, none wrongly, 35 missed.

## Blind link checks (after phase 25)

Automatic links now cascade only after independent blind checks by a model agree
(`src/texclaim/deps/verify.py`). Each check sees the two sentences labelled A and B, their section
titles and roles, and the sentence before and after each, never which detector proposed the link,
its kind, its reason or which sentence the detector took as the premise. The two default checks
are asked in different words (`if_false`: "if B were false, would A lose support?"; `rests`: "does
one rest on the other?") and see the sentences in opposite orders. A link is verified when both
say the same sentence rests on the other, in the detector's direction; its kind is the weaker
answer. Both "none": rejected by the checks. Anything else: suggested.

```bash
# ask once: every candidate of the four papers, all three framings (kept Luna checks in DIR)
python evals/deps/verify_eval.py collect --work DIR --model cli:codex/gpt-6-luna --batch 8 --llm
python evals/deps/verify_eval.py analyse [--free]        # every configuration, from the same answers
# the real pipeline with the default settings, then the usual scores
texclaim links detect DIR/<paper>   # for each paper (TEXCLAIM_MODEL=cli:codex/gpt-6-luna)
python evals/deps/score.py --reports DIR --label "blind checks"
python evals/cascade/overprop.py evals/deps/results/2026-12-06-cli_codex_gpt-6-luna-blind_checks.json
```

Model: `cli:codex/gpt-6-luna` (Codex subscription, no per-call cost), run on 2026-12-06 on the
kept states of the free-detection run above (same internal-check results, so the candidates are
the same links). No local model was used. Raw answers:
`results/2026-12-06-verify-p{1,2}-cli_codex_gpt-6-luna-b{1,8}.json`.

### The default, through the real pipeline

`texclaim links detect` on the four papers with the default settings (free detection, two checks,
8 links per request). Answers came from the collection's cache, so the run made 0 model calls,
and a second run made 0 calls too (142 cached checks each time).

| Links | Precision | Recall (of 64 required) |
| --- | --- | --- |
| Active before (detectors only, the table above) | 0.84 (31/37) | 0.44 (28/64) |
| Verified by the checks (what cascades now) | **1.00 (34/34)** | **0.47 (30/64)** |
| Active now, `basis` links included (they never cap and are not checked) | 0.95 (42/44) | 0.59 (38/64) |
| Suggested now | 0.95 (21/22) | 0.31 (20/64) |
| Rejected by the checks | 15 links, 11 of them in the gold | — |

The two wrong active links are `basis` links in vision_es (a contradicted statement and the
sentences its check quoted); they never cap anything. The 15 links the checks reject include 11
gold links (5 required): mostly a sentence that reports several table rows (the checks accept the
row of the model it is about and reject the others) and conclusions that overstate their results.
They stay visible behind the "rejected" toggle and can be confirmed with one click.

### Choosing the configuration

Candidates of the free detectors only (77 links; the default), prompt version 2. "Wrongly capped"
and "Missed" are the over-propagation measure of `evals/cascade/overprop.py` with verified links
in place of active ones (43 False premises, 80 caps implied by the gold).

| Checks | Links per request | Precision | Recall | Kind accuracy | Rejected (of them in gold) | Capped | Wrongly capped | Missed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| none (detectors' active links) | — | 0.88 (29/33) | 0.41 (26/64) | 0.90 | — | 38 | 4 (11 %) | 63 |
| `if_false` | 1 | 1.00 (52/52) | 0.73 (47/64) | 0.85 | 22 (17) | 80 | 0 | 13 |
| `if_false` | 8 | 0.98 (51/52) | 0.73 (47/64) | 0.90 | 23 (19) | 81 | 0 | 15 |
| `rests` | 1 | 0.97 (39/40) | 0.58 (37/64) | 0.90 | 26 (22) | 64 | 3 (5 %) | 28 |
| `rests` | 8 | 1.00 (40/40) | 0.56 (36/64) | 0.88 | 32 (27) | 61 | 0 | 28 |
| `reviewer` | 1 | 0.98 (45/46) | 0.66 (42/64) | 0.96 | 28 (24) | 71 | 3 (4 %) | 22 |
| `if_false` + `rests` (default) | 1 | 1.00 (30/30) | 0.45 (29/64) | 0.97 | 12 (8) | 47 | 0 | 37 |
| **`if_false` + `rests` (default)** | **8** | **1.00 (35/35)** | **0.48 (31/64)** | 0.91 | 17 (13) | 52 | **0** | 35 |
| `if_false` + `reviewer` | 1 | 1.00 (36/36) | 0.53 (34/64) | 0.97 | 15 (11) | 51 | 0 | 34 |
| `if_false` + `reviewer` | 8 | 1.00 (33/33) | 0.47 (30/64) | 0.97 | 14 (10) | 44 | 0 | 43 |
| all three | 1 | 1.00 (27/27) | 0.41 (26/64) | 1.00 | 12 (8) | 41 | 0 | 42 |
| all three | 8 | 1.00 (28/28) | 0.39 (25/64) | 0.96 | 14 (10) | 36 | 0 | 48 |

(The candidate rows here carry the kind the detectors gave after merging with model links, so the
"none" row differs slightly from the stored phase 24 run: 4 of 38 wrong instead of 4 of 30.)
Excluding checks answered with low confidence changed nothing: almost every answer was "high".

- **Batching does not hurt.** With two checks, 8 links per request was as precise as one link per
  request (35/35 against 30/30) with slightly better recall, for 7 times fewer calls (39 against
  279 calls for all three framings over the four papers). The items are numbered and the prompt
  says they are unrelated; the cache keeps one answer per link, not per batch.
- **The default is two checks, 8 links per request.** Every two-check configuration met precision
  ≥ 0.95 and over-propagation ≤ 5 %; `if_false` + `rests` with batches had the best recall among
  them that keeps the two checks in opposite orders.
- **One check (`if_false`) has much better recall (0.73) and met both bars on these papers.** It is
  available as `dependencies.verify_checks = 1`. It is not the default: a single check is not an
  independent agreement, single framings fell to 0.95-0.97 precision with up to 5 % wrong caps in
  some runs (`rests`, `reviewer`), and prompt version 2 was written after reading the version 1
  failures on these same papers (below), so its single-check numbers are the most optimistic.
- Three checks lose recall and gain nothing measurable.

### Per detector (default configuration, candidates of the free detectors)

| Detector | Candidates | Candidates in the gold | Active before | Verified precision | Verified recall |
| --- | --- | --- | --- | --- | --- |
| cue | 44 | 0.98 (43/44) | none (always suggested) | 1.00 (18/18) | 0.23 (15/64) |
| evidence quotes | 33 | 0.88 (29/33) | 0.88 (29/33) | 1.00 (17/17) | 0.25 (16/64) |
| duplicates | 0 | — | — | — | — |
| model links (`--llm`, all 79 candidates) | 79 | 0.82 (65/79) | — (suggested) | 1.00 (32/32) | 0.44 (28/64) |

A link found by two detectors counts for both. None of the four papers repeats a sentence word
for word, so duplicates are untested here (unit tests cover them). With model links as candidates
too (93 links), two checks in batches verify 37/37 correctly (recall 0.48) with no wrong cap; the
checks turn the model's proposals (0.82 right) into links precise enough to cascade.

### Prompt version 1 and what changed

Version 1 (`results/2026-12-06-verify-p1-*.json`) was just as precise but verified only 12 links
with two checks (recall 0.17 in batches, 0.12 one per request): the checks answered "none" when a
premise was one of several ("better on all three benchmarks" against one benchmark), when a
statement overstated its premise ("more than four points" against 2.5), and for a sentence
reporting one value of a table row; and they turned summary/body and sentence/table pairs the
wrong way round, so the two orders disagreed. Version 2 says that a premise may be one of
several, that a statement rests on what it was built from even when it gets it wrong, and that
summaries rest on the body and sentences on the table rows they report.

### Variation, prompt version 3 and a second model (2026-12-08, PLAN_LINKS L3)

Three fresh collections per prompt version on the same candidates (`--tag v2rN` / `v3rN`, result files
`2026-12-08-verify-p2-*` and `-p3-*`), and one with `cli:claude`. `python evals/deps/verify_eval.py
variation FILES...` prints the flip rate per framing and recall, precision, wrong verified links and
caps per run and rule. Summary (recall of verified links, three runs):

| Rule | Prompt 2 | Prompt 3 |
| --- | --- | --- |
| two checks | 0.39-0.48 | 0.53-0.64 |
| two checks + tie-break | 0.47-0.59 | 0.66-0.72 |
| one check | 0.73-0.75 | 0.70-0.81 |
| all three agree | 0.31-0.38 | 0.45-0.58 |

Precision stays 0.86-0.93; every wrong verified link with prompt 3 is a figure sentence and a figure
caption. `cli:claude` (prompt 3): two checks recall 0.98, precision 0.88, specificity 0.99; its errors
are correlated with Luna's (ratio about 4, bar 1.5). Details and decisions: PLAN_LINKS.md section 5.

### Caveats

- **Same papers as the tuning.** The detectors' filters (phase 24) and prompt version 2 were both
  written while looking at these four papers. The numbers above are therefore optimistic; a fresh
  paper is likely to show lower recall and possibly a precision below 1.00. A held-out set is
  phase 29's job (`evals/docs`).
- One model, one run each. The checks' answers vary between runs (one per request and 8 per
  request are, in effect, two runs of the same questions; their verified sets differ by a few
  links).
- Recall is still about half: most propagation needs the author to confirm suggestions, as before,
  but fewer of them (35 missed caps instead of 63).

