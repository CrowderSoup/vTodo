// The Calendar's POST answers extreme Ask numbers without a 500.
import crypto from "node:crypto";
import { start } from "../local.mjs";
import { askComplete, askMonth, askReschedule, askUndated } from "../ask.mjs";

let checks = 0, failed = 0;
const ok = (cond, msg, more = "") => {
	checks++;
	if (!cond) { failed++; console.error("FAIL", msg, typeof more === "string" ? more : JSON.stringify(more)); }
};
const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");
const NOW = 1800000000;
const MAX = 9223372036854775807n, MIN = -9223372036854775808n;

const ctx = await start({ autoOpen: true, env: { TEST_MODE: "1", SECRET_KEY: "calendar-check-secret-key" } });
try {
	const seed = await ctx.mf.dispatchFetch("http://localhost/_load/test/migration", {
		method: "POST",
		headers: { "x-loader-token": "test-loader-secret", "content-type": "application/json", "x-vtodo-now": String(NOW) },
		body: JSON.stringify({ migrations: JSON.stringify([{ version: 99300, name: "calendar_check", statements: [
			"INSERT OR REPLACE INTO users_user (id,password,last_login,is_superuser,username,display_name,avatar_url,is_active,is_staff,date_joined,timezone,kind,parent_id) VALUES (1,'!',NULL,0,'alice','Alice','',1,0,'2026-01-01T00:00:00Z','UTC','human',NULL)",
			"INSERT OR REPLACE INTO workspaces_workspace (id,name,kind,created_at,owner_id) VALUES (14,'Personal','personal','2026-01-01T00:00:00Z',1)",
			"INSERT OR REPLACE INTO workspaces_membership (id,role,joined_at,user_id,workspace_id) VALUES (1,'owner','2026-01-01T00:00:00Z',1,14)",
			"INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (1,'To Do','todo',0,'',0,14,1)",
			"INSERT OR REPLACE INTO tasks_taskstatus (id,name,slug,\"order\",color,is_done,workspace_id,user_id) VALUES (2,'Done','done',1,'',1,14,1)",
			`INSERT OR REPLACE INTO django_session (session_key,session_data,expire_date) VALUES ('${sha("sess1")}','{"user_id":1,"active_workspace_id":14}','2030-01-01T00:00:00Z')`,
		] }]) }),
	});
	ok(seed.status === 200, "seed calendar data", seed.status);

	const post = async (ask, label) => {
		const r = await ctx.mf.dispatchFetch("http://localhost/calendar/", {
			method: "POST",
			headers: {
				cookie: "__Host-sessionid=sess1", origin: "https://todo.crowder.cloud",
				"x-vtodo-now": String(NOW), "content-type": "application/octet-stream",
			},
			body: ask,
		});
		ok(r.status === 200 && (r.headers.get("content-type") ?? "").includes("application/octet-stream"), `${label}: not a 500 and octet-stream (${r.status})`);
		const bytes = Buffer.from(await r.arrayBuffer());
		ok(bytes.length >= 16, `${label}: encoded Answer`, bytes.length);
	};
	const normal = { year: 2026, month: 11, scope: "", everyone: false };
	for (const [label, year, month] of [
		["month max", MAX, MAX], ["month min", MIN, MIN], ["month mixed", MAX, MIN],
	]) await post(askMonth({ year, month, scope: "", everyone: false }), label);
	for (const page of [MAX, MIN, 0n, -25n]) await post(askUndated({ scope: "", everyone: false, page }), `undated page ${page}`);
	for (const taskId of [MAX, MIN]) await post(askReschedule({ taskId, dueDate: "2026-11-18", view: normal }), `reschedule task ${taskId}`);
	for (const taskId of [MAX, MIN]) await post(askComplete({ taskId, view: normal }), `complete task ${taskId}`);
} finally {
	await ctx.mf.dispose();
}
console.log(`${checks} calendar HTTP checks, ${failed} failed`);
if (failed) process.exitCode = 1;
