-- Phase 30: multi-document projects. The manuscript document a statement belongs to ('' in a
-- project with one manuscript), so reports, filters and cross-document links can name it.
ALTER TABLE claims ADD COLUMN document TEXT NOT NULL DEFAULT '';
