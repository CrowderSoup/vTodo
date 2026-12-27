# Build plan: ordered slices for the Blood port of vTodo

## Baseline test run (how to run it and result)

Run once, on a throwaway PostgreSQL container with a unique name and port, no browser tests, no parallel workers:

```bash
docker run -d --name vtodo-port-test-$$ \
  -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=vtodo -p 55439:5432 postgres:16-alpine
# wait for pg_isready, then:
DATABASE_URL=postgres://postgres:postgres@127.0.0.1:55439/vtodo \
SECRET_KEY=ci-only-not-a-secret \
INTEGRATIONS_ENCRYPTION_KEY=Iy62WAnP2VIiKdr-GOS2ColKJoR09ph2kBvVv1OdZ88= \
uv run python manage.py makemigrations --check --dry-run
DATABASE_URL=postgres://postgres:postgres@127.0.0.1:55439/vtodo \
SECRET_KEY=ci-only-not-a-secret \
INTEGRATIONS_ENCRYPTION_KEY=Iy62WAnP2VIiKdr-GOS2ColKJoR09ph2kBvVv1OdZ88= \
uv run pytest -q -m "not browser" -p no:cacheprovider
docker rm -f vtodo-port-test-$$   # container removed afterwards
```

Result (2026-12-26): `makemigrations --check --dry-run` → `No changes detected` (exit 0); `pytest` → **1040 passed, 38 deselected (browser tests), 1 warning in 66.48s** (exit 0) against PostgreSQL on port 55439. This is the same Postgres setup as `.forgejo/workflows/tests.yml` minus Playwright/Chromium (not installed/started, as requested) and with `-p no:cacheprovider`; the throwaway container was removed. Nine bug reproductions were additionally run against this Postgres with a temporary test file (then deleted; see `BUGS.md`).

Reference is Django. Target shape assumed for this plan: a Worker (`worker/`) using Artery (or equivalent SQL/HTTP layer), D1 for data, R2/ASSETS for static files, and Durable Objects (DOs) only where HARD-PARTS names them. Exact file names are a proposal for ownership; the point is that slices touch disjoint paths so parallel workers do not edit the same files. Every slice ends in runnable tests; do not start a dependent slice until its contract fixtures are frozen. Keep the existing Django suite green and use it as the oracle via recorded HTTP fixtures/golden files (JSON/HTML/cookies/headers/status) captured offline; never point tests at production.

Suggested ownership layout (paths relative to `vTodo-blood/worker/`):
- `src/index.ts` (Worker entry, host router, static, security headers, CORS) — owned by Slice 1 only.
- `src/config.ts`, `src/db/schema.sql`, `src/db/migrations/*`, `src/db/seed/*` — Slice 0; later slices request changes through migrations.
- `src/auth/*` (sessions, Google/OIDC, device/google exchange, account linking) — Slice 2.
- `src/oauth/*` (metadata, authorize, token, device flow, DCR, revoke/introspect, DOT-compatible tables/validators, encryption/hashes) — Slice 3.
- `src/domain/*` (tasks lifecycle/claims/deps/fields/moving/projects/workspaces/activity/ical/import/query logic) — Slice 4.
- `src/api/*` (REST routes/serializers/error mapping) — Slice 5.
- `src/attachments/*` (vUpload client/outbox) — Slice 5 or parallel after domain interfaces fixed; owns its own directory and D1 outbox operations.
- `src/web/*` (HTML pages, HTMX partials, templates/static assets, settings/siteadmin) — Slice 6.
- `src/integrations/*` (Google Calendar) and `src/jobs/*` (cron/scheduled handlers, heartbeats) — Slice 8.
- `src/mcp/*` (MCP host, FastMCP-equivalent tool definitions/schemas, resources, verifier caches, in-process API adapter) — Slice 7.
- `tests/*` split by feature (`tests/contract/*` shared fixtures owned by Slice 1/0; slice-specific files owned by each slice).

---

## Slice 0 — Schema, import tool, identifiers and cross-cutting crypto/signing (foundation)

**Build:** D1 schema from `DATA.md` (all tables + indexes + ON DELETE + selected triggers for append-only/outbox if chosen); migration/import script from PostgreSQL/CSV/JSON dumps preserving IDs/timestamps/JSON/tokens/hashes; `sqlite_sequence` seeding; ID generators (`AUTOINCREMENT` + preserving explicit ids); D1 batch helper; encryption/Fernet-compatible AES/HMAC using existing `INTEGRATIONS_ENCRYPTION_KEY`; password-hash verifiers (Django PBKDF2/other defaults needed for any existing password; client secret custom PBKDF2 1 iteration; SHA-256 token checksums; `vtd_` sha256; Django TimestampSigner for waitlist links + SECRET_KEY); time/date codecs (UTC ISO text, dates, times, JSON number/bool preservation); app config loader with all env names/defaults; test harness (fake D1/SQLite + local Miniflare-style tests) and golden contract capture format.

