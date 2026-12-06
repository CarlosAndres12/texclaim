"""Version constants. See PLAN §0 rule 8 and §10 for which bumps invalidate cached results."""

SCHEMA_VERSION = 6
PROMPT_VERSION = "1.5"
PROMPT_MAJOR = PROMPT_VERSION.split(".")[0]
EXTRACTOR_VERSION = 2  # 2: page furniture, compound hyphens, TeX accents
REPORT_SCHEMA_VERSION = 2  # 2: claims[], effective_verdict, human findings
