# Hosted SHIELD operations — 5 December 2026

Production origin: **https://shield-field-evidence.vercel.app**. This is the deployed synthetic product, not approval to collect real field evidence. Existing role/site/task checks remain authoritative after Google or email OTP authentication.

## Deployment

Vercel project `shield-field-evidence`, team `sarthak-tripathys-projects`, project ID `prj_ytgxBB0HdEcIS503EYpoq5pxaoYk`. Python 3.12 FastAPI in `api/index.py`, Vite static frontend, function region `bom1`. The exact origin and `/auth/callback` are saved in Supabase; no wildcard redirect was added. Unique deployment URLs retain Vercel protection; the production alias serves the public sign-in shell and authenticated API.

Deployment uploads use an explicit source allowlist. Never upload `.runtime`, environment files, data, backups, browser state, tests or local media. `.vercelignore` supplies a second exclusion layer. Server values are encrypted Vercel production environment variables, never frontend `VITE_` values. PostgreSQL uses `sslmode=verify-full` and the checked-in public CA. The production guard requires managed Auth/private Storage, secure cookies and exact origin matching; API documentation is disabled. HTTPS, CSP, HSTS, no-sniff and API no-store headers are configured.

The root `requirements.txt` mirrors the exact backend lock pins because the deployment parser did not accept the nested lock include. Keep both files synchronized when updating dependencies. The build runs the frontend type check/build and `scripts/build_sw.py`; the offline shell excludes API and auth responses.

## Hosted worker

Supabase Cron invokes the production worker every minute through pg_net. `supabase/worker-schedule.sql` is the reviewed operational schedule. The worker trigger key exists only in Vault, the encrypted runtime environment and an owner-only ignored recovery/configuration file. Queued requests contain a **90-second HMAC signature**, not that permanent key. Requests are constant-time checked and a PostgreSQL advisory lock fences overlapping invocations. Each invocation processes at most 12 durable jobs with a 35-second start budget, with expiry/exhaustion repair and bounded part cleanup before job processing; process termination leaves leases reclaimable. Object calls have bounded timeouts. The original 5 MiB photo limit is preserved with authenticated 3 MiB upload/download chunks.

The first scheduler installation used a static bearer; it was replaced by HMAC and the trigger key rotated. Managed pg_net queue/schema ACLs belong to `supabase_admin`: ordinary hosted `postgres` cannot revoke its grants. The attempted revocation migration is not an effective security control. Never rely on these queue ACLs to protect credentials. Vault read access remains denied to browser/runtime roles; the queue contains only expiring signatures. Do not expose `net` or `vault` through the Data API.

Inspect `cron.job_run_details` and `net._http_response` for scheduler/HTTP status without printing request authorization headers or decrypted Vault values. The end-to-end acceptance ran with the local worker stopped: the hosted scheduler processed the uploaded image and returned HTTP 200. The local hosted preview worker was subsequently restarted. After the final fix deployment, hosted requests returned HTTP 200 and 24 expired assets had persisted cleanup progress.

## Encrypted application backup and restore drill

`scripts/supabase_backup.py capture` takes a read-only repeatable-read snapshot of 16 application tables across all tenants, captures referenced immutable private objects and verifies recorded original SHA-256 values. It includes a checksum/schema manifest and encrypts the archive with GPG AES-256. Archive and recovery key are owner-only; plaintext scratch is removed on completion. The key must be retained separately from an off-machine copy of the archive. A key left only beside an archive is not a complete recovery arrangement.

`verify-local` decrypts and validates the manifest, rejects traversal/symlink/duplicate entries, requires all referenced evidence and restores into a **new disposable local database**. It applies the reviewed application migrations, restores relationships/counts and checks all 19 tables have enabled/forced RLS. It drops only that newly generated drill database and helper roles. It never overwrites hosted data or the archival source database. Older archives restore with their exact reviewed application migration prefix; apply later reviewed migrations before resuming the current application.

Required operator environment: `DATABASE_URL` with a host-readable CA path, `SUPABASE_URL`, `SUPABASE_SECRET_KEY` for capture; an explicitly loopback `ADMIN_DATABASE_URL` for the local drill. Supply these privately, not as command-line credentials. Example arguments once the private environment is loaded:

```bash
python -m scripts.supabase_backup capture --archive /private/offsite-staging/snapshot.gpg --key-file /private/separate-key/recovery.key
python -m scripts.supabase_backup verify-local --archive /private/offsite-staging/snapshot.gpg --key-file /private/separate-key/recovery.key
```

The verified initial hosted snapshot contains **2,223 reports/cases, 3,508 case events and 915 objects**. Its archive is `.runtime/backups/hosted-20261205.gpg`; the later verified `.runtime/backups/hosted-20261205-public.gpg` snapshot includes 2,224 reports/cases, 3,510 events and 917 objects, including public HTTPS acceptance data. These are application recovery snapshots: **managed Auth passwords/sessions/provider configuration and Vault/runtime secrets are intentionally excluded**. Drill Auth rows are local stand-ins, not a restored Supabase identity service. Full managed-project/Auth recovery, a recurring off-machine backup destination, retention and a measured recovery objective remain operational launch gates. This drill does not establish PITR or a full-project restore.

