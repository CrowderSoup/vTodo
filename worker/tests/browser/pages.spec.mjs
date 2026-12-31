// What flows.spec.mjs doesn't cover: Settings' plain forms and questions, My work's groups and panel
// updates, the sidebar's remembered groups and phone sheet, tokens, and old-style questions.
import { PANEL, confirm, editTask, expect, go, openTask, save, settle, task, test } from "./app.mjs";

const openDialog = page => page.locator("dialog.confirm-modal[open]");

/** Answers a question whether it is the old confirm modal, a browser confirm, or a server-drawn dialog. */
async function answerQuestion(page, name = null) {
	const dialog = page.locator("dialog.confirm-modal[open]");
	if (await dialog.count()) {
		const inside = name
			? dialog.getByRole("button", { name })
			: page.locator('#confirm-modal-confirm:visible, dialog.confirm-modal[open] button[type="submit"]');
		await inside.first().click();
	}
	await settle(page);
}

const fieldNames = page => page.locator(".field-def-row .config-title > span:first-child").allTextContents();

test("the sidebar remembers a folded workspace group across pages", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/board/");
	const group = page.locator('details[data-project-group="18"]');
	const isOpen = () => group.evaluate(el => el.open);
	expect(await isOpen()).toBe(true);
	await group.locator("summary .chevron").click();
	await expect.poll(isOpen).toBe(false);
	await page.locator('.sidebar a[href="/calendar/"]').click();
	await page.waitForURL(/\/calendar\//);
	await settle(page);
	const again = page.locator('details[data-project-group="18"]');
	await expect.poll(() => again.evaluate(el => el.open)).toBe(false);
	await again.locator("summary .chevron").click();
	await expect.poll(() => again.evaluate(el => el.open)).toBe(true);
	await page.locator('.sidebar a[href="/my-work/"]').click();
	await page.waitForURL(/\/my-work\//);
	await settle(page);
	await expect.poll(() => page.locator('details[data-project-group="18"]').evaluate(el => el.open)).toBe(true);
});

test("the phone's Browse sheet opens, closes, and Search focuses the search box", async ({ as }) => {
	const page = await as("owner", { size: "phone" });
	await go(page, "/my-work/");
	const sidebar = page.locator("#sidebar");
	const search = page.locator("[data-sidebar-search]");
	await expect(sidebar).toBeHidden();
	await page.getByRole("button", { name: "Browse" }).click();
	await expect(sidebar).toBeVisible();
	await page.keyboard.press("Escape");
	await expect(sidebar).toBeHidden();
	await page.locator("[data-sidebar-search-open]").click();
	await expect(sidebar).toBeVisible();
	await expect(search).toBeFocused();
	await page.keyboard.press("Escape");
	await expect(sidebar).toBeHidden();
	await page.locator("[data-sidebar-search-open]").click();
	await expect(sidebar).toBeVisible();
	await page.mouse.click(200, 20);
	await expect(sidebar).toBeHidden();
});

test("Settings: the profile saves and says so, on the same page", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/settings/");
	const name = page.locator("#display_name"), zone = page.locator("#timezone");
	await name.fill("Aaron on the go");
	await zone.selectOption("Asia/Tokyo");
	await page.getByRole("button", { name: "Save profile" }).click();
	await page.waitForURL(/\/settings\/$/);
	await settle(page);
	await expect(page.locator(".flash-message")).toContainText("Settings saved.");
	await expect(name).toHaveValue("Aaron on the go");
	await expect(zone).toHaveValue("Asia/Tokyo");
});

test("Settings: the API token is drawn with the page, regenerates after a question, and a new agent token is shown once", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/settings/api/");
	const token = page.locator("#api-token-section .token-value");
	await expect(token).not.toBeEmpty();
	const before = await token.textContent();
	await page.getByRole("button", { name: "Regenerate" }).focus();
	await page.keyboard.press("Enter");
	await expect(openDialog(page)).toContainText("Regenerate your API token?");
	await expect(openDialog(page).locator('button[type="submit"]')).toBeFocused();
	await page.keyboard.press("Escape");
	await expect(openDialog(page)).toHaveCount(0);
	await expect(token).toHaveText(before);
	await page.getByRole("button", { name: "Regenerate" }).click();
	await answerQuestion(page);
	await expect(token).not.toHaveText(before);
	const after = await token.textContent();
	await page.locator("#agent-name").fill("Test Agent");
	await page.getByRole("button", { name: "Add agent" }).click();
	await settle(page);
	await expect(page.locator("main")).toContainText("Token for Test Agent");
	const made = await page.locator(".token-shell .token-value").textContent();
	expect(made).toMatch(/^vtd_[0-9a-f]+$/);
	expect(made).not.toBe(after);
	await page.reload();
	await settle(page);
	await expect(page.locator("main")).not.toContainText("Token for Test Agent");
	await expect(page.locator("main")).not.toContainText(made);
	await expect(page.locator("main")).toContainText("Test Agent");
});

