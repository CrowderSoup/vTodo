# Moving vTodo: from Django and Postgres to the Worker and Durable Object

Follow this from top to bottom. `worker/dev/move_proof.py` runs the same steps on made-up data
(throwaway Postgres, export, load, open, close, whole-state back, reopen checks). When vUpload and
vHub move the same evening, `vSuite-blood/WINDOW-1.md` leads and this page is vTodo's part of it.

**What protects you.** Until `open.py` succeeds the new app answers 503 to normal requests, also
before a load has started. `open.py` compares every row and every sequence with a fresh read of
the old database and opens only when all of them match; there is no force option. Once opened
(also after `close.py`) load and open refuse forever. The old server and database are only read.

## Antigen mapping tool (for the window program and the operator)

The tool is **`worker/move/mapping.py`** (run with vTodo's `.venv/bin/python`, after
`open.py` and before the first backup and the names):

```sh
.venv/bin/python worker/move/mapping.py --url "$VTODO" --token-file "$TT" \
  --mapping /path/to/antigen-mapping.json
```

It reads the reviewed mapping file (the vHub-style `{"issuer": ..., "accounts": [...]}`
file, also accepting plain lists, `links`, or a dict) and matches each entry to a vTodo
human account by verified email first, then username, then an explicit vTodo `account_id`
(an `account_id` from another app's mapping is ignored when an email or username is
given). It shows the matches and stops before writing anything if any human account is
unmatched, an entry matches nobody, two entries match one account or sub, an existing
link conflicts, or an email match is doubtful. With no problems it asks for a deliberate
`yes` on stdin; the window program can pass `--yes` (or type `yes`) to apply. It prints
`applied N link(s)` and is safe to run twice (`applied 0` the second time; `unlinked: true`
entries and agents are left unlinked). The window program may therefore call it as:

```sh
.venv/bin/python worker/move/mapping.py --url "$VTODO" --token-file "$TT" \
  --mapping "$MAPPING" --yes
```

The existing `/_load/admin/mapping-review` and `/_load/admin/mapping-apply` routes remain
the protected door it uses.

## 1. Days before (nobody waits)

- [ ] The proofs pass on the commit that is deployed: `worker/dev/move_proof.py`,
  `worker/dev/check_move_agent.py`, `worker/dev/check_move_chunks.py`, `worker/dev/check_move_temp.py`,
  plus the app checks in `worker/package.json`.
- [ ] Bucket `vtodo-files` exists and the Worker is deployed closed, with its secrets:
  `SECRET_KEY`, `LOADER_TOKEN`, `INTEGRATIONS_ENCRYPTION_KEY`, `GOOGLE_CLIENT_ID`,
  `GOOGLE_CLIENT_SECRET`, `ANTIGEN_CLIENT_ID`, `ANTIGEN_CLIENT_SECRET`, `CRON_KEY`,
  `VUPLOAD_APP_KEY`, optional `RESEND_KEY`, `SENTRY_DSN` and other settings in `port/ADDRESSES.md`.
  Check `VUPLOAD_UPLOAD_ORIGIN` is the R2 upload origin.
- [ ] `todo.crowder.cloud` is a new name that points at the new Worker already and says 503. The
  old names (`vtodo.crowdersoup.com`, `mcp.vtodo.crowdersoup.com`) still point at the old server,
  with DNS TTL 5 minutes or less.
- [ ] A read-only R2 key for `vtodo-files`, for the backup after opening; the home-server backup has
  one too and its age key is at hand.
- [ ] Run `worker/move/export.py` once against the old database in a private shell and look at the
  manifest and rows. It only reads.

**Schedules.** The nightly export runs at 03:00 UTC (20:00 in Denver in winter). Cloudflare did
not fire a schedule deployed 3 minutes ahead; allow **20 minutes** ahead for any temporary schedule,
and remember that time is all closed time. Do not add a temporary schedule for the first export:
after opening, `worker/move/export_now.py` has it made right away.

## 2. Terminal (nobody waits)

Use bash on the laptop. The folder with the exports is removed when you leave this shell.

