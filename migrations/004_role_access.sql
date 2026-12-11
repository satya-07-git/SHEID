ALTER TABLE memberships ADD COLUMN version integer NOT NULL DEFAULT 1 CHECK(version>=1);
CREATE TABLE membership_changes(
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    site_id uuid NOT NULL,
    user_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    role text NOT NULL CHECK(role IN ('reporter','inspector','contractor','reviewer','tenant_admin')),
    active boolean NOT NULL,
    previous_active boolean,
    version integer NOT NULL CHECK(version>=1),
    reason text NOT NULL CHECK(length(trim(reason))>0),
    occurred_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(tenant_id,site_id) REFERENCES sites(tenant_id,id),
    FOREIGN KEY(tenant_id,user_id) REFERENCES users(tenant_id,id),
    FOREIGN KEY(tenant_id,actor_id) REFERENCES users(tenant_id,id),
    UNIQUE(user_id,site_id,role,version)
);
CREATE INDEX ON membership_changes(tenant_id,site_id,occurred_at DESC,id DESC);
CREATE INDEX ON membership_changes(tenant_id,user_id);
CREATE INDEX ON membership_changes(tenant_id,actor_id);
ALTER TABLE membership_changes ENABLE ROW LEVEL SECURITY;
ALTER TABLE membership_changes FORCE ROW LEVEL SECURITY;
CREATE POLICY scoped ON membership_changes USING(tenant_id=nullif((select current_setting('app.tenant_id',true)),'')::uuid) WITH CHECK(tenant_id=nullif((select current_setting('app.tenant_id',true)),'')::uuid);
-- Identity lookup keeps its existing SELECT policy; writes must stay tenant-scoped.
ALTER TABLE memberships ENABLE ROW LEVEL SECURITY;
ALTER TABLE memberships FORCE ROW LEVEL SECURITY;
CREATE POLICY server_membership_read ON memberships FOR SELECT USING(true);
CREATE POLICY tenant_membership_insert ON memberships FOR INSERT WITH CHECK(tenant_id=nullif((select current_setting('app.tenant_id',true)),'')::uuid);
CREATE POLICY tenant_membership_update ON memberships FOR UPDATE USING(tenant_id=nullif((select current_setting('app.tenant_id',true)),'')::uuid) WITH CHECK(tenant_id=nullif((select current_setting('app.tenant_id',true)),'')::uuid);