test("Settings: fields add, edit, move and delete; status colors save and reset; saved views delete", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/settings/board/");
	await page.locator("#new-field-name").fill("Priority");
	await page.locator("#new-field-kind").selectOption("text");
	await page.getByRole("button", { name: "Add field" }).click();
	await settle(page);
	await expect(page.locator("body")).toContainText("There's already a field called Priority.");
	await expect(page).toHaveURL(/\/settings\/board\/$/);
	await page.locator("#new-field-name").fill("Effort");
	await page.locator("#new-field-kind").selectOption("text");
	await page.getByRole("button", { name: "Add field" }).click();
	await settle(page);
	const row = page.locator(".field-def-row").filter({ hasText: "Effort" });
	await expect(row).toHaveCount(1);
	await row.getByText("Edit", { exact: true }).click();
	const name = row.locator('input[name="name"]');
	await name.fill("Effort level");
	await row.getByRole("button", { name: "Save" }).click();
	await settle(page);
	const edited = page.locator(".field-def-row").filter({ hasText: "Effort level" });
	await expect(edited).toHaveCount(1);
	const before = await fieldNames(page);
	await edited.getByRole("button", { name: "Move Effort level up" }).click();
	await settle(page);
	await expect.poll(async () => (await fieldNames(page)).indexOf("Effort level")).toBeLessThan(before.indexOf("Effort level"));
	await page.locator(".field-def-row").filter({ hasText: "Effort level" }).getByRole("button", { name: "Delete Effort level" }).click();
	await answerQuestion(page);
	await expect(page.locator(".field-def-row").filter({ hasText: "Effort level" })).toHaveCount(0);

	const backlog = page.locator(".status-row").filter({ hasText: "Backlog" });
	const swatch = backlog.locator('input[type="color"]');
	await swatch.evaluate(el => { el.value = "#ff8800"; el.dispatchEvent(new Event("change", { bubbles: true })); });
	await settle(page);
	await page.reload();
	await settle(page);
	await expect(page.locator(".status-row").filter({ hasText: "Backlog" }).locator('input[type="color"]')).toHaveValue("#ff8800");
	await page.locator(".status-row").filter({ hasText: "Backlog" }).getByRole("button", { name: "Reset Backlog to the default color" }).click();
	await settle(page);
	await expect(page.locator(".status-row").filter({ hasText: "Backlog" }).locator('input[type="color"]')).toHaveValue("#94a3b8");

	const saved = page.locator(".config-row").filter({ hasText: "Urgent" }).filter({ has: page.getByRole("button", { name: /Delete saved view Urgent/ }) });
	await expect(saved).toHaveCount(1);
	await saved.getByRole("button", { name: "Delete saved view Urgent" }).click();
	await answerQuestion(page);
	await expect(saved).toHaveCount(0);
});

test("Settings: removing a person asks first and says what happened", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/settings/board/");
	const row = page.locator(".frame-settings-row").filter({ hasText: "Māra" });
	await expect(row).toHaveCount(1);
	await row.getByRole("button", { name: "Remove" }).click();
	await answerQuestion(page);
	await expect(page.locator(".flash-message")).toContainText("Removed them from the workspace.");
	await expect(page.locator(".frame-settings-row").filter({ hasText: "Māra" })).toHaveCount(0);
});

test("Settings: an agent asks before replacing its token and before deleting it", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/settings/api/");
	const agent = page.locator(".config-row").filter({ hasText: "vHub" });
	await agent.getByRole("button", { name: "New token" }).click();
	await expect(openDialog(page)).toContainText("Replace the token for “vHub”?");
	await page.keyboard.press("Escape");
	await expect(openDialog(page)).toHaveCount(0);
	await agent.getByRole("button", { name: "New token" }).click();
	await answerQuestion(page);
	await expect(page.locator("main")).toContainText("Token for vHub");
	await page.reload();
	await settle(page);
	const again = page.locator(".config-row").filter({ hasText: "vHub" });
	await again.getByRole("button", { name: "Delete vHub" }).click();
	await answerQuestion(page);
	await expect(page.locator(".config-row").filter({ hasText: "vHub" })).toHaveCount(0);
});

