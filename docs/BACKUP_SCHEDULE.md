# Backup Schedule, Restore Drill & Network Egress

## Schedule & Targets
- **Frequency**: Weekly automated capture + monthly restore verification drill.
- **RPO Target**: 24 hours (database + Supabase Storage objects).
- **RTO Target**: 2 hours (restore into a clean PostgreSQL/PostGIS + Storage environment).
- **Retention**: Retain the last 4 weekly backups and 3 monthly snapshots.

## Procedure
1. **Capture** (using `scripts/supabase_backup.py`):
   - Run backup into an encrypted, access-controlled archive directory.
2. **Verify Restore** (using `scripts/restore_check.py`):
   - Restore into a disposable PostgreSQL database (never the live database).
   - Verify row counts, referenced private `media_assets` objects + SHA-256 checksums, and RLS policies.
3. **Record Drill**:
   - Log timestamp, backup ID, duration, and verification outcome in the operations log.

## Supabase Network Restrictions & Vercel Egress
- Vercel serverless functions use dynamic outbound IPs unless Static IPs are enabled on the Vercel team/enterprise plan.
- When `network_restrictions.enabled` is `false` in `supabase/config.jsonc`, database access remains protected by SCRAM-SHA-256 credentials, SSL, and least-privilege `shield_app`/`shield_worker` roles. Enable IP allowlisting in Supabase once static egress IPs are provisioned.
