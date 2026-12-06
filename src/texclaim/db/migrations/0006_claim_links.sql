-- Phase 24: dependency links between claims (PLAN_V4 §4). Both tables are recomputed on every
-- run; human link edits live in .texclaim/verdicts.json.
-- self_spans: where each sentence sits in the `@self` pseudo-source (offsets in its full text).
CREATE TABLE self_spans (
  text_sha256 TEXT NOT NULL,
  claim_key   TEXT NOT NULL,
  char_start  INTEGER NOT NULL,
  char_end    INTEGER NOT NULL,
  PRIMARY KEY (text_sha256, claim_key)
);
-- claim_links: automatic links, one per ordered pair (dependent <- premise).
-- kind: repeats | restates | derives | basis; method: duplicate | evidence | cue | model;
-- status: active | suggested; grp: any-group id (derives only); detail: JSON (quote, cue, ...).
CREATE TABLE claim_links (
  dependent TEXT NOT NULL,
  premise   TEXT NOT NULL,
  kind      TEXT NOT NULL,
  method    TEXT NOT NULL,
  status    TEXT NOT NULL,
  grp       TEXT,
  detail    TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY (dependent, premise)
);
