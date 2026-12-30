# T5: slow loops at 20,000 tasks

Measured locally on made-up data, one object at a time. Object calls are timed through
the guarded `/_test/domain` call (same object wrapper as HTTP/MCP); the fixture has
20,000 tasks in one workspace.

## Before (original tree, HTTP request wall time)

| Action | Time |
|---|---:|
| bulk move 500 tasks across workspaces | 897.5 ms |
| reorder 500 tasks | 1322.1 ms |
| import 2 MB calendar (4,818 VTODOs) | 35638.4 ms (30 s CPU limit, HTTP 500) |

## After (`node dev/check_t5.mjs`)

| Action | Object call |
|---|---:|
| bulk move 500 tasks across workspaces | 32.2 ms |
| reorder 500 tasks | 24.4 ms |
| import 2,059,243-byte calendar (100 VTODOs with 20.5 KB notes) | 43.7 ms |

The same 4,818-VTODO 2 MB calendar now imports in one object call in ~213 ms (from a 30 s
timeout), and a 980-VTODO 2 MB calendar in ~82 ms. The check enforces the under-100 ms
goal on the 20,000-task fixture above.

Changes: reorder uses one SQL update over `json_each` with a single visibility check;
bulk move orders/validates tasks up front, uses set-based task updates, activity inserts
and workspace count updates instead of per-task queries, and bulk live-event writes;
import plans from a sorted UID list (no repeated full-table clones), bulk-inserts all-new
tasks and activity rows from JSON, and batches live events (replay ring keeps the latest
500 as before).

## Web pages (`node dev/check_t5_web.mjs`)

One workspace with 20,000 tasks: 1,000 open, 1,000 done and still on the board, the rest archived.
Time inside the object, fastest of four, on a busy machine:

| Page or action | Object call |
|---|---:|
| Board / List / My work / Calendar | 46 / 47 / 13 / 11 ms |
| project, workspace and settings pages | up to 30 ms |
| calendar export, 20,000 tasks (4.2 MB) | 73 ms (was 289) |
| change / move / delete one task on the board | 46 / 33 / 33 ms (was 155 / 126 / 146) |
| list bulk with 200 tasks: due, status, complete, move | 33 to 37 ms (was a 503 above about 95 tasks) |

With all 20,000 tasks unfinished on one board every action works, but the answer is the whole
board (18 MB of HTML): the page takes 270 ms in the object, a change of one task 260 to 290 ms.
Django sends the same page. An answer over 1 MB is kept in parts in `request_receipts`,
because one value in the object's SQLite can't be over 2 MB.
