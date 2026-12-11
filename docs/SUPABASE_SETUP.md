# Supabase setup and cutover

Status (2026-12-05): **hosted cutover completed**. Google OAuth and email OTP work; the main app on port 4180 and preview on 4181 use Supabase Auth/private Postgres/private Storage. Migrated source reports and photos are visible in the review workspace. Earlier pending-status sections below are historical setup notes; the final acceptance record at the end supersedes them.

## What is wired

- Supabase Auth: Google OAuth with PKCE and invited eight-digit email OTP. The backend verifies every provider token with Auth, then checks the live session/account state through a private boolean helper that respects the server's verified subject. Supabase-owned Auth tables retain RLS and are not directly readable by the runtime role.
- SHIELD permission checks: roles, site/tenant scope, assignment, ownership and independent closure remain database-controlled. `user_metadata` never grants authority. An authenticated but unassigned account is blocked.
- Database: an empty-project baseline in `supabase/migrations` creates the complete domain in private `shield`, with PostGIS in `extensions`, least-privilege runtime roles, RLS on all 19 application tables, restrictive grants and fixed trigger search paths. The `shield` schema must stay out of Data API exposed schemas.
- Storage: private `shield-evidence` bucket, JPEG/PNG and 5 MB limits; server-only secret key. Every upload/download still passes SHIELD's current role/site/task checks. Source bytes and derivatives live in Storage after cutover. No public bucket or transferable Storage bearer link is introduced.
- Offline: IndexedDB drafts, actor UUIDs, frozen command IDs, ownership checks and retry semantics remain in the app. First login and provider refresh need connectivity.
- Runtime: `infra/compose.supabase.yaml` runs the API and image worker against Supabase. The workflow API and image-validation worker are still required; Supabase does not automatically execute this existing Python application.

## User account steps

Do not paste passwords, OAuth secrets or database connection strings into chat.

1. Sign in to Supabase in the open dashboard, or install and connect the Supabase plugin in Codex so its project tools become available.
2. Use the existing SHIELD project `kvfqyzvwvunmtptvsatb`; do not create another project. Its database password remains owner-managed. No paid plan/add-on is required by this integration.
3. For Google, use Google Cloud → Google Auth Platform → Branding/Audience/Data Access to set up the application, then Clients → Create client → Web application. Add the actual app origin and the project's exact Supabase callback URL from Authentication → Sign In / Providers → Google. Enter the Google Client ID/Secret in that provider page. Keep nonce checks enabled.
4. In Supabase Auth URL configuration set the site origin and explicitly allow `<origin>/auth/callback`. Start with `http://127.0.0.1:4180/auth/callback` and `http://localhost:4180/auth/callback` only for the local demonstration. Production uses its exact HTTPS origin.
5. Keep anonymous sign-ins off and new-user signups off for invited operation. Enable Google and email. Email-link sign-in uses `shouldCreateUser:false`. Invite the team's real email accounts through Supabase Auth; configure a real SMTP provider before relying on hosted email delivery.

The agent can do the project/schema/bucket/migration/configuration steps once the connection is available. Google consent/secret entry and account verification remain user-owned steps. Exact project links will be supplied after the project is selected.

## Controlled cutover procedure

Do not run the hosted profile until each check below passes.

