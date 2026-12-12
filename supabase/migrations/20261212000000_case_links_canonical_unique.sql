CREATE UNIQUE INDEX IF NOT EXISTS case_links_canonical_pair_uidx ON shield.case_links(LEAST(case_id,related_case_id),GREATEST(case_id,related_case_id));
