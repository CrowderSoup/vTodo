# The vTodo Worker

Website, REST API (`/api/v1/`), OAuth (`/o/`) and MCP server (`/mcp`), written in Blood: one Worker and one
WebAssembly module, run by blood-web's `blood-worker.js`, with its data in D1. Attachments are in vUpload, reached through a
service binding.

## Layout

- `app/` — the app, one folder per area:
  - `steps.blood` runs a request from start to end; `addresses.blood` says which address leads where, and `clock.blood` has the jobs
  - `core/` what everything uses: JSON, text, dates and time zones, passwords, signing; `data/` the tables
  - `accounts/` accounts and sign-in, `oauth/` the OAuth provider and device sign-in
  - `workspaces/`, `projects/`, `tasks/` (also custom fields and dependencies), `attachments/`, `ical/`
  - `api/` the REST API, `mcp/` the MCP server, which calls the API's functions
  - `list/` the List and the Board, `panel/` the task panel, `calendar/`, `my_work/`, `settings/` and `site/`
    (landing page, waitlist, site admin) the other pages; `markdown/` how notes are drawn
  - `web/` what all pages share: who is visiting (`visit.blood`), the sidebar, answers and their headers
  - `views/` all the HTML, as blood-web views. See below
  - `jobs/` the nightly export; `google_calendar/` the sync
- `packages/cf/` — requests and answers, D1, fetch, and asking for them step by step (`trip.blood`). Built on blood-web
- `packages/islands/` — the parts of a page that react while someone uses them. See below
- `packages/worker/` — what the Worker's module exports
- `packages/browser/` — the browser's module, `islands.wasm`: the islands
- `packages/vsuite/` — sign-in, sessions, addresses, mail and sorting
- `worker.js` — hands requests and the clock to the module, and streams the landing page's video
- `migrations/` — the database, as numbered SQL files. A deploy applies the new ones
- `static/` — images, scripts and styles, served by Cloudflare under names with a hash (`tools/static.mjs`)
- `tools/` — the build, plus `gen_slug.py` and `gen_zones.py`, run by hand
- `move/` — moving the data to D1 and restoring a backup, see [move/README.md](move/README.md)
- `tests/checks/` — checks of the built Worker, each a program of its own
- `tests/browser/` — the browser tests, their made-up data and their pictures
- `tests/local.mjs` — starts the Worker on this machine for both, with Cloudflare's limits (`limits.mjs`)

`app/**/*_gen.blood` are generated: commit them, but don't edit them.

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

- What a view shows is a struct in the same file, filled in by the page's route.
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

## How a request goes

A page is a plain function from the request and a `cf.Trip` to a response, read from top to bottom:

```
let (v, a) = visit(ctx, mut trip, ask_move(id, "done"))?       // 1. ask
let move_ = move_in(mut a)? ?? return v.my_work_refused(404)    // 2. decide
let after = change_tasks([move_.at], mut trip, writes, reads)?  // 3. write, and read what the answer needs
```

Nothing waits. When an answer isn't there yet, `?` stops the function with the question, blood-web asks it, and the function
runs again from its start with the answer (`packages/cf/trip.blood`, `app/steps.blood`). So it may only depend on the request
and the answers: the time comes with the request, and random values from `trip.random()`.

1. **Ask.** Everything the address and the session need, in one D1 batch.
2. **Decide.** Plain functions on typed rows. They know nothing of a database.
3. **Write.** Everything that changes, in one batch, with the reads for the answer at its end.

Most requests are one or two batches. A third needs a reason.

## The database

- Queries stay typed. `sql"..."` makes a `sql.Query`, which is only data: `build(.Sqlite)` gives the text and the values for D1, and
  a `@derive(sql.Row)` struct is made from the answer. No `needs { sql.Db }`, so nothing has to pass it along.
- A query function returns a `sql.Query`. The function that uses it asks for it.
- An area's `*_data.blood` has its queries, and the other files its rules.

## Two people at once

Between asking and writing, somebody else can write. So a write that was decided from what was read says so:

- Each task has a `revision`. `change_tasks` checks that it is still the one that was read, and raises it. A workspace has one too,
  for its members, projects and fields: `change_spaces`. No other checks are needed for those.
- The check is an insert into a table that only takes a 1. Otherwise D1 refuses the batch, and nothing of it happened.
- Then the request starts over, three times at most, and after that says that it is busy.
- Anything else that was decided from has its own check, as small as possible: `trip.write([sure], writes, then)`.

Adding something needs no check. Neither does anything where the last one wins, like a note. What is used up once (sign-in
codes, invitations) has `used = 0` as its check.

A repeated request finds its receipt: the receipt's key is unique, and is written in the same batch.

## Pages and sessions

- Pages call `visit(ctx, mut trip, more)`, which asks who it is together with `more`, and answers whoever isn't signed in.
- A refusal is a `fail` where it is found: `forbidden(ctx)`, `missing(ctx)`, or `Refused` in the API.
- `v.say("Saved.")`, `v.switch_to(id)` and `v.put_session(...)` change the session. `keep_session()` goes with the writes and
  `renew_cookie` on the answer.
- Forms from other sites are refused in `app/steps.blood`, for every address that isn't for programs.
- `count_try(key, now, window)` counts how often something is tried (`app/web/tries.blood`).

## Jobs

The Worker wakes every minute and takes one job that is due from the table `jobs` (`app/clock.blood`): Google Calendar,
deleting files, cleaning up, and the nightly export. A job that stops halfway is taken again after 15 minutes.

## Checks

`npm run check` runs what CI runs: the unit tests (`npm test`; they are next to the
code in `app/` and `packages/`), then `tests/checks/` against the built Worker in Miniflare. Build
first; one check is `node tests/checks/list.mjs`. A check is for what matters when it goes wrong: two people at once,
and refusals that protect somebody. `jobs.mjs` also runs the check of the backup itself when `vSuite-blood` is next to this repository.

`npm run browser` uses the built app in a real browser, also in CI: what people do in it
(`tests/browser/flows.spec.mjs`), and pictures of its pages on a phone and a laptop
(`tests/browser/pictures.spec.mjs`). It needs Docker, because pictures depend on the machine's fonts. When a
page is meant to look different, take new pictures and commit them:

    npm run browser -- --update-snapshots
    npm run browser -- -g calendar        # only some

What differs is in `build/browser/report/index.html`; CI keeps it with the run as `browser-report`.

## Settings and deploys

`ci/deploy.sh` runs on every merge to `main` that touches `worker/`. Settings anybody may read are in
`production.json`, and the deploy prints them. The private ones (`ADMIN_EMAILS`, `HEARTBEAT_URL`) are in the Forgejo
secret `PRODUCTION_EXTRA`, and the deploy sends them to Cloudflare as secrets. The app's own secrets are kept on Cloudflare: `SECRET_KEY`, `ANTIGEN_CLIENT_SECRET`,
`GOOGLE_CLIENT_SECRET`, `INTEGRATIONS_ENCRYPTION_KEY`, `VUPLOAD_APP_KEY` and `RESEND_KEY`. `cloudflare.config.ts` lists them all.

## Errors

What the Worker logs or throws is in Cloudflare's dashboard under the Worker's
Observability, and grouped under Issues. Script errors in the browser go to GlitchTip
(`SENTRY_BROWSER_DSN`).
