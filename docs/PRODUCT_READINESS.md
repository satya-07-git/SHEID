# SHIELD product readiness — 4 December 2026

Release target: the complete required **M0 local synthetic demonstration** defined by the five supplied documents. Document 05 controls release inclusion; Document 02 controls field and reviewer UX. This is a working product with real persistence and scoped workflows. Physical-device acceptance and a production/pilot release remain separate gates.

## Required product coverage

| Capability | Implementation |
| --- | --- |
| Invited identity and server-resolved roles | Reporter, reviewer, inspector and contractor destinations; admin-only/unconfigured accounts blocked from operations |
| Safe intake | Optional photo, observation time/category, GPS or landmark, note; actual file validation |
| Offline durability | Atomic IndexedDB draft/blob/outbox save, cached shell, browser restart recovery and honest local receipts |
| Retry and recovery | Stable IDs, bounded retries, authentication pause, conflict reconciliation and rejected-photo replacement |
| Own reports | Private stable receipts, delivery/photo/case states, disposition, short IDs and resident-readable event history |
| Review | Scoped deterministic queue, date/state filters, pagination, freshness feedback and original evidence |
| Assigned work | Named owner, due time, overdue/open/submitted grouping and cached task facts |
| Inspection and mitigation | Distinct task types, visit findings, approved action, optional evidence or reviewed exception |
| Independent closure | Separate request/decision, self-approval rejection, rework, reopen and retained history |
| Help and privacy | Cached English safe-capture and evidence/privacy guidance |

## UI decisions

SHIELD's supplied palette is retained: ink `#142B3B`, primary teal `#006B64`, paper `#F4F7F8`, white surfaces, muted text `#52616B` and borders `#C6D0D5`. System/Noto Sans fallbacks avoid external font requests. Required evidence text has been enlarged; field labels are 16px, body text is 16px, and field controls remain at least 48px. Desktop reviewers receive a real grid sidebar and readable case layout; narrow screens use stacked records. Matte surfaces, restrained elevation, active navigation, visible focus, reduced-motion support and a skip link support field use.

Field readiness uses real cached configuration, the offline identity window, cached task count and browser storage estimates. It distinguishes local access from valid server authentication. The case-stage display marks only the current stage; it does not claim that skipped inspection or action happened. Reporter history exposes only event type/time/version, excluding internal event payloads and staff identities.

Uncommitted field edits trigger a leave warning on app navigation, browser history, sign-out or page close. Cancelling keeps entered data available for recovery. Successful saves clear the warning. Task file selection rejects invalid or excess files visibly rather than silently discarding files beyond the limit.

## CodeRabbit review task list

Initial review completed with three findings; original severities are retained:

- [x] **minor** — Stale automatic-sync error notice. Automatic passes now surface actionable authentication/authority errors separately; successful recovery clears that notice without erasing unrelated feedback.
- [x] **minor** — Unnecessary change broadcasts from idle automatic sync. Start/end broadcasts are manual-only; automatic work retains operation/refresh notifications. Browser regression checks that empty automatic passes do not refetch tasks/configuration.
- [x] **major** — Verify whether a pending reservation can have a file key before its bytes exist. Refuted for this revision: `migrations/001_core.sql` defaults the object key to null; media registration does not assign it; `upload` closes the completed file before recording the key. The restore check selects non-null keys, so empty reservations are excluded while uploaded/pending/rejected evidence remains verified. No integrity check was weakened.

The second CodeRabbit review ended with `errorType: interrupted` after SIGTERM at 217 seconds. Its results were discarded. It does not establish a clean second review. The skill’s recovery reference says, “Never retry a review that is still running, completed, or failed after remote analysis began.” No retry was started. The two confirmed fixes are verified by source inspection and browser regressions; an uninterrupted independent verification review remains outstanding.

## Security verification scope

Focused source review checked server-resolved identity, tenant/site/role boundaries, own receipts, media authorization, actor-bound signed URLs, CSRF/origin controls, worker lease fencing, and independently reviewed closure. Existing integration regressions exercise these boundaries. New receipt-history assertions verify ordered history, absence of internal payload/actor fields and rejection of another reporter's access. Selected review files were checked for credential patterns before sending diffs to CodeRabbit; private runtime credentials and media remain ignored.

This is a focused source/security regression pass, not a production security certification or a complete penetration test.

## Remaining acceptance and pilot work

- Run the complete flow twice on a named physical Android phone, including offline close/reopen and failure recovery.
- Record each of the five team members running the setup and explaining their owned path; complete rehearsal.
- Record real assistive-technology/outdoor usability and reviewed Odia before community pilot use.
- Confirm event eligibility rules and real response ownership.
- Follow the separate pilot gates for managed identity/MFA, retention/recovery/grievance policy and deployment security.

Maps, AI, related observations, rule priority and the public explanation page are default-off M1. Exports, reviewed Odia and access/settings administration are P1. Those features are deliberately outside the required M0 release in the controlling specification.


## Final recorded validation

- 25 backend integration tests passed, including receipt-history privacy/access assertions.
- 27 browser scenarios passed with no skipped, failed or flaky results.
- TypeScript/Vite production build, Docker build/readiness and planning validation passed.
- Disposable database/media restore passed: 277 referenced objects and 13 row-security policies verified.
- Keyboard navigation, 360px mobile reflow, narrow case actions, idle readiness expiry and idle sync traffic have dedicated browser checks. Physical screen-reader/outdoor/device acceptance remains pending.

Actual synthetic product previews: [desktop sign-in](ui/sign-in-desktop.png), [mobile sign-in](ui/sign-in-mobile.png), [field capture](ui/field-mobile.png), [review queue](ui/review-desktop.png), [desktop case](ui/case-desktop.png) and [mobile case](ui/case-mobile.png).

## Role-access implementation — 6 December 2026

See [role/access contract](ROLE_ACCESS.md) for centralized capabilities, state-dependent UI actions, assignment-kind enforcement, admin-only audited/versioned membership management, online revocation refresh and the separate hosted rollout. This supersedes the earlier admin-only blocking destination: an active tenant admin now opens `/console/access`, while operational data still requires an additional site role. Full E15 invitation/configuration and production governance remain incomplete.

## Hosted access verification — 6 December 2026

Role-access migration and production deployment are complete. The live API and nine role/scope workspaces passed; source counters remain 2,224 reports/cases and 3,511 events, and temporary test identities were removed. The current backend suite passes 87 tests. [Hosted verification report](HOSTED_ROLE_ACCESS_VERIFICATION.md). Remaining full-E15 invitation/configuration and pilot gates remain open.

## P1 admin completion — 6 December 2026

New-user invitation/verified acceptance, role/site assignment and owner-approved versioned configuration are now deployed and live verified. Final regression: 91 backend tests and 50 browser scenarios passed. Sixteen live P1 checks include actual email delivery/link acceptance, immediate revocation and old/new configuration compatibility. Both temporary Auth identities were removed. Earlier pending-invitation/configuration notes are superseded; wider pilot gates remain open. See [hosted P1 evidence](HOSTED_P1_VERIFICATION.md).
