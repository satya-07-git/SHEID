-- Run after migration and data copy; contains no credentials.
DO $$
DECLARE
  leaked text;
  shield_count int;
  unprotected text;
  exposed_privs text;
BEGIN
  -- 1. Assert zero SHIELD tables leaked into public (catches tables created in public instead of shield).
  SELECT string_agg(table_name, ', ' ORDER BY table_name) INTO leaked
  FROM information_schema.tables
  WHERE table_schema = 'public'
    AND table_type = 'BASE TABLE'
    AND table_name <> 'spatial_ref_sys';
  IF leaked IS NOT NULL THEN
    RAISE EXCEPTION 'Unexpected tables found in public schema (possible search_path leak): %', leaked;
  END IF;

  -- 2. Assert expected SHIELD tables exist in shield.
  SELECT count(*) INTO shield_count
  FROM information_schema.tables
  WHERE table_schema = 'shield'
    AND table_type = 'BASE TABLE';
  IF shield_count NOT IN (29, 30) THEN
    RAISE EXCEPTION 'Expected 29 or 30 tables in shield schema, found %', shield_count;
  END IF;

  -- 3. Assert RLS is enabled and forced on every table in shield.
  SELECT string_agg(c.relname, ', ' ORDER BY c.relname) INTO unprotected
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = 'shield'
    AND c.relkind = 'r'
    AND (NOT c.relrowsecurity OR NOT c.relforcerowsecurity);
  IF unprotected IS NOT NULL THEN
    RAISE EXCEPTION 'Tables in shield missing RLS or FORCE RLS: %', unprotected;
  END IF;

  -- 4. Assert anon, authenticated, and PUBLIC have no privileges on shield tables.
  SELECT string_agg(grantee || ':' || table_name || ':' || privilege_type, ', ' ORDER BY table_name, grantee)
  INTO exposed_privs
  FROM information_schema.table_privileges
  WHERE table_schema = 'shield'
    AND grantee IN ('anon', 'authenticated', 'PUBLIC');
  IF exposed_privs IS NOT NULL THEN
    RAISE EXCEPTION 'Unexpected privileges on shield tables: %', exposed_privs;
  END IF;
END $$;

SELECT table_name
FROM information_schema.tables WHERE table_schema='shield' ORDER BY table_name;

SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname='shield' AND c.relkind='r' ORDER BY c.relname;

SELECT grantee,table_name,privilege_type FROM information_schema.table_privileges
WHERE table_schema='shield' AND grantee IN ('anon','authenticated','PUBLIC');

SELECT rolname,rolsuper,rolbypassrls FROM pg_roles WHERE rolname IN ('shield_app','shield_worker');

SELECT id,public,file_size_limit,allowed_mime_types FROM storage.buckets WHERE id='shield-evidence';

-- Must return no legacy live sessions. Supabase owns production authentication.
SELECT count(*) AS legacy_sessions FROM shield.sessions;
