# The vTodo Worker

Website, REST API (`/api/v1/`), OAuth (`/o/`) and MCP server (`/mcp`), written in Blood with
artery-workers. One SQLite Durable Object (`Data`) holds every table. Attachments are in vUpload,
reached through a service binding.

## Layout

- `app/` — the app. The number in a file name is its area: `t01` the object, its gate and the
  loader routes, `t02` time zones, signing and JSON, `t03` routing and static files, `t04`/`t05`
  accounts and sign-in, `t06`/`t07` OAuth and device sign-in, `t08`-`t13` workspaces, fields, tasks,
  dependencies and iCalendar, `t14`-`t16` attachments, REST API and comments, `t17` MCP,
  `t19`-`t22` web pages, `t23` scheduled jobs, Google Calendar and the nightly export
- `worker.js` — the entry point around the Blood module: gzip, headers, the object's class
- `migrations/` — the database, as numbered SQL files. Each runs once, when the object starts
- `static/` — images, scripts and styles, served under hashed names
- `vendor/vsuite/` — Blood shared by the vSuite apps. Don't edit the copy
- `tools/` — generators the build runs, plus `gen_slug.py` and `gen_zones.py`, run by hand
- `patches/` — changes to artery-workers, applied by `npm ci`
- `move/` — restoring from a backup, see [move/README.md](move/README.md)
- `dev/` — the checks
- `browser/` — the browser tests, their made-up data and their pictures

`app/*_gen.blood`, `app/t03_web_assets.blood` and `gate_exempt.mjs` are generated: commit them, but
don't edit them.

Some names and formats come from the Django app this replaced and have to stay, because existing
data uses them: tables such as `django_session`, password hashes, signed links and slugs.

## Checks

`npm run check` runs what CI runs: the unit tests, then the checks in `ci/test.sh` against the built
Worker in Miniflare. Build first. Not in CI:

- `dev/check_export.mjs`, `dev/check_export_now.mjs`, `dev/check_restore.py` — the nightly export and
  restoring it. They need `vSuite-blood` next to this repository
- `dev/check_perf.mjs`, `dev/check_t5_web.mjs` — timings with 20,000 tasks

`npm run browser` uses the built app in a real browser, also in CI: what people do in it
(`browser/flows.spec.mjs`), and pictures of its pages on a phone and a laptop
(`browser/pictures.spec.mjs`). It needs Docker, because pictures depend on the machine's fonts. When a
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
