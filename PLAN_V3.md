# texclaim v3 plan (draft, waiting for the author's answers)

Status: approved 2026-12-06. The author chose:

- **Phases:** all of them (18-22).
- **Design direction:** "Reviewer's desk": warm paper surfaces, ink text, a red-pencil accent for
  problems, a serif for manuscript and quote text, a sans for the UI, and findings shown as margin
  notes.
- **Skill location:** committed in the project at `.claude/skills/interface-design`.
- **How to run:** run autonomously and push to main after each phase passes `make test lint` and
  `make e2e`. Live tests may use `anthropic/claude-haiku-5-5`, with a total spend under $2.

## Phase 18: UI redesign with interface-design (always included) (done)

Skill: [Dammyjay93/interface-design](https://github.com/Dammyjay93/interface-design). It is a
Claude Code skill for product UI: intent first, domain exploration, a named signature element,
a token system saved to `.interface-design/system.md`, and `/design-review` and `/design-deslop`
commands for audits.

Today the web app is the stock shadcn look: Inter, an indigo primary (`oklch(0.51 0.23 277)`),
`--surface`/`--muted` tokens and the same card everywhere. That is exactly the "defaults" the
skill tells you to avoid.

1. **Install the skill.** Where it goes is question 3.
2. **Write the brief and explore the domain.**
   - Who uses it: a researcher (or their supervisor) checking a manuscript before submission or a
     reply to reviewers. They have just finished writing and want to know which citations will
     embarrass them.
   - The main task: triage findings, then confirm each one against the source quote.
   - Domain: proofs, red pencil, margin notes, the reference list, the reviewer's report,
     citation keys, the evidence passage.
   - Signature element to look for: the *claim ↔ quote* pairing. Show the manuscript sentence and
     the source passage as a margin note with the verdict as a proofreader's mark.
3. **Build the token system.**
   - Type scale with a fixed ratio.
   - Surfaces and depth.
   - Verdict colors: supported, partial, contradicted, not found, uncheckable.
   - Light and dark modes.
   - Spacing on a 4 px grid.
   - Saved in `.interface-design/system.md` and `web/src/index.css`.
4. **Redesign screen by screen, one focal point each.**

   | Screen | Focal point |
   | --- | --- |
   | Home / projects | The last paper and its status |
   | Overview | How many findings need attention |
   | Findings | The claim ↔ quote reader |
   | Document | Inline marks |
   | Sources | The bibliography checks and the not-found works |
   | Graph | — |
   | Run | — |
   | Settings | Grouped by "model, sources, limits" |
   | Help | — |

5. **Fix the open cosmetic items.**
   - Graph labels overlap.
   - The header badge shows the `.env` model instead of the project's.
   - PDF-extraction artefacts appear in the evidence text.
6. **Audit and test.**
   - Run `/design-review` and `/design-deslop` on every screen.
   - Run the Playwright suite and take screenshots in light and dark, EN and ES.
   - Do one blind-agent usability round, as in phase 16.

## Phase 19 : bibliography checks v2 (done)

- **Crossref fallback** when OpenAlex has no record: today those entries end as
  `METADATA_UNVERIFIED`. Crossref also adds a second retraction signal (Retraction Watch data).
- **Preprint → published version:** "you cite the arXiv version; it was published in X (DOI)".
- **.bib hygiene:**
  - duplicate entries (same DOI or title under two keys)
  - entries that are never cited
  - required fields missing for the entry type
  - mixed capitalisation without braces
- **Corrected entry suggestion:** a downloadable `corrections.bib` with OpenAlex/Crossref values
  and a diff in the UI. The user's `.bib` is never edited.

## Phase 20 : review workflow (done)

- **Finding triage**, saved per project and kept across re-runs while the claim text is
  unchanged: open / accepted / dismissed / fixed, plus a note.
- **Compare runs:** what was fixed, what is new and what is still open since the last check.
- **Annotated PDF export:** the compiled PDF with margin notes at each finding, made as a copy.
  The manuscript is never touched.
- **Reviewer-reply mode:** check only the claims that changed between two versions of the paper.

## Phase 21 : accuracy measurement (done; local qwen result added when its CPU run ends)

- Build a synthetic gold set from the planted errors: the demo paper plus perturbations of the
  three examples. With it, `make eval` produces numbers without the author labelling 50 units.
  The author's own labels stay the release bar.
- Model comparison table (precision and recall of findings, cost, time), with these models:
  - `demo` (baseline)
  - `anthropic/claude-haiku-5-5`
  - `cli:claude`
  - `cli:codex`
  - a local qwen through llama.cpp

  Paid runs need the author's approval and a budget.

## Phase 22 : engineering (done)

- GitHub Actions: tests, lint, type-check and the e2e run on every push.
- Packaging: a PyPI release (`pipx install texclaim`) and a Docker image with pandoc, for
  `texclaim serve`.
- Commit `uv.lock` (or add it to `.gitignore`).
