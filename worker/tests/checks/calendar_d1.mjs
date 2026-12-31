// Calendar on D1: somebody else changes the task between reading and writing a reschedule.
import assert from "node:assert/strict";
import fs from "node:fs";
import { startD1, statementsOf } from "../d1.mjs";
import { askReschedule } from "../ask.mjs";

const ORIGIN = "https://todo.crowder.cloud", NOW = 1793519100;
const NOW_ISO = "2026-11-01T07:45:00Z";
const fixture = fs.readFileSync(new URL("../browser/fixture.sql", import.meta.url), "utf8");
const { mf, db } = await startD1({ env: { VTODO_PUBLIC_URL: ORIGIN }, rows: statementsOf(fixture) });
const one = (sql, ...params) => db.prepare(sql).bind(...params).first();
const ask = (body, headers = {}) => mf.dispatchFetch(`${ORIGIN}/calendar/`, {
	method: "POST", body, headers: { cookie: "__Host-sessionid=browser-owner", origin: ORIGIN, "x-vtodo-now": String(NOW), ...headers },
});
const view = { year: 2026, month: 12, scope: "", everyone: false };
const target = "2026-12-15";
try {
	const { id, due_date, due_time } = await one(`SELECT t.id, t.due_date, t.due_time FROM tasks_task t JOIN workspaces_membership m ON m.workspace_id = t.workspace_id AND m.user_id = 1 AND m.role = 'owner'
		WHERE t.completed_at IS NULL AND t.is_archived = 0 AND t.due_date IS NOT NULL AND t.due_time IS NOT NULL ORDER BY t.id LIMIT 1`);
	const original = { due_date, due_time };
	const history = async () => (await one("SELECT COUNT(*) AS n FROM tasks_taskactivity")).n;
	const row = () => one(`SELECT due_date, due_time, updated_at FROM tasks_task WHERE id = ${id}`);
	const reset = async () => {
		await db.prepare("UPDATE tasks_task SET due_date = ?, due_time = ?, updated_at = ?, revision = 0 WHERE id = ?")
			.bind(original.due_date, original.due_time, "2024-01-01T00:00:00Z", id).run();
	};
	const before0 = { due_date: original.due_date, due_time: original.due_time, updated_at: "2024-01-01T00:00:00Z" };

	// Changed under it every time: nothing at all may be written.
	await reset();
	const [historyBefore] = [await history()];
	const bump = `UPDATE tasks_task SET revision = revision + 1 WHERE id = ${id}`;
	const busy = await ask(askReschedule({ taskId: id, dueDate: target, view }), { "x-meanwhile": bump, "x-meanwhile-times": "9" });
	assert.equal(busy.status, 503);
	assert.equal(busy.headers.get("retry-after"), "30");
	assert.deepEqual(await row(), before0);
	assert.equal(await history(), historyBefore);
	assert.equal((await one("SELECT COUNT(*) AS n FROM vtodo_sure")).n, 0);
	console.log("PASS a reschedule decided from something old writes nothing");

	// Changed once: it reads again, and does it once, keeping the time.
	await reset();
	const historyBefore2 = await history();
	const once = await ask(askReschedule({ taskId: id, dueDate: target, view }), { "x-meanwhile": bump });
	assert.equal(once.status, 200);
	assert.match(once.headers.get("content-type") ?? "", /application\/octet-stream/);
	assert.equal((await row()).due_date, target);
	assert.equal((await row()).due_time, original.due_time);
	assert.equal((await row()).updated_at, NOW_ISO);
	assert.equal(await history(), historyBefore2 + 1);
	const line = await one(`SELECT source, action, field, old_value, new_value, created_at, actor_id FROM tasks_taskactivity WHERE task_pk = ${id} ORDER BY id DESC LIMIT 1`);
	assert.deepEqual(line, { source: "web", action: "updated", field: "due_date", old_value: original.due_date, new_value: target, created_at: NOW_ISO, actor_id: 1 });
	console.log("PASS after somebody else's change it starts over and writes once");

	// Changed to another date while it was being read: the history is from the new date.
	await reset();
	const changed = "2026-12-01";
	const moved = await ask(askReschedule({ taskId: id, dueDate: target, view }), {
		"x-meanwhile": `UPDATE tasks_task SET revision = revision + 1, due_date = '${changed}' WHERE id = ${id}`,
	});
	assert.equal(moved.status, 200);
	assert.equal((await row()).due_date, target);
	const line2 = await one(`SELECT old_value, new_value FROM tasks_taskactivity WHERE task_pk = ${id} ORDER BY id DESC LIMIT 1`);
	assert.deepEqual(line2, { old_value: changed, new_value: target });
	console.log("PASS a reschedule after another change uses what it read the second time");

	// Gone while it was being read: it says so, and writes no history.
	await reset();
	const historyBefore3 = await history();
	const deleted = await ask(askReschedule({ taskId: id, dueDate: target, view }), {
		"x-meanwhile": `DELETE FROM tasks_task WHERE id = ${id}`,
	});
	assert.equal(deleted.status, 200);
	assert.match(deleted.headers.get("content-type") ?? "", /application\/octet-stream/);
	assert.match(Buffer.from(await deleted.arrayBuffer()).toString("latin1"), /That task or page isn't there any more\./);
	assert.ok(!(await one(`SELECT id FROM tasks_task WHERE id = ${id}`)));
	assert.equal(await history(), historyBefore3);
	console.log("PASS a task deleted under a reschedule is refused without history");
} finally { await mf.dispose(); }
