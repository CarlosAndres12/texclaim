-- Phase 25: results of @self checks re-run with a PREMISE STATUS block (PLAN_V4 §5 R13, §7).
-- context_hash = '' is the plain (context-free) result; current_results only reads those, so
-- clearing a premise brings back the plain result without a model call. Context results are read
-- through the resolver in texclaim.deps.contexts.
ALTER TABLE verification_results ADD COLUMN context_hash TEXT NOT NULL DEFAULT '';
CREATE INDEX results_by_context ON verification_results(unit_key, context_hash, result_id);
DROP VIEW current_results;
CREATE VIEW current_results AS
SELECT r.* FROM verification_results r
WHERE r.context_hash = ''
  AND r.result_id = (SELECT MAX(result_id) FROM verification_results
                     WHERE unit_key = r.unit_key AND context_hash = '');
-- unit_context: what each context hash stood for (premise -> value, source, relation).
CREATE TABLE unit_context (
  unit_key     TEXT NOT NULL,
  context_hash TEXT NOT NULL,
  claim_key    TEXT NOT NULL,
  context_json TEXT NOT NULL,
  block        TEXT NOT NULL,
  PRIMARY KEY (unit_key, context_hash)
);
