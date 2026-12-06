# Design System: texclaim, "Reviewer's desk"

Chosen by the author on 2026-12-06. Read this before changing anything in `web/`.

## Direction

**Who uses it:** a researcher, or their supervisor, the week before submission or a reply to
reviewers. They have just finished writing and want to know which statements will embarrass them.

**The task:** triage what the checker flagged, then confirm each finding against the source passage.

**The feel:** a proof on a desk, marked up by a careful colleague. Calm paper, ink, and one red
pencil that appears only where something is wrong.

**The vocabulary:**
- galley proof
- the margin
- the proofreader's marks (✓ ≈ ✗ ? –)
- the highlighter on the source quote
- the reference list
- the reviewer's report

**Signature:** the *margin note*. A claim is set in the manuscript serif, with a 2 px rule in the
verdict colour in its left margin and the verdict written as a proofreader's mark (`VerdictMark`).
It appears in:
- the Overview top findings
- the Findings list (selected row) and detail
- the Document gutter and side panel
- the project cards (verdict bar)
- the verdict legends

**Defaults rejected:**

| Default | Replaced by |
| --- | --- |
| Inter | IBM Plex Sans for the interface and Source Serif 4 for manuscript text |
| An indigo brand colour | Ink for actions and red pencil for problems only |
| Four identical stat cards | One focal sentence ("10 findings need your attention") and a ruled ledger |
| Pill tabs | Underlined section tabs, like the headings of a report |

## Tokens (`web/src/index.css`)

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| `--background` | `#f6f2e8` desk | `#14130f` | Page |
| `--card` | `#fffdf8` sheet | `#1c1a15` | Panels |
| `--well` | `#f0ebdf` | `#11100c` | Inputs, code, quiet panels (inset, darker) |
| `--foreground` | `#1d1b16` ink | `#ebe5d5` | Text and primary actions |
| `--ink-2` | `#4a463c` | `#c4bda9` | Supporting text |
| `--muted-foreground` | `#776f5f` | `#958e7b` | Metadata |
| `--faint` | `#a8a08d` | `#6b6556` | Placeholders, line numbers |
| `--pencil` | `#b3261e` | `#e2675b` | The only accent: contradicted, finding counts, destructive |
| `--marker` | `#f2dd7a` | yellow at 30 % | Highlighter on evidence quotes and in the PDF |
| `--border` | ink at 12 % | paper at 10 % | Hairline rules |
| Verdicts | supported `#2f6b45` green ink, partial `#a3660f` ochre, contradicted = pencil, not found `#5b4f91` violet ink, uncheckable `#8a8371` graphite | Lighter equivalents | Always via `VERDICT_COLOR` / `VerdictMark` |

Canvas and WebGL colours (the graph and its PNG export) live in `VERDICT_HEX` and `KIND_HEX`. Keep
them in the same ink family.

## Type

- **UI:** IBM Plex Sans Variable. 14 px body, 13 px dense rows, 12 px metadata, and 11 px
  uppercase labels with 0.06 em tracking.
- **Serif:** Source Serif 4 (optical sizes). Used for:
  - page and project titles: 28 px, 600, −0.015 em
  - section titles: 17 px
  - claims: 15–20 px
  - evidence quotes: italic
  - big numbers: 56 px focal figure, 20–28 px ledger
- **Mono:** IBM Plex Mono, only for bib keys, `file:line` and paths.
- **Hierarchy:** comes from weight and colour (ink → ink-2 → muted → faint) before size.
- **Numbers:** dynamic numbers use `tabular-nums`.

## Space, depth and shape

- **Spacing:** 4 px base. Panels pad 20–24 px. Dense lists use 12–16 px rows divided by hairlines.
  Sections sit 32 px apart.
- **Depth:** borders and surface shifts only. Sheets on the desk have a hairline border and no
  shadow. Only floating layers (menus, selects, dialogs, tooltips) cast `shadow-lift`.
- **Radius:**

  | Size | Use |
  | --- | --- |
  | 2 px | Marks, badges |
  | 4 px | Controls |
  | 6 px | Panels |
  | 10 px | Dialogs |

- **Motion:** 150 ms, ease-out `cubic-bezier(0.23,1,0.32,1)`. Buttons press to 0.98. Respect
  reduced motion.

## Patterns

- **Primary button:** 36 px high, ink background, paper text, 4 px radius, 14 px/500. The "Check
  now" button is the only primary action in the project header.
- **Outline button:** a sheet background with an input-strength border.
- **Tabs:** text with a 2 px ink underline on the active tab. The count badge is a pencil-red serif
  numeral.
- **VerdictBadge:** a `VerdictMark` (18 px square, 11 % tint, 30 % inset ring, serif bold glyph)
  followed by the label in the verdict colour. Never use a filled pill.
- **Margin note:** the `.margin-note` class with `--note` set to the verdict colour.
- **Evidence quote:** `.quote` (serif italic). The active quote gets `.mark` (highlighter band).
  Display text goes through `cleanQuote` (ligatures, broken hyphens). The PDF highlight uses the
  same marker colour.
- **Focal pattern:**
  - Overview leads with the findings count in 56 px pencil serif, then a three-cell ruled ledger.
  - Every screen has one primary action.

## Decisions

| Decision | Rationale | Date |
| --- | --- | --- |
| Borders-only depth | Paper on a desk has no drop shadows; floating layers are the exception | 2026-12-06 |
| Red reserved for problems | When red means "wrong", a count in red needs no legend | 2026-12-06 |
| Ink primary buttons | The accent stays scarce: actions are written, problems are marked | 2026-12-06 |
| Bundled fonts (@fontsource) | texclaim runs offline and must not call font CDNs | 2026-12-06 |
| Serif for claims and quotes | Text from the manuscript and the sources reads as text, the chrome as UI | 2026-12-06 |
