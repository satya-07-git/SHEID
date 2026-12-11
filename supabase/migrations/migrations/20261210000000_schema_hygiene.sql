-- Align local schema indexes, constraints, RLS policies, and function ACLs with hosted supabase/migrations.
ALTER TABLE jobs DROP CONSTRAINT IF EXISTS jobs_status_check;
ALTER TABLE jobs ADD CONSTRAINT jobs_status_check CHECK (status IN ('pending','running','completed','failed'));

ALTER TABLE jobs DROP CONSTRAINT IF EXISTS jobs_kind_check;
ALTER TABLE jobs ADD CONSTRAINT jobs_kind_check CHECK (kind IN ('media.validate'));

ALTER TABLE media_assets DROP CONSTRAINT IF EXISTS media_assets_mime_check;
ALTER TABLE media_assets ADD CONSTRAINT media_assets_mime_check CHECK (mime IN ('image/jpeg','image/png'));

ALTER TABLE results DROP CONSTRAINT IF EXISTS results_kind_check;
ALTER TABLE results ADD CONSTRAINT results_kind_check CHECK (kind IN ('inspection','action'));

CREATE INDEX IF NOT EXISTS audit_events_tenant_actor_fk_idx ON audit_events (tenant_id,actor_id);
CREATE INDEX IF NOT EXISTS case_events_tenant_actor_fk_idx ON case_events (tenant_id,actor_id);
CREATE INDEX IF NOT EXISTS case_events_tenant_case_fk_idx ON case_events (tenant_id,case_id);
CREATE INDEX IF NOT EXISTS cases_tenant_proof_actor_fk_idx ON cases (tenant_id,proof_actor_id);
CREATE INDEX IF NOT EXISTS cases_tenant_site_primary_report_fk_idx ON cases (tenant_id,site_id,primary_report_id);
CREATE INDEX IF NOT EXISTS devices_tenant_user_fk_idx ON devices (tenant_id,user_id);
CREATE INDEX IF NOT EXISTS evidence_links_tenant_media_fk_idx ON evidence_links (tenant_id,media_id);
CREATE INDEX IF NOT EXISTS evidence_links_tenant_result_fk_idx ON evidence_links (tenant_id,result_id);
CREATE INDEX IF NOT EXISTS jobs_tenant_media_fk_idx ON jobs (tenant_id,media_id);
CREATE INDEX IF NOT EXISTS media_assets_tenant_report_fk_idx ON media_assets (tenant_id,report_id);
CREATE INDEX IF NOT EXISTS media_assets_tenant_task_fk_idx ON media_assets (tenant_id,task_id);
CREATE INDEX IF NOT EXISTS media_assets_tenant_uploader_fk_idx ON media_assets (tenant_id,uploader_id);
CREATE INDEX IF NOT EXISTS memberships_tenant_site_fk_idx ON memberships (tenant_id,site_id);
CREATE INDEX IF NOT EXISTS memberships_tenant_user_fk_idx ON memberships (tenant_id,user_id);
CREATE INDEX IF NOT EXISTS reports_tenant_reporter_fk_idx ON reports (tenant_id,reporter_id);
CREATE INDEX IF NOT EXISTS results_tenant_case_task_fk_idx ON results (tenant_id,case_id,task_id);
CREATE INDEX IF NOT EXISTS results_tenant_actor_fk_idx ON results (tenant_id,actor_id);
CREATE INDEX IF NOT EXISTS results_tenant_task_fk_idx ON results (tenant_id,task_id);
CREATE INDEX IF NOT EXISTS sessions_user_fk_idx ON sessions (user_id);
CREATE INDEX IF NOT EXISTS tasks_tenant_site_case_fk_idx ON tasks (tenant_id,site_id,case_id);

CREATE INDEX IF NOT EXISTS sessions_expires_at_idx ON sessions(expires_at);
CREATE INDEX IF NOT EXISTS audit_events_tenant_created_at_idx ON audit_events(tenant_id,created_at);
CREATE INDEX IF NOT EXISTS sync_operations_created_at_idx ON sync_operations(created_at);
CREATE INDEX IF NOT EXISTS private_exports_expires_at_idx ON private_exports(expires_at);
CREATE INDEX IF NOT EXISTS invitations_expires_at_idx ON invitations(expires_at);

ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenants FORCE ROW LEVEL SECURITY;

ALTER TABLE sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE sessions FORCE ROW LEVEL SECURITY;

ALTER TABLE login_attempts ENABLE ROW LEVEL SECURITY;
ALTER TABLE login_attempts FORCE ROW LEVEL SECURITY;

ALTER TABLE schema_migrations ENABLE ROW LEVEL SECURITY;
ALTER TABLE schema_migrations FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS server_p1_user_read ON users;
DROP POLICY IF EXISTS server_identity_read ON users;
DROP POLICY IF EXISTS server_tenant_read ON tenants;
DROP POLICY IF EXISTS local_session_access ON sessions;
DROP POLICY IF EXISTS local_login_attempt_access ON login_attempts;

DO $$
DECLARE
  has_app boolean := EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'shield_app');
  has_worker boolean := EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'shield_worker');
BEGIN
  IF has_app THEN
    EXECUTE 'CREATE POLICY server_identity_read ON users FOR SELECT TO shield_app USING (true)';
    EXECUTE 'CREATE POLICY local_session_access ON sessions FOR ALL TO shield_app USING (true) WITH CHECK (true)';
    EXECUTE 'CREATE POLICY local_login_attempt_access ON login_attempts FOR ALL TO shield_app USING (true) WITH CHECK (true)';
    EXECUTE 'REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC';
    EXECUTE 'GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO shield_app';
    EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT EXECUTE ON FUNCTIONS TO shield_app';
  ELSE
    EXECUTE 'CREATE POLICY server_identity_read ON users FOR SELECT USING (true)';
    EXECUTE 'CREATE POLICY local_session_access ON sessions FOR ALL USING (true) WITH CHECK (true)';
    EXECUTE 'CREATE POLICY local_login_attempt_access ON login_attempts FOR ALL USING (true) WITH CHECK (true)';
  END IF;

  IF has_app AND has_worker THEN
    EXECUTE 'CREATE POLICY server_tenant_read ON tenants FOR SELECT TO shield_app, shield_worker USING (true)';
  ELSE
    EXECUTE 'CREATE POLICY server_tenant_read ON tenants FOR SELECT USING (true)';
  END IF;

  IF to_regclass('sensitive_places') IS NOT NULL THEN
    EXECUTE 'DROP POLICY IF EXISTS scoped ON sensitive_places';
    IF has_app AND has_worker THEN
      EXECUTE $pol$
        CREATE POLICY scoped ON sensitive_places TO shield_app, shield_worker
        USING (tenant_id = nullif((select current_setting('app.tenant_id', true)), '')::uuid)
        WITH CHECK (tenant_id = nullif((select current_setting('app.tenant_id', true)), '')::uuid)
      $pol$;
    ELSE
      EXECUTE $pol$
        CREATE POLICY scoped ON sensitive_places
        USING (tenant_id = nullif((select current_setting('app.tenant_id', true)), '')::uuid)
        WITH CHECK (tenant_id = nullif((select current_setting('app.tenant_id', true)), '')::uuid)
      $pol$;
    END IF;
  END IF;
END $$;