# vTodo on Blood (worker)

T00, T01 and T02 are built here with the pinned toolchain from `vSuite-blood/common`
(artery-workers 0.3.0, Blood 0.0.19, cf, Miniflare 5.20261217.1, wrangler 4.177.0).

```bash
npm ci                # applies patches/artery-crypto.patch and patches/artery-intl.patch
npm run prove         # builds, T01 load/verify proof, T02 Python comparison (one Miniflare at a time)
npm test              # native Blood unit tests (t02 primitives)
```

- `app/t01_*` — the single SQLite Durable Object (`vtodo.Data`), full 45-table schema,
  repeatable protected load/verify, request receipts, BIG-id-safe binding, loader proof hooks.
- `app/t02_*` — timezone helpers via Worker Intl, AES-128-CBC/Fernet, PBKDF2 + Django hashes,
  Django TimestampSigner/JSONSerializer, strict JSON helpers. See `move/README.md` for the settled
  Intl-vs-table decision and the differences found.
- `move/` — Django export (`export.py`), laptop load/verify CLI (`load.py`), synthetic fixture,
  Python T02 reference generator.
- `dev/prove.mjs` — the proof command's implementation; starts at most one Miniflare at a time and
  always disposes it. `dev/local.mjs` is the harness.

Not done yet (later slices): T03 HTTP/host routing/CSP, T04/T05 accounts/Antigen, T06 onward; T08
and T09 are the next domain slices (workspace/board/project/status and custom fields).
