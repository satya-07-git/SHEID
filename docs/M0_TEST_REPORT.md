# SHIELD M0 implementation and validation

Evidence published 2026-12-04T09:56:28.071825+00:00. Client date: 4 December 2026.

All nine M0 implementation slices are present: E01 foundation, E13 shell/help/privacy, E02 intake, E03 sync, E04 media/worker, E14 own receipts/recovery, E05 review/assignment, E06 inspection/action/closure and E09 failure verification. Six epics have all listed automated criteria verified. E01, E02 and E09 retain manual acceptance requirements. This is a local synthetic demonstration, not a pilot or production approval.

## Recorded checks

- 25 backend integration tests passed against real PostgreSQL/PostGIS: scoped sessions/CSRF, original private-photo/source-byte access, real expired/reclaimed worker leases and retry exhaustion, required nonblank reasons/distinct evidence, negative access including former reporters reduced to admin-only, RLS and composite tenant/site/case constraints, audit-failure rollback, caller-selected login authority rejection, replay and payload mismatch, transaction rollback, concurrent assignments, media validation/private expiry/fenced worker, result/closure versions, self-approval rejection, non-mitigation disposition, pending evidence and queue pagination.
- 27 real-browser scenarios passed against the running Compose API/worker/database: actual browser process restart with offline photo/GPS/note recovery; all seeded role routes; immediate offline Help navigation; IndexedDB transaction abort and retry; validation and shell-cache eviction; four-role UI loop; quota/GPS/help recovery and 360px field routes; 20 offline submissions without duplicate IDs; interrupted photo upload followed by expired sign-in and original-author recovery; manual sync during active background refresh; unfinished-draft continuation; rejected source/task proof replacement; closure-only retry; stale intent reconciliation after real reviewer rework; stale queue-filter response protection.
- Original committed report/case response replayed three times after an actual Compose API restart; changed payload rejected and exactly one initial event verified.
- Five additional uninstrumented 20-report offline burst runs passed (100 submissions); the final full suite also passed its 20-report scenario.
- 100 labelled fictional fixtures accepted through the real API.
- Database plus private source/derivative media restored into a disposable database; every nonexpired referenced source/derivative object and its checksum verified, including rejected/pending uploads, plus 13 RLS policies. Original database was not overwritten.
- React/TypeScript production build, Docker image build and Compose startup/readiness passed. Runtime package versions are pinned in package-lock.json and backend/requirements.lock; Node/Python/PostGIS Docker base images are pinned to tested digests.
- Step-by-step completion across E01/E02/E03/E04/E05/E06/E13/E14/E09: docs/M0_COMPLETION_CHECKLIST.md.
- E03 sync contract and dedicated regression coverage: docs/E03_CONTRACT.md; includes lost responses, immutable commands, reconnect, persisted authentication pause, backoff and multi-tab coordination.
- E01/E02 contract, lock order, durable-save/cache invariants and physical-device instructions: docs/E01_E02_CONTRACT.md.
- The 20-save test found a draft-recovery race. Form interaction now waits for recovery; the 20-save regression passed after correction.

## Manual gates remaining

- Actual event prebuild/AI eligibility and real team availability have not been supplied.
- Repeat the complete report-to-disposition loop twice on a named physical Android phone, including browser restart, interrupted media, expired login, storage pressure and permitted account boundaries. Desktop viewport emulation is not physical-device evidence.
- Each of the five members must run the setup and explain their owned path; conduct the team rehearsal.
- Complete manual keyboard/screen-reader/zoom and outdoor usability review. The combined fixture/language/keyboard release gate remains unchecked until this review is recorded.

## Evidence locations and reproduction

