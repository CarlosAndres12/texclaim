-- Phase 27b: structured tables (PLAN_V4 §6.6). The tables of a table source (CSV, XLSX, ODS,
-- PC-Axis, a manuscript table) by the text fingerprint of its rows as text, and the table lookup
-- a check rested on (the cells, the computation, the extraction) next to its result.
CREATE TABLE source_tables (
  text_sha256 TEXT PRIMARY KEY,
  tables_json TEXT NOT NULL
);
ALTER TABLE verification_results ADD COLUMN table_json TEXT NOT NULL DEFAULT '';
DROP VIEW current_results;
CREATE VIEW current_results AS
SELECT r.* FROM verification_results r
WHERE r.context_hash = ''
  AND r.result_id = (SELECT MAX(result_id) FROM verification_results
                     WHERE unit_key = r.unit_key AND context_hash = '');
