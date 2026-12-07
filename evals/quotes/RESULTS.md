# Attributions and quotations evaluation (phase 28)

`python evals/quotes/run.py --model <model> [--label <name>]` (or `make eval-quotes MODEL=...`)
checks a copy of `examples/news_en` (the article plus the 12 paragraphs of `extra.html`). The
checks run against its folder `sources/`: an interview transcript (`.vtt`, two speakers), a press
conference transcript (five labels, one only "Speaker 3", one speaker in Spanish) and the
council's annual report, which the article also links to. The run is offline (no lookups) with
an isolated cache. The gold set (`gold.jsonl`) has 31 items:

- 17 attributions:
  - 7 to the report;
  - 7 to transcript speakers or a transcript;
  - 3 that nothing in the project matches (they should stay unresolved).
- 14 quotations.

Ten items carry a planted error:

- a misquote that changes the meaning (×2);
- a quote by the wrong speaker (×2);
- a partial quote out of context;
- an invented quote;
- a figure misattributed to the report;
- a figure misattributed to a speaker;
- a wrong figure "according to the annual report";
- the standfirst's "covers every district".

What is measured:

- **Attribution**: the source the attribution resolved to, or "unresolved" when nothing should
  match.
- **Quote status**: what the word-for-word alignment found. This is deterministic and uses no
  model.
- **Flagged offline**: of the 6 planted quotation errors, how many the alignment alone marks as
  not verbatim (wrong speaker, near match, out of context, not in the transcripts).
- **Decided in code**: verdicts given with no model call (verbatim, wrong speaker, unmapped
  label, not in the transcripts).
- **Verdicts**: the verdict of each item's check, scored for the 26 items that have a gold
  verdict. A planted error counts as caught when it is flagged (Contradicted, Partly or Not
  found).

## Results

| Run | Model | Attributions | Quote status | Planted quote errors flagged offline | Decided in code (right) | Verdicts | Reasons | Planted errors caught | False alarms | Calls | Time |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Offline (no model) | `demo` | 17/17 (1.00) | 14/14 | 6/6 | 9/9 | n/a (demo verdicts are made up) | n/a | n/a | n/a | 0 real | <1 min |
| 1, untuned, scored with the gold as first written | `cli:codex/gpt-6-luna` | 17/17 (1.00) | 14/14 | 6/6 | 9/9 | 25/26 | 25/26 | 9/9 | 1 | 57 | 44 min |
| 1, untuned, scored with the corrected gold (see below) | `cli:codex/gpt-6-luna` | 17/17 (1.00) | 14/14 | 6/6 | 9/9 | 26/26 | 26/26 | 10/10 | 0 | 57 | (same run) |

Run files:

- `results/2026-12-06-demo-offline-first.json`
- `results/2026-12-07-cli_codex_gpt-6-luna-run1.json`

**Gate.** Attribution accuracy is 1.00 (the gate asks for ≥ 0.9). The planted misquotes are
caught offline: the wrong speakers are decided in code with their time stamps (Becker at 00:02:09,
Reyes at 00:03:02). The misquotes and the out-of-context quote are marked by the alignment, with
a word diff ("We will [-not-] raise fares next year") or the full sentence ("Critics call it a
vanity project, but…"), before any model call.

### The one miss in run 1 was a gold error

Item `at01` is the standfirst statement "Ridership rose 120% in the first year, the council says,
and the scheme now covers every district." The gold said Partly supported (120% against about
122%) and did not account for its second half. The report says nine of eleven districts, and the
example's own README lists "covers every district" as Contradicted. The model answered
Contradicted, which is right. The gold was corrected after run 1 (`at01` is now Contradicted, a
planted error). No code changed, so there was **no run 2**: the second allowed run was not
needed.

### How the example was built

While the code was being written, its deterministic parts (detection, alignment, resolution)
were developed against the article's paragraphs. The 12 paragraphs of `extra.html` and their
gold were written afterwards. The first offline run on them is the row above, with no changes
made after it. Run 1 used that same code.

### What run 1 shows

- **Model decisions that went right:**
  - both misquotes → MISQUOTED;
  - the out-of-context partial quote → OUT_OF_CONTEXT;
  - the translated Ferrer quote → Supported;
  - the paraphrase of Ferrer's Spanish ("listening to the residents…") → Supported;
  - the figure misattributed to the report and the one misattributed to the mayor → Not found / MISATTRIBUTED;
  - the wrong pass-holder figure → Contradicted.
- `at05` ("Lucía Ferrer … said the same could happen here") has no gold verdict. The model
  answered MISATTRIBUTED, which is defensible: she never says it in the transcript.
- The model cost is $0: the calls went through a ChatGPT subscription (`cli:codex`).
