ALTER TABLE shield.jobs DROP CONSTRAINT IF EXISTS jobs_status_check;
ALTER TABLE shield.jobs ADD CONSTRAINT jobs_status_check CHECK (status IN ('pending','running','completed','failed'));

ALTER TABLE shield.jobs DROP CONSTRAINT IF EXISTS jobs_kind_check;
ALTER TABLE shield.jobs ADD CONSTRAINT jobs_kind_check CHECK (kind IN ('media.validate'));

ALTER TABLE shield.media_assets DROP CONSTRAINT IF EXISTS media_assets_mime_check;
ALTER TABLE shield.media_assets ADD CONSTRAINT media_assets_mime_check CHECK (mime IN ('image/jpeg','image/png'));

ALTER TABLE shield.results DROP CONSTRAINT IF EXISTS results_kind_check;
ALTER TABLE shield.results ADD CONSTRAINT results_kind_check CHECK (kind IN ('inspection','action'));

CREATE INDEX IF NOT EXISTS sessions_expires_at_idx ON shield.sessions(expires_at);
CREATE INDEX IF NOT EXISTS audit_events_tenant_created_at_idx ON shield.audit_events(tenant_id,created_at);
CREATE INDEX IF NOT EXISTS sync_operations_created_at_idx ON shield.sync_operations(created_at);
CREATE INDEX IF NOT EXISTS private_exports_expires_at_idx ON shield.private_exports(expires_at);
CREATE INDEX IF NOT EXISTS invitations_expires_at_idx ON shield.invitations(expires_at);

GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA shield TO shield_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA shield GRANT EXECUTE ON FUNCTIONS TO shield_app;
