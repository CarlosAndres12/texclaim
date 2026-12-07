# Example manuscripts

Three short papers to try texclaim and to test it. Each cites real open-access arXiv papers
(Transformer, ResNet, BERT, Adam, Batch Normalization), which texclaim downloads at run time; no
third-party PDFs are stored here. Each contains correct claims, deliberate citation errors, and an
abstract or conclusion that its own results do not back.

```bash
texclaim check examples/latex          # or examples/markdown, examples/word
texclaim serve                         # then "New project" → upload one of these folders
```

Rebuild the Word files after editing `src/word_source.md` or `src/memo_source.md`, and the
contract PDF after editing `src/contract_source.md`, with `make examples` (needs pandoc; the PDF
also needs pdflatex).

## `demo_atencion/` (español, LaTeX; written for live demos)

A short paper about Transformers for long clinical notes. It cites six real arXiv papers and plants
errors of different kinds; a clean live run flags all of them and nothing else.

| Where | Statement | Expected |
| --- | --- | --- |
| Introducción | Transformer drops recurrence and convolutions; 28.4 BLEU En-De; BERT-large 340M | Supported |
| Introducción | RoBERTa *added* next-sentence prediction | Contradicted (it removed NSP) |
| Introducción | GPT-3 has 17,500 million parameters | Contradicted (175 billion) |
| Trabajos relacionados | Longformer removes the need to truncate documents of any length | Partially supported (it handles 4,096 tokens) |
| Trabajos relacionados | Masked bidirectional pre-training proposed by the Transformer paper | Not found (misattributed; it is BERT) |
| Trabajos relacionados | Citation `gomez2023` | Missing .bib entry (integrity error) |
| Resumen | F1 84.2, 2.7 points above the baseline; less memory | Supported by Resultados |
| Conclusiones | More than 5 F1 points | Contradicted (2.7) |
| Conclusiones | Memory halved | Contradicted (11.2 vs 14.0 GB) |
| Conclusiones | Gains hold equally on unseen hospitals, generalises to any institution | Contradicted (0.6 vs 2.7 points; one hospital) |

## `multi_en/` (English, four Markdown pages; a multi-document project)

