<div align="center">

<a href="https://shield-field-evidence.vercel.app">
  <img src="docs/assets/shield-hero.svg" alt="SHIELD — Field evidence. Accountable response." width="100%" />
</a>

<br />

<p>
  <a href="https://shield-field-evidence.vercel.app">
    <img src="https://img.shields.io/badge/Live_Demo-Vercel_Production-006B64?style=for-the-badge&logo=vercel&logoColor=white" alt="Live Demo" />
  </a>
  <img src="https://img.shields.io/badge/Frontend-React_19_+_TypeScript-142B3B?style=for-the-badge&logo=react&logoColor=6BC4B5" alt="React 19" />
  <img src="https://img.shields.io/badge/Backend-FastAPI_+_Python_3.12-006B64?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/Database-PostgreSQL_+_PostGIS-142B3B?style=for-the-badge&logo=postgresql&logoColor=6BC4B5" alt="PostgreSQL + PostGIS" />
  <img src="https://img.shields.io/badge/Auth_%26_Storage-Supabase_RLS-006B64?style=for-the-badge&logo=supabase&logoColor=white" alt="Supabase" />
</p>

<p>
  <img src="https://img.shields.io/badge/Backend_Tests-91_Passed-198754?style=flat-square&logo=pytest&logoColor=white" alt="100 Backend Tests" />
  <img src="https://img.shields.io/badge/Playwright_E2E-50_Scenarios_Passed-198754?style=flat-square&logo=playwright&logoColor=white" alt="50 Browser Scenarios" />
  <img src="https://img.shields.io/badge/Live_P1_Checks-16_Verified-006B64?style=flat-square&logo=checkmarx&logoColor=white" alt="16 Live P1 Checks" />
  <img src="https://img.shields.io/badge/Security-25_RLS_Tables_+_TOTP_MFA-142B3B?style=flat-square&logo=shield&logoColor=6BC4B5" alt="25 RLS Tables and TOTP MFA" />
</p>

<p>
  <a href="#-overview">Overview</a> •
  <a href="#-accountability-loop">Accountability Loop</a> •
  <a href="#-interface-showcase">UI Showcase</a> •
  <a href="#-system-architecture">Architecture</a> •
  <a href="#-quick-start">Quick Start</a> •
  <a href="#-verification--tests">Verification</a> •
  <a href="#-documentation">Docs</a>
</p>

</div>

<img src="docs/assets/shield-divider.svg" width="100%" alt="" />

## 🧭 Overview