The preserved pre-cutover source has 2,222 reports and 913 objects. Do not resume its writes as a rollback: hosted acceptance writes have diverged and must first be reconciled. No live database restore was attempted.

## Verification and remaining gates

Verified: public Google chooser/PKCE callback → existing reviewer/site workspace; session reload; migrated case/history/photo rendering; original-photo access; public readiness/static/offline-shell responses; real authenticated report creation; 4,726,306-byte PNG chunk upload → hosted scheduled worker → checksum-identical chunked original; reviewer transition and audit history. A temporary case-fetch connection error recovered after reload; the case page now offers an explicit retry and cancels stale navigation responses.

The final isolated backend/recovery suite passed **66 tests**, including upload-retry, cleanup progress/budget, pool validation and maintenance-order regressions. Browser Auth regression tests passed 15 tests. Provider browser regressions use mocks; the separately described Google and hosted media acceptance used the actual services. A fresh full changed-file CodeRabbit review completed with zero findings. The subsequent focused review returned four major and two minor findings/questions. Source-confirmed issues were fixed: final-chunk replay now compares linked original ranges before touching deleted parts; cleanup records completed rows, includes small chunked assets and enforces a remaining-time budget; maintenance runs before jobs; invalid one-connection scheduler pools fail at startup. These fixes have regression checks; no clean post-fix remote re-review is claimed. No test or review establishes absence of every vulnerability.

Still required before real pilot/production certification:

- Replace the Google/SMTP credentials disclosed in chat. The owner explicitly instructed retaining the old SMTP key; it was not deactivated.
- Verify a sender domain. Current free-mail sender delivery was tested, but domain authentication is not configured because no domain is owned.
- Resolve Supabase's Pro-only leaked-password-protection advisory or record an explicit risk decision; no paid upgrade was made.
- Complete managed Auth/project recovery and recurring off-machine encrypted backup retention with the owner.
- Invite and bind real team identities to approved sites/roles, rehearse the five-person workflow, complete named physical Android offline runs and assistive/outdoor/reviewed Odia checks.
- Record sponsor/event eligibility, retention/grievance ownership and required policy approvals. Deferred PRD features remain tracked in product-readiness/progress documents.


## Follow-up: login and private off-machine copy

A fresh explicit sign-out → Google account chooser → PKCE callback → authorized review queue passed after the owner reported saving the Google provider secret. Rotation itself remains **unconfirmed**: a fresh Google Cloud client inventory still showed only the original enabled secret created 4 December. Do not disable that entry until an additional credential is visible and its use has been verified. Provider secrets were not revealed or copied during this check.

With the owner’s explicit approval, the verified encrypted application archive was uploaded as a [private off-machine backup](https://drive.google.com/file/d/1xTThWYfaUCQNwb4ZrQtCMwNzd10DCOJx/view?usp=drivesdk). Readback confirms 7,832,480 bytes, MD5 `2448f7b2c3442c2680497e514d97fac7`, and only the owner user permission. The [non-secret verification report](https://drive.google.com/file/d/1Q_5MIksbg3osaygQZJ-06FAXp9ISc4nD/view?usp=drivesdk) was uploaded separately. The recovery key was **not uploaded**; retain a separate protected copy, such as an offline password-manager recovery record. Losing the laptop without a separate key copy would leave the encrypted Drive archive unrecoverable. This is a verified one-time off-machine snapshot, not a recurring backup schedule or a managed Auth/project restore.

The current health advisor has no findings; the security advisor retains the Pro-only leaked-password-protection warning and three informational notices for intentionally inaccessible legacy/session/migration tables. All 19 application tables retain forced RLS; owner roles remain reviewer/tenant_admin in the configured site. Two latest scheduled worker requests returned HTTP 200 and cleanup progress reached 52 expired assets. No paid upgrade, domain purchase, SMTP-key deactivation or pilot-policy approval was performed.


## Latest callback recovery check

A later live attempt completed the provider exchange but hit an application-session transport error. `getSession()` now retries that safe GET once on a transport error; HTTP 401/403 are not retried and the single-use Google code exchange is not replayed. All **16** Auth browser regression tests passed, including an interrupted session-read fixture and exactly one PKCE exchange. Deployment `dpl_GPyJEnBrBBbCx5euuiRs9p6kmgVU` passed public endpoint/header checks and a new live Google chooser → callback → authorized reviewer queue test. The frontend-scoped CodeRabbit review completed with two **major questions**, both refuted against the reviewed source: duplicate chunk replay is accepted and covered by the existing backend regression; `CaseDetail` is keyed by route path and remounts between cases. No additional source change was required for those hypotheses. Google credential rotation remains unconfirmed by the refreshed client inventory and no old credential was disabled.

## Role-access schema revision — 6 December 2026 (deployed)

The source adds `20261206110320_role_access.sql`: membership revisions and append-only `membership_changes`. Updated snapshots contain 17 application tables and verify 20 enabled/forced-RLS tables; pre-revision archives still restore using their original reviewed migration prefix (16 application / 19 RLS tables). The migration is applied and deployment `dpl_D117wA9UpVpTXHtRNsNpCKAraEuj` is promoted to production. Live authorization checks, temporary-identity cleanup and unchanged original-data counts are recorded in [hosted role verification](HOSTED_ROLE_ACCESS_VERIFICATION.md). See [role-access contract](ROLE_ACCESS.md).
