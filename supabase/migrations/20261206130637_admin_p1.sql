CREATE TABLE shield.invitations(
 id uuid PRIMARY KEY,tenant_id uuid NOT NULL,site_id uuid NOT NULL,email text NOT NULL,display_name text NOT NULL,
 role text NOT NULL CHECK(role IN ('reporter','inspector','contractor','reviewer','tenant_admin')),
 status text NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','sending','sent','delivery_uncertain','failed','accepted','revoked')),
 version integer NOT NULL DEFAULT 1,created_by uuid NOT NULL,provider_auth_id uuid,accepted_user_id uuid,
 attempt_id uuid,last_sent_at timestamptz,expires_at timestamptz NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),
 reason text NOT NULL,last_error text,UNIQUE(tenant_id,id),
 FOREIGN KEY(tenant_id,site_id) REFERENCES shield.sites(tenant_id,id),FOREIGN KEY(tenant_id,created_by) REFERENCES shield.users(tenant_id,id),
 FOREIGN KEY(tenant_id,accepted_user_id) REFERENCES shield.users(tenant_id,id)
);
CREATE UNIQUE INDEX invitations_pending_email ON shield.invitations(lower(email)) WHERE status NOT IN ('accepted','revoked');
CREATE INDEX ON shield.invitations(tenant_id,site_id,created_at DESC);CREATE INDEX ON shield.invitations(tenant_id,created_by);CREATE INDEX ON shield.invitations(tenant_id,accepted_user_id);
CREATE TABLE shield.invitation_events(id uuid PRIMARY KEY,tenant_id uuid NOT NULL,invitation_id uuid NOT NULL,actor_id uuid NOT NULL,action text NOT NULL,version integer NOT NULL,reason text NOT NULL,occurred_at timestamptz NOT NULL DEFAULT now(),FOREIGN KEY(tenant_id,invitation_id) REFERENCES shield.invitations(tenant_id,id),FOREIGN KEY(tenant_id,actor_id) REFERENCES shield.users(tenant_id,id));
CREATE INDEX ON shield.invitation_events(tenant_id,invitation_id);CREATE INDEX ON shield.invitation_events(tenant_id,actor_id);
CREATE TABLE shield.site_config_owners(tenant_id uuid NOT NULL,site_id uuid NOT NULL,user_id uuid NOT NULL,active boolean NOT NULL DEFAULT true,PRIMARY KEY(site_id,user_id),FOREIGN KEY(tenant_id,site_id) REFERENCES shield.sites(tenant_id,id),FOREIGN KEY(tenant_id,user_id) REFERENCES shield.users(tenant_id,id));
CREATE INDEX ON shield.site_config_owners(tenant_id,user_id);CREATE INDEX ON shield.site_config_owners(tenant_id,site_id);
CREATE TABLE shield.site_config_versions(tenant_id uuid NOT NULL,site_id uuid NOT NULL,version integer NOT NULL CHECK(version>=2),base_version integer NOT NULL,configuration jsonb NOT NULL,actor_id uuid NOT NULL,reason text NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(site_id,version),UNIQUE(tenant_id,site_id,version),FOREIGN KEY(tenant_id,site_id) REFERENCES shield.sites(tenant_id,id),FOREIGN KEY(tenant_id,actor_id) REFERENCES shield.users(tenant_id,id));
CREATE INDEX ON shield.site_config_versions(tenant_id,actor_id);
CREATE TABLE shield.site_config_publications(tenant_id uuid NOT NULL,site_id uuid NOT NULL,version integer NOT NULL,prior_version integer NOT NULL,actor_id uuid NOT NULL,reason text NOT NULL,published_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(site_id,version),CHECK(version>prior_version),FOREIGN KEY(tenant_id,site_id,version) REFERENCES shield.site_config_versions(tenant_id,site_id,version),FOREIGN KEY(tenant_id,actor_id) REFERENCES shield.users(tenant_id,id));
CREATE INDEX ON shield.site_config_publications(tenant_id,actor_id);CREATE INDEX ON shield.site_config_publications(tenant_id,site_id,version);
ALTER TABLE shield.reports ADD COLUMN config_revision integer NOT NULL DEFAULT 1;
ALTER TABLE shield.reports DROP CONSTRAINT reports_category_check;
ALTER TABLE shield.reports ADD CHECK(category ~ '^[a-z][a-z0-9_]{0,63}$');
-- Only an already bound, explicitly dual-role administrator/reviewer is bootstrapped
-- as configuration owner. This grants no new operational or closure role.
WITH designated AS (INSERT INTO shield.site_config_owners(tenant_id,site_id,user_id)
 SELECT DISTINCT a.tenant_id,a.site_id,a.user_id FROM shield.memberships a JOIN shield.memberships r ON r.user_id=a.user_id AND r.site_id=a.site_id JOIN shield.users u ON u.id=a.user_id
 WHERE a.role='tenant_admin' AND a.active AND r.role='reviewer' AND r.active AND u.active AND u.auth_user_id IS NOT NULL RETURNING tenant_id,site_id,user_id)
 INSERT INTO shield.audit_events(id,tenant_id,actor_id,action,resource_id,request_id) SELECT gen_random_uuid(),tenant_id,user_id,'configuration_owner_bootstrap',site_id,gen_random_uuid() FROM designated;
