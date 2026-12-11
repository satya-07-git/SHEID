# Required M0 completion and acceptance

This checklist tracks the mandatory local synthetic demonstration. E01/E02 are the foundation; E03 is sync; the remaining required work is E04, E05, E06, E13, E14 and E09. E07/E10/E16/E17 are default-off M1; E08/E11/E12/E15 are pilot work. Those optional/governance phases do not silently become approved live operations.

| Step | Implemented behavior and additional verification |
| --- | --- |
| E01 | Invited sessions, active role/site resolution, tenant RLS, composite tenant/site/case links, atomic audit and domain writes; all roles and forbidden routes tested. Every member's own setup exercise remains pending. |
| E02 | Atomic draft/blob/outbox save, permission fallbacks, true shell readiness, safe capture, 48px controls, English keys; actual Chromium restart and repeated offline capture. Named physical Android acceptance remains pending. |
| E03 | Frozen commands, permanent client/operation identity, bounded sends, immediate reconnect, persisted auth pause, explicit manual retry waits for active work/tabs, capped backoff and bounded own refresh; dropped response, concurrent identity and actual API restart replay checks. |
| E04 | Private source/derivative links with actor-bound signatures, real content validation, separate media state, lease-fenced publication **and retry**, bounded I/O retries/exhaustion and attempt-specific outputs; actual lease expiry/reclaim and source-byte tests. Rejected/expired source/task proof has an explicit replacement path. |
| E05 | Real scoped queue filters, deterministic pagination, stale-response guard, original evidence access, immutable timeline, required nonblank explanations and version-checked named assignment. Optional controls stay absent; reviewer writes require connectivity. |
| E06 | Distinct inspection and mitigation tasks, ready task evidence or reviewed exception, separately retryable result/closure request, independent approval, rework and reopen. Rejected proof replacement and interrupted closure are tested through actual browser UI and API. |
| E13 | Shared field/console identities and role routes, offline Help/Privacy, English baseline, no signup or optional-feature dead links. |
| E14 | Stable own receipts, unfinished-draft continuation, actual refresh timestamps, separate delivery/media/case states, auth/storage recovery and original-author protection after grant expiry. Deliberate task reconciliation archives earlier intent locally and reloads current task facts before a new command is saved. |
| E09 | Full backend/browser suite, repeated offline burst, real process restart and scoped database/media restore. Physical-phone repetition, event rules and five-member rehearsal require outside evidence. |

## Reconciliation and evidence integrity

A blocked task command is never silently rewritten. An author may choose **Review and revise saved task intent** only before a result is acknowledged, after the server confirms the task still accepts work. The prior command, payload and blobs are retained under an actor-scoped local archive key; the editing form receives the saved values and fresh task facts. A deliberate Save creates a new operation ID. If the server task is already submitted/accepted, revision is blocked until reviewer resolution, avoiding a duplicate result after an ambiguous response.

Rejected or expired task photos can be replaced only before an accepted result. Other valid pending/ready photos and the original result payload are retained. Photo edits share the sender lock, and Sync waits for the replacement transaction to commit. An accepted action followed by a failed closure request retries only the closure step. Private original downloads retain uploaded bytes and use the same current-session/site/task checks as derivatives; a signed URL cannot transfer authority or change variant without invalidating its signature.

Worker decode/type/pixel/checksum failures are permanent visible rejections. Storage read/write interruptions retry while the lease is still valid, and become visible rejections after five attempts. An expired or superseded worker can neither change selected evidence nor reset the job back into retry.

## Remaining manual gates

- Record E01 setup and online create/read for each of the five actual team members.
- Record E02 save → browser close/reopen on a named physical Android phone (no device was attached in the ADB inventory during this verification), with photo, location, note and actual offline conditions. Repeat the full loop twice for E09. The procedure is in `docs/E01_E02_CONTRACT.md`.
- Obtain actual event prebuild/AI eligibility rules and team availability.
- Perform real assistive-technology/outdoor checks and the five-member rehearsal; do not substitute desktop viewport emulation for phone evidence.
- Real pilot intake requires an operational sponsor, identity/retention/grievance policy, approved action categories and the separate P1 hardening gates.

The current machine's recorded results and exact counts are in `docs/M0_TEST_REPORT.md` and `planning/implementation-progress.json`. Pending manual gates remain unchecked even when all implementation tests pass.
