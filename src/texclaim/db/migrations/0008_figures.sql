-- Phase 25b: the manuscript's figures (PLAN_V4 §15.2). Rewritten with each snapshot. A figure
-- that a statement refers to has `used` = 1 and a unit per statement under the key `@fig:<id>`;
-- its rendered PNG is `.texclaim/figures/<png_sha>.png` (NULL when it could not be rendered).
CREATE TABLE figures (
  fig_key      TEXT PRIMARY KEY,
  label        TEXT,
  number       TEXT NOT NULL DEFAULT '',
  caption      TEXT NOT NULL DEFAULT '',
  kind         TEXT NOT NULL,
  file_path    TEXT NOT NULL,
  line         INTEGER NOT NULL,
  names_json   TEXT NOT NULL DEFAULT '[]',
  aliases_json TEXT NOT NULL DEFAULT '[]',
  status       TEXT NOT NULL,
  reason       TEXT NOT NULL DEFAULT '',
  png_sha      TEXT,
  render_key   TEXT NOT NULL DEFAULT '',
  data         TEXT NOT NULL DEFAULT '',
  used         INTEGER NOT NULL DEFAULT 0
);
