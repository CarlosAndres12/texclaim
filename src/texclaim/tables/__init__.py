"""Structured tables (PLAN_V4 §6.6, phase 27b): figures looked up in tables and computed in code.

CSV, TSV, XLSX, ODS and PC-Axis (`.px`) files, and the manuscript's own tables (LaTeX `tabular`,
Markdown pipe tables, Word tables), are read as tables (`read`), not only as rows of text. From a
statement the model extracts once (cached by the statement's text) what it states: indicator,
geography, period, value, unit and comparison (`extract`). The value is then looked up in code
(`lookup`): locale-aware numbers (`numbers`), header and label matching with accents, case and
abbreviations normalised in English and Spanish (`labels`), and the stated rounding as tolerance.
Differences, percentage points, percent changes and ratios are computed in code. When one cell
answers, the verdict is decided in code (SUPPORTED within tolerance, CONTRADICTED otherwise, with
the cell and the computation); when several rows could be meant, the model decides with those
rows as evidence (`service`). Rows as text remain the fallback when no table matches.
"""

TABLE_VERSION = 1  # bump when lookups change what a verdict rests on (re-checks table units)
TAB_PREFIX = "@tab:"  # the manuscript's own tables, as pseudo-sources


def is_table_key(key: str | None) -> bool:
    return bool(key) and key.startswith(TAB_PREFIX)
