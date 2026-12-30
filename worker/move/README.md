# Export and restore

The app writes an export of every table to its R2 bucket each night. Both tools use
`vSuite-blood/common/backup`, which has to be next to this repository; its README has the runbook.

- `export_now.py` — has the nightly export made right away, waits for it and checks it
- `restore.py` — puts a backup into a new, empty Worker and bucket, compares every row and sequence,
  then opens the app. It refuses a target that has been loaded or opened before

They talk to `/_load/*`, which needs the header `x-loader-token` to match `LOADER_TOKEN` and is 404
when that isn't set. `/_load/test/*` also needs `LOADER_TESTING=1`. A new object answers 503 to
everything else until it is opened. `tests/checks/restore.py` tests the whole way.