Run commands are in ../README.md. Backend cases: ../backend/tests/test_m0.py. Browser flows: ../frontend/tests/m0.spec.ts, frontend/tests/e01-e02.spec.ts, frontend/tests/e03.spec.ts and frontend/tests/remaining-m0.spec.ts. Private machine reports: .runtime/backend-results.xml, browser-results.json, restart-result.json and restore-result.json. Repository-backed dashboard evidence: ../planning/implementation-progress.json. Actual silent role-flow browser recordings are in docs/demo/*.webm; these are recordings of real fixture behavior, not generated mock demos.

The product is at http://127.0.0.1:4180. The planning workspace is at http://127.0.0.1:4173/planning/. Refresh an older planning tab once; subsequent repository progress changes are polled every ten seconds. Local invited account identifiers and generated password are in .runtime/demo-accounts.json. Never include the private runtime directory in published artifacts.

## Constraints

AI/map/priority/related links/public marketing remain disabled M1. Exports, reviewed Odia and admin/settings remain P1. Help/privacy are available as required M0 screens. First preparation and authenticated sync need connectivity; clearing browser data can remove unsent work. Local media storage is a demo constraint. Backup timing here is a measured local drill, not a promised RPO/RTO. No government response, AQI, health benefit or production security certification is claimed.

## Validation observation

An earlier final-suite run timed out while checking the wrong-account warning during session-expiry recovery. The isolated scenario and the subsequent complete nine-scenario run passed. No account transfer was observed. The intermittent rendering timeout was not reproduced; physical-device/session recovery remains a manual gate. Rapid full-page offline capture also exposed an empty field before submission. The input/focus boundary was hardened and repeated burst checks are recorded in docs/E03_CONTRACT.md; the exact browser timing was not reproduced under event tracing.


## Product/UX completion pass — 4 December 2026

The final pass passed 25 backend integration tests and all 27 browser scenarios, with no failed, skipped or flaky browser results. The production TypeScript/Vite build and planning validation passed. A disposable database/media restore verified 277 referenced objects and 13 row-security policies without overwriting the running database.

New checks in `frontend/tests/workspace.spec.ts` cover cancellation of app navigation/browser back/sign-out after a local-storage failure, skip-link keyboard focus, active navigation, field readiness, 360px reflow, narrow reviewer cases, absence of idle task/config refetches and expiry of idle readiness without inventing a successful sync. Existing browser scenarios still cover the full four-role flow, actual browser-process restart and repeated offline submissions. Backend receipt-history assertions verify allowed history fields, ordering, closure disposition and rejection of another reporter.

CodeRabbit completed an initial review: two minor findings were fixed; its major restore hypothesis was refuted by the media-registration/upload invariant. The verification review was terminated by SIGTERM at 217 seconds and discarded its results. No clean second review is claimed. See `docs/PRODUCT_READINESS.md` for the finding task list, source evidence, focused security scope and unchanged manual/pilot gates. Six actual product screenshots are in `docs/ui/`.


## Supabase integration verification — 4 December 2026

Prepared hosted Auth (Google PKCE, invited password and email links), private Storage, a private-schema database baseline, least-privilege runtime configuration and verified data-transfer tooling. The final local integration checks passed 42 backend tests and 32 browser scenarios. Provider HTTP/Google consent responses are mocked; database/RLS/role/transfer checks use real disposable PostgreSQL databases. The working local services remain in place. Real Supabase project access, live Google/Storage checks, hosted advisors and final cutover are pending. See docs/SUPABASE_SETUP.md for source-level review resolutions and owner steps. The post-fix CodeRabbit review is currently running.

## Role/site access regression — 6 December 2026

Current source passed 80 backend tests and 47 Chromium browser scenarios against disposable local databases, including isolated managed-identity schema fixtures. TypeScript/Vite and planning validation passed. Admin grant/revoke changes update an existing actor's UI and server permissions; inspection task access and proof finalization cannot survive a change to a contractor-only role. Both persisted 401 sync-pause paths and the existing four-role loop pass. See [role-access contract and reproduction](ROLE_ACCESS.md). Hosted migration/deployment and the remaining E15 invitation/configuration workflows are pending. Earlier result counts above are historical; physical-device/pilot gates remain open.

## Hosted role-access completion — 6 December 2026

The release additionally passed 15 real hosted API check groups, nine live role workspaces and nine public route/header checks. The strict-lookup hosting fix has seven regression cases, raising the backend total to 87. The 47 existing browser regressions remain passed. Live managed identity checks, transient local network interruptions, final cleanup and data-integrity results are documented in [hosted role verification](HOSTED_ROLE_ACCESS_VERIFICATION.md); the earlier pending-rollout note is superseded.

## P1 admin completion — 6 December 2026

New-user invitation/verified acceptance, role/site assignment and owner-approved versioned configuration are now deployed and live verified. Final regression: 91 backend tests and 50 browser scenarios passed. Sixteen live P1 checks include actual email delivery/link acceptance, immediate revocation and old/new configuration compatibility. Both temporary Auth identities were removed. Earlier pending-invitation/configuration notes are superseded; wider pilot gates remain open. See [hosted P1 evidence](HOSTED_P1_VERIFICATION.md).
