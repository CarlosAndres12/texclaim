"""Version constants. See PLAN §0 rule 8 and §10 for which bumps invalidate cached results."""

SCHEMA_VERSION = 10  # 10: structured tables (source_tables, table_json)
PROMPT_VERSION = "1.10"  # 1.10: quotations (QUOTE_SYSTEM), attribution note; 1.9: CORPUS_SYSTEM;
# 1.8: AGAINST_SYSTEM; others unchanged
PROMPT_MAJOR = PROMPT_VERSION.split(".")[0]
EXTRACTOR_VERSION = 2  # 2: page furniture, compound hyphens, TeX accents
REPORT_SCHEMA_VERSION = 2  # 2: claims[], effective_verdict, human findings
