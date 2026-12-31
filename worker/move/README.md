# Moving and restoring

The tools use `vSuite-blood/common/backup`, which has to be next to this repository; its README has the runbook.

- `restore.py` puts a backup into a new, empty D1 database and bucket, and compares every row and the last id of each table.
  Deploy the Worker with them after that, not before.
- `to_d1.py` is for the move from the Durable Object, once. It closes the old app, copies its tables into a new database and
  compares every row. The object keeps everything, and `--reopen` opens the old app again. It needs `LOADER_TOKEN`.
- `from_d1.py` is the way back, also after people have changed things in D1. The object of the first move is only right up to
  that move, so the old version gets a new one:
  1. Check out the version from before the move (`1de9564`) in a folder of its own, and deploy it as another Worker with vTodo's address:
     `VTODO_WORKER=vtodo-back`, `VTODO_DOMAINS` and `VTODO_ROUTES` as they are for vTodo, and all its settings and secrets.
     It answers 503 until it is loaded, so from here on nobody changes anything in D1.
  2. Run `from_d1.py`. It copies and compares every row, and then opens it.
- `vtodo.py` is what the shared tools have to know about vTodo.

## The day of the move

vTodo is closed from step 3 to step 4. Merging to `main` deploys, so that comes last.

1. Make the database and its tables: `cf d1 create vtodo --location wnam`, then `cf d1 migrations apply ID`. Put `VTODO_D1_ID` in the
   Forgejo secret `PRODUCTION_EXTRA`. Look where the database is, and set `VTODO_PLACEMENT` if that isn't near Los Angeles.
2. Check out this version, with all settings for `ci/deploy.sh` in the environment, so that it can go out at once.
3. `LOADER_TOKEN=... python3 move/to_d1.py --url https://todo.crowder.cloud --d1 ID`. When it finds a difference, `--reopen` and stop.
4. `ci/deploy.sh`. Sign in, and look at the List, a task with a file, and the calendar.
5. Change the tables of `vtodo` in `common/backup/apps.json`, ask for an export (below), and run the backup.
6. Merge.

The app exports every table to its bucket each night (`app/jobs/nightly_export.blood`). To have that right away:
`UPDATE jobs SET due = 0 WHERE name = 'export'` in its database. It starts within a minute.
