# Role and site access contract

This change follows the five supplied product documents and the canonical backlog. Document 05 sections 4 and 14 take precedence when earlier role tables differ (for example, admin status alone never permits source reporting). Memberships come from the database after identity verification. Browser role selectors, URL changes and identity-provider user metadata grant no authority.

| Role | Default workspace | Permitted work | Restrictions |
| --- | --- | --- | --- |
| Reporter | `/app/report` | Create observations at permitted sites; own receipts; offline sync | No other reporter's records, task proof or review queue |
| Inspector | `/app/tasks` | Assigned inspection and mitigation tasks; create observations | Must match current assignment, site and task kind |
| Contractor | `/app/tasks` | Assigned mitigation results and evidence; sync | No inspection or source-report creation without an additional operational grant |
| Reviewer | `/console/review` | Site review, assignment, independent closure, rework, reopen; own observations in field workspace | No task execution without a separate inspector/contractor assignment; no review of own proof |
| Tenant admin | `/console/access` | Invite users, manage site memberships and propose versioned configuration at administrated sites | No implicit operational read/write; no self-promotion or self-revocation |

An account with several legitimate roles gets a field/console switch and only the navigation allowed by the server's capabilities. Roles at site A never grant actions at site B. Reporting has an explicit permitted-site selector. Unknown roles and actions fail closed. Unconfigured accounts retain the blocking recovery screen.

## Epic traceability

| Epic / feature | Change |
| --- | --- |
| E01 / FEAT-01, FEAT-14 | Central backend capabilities; current server memberships and default destination in session; tenant/site/resource checks; field-device default deny |
| E04 / FEAT-05 | Proof read/upload/finalization checks use assignment **and task kind**; fresh identity/role check before publishing a slow upload; originals remain uploader/reviewer scoped |
| E05 / FEAT-10, FEAT-11 | Reviewer queue stays server scoped; case detail includes permitted state-dependent actions; active role-qualified assignees |
| E06 / FEAT-12, FEAT-13, FEAT-14 | Inspection/mitigation execution and closure requests require the current matching assignment; independent review enforced server side and reflected in UI |
| E13 / FEAT-01 | Canonical destinations, role-aware menus, field/console switch, denied direct URLs and online membership renewal |
| E14 / FEAT-07, FEAT-08 | Own receipts exclude staff-proof metadata; revocation and expired sessions preserve unsent intent; automatic access renewal respects persisted sign-in pauses |
| E15 / FEAT-21 | Audited invitations, grant/revoke, explicit recipient acceptance, versioned configuration proposals and owner publication |

Source references: Document 01 response/accountability loop; Document 02 §7/§10–12 role journeys and offline identity limits; Document 03 authentication/authorization matrix and API contracts; Document 04 §18 resource-level authorization; Document 05 §4/§14 and FEAT-01/14/21. `planning/PLAN.md` remains the release/dependency authority. E15 implementation and hosted verification are recorded in [P1 verification](HOSTED_P1_VERIFICATION.md); wider pilot gates remain separate.

## Server contract

