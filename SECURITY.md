# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in SHIELD, please do not open a public GitHub issue with exploit details.

- Report vulnerabilities privately to the repository maintainers via GitHub Security Advisories (`Security` -> `Advisories` -> `Report a vulnerability`).
- Include steps to reproduce, affected files/routes, and potential impact.

## Security Design & Controls

- **Authentication & MFA**: Managed Supabase Auth with TOTP MFA (`aal2`) enforcement on mutating and export routes, live session revocation checks in `backend/app/security.py`, and origin/CSRF verification on state-changing requests.
- **Tenant & Site Isolation**: Server-side `actor()` role/site/capability enforcement paired with PostgreSQL `app.tenant_id` transaction scoping.
- **Media & Storage**: Private object storage (`LocalObjects` / `SupabaseObjects`) with HMAC-signed short-lived URLs, bounded streaming reads (`MAX_OBJECT_BYTES`), and EXIF-stripped re-encoding in `backend/app/worker.py`.
- **Transport & Browser Headers**: Strict CSP, `Permissions-Policy`, `Cross-Origin-Opener-Policy`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, and HSTS (`preload`).
