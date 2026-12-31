# Moving and restoring

Both tools use `vSuite-blood/common/backup`, which has to be next to this repository; its README has the runbook.

- `restore.py` puts a backup into a new, empty D1 database and bucket, and compares every row and the last id of each table.
  Deploy the Worker with them after that, not before.
- `to_d1.py` is for the move from the Durable Object, once. It closes the old app, copies its tables into a new database and
  compares every row. The object keeps everything, and `--reopen` opens the old app again. Both need `LOADER_TOKEN`.
- `vtodo.py` is what the shared tools have to know about vTodo.

The app exports every table to its bucket each night (`app/jobs/nightly_export.blood`). To have that right away:
`UPDATE jobs SET due = 0 WHERE name = 'export'` in its database. It starts within a minute.
