-- Phase 23: stable claim keys (K-<hash of the text without citation markers>, #n for the n-th
-- identical text in reading order). 'uncited' origin: inventory sentences with no units.
ALTER TABLE claims ADD COLUMN claim_key TEXT NOT NULL DEFAULT '';
ALTER TABLE claims ADD COLUMN ordinal INTEGER NOT NULL DEFAULT 1;
CREATE INDEX claims_by_key ON claims(claim_key);