**Exit tests:** schema tests (all 43 tables when full parity; unique/check/partial/expression indexes; FK actions; JSON checks); import round-trip/count/hash checks on synthetic fixture covering all special values; crypto vectors generated offline from Django functions for Fernet, Django password hasher, custom client secret hasher, Django signing token, SHA-256 token checksum, `vtd_` token verification; SQLite functional parity tests for queries listed in HARD-PARTS §7. **Do not need any HTTP route yet.**

**Parallel:** after Slice 0 freezes schema/codecs, Slices 1, 2, 3, 4 can begin in parallel on separate directories. Any schema change after freeze requires a migration owned by Slice 0.

## Slice 1 — HTTP shell: Worker routing, static/templates, headers/cookies, health, landing, waitlist, App Links, security

**Build:** Worker entry/router that reproduces `config/asgi.py` host routing (main host vs MCP hostname, `/up`, video Range streaming, assets, 404/405 behavior), security headers/CSP/HSTS/cookies/CSRF/GZip/error pages, static asset serving (same paths/hashes, fonts/CSS/JS/htmx/vendor, manifest static URL names), base layout/sidebar/templates for landing and waitlist; routes `/up/`, `/.well-known/assetlinks.json`, `/`, `/waitlist/`, `/waitlist/confirm/<token>/`, `/login/` (stub/real session hooks), `/home/`, `/login/logout/` handler skeleton; cache abstraction (DO/D1 atomic counters for rate limits) and email abstraction interface (SMTP replacement seam) with console test backend; request-scoped memo mechanism; session cookie/CSRF middleware semantics.

**Exit tests:** golden tests for all Slice 1 paths: status, headers (CSP, HSTS with DEBUG false, cache, content-type, compressed), cookies, HTML snapshots (landing/waitlist/login), waitlist signed-link/idempotency/rate-limit/email failure cases, bot honeypot, assetlinks fingerprints/404/405, `/up`, video 200/206/304 headers, CSRF enforcement on POST, host routing and 404s on MCP host (stub MCP app). **Independent of DB domain tables except waitlist/queue/config.**

**Parallel:** landing/static work can proceed alongside Slice 2 auth; route table/header middleware owned only here. Coordinate `src/index.ts` changes via this slice (others export route handlers from their directories).

## Slice 2 — Accounts and sessions: user bootstrap, Google/OIDC sign-in, Android Google exchange, settings identity endpoints

**Build:** session store compatible with chosen strategy (signed cookie or D1 `django_session`/KV; exact cookie names/flags/CSRF), `/login/`, `/accounts/*` allauth-equivalent flows (Google OAuth code+PKCE/state, token exchange/JWKS, `/accounts/google/login/token/`, OIDC optional provider with dynamic discovery/JWKS/PKCE, callback redirects/messages/connect refusal rules), `pre_social_login` linking (`EmailIdentity` case-insensitive, verified claims, single user, invite gate, profile sync name/avatar), user bootstrap DO/service (personal workspace+membership+board+4 statuses+default fields, atomically), account settings POST/GET (`/settings/` partial identity? full routes in Slice 6 can reuse handlers), `GET/POST /api/v1/auth/google/`, `POST /api/v1/auth/sign-out/`, device token creation (`vtd_` hash), API auth layer basics (`Token` + device token + session + `X-Vtodo-Act-As`, `X-Workspace-Id` active workspace resolver + permissions), DRF-equivalent error responses/throttle for Google POST; agents create/rename/reissue/delete token and `/api/v1/agents/` (could move to Slice 5 if strict; keep agent model services here because auth/linking uses it).

**Exit tests:** pytest-equivalent port tests mirroring `apps/accounts/tests`, `apps/api/tests/test_google_sign_in.py`, `apps/users/tests`, `apps/api/tests/test_agents.py` (auth portions), `tests/test_security_settings.py`, session/cookie/CSRF/redirect tests, invite-only/private/open signup, failed user creation leaves invite unconsumed (new regression test), ID/kill test of existing `vtd_`/API token fixtures, OIDC mocked discovery/JWKS/token (no network). Rate limit/throttle tests with fake clock.

**Parallel:** can run as soon as Slice 0 crypto + Slice 1 HTTP shell interfaces exist. Own `src/auth/`, `src/api/auth*`; avoid Slice 3 `src/oauth/` except shared token tables/helpers contract from Slice 0.

