# E03 — retry-safe ingestion and foreground sync

E03 is the next delivery epic after foundation and durable intake. Its implementation uses one stable UUID for the local report/receipt and command, server-enforced report identity, transactionally recorded replay responses and explicit delivery/media/case states. No source report is acknowledged before the server commits it.

## Command and recovery rules

New source commands snapshot their complete metadata payload inside the IndexedDB save transaction. Sending uses this immutable snapshot rather than rebuilding it from a mutable draft. Legacy entries with an empty payload are upgraded and committed before their first network write. Stable operation/client IDs survive retries, browser restarts and API restarts. A duplicate operation with changed input returns 409; a new operation using an existing client report ID cannot create a second report/case/event.

A foreground pass processes at most 50 saved commands in creation-time/ID order. Report metadata precedes source media; task evidence precedes the task result; its separately saved closure request follows the acknowledged result. Recording a task result before a failed closure request is preserved, so retry cannot submit the result twice. A partial response leaves intent and blobs on the device. HTTP requests, including response bodies, have a 30-second timeout; failures preserve the original command for replay.

- Reconnect invokes foreground sync immediately. A 15-second foreground timer checks eligible queued work while connected. Manual **Sync now** can deliberately retry a blocked/backed-off operation and refreshes own receipts even when no commands remain.
- 401 pauses sending for the actor in IndexedDB and labels unsent operations **Sign-in required**. Reload/reconnect does not repeatedly probe an expired session. Explicit original-author sign-in or a successful manual session check resumes sending. Existing blocked conflicts stay blocked.
- 403, 409, 413, 415 and 422 block automatic retry of the affected operation. Intent is retained for inspection. A 403 also stops the current pass.
- Connection failures, timeouts and transient server failures retain queued intent with exponential backoff plus jitter, capped at five minutes. Reconnect respects that timestamp. A manual retry can run earlier.
- Tabs coordinate sends and photo edits through an origin-scoped Web Lock where supported; a manual retry waits for an active pass rather than losing the click. A change-only BroadcastChannel notification refreshes other tabs without transferring actor data; in-tab coordination remains available otherwise. Server idempotency is the final boundary after crashes or unsupported browser locking.
- The single-author demo boundary checks pending records even after the cached offline grant expires. A new login cannot acquire or send another actor's unsent commands.

## Own lookup and receipts

`GET /api/v1/reports?mine=true` derives ownership only from the authenticated session, with an optional `client_report_id`. Pages contain at most 20 reports. Unsupported owner/tenant/site query inputs are rejected; a request body cannot widen the server's fixed owner predicate. Another reporter cannot find the source by client ID. Invalid/negative/out-of-range cursors fail.

After push, the demo reads at most five scoped pages (100 reports). This is a bounded full refresh, not an incremental commit cursor or a promise to retain unlimited history locally. Existing entries merge transactionally by `client_report_id`, retaining local blobs and the original receipt route. A local ID collision with another actor fails without overwriting that actor's records. Report acknowledgment never marks an unvalidated photo as received. Media completion and case disposition remain separate.

## Evidence

Rapid offline navigation exposed a field reset before submission. The facts stage now explicitly focuses its first field before editing, and recovered text fields keep their browser input values while input events update the draft immediately; unrelated status renders cannot restore an older controlled value. The form still reads current text at the atomic save boundary. Repeated 20-report burst checks cover this path without arbitrary waits or input retries. An instrumented run also completed 200 submissions; the original reset did not recur under tracing, so the exact browser timing remains unproven.

Backend regression cases in `backend/tests/test_m0.py` cover concurrent identical-operation and same-client submissions, payload mismatch, one initial/audit event, atomic rollback and bounded own lookup. `frontend/tests/e03.spec.ts` tests a response dropped after the server commits; immutable payload replay; automatic reconnect; persistent 401 pause at session and report stages; expired-grant author boundaries; same-origin tab serialization; and 403/409/503 blocking/backoff without losing the command or changing its receipt URL. The existing M0 suite covers pending uploads, original-author session recovery, stale task intent and the full independent-review workflow.

Run `scripts/replay_after_restart.py prepare`, restart the Compose API and wait for readiness, then run the script with `verify`. It replays the committed response three times, rejects a changed payload and checks the reviewer history still contains exactly one initial event. The result is saved privately in `.runtime/restart-result.json`.

See the root README for build/test commands and `docs/M0_TEST_REPORT.md` for the recorded run. E01's five-member setup and E02's named physical Android restart acceptance remain external manual gates; E03 desktop evidence does not sign those off.
