// Settings, workspaces and projects on D1: two people changing what a change was decided from.
import assert from "node:assert/strict";
import fs from "node:fs";
import { startD1, statementsOf } from "../d1.mjs";

const ORIGIN = "https://todo.crowder.cloud", NOW = 1793519100;
const fixture = fs.readFileSync(new URL("../browser/fixture.sql", import.meta.url), "utf8");
const { mf, db } = await startD1({ env: { VTODO_PUBLIC_URL: ORIGIN }, rows: statementsOf(fixture) });
const one = (sql) => db.prepare(sql).first();
const all = (sql) => db.prepare(sql).all().then((r) => r.results);
const post = (path, body = {}, who = "owner", headers = {}) => mf.dispatchFetch(ORIGIN + path, {
	method: "POST", body: new URLSearchParams(body).toString(), redirect: "manual",
	headers: { cookie: `__Host-sessionid=browser-${who}`, origin: ORIGIN, "x-vtodo-now": String(NOW), "content-type": "application/x-www-form-urlencoded", ...headers },
});
// A change to a workspace's members, projects or fields bumps its revision, as change_spaces does in the app.
for (const [table, event, col] of [
	["workspaces_membership", "INSERT", "NEW"], ["workspaces_membership", "UPDATE", "NEW"], ["workspaces_membership", "DELETE", "OLD"],
	["tasks_project", "INSERT", "NEW"], ["tasks_project", "UPDATE", "NEW"], ["tasks_project", "DELETE", "OLD"],
	["tasks_taskfield", "INSERT", "NEW"], ["tasks_taskfield", "UPDATE", "NEW"], ["tasks_taskfield", "DELETE", "OLD"],
]) await db.prepare(`CREATE TRIGGER bump_${table}_${event.toLowerCase()} AFTER ${event} ON ${table} BEGIN UPDATE workspaces_workspace SET revision = revision + 1 WHERE id = ${col}.workspace_id; END`).run();
try {
	// Two owners: one demotes the other while the other is demoted. The workspace keeps one owner.
	let promoted = await post("/workspaces/members/9/role/", { role: "owner" }, "member", { "x-workspace-id": "15" });
	assert.equal(promoted.status, 302);
	assert.equal((await one("SELECT role FROM workspaces_membership WHERE id = 9")).role, "owner");
	const demote = await post("/workspaces/members/9/role/", { role: "member" }, "owner", {
		"x-workspace-id": "15", "x-meanwhile": "UPDATE workspaces_membership SET role = 'member' WHERE id = 8",
	});
	assert.equal(demote.status, 302);
	assert.deepEqual(
		[await one("SELECT role FROM workspaces_membership WHERE id = 8"), await one("SELECT role FROM workspaces_membership WHERE id = 9")],
		[{ role: "member" }, { role: "owner" }],
	);
	console.log("PASS a change made while the last owner was being demoted keeps an owner");

	// An owner can't remove themselves when they are the last one.
	const self = await post("/workspaces/members/9/remove/", {}, "owner", { "x-workspace-id": "15" });
	assert.equal(self.status, 302);
	assert.equal((await one("SELECT COUNT(*) AS n FROM workspaces_membership WHERE id = 9")).n, 1);
	console.log("PASS the last owner stays");

	// Two people make the same project name. Only the first one's row stays.
	let raced = await post("/projects/new/", { workspace: "14", name: "Raced", color: "teal" }, "owner", {
		"x-meanwhile": "INSERT INTO tasks_project (id,name,color,is_archived,created_at,created_by_id,workspace_id) VALUES (950,'Raced','teal',0,'2026-01-01T00:00:00Z',1,14)",
	});
	assert.equal(raced.status, 302);
	assert.equal(raced.headers.get("location"), "/home/");
	assert.deepEqual(await all("SELECT id FROM tasks_project WHERE workspace_id = 14 AND name = 'Raced'"), [{ id: 950 }]);
	console.log("PASS two people making the same project name keep one");

	// A rename into a name another person just took is refused, and the old name stays.
	const renamed = await post("/projects/30/edit/", { name: "Taken" }, "owner", {
		"x-meanwhile": "UPDATE tasks_project SET name = 'Taken' WHERE id = 32",
	});
	assert.equal(renamed.status, 302);
	assert.equal(renamed.headers.get("location"), "/projects/30/");
	assert.equal((await one("SELECT name FROM tasks_project WHERE id = 30")).name, "Chores");
	assert.equal((await one("SELECT name FROM tasks_project WHERE id = 32")).name, "Taken");
	console.log("PASS a project renamed under another one keeps both names different");

	// A task that keeps changing under a field delete: nothing is lost, and it says busy.
	const task = await one("SELECT id FROM tasks_task WHERE workspace_id = 14 AND json_type(field_values, '$.f13') IS NOT NULL ORDER BY id LIMIT 1");
	assert.ok(task);
	const busyField = await post("/settings/fields/13/delete/", {}, "owner", {
		"x-meanwhile": `UPDATE tasks_task SET revision = revision + 1 WHERE id = ${task.id}`, "x-meanwhile-times": "9",
	});
	assert.equal(busyField.status, 503);
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskfield WHERE id = 13")).n, 1);
	assert.notEqual((await one(`SELECT json_type(field_values, '$.f13') AS t FROM tasks_task WHERE id = ${task.id}`)).t, null);
	console.log("PASS a field delete decided on a task that keeps changing writes nothing");

	// Changed once: it reads the task again, keeps the other person's title, and takes the field off it.
	const deletedField = await post("/settings/fields/13/delete/", {}, "owner", {
		"x-meanwhile": `UPDATE tasks_task SET title = 'Changed meanwhile', revision = revision + 1 WHERE id = ${task.id}`,
	});
	assert.equal(deletedField.status, 302);
	const after = await one(`SELECT title, json_type(field_values, '$.f13') AS fv, json_type(field_reasons, '$.f13') AS fr FROM tasks_task WHERE id = ${task.id}`);
	assert.deepEqual(after, { title: "Changed meanwhile", fv: null, fr: null });
	assert.equal((await one("SELECT COUNT(*) AS n FROM tasks_taskfield WHERE id = 13")).n, 0);
	assert.equal((await one("SELECT COUNT(*) AS n FROM vtodo_sure")).n, 0);
	console.log("PASS a field delete reads the task again and keeps the other change");

	// A field update that removes an option in use: the task keeps its other changes and loses the option.
	const optTask = await one("SELECT id FROM tasks_task WHERE workspace_id = 14 AND json_extract(field_values, '$.f10') = 'opt-normal' ORDER BY id LIMIT 1");
	assert.ok(optTask);
	const updatedField = await post("/settings/fields/10/", { name: "Priority", options: "Critical", ask_reason: "1" }, "owner", {
		"x-meanwhile": `UPDATE tasks_task SET title = 'Kept title', revision = revision + 1 WHERE id = ${optTask.id}`,
	});
	assert.equal(updatedField.status, 302);
	const optAfter = await one(`SELECT title, json_type(field_values, '$.f10') AS v FROM tasks_task WHERE id = ${optTask.id}`);
	assert.deepEqual(optAfter, { title: "Kept title", v: null });
	console.log("PASS a field option removed under a changing task clears that option");

	// A field's options are edited while another person renames it: the name they gave it stays.
	const fieldEdit = await post("/settings/fields/11/", { options: "S, M", ask_reason: "0" }, "owner", {
		"x-meanwhile": "UPDATE tasks_taskfield SET name = 'Renamed Size' WHERE id = 11",
	});
	assert.equal(fieldEdit.status, 302);
	const fieldAfter = await one("SELECT name, options FROM tasks_taskfield WHERE id = 11");
	assert.equal(fieldAfter.name, "Renamed Size");
	assert.deepEqual(JSON.parse(fieldAfter.options).map((o) => o.label), ["S", "M"]);
	console.log("PASS a field edited while another person renames it keeps the new name");

	// A task added while a workspace is folding keeps the workspace and the task.
	await db.prepare("INSERT INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (910,'Fold Race','shared','2026-01-01T00:00:00Z',NULL)").run();
	await db.prepare("INSERT INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (910,'owner','2026-01-01T00:00:00Z',1,910)").run();
	const folded = await post("/workspaces/fold/", { target: "10" }, "owner", {
		"x-workspace-id": "910",
		"x-meanwhile": "INSERT INTO tasks_task (id,title,notes,status,\"order\",due_date,tags,created_at,updated_at,completed_at,user_id,is_archived,recurrence_days,recurrence_from,previous_status,due_time,duration_minutes,workspace_id,assignee_id,claim_expires_at,claimed_by_id,ical_uid,project_id,field_reasons,field_values) VALUES (9500,'Added meanwhile','','todo',0,NULL,'[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',NULL,1,0,NULL,'completion','',NULL,NULL,910,NULL,NULL,NULL,'fold-race-9500',NULL,'{}','{}')",
	});
	assert.equal(folded.status, 302);
	assert.ok(folded.headers.get("location").startsWith("/projects/"));
	assert.equal((await one("SELECT COUNT(*) AS n FROM workspaces_workspace WHERE id = 910")).n, 1);
	assert.deepEqual(await one("SELECT workspace_id FROM tasks_task WHERE id = 9500"), { workspace_id: 910 });
	console.log("PASS a task added while folding keeps its workspace and the task");

	// A file attached while a workspace is folding isn't deleted with what else the workspace had.
	await db.prepare("INSERT INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (911,'File Race','shared','2026-01-01T00:00:00Z',NULL)").run();
	await db.prepare("INSERT INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (911,'owner','2026-01-01T00:00:00Z',1,911)").run();
	await db.prepare("INSERT INTO tasks_task (id,title,notes,status,\"order\",tags,created_at,updated_at,is_archived,recurrence_from,previous_status,workspace_id,ical_uid,field_reasons,field_values) VALUES (9600,'Has a file','','todo',0,'[]','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z',0,'completion','',911,'fold-race-9600','{}','{}')").run();
	await post("/workspaces/fold/", { target: "10" }, "owner", {
		"x-workspace-id": "911",
		"x-meanwhile": "INSERT INTO attachments_attachment (file_id,original_name,content_type,size,created_at,task_id,workspace_id,vupload_owner) VALUES ('meanwhile','a.txt','text/plain',1,'2026-01-01T00:00:00Z',9600,911,'workspace:911')",
	});
	assert.equal((await one("SELECT COUNT(*) AS n FROM workspaces_workspace WHERE id = 911")).n, 0);
	assert.deepEqual(await one("SELECT workspace_id FROM attachments_attachment WHERE file_id = 'meanwhile'"), { workspace_id: 10 });
	assert.equal((await one("SELECT COUNT(*) AS n FROM attachments_pendingdeletion WHERE target = 'workspace:911'")).n, 0);
	console.log("PASS a file attached while folding is kept");
} finally { await mf.dispose(); }