## Slice 3 — OAuth 2.1 authorization server, device flow, DCR, metadata, MCP token verification

**Build:** `/o/` and root `/.well-known/` endpoints exactly per CONTRACT §4: metadata (RFC 8414/9728), authorize consent template/flow (PKCE S256 required), token endpoint (authorization_code, refresh_token with non-rotating MCP grace vs rotating device clients, device_code), revoke/introspect, device authorization (vchat allowlist, content-type/image-form handling, 600s/interval 5, rate limit, DCR device_code block), verification page `/o/device/` (login required, approve/deny, rate limits, exact HTML/text), disabled routes 404, DOT management UI routes (`/o/applications/...`, `/o/authorized_tokens/...`), OIDC optional `/o/.well-known/...` routes (404 when disabled; exact behavior), migrations-equivalent seed for `vchat` Application, client secret hasher compatibility (`client_secret_pbkdf2_sha256` 1 iter), token checksum/raw token storage and token validators (scope tasks, audience/resource rules, whoami restrictions), DOs for device grant/token family locking; shared verifier helper for MCP (`is_valid_mcp_token` logic).

**Exit tests:** port `tests/test_device_oauth.py`, `apps/api/tests/test_oauth_api.py`, `test_oauth_refresh.py`, `test_oauth_whoami.py`, `test_oauth_metadata.py`, `test_client_secrets.py`, `test_device_tokens.py`, `test_dependencies_api.py` OAuth portions; golden HTTP headers/body/status for metadata, DCR, device-authorization, token errors, authorize consent redirects, revoke/introspect; concurrency tests (two parallel approvals/polls/refreshes only one issues tokens), token fixtures from existing rows/tokens survive, vchat client migration/compatibility.

**Parallel:** depends on Slice 0 + auth/session/base template from Slice 1/2 but largely owns `src/oauth/`; can proceed simultaneously with Slice 4 domain and Slice 5 API read/write routes (OAuth tests call API; integration at boundary through existing API route stubs/contract fixtures).

## Slice 4 — Core domain: workspaces, boards, projects, statuses, fields, tasks lifecycle/claims/dependencies/activity/ical/import/moving

**Build:** pure domain/services + D1/DO implementations in `src/domain/`: workspace personal/shared/membership/roles/handoff/fold, board/saved filters, projects CRUD/color/archive/delete/fold, status provisioning/fixed four/colors, custom fields definitions/presets/options merge/parse/display/carry, tasks CRUD/serialization fields, lifecycle state machine, claims leases, dependencies rules/cycles/activity, activity append-only, moving/refile/fold, recurrence spawn, iCal export/import parser/planner/apply, search/filter/sort/group/board/list/calendar/my-work query builders, timezone/date helpers, request memo. Include DOs for workspace dependency edits, claims/recurrence/moves, field bulk updates where needed, and batch transaction helpers for atomic task mutations. Expose service functions with explicit auth context (user/agent/workspace) and source label.

**Exit tests:** port every existing `apps/tasks/tests/*` and `apps/boards/tests/*`, `apps/workspaces/tests/*`, `apps/tasks/tests/test_ical*`, `apps/accounts/tests` linking portions, `tests/test_page_speed.py` query-count equivalents: lifecycle transitions/reopen/archive/status redefined, recurrence cases (due/from completion/open sibling/no assignee/fields asked cleared), claims conflict/lease bounds/claim-next, dependencies self/same workspace/cycle/duplicate/activity/move drop, fields parse/merge/clear/carry/order/reasons/comments, moving workspace assignee/claim/attachments/activity follow, fold blockers/tags/project name suffix, ical roundtrip/TZID/warnings/bugs fixed, filters sort/group/lane/project/visibility, delete cascades/activity rows, fixed constraint/unique/race tests for Slice 0 helpers.

**Parallel:** depends only on Slice 0 schema/codecs; can run in parallel with Slices 2 and 3. Own `src/domain/*` and domain tests; expose interfaces for API/Web/MCP consumers. Any change to domain service signatures requires notifying Slices 5/6/7 (contract freeze at slice start).

## Slice 5 — REST API layer + attachments (vUpload client/outbox) + Android compatibility