1. Finish/sync pending work on every device where possible. Preserve the local database/media backup and use the verified existing restore drill. Pause source API writes and the source worker before the final copy and keep them paused continuously until hosted cutover is complete. Offline devices retain new observations locally during this window; no source write may be acknowledged after the snapshot.
2. Review the empty-project baseline. Apply only to the selected SHIELD project after checking it has no existing `shield` schema/runtime roles. Use Supabase CLI `>= 3.1.0` (pinned at `3.5.0` in `frontend/package.json`) so `supabase/config.jsonc` is recognized. CLI v3 defaults to local; hosted operations require `--remote` and `--yes`. Use `supabase db query --remote --file <reviewed-file> --yes` while iterating; generate the final migration/history through the skill's pull/list workflow after advisors. Do not repeatedly use `apply_migration` for experiments.
3. Run Supabase security/performance advisors and `supabase/verification.sql`. Check all 19 application tables have RLS, browser roles have no `shield` grants, runtime roles cannot bypass RLS, and the evidence bucket is private. Check existing project storage policies do not independently expose this bucket.
4. Configure server-only runtime secrets with `scripts/supabase_runtime.py`; it creates owner-readable `.runtime/supabase-api.env` and `.runtime/supabase-worker.env`, generates role credentials, verifies both custom logins, and never switches services. Use the exact direct/session-pooler connection host from Connect, with TLS. No secret key belongs in frontend code.
5. Run `python -m scripts.supabase_transfer` first as a dry-run with `SOURCE_ADMIN_DATABASE_URL`, `SUPABASE_ADMIN_DATABASE_URL`, project URL and server secret supplied privately in the environment. It refuses a nonempty target. Run with `--apply` only after the dry-run is reviewed. It copies domain rows and verifies object checksums; local sessions/password hashes are not migrated as usable credentials. The source stays intact.
6. Invite the team's real Supabase identities. Bind each verified Supabase Auth user UUID to the matching existing SHIELD actor UUID with `scripts/supabase_bind_user.py --actor-id ... --auth-user-id ...`. Existing role memberships and report authorship are retained. Review each identity mapping; no automatic email-domain-to-role rule is used.
7. Run the destructive/write-producing real-flow tests in a disposable hosted validation project or branch BEFORE the final copy. On the final copied project, use read-only count/checksum/role checks until cutover; perform an explicitly labelled operational smoke observation afterward. Do not mix pre-cutover test rows into the final target. Verify a hosted backup/restore and enable appropriate monitoring.
8. Confirm the local API/worker have remained paused since the snapshot (retain their database and media), then start `docker compose -f infra/compose.supabase.yaml up -d --build --wait`. Verify readiness and repeat the real flow. Rollback means stopping the hosted profile and resuming the preserved source, after reconciling any post-cutover writes; it is not an automatic overwrite.

The runtime generator is intentionally a one-time setup, not a credential-rotation tool. If it stops after creating a partial config, inspect the private files and database logins before retrying. Do not delete them and rotate credentials blindly.

## Verification boundary

Local tests use an isolated real PostgreSQL database to apply the hosted baseline and exercise RLS, role grants, live session removal and application routes. Auth/Storage HTTP responses and browser Google consent are mocked in provider-specific tests. Passing those tests does not establish that the selected hosted project's providers, keys, SMTP or advisor results are correct. Hosted status stays pending until those checks actually run.

