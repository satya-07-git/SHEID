# SHIELD Threat Model (Summary)

## Assets
- **Reporter & Staff PII**: User identities, email addresses, site memberships, and invitations.
- **Field Evidence**: Reports, geolocation coordinates, landmarks, and private original/derivative media objects.
- **Credentials & Signing Keys**: `MEDIA_SIGNING_KEY`, `SUPABASE_SECRET_KEY`, database role passwords, and worker trigger secrets.

## Trust Boundaries
1. **Browser / Offline PWA -> API (`backend/app/main.py`)**:
   - Untrusted client input; all mutations require verified identity (`actor()`), origin check, CSRF token, and capability/site checks.
   - Offline drafts/outbox in IndexedDB are owner-scoped and re-validated server-side on sync.
2. **API -> PostgreSQL (`backend/app/db.py`)**:
   - Connection pool sets `app.tenant_id` per transaction; `command()` enforces `Idempotency-Key` + payload digest locking.
3. **API / Worker -> External Services (Supabase Auth, Supabase Storage)**:
   - Outbound HTTPS origins are validated at startup; HTTP clients disable redirects (`follow_redirects=False`) and bound response sizes.

## Key Mitigations & Remaining Hardening Backlog
- **Implemented**: Strict CSP & `Permissions-Policy`, COOP/HSTS preload, AuthCallback fragment rejection, bounded outbox retries, MFA `aal2` enforcement on mutations/exports, and media URL signing.
- **Tracked Backlog**: Tightening legacy `USING (true)` RLS policies, scheduled backup/retention drills, API rate limiting in Supabase mode, and local JWKS verification.
