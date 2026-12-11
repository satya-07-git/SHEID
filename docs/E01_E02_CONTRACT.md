# E01 and E02 implementation contract

The canonical backlog is `planning/PLAN.md`. This contract records the implemented local synthetic demonstration, its invariants and the acceptance evidence. The runnable product is at http://127.0.0.1:4180; its OpenAPI schema is `/openapi.json`.

## E01 — foundation and access

Use the root README's Docker setup. Migrations run explicitly under the owner account, hold a migration advisory lock and apply numbered SQL files once in a transaction. Rerunning setup preserves existing reports, accounts and passwords. The tested local environment is Node 24.18.0/npm 11.18.0, Python 3.12.3, Docker Compose 5.8.1, PostgreSQL 16.4 and PostGIS 3.4.3. Node/Python/PostGIS container bases use the exact tested image digests; application dependencies use their lockfiles. Runtime application/worker roles cannot bypass forced tenant RLS. Fictional corridors A/B and an isolated other organization exercise scope boundaries. Five operational/admin roles and additional negative-test identities are seeded; generated credentials stay private in `.runtime`.

`POST /api/v1/session/login` accepts only invited `identifier` and `password`. Argon2 verifies credentials; the session cookie is HttpOnly, SameSite Strict and Secure outside local demo mode. Only a hash of its random token is stored. `GET /api/v1/session` resolves current active site memberships on the server. Mutations require an allowed Origin and the session's CSRF token. Role/site inputs and URL changes cannot grant authority. Accounts without a recognized site membership see **Access not configured**. Active tenant admins open the separately authorized Access workspace; admin membership alone cannot read reports/media or approve proof, including reports written under a former reporter membership. See [role-access contract](ROLE_ACCESS.md) for the versioned membership administration extension.

PostGIS stores original reported coordinates, source and uncertainty. Migration 003 adds database constraints for report→case→task site consistency, task→result case consistency, and matching report/task/result evidence. Tenant-owned actor links use composite foreign keys. Domain writes, case events, audit events, refresh records and replay responses commit or roll back together. An injected failure after writing an audit event verifies this boundary.

### API and state rules

- All API times carry a timezone; clients send ISO 8601 UTC. PostgreSQL stores `timestamptz`. The form shows local observation time and converts it to UTC before save/send.
- The typed `Report` API model forbids unknown fields. Intake categories are `dust_event` (default), `road_condition`, `other`; note limit 2,000 characters, landmark limit 500. Require a nonempty landmark or finite coordinates within latitude/longitude bounds. Photos are optional, at most three JPEG/PNG files of 1 byte–5 MiB each. The media worker checks actual content separately.
- Report IDs and operation IDs are stable UUIDs. A changed payload cannot reuse an accepted identity. Source facts freeze when queued. Replacement rejected photos use a separate receipt operation and cannot change source facts.
- Delivery is independent of media and case disposition: local draft/queued is **not received yet**; metadata acknowledgment does not acknowledge a photo or close a case. Media state and reviewer disposition remain separate.
- API errors use problem JSON and a request ID. Validation returns field errors. OpenAPI is the executable backend contract; `frontend/src/api.ts` and `frontend/src/offline.ts` define the frontend session/draft/outbox types.

### Global lock order

HTTP commands acquire the actor/route/operation advisory lock first, then an aggregate advisory lock if applicable. Existing case mutations lock the case before its task. Report creation takes the tenant/client-report lock before insertion. Media reservation takes the report-media advisory lock; upload/complete locks the media row. Worker publication locks its leased job before updating media. No HTTP path locks a job after taking a media row lock; job scheduling uses deduplicated insertion. Keep transactions short; the demo uses a five-second statement timeout. The sequence `change_log.id` is never treated as a committed sync cursor.

## E02 — safe intake and durable local drafts

The report route `/app/report` holds photo/skip, facts and the committed local receipt journey. Camera/gallery selection is optional and includes safe-capture guidance. GPS denial falls back to a typed landmark. Invalid/empty/oversized/excess photos produce an explicit error without discarding the current draft. English keys are in `frontend/src/i18n.ts`; reviewed Odia remains P1.

Edits start IndexedDB writes immediately. Opening Help or Privacy from the form waits for the latest draft write. Recovery completes before the form accepts edits; a failed storage read shows a recovery error instead of hanging. The final IndexedDB transaction stores the report, its blobs and the outbox operation together, and clears the working-draft pointer. Only after commit may the app show **Saved on this device**. Aborting the outbox write rolls back the draft change too, retains entered text and produces no receipt. A delayed autosave cannot overwrite a queued/received report. Another open tab cannot silently rewrite its source facts.

Prepare for field verifies every cached shell asset through the controlling service worker, obtains authorized site configuration and caches permitted tasks. Shell cache versions include file contents. A missing shell asset or expired/missing config clears readiness. Storage persistence is requested when supported, but readiness does not promise immunity from eviction, browser data clearing or device loss. First preparation and sending require connectivity. Field controls have at least 48px height and descriptive labels.

## Verification and remaining acceptance

`backend/tests/test_m0.py` covers server policy, tenant/site links, transactional audit rollback, login authority, revoked access and the dependent workflow. `frontend/tests/e01-e02.spec.ts` covers all role routes, immediate offline Help recovery with GPS/photo/note, quota rollback/retry, validation and cache eviction. `frontend/tests/m0.spec.ts` covers actual Chromium process restart, denied GPS, the full workflow and offline burst/replay. Run the commands in the root README.

Desktop Chromium evidence does not fulfill the named physical Android criterion. Record device model, Android/Chrome versions, storage settings and result; prepare online, enable airplane mode, capture photo/location/note, save, close/reopen Chrome, open the same local receipt and compare every field before reconnecting. Verify denial and storage-pressure fallback. Each of the five members must also run the documented setup and create/read an online report. These two external acceptance requirements remain unchecked until performed; implementation status is separate in `planning/implementation-progress.json`.

For a local physical-phone check without public hosting, connect an authorized Android phone by USB, enable USB debugging and use `adb reverse tcp:4180 tcp:4180`. Open `http://127.0.0.1:4180` in Android Chrome, sign in and prepare. **Disconnect USB before the airplane-mode save/restart check** so USB forwarding cannot supply a hidden server connection. Reconnect USB and restore forwarding only for the online send check. Record the actual result instead of checking acceptance merely because setup succeeded.

| External check | Required record | Status |
| --- | --- | --- |
| E01 team setup | Five members, environment, create/read result and evidence for each | Pending |
| E02 physical restart | Tester, date, device/OS/Chrome, offline photo/GPS/note before/after restart | Pending |