<table>
  <tr>
    <td width="150" align="center" valign="middle">
      <img src="docs/assets/shield-logo.svg" width="128" alt="SHIELD Animated Logo" />
    </td>
    <td valign="middle">
      <strong>SHIELD</strong> (<em>Field evidence. Accountable response.</em>) is an offline-first civic field-evidence PWA and case-accountability platform built with <strong>React 19 / TypeScript</strong>, <strong>FastAPI</strong>, <strong>PostgreSQL / PostGIS</strong>, <strong>Supabase Auth &amp; Private Storage</strong>, and a <strong>fenced PostgreSQL-backed worker</strong>.
      <br /><br />
      One responsive application serves field workspaces (<code>/app/*</code>) and reviewer/admin consoles (<code>/console/*</code>) with server-resolved capabilities, retry-safe IndexedDB durability, and strict separation of duties from intake through independent closure.
    </td>
  </tr>
</table>

> **Active Environments:**
> - 🌐 **Hosted Production:** [shield-field-evidence.vercel.app](https://shield-field-evidence.vercel.app)
> - 💻 **Local Preview:** `http://127.0.0.1:4180` · **Planning Board:** `http://127.0.0.1:4173/planning/`

<img src="docs/assets/shield-divider.svg" width="100%" alt="" />

## 🔄 Accountability Loop

<div align="center">
  <img src="docs/assets/shield-loop.svg" alt="SHIELD 5-Stage Accountability Loop" width="100%" />
</div>

<br />

### Role-Scoped Workspaces

Memberships and capabilities are resolved server-side per request (`GET /api/v1/session`) after authentication. Browser selectors, URL tampering, and identity metadata grant zero authority.

| Role | Default Route | Permitted Capabilities | Enforced Boundaries |
| :--- | :--- | :--- | :--- |
| **Reporter** | `/app/report` | Capture offline/online observations, attach optional photo &amp; GPS/landmark, track private receipts &amp; event history | Cannot view other reporters' records, staff proof, or review queues |
| **Inspector** | `/app/tasks` | Execute assigned site inspections &amp; mitigation tasks, submit findings, upload evidence or offline intent | Scoped strictly to active assignment, site, and matching task kind |
| **Contractor** | `/app/tasks` | Submit mitigation results, proof attachments, and idempotent closure review requests | Cannot execute inspections or create reports without explicit grant |
| **Reviewer** | `/console/review` | Triage site-scoped queue, assign inspectors/contractors with SLA due times, independently approve closure, request rework, or reopen | Cannot execute tasks without separate assignment; **self-approval blocked** |
| **Site Owner** | `/console/settings` | Publish immutable versioned operational configurations (categories, actions, SLA deadlines) | Requires explicit owner grant + admin/reviewer site memberships |
| **Tenant Admin** | `/console/access` | Invite new users, grant/revoke site memberships with audit reason, propose config revisions | No implicit operational case read/write; no self-promotion or self-revocation |

<details>
<summary><b>🎬 Step-by-Step: Demonstrate the Full Five-Step Loop</b></summary>

1. **Offline Intake (`Reporter`)** — Sign in, prepare for field, capture or skip a photo, add GPS/landmark and note, and save offline (explicitly local-only in IndexedDB). Reopen to verify the local receipt, then reconnect and click **Sync now**.
2. **Triage &amp; Assignment (`Reviewer`)** — Open the site-scoped queue (`/console/review`), filter server-backed cases, record human review, and assign an inspector with a due timestamp.
3. **Field Inspection (`Inspector`)** — Open `/app/tasks`, save a visit result (including offline intent if disconnected), and sync back to the server.
4. **Mitigation &amp; Review Request (`Reviewer` → `Contractor`)** — Reviewer creates a distinct approved mitigation task; Contractor uploads evidence/result and triggers a separate review request (interrupted retries never duplicate accepted submissions).
5. **Independent Closure (`Reviewer`)** — An independent reviewer verifies proof/exception and closes or requests rework. Reopening preserves prior closure history, and the reporter refreshes the permitted disposition.

</details>

<img src="docs/assets/shield-divider.svg" width="100%" alt="" />

## 🖥️ Interface Showcase

Real rendered views from the current SHIELD build (`#142B3B` civic ink, `#006B64` primary teal, `#F4F7F8` matte paper, `≥ 48px` field touch targets, full keyboard navigation &amp; `360px` mobile reflow):

<table>
  <tr>
    <td width="50%" align="center">
      <b>Invited Sign-In (Desktop)</b><br />
      <img src="docs/ui/sign-in-desktop.png" alt="Desktop Sign-In" width="100%" />
    </td>
    <td width="50%" align="center">
      <b>Reviewer Queue (Desktop)</b><br />
      <img src="docs/ui/review-desktop.png" alt="Reviewer Queue Desktop" width="100%" />
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <b>Case Detail &amp; Evidence (Desktop)</b><br />
      <img src="docs/ui/case-desktop.png" alt="Case Detail Desktop" width="100%" />
    </td>
    <td width="50%" align="center">
      <b>Role &amp; Access Governance (Desktop)</b><br />
      <img src="docs/ui/access-desktop.png" alt="Access Console Desktop" width="100%" />
    </td>
  </tr>
</table>

<details>
<summary><b>📱 Mobile &amp; Narrow-Viewport Previews (360px Field Reflow)</b></summary>

<table>
  <tr>
    <td width="25%" align="center">
      <b>Mobile Sign-In</b><br />
      <img src="docs/ui/sign-in-mobile.png" alt="Mobile Sign-In" width="100%" />
    </td>
    <td width="25%" align="center">
      <b>Field Capture</b><br />
      <img src="docs/ui/field-mobile.png" alt="Mobile Field Capture" width="100%" />
    </td>
    <td width="25%" align="center">
      <b>Mobile Case</b><br />
      <img src="docs/ui/case-mobile.png" alt="Mobile Case View" width="100%" />
    </td>
    <td width="25%" align="center">
      <b>Access Policy</b><br />
      <img src="docs/ui/access-policy-mobile.png" alt="Mobile Access Policy" width="100%" />
    </td>
  </tr>
</table>

</details>

<img src="docs/assets/shield-divider.svg" width="100%" alt="" />

## 🏗️ System Architecture

<div align="center">
  <img src="docs/assets/shield-architecture.svg" alt="SHIELD System Architecture" width="100%" />
</div>

<br />

### Key Engineering &amp; Security Invariants

- **Offline Durability (`Dexie` + Service Worker):** Atomic draft, photo blob, and outbox persistence in IndexedDB; survives normal browser restarts and navigation (note: IndexedDB uses browser default `relaxed` durability, so sudden OS/power loss or clearing browser storage can still lose unsent local work); explicit `auth_required` pause preserves unsent work when tokens expire.
- **Retry-Safe Idempotency:** Case, task, report, media-registration, access, invitation, configuration, and export commands require a stable UUID `Idempotency-Key` (and `expected_version` on versioned resources); identical retries replay the committed response, while payload mismatches or stale revisions return `409 Conflict` (session/device registration routes like `POST /api/v1/devices` are separate and not idempotency-keyed).
- **Database Isolation &amp; RLS:** **25 private tables** enforce Row-Level Security (`shield` schema inaccessible to browser DB roles), composite tenant/site/case foreign keys, and append-only audit/membership logs.
- **Identity, MFA &amp; Media Security:** Supports Supabase Google PKCE, Email OTP, and optional TOTP enrollment (when a Supabase identity has an enrolled MFA factor, `AAL2` verification is enforced on API mutations and `/api/v1/exports`; unenrolled `AAL1` accounts are not blocked), Origin + CSRF checks, and actor-bound signed URLs for private originals &amp; derivatives.
- **Fenced Background Worker:** Separately operated PostgreSQL-leased worker reclaims expired leases, processes derivatives, and verifies SHA-256 checksums across original and processed media.

<details>
<summary><b>📂 Repository Layout</b></summary>

```text
.
├── api/                  # Vercel Python serverless entrypoint (FastAPI ASGI)
├── backend/
│   ├── app/              # Core FastAPI services, RLS access, extensions, worker
│   └── tests/            # 100 pytest integration, RLS, recovery & P1 tests
├── frontend/
│   ├── public/           # Canonical icon.svg & PWA manifest.webmanifest
│   ├── src/              # React 19 workspaces, Dexie offline engine, MFA & admin UI
│   └── tests/            # 50 Playwright Chromium E2E & mobile reflow scenarios
├── migrations/           # Ordered SQL migrations for local PostgreSQL/PostGIS
├── supabase/             # Hosted Supabase migrations, worker schedule & CA cert
├── infra/                # Dockerfile, compose.yaml & compose.supabase.yaml
├── scripts/              # Env setup, access checks, backup/transfer & restore drills
├── planning/             # Interactive implementation tracker & verification specs
└── docs/                 # Contracts, UI previews, animated assets & audit reports
```

</details>

<img src="docs/assets/shield-divider.svg" width="100%" alt="" />

## 🚀 Quick Start

**Prerequisites:** Docker / Docker Compose, Python `3.12`, and Node `24`.

### Option A · Docker Compose (Fresh Local Stack)

```bash
# 1. Initialize runtime environment & writable private media directory
python3 scripts/init_env.py
mkdir -p .runtime/media && chmod 0700 .runtime/media
set -a && source .runtime/env && set +a

# 2. Build and launch API, worker, and PostgreSQL/PostGIS
docker compose -f infra/compose.yaml --profile app build api
docker compose -f infra/compose.yaml --profile app up -d --no-build --wait

# 3. Optional: launch the local planning & progress dashboard
python3 scripts/serve_planning.py
```

- **Host UID Alignment:** Create `.runtime/media` before `up` so rootful Docker does not create the bind mount as `root`. `migrate`, `api`, and `worker` run as UID `1000` by default; on Linux hosts where `id -u` is not `1000`, pass a local Compose override setting `user: "<uid>:<gid>"` on `migrate`, `api`, and `worker` (matching your host user) so `.runtime`, `.runtime/media`, and the `0600` `.runtime/demo-accounts.json` remain owned by and readable/writable for both your host user and the containers.
- **App URL:** `http://127.0.0.1:4180` · **Planning Board:** `http://127.0.0.1:4173/planning/` · **OpenAPI:** `http://127.0.0.1:4180/openapi.json`
- **Stop without data loss:** `docker compose -f infra/compose.yaml --profile app stop`

### Option B · Host-Process Development (Fresh Local Stack Only)

For a fresh local environment (with no running local Compose API/worker on port `4180`), run:

```bash
./scripts/run-local.sh
```

> **⚠️ Post-Cutover / Supabase Mode (`infra/compose.supabase.yaml`):** Both `infra/compose.yaml` and `./scripts/run-local.sh` start the local `postgres` container and execute local setup. **Never** run either against a preserved pre-cutover local database after Supabase cutover (hosted writes have diverged; resuming source writes without reconciliation corrupts history — see [`docs/HOSTED_OPERATIONS.md`](docs/HOSTED_OPERATIONS.md)). After cutover, operate via `infra/compose.supabase.yaml` ([`docs/SUPABASE_SETUP.md`](docs/SUPABASE_SETUP.md)). For isolated local test runs on a stopped post-cutover host, start **only** PostgreSQL (`docker compose -f infra/compose.yaml up -d --wait postgres`, without `--profile app` so the source `migrate`/`api`/`worker` do not start) or point all three URLs (`ADMIN_DATABASE_URL`, `DATABASE_URL`, and `WORKER_DATABASE_URL`, with matching host, port, and role credentials) at a separate disposable local Postgres cluster, then run `scripts/check_access.py --suite all` (which creates and drops its own `shield_access_check_*` database and temporary media directory without writing to the preserved `shield` database).

> **🔐 Local Demo Accounts:** Generated into `.runtime/demo-accounts.json` (excluded from source &amp; planning server). Use `reporter@shield.demo`, `reviewer@shield.demo`, `inspector@shield.demo`, and `contractor@shield.demo` with the generated password in that file. Additional accounts verify wrong-site, unconfigured, and admin-only boundaries. **Never publish `.runtime/` credentials.**

<img src="docs/assets/shield-divider.svg" width="100%" alt="" />

## 🧪 Verification &amp; Tests

For a fresh host, create `.venv`, install `backend/requirements.lock`, run `npm ci --prefix frontend`, and install Chromium via `npm exec --prefix frontend playwright install chromium`.

```bash
set -a && source .runtime/env && set +a

# Recommended isolated runner: creates disposable local Postgres DBs & temp media,
# spawns an isolated server (refusing port 4180), and runs both backend & browser suites
.venv/bin/python scripts/check_access.py --suite all

# Local-only Compose backup restore & SHA-256 object check (local Postgres + .runtime/media;
# for active Supabase data, use scripts.supabase_backup capture / verify-local in docs/HOSTED_OPERATIONS.md)
.venv/bin/python scripts/restore_check.py

# Canonical planning data & schema validation
python3 planning/tests/test_plan.py
```

> **Note on running `pytest` or `playwright` directly:** Sourcing `.runtime/env` directly points `pytest` at `DATABASE_URL` and Playwright at `http://127.0.0.1:4180`, which mutates the active demo database and seeded memberships. Use `scripts/check_access.py --suite all` above, or override `ADMIN_DATABASE_URL` / `DATABASE_URL` / `WORKER_DATABASE_URL` / `MEDIA_ROOT` / `SHIELD_TEST_URL` to point at a disposable local database and isolated server before invoking `.venv/bin/python -m pytest backend/tests -q` or `npm exec --prefix frontend playwright test -- --config frontend/playwright.config.ts`.

| Verification Suite | Scope | Latest Recorded Result |
| :--- | :--- | :--- |
| **Backend Integration (`pytest`)** | RLS policies, advisory locks, idempotency, worker leases, MFA, P1 invitations | **100 / 100 passed** |
| **Browser E2E (`Playwright`)** | Offline restart recovery, 20-report bursts, 360px reflow, 4-role loop, extensions | **50 / 50 passed** |
| **Hosted Live Verification** | Real Google PKCE / Email OTP, 4.7 MB upload checksum, 16 live P1 email/config checks | **16 / 16 passed** |
| **Restore Integrity Drill** | Local Compose drill (`restore_check.py`); hosted Supabase uses `scripts.supabase_backup` (`capture` / `verify-local`) | **Passed (0 mismatches)** |

<img src="docs/assets/shield-divider.svg" width="100%" alt="" />

## 📚 Documentation

| Document | Focus |
| :--- | :--- |
| [`docs/PRODUCT_READINESS.md`](docs/PRODUCT_READINESS.md) | Product coverage, UI/UX decisions, CodeRabbit findings &amp; readiness |
| [`docs/ROLE_ACCESS.md`](docs/ROLE_ACCESS.md) | Role/site access contract, epic traceability &amp; server policy invariants |
| [`docs/HOSTED_OPERATIONS.md`](docs/HOSTED_OPERATIONS.md) | Production deployment on Vercel + Supabase &amp; operational recovery |
| [`docs/HOSTED_P1_VERIFICATION.md`](docs/HOSTED_P1_VERIFICATION.md) | Live P1 invitation delivery, owner config publishing &amp; cleanup evidence |
| [`docs/HOSTED_ROLE_ACCESS_VERIFICATION.md`](docs/HOSTED_ROLE_ACCESS_VERIFICATION.md) | Hosted multi-role workspace &amp; strict boundary verification |
| [`docs/SUPABASE_SETUP.md`](docs/SUPABASE_SETUP.md) | Supabase Auth, private schema transfer &amp; storage setup |
| [`docs/E01_E02_CONTRACT.md`](docs/E01_E02_CONTRACT.md) | Foundation lock ordering, durable-save invariants &amp; device testing |
| [`docs/E03_CONTRACT.md`](docs/E03_CONTRACT.md) | Retry-safe sync engine, auth pauses &amp; multi-tab coordination |
| [`docs/M0_TEST_REPORT.md`](docs/M0_TEST_REPORT.md) | Comprehensive M0 validation report &amp; remaining physical gates |
| [`docs/M0_COMPLETION_CHECKLIST.md`](docs/M0_COMPLETION_CHECKLIST.md) | Step-by-step milestone acceptance checklist |

<img src="docs/assets/shield-divider.svg" width="100%" alt="" />

## ⚠️ Scope &amp; Synthetic Demonstration Notice

- All seeded sites, reports, and fixtures are **fictional**. Source photos are optional.
- SHIELD guides structured field inspection and accountability — **it does not measure AQI, establish legal violations, or certify health outcomes**. *Closed* does not mean air is safe.
- Local plain HTTP is restricted to loopback (`127.0.0.1`); external hosting requires HTTPS. Physical Android device matrix, reviewed Odia localization, real team onboarding, and production pilot governance remain independent release gates.

<div align="center">
  <br />
  <img src="docs/assets/shield-logo.svg" width="52" alt="SHIELD" />
  <br />
  <sub><b>SHIELD</b> — Field evidence. Accountable response.</sub>
</div>
