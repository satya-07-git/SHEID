-- FR11 (nearby repeat candidate links) and Section 7/9 (rule-based priority + sensitive places).
CREATE TABLE IF NOT EXISTS sensitive_places (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    site_id uuid NOT NULL,
    name text NOT NULL,
    place_type text NOT NULL CHECK (place_type IN ('school', 'clinic', 'hospital', 'settlement', 'other')),
    location geography(Point, 4326) NOT NULL,
    verified boolean NOT NULL DEFAULT false,
    source_note text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, site_id) REFERENCES sites(tenant_id, id)
);
CREATE INDEX IF NOT EXISTS sensitive_places_geo ON sensitive_places USING gist(location);
CREATE INDEX IF NOT EXISTS sensitive_places_site_idx ON sensitive_places(tenant_id, site_id, verified);

CREATE TABLE IF NOT EXISTS case_links (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    site_id uuid NOT NULL,
    source_case_id uuid NOT NULL,
    target_case_id uuid NOT NULL,
    link_type text NOT NULL CHECK (link_type IN ('nearby_repeat', 'duplicate_candidate', 'related')),
    reason text NOT NULL,
    distance_m real,
    byte_match boolean NOT NULL DEFAULT false,
    actor_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (source_case_id <> target_case_id),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, site_id, source_case_id) REFERENCES cases(tenant_id, site_id, id),
    FOREIGN KEY (tenant_id, site_id, target_case_id) REFERENCES cases(tenant_id, site_id, id),
    FOREIGN KEY (tenant_id, actor_id) REFERENCES users(tenant_id, id)
);
CREATE UNIQUE INDEX IF NOT EXISTS case_links_pair_uniq ON case_links(tenant_id, LEAST(source_case_id, target_case_id), GREATEST(source_case_id, target_case_id));
CREATE INDEX IF NOT EXISTS case_links_source_idx ON case_links(tenant_id, site_id, source_case_id);
CREATE INDEX IF NOT EXISTS case_links_target_idx ON case_links(tenant_id, site_id, target_case_id);

ALTER TABLE cases ADD COLUMN IF NOT EXISTS priority_override_band text CHECK (priority_override_band IN ('inspect_first', 'routine', 'lower'));
ALTER TABLE cases ADD COLUMN IF NOT EXISTS priority_override_reason text;
ALTER TABLE cases ADD COLUMN IF NOT EXISTS priority_override_actor_id uuid;
ALTER TABLE cases ADD COLUMN IF NOT EXISTS priority_override_at timestamptz;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'cases_priority_override_actor_fk') THEN
        ALTER TABLE cases ADD CONSTRAINT cases_priority_override_actor_fk FOREIGN KEY (tenant_id, priority_override_actor_id) REFERENCES users(tenant_id, id);
    END IF;
END $$;

ALTER TABLE sensitive_places ENABLE ROW LEVEL SECURITY;
ALTER TABLE sensitive_places FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS scoped ON sensitive_places;
CREATE POLICY scoped ON sensitive_places
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

ALTER TABLE case_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE case_links FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS scoped ON case_links;
CREATE POLICY scoped ON case_links
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);