**Build:** all `/api/v1/` routes and exact DRF representations/status/error shapes per CONTRACT §5, query params, pagination-less arrays, auth chain integration from Slice 2/3, `move-workspace`, reorder, claim/release/claim-next, export/import, comments with multipart/files/file_ids, attachments start/finish/upload/download/delete, dependencies GET/POST/DELETE, activity, projects/statuses/fields/assignees/workspaces/agents; schema/docs endpoints (`/api/schema/`, `/api/docs/`, `/api/redoc/`) with OpenAPI generation/serve (at least schema parity for clients); attachments service: vUpload HTTP client with exact endpoints/timeouts/retry/error mapping, direct upload URL pass-through, download 302 `Cache-Control`/`Referrer-Policy` (web vs API differences), multipart relay, inline image rules, MCP fetch link; PendingDeletion outbox with DO/D1 claim/retry (replaces `FOR UPDATE SKIP LOCKED` + on_commit) and Workspace/User deletion owner/file queue logic; fix verified API bugs per BUGS (status validation/color validation/due_time clearing/etc.) with contract note that fixed behavior is intentional.

**Exit tests:** port `apps/api/tests/test_views.py`, `test_activity_api.py`, `test_agents.py` API, `test_attachments_api.py`, `test_device_oauth` API integration, `test_oauth_api.py`, `test_dependencies_api.py`, `test_workspaces_api.py`, `apps/attachments/tests/*` service/outbox/idempotency, Android `VtodoApi.kt` request/response golden fixtures (including `?open=true`, field shapes, error handling), invalid-input/matrix tests from BUGS, concurrency tests for claims/outbox/refresh/token/moves.

**Parallel:** depends on Slice 2 auth + Slice 3 OAuth + Slice 4 domain; attachments sub-slice can start as soon as Slice 0 + auth/service contracts exist (own `src/attachments/*`), while API routes consume domain/attachments mocks. Do not let API/attachments edit `src/domain/*`; file issues to Slice 4 owner.

## Slice 6 — Web HTML app and HTMX partials + settings/siteadmin + browser JS/CSS parity

**Build:** all HTML routes (board, list, my-work, calendar, projects, workspaces, settings pages and partials, siteadmin, attachments web handlers, integrations pages) and static CSS/JS (app.js/attachments.js/theme/vendor) matching existing DOM ids, hx-* attributes, data-* attributes, script behavior (drag/drop, filters, display menu, editor, confirm modal, toast events, picker, keyboard shortcuts), exact templates/context values; session filter/layout state cookie/session persistence; HTMX headers (`HX-Trigger`, `HX-Trigger-After-Swap`, `HX-Redirect`), `HX-Current-URL`/`HX-Target` branching; role errors/redirects; settings actions and siteadmin/email invite flows using Slice 1 email/cache; integrations connect/callback/disconnect web UI hooks (call Slice 8 service); fix verified web bugs (due_time clearing, invalid date 500, JSON array attachment 500, display name length, ical UID, recurrence timezone, invite atomicity) with tests; preserve `/admin-panel/` (custom, not Django admin).

**Exit tests:** port/adapt existing Django tests for board/catalog/calendar/mywork/list/settings/users/siteadmin/waitlist/attachments web views and all template/JS contract tests (`tests/test_csp.py`, `tests/test_vsuite_theme.py`, `tests/test_app_links.py`, `test_csp` templates, page speed query counts) without launching browsers; golden HTML snapshots/structural DOM assertions and JS unit-style fixtures captured from current static files; manual/optional Playwright only if approved (not in this task). Verify every HTMX response event and status code.

**Parallel:** templates/static can proceed in parallel with Slices 2–5 using frozen contract and route handler interfaces; web backend handlers depend on domain/API services (Slice 4/5) and auth (Slice 2). Own `src/web/*`, `templates/`, `static/` outputs; CSS/JS parity work is disjoint from API/domain/MCP.

## Slice 7 — MCP host: exact tools, schemas, resources, auth verification, in-process API bridge

**Build:** MCP hostname routing (or shared host per config), stateless streamable HTTP JSON-RPC endpoint `/mcp`/`/mcp/`, CORS/preflight, RFC 9728 protected-resource metadata, bearer token verification with exact validator/scope/audience/device-grant rejection + caches TTL/bounds (and invalidation on 401), 33 tools with **verbatim names, descriptions, parameter order/defaults/types, JSON schemas** from CONTRACT Appendix B, exact tool result text formatting (`json.dumps(indent=2, default=str)`), error text `Error <status>: <detail>`, workspace/act_as resolution, filtering rules inside `list_tasks`, attachment MCP workflows (inline/base64/upload/link/text read max 256KB/1MB), dependencies error aggregation, resources 3 exact URIs/descriptions/text and today/overdue behavior (decide/fix timezone bug per owner), in-process bridge calling Slice 5 API/service with caller token and `X-Vtodo-Client:mcp` + headers/trace; stdio CLI mode can remain external Python or port later (not Worker); tests for tools/list schema byte-equality and every MCP tool against API behavior.