- `GET /api/v1/session` returns each active membership with its capabilities and a default route. The API resolves these anew for every request. The frontend renews online membership on focus, reconnect and a bounded timer; an expired-session pause suppresses background reauthentication until explicit recovery.
- `GET /api/v1/cases/{id}` and `GET /api/v1/tasks/{id}` return `allowed_actions`, derived from current actor, resource relationships and case/task state. Mutations still independently enforce role, state, version, proof readiness and separation of duties.
- `GET /api/v1/access?site_id=…&q=…&cursor=…` requires site `tenant_admin`. Returns up to 50 invited tenant accounts, only the selected site's memberships, canonical role capabilities and 30 recent site changes. Searches are bounded; passwords, provider IDs and operational reports are excluded.
- `POST /api/v1/access/memberships` requires `site_id`, `user_id`, canonical `role`, boolean `active`, `expected_version` and a nonblank `reason`. Version 0 denotes an absent membership. Revocation preserves the row and increments its version. A disabled identity cannot receive a new grant.
- Grants/revocations require allowed Origin, current session CSRF and a stable UUID `Idempotency-Key`. Replaying identical input returns its original response; changed input or a stale membership version returns 409. Caller tenant fields and unsupported roles are rejected.
- Administration serializes changes per site and rechecks the administrator's active membership after taking that lock, before any mutation/replay. This access-only lock precedes the existing command lock; other domain routes never acquire it. Domain/audit/replay writes commit together. Another site administrator must modify the caller's roles, preventing self-promotion and self-removal of the only administrator.
- `membership_changes` is append-only for the application role, with tenant RLS, scoped foreign keys, actor, previous/new state, reason and revision. A separate general audit event links the change and request ID. Snapshots and transfers include this table; prior archives retain their original reviewed migration prefix.

## Migration and runtime

Local migrations: `migrations/004_role_access.sql`, with grants in `scripts/setup.py`. Hosted migration: `supabase/migrations/20261206110320_role_access.sql`. Apply the matching migration **before** running the updated API/UI. Existing memberships begin at version 1; no roles or evidence are granted/changed by the migration. Hosted application data stays in private `shield`, inaccessible to browser database roles.

Verification uses disposable local databases and a separate browser server, preserving the active hosted preview and original source evidence. Hosted migration `20261206110320_role_access` and deployment `dpl_D117wA9UpVpTXHtRNsNpCKAraEuj` are now applied/promoted. See [live verification and cleanup](HOSTED_ROLE_ACCESS_VERIFICATION.md).

## P1 invitation and configuration completion

New-user invitations, verified explicit acceptance, role/site assignment and immutable category/action/response configuration are deployed. Only a designated site owner can publish an admin proposal; admin status alone grants no proof approval. Original queued revisions remain valid. See [contracts, live evidence and remaining pilot gates](HOSTED_P1_VERIFICATION.md). Export, MFA and retention governance remain separate. Offline copies cannot be instantly recalled.

## Verification — 6 December 2026

80 backend tests and 47 Chromium browser tests passed, with no failed/skipped browser scenarios. TypeScript/Vite production build and canonical planning validation passed. Coverage includes real tenant RLS, task-role changes, reserved proof revocation, transactional membership/audit rollback, idempotent grants, forged roles, stale versions, managed-identity schema grants, persisted sign-in pauses, the four-role response loop, and admin grant/revoke reflected in another actor's existing session. Existing archive format recovery remains covered. Desktop and 360px policy previews were inspected in `docs/ui/access-desktop.png` and `docs/ui/access-policy-mobile.png`.

Reproduce without targeting the active product/source database:

```bash
set -a
source .runtime/env
set +a
.venv/bin/python scripts/check_access.py --suite all
```

The runner only accepts loopback PostgreSQL URLs, uses new disposable databases/media, refuses product port 4180, and stops its own API/worker before dropping its own database. It preserves generated demo account credentials. Reports remain private under `.runtime/rbac-backend-results.xml` and `.runtime/browser-results.json`. These checks do not constitute physical Android acceptance or a production security certification.

## Hosted completion — 6 December 2026

The migration and production rollout are complete. Real managed sessions verified five roles plus four boundary accounts, 15 API check groups and nine browser workspaces; the test identities were removed afterward. The Vercel routing adapter fixes strict own-report lookup without accepting caller authority fields. Updated backend verification passed 87 tests. [Full hosted evidence and limitations](HOSTED_ROLE_ACCESS_VERIFICATION.md).

Current P1 verification supersedes the historical counts above: **91 backend tests, 50 browser scenarios and 16 live P1 checks passed**. Production deployment: `dpl_F2UK4jt1fict88N5xkFy1H3fMGL9`; hosted migration: `20261206130637_admin_p1`.
