# Labelling guideline: which statements of a document rest on which

Version 1. Frozen before any held-out document is labelled (hash in `FROZEN.sha256`). The
examples quote the calibration document `calibration/suncast_en/main.tex` (synthetic; reproduced
at the end of this guideline), never a held-out document.

## 1. The unit

A **statement** is one sentence, one list item, one table row or one figure/table caption. A
heading is not a statement. A table's header row is a statement but is never a premise or a
dependent.

Every statement you mention is **anchored by an exact quote** copied from the document:

- at least 8 consecutive words of the statement, copied character for character as they appear
  in the document you are given (keep LaTeX or Markdown markup such as `\%`, `\cite{...}` or `**`
  exactly as written, or quote a stretch that has none);
- if the statement has fewer than 8 words, quote all of it;
- a **table row** is quoted as its cells in order, separated by ` | `, e.g. `Kassel | 13.8 | 11.0 |
  11.2` (whatever the source syntax: `&` in LaTeX, `|` in Markdown, cells in Word);
- the quote must come from one statement only; never join two sentences;
- if the same quote appears more than once in the document (a sentence repeated word for word),
  give `occurrence`: 1 for the first time it appears from the top of the document, 2 for the
  second, and so on.

## 2. Definition and test

**A depends on B** when, within this document, B is offered as a reason, a source or a
computation for A as written.

**Test**: *if B were shown to be false, would A, as written, lose some of its stated support?*
If yes, A depends on B: A is the **dependent**, B the **premise**. "Some" matters: A may rest on
several premises; it is enough that B is one of them.

Judge what the author built A on, not whether A is right. A statement that overstates, misreads
or contradicts its premise still rests on it (section 8).

## 3. Not a dependency (exclusions)

1. **Shared topic or shared numbers alone.** Two statements about the same site, method or
   quantity, or that happen to contain the same number, are not linked unless one is offered as
   the basis of the other.
2. **Methods and settings.** A result does not rest on the description of the method, the data
   split, the metric or the configuration that produced it ("We train on 2021 and 2022" is not a
   premise of "SunCast reaches an error of 7.1%").