**Exit tests:** port `mcp_server/tests/*` and `tests/test_asgi.py` / `test_device_oauth` MCP cases; schema fixture generated from Django `mcp.list_tools()` must match exactly (names/descriptions/schemas/output wrapper); host routing/404/health/CORS/401 WWW-Authenticate/resource metadata; cache revocation/500 semantics; each tool happy/error path; concurrency/streaming; `act_as`, workspace name resolution, attachments, export/import, claims.

**Parallel:** host/routing/verifier/resource skeleton can start after Slice 0/1; tools need Slice 5 API and Slice 4 domain; can be developed against route contracts/mocks in parallel and integrated after Slice 5. Own `src/mcp/*`.

## Slice 8 — Integrations + scheduled jobs + observability/telemetry hooks

**Build:** Google Calendar connect/callback/disconnect routes (OAuth state, Fernet token encryption, calendar create/delete, revoke, ExternalLink cleanup) already stubbed from Slice 6; Google Calendar sync service with fetch/timeout/error state transitions; periodic jobs as Cron Triggers/scheduled handler with DO locks/alarms and exact intervals/heartbeats/retries (Google sync, vUpload outbox purge, expired device grant purge); `runjobs` equivalent CLI/script if needed; Sentry/GlitchTip hooks optional; email/outbox queue retries; KV/cache expiry for Google certs; static video/assetlink already Slice 1. Also optional admin/CLI `tags_to_fields` one-shot equivalent if used.

**Exit tests:** port `apps/integrations/tests/*` with fake Google Calendar server/mock fetch, `tests/test_periodic.py`, `tests/test_cache_config.py`, cache/rate-limit concurrency, job error isolation/deactivation/heartbeat/no ping on failure, sync reconcile update/delete/idempotency, disconnect cleanup, encryption round-trip with existing ciphertext fixtures, outbox retry attempts/last_error, cron overlap lock test, device grant purge clock tests.

**Parallel:** can begin after Slice 0 crypto + Slice 2/4 models/services; Google Calendar web routes touch Slice 6 templates but keep handlers in `src/integrations/*`; job handlers in `src/jobs/*`, cron config in `wrangler`/config owned here; no other slice edits these directories.

## Slice 9 — Cutover readiness, parity harness, performance, and decommission

**Build:** end-to-end contract test runner comparing Django golden responses (recorded offline from local test suite with synthetic data; no production) to Worker for all 218 routes + 33 MCP tools/resources; migration rehearsal with synthetic dump + subset of anonymized shape; load/edge tests (large lists, JSON fields, many deps, timeout limits, D1 batch sizes, DO concurrency), security header/cookie/CSP/CSRF/CORS checks, token/ID/signed-link continuity checks, Android/vChat fixture replay against Worker locally; runbook for DNS switch and rollback, Postgres snapshot/read-only window, stop periodic jobs, flush outbox; docs update (README/tests commands); remove port docs? keep.

**Exit tests:** full parity suite green, concurrency stress, migration dry-run verifies counts/hashes, no missing route/tool/schema diffs, run full Django suite still green.

**Parallel:** test harness can be built alongside Slices 5–8 once contract/golden format exists; cutover only after all slices complete.

---

## Dependency graph / parallel batches

- Batch A (serial): **Slice 0**.
- Batch B (parallel): **Slice 1**, **Slice 2** (after 0/1 contracts), **Slice 3** (after 0/1/2 session hooks), **Slice 4** (after 0) — disjoint ownership; shared interfaces frozen in writing (CONTRACT, DATA, domain auth context type).
- Batch C (parallel where interfaces permit): **Slice 5** (needs 2,3,4), **Slice 6** (needs 1,2,4; can start templates/static early), **Slice 7** (skeleton needs 1/3; tools need 4/5), **Slice 8** (needs 0/2/4; web connect UI needs 6).
- Batch D: **Slice 9** after B/C, with parity harness started earlier by a separate test owner (test files disjoint from production files).
- Files that must not be edited concurrently: `src/index.ts` (Slice 1 owns; others export handlers), `src/db/schema.sql`/migrations (Slice 0 owns), `src/domain/*` (Slice 4 owns), `src/auth/*` (Slice 2), `src/oauth/*` (Slice 3), `src/api/*` (Slice 5), `src/attachments/*` (Slice 5), `src/web/*`/templates/static (Slice 6), `src/mcp/*` (Slice 7), `src/integrations/*`/`src/jobs/*` (Slice 8), shared contract tests (`tests/contract/*`) (Slice 9/test owner).
