// My work on D1: ticking a task off while somebody else changes the same task.
import assert from "node:assert/strict";
import fs from "node:fs";
import { startD1, statementsOf } from "../d1.mjs";
import { askWorkComplete, askWorkRefresh } from "../ask.mjs";

const ORIGIN = "https://todo.crowder.cloud", NOW = 1793519100;
const fixture = fs.readFileSync(new URL("../browser/fixture.sql", import.meta.url), "utf8");
const { mf, db } = await startD1({ env: { VTODO_PUBLIC_URL: ORIGIN }, rows: statementsOf(fixture) });
const one = (sql) => db.prepare(sql).first();
const ask = (body, headers = {}) => mf.dispatchFetch(`${ORIGIN}/my-work/`, {
	method: "POST", body, headers: { cookie: "__Host-sessionid=browser-owner", origin: ORIGIN, "x-vtodo-now": String(NOW), ...headers },
});
try {
	const { id, title, space } = await one(`SELECT t.id, t.title, t.workspace_id AS space FROM tasks_task t JOIN workspaces_membership m ON m.workspace_id = t.workspace_id AND m.user_id = 1 AND m.role = 'owner'
		WHERE t.completed_at IS NULL AND t.is_archived = 0 ORDER BY t.id LIMIT 1`);
	await db.prepare("UPDATE tasks_task SET recurrence_days = 7, recurrence_from = 'completion' WHERE id = ?").bind(id).run();
	const copies = async () => (await one(`SELECT COUNT(*) AS n FROM tasks_task WHERE title = '${title.replaceAll("'", "''")}' AND workspace_id = ${space}`)).n;
	const history = async () => (await one("SELECT COUNT(*) AS n FROM tasks_taskactivity")).n;
	const [copiesBefore, historyBefore] = [await copies(), await history()];
	const meanwhile = `UPDATE tasks_task SET revision = revision + 1 WHERE id = ${id}`;

	// Changed under it every time: nothing at all may be written.
	const busy = await ask(askWorkComplete({ taskId: id }), { "x-meanwhile": meanwhile, "x-meanwhile-times": "9" });
	assert.equal(busy.status, 503);
	assert.equal(busy.headers.get("retry-after"), "30");
	assert.equal((await one(`SELECT completed_at FROM tasks_task WHERE id = ${id}`)).completed_at, null);
	assert.deepEqual([await copies(), await history()], [copiesBefore, historyBefore]);
	console.log("PASS a batch decided from something old writes nothing");

	// Changed once: it reads again, and does it once.
	const done = await ask(askWorkComplete({ taskId: id }), { "x-meanwhile": meanwhile });
	assert.equal(done.status, 200);
	assert.notEqual((await one(`SELECT completed_at FROM tasks_task WHERE id = ${id}`)).completed_at, null);
	assert.deepEqual([await copies(), await history()], [copiesBefore + 1, historyBefore + 2]);
	console.log("PASS after somebody else's change it starts over and writes once");

	// Many at the same time.
	const { results } = await db.prepare(`SELECT id FROM tasks_task WHERE workspace_id = ${space} AND completed_at IS NULL AND is_archived = 0 AND recurrence_days IS NULL LIMIT 12`).all();
	const twice = [...results, ...results].map((t) => ask(askWorkComplete({ taskId: t.id })));
	const answers = (await Promise.all(twice)).map((r) => r.status);
	assert.ok(answers.every((s) => s === 200), String(answers));
	for (const t of results) {
		const moved = await one(`SELECT COUNT(*) AS n FROM tasks_taskactivity WHERE task_pk = ${t.id} AND action = 'moved' AND new_value = 'done' AND created_at LIKE '2026-11-01%'`);
		assert.equal(moved.n, 1, `task ${t.id} moved ${moved.n} times`);
	}
	assert.equal((await one("SELECT COUNT(*) AS n FROM vtodo_sure")).n, 0);
	console.log("PASS the same tasks ticked off twice at once: every one is done, and once");
	assert.equal((await ask(askWorkRefresh())).status, 200);
} finally { await mf.dispose(); }