```sh
cd ~/Projects/git.crowdersoup.com/CrowderSoup && export ROOT=$PWD
python3 vSuite-blood/common/backup/private.py          # a new shell; now you are in $PRIVATE
cd $ROOT/vTodo-blood
export DATABASE_URL=postgresql://...                    # the old database
export R2_ENDPOINT=... R2_ACCESS_KEY_ID=... R2_SECRET_ACCESS_KEY=...
export TO="--url https://todo.crowder.cloud --token-file $HOME/.vtodo-loader-token"
export RUN=move-$(date +%Y%m%d-%H%M); echo $RUN
```

Write `$RUN` down outside `$PRIVATE`. vTodo's Python programs use this checkout's `.venv`.

## 3. Freeze and load (the family waits from here)

Stop the old app (`kamal app stop` in the old vTodo folder), wait 10 seconds for a last save, and
check that stopping it also stopped its periodic jobs. The old database stays on and unchanged.
If vUpload moves too, stop the old vUpload after vTodo, finish vUpload's move up to its opening
before opening vTodo; browser attachment uploads need the new vUpload.

```sh
.venv/bin/python worker/move/export.py --out "$PRIVATE/vtodo"
.venv/bin/python worker/move/load.py $TO --dump "$PRIVATE/vtodo" --run $RUN
```

The load is repeatable and resumes after an interruption by running the same command. If it says
another run is active because a newer export must replace it, give that started run up first:
`.venv/bin/python worker/move/reset.py $TO --run <started run>`, then export and load with a new
`$RUN`. The app stays closed and reset refuses once it has ever been opened, also after `close.py`.

## 4. Verify and open, then look

```sh
.venv/bin/python worker/move/open.py $TO
```

`open.py` runs the complete comparison with a fresh export from the old database, checks every
row, sequence and schema count, then calls `/_load/open`. It refuses without changing anything
when a row or sequence differs, or when the load is not finished. Do not run `verify.py` before it;
that repeats the same work while the app is closed.

Look in a private window at `https://todo.crowder.cloud` (and at the old names via `/etc/hosts` or
`--resolve`):

- [ ] Sign in; an old task, list, board, comment and API token are there.
- [ ] An old attachment downloads and a new upload/download/delete works.
- [ ] The old address and old MCP address answer an existing agent token; `/up/` is 200.
- [ ] No new errors in Sentry/GlitchTip.

## 5. The first export and the backup

```sh
export R2_ENDPOINT=... R2_ACCESS_KEY_ID=... R2_SECRET_ACCESS_KEY=...
python3 worker/move/export_now.py $TO --bucket vtodo-files
```

It asks the app for its nightly export now, waits until it is published (a minute plus the export)
and checks it with `check_export.py`; it has to end with `export ok: vtodo run=…`. The app's
answers hold no export data, and the minute timer runs it with the same job and lock as every
night. If it says `the export failed`, read why and run it again; two never run together. This is
why no temporary schedule (which needs **20 minutes ahead**) is needed for the first backup.

Then on the home server set `"enabled": true` for `vtodo` in `/etc/vsuite-backup/apps.json`, check
its bucket is `vtodo-files`, start `vsuite-backup.service`, and confirm it says `vtodo: ok` with
that run and ends `backup ok`. See `vSuite-blood/common/backup/README.md`, "Switching an app on",
and run the monthly self-check.

**Until here everything can be dropped and nothing is lost.** After the names move, going back
takes the whole way-back section. Aaron says go.

## 6. The names

Point `vtodo.crowdersoup.com` and `mcp.vtodo.crowdersoup.com` at the new Worker, remove any
`/etc/hosts` line, wait for DNS, and check a page, API, MCP and the old attachment link. Keep the
old server stopped and its database untouched for two weeks.

## Going back (after the names move, up to two weeks)

1. Close the new app: `.venv/bin/python worker/move/close.py $TO`.
2. Dry run then apply the whole-state back, in one Postgres transaction:
   `.venv/bin/python worker/move/back.py $TO` then `... --apply`. It verifies every row and sequence
   afterwards; a failed back leaves the old database unchanged.
3. Start the old app and check attachments, tasks and tokens. Point the names back. Keep
   `vtodo` in the backup disabled while the old app serves.
If an app was opened, the next try needs a Worker with an empty object; nothing else can force a load.
