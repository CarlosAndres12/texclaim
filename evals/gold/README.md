# Gold set

Put your labeled units in `evals/gold/*.jsonl` (one JSON object per line; lines starting with `#`
and files named `example*` are skipped). You need at least 50 units from your own papers to meet
the v1 gate. Do not commit copyrighted PDFs: reference them by path and keep them outside git
(add them to `.gitignore`), or paste the relevant source text into `source_text`.

```json
{"id": "p1-017", "claim": "Chen et al. [@chen2023] reach 94.2% top-1 accuracy without pretraining.",
 "key": "chen2023", "source_pdf": "pdfs/chen2023.pdf", "label": "CONTRADICTED",
 "postnote": "Table 3", "notes": "94.2% needs JFT-300M"}
```

Fields: `id`, `claim` (sentence text, citations as `[@key]`), `key`, `label` (`SUPPORTED`,
`PARTIALLY_SUPPORTED`, `CONTRADICTED`, `NOT_FOUND`, `UNCHECKABLE`), and one of `source_pdf`
(relative to this folder) or `source_text`. Optional: `source_id` (shared by units citing the same
source), `prenote`, `postnote`, `cite_command`, `attributed_span`, `section`, `context`,
`scope: "abstract"` (to evaluate at abstract scope), `source_language`.

Labeling rules: label what the *source* says about the *attributed* claim. Use `NOT_FOUND` only
when the whole paper does not address the claim. Mix verdicts: aim for at least 10 units each of
`SUPPORTED` and `CONTRADICTED`/`PARTIALLY_SUPPORTED`, because precision on a verdict needs both.

Then run `make eval MODEL=<model>` (add `ARGS="--perturb"` for synthetic perturbations of your
`SUPPORTED` units: changed numbers, flipped comparatives, dropped qualifiers, widened scope, swapped
keys). Results land in `evals/results/<date>-<model>.json`; copy the headline numbers into
`PROGRESS.md`. The v1 release bar is `CONTRADICTED` precision >= 0.8 and a false-alarm rate on
supported units <= 10%; the numbers are recorded either way.

## End-to-end check on the example papers

`make eval-papers MODEL=<model>` runs the whole pipeline (parsing, source download, evidence,
verification) on `examples/latex`, `examples/markdown` and `examples/demo_atencion`. Then it runs
a copy of each with planted errors (changed numbers and reversed statements). The expected
verdicts are in `evals/papers_gold.jsonl`: 36 labelled checks from the examples' README tables
plus 13 planted errors. It reports findings precision and recall, the false-alarm rate on correct
statements and verdict accuracy, each with a 95% Wilson interval, plus cost, model calls and time.
`make eval-table` writes the comparison of every model run so far to `evals/RESULTS.md`.

The set is small and the cited papers are famous, so a model may know them from training. Use it
to compare models and catch regressions; it does not replace labels from your own papers.

## Synthetic papers (`evals/papers/`)

`make eval-synthetic MODEL=<model>` (or `python evals/papers.py --set synthetic`) runs four
fictional manuscripts written for this evaluation, in the same way:

| Folder | Format | Topic | Labelled checks | Planted errors |
| --- | --- | --- | --- | --- |
| `gnn_en` | LaTeX, English | graph neural networks | 27 | 6 |
| `vision_es` | Markdown, Spanish | vision transformers on satellite images | 25 | 6 |
| `rl_en` | Markdown, English | reinforcement learning for robots | 25 | 6 |
| `eficiencia_es` | LaTeX, Spanish | parameter-efficient fine-tuning | 27 | 6 |

Each folder's `gold.jsonl` has the same fields as `papers_gold.jsonl`, plus `evidence` (the
passage of the cited paper that decides the label) and `why`. Every cited claim was checked
against the arXiv text of the cited paper. The set covers every verdict: 45 supported,
24 contradicted, 12 partially supported, 7 not found and 16 uncheckable. Each paper has four kinds
of uncheckable claim: a key missing from the `.bib`, an invented reference, a paywalled paper whose
abstract cannot settle the claim, and a plan for future work. The results report verdict accuracy
for each intended verdict under `by_verdict`.

The paywalled-source labels depend on what texclaim can download: if some source finds the full
text, the claim gets a real verdict instead of UNCHECKABLE. `tests/test_evals.py` checks that every
label is a unit texclaim checks and that every planted error applies.

For a model on a local OpenAI-compatible server (oMLX, LM Studio, vLLM, llama.cpp), send several
requests at once and give each one room for the 60k-token evidence budget, for example:

```bash
LLAMACPP_API_BASE=http://<host>:8000/v1 LLAMACPP_PARALLEL=4 LLAMACPP_CONTEXT=262144 \
  make eval-synthetic MODEL=llamacpp/<model>
```

texclaim divides the context among the parallel requests (here 65,536 tokens each). With a thinking
model most of the time goes to thinking (about 2,000 tokens per claim).
