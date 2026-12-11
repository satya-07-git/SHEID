# Hosted P1 admin verification — 6 December 2026

Live application: https://shield-field-evidence.vercel.app

Deployment `dpl_F2UK4jt1fict88N5xkFy1H3fMGL9` was built from the reviewed source allowlist, health-checked before promotion, and promoted to production. Hosted migration `20261206130637_admin_p1` was applied before the release. Local migration remains `migrations/20261206114112_admin_p1.sql`.

## Completed behavior

- Admins invite new users with an explicit role, site and reason. Draft/send/retry/revoke states are versioned and audited. Provider acceptance is displayed separately from actual delivery. A repeated send command does not dispatch another message; ambiguous delivery requires explicit recovery.
- The recipient verifies their actual email, sees the proposed role/site, and explicitly accepts before a bound application account or membership is created. Email, identity subject, current inviter authority, expiry, active site and CSRF are checked on the server. Existing accounts use audited membership controls.
- Admins propose category, action-type, response-contact and default-deadline changes. A separately designated site owner publishes an immutable revision. Admin status alone grants no publication, reporting, case review or proof approval authority.
- New field drafts retain the prepared configuration revision and choice snapshot. Previously queued revisions, including original clients without a revision field, remain valid after a configuration change. Arbitrary choices are rejected.
- Owner bootstrap is restricted to existing active, Auth-bound users with both admin and reviewer memberships at the same site and creates an audit event. No operational role is added. Owner assignment is an identity-administrator operation, not a self-service elevation API.

## Evidence

**91 backend tests and 50 Chromium browser scenarios passed**, with no failed/skipped cases in the final complete runs. The TypeScript/Vite production build passed. Tests use disposable PostgreSQL/PostGIS databases; hosted authorization uses real managed sessions.

**16 live P1 checks passed** in an isolated synthetic tenant and two sites:

1. Real admin UI created and sent one invitation to an owner-controlled test alias.
2. The actual invitation email arrived in the connected mailbox.
3. Its received link verified the email; explicit recipient confirmation opened the reporter workspace.
4. The invitation remained unaccepted and had no membership before confirmation.
5. Recipient admin and unassigned-site requests were denied.
6. Admin self-promotion was denied.
7. UI role assignment was visible immediately to the recipient's existing session.
8. UI second-site assignment enabled that site's bootstrap.
9. A configuration proposal left the published field configuration unchanged.
10. An administrator without the site's explicit owner grant could not publish.
11. Owner UI publication changed categories, action types, 12/36-hour deadlines and response instructions.
12. Both original revision 1 and custom revision 2 reports were accepted.
13. A forged category was rejected.
14. Revoking both site-A field roles immediately blocked site A while site B stayed permitted.
15. Configuration ownership did not permit the administrator to read the case queue.

The machine report groups the email/link/workspace assertions separately, totaling 16 checks. Verification was completed across bounded reruns. Two verifier assumptions were corrected: session data exposes `id` directly, and the actual queue endpoint is `/cases`. Neither required a product change; actual email acceptance had already succeeded before the verifier session-shape error. Screenshots and machine evidence remain private under `.runtime/hosted-p1-*` and `.runtime/p1-*`; invitation links and sessions are not published.

## Cleanup and integrity

Both exact temporary Auth identities were removed after disabling their application users, memberships, owner grants and two sites. The accepted invitation, configuration revisions, membership/audit history and two synthetic reports remain for accountability. No active or Auth-bound P1 test users or active test memberships remain. The original active Auth-bound account count returned to one.

Before this P1 check: 2,227 reports/cases and 3,523 case events. After: 2,229 reports/cases and 3,525 events, with exactly two added reports in the isolated P1 tenant. Existing operational evidence was retained.

All 25 private application tables enforce RLS; the evidence bucket remains private. Final deployment error-log scan returned zero entries. Supabase advisors show no new security warnings: the existing leaked-password-protection warning remains, plus intentional deny-all legacy-table notices. Its remediation is documented in [Supabase password security](https://supabase.com/docs/guides/auth/password-security#password-strength-and-leaked-password-protection).

## Contract and remaining gates

Invitation endpoints: `GET/POST /api/v1/access/invitations`, `POST /api/v1/access/invitations/{id}/send`, `POST /api/v1/access/invitations/{id}/revoke`, `GET /api/v1/invitations/preview`, `POST /api/v1/invitations/accept`.

Configuration endpoints: `GET /api/v1/sites/{id}/configuration`, `POST /api/v1/sites/{id}/configuration/proposals`, `POST /api/v1/sites/{id}/configuration/{version}/publish`. Mutations require current authority, allowed Origin, CSRF and stable command identity; versioned admin commands also require expected revision and a reason.

E15's invitation, membership and approved operational-configuration scope is implemented and live verified. Real team onboarding, physical Android/offline and assistive/outdoor/Odia acceptance, MFA, retention policy ownership and wider pilot/recovery gates remain independent. Online revocation cannot remotely erase a disconnected device's cached evidence.
