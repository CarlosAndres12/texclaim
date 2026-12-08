# Non-academic documents (phase 29)

`python evals/docs/run.py --model M` (also the `docs` tier of `make eval-fast`) checks every kind
of document texclaim handles outside academic papers and scores each statement on what a reader
is shown (an open finding or not, and its verdict). See the docstring of `run.py` for the exact
rules. 186 statements, 55 of them errors:

| Part | Document | Statements (errors) | Gold |
| --- | --- | --- | --- |
| policy | `examples/policy_en`, plain-text data retention policy, compliance profile | 19 (2) | `gold.jsonl`, every statement |
| contract | `examples/contract_en`, Word memo `--against` the contract PDF, contract profile | 15 (5) | `gold.jsonl` |
| multi | `examples/multi_en`, four Markdown pages, `--all` | 20 (4) | `gold.jsonl`; 3 statements on the correct side of a contradiction between pages are scored in neither direction |
| memo | `memo_en/annual_review.txt`, plain-text annual review, report profile (written for this evaluation) | 18 (5) | `gold.jsonl` |
| nota | `nota_es/nota.pdf` (from `nota.md`), Spanish PDF brief against the INE-style tables of `examples/statistics_es/datos`, statistics profile (written for this evaluation) | 13 (4) | `gold.jsonl`, values checked against the tables by hand |
| folder | the Word compliance statement and 40-file folder of `evals/corpus` | 44 (15) | `evals/corpus/gold.jsonl` |
| tables | the Spanish statistics brief of `evals/tables` | 31 (10) | `evals/tables/gold.jsonl` |
| quotes | the HTML news article with transcripts of `evals/quotes` (verdict items) | 26 (10) | `evals/quotes/gold.jsonl` |

The plan's bar (PLAN_V4 section 9): findings precision ≥ 0.8 and false alarms ≤ 10 %.

## Runs (2026-12-08)

Fast tier, which here is the whole set. Every run stayed under 300 s.

| Run | Model | Code | Wall time | Model calls | Precision | Recall | False alarms | Verdict accuracy |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 (cold) | `cli:codex/gpt-6-luna` | as merged | 285 s, incomplete | 272 | - | - | - | - |
| untuned | `cli:codex/gpt-6-luna` | as merged, every answer from the bank | 12 s | 2 | 0.64 (52/81; 0.53-0.74) | 0.95 (52/55) | 0.23 (29/127; 0.16-0.31) | 0.81 (151/186) |
| 2, 3 | `cli:codex/gpt-6-luna` | fixes 1-2 below | 271 s, 64 s | 12 + rest of the folder part | | | | |
| **tuned on this set** | `cli:codex/gpt-6-luna` | fixes 1-2 | 2 s (warm) | 0 | **0.88** (52/59; 0.78-0.94) | 0.95 (52/55; 0.85-0.98) | **0.06** (7/127; 0.03-0.11) | 0.94 (174/186; 0.89-0.96) |
| **tuned on this set** | `cli:claude` | fixes 1-2 | 292 s + 254 s cold (inside `make eval-fast`), 2 s warm | 389 in all | **0.83** (55/66; 0.73-0.90) | 1.00 (55/55; 0.94-1.00) | **0.09** (11/127; 0.05-0.15) | 0.94 (174/186; 0.89-0.96) |

The untuned Luna row misses both bars; after the two fixes both models meet them on their point
estimates. The fixes were found on this set and re-measured on it, so the tuned numbers are
optimistic; `cli:claude` was only run after the fixes. The lower ends of the precision intervals
(0.78 and 0.73) and the upper end of Claude's false-alarm interval (0.15) are outside the bar:
the set is too small to show the bar is met with confidence.

## Fixes (one round, each re-measured on this set)

