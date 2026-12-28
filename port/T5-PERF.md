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
