// What the browser tests start from: the built Worker with made-up people and tasks (fixture.sql), at a fixed time.
// Every test begins with the same data. A script error or anything the page's own security policy blocks fails it.
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import { test as base, expect } from "@playwright/test";
import { start } from "../local.mjs";

export { expect };
/** Sunday 1 November 2026, 1:45 at night in Denver: the day the clocks go back. */
export const NOW = 1793519100;
export const SIZES = { phone: { width: 390, height: 844 }, laptop: { width: 1366, height: 768 } };
export const PANEL = "#task-panel-content";

/** A stand-in for vUpload, which takes a file and says that it has it, and for where the sign-in server's addresses are. */
async function others() {
	const known = new Map();
	const server = http.createServer(async (req, res) => {
		const chunks = [];
		for await (const c of req) chunks.push(c);
		const say = (status, body) => { res.writeHead(status, { "content-type": "application/json", "access-control-allow-origin": "*", "access-control-allow-methods": "*", "access-control-allow-headers": "*" }); res.end(body ? JSON.stringify(body) : ""); };
		const [, , , id, action] = req.url.split("/");
		if (req.method === "OPTIONS") return say(204);
		if (req.url.startsWith("/bucket/") && req.method === "PUT") return say(200);
		if (req.url === "/.well-known/openid-configuration") return say(200, { issuer: url, ...Object.fromEntries([["authorization_endpoint", "authorize"], ["token_endpoint", "token"], ["userinfo_endpoint", "userinfo"], ["jwks_uri", "jwks"]].map(([name, at]) => [name, `${url}/${at}`])), code_challenge_methods_supported: ["S256"] });
		if (req.url === "/v1/uploads") {
			const { owner, filename, content_type, size } = JSON.parse(Buffer.concat(chunks));
			const file = { id: crypto.randomUUID(), owner, filename, content_type, size, status: "pending" };
			known.set(file.id, file);
			return say(201, { file, upload_url: `${url}/bucket/${file.id}`, upload_method: "PUT", upload_headers: { "Content-Type": content_type }, expires_at: "2030-01-01T00:00:00Z" });
		}
		const file = known.get(id);
		if (!file) return say(404, { error: { code: "not_found", message: "no such file" } });
		if (action === "complete") file.status = "ready";
		if (req.method === "DELETE") known.delete(id);
		say(200, action === "url" ? { url: `${url}/bucket/${id}`, expires_at: "2030-01-01T00:00:00Z" } : req.method === "DELETE" ? { deleted: true } : file);
	});
	await new Promise((r) => server.listen(0, "127.0.0.1", r));
	const url = `http://127.0.0.1:${server.address().port}`;
	return { url, stop: () => new Promise((r) => { server.closeAllConnections(); server.close(r); }) };
}

export const test = base.extend({
	server: [async ({}, use, info) => {
		const other = await others(), port = 8930 + info.parallelIndex, url = `http://127.0.0.1:${port}`;
		const { mf, call } = await start({
			port,
			env: {
				TEST_TIMER_OFF: "1", SECRET_KEY: "browser-tests-only", VTODO_PUBLIC_URL: url, VTODO_MCP_PUBLIC_URL: `${url}/mcp`,
				VTODO_OLD_ORIGIN: "http://old.localhost", VTODO_OLD_MCP_ORIGIN: "http://mcp.old.localhost", VJOURNAL_URL: "https://journal.crowder.cloud/", TIME_ZONE: "UTC", ADMIN_EMAILS: "owner@example.test",
				ANTIGEN_ISSUER: other.url, ANTIGEN_CLIENT_ID: "browser", ANTIGEN_CLIENT_SECRET: "browser",
				VUPLOAD_URL: "https://vupload.internal", VUPLOAD_APP_KEY: "browser", VUPLOAD_FAKE_URL: other.url, VUPLOAD_UPLOAD_ORIGIN: other.url,
			},
		});
		const must = async (path, body) => { const r = await call("POST", path, body); if (r.status !== 200) throw new Error(`${path}: ${r.status} ${r.text.slice(0, 300)}`); };
		const statements = fs.readFileSync(new URL("fixture.sql", import.meta.url), "utf8").split("\n").filter((line) => line && !line.startsWith("--"));
		await must("_load/test/migration", { migrations: JSON.stringify([{ version: 100101, name: "browser_fixture", statements }]) });
		await must("__test/web/snapshot", {});
		await use({ url, reset: () => must("__test/web/restore", {}) });
		await mf.dispose();
		await other.stop();
	}, { scope: "worker", timeout: 90_000 }],

	/** Opens the app as one of the people in the fixture; "" is someone who isn't signed in. */
	as: async ({ server, browser }, use) => {
		await server.reset();
		const contexts = [], problems = [];
		const allowed = { list: [] };
		const as = async (who, { size = "laptop", theme = "light" } = {}) => {
			const context = await browser.newContext({ viewport: SIZES[size], hasTouch: size === "phone", colorScheme: theme, baseURL: server.url, extraHTTPHeaders: { "x-vtodo-now": String(NOW) } });
			contexts.push(context);
			if (who) await context.addCookies([{ name: "sessionid", value: `browser-${who}`, url: server.url }]);
			const page = await context.newPage();
			await page.clock.setFixedTime(NOW * 1000);
			page.on("dialog", (d) => d.accept());
			page.on("pageerror", (e) => problems.push(String(e)));
			page.on("console", (m) => { if (m.type() === "error") problems.push(`${m.text()} ${m.location().url}`); });
			await page.addInitScript(() => document.addEventListener("securitypolicyviolation", (e) => console.error(`blocked by the page's policy: ${e.violatedDirective} ${e.blockedURI}`)));
			return page;
		};
		/** For a test that makes something fail on purpose. */
		as.expectProblem = (pattern) => allowed.list.push(pattern);
		await use(as);
		for (const context of contexts) await context.close();
		expect(problems.filter((p) => !allowed.list.some((a) => a.test(p))), "nothing goes wrong in the page").toEqual([]);
	},
});