1. **Body facts of non-academic documents are not findings** (the open item from the multi-document
   eval). Models answered the document's own check (`@self`) of a fact the body states once
   ("The Trust employs 820 staff", a policy clause, a figure in a memo's body) with Not found
   ("no independent support"), although prompt rule 10 asks for Can't tell. In the untuned run
   that flagged 10 of 17 correct policy statements, 7 of 13 memo statements and 6 of 12 web-page
   statements. The engine now turns a model's `@self` Not found with reason
   `INSUFFICIENT_EVIDENCE` into Can't tell for body statements (no summary or conclusion role)
   outside the academic profile, as it already did for Partly supported, and a coerced unit is
   not marked "needs review". Summaries, key findings and conclusions are still checked against
   the body, and Contradicted stays a finding. Academic papers are unchanged. Effect: precision
   0.64 → 0.88, false alarms 0.23 → 0.06 (Luna).
2. **"From X to Y" in tables**: "bajó del 10,53 % al 9,48 %" was extracted as a change of 9,48 and
   compared with the relative change (−9,97 %), so a correct statement was Contradicted in code.
   The lookup now reads the end value of "del X al Y" / "from X to Y" as a level. Effect: `nota`
   false alarms 2/9 → 1/9 (Luna).

Scoring fixes (not tuning): the folder part now also scores the check against the document an
"according to X" resolves to (`@att-…`, phase 28), which replaces `@corpus`; S01 was unscored
before. A free document check (`ARITHMETIC_MISMATCH` …) at a statement's line counts as shown.

## Per part (tuned)

| Model | Part | Statements | Findings precision | Findings recall | False alarms | Verdict accuracy |
| --- | --- | --- | --- | --- | --- | --- |
| `cli:codex/gpt-6-luna` | policy | 19 | 0.67 (2/3; 0.21-0.94) | 1.00 (2/2; 0.34-1.00) | 0.06 (1/17; 0.01-0.27) | 0.95 (18/19; 0.75-0.99) |
| `cli:codex/gpt-6-luna` | contract | 15 | 1.00 (5/5; 0.57-1.00) | 1.00 (5/5; 0.57-1.00) | 0.00 (0/10; 0.00-0.28) | 1.00 (15/15; 0.80-1.00) |
| `cli:codex/gpt-6-luna` | multi | 20 | 1.00 (4/4; 0.51-1.00) | 1.00 (4/4; 0.51-1.00) | 0.00 (0/12; 0.00-0.24) | 0.95 (19/20; 0.76-0.99) |
| `cli:codex/gpt-6-luna` | memo | 18 | 0.67 (2/3; 0.21-0.94) | 0.40 (2/5; 0.12-0.77) | 0.08 (1/13; 0.01-0.33) | 0.78 (14/18; 0.55-0.91) |
| `cli:codex/gpt-6-luna` | nota | 13 | 0.80 (4/5; 0.38-0.96) | 1.00 (4/4; 0.51-1.00) | 0.11 (1/9; 0.02-0.43) | 0.92 (12/13; 0.67-0.99) |
| `cli:codex/gpt-6-luna` | folder | 44 | 0.79 (15/19; 0.57-0.92) | 1.00 (15/15; 0.80-1.00) | 0.14 (4/29; 0.06-0.31) | 0.89 (39/44; 0.76-0.95) |
| `cli:codex/gpt-6-luna` | tables | 31 | 1.00 (10/10; 0.72-1.00) | 1.00 (10/10; 0.72-1.00) | 0.00 (0/21; 0.00-0.15) | 1.00 (31/31; 0.89-1.00) |
| `cli:codex/gpt-6-luna` | quotes | 26 | 1.00 (10/10; 0.72-1.00) | 1.00 (10/10; 0.72-1.00) | 0.00 (0/16; 0.00-0.19) | 1.00 (26/26; 0.87-1.00) |
| `cli:claude` | policy | 19 | 0.50 (2/4; 0.15-0.85) | 1.00 (2/2; 0.34-1.00) | 0.12 (2/17; 0.03-0.34) | 0.89 (17/19; 0.69-0.97) |
| `cli:claude` | contract | 15 | 0.83 (5/6; 0.44-0.97) | 1.00 (5/5; 0.57-1.00) | 0.10 (1/10; 0.02-0.40) | 0.93 (14/15; 0.70-0.99) |
| `cli:claude` | multi | 20 | 1.00 (4/4; 0.51-1.00) | 1.00 (4/4; 0.51-1.00) | 0.00 (0/12; 0.00-0.24) | 0.95 (19/20; 0.76-0.99) |
| `cli:claude` | memo | 18 | 0.83 (5/6; 0.44-0.97) | 1.00 (5/5; 0.57-1.00) | 0.08 (1/13; 0.01-0.33) | 0.94 (17/18; 0.74-0.99) |
| `cli:claude` | nota | 13 | 0.67 (4/6; 0.30-0.90) | 1.00 (4/4; 0.51-1.00) | 0.22 (2/9; 0.06-0.55) | 0.85 (11/13; 0.58-0.96) |
| `cli:claude` | folder | 44 | 0.79 (15/19; 0.57-0.92) | 1.00 (15/15; 0.80-1.00) | 0.14 (4/29; 0.06-0.31) | 0.91 (40/44; 0.79-0.96) |
| `cli:claude` | tables | 31 | 1.00 (10/10; 0.72-1.00) | 1.00 (10/10; 0.72-1.00) | 0.00 (0/21; 0.00-0.15) | 1.00 (31/31; 0.89-1.00) |
| `cli:claude` | quotes | 26 | 0.91 (10/11; 0.62-0.98) | 1.00 (10/10; 0.72-1.00) | 0.06 (1/16; 0.01-0.28) | 0.96 (25/26; 0.81-0.99) |

## What is still wrong (tuned, Luna)

- Missed errors (memo): "Loans of e-books more than doubled" (+88 %) and "Every branch recorded
  more visits" (only group averages) were Supported; the arithmetic slip "£3.9 million + £1.1
  million, together £5.4 million" was Can't tell, and the free `ARITHMETIC_MISMATCH` check did not
  fire on it (it checks a stated change against its two values, never a sum; not changed here).
  `cli:claude` caught all three.
- False alarms: the policy summary "Invoices are kept for seven years, as tax law requires" is
  Partly true for both models (the body never mentions tax law; the README calls it Compliant, the
  gold keeps that label); the recommendation "Open the remaining two branches on Sundays" is
  Partly supported (a plan); "the unemployment rate fell in every region" is Partly supported
  against the folder (the six passages per statement do not hold all the regions); four folder
  statements (S01, S22, S25, S28) as in `evals/corpus/RESULTS.md`.
- Statements on the correct side of a contradiction between pages (`about-us` 1.2 million, the
  annual report's 21 % leakage and its Finances costs) get a contradiction finding: correct
  behaviour (a person decides which page is wrong), scored in neither direction.