Official references: [Google setup](https://supabase.com/docs/guides/auth/social-sign-in/auth-google), [API keys](https://supabase.com/docs/guides/getting-started/api-keys), [database connection choices](https://supabase.com/docs/guides/database/connecting-to-postgres), [PKCE](https://supabase.com/docs/guides/auth/sessions/pkce-flow), [MCP connection](https://supabase.com/docs/guides/ai-tools/mcp).


## Local checks recorded during this integration

- Existing 25 backend regressions plus 12 provider/schema/transfer checks passed together (37 tests). An additional identity-binding regression passed after fixing expired-ban handling.
- The hosted baseline was applied to disposable real PostgreSQL databases with stand-ins for managed Auth/Storage tables. Every application table has RLS; anonymous/authenticated database roles cannot read the private application schema; the runtime role cannot read Auth email/password/token columns.
- A full real-data copy into a disposable private schema verified row counts, preserved UUIDs, copied object checksums, excluded active local sessions and usable password hashes, and advanced the serial change-log sequence.
- Provider-specific browser fixtures passed password sign-in, Google PKCE/callback, unassigned-account denial and existing-user-only email-link requests. These are provider mocks, not a real hosted Google acceptance.
- Frontend production dependency audit reported zero known vulnerabilities at this check. Package versions and lockfile entries are pinned.
- An initial browser run overlapped a backend test that temporarily assigns reviewer membership to a shared demo account; its role-route assertion failed while the server still denied the forbidden case request. Backend tests and browser role tests are being rerun in sequence. This is not recorded as a clean browser run.

Final suite/review results are appended after completion. Hosted advisors, real Auth/Storage checks and remote cutover remain pending account access.

## CodeRabbit findings and resolution evidence

The first review completed with seven **major** entries. These include questions requiring verification; they are not seven confirmed security vulnerabilities.

- Identity-provider I/O inside a DB transaction: confirmed and fixed. Provider verification happens before acquiring the pool connection, and a shared bounded HTTP client reuses connections. A regression asserts that provider failure acquires no database connection.
- Supabase schema default/exposure: the migration, runtime example and API schema configuration already use private `shield` with browser grants revoked. Startup is additionally fail-closed: Supabase mode defaults to `shield` and rejects `public` or any other schema.
- Pooler startup `options`: removed proactively. Search path and tenant are set with `SET LOCAL` inside every transaction, with prepared statements disabled. A real pooled-connection regression verifies private-schema resolution and tenant reset; the actual hosted connection still needs credentials.
- Worker tenant enumeration: verified through the private-schema worker role with no tenant setting. Its explicit SELECT grant and server-only RLS policy permit tenant enumeration; job/media operations retain tenant predicates.
- Authentication discovery timeout: confirmed and fixed. Configuration fetch has a ten-second abort and resets its cached promise on failure; the API's thirty-second abort also bounds the provider/session wait. A browser test stalls configuration and verifies recovery on a subsequent request.
- Copied change-log sequence: fixed during the transfer test before the review returned. The copy transaction advances the sequence to max ID + 1 (or 1 for an empty table); the real-copy regression exercises the next generated ID.
- Runtime grant coverage: source inspection confirms no worker INSERT, no UPDATE reports, no runtime schema_migrations access, and no application sessions/login_attempts access in Supabase mode. Those last paths are local-auth-only and are disabled in hosted mode. App grants cover report/case/task/result/evidence/event/audit/replay/change-log writes; worker grants cover tenant/task/case reads and media/job reads/updates. The isolated-role regressions exercise representative runtime paths without blanket grants.

Post-fix review status and final counts are recorded after verification. Reload the PWA after changing the runtime's auth configuration during cutover.


## Latest verification

The complete integration suite passed **46 backend tests and 34 browser scenarios**. A previous browser timeout passed both a targeted rerun and the subsequent complete run. TypeScript/Vite, planning validation and production dependency audit pass. Auth-provider HTTP/Google browser responses remain mocked; the database roles, RLS and copy regressions use isolated real PostgreSQL. The final hosted policy migrations were also applied to the isolated fixtures before repeating their tests.

Two Supabase CodeRabbit reviews completed. Actionable findings were addressed; hypotheses and intentional constraints are documented below. This does not certify the entire product free of bugs or replace real hosted-provider acceptance.

## Follow-up review resolutions

- **major — Storage probe held a connection:** completion now releases its first transaction before Storage I/O, then rechecks uploader/task authorization, asset state and exact object key inside the commit transaction. Exact command replays return before another probe. A regression asserts the probe runs outside the transaction and a replay does not probe twice.
- **major — Disposable worker jobs:** the local demonstration worker is explicitly limited to its two demo tenants, excluding random lease-test tenants. Supabase mode discovers actual tenants. Both behaviors are regression-tested; backend tests no longer depend on racing a background worker.
- **major — Uncertain publication acknowledgement:** worker attempt bytes are retained after publication starts, including exceptions or lost commit acknowledgements. Referenced derivatives cannot be deleted by that exception handler. Local orphan collection still checks references and age; hosted orphan retention requires a controlled retention policy. A lost-ack regression verifies ready evidence remains readable.
- **major — Reassigned proof URL:** the byte route already rechecks `can_media` on every request. A new test keeps the former actor's case access through a different task and verifies the previously issued original-proof URL is denied after reassignment.
- **major — Slow uploads:** Blob request timeouts now include a size-based upload allowance; JSON retains the 30-second budget. A browser regression holds a large upload beyond that old deadline.
- **minor — Cutover window:** source API/worker must remain paused continuously from the final snapshot through cutover. Write-producing hosted tests happen in a disposable validation project/branch before final copy; final-target checks remain read-only until cutover.
- **minor — Reconciliation race:** task reconciliation holds the sender's idle/Web Lock guard, including the current-task read and archive transaction. The sender re-reads each operation immediately before sending and skips removed or ineligible entries.
- **major — Refused logout cleared warning:** navigation approval no longer clears the unsaved flag. Only committed navigation does. Pending work is checked before logout confirmation, and a failed/refused logout retains the guard.
- **major — Managed Auth RLS:** confirmed from Supabase's Auth migration. Direct Auth column grants were removed. The only bridge is private `shield.identity_session_active`, a fixed-search-path, boolean-only SECURITY DEFINER function, executable only by `shield_app`, with an `auth.uid()` subject check. The server sets that transaction-local subject only after provider verification. Fixtures now enable managed Auth RLS and verify valid/revoked sessions and denial of direct Auth reads. This is an intentional, narrow exception to the usual SECURITY INVOKER preference, not blanket RLS bypass for runtime roles.
- **major — Missing transfer objects:** the strict check is retained. Reservations have null keys until a completed object write; rejected source objects remain referenced and are retained by cleanup. A missing nonexpired referenced object is real integrity loss and must block transfer, rather than silently dropping evidence.

Project selected: `kvfqyzvwvunmtptvsatb`. The project URL/publishable key are saved privately for configuration, and MCP configuration is scoped to that ref. Project management access is now confirmed through the Supabase plugin. The Next.js SSR/library instructions do not apply to this React/Vite SPA; the pinned Supabase browser client is already installed.


## Hosted setup completed

Project `kvfqyzvwvunmtptvsatb` (SHIELD, Mumbai) is healthy. Applied migration versions: `20261204172812`, `20261204172910`, `20261204173006`; local filenames match the hosted history. All 19 application tables have ENABLE/FORCE RLS. Browser roles have neither private-schema usage nor access to the private identity helper. The two runtime roles remain NOLOGIN/NOBYPASSRLS until private runtime configuration. The private evidence bucket allows JPEG/PNG up to 5 MB. No application rows or files have been copied.

Advisors initially identified browser execution of the dashboard-created `public.rls_auto_enable()` helper, per-row tenant-setting evaluation, and unindexed foreign keys. The hardening migrations revoke browser helper execution, retain automatic RLS, add covering FK indexes, and use an InitPlan for the tenant setting. The latest hosted security/performance/health checks all completed with **zero warning/critical issues**. Informational entries for three deliberately inaccessible legacy tables and unused indexes on a new empty database remain expected; do not add permissive policies or remove useful indexes merely to hide them.

Auth now has site URL `http://127.0.0.1:4180` and exact redirect URLs for `127.0.0.1:4180/auth/callback` and `localhost:4180/auth/callback`. Public signup is disabled, email/confirmation enabled, anonymous sign-in and manual linking disabled. Google remains disabled pending owner-managed Google Cloud OAuth credentials. Callback for the Google Cloud client: `https://kvfqyzvwvunmtptvsatb.supabase.co/auth/v1/callback`.

Remaining: owner entry of Google credentials; private server secret and database connection configuration; real provider/runtime and private Storage acceptance; identity invitations/bindings; verified frozen-source transfer and runtime cutover. Current services continue using the preserved local demonstration. The expired Codex CLI OAuth attempt is no longer needed: the restored Supabase plugin provides confirmed project management access.


## Owner credential entry

Google Cloud project **SHIELD** (`nimble-sylph-516717-k3`) now exists, with the consent configuration created. The Web client creation form is prepared as **SHIELD Supabase Web**, with local origins `http://127.0.0.1:4180`, `http://localhost:4180`, and the exact Supabase callback. Owner completes Create and copies the displayed Client ID and Client Secret directly into Supabase Authentication → Sign In / Providers → Google, then saves. Keep Skip nonce checks and Allow users without an email off. The client credentials have not yet been created or saved by the agent.

For server credentials, Supabase Connect → Direct → Session pooler displays the verified endpoint `aws-0-ap-south-1.pooler.supabase.com:5432`, database `postgres`, user `postgres.kvfqyzvwvunmtptvsatb`. Use the password set during project creation; forgotten passwords require owner-managed reset. Project Settings → API Keys → Secret keys provides the modern `sb_secret_…` server key.

Run `.venv/bin/python -m scripts.supabase_credentials` from the repository in an interactive terminal. It prompts for these two secrets without displaying them, verifies the selected project's database/schema and private bucket, and saves only an ignored owner-readable `.runtime/supabase-admin.env`. It refuses to overwrite existing configuration, encodes password special characters, and does not switch services. Hidden input, file mode, encoding, output privacy and overwrite refusal were checked with mocked connections; real credential verification remains pending.


## Managed runtime provisioning

The owner approved copying the existing default server key into private Git-ignored configuration and creating restricted API/worker logins through the Supabase management connection. The server key was verified against the private bucket and stored mode 0600 in `.runtime/supabase-server.env`. Separate generated runtime credentials are in `.runtime/supabase-api.env` and `.runtime/supabase-worker.env`; both actual TLS session-pooler connections were verified as their expected role, with superuser/BYPASSRLS disabled. No project password was needed or changed. A private one-time provisioning record remains in `.runtime/supabase-provision.sql`; do not place it in migrations or source control.

The earlier terminal capture did not produce an admin configuration file. Auth settings still report Google disabled and the open provider form has empty credential fields. A Google client secret was disclosed in chat; owner-managed replacement and direct entry into the provider page are pending. Do not reuse that secret in source or logs.

A fresh source backup/restore passed with 1,605 reports, 2,396 case events and all 522 referenced objects verified. It is a provisional backup: source services remain live until final freeze/copy. No hosted data copy or runtime cutover has occurred. A separate loopback port 4181 preview is being prepared against the hosted private schema, preserving the working source app on 4180.


## Real hosted runtime verification

The isolated hosted preview is running and healthy at `http://127.0.0.1:4181`; the preserved source app remains healthy on port 4180. Actual checks passed: public config contains no server secret, unsigned session access is denied, legacy password login is disabled, a uniquely named disposable JPEG uploads/downloads with an identical checksum, its public URL is denied, and the probe was removed. The API role is denied direct Auth session reads and the private identity helper denies a missing subject/session. The worker's actual hosted tenant discovery and empty queue cycle pass using its restricted login. All private server/runtime files are mode 0600 and Git ignored.

The real migration dry-run passed: target empty, 16 source table counts readable, and 522 referenced objects present. This does not copy data. Latest hosted security/performance/health checks completed with no warning/critical issues. Final source freeze, atomic data transfer, real Google/identity acceptance and cutover are still pending; the target remains empty. Results are stored privately in `.runtime/hosted-runtime-verification.json` and `.runtime/supabase-transfer-dry-run.json`.


## Google-first sign-in and email OTP

The hosted login UI now uses a standard multicolour Google icon and **Sign in with Google** as its first option. OAuth uses PKCE and `prompt=select_account`. Hosted password fields and magic-link UI were removed. The preserved local synthetic demonstration retains its seeded password sign-in. The server continues to resolve SHIELD role/site memberships; neither Google nor an email code grants a role.

Email fallback now requests a eight-digit OTP with `shouldCreateUser:false`, presents an accessible single code field, and calls `verifyOtp({email,token,type:'email'})` before fetching the server session. It includes a 60-second resend cooldown, editable email recovery, invalid/expired-code handling, generic invited-account messaging, and bounded provider requests. Codes are kept only in component memory and cleared on successful verification or email change.

The reviewed email body is `supabase/templates/sign-in-code.html`. Local Supabase config selects it as `auth.email.template.magic_link`, with an eight-digit code, 60-second send interval and 600-second expiry. Keep hosted project `kvfqyzvwvunmtptvsatb` aligned via `supabase config push` (or Dashboard Auth settings). **Custom Brevo SMTP is now saved and hosted template editing is unlocked. Hosted OTP length is eight and expiry is 600 seconds.** In Dashboard → Authentication → Emails → Templates → Magic Link, use subject **Your SHIELD sign-in code** and this HTML body containing `{{ .Token }}`; do not send a confirmation link for this flow. Match hosted Email OTP length to eight and expiration to 600 seconds.

Supabase's default mail service only delivers to organization team addresses and is intended for testing; a custom SMTP provider and verified sender are required for regular invited-user email delivery. Brevo SMTP credentials are configured directly in Supabase and are separate from the Supabase server secret. See [email OTP](https://supabase.com/docs/guides/auth/auth-email-passwordless) and [SMTP requirements](https://supabase.com/docs/guides/auth/auth-smtp). No real OTP delivery or Google login success is claimed by mocked browser tests.


Hosted inspection confirmed eight-digit codes and a 600-second expiry. On 2026-12-05, Brevo SMTP was saved with host `smtp-relay.brevo.com`, port 587, and sender name SHIELD. The owner verified the sender address. The hosted Magic link or OTP template now contains only `{{ .Token }}` with subject **Your SHIELD sign-in code**; the confirmation link was removed and the saved editor content was checked. No billing change was made.

A real public-client `signInWithOtp` request for the owner's email returned HTTP 500 (email send failure). Brevo then recorded one newly blocked AWS address, `13.235.102.149`, at the test time. SMTP IP blocking is enabled with zero authorized addresses. The owner approved authorizing only this IP on 2026-12-05. Brevo initially rejected both authorization methods, then accepted the bounded retry. Verified state: exactly one authorized address (`13.235.102.149`), zero unauthorized addresses, and SMTP blocking still activated. The previous Auth log error was `525 5.7.1 Unauthorized IP address`; after authorization, a fresh real public-client `signInWithOtp` request succeeded. The owner confirmed actual inbox delivery. The owner entered the received OTP and the browser review-workspace login passed. Brevo transactional dashboard inspection was unavailable because its host returned Cloudflare 525. The owner asked to retain the existing SMTP key despite its disclosure in chat. Do not write it into this repository or logs.

The owner's Auth identity was created for the delivery acceptance test if absent, with no SHIELD actor, membership, or application role granted. After real delivery was confirmed, `SUPABASE_EMAIL_OTP_ENABLED=true` was saved only in the private hosted-preview runtime and that service was restarted healthy. Its public config confirms OTP enabled; the preserved source service remains unchanged. Real emailed-code verification and browser review-workspace login have now passed. Final data transfer and cutover remain pending.

## Authentication UX review and delivery dependency

The latest frontend-scoped CodeRabbit review completed with three minor findings. Sign-in settings now have an explicit retry action. Field readiness has one preparation control with a busy guard instead of duplicate controls. The stale queue-response regression now waits for the held response/completion and render frames rather than a fixed 250 ms delay. Backend security regression suite remains at 46 passing tests; the final browser suite is being rerun after these changes.

During repeated full-page offline navigation, focus diagnostics showed React focusing the category select, followed by native focus changes with no application JavaScript stack and no removal of the select. The twenty-report test now checks form availability and reconciliation; keyboard focus remains asserted in the dedicated keyboard/accessibility scenario. Temporary instrumentation was removed.

The owner has no custom domain and completed Brevo account/phone and sender verification. Brevo SMTP is saved in Supabase; actual delivery remains blocked by the empty SMTP IP allowlist as described above. A custom domain and sender authentication remain the intended production setup. No paid subscription or domain purchase was made.


## Owner RBAC onboarding — 2026-12-05

The verified owner Auth identity is explicitly linked to a dedicated SHIELD actor, with active `reviewer` and `tenant_admin` memberships only for **Demo corridor A (fictional)** under the existing synthetic-demo tenant identifiers. The owner requested role/site setup; roles were not inferred from email domains or user metadata. Inspector, contractor, other-site and other-tenant grants were not added. An `owner_onboarding` audit event records the operation. Auth accounts and RLS protections were retained.

Actual Supabase OTP verification passed using an administrator-issued, in-memory acceptance challenge (not an emailed-code inbox test). Real email delivery had already been confirmed separately by the owner. The resulting real session passed: session/role/site resolution (200), authorized review queue (200), unassigned-site rejection (403), unsigned session rejection (401), missing-CSRF rejection (403), and rejection of the same access token after provider sign-out (401). No token or code was logged or saved. Evidence: private `.runtime/owner-rbac-verification.json`. The owner completed a fresh emailed-code sign-in. Browser confirmation passed: `/console/review` shows Sarthak Tripathy at Demo corridor A (fictional), Connected with zero pending operations, and no access error. The session survives a full reload; queue refresh and the Received/All states filters work. No browser console errors were recorded. The hosted queue is correctly empty because source reports have not yet been migrated.

**Migration reconciliation required:** The hosted target now contains onboarding reference records and the owner's dedicated actor/memberships/audit entry. It is no longer empty. The earlier empty-target transfer dry run is historical; do not remove the transfer script's empty-target guard or overwrite these records. A final transfer must reconcile the matching synthetic tenant/site UUIDs and preserve the real owner actor/Auth binding, memberships and audit record. No reports/media have been copied or source cutover performed by this onboarding task.


## Final hosted cutover acceptance — 2026-12-05

Source API and worker, and hosted preview writes, were paused continuously from the final snapshot through transfer. Backup/restore passed at `.runtime/backups/20261205-152536`: 2,222 reports, 2,222 cases, 3,506 case events, 411 tasks, 615 media rows and 913 referenced objects. The source remains stopped/preserved. Since hosted writes have now occurred, do not restart source writes as a rollback without reconciling those new records.

The transfer now has an explicit `--preserve-owner-auth-id` option. Its default still rejects a nonempty target. The option accepts only the selected active owner's pristine two-role onboarding record, one matching source tenant/site and one onboarding audit event; it rejects conflicting reference data, actor collisions and unexpected application data. Source rows are staged, compared using JSONB set differences, and committed together. Missing ready-media metadata, conflicting checksums, byte mismatches and unexpected row counts abort. Transfers use six bounded Storage workers and retry transient object I/O at most three times, rechecking existence after uncertain upload acknowledgement without overwriting immutable keys.

Applied and verified: **2 tenants, 3 sites, 10 imported actors, 9 imported memberships, 2,222 reports, 2,222 cases, 411 tasks, 303 results, 615 media rows, 109 evidence links, 3,506 case events, 3,773 source audit events, 4,741 sync operations, 553 jobs and 3,506 change-log rows**. The additional real owner actor, two memberships and onboarding audit record were preserved. All **913 object checksums** passed. The temporary transfer database login and its policies were removed after commit; all 19 tables retain forced RLS. Local password/session credentials were not imported; source Auth bindings were zero. The placeholder demo actors need explicit real Auth bindings before any real team member can use them.

The main API and worker are healthy under `infra/compose.supabase.yaml`; port 4181 remains a hosted preview. Runtime DSNs now require `sslmode=verify-full` with the official Supabase CA from the Dashboard certificate link. `supabase/prod-ca-2021.crt` is public trust material, SHA-256 fingerprint `807025AD50D4ED219D2C9C7D299C004F824EB00CF7F65AFEF607D07B72E6CAFA`. CA mounts and actual API/worker TLS connections passed. Both runtime passwords were replaced after a diagnostic error exposed their previous DSNs; the exposed values are no longer current. The local archival database owner password was also replaced after a test-failure trace exposed its previous DSN, and its source count was verified through the updated private configuration.

Live Google acceptance passed on **both 4180 and 4181**: SHIELD Google button → account chooser → owner account/consent → PKCE callback → authorized review workspace. The same existing owner Auth UUID has both `email` and `google` identities; role/site bindings remain unchanged. Reload retained the session. Browser checks showed migrated reports, 40-case pagination, case history and a fully loaded private image. One MutationObserver console entry appeared during OAuth navigation; its source was not provided by the browser log, and it did not prevent callback, queue load or subsequent navigation.

Post-cutover API acceptance created one clearly labelled **SYNTHETIC Supabase migration acceptance test** record. Real checks passed: report creation, private PNG upload, durable worker completion, original-byte checksum, unsigned-media denial, reviewer transition to unsupported and two-event history. This acceptance record is retained with its audit trail; it is not part of the 2,222 migrated source reports. Private evidence: `.runtime/supabase-final-transfer.json`, `.runtime/cutover-api-verification.json`, `.runtime/migration-backend-results.xml`.

The migration/security regression suite passed **25 tests**. The completed scripts-scoped CodeRabbit review returned 19 findings/questions. Confirmed issues were fixed: fail-closed hidden-input prompts, atomic exclusive env-file publication and interruption cleanup, host-list rejection, verified TLS, role-privilege/initial-install validation, CA-path validation, incomplete ready-media metadata and conflicting checksums. Binding rollback, ignored/untracked secret paths, exact reference equality and CA mounts were verified; the frozen cutover excludes concurrent application writes. Immutable-key conflicts deliberately abort; sequence gaps after an exceptional commit failure are harmless and the sequence update is last. This is not a claim of a clean post-fix remote re-review.

Remaining production/security gates: the Supabase advisor reports **Leaked Password Protection Disabled**, a Pro-plan feature; this task made no billing upgrade. The app uses Google/OTP, disables public signup/legacy password login, and no source password hashes were imported. The OAuth/SMTP credentials previously disclosed by the owner should be replaced before production; the owner explicitly requested retaining the SMTP key. Domain authentication, actual team invitations, physical-device/pilot acceptance and deferred PRD gates remain separate. No production-readiness certification is claimed by this cutover.

Final active counts include the retained synthetic acceptance case: **2,223 reports/cases, 3,508 events and 915 private objects** (2,222 reports / 913 files came from the frozen source). Real Google login on the main 4180 origin survived an API container restart and queue reload.


## Public HTTPS follow-through — 5 December 2026

SHIELD is deployed at https://shield-field-evidence.vercel.app with exact production auth redirects, private Supabase services and a hosted minute-scheduled worker. Public Google login, migrated evidence and a 4.7 MB chunked image/worker/original-checksum acceptance passed. Encrypted hosted application backup/restore passed (2223 reports/cases, 915 objects, 19 forced-RLS tables). The isolated backend suite passed 59 tests, recovery validation 4 tests and Auth browser regressions 15 tests. A new full changed-file CodeRabbit review completed with zero findings; the focused HMAC/worker follow-up returned six findings/questions whose confirmed root causes were fixed and regression tested. No clean post-fix remote re-review is claimed. See [hosted operations, recovery boundaries and outstanding launch gates](HOSTED_OPERATIONS.md). This supersedes loopback-only deployment status, not the remaining real-pilot/security decisions.

## Hosted role-access migration and verification — 6 December 2026

Applied `20261206110320_role_access` and promoted the updated Vercel build. The private schema now has 20 enabled/forced-RLS tables, including append-only membership history. All five roles and four boundary identities were verified with real managed sessions; temporary identities were removed and original evidence/memberships retained. See [hosted role verification](HOSTED_ROLE_ACCESS_VERIFICATION.md).