ALTER TABLE shield.users ENABLE ROW LEVEL SECURITY;ALTER TABLE shield.users FORCE ROW LEVEL SECURITY;
-- Local installations need the same identity lookup policy as the hosted baseline.
CREATE POLICY tenant_p1_user_insert ON shield.users FOR INSERT WITH CHECK(tenant_id=nullif((select current_setting('app.tenant_id',true)),'')::uuid);
ALTER TABLE shield.invitations ENABLE ROW LEVEL SECURITY;ALTER TABLE shield.invitations FORCE ROW LEVEL SECURITY;
CREATE POLICY server_invitation_read ON shield.invitations FOR SELECT USING(true);
CREATE POLICY invitation_insert ON shield.invitations FOR INSERT WITH CHECK(tenant_id=nullif((select current_setting('app.tenant_id',true)),'')::uuid);
CREATE POLICY invitation_update ON shield.invitations FOR UPDATE USING(tenant_id=nullif((select current_setting('app.tenant_id',true)),'')::uuid) WITH CHECK(tenant_id=nullif((select current_setting('app.tenant_id',true)),'')::uuid);
ALTER TABLE shield.invitation_events ENABLE ROW LEVEL SECURITY;ALTER TABLE shield.invitation_events FORCE ROW LEVEL SECURITY;
CREATE POLICY scoped ON shield.invitation_events USING(tenant_id=nullif((select current_setting('app.tenant_id',true)),'')::uuid) WITH CHECK(tenant_id=nullif((select current_setting('app.tenant_id',true)),'')::uuid);
ALTER TABLE shield.site_config_owners ENABLE ROW LEVEL SECURITY;ALTER TABLE shield.site_config_owners FORCE ROW LEVEL SECURITY;
CREATE POLICY scoped ON shield.site_config_owners USING(tenant_id=nullif((select current_setting('app.tenant_id',true)),'')::uuid) WITH CHECK(tenant_id=nullif((select current_setting('app.tenant_id',true)),'')::uuid);
ALTER TABLE shield.site_config_versions ENABLE ROW LEVEL SECURITY;ALTER TABLE shield.site_config_versions FORCE ROW LEVEL SECURITY;
CREATE POLICY scoped ON shield.site_config_versions USING(tenant_id=nullif((select current_setting('app.tenant_id',true)),'')::uuid) WITH CHECK(tenant_id=nullif((select current_setting('app.tenant_id',true)),'')::uuid);
ALTER TABLE shield.site_config_publications ENABLE ROW LEVEL SECURITY;ALTER TABLE shield.site_config_publications FORCE ROW LEVEL SECURITY;
CREATE POLICY scoped ON shield.site_config_publications USING(tenant_id=nullif((select current_setting('app.tenant_id',true)),'')::uuid) WITH CHECK(tenant_id=nullif((select current_setting('app.tenant_id',true)),'')::uuid);

GRANT INSERT ON shield.users TO shield_app;
GRANT SELECT,INSERT,UPDATE ON shield.invitations TO shield_app;
GRANT SELECT ON shield.site_config_owners TO shield_app;
GRANT SELECT,INSERT ON shield.invitation_events,shield.site_config_versions,shield.site_config_publications TO shield_app;
REVOKE ALL ON shield.invitations,shield.invitation_events,shield.site_config_owners,shield.site_config_versions,shield.site_config_publications FROM PUBLIC,anon,authenticated;
