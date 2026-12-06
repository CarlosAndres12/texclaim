# Cascade evaluation (phase 25)

`make eval-cascade` runs both parts below. Neither calls a model.

## Gold scenarios

`evals/cascade/scenarios/*.json` hold the worked examples of PLAN_V4 §5.1 and the rules R15 and
R22. Each one has claims, their check results, gold links and a sequence of steps: set or clear a
person's verdict, then run re-checks under the context of that moment. After every step it compares
the effective verdicts, their sources, notes, causes, roots and the offered re-checks.

| Scenario | What it covers (PLAN_V4 §5.1 row) |
| --- | --- |
| 01_propmix | A false result, a re-check that finds other support, free undo (#1-#3) |
| 02_human_first | The author marks L88 True first, then L52 False (#4) |
| 03_any_group | Backups tested in Q1 or Q3: one group of alternatives (#5) |
| 04_shield | A cited source that supports the whole sentence shields it; a pointer does not (#6) |
| 05_policy | A contradicted figure, a saving derived from it, a summary repeating it (#7) |
| 06_restatement | A summary that repeats a body figure is contradicted by its own source (#8) |
| 07_cycle | A cycle made by hand, resting on a false premise (#10) |
| 08_basis_and_kinds | Counter-evidence that changed; claims resting on an assumption (R15, R22) |

Row #9 (a dismissal changes nothing) is `test_dismissing_a_finding_changes_no_cascade` in
`tests/test_cascade_check.py`, since it needs the review store.

Result: **8/8 pass** (also run by `make test` through `tests/test_cascade.py`, with 39 rule tests
and 7 Hypothesis properties: pure, order-independent, monotone in verdicts and links, removing an
input restores the output, never above the plain check without a person, contexts terminate and
undo is free).

## Over-propagation on the dependency-link eval

`evals/cascade/overprop.py` uses the links stored by the 2026-12-06 `cli:codex/gpt-6-luna` run of
`evals/deps` (free detection, internal checks on; no new run) and the gold links in
`evals/deps/*.jsonl`. For each statement that is a premise in the gold links, a person marks it
False. Every other statement keeps a supported verdict, so only the cascade changes anything.

- **Wrongly capped:** statements that the detected links cap, but that no chain of gold links of
  a capping kind (required or acceptable) connects to the False premise.
- **Missed:** statements that a chain of required gold links of a capping kind connects to the
  premise, but that the detected links do not cap.

| Links that cascade | False premises tried | Statements capped | Wrongly capped | Missed (of what gold caps) |
| --- | --- | --- | --- | --- |
| Active only (the default) | 43 | 30 | **4 (13 %)** | 63 of 80 |
| Active + every suggested link confirmed | 43 | 123 | 14 (11 %) | 0 of 80 |

Per paper (active links): gnn_en 1 of 13 wrong, vision_es 0 of 4, rl_en 2 of 7, eficiencia_es 1 of 6.


### With blind link checks (the default since this change)

Same measure, with the links of the default pipeline: automatic links are active only when two
blind checks by `cli:codex/gpt-6-luna` agree (`evals/deps/RESULTS.md`, "Blind link checks";
`results/2026-12-06-cli_codex_gpt-6-luna-blind_checks.json`).

| Links that cascade | False premises tried | Statements capped | Wrongly capped | Missed (of what gold caps) |
| --- | --- | --- | --- | --- |
| Active before the checks | 43 | 30 | 4 (13 %) | 63 of 80 |
| **Verified by two checks (the default)** | 43 | 49 | **0 (0 %)** | **35 of 80** |
| Verified + every suggested link confirmed | 43 | 85 | 0 (0 %) | 6 of 80 |

Per paper (verified links): gnn_en 0 of 9 wrong, vision_es 0 of 17, rl_en 0 of 10, eficiencia_es
0 of 13. The target of PLAN_V4 §9 (over-propagation ≤ 5 %) is met, and more of the propagation the
gold implies happens without the author: 45 of 80 caps instead of 17. Links rejected by the checks
no longer cascade even when confirmed suggestions would have carried them, which is why the last
row has no wrong cap either (before: 14 of 123).

The same caveat applies: the detectors' filters and the checks' prompt were tuned on these four
papers, so a fresh paper will probably do worse.

### How to read it

- **Active links rarely spread a wrong verdict.** 4 of the 30 caps are wrong. Each comes from a
  wrong active link (6 of the 37 active links are wrong: precision 0.84). For example, in rl_en a
  wrong link 46 → 47 also caps sentence 8, which correctly restates 46. All four show the wrong
  link in their *Why?* chain, and rejecting that link removes them. A cap is never stronger than *Not supported*
  unless a statement is a word-for-word copy, so a wrong cap does not mark a claim *False*.
- **Active links miss most of the propagation.** 63 of the 80 caps the gold implies need a
  suggested link, mostly cue links (abstract and conclusions restating results). Confirming the
  suggestions gives full recall at 11 % wrong. That is why suggested links are shown with one-click
  confirm, and never cascade by themselves.
- The measure assumes every other statement is supported. Real checks already flag some dependents
  on their own, so a real paper shows fewer changes than this.
- The numbers inherit the optimism of the link eval: the link filters were tuned on these four
  papers.
