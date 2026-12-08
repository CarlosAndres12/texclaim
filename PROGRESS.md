# Progress

- [x] Phase 0: Scaffold and global install
- [x] Phase 1: Config, paths and database
- [x] Phase 2: LaTeX parsing
- [x] Phase 3: Bibliography, sources and global cache
- [x] Phase 4: Extraction and index
- [x] Phase 5: Verification engine
- [x] Phase 6: Incremental planning and resume
- [x] Phase 7: Reports, CLI polish, end-to-end
- [ ] Phase 8: Evaluation harness (needs the author)
  - [x] `evals/` runner, perturbation generator, metrics with Wilson intervals, `make eval` (built and tested offline)
  - [ ] The author labels at least 50 units from their own papers into `evals/gold/*.jsonl` (see `evals/gold/README.md`)
  - [ ] Gate: `make eval MODEL=<model>` writes a results file; record the numbers below and compare with the release bar
  - Results: _not run yet_ (end-to-end numbers on the example papers are in `evals/RESULTS.md`)

## Plan v2 (PLAN_WEB.md)

- [x] Phase 9: `.env` keys file; Markdown and Word manuscripts (pandoc shadow LaTeX, numeric and author-year reference lists)
- [x] Phase 10: claim length (`claim_scope` auto / sentence / two / paragraph)
- [x] Phase 11: internal claims and conclusions consistency (`@self` source, screening, self-quote rejection)
- [x] Phase 12: source downloads (`texclaim sources export`), report formats (HTML, Word)
- [x] Phase 12b: Asta / Semantic Scholar provider (MCP endpoint, batched, cached)
- [x] Phase 13: web backend (`texclaim serve`), demo verifier
- [x] Phase 14: React web app (EN/ES, light/dark), embedded PDF viewer with quote highlighting
- [x] Phase 14b: knowledge graph (entities, networkx, Sigma.js view, MCP server `texclaim mcp`)
- [x] Phase 15: examples (LaTeX, Spanish Markdown, Word) with expected findings
- [x] Phase 16: Playwright suite (`make e2e`, 8 tests) and blind-agent loop: 5 rounds by fresh agents that never saw the code; every blocker and major issue fixed (Word re-check, unsaved settings, overflow, PNG export, localization, verdict consistency, data-loss confirmation)
- [x] Phase 17: live pass on all three examples (`TEXCLAIM_LIVE_TESTS=1 pytest -m live -k examples`), ~$0.06 per pass with `anthropic/claude-haiku-5-5`; README and docs updated

## Plan v3 (PLAN_V3.md)

- [x] Phase 18: "Reviewer's desk" redesign with the interface-design skill (`.interface-design/system.md`)
- [x] Phase 19: bibliography checks v2: Crossref fallback, published preprints, duplicate keys, unprotected capitals, `texclaim_corrections.bib`
- [x] Phase 20: review workflow: triage with notes, changes since the last check, annotated PDF, `check --since`
- [x] Phase 21: end-to-end evaluation on the example papers (`make eval-papers`, `evals/RESULTS.md`)
- [x] Phase 22: CI (GitHub Actions, green), Docker image, release workflow (PyPI trusted publishing + GHCR, on `v*` tags), `uv.lock`

## Plan v4 (PLAN_V4.md)

- [x] Phase 23: claims and human verdicts (keys, re-anchoring, `texclaim verdict`, Claims tab)
- [x] Phase 24: dependency links (free detection, model links, human edits, `evals/deps`)
- [x] Phase 25: cascade (R1-R22: caps, context re-checks with free undo, offers, kinds, edited premises; `texclaim cascade explain|preview`, `texclaim kind`, `check --recheck cascaded`; what-if preview, hatched inherited verdicts with *Why?*, re-check offer; MCP `claim_status`; `evals/cascade` 8/8, over-propagation 4 of 30 caps wrong) and §15.1 (selective internal keys, `check --watch` and the web watch switch, stale marker)
- [x] Phase 26b: citations without a .bib (links, source footnotes, attributions), pinpoints, `check --against` and *Check everything against this document*, linked files and guarded web fetching, free document checks, Word copy with comments (`export --format docx-comments`), `examples/contract_en`
- [x] Phase 29: evaluation: `evals/docs` (186 statements over every non-academic kind), Luna vs `cli:claude` on every fast tier (`evals/compare.py`, `evals/RESULTS.md`), two fixes tuned on `evals/docs` (body facts not findings; "from X to Y" levels), blind usability round with UI and README fixes; bars: docs met after tuning, link precision and over-propagation missed (links wait for a person); tranche-B sealed documents pending