Four pages of a water company's website, checked together: `texclaim check examples/multi_en
--all` (or open the folder in the web app, which sees several documents and checks them all).
Each page is checked against itself and against the best passages of the other pages.

| Where | Statement | Expected |
| --- | --- | --- |
| `news-2026-01.md` | "now serves 1.5 million customers across 14 towns" | Contradiction across documents with `about-us.md` (1.2 million), found in code |
| `news-2026-01.md` | "Our annual report shows that leakage fell to 18%" (a link to the report) | Restates the annual report wrongly (21%): contradiction across documents, and checked against the linked page |
| `annual-report-2025.md` | Key findings: "Operating costs fell 40% in 2025" | Contradicted by its own Finances section (€50.0M → €43.0M, 14%) |
| `tariffs-2026.md` | "Because operating costs fell 40% in 2025, as our annual report shows, the standard tariff is 10% lower" | Rests on the wrong summary (a cross-document link); contradiction with the Finances section (14%); with the summary False and the link active, Not supported by the cascade |
| `about-us.md` | "The Trust employs 820 staff" | No other page says it: no extra check, no finding |

## `policy_en/` (English plain-text policy; compliance profile)

A data retention policy as a `.txt` file, with numbered clauses and a summary. Check it with
`texclaim check examples/policy_en --profile compliance` (or open the folder in the web app and
choose *Policy or compliance*). There are no citations: the summary is checked against the body.

| Where | Statement | Expected |
| --- | --- | --- |
| Summary | Customer records deleted within 30 days | Non-compliant (3.1 says 60 days) |
| Summary | Backups encrypted, kept no longer than 90 days | Compliant (3.2) |
| Summary | Every employee trained once a year | Gap (only new employees, 4.1) |
| Summary | Invoices kept seven years | Compliant (3.3) |
| End | "We believe this policy strikes the right balance" | Not checked (opinion) |

## `news_en/` (English HTML news article; news profile)

A saved web page with a menu, newsletter box, related links and footer around the article (all
removed). The profile is decided as news; the headline, standfirst and first paragraph are the
summary, the closing paragraph the conclusion.

| Where | Statement | Expected |
| --- | --- | --- |
| Headline | Scheme doubles its riders | Supported (540,000 to 1.2 million) |
| Standfirst | Ridership rose 120% | Supported (about 122%) |
| Standfirst | The scheme now covers every district | Contradicted (nine of eleven) |
| Lede | 1.2 million trips, up from 540,000 | Supported |

### Quotations and attributions (phase 28)

`sources/` holds an interview transcript (`interview-reyes-2026-11-27.vtt`), a press conference
transcript (`press-conference-2026-11-28.txt`, five speakers, one only labelled "Speaker 3") and
the council's annual report the article links to. Check with `texclaim check examples/news_en
--corpus sources` (or attach the folder `sources` in Settings).

| Where | Statement | Expected |
| --- | --- | --- |
| Standfirst | “People will leave the car at home if the bike is there,” says Reyes | Supported, word for word (00:00:09), no model call |
| Body | “We will raise fares next year,” Reyes said | Misquoted: he said "We will **not** raise fares" (word diff) |
| Body | Reyes admitted the scheme had been “a vanity project” | Out of context: "Critics call it a vanity project, but…" |
| Body | “[The scheme] has paid for itself … in fewer accidents and cleaner air,” Reyes said | Supported (brackets and ellipsis) |
| Body | “Cycling in Riverside is finally safe enough for children,” he (Reyes) said | Contradicted, WRONG_SPEAKER: Becker at 00:02:09, no model call |
| Body | “We have cut traffic in the centre by twenty per cent…,” Ferrer said | Checked as a translation of her Spanish (00:01:10) |
| Body | Accidents fell by 34%, according to the council's annual report | Not found, MISATTRIBUTED (Reyes said it; the report does not) |
| Body | According to Mayor Ferrer, Valencia has 160 km of bike lanes | Not found, MISATTRIBUTED (she never says it) |
| Body | “The waiting list … is down to 200 people,” said Ana Ruiz | Can't tell, SPEAKER_NOT_MAPPED until "Speaker 3" is named |
| Body | According to the Riverside Cyclists' Alliance, … | Attribution not resolved (no such source); checked as before |

## `contract_en/` (English Word memo checked against a contract PDF)

A memo about a hosting contract (`memo.docx`) and the contract itself (`contract.pdf`, built from
`src/contract_source.md`). Check it with `texclaim check examples/contract_en --against
contract.pdf`, or open the folder in the web app and use *Check everything against this document*
on the Overview. The profile is contract (verdicts Accurate / Overstated / Misstated / Not in
contract).

| Where | Statement | Expected |
| --- | --- | --- |
| Summary | Agreement for hosting and analytics, starting 1 April 2025 | Accurate |
| Summary | 36-month term, 12-month renewals, 90 days' notice | Accurate |
| Summary | Initial term ends on 31 March 2029 | Misstated (31 March 2028); document check DATE_NOT_IN_SOURCE |
| Summary | Monthly Fee EUR 21,500 | Misstated (EUR 18,500); document check AMOUNT_NOT_IN_SOURCE |
| Key terms | 30 days and 1.5% interest; CPI rise capped at 4%; 48-hour breach notice; service credits | Accurate |
| Key terms | Any maintenance or downtime announced five Business Days ahead | Overstated (scheduled maintenance only) |
| Key terms | Audit right under clause 11.2 | Not in contract; document check CLAUSE_NOT_FOUND |
| Key terms | Liability cap and its exceptions; Irish law | Accurate |
| Key terms | Termination Fee of EUR 50,000 | Not in contract; document checks UNDEFINED_TERM and AMOUNT_NOT_IN_SOURCE |
| End | "We believe these terms are reasonable" | Not checked (opinion) |

Live run (2026-12-06, `cli:codex/gpt-6-luna`, 13 checks): every row as expected.

## `latex/` (English, `\cite` + BibTeX)

| Where | Statement | Expected |
| --- | --- | --- |
| Intro | Transformer 28.4 BLEU on WMT 2014 En-De | Supported |
| Intro | Trained 3.5 days on eight P100 GPUs | Supported |
| Intro | 152-layer ResNets won ILSVRC 2015 classification | Supported or partially supported (the winning entry was an ensemble) |
| Intro | BERT outperforms human annotators on every GLUE task | Contradicted / not found (overstated) |
| Background | Adam requires a large amount of memory | Contradicted (the paper says little memory) |
| Background | Batch norm: same accuracy with 14 times fewer steps | Supported |
| Background | ResNet 3.57% top-5 test error; Transformer 41.8 BLEU En-Fr | Supported |
| Background | BERT-large has 340M parameters | Supported |
| Abstract | Improves accuracy by 3.2 points; trains twice as fast | Supported by Results (91.2 vs 88.0; 2.1 h vs 4.0 h) |
| Conclusions | Improves accuracy by more than 5 points | Contradicted by Results (3.2) |
| Conclusions | Gains hold equally out of domain and in every language | Contradicted or partially supported (0.6 vs 3.2 points; one language) |

## `markdown/` (Spanish, pandoc `[@key]` citations + YAML `bibliography`)

| Where | Statement | Expected |
| --- | --- | --- |
| Introducción | Transformer 30,1 BLEU En-De | Contradicted (28.4) |
| Introducción | ResNet 152 capas ganó ILSVRC 2015 | Supported or partially supported (ensemble) |
| Introducción | BERT GLUE 80,5, mejora absoluta de 7,7 | Supported |
| Antecedentes | Adam eficiente y con poca memoria | Supported |
| Antecedentes | Batch norm elimina por completo la necesidad de regularización | Partially supported (the paper says it reduces the need for Dropout "in some cases") |
| Resumen / Conclusiones | Mejora de 2,5 puntos | Supported (87,5 vs 85,0) |
| Conclusiones | Reduce el tiempo de entrenamiento a la mitad | Contradicted (1,5 h vs 1,6 h) |

## `word/` (English `.docx`, numbered reference list, no `.bib`)

| Where | Statement | Expected |
| --- | --- | --- |
| Introduction | Residual learning made 100+ layer networks trainable [1] | Supported |
| Introduction | ResNet ensemble 3.57% top-5 test error [1] | Supported |
| Introduction | Batch norm 14 times fewer steps [2] | Supported |
| Introduction | Adam combines AdaGrad and RMSProp advantages [3] | Supported |
| Introduction | Adam always converges faster than every optimizer on all problems [3] | Partially supported or contradicted (overstated) |
| Introduction | Transformers are trained with Adam (Vaswani et al., 2017) | Supported (author-year matched to reference 4) |
| Abstract | 94.1%, 1.3 points above the baseline | Supported (94.1 vs 92.8) |
| Conclusions | Batch norm is the single most important component, adding 1.1 points | Partially supported (1.1 is right; only batch norm was ablated) |
| Conclusions | Best known result on CIFAR-10 | Not found (nothing in the paper backs it) |

## Live results (2026-11-26, `anthropic/claude-haiku-5-5`)

| Example | Checks | Cost | Sources with full text | Planted errors caught |
| --- | --- | --- | --- | --- |
| latex | 19 | $0.024 | 6/6 | all (Adam memory, BERT vs humans, both conclusions) |
| markdown | 11 | $0.017 | 6/6 | all (30,1 BLEU, batch norm "elimina", "a la mitad") |
| word | 12 | $0.019 | 5/5 | all ("always converges", "best known result") |

Results sentences in the Results sections come out *Uncheckable*. They are the primary evidence,
so this is expected.

## `statistics_es/` (Spanish statistics brief checked against tables)

A short note on the labour market (`informe.md`, profile statistics) with a folder of tables,
`datos/`: an INE-style long CSV (`;`, decimal comma; unemployment rate by region, sex and
quarter), an XLSX (employed persons in thousands, a title row and a wide layout) and a PC-Axis
file (population by region and year, ISO-8859-15). The brief also has its own Table 1 and two
links to the CSV. The figures are made up (INE-like, not INE data); `examples/build_statistics.py`
regenerates the tables. Check it with `texclaim check examples/statistics_es --profile
statistics --corpus datos`.

| Where | Statement | Expected |
| --- | --- | --- |
| Resumen | Paro en España 10,61 % (2024T4) | Supported (`epa_tasa_paro_ccaa!D2`) |
| Resumen | El paro nacional bajó un 1,15 % | False: it fell 1.15 percentage points (−9.8 %) |
| Paro | Andalucía 16,75 % | False: misread value (15,75, `D8`) |
| Paro | Andalucía bajó 1,85 puntos; mujeres 18,90 %; Madrid 8,94 %, 1,67 puntos bajo la media | Supported |
| Paro | Tabla 1: Canarias supera en 3,52 puntos a la media | Supported (the brief's Table 1 and the CSV) |
| Paro | Tabla 1: Extremadura del 17,95 % al 16,64 %, 1,13 puntos menos | False: wrong year-on-year change (1,31) |
| Paro | Extremadura 16,64 %; redujo 1,31 puntos (links to the CSV) | Supported |
| Paro | Menores de 25 años 24,9 % | Not in the tables (no age breakdown) |
| Ocupación | Madrid +152.300 ocupados | False: 112.300 (`Ocupados!B9`, `C9`, thousands) |
| Ocupación | Cataluña 3,72 millones; España +2,2 % | Supported |
| Población | Cataluña superó los 8 millones en 2023 | False: wrong period (7.901.963 in 2023; 8.012.231 in 2024) |
| Población | Andalucía 8,63 millones en 2024 | Supported |
| Conclusiones | Brecha de género de 5,8 puntos en Andalucía | Supported (18,90 − 13,10) |