/** Waits until nothing is being asked, htmx has put the answers in the page, and its islands have started. */
export async function settle(page) {
	await page.waitForLoadState("networkidle");
	await page.waitForFunction(() => !document.querySelector(".htmx-request, .htmx-swapping, .htmx-settling, [data-bw-island]:not([data-bw-hydrated])"));
	await page.waitForTimeout(100);
}
export async function go(page, path) {
	await page.goto(path);
	await page.evaluate(() => document.fonts.ready);
	await settle(page);
}
/** A task on the page: a card on the Board and the Calendar, a row in lists. */
export const task = (page, id) => page.locator(`.task-card[data-task-id="${id}"]:visible, .task-row[data-task-id="${id}"]:visible`).first();
export async function openTask(page, id) {
	await page.locator(`[data-task-id="${id}"] [data-opens-panel].task-title-btn:visible, [data-task-id="${id}"] [data-panel-task]:visible`).first().click();
	await panelOpen(page);
}
export async function panelOpen(page) {
	await page.waitForSelector(`${PANEL} .task-panel-header`);
	await settle(page);
}
export async function editTask(page, id) {
	await openTask(page, id);
	await page.locator(`${PANEL} [hx-get$="/panel/edit/"]`).first().click();
	await page.waitForSelector(`${PANEL} #task-panel-form`);
	await settle(page);
}
export async function newTask(page) {
	await page.locator(".page-head .new-task-btn:visible, [data-new-task]:visible").first().click();
	await page.waitForSelector(`${PANEL} #task-panel-create-form`);
	await settle(page);
}
export async function save(page) {
	await page.locator(`${PANEL} button[type="submit"]:is([form="task-panel-create-form"], [form="task-panel-form"])`).first().click();
	await settle(page);
}
/** Types in one of the Markdown editors, which stand in for a text box. */
export async function write(page, box, text) {
	const area = page.locator(`${PANEL} ${box}`);
	const editor = area.locator("xpath=preceding-sibling::div[contains(@class,'editor-live')][1]//div[@contenteditable='true']");
	if (!(await editor.count())) return area.fill(text);
	await editor.first().click();
	await page.keyboard.press("Control+A");
	await page.keyboard.press("Backspace");
	await page.keyboard.insertText(text);
}
export async function confirm(page) {
	await page.locator("#confirm-modal-confirm").click();
	await settle(page);
}
/** Saves the open form with a person picked and no reason given, which the server refuses. */
export async function saveWithoutReason(page) {
	await page.locator(`${PANEL} [name="title"]`).fill("Needs a reason");
	await page.locator(`${PANEL} select[name="field_f12"]`).selectOption({ index: 1 });
	await page.evaluate(() => { document.querySelector("#task-panel-create-form, #task-panel-form").noValidate = true; });
	await save(page);
	await page.waitForSelector(`${PANEL} .field-help--danger`);
}
export const CORNER = { sourcePosition: { x: 20, y: 20 }, targetPosition: { x: 20, y: 20 } };
