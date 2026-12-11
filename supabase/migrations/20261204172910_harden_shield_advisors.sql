-- Preserve dashboard automatic RLS while preventing browser execution of its privileged helper.
DO $$ BEGIN
 IF to_regprocedure('public.rls_auto_enable()') IS NOT NULL THEN
  REVOKE EXECUTE ON FUNCTION public.rls_auto_enable() FROM PUBLIC,anon,authenticated;
 END IF;
END $$;
-- The tenant is constant for the transaction; evaluate it once per statement.
ALTER POLICY scoped ON shield.sites USING (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid)) WITH CHECK (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid));
ALTER POLICY scoped ON shield.devices USING (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid)) WITH CHECK (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid));
ALTER POLICY scoped ON shield.reports USING (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid)) WITH CHECK (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid));
ALTER POLICY scoped ON shield.cases USING (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid)) WITH CHECK (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid));
ALTER POLICY scoped ON shield.tasks USING (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid)) WITH CHECK (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid));
ALTER POLICY scoped ON shield.results USING (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid)) WITH CHECK (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid));
ALTER POLICY scoped ON shield.media_assets USING (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid)) WITH CHECK (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid));
ALTER POLICY scoped ON shield.evidence_links USING (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid)) WITH CHECK (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid));
ALTER POLICY scoped ON shield.case_events USING (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid)) WITH CHECK (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid));
ALTER POLICY scoped ON shield.audit_events USING (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid)) WITH CHECK (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid));
ALTER POLICY scoped ON shield.sync_operations USING (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid)) WITH CHECK (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid));
ALTER POLICY scoped ON shield.jobs USING (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid)) WITH CHECK (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid));
ALTER POLICY scoped ON shield.change_log USING (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid)) WITH CHECK (tenant_id=(select nullif(current_setting('app.tenant_id',true),'')::uuid));
-- Cover foreign-key lookups without duplicating useful leading-column indexes.
CREATE INDEX audit_events_tenant_actor_fk_idx ON shield.audit_events (tenant_id,actor_id);
CREATE INDEX case_events_tenant_actor_fk_idx ON shield.case_events (tenant_id,actor_id);
CREATE INDEX case_events_tenant_case_fk_idx ON shield.case_events (tenant_id,case_id);
CREATE INDEX cases_tenant_proof_actor_fk_idx ON shield.cases (tenant_id,proof_actor_id);
CREATE INDEX cases_tenant_site_primary_report_fk_idx ON shield.cases (tenant_id,site_id,primary_report_id);
CREATE INDEX devices_tenant_user_fk_idx ON shield.devices (tenant_id,user_id);
CREATE INDEX evidence_links_tenant_media_fk_idx ON shield.evidence_links (tenant_id,media_id);
CREATE INDEX evidence_links_tenant_result_fk_idx ON shield.evidence_links (tenant_id,result_id);
CREATE INDEX jobs_tenant_media_fk_idx ON shield.jobs (tenant_id,media_id);
CREATE INDEX media_assets_tenant_report_fk_idx ON shield.media_assets (tenant_id,report_id);
CREATE INDEX media_assets_tenant_task_fk_idx ON shield.media_assets (tenant_id,task_id);
CREATE INDEX media_assets_tenant_uploader_fk_idx ON shield.media_assets (tenant_id,uploader_id);
CREATE INDEX memberships_tenant_site_fk_idx ON shield.memberships (tenant_id,site_id);
CREATE INDEX memberships_tenant_user_fk_idx ON shield.memberships (tenant_id,user_id);
CREATE INDEX reports_tenant_reporter_fk_idx ON shield.reports (tenant_id,reporter_id);
CREATE INDEX results_tenant_case_task_fk_idx ON shield.results (tenant_id,case_id,task_id);
CREATE INDEX results_tenant_actor_fk_idx ON shield.results (tenant_id,actor_id);
CREATE INDEX results_tenant_task_fk_idx ON shield.results (tenant_id,task_id);
CREATE INDEX sessions_user_fk_idx ON shield.sessions (user_id);
CREATE INDEX tasks_tenant_site_case_fk_idx ON shield.tasks (tenant_id,site_id,case_id);
