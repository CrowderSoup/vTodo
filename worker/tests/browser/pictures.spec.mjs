// Pictures of every page, panel, menu and form error, compared with the ones in pictures/.
import { PANEL, SIZES, editTask, expect, go, newTask, openTask, saveWithoutReason, settle, test } from "./app.mjs";

const NOVEMBER = "/calendar/?year=2026&month=11";
const lazy = async (page, group) => {
	const all = page.locator(`[data-lazy-group='${group}']`);
	await all.locator("summary").click();
	await all.locator(".task-row").first().waitFor();
	await settle(page);
	await all.scrollIntoViewIfNeeded();
};
const filter = async (page) => { await go(page, "/board/"); await page.locator("#board-filter [popovertarget=filter-menu]").click(); await page.waitForSelector("#filter-menu:popover-open"); };
const display = async (page) => { await go(page, "/list/"); await page.locator('button[aria-label="Display"]').click(); await page.waitForSelector("#display-menu:popover-open"); };

const AUTHORIZE = `/o/authorize/?${new URLSearchParams({ response_type: "code", client_id: "member-app-client", redirect_uri: "https://member.example.test/cb", code_challenge: "a".repeat(43), code_challenge_method: "S256", scope: "tasks", state: "x" })}`;
/** The page a phone sends someone to, with the code it was given. */
const deviceCode = async (page) => {
	const phone = await page.request.post("/o/device-authorization/", { form: { client_id: "vchat", scope: "tasks" } });
	await go(page, `/o/device/?user_code=${(await phone.json()).user_code}`);
};

/** By name: what to do to get there. In dark, too, where it says so. */
const PICTURES = {
	landing: { who: "", dark: true, to: (p) => go(p, "/") },
	board: { dark: true, to: (p) => go(p, "/board/") },
	"board-task": { dark: true, to: async (p) => { await go(p, "/board/"); await openTask(p, 111); } },
	"board-task-edit": { to: async (p) => { await go(p, "/board/"); await editTask(p, 111); } },
	"tag-suggestions": { focused: true, to: async (p) => { await go(p, "/board/"); await editTask(p, 111); await p.locator("#task-panel-tags-field").click(); } },
	"assignee-list": { focused: true, to: async (p) => { await go(p, "/board/"); await editTask(p, 111); await p.locator("#task-panel-assignee-field").click(); } },
	"board-new": { to: async (p) => { await go(p, "/board/"); await newTask(p); } },
	"board-new-error": { to: async (p) => { await go(p, "/board/"); await newTask(p); await saveWithoutReason(p); } },
	"board-edit-error": { to: async (p) => { await go(p, "/board/"); await editTask(p, 111); await saveWithoutReason(p); } },
	"filter-menu": { dark: true, to: filter },
	"filter-field": { to: async (p) => { await filter(p); await p.locator("[id^=filter-by-]").first().click(); } },
	list: { dark: true, to: (p) => go(p, "/list/") },
	"display-menu": { to: display },
	"list-selecting": { to: async (p) => { await display(p); await p.locator("[data-select-start]").click(); await p.locator(".task-row[data-task-id]").first().click({ position: { x: 8, y: 8 } }); await expect(p.locator(".task-row-select:checked")).not.toHaveCount(0); } },
	"my-work": { dark: true, to: (p) => go(p, "/my-work/") },
	"my-work-later": { to: async (p) => { await go(p, "/my-work/"); await lazy(p, "later"); } },
	"my-work-task": { to: async (p) => { await go(p, "/my-work/"); await openTask(p, 400); } },
	"account-menu": { dark: true, to: async (p) => { await go(p, "/my-work/"); if (await p.locator("[data-sidebar-toggle]").isVisible()) await p.locator("[data-sidebar-toggle]").click(); await p.getByRole("button", { name: "Account menu" }).click(); } },
	calendar: { dark: true, to: (p) => go(p, NOVEMBER) },
	"calendar-everyone": { to: (p) => go(p, `${NOVEMBER}&everyone=1`) },
	"calendar-undated": { to: async (p) => { await go(p, NOVEMBER); await lazy(p, "undated"); } },
	"calendar-empty": { to: (p) => go(p, "/calendar/?year=2019&month=4") },
	project: { to: (p) => go(p, "/projects/30/") },
	settings: { dark: true, to: (p) => go(p, "/settings/") },
	"settings-board": { to: (p) => go(p, "/settings/board/") },
	"settings-api": { to: (p) => go(p, "/settings/api/") },
	"settings-calendar": { to: (p) => go(p, "/settings/calendar/") },
	admin: { to: (p) => go(p, "/admin-panel/") },
	"sign-in": { who: "", dark: true, to: (p) => go(p, "/login/") },
	"sign-in-failed": { who: "", to: (p) => go(p, "/login/callback?code=x&state=x") },
	authorize: { dark: true, to: (p) => go(p, AUTHORIZE) },
	"authorize-error": { to: (p) => go(p, "/o/authorize/?response_type=code&client_id=nope") },
	device: { to: (p) => go(p, "/o/device/?user_code=ABCD-EFGH") },
	"device-confirm": { to: deviceCode },
	"device-done": { to: async (p) => { await deviceCode(p); await p.getByRole("button", { name: "Approve" }).click(); await settle(p); } },
	"not-found": { to: (p) => go(p, "/nothing-here/") },
};

for (const [name, { who = "owner", dark, focused, to }] of Object.entries(PICTURES)) for (const size of Object.keys(SIZES)) for (const theme of dark ? ["light", "dark"] : ["light"]) {
	const full = [name, size, ...(theme === "dark" ? ["dark"] : [])].join("-");
	test(full, async ({ as }) => {
		if (/error/.test(name)) as.expectProblem(/422/);
		if (name === "sign-in-failed" || name === "authorize-error") as.expectProblem(/400/);
		if (name === "not-found") as.expectProblem(/404/);
		const page = await as(who, { size, theme });
		await to(page);
		if (!focused) await page.evaluate(() => document.activeElement?.blur());
		await page.mouse.move(0, 0);
		await expect(page).toHaveScreenshot(`${full}.png`, { mask: name === "device-confirm" ? [page.locator(".auth-code")] : [] });
	});
}
