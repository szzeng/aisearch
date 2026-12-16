-- Preserve the exact kind of each candidate and the scope of the user's confirmation.
ALTER TABLE library_retention_run_candidates ADD COLUMN candidate_kind TEXT NOT NULL DEFAULT 'MISSING'
    CHECK (candidate_kind IN ('MISSING','ZERO_LOCATION'));
UPDATE library_retention_run_candidates SET candidate_kind='ZERO_LOCATION'
 WHERE run_id IN (SELECT run_id FROM library_retention_runs WHERE cleanup_scope='ZERO_LOCATION');
ALTER TABLE library_retention_runs ADD COLUMN authorization_key TEXT NOT NULL DEFAULT 'LEGACY';
