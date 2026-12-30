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
const filter = async (page) => { await go(page, "/board/"); await page.locator("[data-filter-trigger]").click(); await page.waitForSelector("[data-filter-menu].open"); };
const display = async (page) => { await go(page, "/list/"); await page.locator('button[aria-label="Display"]').click(); await page.waitForSelector(".display-popover.open"); };

/** By name: what to do to get there. In dark, too, where it says so. */
const PICTURES = {
	landing: { who: "", dark: true, to: (p) => go(p, "/") },
	board: { dark: true, to: (p) => go(p, "/board/") },
	"board-task": { dark: true, to: async (p) => { await go(p, "/board/"); await openTask(p, 111); } },
	"board-task-edit": { to: async (p) => { await go(p, "/board/"); await editTask(p, 111); } },
	"board-new": { to: async (p) => { await go(p, "/board/"); await newTask(p); } },
	"board-new-error": { to: async (p) => { await go(p, "/board/"); await newTask(p); await saveWithoutReason(p); } },
	"board-edit-error": { to: async (p) => { await go(p, "/board/"); await editTask(p, 111); await saveWithoutReason(p); } },
	"filter-menu": { dark: true, to: filter },
	"filter-field": { to: async (p) => { await filter(p); await p.locator("[data-menu-open]").first().click(); } },
	list: { dark: true, to: (p) => go(p, "/list/") },
	"display-menu": { to: display },
	"list-selecting": { to: async (p) => { await display(p); await p.locator("[data-select-start]").click(); await p.locator(".task-row[data-task-id]").first().click({ position: { x: 8, y: 8 } }); await expect(p.locator(".task-row-select:checked")).not.toHaveCount(0); } },
	"my-work": { dark: true, to: (p) => go(p, "/my-work/") },
	"my-work-later": { to: async (p) => { await go(p, "/my-work/"); await lazy(p, "later"); } },
	"my-work-task": { to: async (p) => { await go(p, "/my-work/"); await openTask(p, 400); } },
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
	"not-found": { to: (p) => go(p, "/nothing-here/") },
};

for (const [name, { who = "owner", dark, to }] of Object.entries(PICTURES)) for (const size of Object.keys(SIZES)) for (const theme of dark ? ["light", "dark"] : ["light"]) {
	const full = [name, size, ...(theme === "dark" ? ["dark"] : [])].join("-");
	test(full, async ({ as }) => {
		if (/error/.test(name)) as.expectProblem(/422/);
		if (name === "not-found") as.expectProblem(/404/);
		const page = await as(who, { size, theme });
		await to(page);
		await page.evaluate(() => document.activeElement?.blur());
		await page.mouse.move(0, 0);
		await expect(page).toHaveScreenshot(`${full}.png`);
	});
}
