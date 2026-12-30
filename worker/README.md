# The vTodo Worker

Website, REST API (`/api/v1/`), OAuth (`/o/`) and MCP server (`/mcp`), written in Blood.
One SQLite Durable Object (`Data`) holds every table. Attachments are in vUpload,
reached through a service binding.

## Layout

- `app/` — the app, one folder per area:
  - `entry.blood` sends every request on its way; `addresses.blood` says which address leads where
  - `object/` the object: its operations, opening and closing it, receipts, loading a backup
  - `core/` what everything uses: JSON, text, dates and time zones, passwords, signing
  - `accounts/` accounts and sign-in, `oauth/` the OAuth provider and device sign-in
  - `workspaces/`, `projects/`, `tasks/` (also custom fields and dependencies), `attachments/`, `ical/`
  - `api/` the REST API, `mcp/` the MCP server
  - `web/` the frame of every page, the Board and the List; `calendar/`, `my_work/`, `settings/` and
    `site/` (landing page, waitlist, site admin) the other pages; `markdown/` how notes are drawn
  - `jobs/` scheduled jobs, live updates and the nightly export; `google_calendar/` the sync

  In most folders `*_routes` or `*_api` answers requests in the Worker, `*_view` prepares what a page
  shows, and `*_data` or `*_actions` runs inside the object
- `templates/` — all the HTML, in Django's template language, one folder per area. See below
- `packages/cf/` — what the app knows of Cloudflare: requests and answers, the object's storage,
  fetch, crypto. Built on blood-web
- `packages/cf_host/` — the JavaScript side of that: `cloudflare.js`, and blood-web's
  `blood-worker.js` with host functions added
- `packages/worker/` — what the module exports: requests, object operations
- `packages/dtl/` — draws the templates. Copied from ichor
- `packages/vsuite/` — sign-in, sessions, addresses, mail and sorting
- `worker.js` — the entry point around the Blood module: gzip, headers, live updates, the object's class
- `migrations/` — the database, as numbered SQL files. Each runs once, when the object starts
- `static/` — images, scripts and styles, served under hashed names
- `tools/` — generators the build runs, plus `gen_slug.py` and `gen_zones.py`, run by hand
- `move/` — restoring from a backup, see [move/README.md](move/README.md)
- `tests/checks/` — checks of the built Worker, each a program of its own
- `tests/browser/` — the browser tests, their made-up data and their pictures
- `tests/local.mjs` — starts the Worker on this machine for both, with Cloudflare's limits (`limits.mjs`)

`app/**/*_gen.blood` and `gate_exempt.mjs` are generated: commit them, but
don't edit them. `app/web/templates_gen.blood` is the exception: every build makes it, and it isn't committed.

Some names and formats come from the Django app this replaced and have to stay, because existing
data uses them: tables such as `django_session`, password hashes, signed links and slugs. The same
goes for the keys in `app/core/stored_keys.blood`.

## Pages

A route asks the object for data, and `draw_page(ctx, "calendar/calendar.html", …)` fills in a template that
extends `base.html`. `draw("calendar/_day_cell.html", data)` does it for a part of a page; the names of parts
start with `_`. What a template can show is a `Shown` (`app/web/templates.blood`): text, numbers, dates, lists
and so on. Text is escaped, unless it is given as `.Html`.

The build compiles the templates into the Worker. It stops when one can't be read, or includes or extends one
that isn't there. A name in a template that the data doesn't have shows nothing, as in Django.
In tests (`TEST_MODE` is `1`) it is an error with the template and line, where it is shown or looped over.
Conditions may ask for any name; for a value that can be absent, write `{{ name|default:"" }}`.

## Operations on the object

The Worker reaches the data only with `Data.call("name", args)`, JSON in and out. `app/object/operations.blood`
lists every operation, in four tables: also while vTodo is closed or only while it is open, and one
transaction or allowed to wait. To add one, write the function and put it in a table. The build
stops when one that writes isn't a transaction, or has no receipt (which makes a repeated call safe)
and no reason why not in `tools/gen_gate.mjs`.

## Checks

`npm run check` runs what CI runs: the unit tests (`npm test`; they are next to the
code in `app/` and `packages/`), then `tests/checks/` against the built Worker in Miniflare. Build
first; one check is `node tests/checks/rules.mjs`. Not in CI:

- `tests/checks/export.mjs`, `export_now.mjs` and `restore.py` — the nightly export and
  restoring it. They need `vSuite-blood` next to this repository
- `tests/checks/speed_sizes.mjs`, `speed_pages.mjs` — timings with 20,000 tasks

`npm run browser` uses the built app in a real browser, also in CI: what people do in it
(`tests/browser/flows.spec.mjs`), and pictures of its pages on a phone and a laptop
(`tests/browser/pictures.spec.mjs`). It needs Docker, because pictures depend on the machine's fonts. When a
page is meant to look different, take new pictures and commit them:

    npm run browser -- --update-snapshots
    npm run browser -- -g calendar        # only some

What differs is in `build/browser/report/index.html`; CI keeps it with the run as `browser-report`.

## Settings and deploys

`ci/deploy.sh` runs on every merge to `main` that touches `worker/`. Settings that aren't secret are in
`production.json`; the Forgejo secret `PRODUCTION_EXTRA` adds the private ones (`ADMIN_EMAILS`,
`HEARTBEAT_URL`). The app's own secrets are kept on Cloudflare: `SECRET_KEY`, `ANTIGEN_CLIENT_SECRET`,
`GOOGLE_CLIENT_SECRET`, `INTEGRATIONS_ENCRYPTION_KEY`, `VUPLOAD_APP_KEY`, `RESEND_KEY`, `CRON_KEY` and
`LOADER_TOKEN`. `cloudflare.config.ts` lists them all.

## Errors

What the Worker or the object logs or throws is in Cloudflare's dashboard under the Worker's
Observability, and grouped under Issues. Script errors in the browser go to GlitchTip
(`SENTRY_BROWSER_DSN`).
