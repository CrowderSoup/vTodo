# vTodo on Blood (worker)

T00, T01 and T02 are built here (plus the T08/T09 domain core), with the toolchain pinned by
`vSuite-blood/common`: artery-workers **0.3.0**, Blood **0.0.19**, cf `^1.3.0`, Miniflare
`5.20261217.1`, wrangler `4.177.0`.

```bash
npm ci                # applies patches/artery-crypto.patch and patches/artery-intl.patch
npm run prove         # the proof: builds, T01 load/verify, T02 Python comparison, T08/T09 domain
npm test              # 6 native Blood unit tests (primitives and vectors)
npm run build         # regenerate schema Blood file and build worker
```

Latest result: `npm run prove` => **445 structural checks, 15,909 Python-generated T02 cases
compared, 0 differences**; `npm test` => **6 passed**. Proof starts at most one Miniflare at a
time and disposes it in `finally`.

- `app/t01_*` — the one SQLite Durable Object (`vtodo.Data`), 45-table schema, 84 explicit
  indexes, no triggers/D1; protected repeatable load/verify, receipts (expire after 10 minutes), big-ID-safe SQL path.
- `app/t02_*` — Worker-Intl time zones, pure-Blood AES-128-CBC/Fernet, PBKDF2/Django hashes,
  Django TimestampSigner/JSONSerializer, strict JSON. `move/README.md` states the Intl-vs-table
  decision and differences found.
- `app/t08_domain.blood`, `app/t09_fields.blood` — domain core: personal/shared workspaces,
  memberships/last-owner guards, projects/statuses/boards, workspace/user handoff, vUpload
  pending-deletion outbox, custom field CRUD/options-preserving merges/presets, typed field values,
  ask-reason comments/history, clearing on delete/option removal. Test hooks live under
  `/_test/domain` (loader token + `LOADER_TESTING=1` only).
- `move/` — Django export (`export.py`), laptop load/verify CLI (`load.py`), synthetic fixture,
  Python T02 reference generator.
- `dev/prove.mjs` — proof implementation; `dev/local.mjs` — Miniflare harness.

Not done yet: T03–T07 (HTTP shell/host routing/CSP, accounts/Antigen, OAuth), T10 onward (tasks
core/API/MCP/web), full T08/T09 leftovers (fold/carry edge cases, task movement, UI/API hooks).
