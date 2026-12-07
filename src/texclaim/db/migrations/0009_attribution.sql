-- Phase 26b: who a statement is attributed to ("according to the INE" → "the INE"), recorded for
-- non-academic profiles only (PLAN_V4 §6.4); resolved to a source in a later phase.
ALTER TABLE claims ADD COLUMN attribution TEXT NOT NULL DEFAULT '';
