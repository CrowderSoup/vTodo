# Moving vTodo's Django rows into the one SQLite Durable Object

This folder holds the T01 move tooling. Nothing here connects to production; tests use a
made-up SQLite database (`make_fixture.py`) with every table filled, odd values (Unicode, NULL,
empty strings, big IDs above 2^53, microsecond timestamps, JSON int/float/bool/null) and gaps in
IDs. Run the proof with `npm run prove` from `worker/`.

- `export.py` — read-only on Django. Uses the Django app's connections/models metadata, introspects
  the 43 source tables (all rows survive), normalizes timestamps (UTC ISO `...ffffffZ`), UUIDs
  (canonical hyphenated lowercase), booleans (0/1), JSON (stored text preserved), orders rows for
  parent-before-child self references (`users_user.parent_id`), and writes `manifest.json` plus
  `tables/<name>.jsonl`. Each manifest row is `[pk_text, sha256(row_canonical)]` where canonical
  cells are `n;`, `i<decimal>;`, `r<repr>;`, `s<bytes>:<text>;`, `b<bytes>:<hex>;` — byte-for-byte
  the same formula `t01_object.blood` verifies. The manifest includes `auth_account_links` and
  `request_receipts` as empty new tables.
- `load.py` — laptop CLI that calls the protected `/_load/begin`, `/_load/step`, `_load/finish`,
  `_load/verify` routes (header `x-loader-token`; routes are 404 when `LOADER_TOKEN` is unset).
  Each step carries `run`, `table`, `cursor` and raw JSON row text; repeating a step after a
  timeout/restart is idempotent (same cursor and row SHA-256 => `replayed` with no insert), while a
  changed step is refused. `--stop-after N` stops halfway; rerun the same command to resume.
  Steps hold at most 3,000 rows and 5 MB (default one page of 2,000 rows); verify and back read
  rows in the same bounded pages through `/_load/dump`. `open.py` runs the one final full check
  against the old database itself, so a separate `verify.py` before it is not needed.
- `reset.py` — gives up a started load (`--run` names it) so `load.py` can load a newer export
  under a new `--run`; emptied tables and load state stay closed. Refused once the app has ever
  been opened, also after `close.py`; there is no force option.
- `export_now.py` — convention `worker/move/export_now.py --url URL --token-file FILE --bucket
  vtodo-files` after opening: asks the app (loader token, POST only) for the nightly export now,
  waits until it is published and verifies it with `common/backup/check_export.py`. The app's
  answers carry only state/error (no export data); the minute timer runs it through the same
  export job and lock as every night.
- `make_fixture.py` — test-only synthetic Django database with every table filled and odd values.
- `t02_cases.py` — Python reference cases for T02 (time zones, Fernet, PBKDF2, Django signing, JSON).
- Run `dev/move_proof.py --timing` for the separate real-path timings (old app stopped; fresh
  export, load with bounded batches, full verify against the old live database, open) at 452 rows
  and 2k/20k tasks with matching comments, activity and sessions. It checks every object call stays
  at or below 50 ms and prints seconds per step.

## Loading rules in the object (T01)

`migrations/0001_t01_init.sql` is the reviewed 45-table schema (43 existing + `auth_account_links`
+ `request_receipts`), 84 explicit indexes, no triggers or D1. `tools/gen_schema.mjs` generates
`app/t01_schema_gen.blood` from it so `init` executes exactly the same statements. Inside a
Durable Object, PRAGMA table_info/integrity_check/foreign_key_check are not available in local
workerd (SQLITE_AUTH), so column/primary-key metadata is generated from the migration and
verification reads rows through SQLite `json_array(...)` (also avoiding Artery 0.3.0's JS Number
precision loss above 2^53; big IDs bind as TEXT into INTEGER affinity columns and compare/hash
exactly). `PRAGMA defer_foreign_keys=ON` inside each load step lets rows in one step reference
each other; self-referencing rows are ordered parent-first at export.

Request receipts (RULES Storage): new writes store `(id, answer)` in `request_receipts` in the
same transaction as their writes; same ID returns the stored answer, cleanup removes receipts older
than ten minutes. T00 has `t00_new_request_id()` (32 hex = 128 random bits) and the proof simulates a
response lost after commit and retries the same ID.

## T02 decisions

**Where time zone rules come from:** `Intl` in the Worker. A small host patch
(`patches/artery-intl.patch`, applied to artery-workers 0.3.0 alongside the pinned crypto patch)
adds `artery.Intl.run(op, args_json)` backed by `Intl.DateTimeFormat`. Accepted zone names come
from the IANA list generated from Python `zoneinfo.available_timezones()` (so lowercase variants
are rejected like Python's zoneinfo, while aliases such as `US/Eastern` stay valid). **Inside the
object:** no time zone calls at all. The SQLite Durable Object stores UTC instants as ISO text and
`due_time`/`due_date` as local wall-clock text; it only compares, orders and returns stored
values. The Worker does local-date, recurrence and iCal/Google time zone conversion with Intl
before/after the object call.

The proof sends **15,909 Python-generated cases** across the T02 endpoints and compares every
answer: 5,855 time-zone cases (8 zones, 2020–2040, both DST transitions each year plus random
wall/UTC times), 2,850 Fernet encrypt/decrypt/bad-token cases, 2,100 PBKDF2/Django password hash
cases, 2,500 Django signing/serializer cases and 2,604 JSON canonical/Django/validity cases. All
match Python (0 differences). Differences found while building and settled: Artery 0.3.0 sends
SQL/JS numbers as JS Number, so IDs above 2^53 round on the ordinary SQL path (T01 binds big
integers as TEXT and reads rows via `json_array`); DO SQLite rejects PRAGMA introspection
(`SQLITE_AUTH`), so column/PK metadata is generated; Python zoneinfo is case-sensitive for zone
names while Intl alone is not, so the IANA name list is checked before Intl; Django signing uses
`value:timestamp:signature` with base62 timestamp and SHA-256 salted HMAC; Django's JSON serializer
uses `ensure_ascii=True`, unlike the compact UTF-8 form used for HTTP/MCP JSON.

## Protected routes

`/_load/*` requires `x-loader-token` matching `LOADER_TOKEN`; if `LOADER_TOKEN` is empty every
loader route is 404 (disabled by default). `/_load/test/*` routes additionally require
`LOADER_TESTING=1` and exist for the T01 proof (mutation/corruption, next-id, receipt cleanup).

## Move day notes

- The new app answers 503 to normal requests until `open.py` verifies every table and sequence
  against the old database and opens it. `open.py` runs that one final check itself; a separate
  `verify.py` first would do the same work twice while the app is closed. Once opened (also after
  `close.py`), load/open keep refusing; there is no force option.
- 03:00 UTC is the nightly export time. Do not count on adding a temporary schedule less than about
  15 minutes ahead: Cloudflare did not fire one deployed 3 minutes ahead, while 15 to 20 minutes
  ahead worked. Plan the move to finish before 03:00 UTC instead of keeping the app closed for a
  temporary schedule.
- `worker/move/README.md` and `port/CUTOVER.md` are the vTodo runbook; vSuite-blood/WINDOW-1.md
  orders vTodo together with vUpload and vHub.
