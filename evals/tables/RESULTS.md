# Table lookup evaluation (phase 27b)

`python evals/tables/run.py --model <model> [--label <name>]` checks a copy of
`examples/statistics_es` (the brief plus the 14 statements of `extra.md`) against its folder
`datos/` (INE-style CSV, XLSX, PC-Axis) and the brief's own Table 1. Profile statistics,
screening off, an isolated cache. 31 gold statements (`gold.jsonl`): 30 name the cells they
rest on, 1 has no data in any table; 9 carry a planted error (a misread value, a wrong
year-on-year change, a percent-for-points confusion, a wrong period, a wrong direction).

- **Right cell**: every gold cell is among the cells the lookup used for the statement.
- **Verdict**: the most severe verdict over the statement's checks against tables (`@corpus`,
  linked files, `@tab:1`). `@self` units, which check the statement against the rest of the
  brief, are not part of this measure (see "All units" below).
- **Decided in code**: a unit of the statement has origin `table` (the verdict came from the
  lookup, with no verdict call).

## Results

| Run | Model | Right cell | Verdicts | Decided in code (right) | Planted errors caught | False alarms on correct | All units | Calls |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1, untuned | `cli:codex/gpt-6-luna` | 18/30 | 12/31 (scored over all units) | 20/31 (90 %) | 9/9 | 2 | 12/31 | 84 |
| 2, **tuned on this example** | `cli:codex/gpt-6-luna` | 25/30 | 31/31 | 25/31 (100 %) | 9/9 | 0 | 12/31 | 77 |
| Replay of run 2's extractions with the final code (no model call) | — | 30/30 | — | 30/30 (100 %) | 9/9 | 0 | — | 0 |
| demo (regular-expression extraction, **tuned on this example**) | `demo` | 30/30 | 30/31 | 30/31 (100 %) | 9/9 | 0 | 23/31 (demo verdicts are made up) | 0 |

Run files: `results/2026-12-06-cli_codex_gpt-6-luna-run1.json`,
`results/2026-12-06-cli_codex_gpt-6-luna-run2-tuned.json`, `results/2026-12-06-demo.json`.

### Run 1 (untuned)

Run 1's scorer took the most severe verdict over **all** units of a statement, including the
`@self` units (the statement against the rest of the brief). Those were mostly Not found for
correct statements: 15 of the 19 wrong verdicts are `SUPPORTED -> NOT_FOUND`. The table checks
themselves decided 20 statements in code, 18 of them right (90 %); the 2 wrong ones were
lookups that matched a base period equal to the figure's own period. Run 1 did not record the
extractions, so its misses could only be diagnosed from the code.

### Changes between run 1 and run 2

1. Lookup: a change's two periods are put at the same grain ("cuarto trimestre de 2024" against
   "2023" means 2023Q4); a base period that names no period ("el año anterior") falls back to
   the default (same period a year earlier).
2. Extraction prompt (`EXTRACT_VERSION` 1.2): one sentence on gaps between groups or places
   ("brecha de género" = women against men) and on "en el último año" (period and base null).
3. Scorer: `@self` units left out of the verdict (they do not check against tables; the
   all-units number is still reported), and per-unit details (extraction, lookup status) saved.

### After run 2 (not re-run with the model; the two-run limit was reached)

Run 2's 5 lookup misses were all changes the model gave with the base period copied as the
figure's own period ("aumentó en 25.738 personas entre 2023 y 2024": period 2023, base 2023), a
gap given as two groups in the base, and a population figure matched to the employment table
through its source note ("Encuesta de Población Activa"). Fixes, checked only by replaying the
recorded run-2 extractions through the lookup (30/30 cells, 30/30 code verdicts):

4. A base period equal to the figure's period leaves the figure's period unknown; a change with
   an unknown period takes the latest period of the best-matching table (never another table's).
5. A base with two groups and a figure with none: the first group against the second.
6. Source and note lines ("Fuente:", "Source:", "Nota:") no longer count as the table's own
   words when matching an indicator.

### All units

With `@self` units included, run 2 has 12/31 statements whose most severe verdict is the
expected one: the brief's statements are not stated elsewhere in the brief, so its own
consistency checks often come back Not found or Can't tell. This is phase 26a behaviour
(statistics profile, internal checks), not the table lookup; it is listed as a follow-up.