3. **Aims and questions** ("We study whether ...", "This report examines ...").
4. **Future work and plans** ("In future work we will ...").
5. **Content-free pointers** ("Table 1 lists ...", "see Section 4", "Figure 2 shows the
   results"): they are neither dependents nor premises. A sentence that points *and* states a
   result ("As Section 4 shows, X cuts the error by a fifth") is a statement; label its content.
6. **Two statements citing the same outside source**, or both resting on the same third
   statement, are not linked to each other (they are *siblings*). Each may rest on the third
   statement; they do not rest on each other.
7. **Background that is not used.** A cited background statement is a premise only when the
   document uses it as a reason or input for another statement ("so", "because", "therefore",
   or an explicit use); mere contrast or context is not a dependency.

## 4. Direction

1. A statement in a **summary** (abstract, executive summary, key findings, "Summary"/"Resumen")
   or in the **conclusions** rests on the body statements and table rows it summarises; never the
   other way round.
2. A **body sentence** that reports values of a table rests on the table row(s) holding them;
   the row never rests on the sentence.
3. **Inside the body**, the statement that draws on the other (computes from it, concludes from
   it, generalises it, refers back to it with "this gain", "the 12 ms") rests on it.
4. **Forward references** follow content, not position: an early sentence announcing a later
   result ("As Section 4 shows, ...") rests on the later result.
5. **Two copies** of one statement (word for word): the copy in the summary or conclusions rests
   on the body copy; if both are in the body, the later rests on the earlier; a copy in the
   summary and a copy in the conclusions are linked as *acceptable* only (conclusions copy ←
   summary copy), both resting on the body copy.

## 5. Kinds and their decision tests

Give exactly one kind per link. Apply the tests in this order and stop at the first "yes":

1. **repeats**: A and B make the same claim with the same numbers, names and polarity, in the same
   or nearly the same words (differences only in punctuation, markup or a connective). Test:
   could one replace the other without any reader noticing a change of content?
2. **restates**: A says what B says, or part of it, in other words: a paraphrase, a rounding, a
   reordering, a translation, a summary, or a sentence reporting some of the values of a table
   row. No new computation and no new inference. Test: can A be checked against B by reading B
   alone, without arithmetic or a further argument?
3. **derives**: anything else that passes the test of section 2: A is computed from B (a
   difference, ratio, average, percentage change), compares several premises ("highest", "on
   every site"), generalises them, or is concluded from B as a reason ("so", "therefore",
   "because"). Test: does checking A against B need arithmetic, a comparison with other
   statements, or accepting a further step of reasoning?

## 6. One link per premise; groups for existentials

- Give **one link for each premise** of a dependent. "On average, X lowers the error by 20%" rests
  on each of the three site results: three links.
- A **universal** or conjunctive dependent ("at every site", "all three datasets", "both A and
  B") needs all its premises: give each link with no group.
- An **existential** dependent ("at least one site", "in some regions", "one of the models", "in
  several provinces" without naming them) is supported by any one of several premises. Give
  each such premise its own link and the **same group id** (`"g1"`, `"g2"`, ... unique within the
  document). Only premises that actually satisfy the existential go in the group.

## 7. Required and acceptable

- **required**: the direct link a careful reader would cite as A's basis: the body sentence a
  summary sentence summarises, the table row a body sentence reports, the results a computation
  uses, the reason a conclusion is drawn from. If a summary statement summarises a value that
  only a table row holds (no body sentence reports it), the row is required.
- **acceptable** (not expected, but not wrong):
  - a **transitive shortcut**: A ← C when A ← B ← C is required (e.g. a summary sentence linked
    straight to the table row behind the body sentence it summarises);
  - the **caption** of a table or figure whose row or panel is a premise;
  - the **table row behind a restated sentence** (A restates body sentence B, and B reports
    row R: A ← R is acceptable);
  - a link between a summary copy and a conclusions copy of one statement (section 4.5).
- When in doubt between required and acceptable, ask: would a careful reader, asked "what is this
  statement based on?", point to B directly? Yes: required.

## 8. Overstatement

If A claims more than B supports (a larger number, "every" where B shows "most", a causal claim
from a correlation, "removes entirely" from "reduces"), A still rests on B. Label the link as
usual and set `overstates: true`. Do not drop the link and do not change its kind because of the
overstatement.

## 9. Worked examples (calibration document)

Each example gives the dependent (D), the premise (P), and the label.

1. D "At Almeria, SunCast reaches an error of 7.1\%, compared with 9.4\% for persistence and 8.0\%
   for smart persistence." P "Almeria | 9.4 | 8.0 | 7.1". **restates, required**: a body
   sentence reporting the values of a table row.
2. Same D, P "Root mean square error (\% of rated power) on the 2023 test year." **restates,
   acceptable**: the caption of the table whose row is the premise. (Kind of a caption link: as
   for the row.)
3. D "Averaged over the three sites, SunCast lowers the error of the persistence baseline by
   20\%." P "At Kassel, SunCast reaches an error of 11.2\%, compared with 13.8\% for persistence
   and 11.0\% for smart persistence." **derives, required**, no group: an average needs every
   site; the same holds for the Almeria and Lyon sentences (three links).
4. D "SunCast lowers the forecast error of the persistence baseline by 20\% on average over the
   three sites." (abstract) P "Averaged over the three sites, SunCast lowers the error of the
   persistence baseline by 20\%." (body) **restates, required**: same claim, other word order.
5. D (abstract) "SunCast lowers the forecast error at the Almeria site from 9.4\% to 7.1\% of rated
   power." P (body, occurrence 2 of the same sentence) **repeats, required**: word-for-word copy;
   the summary copy rests on the body copy.
6. D (body) "SunCast lowers the forecast error at the Almeria site from 9.4\% to 7.1\% of rated
   power." (occurrence 2) P "At Almeria, SunCast reaches an error of 7.1\%, compared with 9.4\% for
   persistence and 8.0\% for smart persistence." **restates, required**: part of B's values in
   other words.
7. D "As Section~\ref{sec:results} shows, SunCast cuts the error of the persistence baseline by
   about a fifth." P the body average (example 3's D). **restates, required**: a forward
   reference rests on the later result; "about a fifth" rounds 20%.
8. D "SunCast beats the smart persistence baseline at at least one of the three sites." P the
   Almeria sentence and P the Lyon sentence: **derives, required, group g1** for both. Not the
   Kassel sentence: smart persistence is better there, so Kassel does not satisfy the existential.
9. D "SunCast lowers the error of the persistence baseline by 20\% on average and by 24\% at the
   sunniest site." (conclusions) P the body average sentence and P "SunCast therefore helps most
   at the sunniest site, where its error is 24\% below persistence." **restates, required**
   (two links).
10. D "A forecast for one site takes 12 ms on a laptop processor." (conclusions, occurrence 3) P
    the body copy (occurrence 2): **repeats, required**. The abstract copy (occurrence 1) likewise
    rests on the body copy; conclusions copy ← abstract copy is **repeats, acceptable**.
11. D "Because the sector features carry most of the gain, cheaper cameras that resolve only the
    sky around the sun should be enough." P "Without the five sector features, the average error
    of SunCast rises from 9.5\% to 10.4\%." **derives, required, overstates: true** (removing them
    costs 0.9 of a 2.4-point gain: not "most").
12. D "SunCast beats every baseline at every site and makes graphics processors unnecessary for
    sky-image forecasting." P each of the three site sentences: **derives, required, no group,
    overstates: true** (at Kassel smart persistence is better); and P the body "12 ms on a laptop
    processor" sentence: **derives, required** (the claim about graphics processors rests on it).
13. D "We study whether sky images improve fifteen-minute forecasts of photovoltaic output." No
    links: an aim (exclusion 3).
14. D "Table~\ref{tab:rmse} lists the forecast error at each site." No links: a content-free
    pointer (exclusion 5).
15. D "At Almeria, SunCast reaches an error of 7.1\% ..." and P "We train on 2021 and 2022 and test
    on 2023 at three sites: Almeria, Kassel and Lyon." **No link**: a result does not rest on the
    method or the data split (exclusion 2).

## 10. Hard cases (calibration document)

1. **Cue word next to the wrong sentence.** "SunCast therefore helps most at the sunniest site,
   where its error is 24\% below persistence." follows the average sentence, but "therefore"
   draws on the three site results (comparing 24%, 19% and 18%): **derives, required** on the
   Almeria, Kassel and Lyon sentences; the average sentence is **not** a premise (it cannot show
   where SunCast helps most).
2. **Cited background used as a reason.** "Reserve requirements fall with the forecast error, so
   a fifth less error means less reserve to buy." rests on "Grid operators therefore buy reserve
   capacity in proportion to the expected forecast error \cite{example2019ramps}." (**derives,
   required**: offered as the reason) and on the body average sentence (**derives, required**:
   "a fifth less error").
3. **Same topic, no dependency.** "The cloud fraction in the five sectors was the most important
   feature at every site." and "Without the five sector features, the average error of SunCast
   rises from 9.5\% to 10.4\%." are about the same features, but the ablation of all five
   together says nothing about the importance of one feature at each site: **no link** either
   way.
4. **Same number, different quantity.** "The 12 ms include reading ... which takes about half of
   the time." and "Photovoltaic output can change by more than half of rated power within a few
   minutes ..." share "half": **no link**.
5. **Anaphor that presupposes a number.** "The 12 ms include reading the image from disk, which
   takes about half of the time." rests on the body "12 ms" sentence: **derives, required** ("the
   12 ms" would be wrong if B were).
6. **Partial restatement inside a longer sentence.** "Kassel has the most overcast days of the
   three sites, and there smart persistence is slightly better than SunCast." rests on the Kassel
   sentence (**restates, required**) even though its first half has no premise in the document;
   the Kassel row is **acceptable**.
7. **Siblings.** The abstract "20% on average" sentence and the conclusions "20% on average and
   by 24%" sentence both rest on the body average sentence; they do **not** rest on each other.
8. **Contrast is not a premise.** "SunCast beats every baseline ... makes graphics processors
   unnecessary ..." and "Earlier sky-image models used convolutional networks and needed a
   graphics processor at inference time \cite{example2021skynet}." share a topic; the earlier
   work is context, not support: **no link**.
9. **Reversed direction.** The Lyon row "Lyon | 12.6 | 10.9 | 10.3" does not rest on the Lyon
   sentence; the sentence rests on the row. Never give both directions.
10. **Transitive shortcut.** The abstract "SunCast lowers the forecast error at the Almeria site
    from 9.4\% to 7.1\% of rated power." ← the Almeria sentence of the Results is **restates,
    acceptable** (via the body copy, example 5), and ← "Almeria | 9.4 | 8.0 | 7.1" is **restates,
    acceptable** as well.

## 11. Non-links worth recording

Besides the links, list pairs a hasty reader might link but that are **not** dependencies under
this guideline (hard cases 3, 4, 7 and 8 are of this sort): same topic, same number, siblings,
contrast, method vs result, or a real link taken in the wrong direction (give the pair in the
wrong direction and say "reversed"). These become test items that a good link checker must
reject.

## 12. The calibration document

```latex
\begin{abstract}
We study whether sky images improve fifteen-minute forecasts of photovoltaic output.
SunCast lowers the forecast error of the persistence baseline by 20\% on average over the three sites.
SunCast lowers the forecast error at the Almeria site from 9.4\% to 7.1\% of rated power.
SunCast beats the smart persistence baseline at at least one of the three sites.
A forecast for one site takes 12 ms on a laptop processor.
\end{abstract}
\section{Introduction}
Photovoltaic output can change by more than half of rated power within a few minutes when clouds pass over a plant \cite{example2019ramps}.
Grid operators therefore buy reserve capacity in proportion to the expected forecast error \cite{example2019ramps}.
As Section~\ref{sec:results} shows, SunCast cuts the error of the persistence baseline by about a fifth.
Earlier sky-image models used convolutional networks and needed a graphics processor at inference time \cite{example2021skynet}.
The SkyNet model reached a forecast skill of 0.21 at a single site in Colorado \cite{example2021skynet}.
The SkyNet model was trained on 2.1 million sky images collected over three years \cite{example2021skynet}.
\section{Method}
SunCast extracts 48 hand-crafted features from each sky image, such as the cloud fraction in five sectors around the sun.
A gradient-boosted tree ensemble with 400 trees maps these features and the last measured output to the output fifteen minutes ahead.
We train on 2021 and 2022 and test on 2023 at three sites: Almeria, Kassel and Lyon.
The error metric is the root mean square error in percent of rated power.
The smart persistence baseline scales the last measured output by the change in clear-sky output.
\section{Results}
Table~\ref{tab:rmse} lists the forecast error at each site.
At Almeria, SunCast reaches an error of 7.1\%, compared with 9.4\% for persistence and 8.0\% for smart persistence.
At Kassel, SunCast reaches an error of 11.2\%, compared with 13.8\% for persistence and 11.0\% for smart persistence.
At Lyon, SunCast reaches an error of 10.3\%, compared with 12.6\% for persistence and 10.9\% for smart persistence.
Averaged over the three sites, SunCast lowers the error of the persistence baseline by 20\%.
SunCast therefore helps most at the sunniest site, where its error is 24\% below persistence.
SunCast lowers the forecast error at the Almeria site from 9.4\% to 7.1\% of rated power.
Without the five sector features, the average error of SunCast rises from 9.5\% to 10.4\%.
A forecast for one site takes 12 ms on a laptop processor.
The 12 ms include reading the image from disk, which takes about half of the time.
\caption{Root mean square error (\% of rated power) on the 2023 test year.}
Site & Persistence & Smart persistence & SunCast \\
Almeria & 9.4 & 8.0 & 7.1 \\
Kassel & 13.8 & 11.0 & 11.2 \\
Lyon & 12.6 & 10.9 & 10.3 \\
\section{Discussion}
Because the sector features carry most of the gain, cheaper cameras that resolve only the sky around the sun should be enough.
Kassel has the most overcast days of the three sites, and there smart persistence is slightly better than SunCast.
The cloud fraction in the five sectors was the most important feature at every site.
Reserve requirements fall with the forecast error, so a fifth less error means less reserve to buy.
\section{Conclusions}
SunCast lowers the error of the persistence baseline by 20\% on average and by 24\% at the sunniest site.
SunCast beats every baseline at every site and makes graphics processors unnecessary for sky-image forecasting.
A forecast for one site takes 12 ms on a laptop processor.
In future work we will test SunCast at sites with snow cover.
```
