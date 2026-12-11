-- Operational scheduler only. Application recovery restores the private domain
-- schema separately; scheduler credentials are provisioned into Vault at deploy.
CREATE EXTENSION IF NOT EXISTS pg_cron;
CREATE EXTENSION IF NOT EXISTS pg_net WITH SCHEMA extensions;
