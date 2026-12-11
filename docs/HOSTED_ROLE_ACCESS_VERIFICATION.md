# Hosted role-access release — 6 December 2026

The role-access migration and updated application are live at [SHIELD](https://shield-field-evidence.vercel.app). Five canonical roles and four additional ownership/scope/recovery identities were verified against the real hosted API and browser UI. No mock identity service or mock application API was used for these live checks.

## Deploy result

- **URL:** https://shield-field-evidence.vercel.app
- **Target / status:** production / READY
- **Deployment:** `dpl_D117wA9UpVpTXHtRNsNpCKAraEuj`
- **Project / region:** `shield-field-evidence` / Python function `bom1`
- **Framework:** FastAPI + React/TypeScript PWA, Python 3.12
- **Source:** reviewed workspace upload of 35 allowlisted application files; this release includes uncommitted workspace changes.
- **Build:** remote TypeScript/Vite build and Python bytecode compilation passed; Vercel reported build output completed in 14 seconds.
- **Hosted migration:** `20261206110320_role_access`; the repository migration filename matches hosted history.

The application was staged with production environment variables, checked through deployment protection, then promoted to the production alias. The Vercel connector did not expose the existing project, so the already-authenticated Vercel CLI was used after confirming the exact project/team. Runtime files, secrets, browser state, tests, backups and local evidence were excluded from the deployment upload. No provider credentials or existing account memberships were changed.

## Live role checks

| Identity | Workspace verified | Allowed behavior | Denied behavior |
| --- | --- | --- | --- |
| Reporter | `/app/report` | Source creation, own receipt and final disposition | Queue/admin access; another reporter's records; staff proof |
| Inspector | `/app/tasks` | Assigned inspection, permitted task facts and result | Other actor's task; inspection access after downgrade to contractor-only; reserved proof upload/finalization after revocation |
| Contractor | `/app/tasks` | Assigned mitigation, private evidence upload/result and closure request | Source creation; unassigned inspection; proof self-approval even with an additional reviewer role |
| Reviewer | `/console/review` | Site queue, review, named assignment and independent closure | Other-site queue and cross-tenant evidence |
| Tenant admin | `/console/access`, `/console/settings` | Reasoned, versioned grant/revoke; replay-safe change; access audit and policy view | Operational reports/queue/media; own role escalation; other-site grants; cross-tenant membership changes |
| Second reporter | `/app/report` | Own reporting workspace | First reporter's source/receipt and client-report lookup |
| No membership | `/app` recovery screen | Access-not-configured guidance | Operational and administration actions; field-device enrollment |
| Wrong-site inspector | `/app/tasks` | Its own site's field workspace | Test site A's queue, reports, tasks and private evidence |
| Other-tenant reviewer | `/console/review` | Its own isolated tenant/site queue | Test tenant's queue, reports, evidence and administration |

All test identities deliberately carried an irrelevant `tenant_admin` user-metadata claim. The actual application roles still came exclusively from active database memberships.

## Workflow and hosting checks

The actual HTTPS API completed reporter intake → reviewer review/assignment → inspector result → distinct contractor mitigation/evidence → closure request → independent reviewer approval. The reporter received a closed disposition with restricted timeline fields; task proof metadata remained hidden. The accepted private original matched the uploaded SHA-256. Another actor could not use that original's actor-bound URL.

The same live sessions verified membership revocation without signing in again, task-kind restrictions after a role change, rejection of reserved proof after revocation, idempotent membership replay, audited reasons/versions, self-promotion denial, cross-site/tenant denial, forged-role rejection and CSRF rejection. Nine public routes/status checks passed; protected APIs returned 401 without authentication. HTTPS, CSP, no-sniff and API no-store controls remain present.

Live testing exposed an unconsumed Vercel rewrite capture arriving as a query parameter on own-report lookup. The Vercel entrypoint now removes only one exact platform `path` capture matching the original API route. Conflicting/duplicate captures and caller owner/site/tenant fields remain available for strict rejection. Seven regression cases cover that normalization; live own lookup and forged-owner rejection then passed.

Final evidence comprises **15 live API check groups, nine live role workspaces, nine public release checks, 87 backend tests and 47 existing Chromium browser regressions**. Live browser checks were completed across bounded reruns after local network interruptions; one verifier heading expectation was corrected to the product's actual “Needs-review queue” heading. These interruptions are retained in private diagnostic reports rather than represented as an uninterrupted live run.

## Cleanup and integrity

Verification used nine temporary managed Auth identities in two new synthetic tenants and three synthetic sites. Administrator-generated, in-memory challenges produced real sessions without sending invitations/emails. This checks application authorization; it is not a new Google-consent or email-delivery acceptance test.

After verification, all nine test application users and all three test sites were disabled, their Auth bindings were cleared, and all nine temporary Auth identities were removed. A follow-up Auth query returned zero remaining identities for the test run. Synthetic source facts, dispositions, evidence and audit history were retained in the isolated tenants; they were not mixed into the original workspace or silently deleted.

Post-release checks confirmed:

- Original **2,224 reports, 2,224 cases and 3,511 case events** unchanged.
- Original role membership counts unchanged; the existing real Auth binding retained.
- Zero active/bound synthetic test users and zero active synthetic test sites.
- All **20 private application-schema tables** retain enabled and forced RLS.
- Browser database roles have no private-schema usage; evidence bucket remains private.

## Post-deploy observability and limits

The scoped Vercel error-level scan for this deployment returned **zero runtime error entries** over the final 40-minute window. Supabase health advisor returned no issues. No new security warnings were introduced. The existing [leaked-password-protection advisory](https://supabase.com/docs/guides/auth/password-security#password-strength-and-leaked-password-protection) remains; three informational notices concern intentionally inaccessible legacy/session/migration tables. Unused-index notices remain informational. No paid upgrade was made.

Private machine evidence: `.runtime/hosted-rbac-verification.json`, `hosted-rbac-integrity.json`, `hosted-rbac-public-checks.json`, `hosted-rbac-source-manifest.json`, `hosted-rbac-runtime-errors.jsonl`, and `hosted-rbac-ui/`. Tokens, OTP challenges and credentials are not included in the verification report or source upload.

New real-team invitations/bindings, mutable operational configuration, MFA, physical Android acceptance and the remaining pilot/governance gates are still separate work. This release verifies the hosted authorization implementation; it does not certify the entire product for a real field pilot.

## P1 admin completion — 6 December 2026

New-user invitation/verified acceptance, role/site assignment and owner-approved versioned configuration are now deployed and live verified. Final regression: 91 backend tests and 50 browser scenarios passed. Sixteen live P1 checks include actual email delivery/link acceptance, immediate revocation and old/new configuration compatibility. Both temporary Auth identities were removed. Earlier pending-invitation/configuration notes are superseded; wider pilot gates remain open. See [hosted P1 evidence](HOSTED_P1_VERIFICATION.md).