test("Settings: authorized tokens are listed and one can be revoked after the question", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/o/authorized_tokens/");
	await expect(page.locator("body")).toContainText("ZMARKOAUTH7722");
	await page.getByText("revoke").first().click();
	if (await openDialog(page).count()) await answerQuestion(page, "Delete");
	else if (/\/delete\/$/.test(page.url())) {
		await page.getByRole("button", { name: "Delete" }).click();
		await settle(page);
	}
	await page.waitForURL(/\/o\/authorized_tokens\/$/);
	await expect(page.locator("body")).not.toContainText("ZMARKOAUTH7722");
});

test("Admin: changing the signup mode stays on the panel and says so", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/admin-panel/");
	await page.locator("#signup_mode").selectOption("invite_only");
	await page.getByRole("button", { name: "Save" }).click();
	await page.waitForURL(/\/admin-panel\/$/);
	await settle(page);
	await expect(page.locator(".flash-message")).toContainText("Signup mode updated.");
	await expect(page.locator("#signup_mode")).toHaveValue("invite_only");
});

test("My work: a folded group stays folded and an open Later stays open after a task changes, with the done message", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/my-work/");
	const today = page.locator('details[data-my-work-group="today"]');
	await expect(today).toHaveCount(1);
	await today.locator("summary").click();
	await expect.poll(() => today.evaluate(el => el.open)).toBe(false);
	const later = page.locator("[data-lazy-group='later']");
	await later.locator("summary").click();
	await expect(later.locator(".task-row").first()).toBeVisible();
	await task(page, 412).locator(".task-row-check").click();
	await expect(page.locator(".toast:visible")).toContainText("Done: Own recurring by completion");
	await expect.poll(() => page.locator('details[data-my-work-group="today"]').evaluate(el => el.open)).toBe(false);
	const after = page.locator("[data-lazy-group='later']");
	await expect.poll(() => after.evaluate(el => el.open)).toBe(true);
	await expect(after.locator(".task-row").first()).toBeVisible();
});

test("My work: a change in the task panel reaches the groups", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/my-work/");
	const today = page.locator('details[data-my-work-group="today"]');
	await expect(today.locator('[data-task-id="402"]')).toHaveCount(1);
	await editTask(page, 402);
	await page.locator(`${PANEL} [name="due_date"]`).fill("2026-11-05");
	await save(page);
	await expect(page.locator(PANEL)).toContainText("Nov 5");
	await expect(page.locator('details[data-my-work-group="upcoming"] [data-task-id="402"]')).toHaveCount(1);
	await expect(page.locator('details[data-my-work-group="today"] [data-task-id="402"]')).toHaveCount(0);
	await page.keyboard.press("Escape");
	await page.reload();
	await settle(page);
	await expect(page.locator('details[data-my-work-group="upcoming"] [data-task-id="402"]')).toHaveCount(1);
});

test("Settings: changing a member's role submits on change and stays on Workspace", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/settings/board/");
	const row = page.locator(".frame-settings-row").filter({ hasText: "Māra" });
	const role = row.locator('select[name="role"]');
	await role.selectOption("viewer");
	await settle(page);
	await expect(page).toHaveURL(/\/settings\/board\/$/);
	await expect(page.locator(".frame-settings-row").filter({ hasText: "Māra" }).locator('select[name="role"]')).toHaveValue("viewer");
});

test("static files are hashed and cached for long, and islands.wasm is cached between pages", async ({ as }) => {
	const page = await as("owner");
	const cdp = await page.context().newCDPSession(page);
	await cdp.send("Network.enable");
	const wasm = [];
	const headers = new Map();
	page.on("response", (response) => {
		const url = new URL(response.url());
		if (url.pathname.startsWith("/static/")) headers.set(url.pathname, response.headers());
	});
	cdp.on("Network.responseReceived", (event) => {
		const url = new URL(event.response.url);
		if (url.pathname.includes("islands.")) {
			wasm.push({ path: url.pathname, cache: event.response.fromDiskCache || event.response.fromPrefetchCache });
		}
	});
	for (const path of ["/list/", "/settings/", "/my-work/"]) await go(page, path);
	expect(headers.size).toBeGreaterThan(0);
	for (const [path, h] of headers) {
		expect(h["cache-control"], path).toContain("max-age=315360000");
		expect(path, path).toMatch(/\.[0-9a-f]{12}\.[a-z0-9]+$/);
	}
	expect(wasm.length).toBeGreaterThanOrEqual(2);
	expect(new Set(wasm.map((one) => one.path)).size).toBe(1);
	expect(wasm.filter((one) => !one.cache).length).toBe(1);
	expect(wasm.slice(1).every((one) => one.cache)).toBe(true);
	expect([...headers.keys()].some((path) => path.includes("blood-net.min."))).toBe(true);
});
