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
  - `web/` the Board, the List and the task panel; `calendar/`, `my_work/`, `settings/` and `site/`
    (landing page, waitlist, site admin) the other pages; `markdown/` how notes are drawn
  - `views/` all the HTML, as blood-web views. See below
  - `jobs/` scheduled jobs, live updates and the nightly export; `google_calendar/` the sync

  In most folders `*_routes` or `*_api` answers requests in the Worker, `*_data` or `*_actions` runs inside the object
- `packages/cf/` — what the app knows of Cloudflare: requests and answers, the object's storage,
  fetch, crypto. Built on blood-web
- `packages/cf_host/` — the JavaScript side of that: `cloudflare.js`, and blood-web's
  `blood-worker.js` with host functions added
- `packages/islands/` — the parts of a page that react while someone uses them. See below
- `packages/worker/` — what the Worker's module exports: requests, object operations
- `packages/browser/` — the browser's module, `islands.wasm`: the islands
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
don't edit them.

Some names and formats come from the Django app this replaced and have to stay, because existing
data uses them: tables such as `django_session`, password hashes, signed links and slugs. The same
goes for the keys in `app/core/stored_keys.blood`.

## Pages

The HTML is Blood: a view is a function that draws on a `web.View`, blood-web's. `app/views/` has them all, and no
other folder draws.

```blood
pub fn devices_view(devices: Vec<Device>, mut v: web.View<()>) {
    v.section(class: "page-shell page-shell--narrow") { v =>
        v.h1(class: "page-heading") { v => v.text("Devices") }
        for device in devices { ... }
    }
}
```

- What a view shows is a struct in the same file. A route asks the object for data and reads the answer into it with
  `read_as` (`app/object/object.blood`). What is null or missing gets the struct's default.
- `app_page` (`frame.blood`) draws a view as a whole page with the sidebar. `web.render_html` draws only a part of one.
- `v.text` and `v.attr` escape what they are given, and addresses that could run a script are left out.
  Only `web.Html.trusted` puts in HTML as it is: the icons, and Markdown that
  `md_render` (`markdown/`) has cleaned.
- Set an element's attributes before drawing inside it: a later one is dropped.
- `id`, `class`, `title` and `label` can be arguments when the text is fixed or a variable. Text that is put together,
  like `"task-${id}"`, goes in the body: `v.attr("id", "task-${id}")`.
- blood-web leaves out `on…` attributes. Mark the element with a `data-…` attribute that `static/elements.js` listens for.

What reacts to every key or click is an island: a blood-web `App` in `packages/islands/`, with its state, its messages and
its tests together. There is one for each area: the List and Board (`tasks/`), the Calendar, My work, and the task panel
(`panel/`) with the tag input and the assignee picker in it. A view draws it with `v.mount`, so it is in the page from the start, and
in the browser `islands.wasm` takes over. To add one, also name it in `packages/browser/browser.blood`.

- Menus are the browser's popovers (`popover`, `popovertarget`), and copying text is `v.tap(.Copy { .. })`. They need
  no island.
- The List, the Board, the Calendar and My work send one enum, `Ask`, to their own address and get one, `Answer`, back
  (`content.blood` of each), so the browser and the server can't disagree about it. `packages/islands/asks.blood` keeps
  their loads and saves in order: a late answer never replaces what is newer, and a save is never aborted.
- The panel asks the server itself, and every answer is one struct, `Answer` (`panel/content.blood`), sent with
  `web.encode`. The server puts dates, sizes and Markdown in words and HTML; the browser only draws them.
- An element with `data-panel="/board/tasks/12/panel/"` opens that in the panel.
- `static/elements.js` has what Blood can't do in a browser, as elements that tell an island what happened like an input
  does: the Markdown editor, sending a file, dragging a task, and handing a change in the panel to the page beside it.

## Operations on the object

The Worker reaches the data only with `Data.call("name", args)`, JSON in and out. `app/object/operations.blood`
lists every operation, in four tables: also while vTodo is closed or only while it is open, and one
transaction or allowed to wait. To add one, write the function and put it in a table. The build
stops when one that writes isn't a transaction, or has no receipt (which makes a repeated call safe)
and no reason why not in `tools/gen_gate.mjs`.

## The database

Queries are written with Blood's `sql` package: tables and columns come from the structs in `app/data/` or beside the
query, so a wrong name doesn't compile, and every value is bound. They are in files of their own (`*_data`, `*_queries`),
apart from the rules that use them. An operation is one transaction already.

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
