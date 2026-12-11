-- Run after migration and data copy; contains no credentials.
SELECT table_name
FROM information_schema.tables WHERE table_schema='shield' ORDER BY table_name;
DO $$
DECLARE
  leaked text;
BEGIN
  SELECT string_agg(table_name, ', ' ORDER BY table_name) INTO leaked
  FROM information_schema.tables
  WHERE table_schema='public'
    AND table_name IN (
      SELECT table_name FROM information_schema.tables WHERE table_schema='shield'
    );
  IF leaked IS NOT NULL THEN
    RAISE EXCEPTION 'SHIELD tables leaked into public schema: %', leaked;
  END IF;
END $$;
SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname='shield' AND c.relkind='r' ORDER BY c.relname;
SELECT grantee,table_name,privilege_type FROM information_schema.table_privileges
WHERE table_schema='shield' AND grantee IN ('anon','authenticated','PUBLIC');
SELECT rolname,rolsuper,rolbypassrls FROM pg_roles WHERE rolname IN ('shield_app','shield_worker');
SELECT id,public,file_size_limit,allowed_mime_types FROM storage.buckets WHERE id='shield-evidence';
-- Must return no legacy live sessions. Supabase owns production authentication.
SELECT count(*) AS legacy_sessions FROM shield.sessions;
