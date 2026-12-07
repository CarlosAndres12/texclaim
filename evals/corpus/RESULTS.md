# Folder-of-documents evaluation (phase 27)

`project/` is a Word compliance statement (44 statements) and a 40-file evidence folder built by
`build.py`; `gold.jsonl` gives each statement's expected verdict and the document(s) and passage
that settle it (every passage is checked against the extracted text at build time). 42 statements
have gold documents, 33 of them numeric; 2 are not in the folder (one only in a scanned PDF).

## Retrieval (no model)

`python evals/corpus/run.py recall` (a dry run: the real parsing, indexing and passage selection):

| | statements | recall@6 |
| --- | --- | --- |
| all with gold documents | 42 | **1.00** |
| numeric | 33 | **1.00** |

## Scale

`python evals/corpus/run.py scale` (generated txt/md/csv/json/html files, 20 CPUs, default workers):

| files | size | index | unchanged re-index | peak RSS | index size |
| --- | --- | --- | --- | --- | --- |
| 1,000 | 1.9 MB | 0.56 s | 0.023 s | 48 MB | 15 MB |
| 5,000 | 9.6 MB | 2.48 s | 0.115 s | 78 MB | 77 MB |

The unit test `test_scale_1000_files_and_unchanged_reindex` asserts the unchanged re-index is
near-instant. Real folders with PDFs and Word files read more slowly (pypdf, pandoc).

## End to end with `cli:codex/gpt-6-luna`

`python evals/corpus/run.py check --model cli:codex/gpt-6-luna` (90 model calls: 44 `@corpus` +
45 `@self` + screening off; Codex subscription, $0 billed; link checks off). Coverage: all 44
statements checked against the folder; 42 of 44 documents read (the scanned minutes and an image
are listed as unreadable).

| run | change before the run | accuracy | numeric | flag precision | flag recall | false alarms |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | — | 0.841 | 0.824 | 0.923 | 0.800 | 1 |
| 2 | prompt: another organisation's documents neither support nor contradict; a partly shown statement is partly supported; a stated rule needs no compliance proof; one breaking row contradicts "all" | 0.795 | 0.765 | 0.846 | 0.733 | 2 |
| 3 (**tuned on this folder**) | engine: `@corpus` partial verdicts are no longer coerced to Uncheckable (that rule is for `@self` body measurements); prompt: removed the "stated rule" sentence (it conflicts with the compliance obligation rule) | 0.932 | 0.941 | 0.882 | 1.000 | 2 |

Run 1 is the untuned number. Run 3's numbers were measured on the same folder the changes were
made for, so they are optimistic.

Run 3 errors: S13 (Supported → Partly: the model doubted "every quarter" from one quarterly
test), S32 (Supported → Partly: the compliance obligation rule asks for proof that a requirement
is met), S25 (Supported → Uncheckable: its quotes from the JSON firewall file were not verbatim,
so the verdict was withheld). Run 1 also took a decoy (another clinic's policy) as support for
S40, which run 3 no longer did.

Results: `results/2026-12-06-cli_codex_gpt-6-luna-run1.json`, `-run2.json`, and
`2026-12-06-cli_codex_gpt-6-luna.json` (run 3).

After 27b a `@self` Not found that a Supported (or Partly supported, or Contradicted) `@corpus`
check covers is no longer a finding (DECISIONS: "`@self` covered by an outside source"). The
numbers above score the `@corpus` verdicts only, so they are unchanged; the saved runs did not
record `@self` verdicts or findings, so the effect on this folder was not re-scored and no model
run was made. `check` now also reports `correct_with_a_finding` (before and after) and
`wrong_with_a_finding`, and takes `--label`.
