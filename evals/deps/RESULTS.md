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
`evals/cascade/RESULTS.md`.
