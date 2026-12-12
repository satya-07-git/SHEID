# Secret Rotation Runbook

## Secrets Inventory
| Secret | Used By | Rotation Mechanism |
|---|---|---|
| `MEDIA_SIGNING_KEY` | `backend/app/security.py` | Dual-key window via `MEDIA_SIGNING_KEY_PREVIOUS` |
| `SHIELD_WORKER_TRIGGER_SECRET` | `backend/app/main.py` (`/api/v1/internal/worker`), Supabase `pg_cron` | Update edge/API env first, then update `pg_cron` trigger header |
| `SUPABASE_SECRET_KEY` | `backend/app/object_store.py`, `backend/app/invitations.py` | Rotate in Supabase Dashboard, update API/worker env, redeploy |
| `shield_app` / `shield_worker` DB passwords | `DATABASE_URL` | `ALTER ROLE ... WITH PASSWORD ...`, update env, restart pool |
| Google OAuth Client Secret | Supabase Auth provider config | Rotate in Google Cloud Console, update Supabase Auth |

## `MEDIA_SIGNING_KEY` Zero-Downtime Rotation
Signed media URLs have a 5-minute TTL (`300s`). Rotate without breaking in-flight downloads/uploads:
1. Copy the current `MEDIA_SIGNING_KEY` value into `MEDIA_SIGNING_KEY_PREVIOUS`.
2. Set `MEDIA_SIGNING_KEY` to a newly generated 32+ byte random secret (`openssl rand -hex 32`).
3. Deploy/restart the API so `signed_url()` signs with the new `KEY` while `verify_url()` accepts both `KEY` and `PREVIOUS_KEY`.
4. After 10 minutes (greater than the 360-second expiry ceiling), unset `MEDIA_SIGNING_KEY_PREVIOUS` and redeploy.

## Local Runtime Env Guard
`scripts/supabase_runtime.py` refuses to overwrite existing `.runtime/supabase-*.env` files. Archive or remove old `.runtime/supabase-*.env` files only after confirming no active local stack is using them.
