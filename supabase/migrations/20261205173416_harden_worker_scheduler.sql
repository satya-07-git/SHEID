-- Best-effort revocation: these objects are owned by managed supabase_admin.
-- Hosted postgres cannot revoke that owner's grants. Do not rely on these ACLs
-- for secrecy: the deployed scheduler sends only a 90-second HMAC, never its key.
REVOKE ALL ON ALL TABLES IN SCHEMA net FROM PUBLIC,anon,authenticated,shield_app,shield_worker;
REVOKE ALL ON SCHEMA net FROM PUBLIC,anon,authenticated,shield_app,shield_worker;
