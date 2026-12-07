# Calibration of the labelling procedure (before any held-out labelling)

`python evals/holdout/build.py calibrate --round 1` on two development papers (`gnn_en`,
`eficiencia_es`), with the frozen GUIDELINES.md (sha256 in `FROZEN.sha256`) and the frozen labeler
and adjudicator prompts. Labelers `gemini-4-neon-high` and `gemini-4-hydrogen-medium`, adjudicator
`gemini-4-hydrogen-high`, all through `agy` from empty folders; they never saw the development
gold. Labels: `calibration/round1/<paper>/{l1,l2,adj}.json`; numbers: `round1/results.json`.

Agreement is on directed links mapped from quote anchors to statements. "vs dev gold":
precision = links in the gold (required or acceptable) / links given; recall = required gold
links given / required gold links (the convention of `evals/deps`).

| Round 1 (2026-12-06) | gnn_en | eficiencia_es | Pooled |
| --- | --- | --- | --- |
| Positive agreement, labeler 1 vs labeler 2 (all links) | 0.96 (41 common; 44 and 41) | 0.95 (27; 30 and 27) | **0.96** |
| Same, required links only | 0.98 | 0.97 | — |
| Labeler 1 vs dev gold: precision / recall / F1 | 0.98 / 1.00 / 0.99 | 0.90 / 1.00 / 0.95 | 0.95 / 1.00 / 0.97 |
| Labeler 2 vs dev gold | 1.00 / 0.96 / 0.98 | 0.96 / 1.00 / 0.98 | 0.99 / 0.97 / 0.98 |
| Adjudicated vs dev gold | 0.98 / 1.00 / 0.99 | 0.90 / 1.00 / 0.95 | 0.95 / 1.00 / **0.97** |
| Quote ends that matched no statement | 0 | 0 | 0 |

The bar (≥ 0.75 between the labelers and for the adjudicated labels against the development
gold) was met in round 1, so the guideline was not revised. The
development papers are short and were written to be clear; agreement on the held-out documents
is reported separately (aggregate only) by `build.py gold`.

## Round 2: the lighter labeler 1 (roles v2)

`gemini-4-neon-high` spent its whole 65,536-token output on thinking for 6 of 7 full-size held-out
documents, so before any held-out label was used labeler 1 moved to `gemini-4-neon-medium`
(`specs.json` "changes"; the guideline and prompts are unchanged). Round 2 re-ran labeler 1 and the
adjudicator on the same two papers and reused the round-1 labeler-2 labels (same model, same
prompt). Labels: `calibration/round2/<paper>/{l1,l2,adj}.json`; numbers: `round2/results.json`.

| Round 2 (2026-12-06) | gnn_en | eficiencia_es | Pooled |
| --- | --- | --- | --- |
| Positive agreement, labeler 1 vs labeler 2 (all links) | 0.98 (41 common; 43 and 41) | 0.98 (27; 28 and 27) | **0.98** |
| Same, required links only | 0.98 | 0.97 | — |
| Labeler 1 vs dev gold: precision / recall / F1 | 0.98 / 1.00 / 0.99 | 0.96 / 1.00 / 0.98 | 0.97 / 1.00 / 0.99 |
| Labeler 2 vs dev gold | 1.00 / 0.96 / 0.98 | 0.96 / 1.00 / 0.98 | 0.99 / 0.97 / 0.98 |
| Adjudicated vs dev gold | 0.98 / 0.96 / 0.97 | 0.96 / 1.00 / 0.98 | 0.97 / 0.97 / **0.97** |
| Quote ends that matched no statement | 0 | 0 | 0 |

The bar is met with the lighter labeler, so the held-out set is labelled with roles v2.
