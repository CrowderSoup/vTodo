// What people do in the app, in a real browser. Every change is looked at again after the page is loaded anew.
import { CORNER, NOW, PANEL, confirm, editTask, expect, go, newTask, openTask, save, saveWithoutReason, settle, task, test, write } from "./app.mjs";
import { askReschedule } from "../ask.mjs";

const lane = (page, n) => page.locator(".task-list").nth(n);
const laneOf = (page, id) => task(page, id).evaluate((card) => card.closest(".task-list").id);
const ids = (rows) => rows.evaluateAll((all) => all.map((one) => one.dataset.taskId));
const day = (page, date) => page.locator(`.calendar-day-tasks[data-date="${date}"]`);

test("a card goes to another lane, and to another place in its lane", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/board/");
	const [first] = await ids(lane(page, 1).locator(".task-card"));
	const target = await lane(page, 2).getAttribute("id");
	await task(page, first).dragTo(lane(page, 2), CORNER);
	await settle(page);
	expect(await laneOf(page, first)).toBe(target);
	const before = await ids(lane(page, 1).locator(".task-card"));
	const under = await task(page, before[1]).boundingBox();
	await task(page, before[0]).dragTo(task(page, before[1]), { sourcePosition: { x: 20, y: 20 }, targetPosition: { x: 20, y: under.height - 5 } });
	await settle(page);
	await go(page, "/board/");
	expect(await laneOf(page, first)).toBe(target);
	expect((await ids(lane(page, 1).locator(".task-card"))).slice(0, 2)).toEqual([before[1], before[0]]);
});

test("a move whose answer got lost can be made again", async ({ as }) => {
	as.expectProblem(/ERR_CONNECTION_RESET/);
	const page = await as("owner");
	await go(page, "/board/");
	const [id] = await ids(lane(page, 1).locator(".task-card"));
	const target = await lane(page, 2).getAttribute("id");
	const move = "**/board/";
	let sent = 0;
	await page.route(move, async (route) => {
		if (route.request().method() !== "POST") return route.continue();
		sent++; await route.fetch(); await route.abort("connectionreset");
	});
	await task(page, id).dragTo(lane(page, 2), CORNER);
	await settle(page);
	expect(sent).toBe(1);
	await page.unroute(move);
	await task(page, id).dragTo(lane(page, 2), CORNER);
	await settle(page);
	await go(page, "/board/");
	expect(await laneOf(page, id)).toBe(target);
	expect(await page.locator(`.task-card[data-task-id="${id}"]`).count()).toBe(1);
});

test("several tasks in the list get a status at once", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/list/");
	const rows = page.locator(".task-row[data-task-id]");
	const chosen = (await ids(rows)).slice(0, 3);
	for (const id of chosen) await task(page, id).click({ modifiers: ["Shift"], position: { x: 8, y: 8 } });
	await expect(page.locator(".task-row-select input:checked")).toHaveCount(3);
	await page.locator('[data-bulk-action="status"]').selectOption({ label: "In Progress" });
	await settle(page);
	await go(page, "/board/");
	for (const id of chosen) expect(await laneOf(page, id)).toBe(await lane(page, 2).getAttribute("id"));
});

test("a comment is written, with a file, and taken away again", async ({ as }) => {
	const page = await as("owner");
	const asked = [];
	page.on("response", (r) => { if (r.request().method() !== "GET") asked.push(`${r.request().method()} ${new URL(r.url()).pathname.replace(/[0-9a-f-]{36}/, "<id>")} ${r.status()}`); });
	await go(page, "/board/");
	await openTask(page, 111);
	const file = (name) => ({ name, mimeType: "text/plain", buffer: Buffer.from("hello\n") });
	const comments = page.locator("#task-comments");
	await page.locator(`${PANEL} .comment-files input[type="file"]`).setInputFiles(file("note.txt"));
	await expect(page.locator(`${PANEL} .comment-files .tag-chip-label`)).toHaveText("note.txt");
	await write(page, 'textarea[name="body"]', "From the browser <b onclick=\"alert(1)\">bold</b> <script>alert(1)</script>\n\n- [ ] a box");
	await page.locator(`${PANEL} #task-comment-form [type="submit"]`).click();
	await expect(comments).toContainText("From the browser bold");
	await expect(comments.locator("script, [onclick]")).toHaveCount(0);
	await expect(comments).toContainText("note.txt");
	await settle(page);
	expect(asked).toEqual(expect.arrayContaining(["POST /tasks/111/attachments/start/ 201", "PUT /bucket/<id> 200", "POST /board/tasks/111/comments/ 200"]));
	await page.locator(`${PANEL} button[title="Delete comment"]`).last().click({ force: true });
	await confirm(page);
	await expect(comments).not.toContainText("From the browser");
	await page.locator(`${PANEL} #task-attachments input[type="file"]`).setInputFiles(file("on-the-task.txt"));
	await expect(page.locator(PANEL)).toContainText("on-the-task.txt");
	await expect.poll(() => asked).toContain("POST /tasks/111/attachments/finish/ 200");
});

test("the task panel: a save that fails is said, a link opens it, and Escape closes the question first", async ({ as }) => {
	as.expectProblem(/ERR_|500/);
	const page = await as("owner");
	await go(page, "/board/?task=111");
	const panel = page.locator(".task-panel"), title = page.locator(`${PANEL} .task-panel-title`);
	await expect(title).toBeVisible();
	expect(new URL(page.url()).search).toBe("");
	const status = page.locator("#task-panel-status"), before = await status.inputValue();
	const move = "**/board/tasks/111/move/";
	await page.route(move, (route) => route.abort("connectionreset"));
	await status.selectOption({ index: before === "done" ? 0 : 3 });
	await expect(page.locator(`${PANEL} [role="alert"]`)).toContainText("can't be reached");
	// What is shown is what is saved.
	await expect(status).toHaveValue(before);
	await page.unroute(move);
	const lane = await task(page, 111).evaluate((card) => card.closest(".task-list").id);
	await status.selectOption({ label: "Done" });
	await expect(page.locator(`${PANEL} [role="alert"]`)).toHaveCount(0);
	await expect(page.locator(`[id="${lane}"] [data-task-id="111"]`)).toHaveCount(0);
	// The same change once more reaches the page again.
	await status.selectOption(before);
	await expect(page.locator(`[id="${lane}"] [data-task-id="111"]`)).toHaveCount(1);
	await page.locator(`${PANEL} button[title="Delete task"]`).click();
	const question = page.locator(".task-panel-question");
	await expect(question.getByRole("button", { name: "Delete" })).toBeFocused();
	await page.keyboard.press("Escape");
	await expect(question).toHaveCount(0);
	await expect(panel).toHaveClass(/open/);
	await page.keyboard.press("Escape");
	await expect(panel).not.toHaveClass(/open/);
});

test("a file that is dropped or pasted, and one that is too big", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/my-work/");
	await openTask(page, 400);
	const files = page.locator("#task-attachments");
	const give = (type, on, name, size) => page.locator(on).evaluate((at, [type, name, size]) => {
		const data = new DataTransfer();
		data.items.add(new File([new Uint8Array(size)], name, { type: "text/plain" }));
		const event = type === "drop" ? new DragEvent("drop", { dataTransfer: data, bubbles: true, cancelable: true })
			: new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true });
		at.dispatchEvent(event);
	}, [type, name, size]);
	await give("drop", "#task-attachments .attachment-drop", "dropped.txt", 5);
	await expect(files.locator(".attachment-name")).toContainText(["dropped.txt"]);
	await give("paste", "#task-panel .task-panel-title", "pasted.txt", 5);
	await expect(files.locator(".attachment-name").filter({ hasText: "pasted.txt" })).toHaveCount(1);
	await give("drop", "#task-attachments .attachment-drop", "big.txt", 25 * 1024 * 1024 + 1);
	await expect(files.getByRole("alert")).toContainText("big.txt is over 25 MB");
	await files.getByRole("button", { name: "Delete dropped.txt" }).click();
	await confirm(page);
	await expect(files).not.toContainText("dropped.txt");
	await expect(files).toContainText("pasted.txt");
});

test("one task waits for another, until it doesn't", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/board/");
	await openTask(page, 111);
	const add = async (text) => {
		await page.locator(`${PANEL} input[name="task"]`).first().fill(text, { force: true });
		await page.locator(`${PANEL} .dependency-form button[type="submit"]`).click();
		await settle(page);
	};
	await add("nothing like this");
	await expect(page.locator(`${PANEL} [role="alert"]`)).toBeVisible();
	await add("#104");
	const remove = page.locator(`${PANEL} button[title="Remove link to #104"]`);
	await expect(remove).toHaveCount(1);
	await remove.click({ force: true });
	await expect(remove).toHaveCount(0);
});

test("the keyboard filters, changes the view and walks through the menu", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/board/");
	const before = await ids(page.locator(".task-card"));
	await page.keyboard.press("f");
	await page.waitForSelector("#filter-menu:popover-open");
	await page.keyboard.type("week");
	await page.keyboard.press("Enter");
	await settle(page);
	expect(await ids(page.locator(".task-card"))).not.toEqual(before);
	await page.keyboard.press("Escape");
	await page.locator("body").click({ position: { x: 600, y: 700 } });
	await page.keyboard.press("v");
	await page.waitForURL(/\/list\//);
	await settle(page);
	await page.keyboard.press("/");
	await page.waitForSelector("#filter-menu:popover-open");
	await page.keyboard.press("ArrowDown");
	await expect(page.locator("#filter-menu .menu-item:focus")).toHaveCount(1);
});

test("a saved view in the sidebar filters the List or the Board, and stays there", async ({ as }) => {
	const page = await as("owner");
	const saved = page.locator("#sidebar").getByRole("button", { name: "Urgent" });
	await go(page, "/list/");
	await saved.click();
	await page.waitForURL(/\/list\/$/);
	await settle(page);
	await expect(page.locator("#filter-chips")).toContainText("#urgent");
	await page.locator("#filter-chips").getByRole("button", { name: "Clear filters" }).click();
	await settle(page);
	await go(page, "/board/");
	await saved.click();
	await page.waitForURL(/\/board\/$/);
	await settle(page);
	await expect(page.locator("#filter-chips")).toContainText("#urgent");
});

test("the keys for Filter and the other view do nothing under the task panel", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/list/");
	await openTask(page, 111);
	await page.evaluate(() => document.activeElement.blur());
	await page.keyboard.press("v");
	await page.keyboard.press("f");
	await settle(page);
	expect(new URL(page.url()).pathname).toBe("/list/");
	await expect(page.locator("#filter-menu")).toBeHidden();
	await expect(page.locator("#task-panel")).toHaveClass(/open/);
});

test("the Filter menu stays open while boxes are checked, and the chips change and drop the filters", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/list/");
	const menu = page.locator("#filter-menu"), count = page.locator("#filter-button .filter-count-badge"), chips = page.locator("#filter-chips .filter-chip");
	const box = menu.getByRole("textbox"), rows = page.locator(".task-row[data-task-id]");
	const all = await ids(rows);
	await page.keyboard.press("f");
	await expect(box).toBeFocused();
	await menu.locator("#filter-by-tags").click();
	const tags = menu.getByRole("group", { name: "Tags" });
	await expect(tags.getByRole("checkbox").first()).toBeFocused();
	await tags.getByRole("checkbox").first().check();
	await settle(page);
	await expect(menu).toBeVisible();
	await expect(tags.getByRole("checkbox").first()).toBeFocused();
	await expect(count).toHaveText("1");
	await expect(chips).toHaveCount(1);
	const tagged = await ids(rows);
	expect(tagged.length).toBeLessThan(all.length);
	// Escape goes back to the fields first, and then closes the menu.
	await page.keyboard.press("Escape");
	await expect(box).toBeFocused();
	await expect(menu.locator("#filter-by-tags .menu-count")).toHaveText("1");
	await box.fill("plan");
	await page.keyboard.press("Enter");
	await settle(page);
	await expect(count).toHaveText("2");
	await expect(chips).toHaveCount(2);
	await page.keyboard.press("Escape");
	await expect(menu).toBeHidden();
	// A chip opens the menu at its filter.
	await chips.filter({ hasText: "Title" }).getByRole("button", { name: "Title" }).click();
	await expect(box).toHaveValue("plan");
	await page.keyboard.press("Escape");
	await chips.filter({ hasText: "Tags" }).getByRole("button", { name: "Tags", exact: true }).click();
	await expect(tags.getByRole("checkbox").first()).toBeChecked();
	await page.mouse.click(900, 700);
	await page.getByRole("button", { name: /^Clear search/ }).click();
	await settle(page);
	expect(await ids(rows)).toEqual(tagged);
	// The way tasks are shown changes with its menu open too.
	await page.getByRole("button", { name: "Display" }).click();
	await page.getByRole("checkbox", { name: "Show done tasks" }).uncheck();
	await settle(page);
	await page.locator("#display-menu .list-sort-dir").click();
	await settle(page);
	await expect(page.locator("#display-menu .list-sort-dir")).toHaveText("↓");
	await page.keyboard.press("Escape");
	await page.getByRole("button", { name: "Show done tasks" }).click();
	await settle(page);
	await page.getByRole("button", { name: "Stop filtering by Tags" }).click();
	await settle(page);
	await expect(chips).toHaveCount(0);
	await expect(count).toHaveCount(0);
	await page.reload();
	await settle(page);
	expect((await ids(rows)).sort()).toEqual(all.sort());
});

test("tags and who does it are picked by typing, with the keyboard and with the mouse", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/board/");
	await editTask(page, 111);
	const form = page.locator(`${PANEL} #task-panel-form`);
	const tags = form.locator('[name="tags"]'), tag = form.locator("#task-panel-tags");
	const chips = form.locator(".tag-input:not(.assignee-picker) .tag-chip-label");
	const list = form.locator(".tag-input:not(.assignee-picker) .tag-input-suggestions");
	const before = await chips.allTextContents();
	await tag.pressSequentially("one,");
	await tag.pressSequentially("ONE");
	await page.keyboard.press("Enter");
	await expect(chips).toHaveText([...before, "one"]);
	await tag.press("Backspace");
	await expect(chips).toHaveText(before);
	await tag.press("a");
	await tag.press("Backspace");
	const suggested = list.locator("button").first(), name = await suggested.textContent();
	await suggested.click();
	await expect(chips).toHaveText([...before, name]);
	await expect(tag).toBeFocused();
	await expect(list).toBeHidden();
	// The first Escape closes the list, and the form stays.
	await tag.press("a");
	await tag.press("Backspace");
	await expect(list).toBeVisible();
	await tag.press("Escape");
	await expect(list).toBeHidden();
	await expect(form).toBeVisible();
	await tag.pressSequentially("still typed");
	await expect(tags).toHaveValue([...before, name, "still typed"].join(", "));

	const picker = form.locator(".assignee-picker"), who = form.locator("#task-panel-assignee"), assignee = form.locator('[name="assignee"]');
	await who.click();
	const second = await picker.getByRole("option").nth(1).locator("span").first().textContent();
	await page.keyboard.press("ArrowDown");
	await page.keyboard.press("ArrowDown");
	await expect(picker.getByRole("option", { selected: true })).toContainText(second);
	await page.keyboard.press("Enter");
	await expect(picker.locator(".tag-chip-label")).toHaveText(second);
	await expect(picker.getByRole("option")).toHaveCount(0);
	await who.fill("nobody has this name");
	await expect(picker.locator(".assignee-picker-empty")).toHaveText("No one matches “nobody has this name”");
	await who.fill("");
	await picker.getByRole("option").first().click();
	const chosen = await assignee.inputValue();
	expect(chosen).not.toBe("");
	await save(page);
	await go(page, "/board/");
	await editTask(page, 111);
	expect((await chips.allTextContents()).sort()).toEqual([...before, name, "still typed"].sort());
	await expect(assignee).toHaveValue(chosen);
	await picker.getByRole("button", { name: /^Unassign/ }).click();
	await expect(assignee).toHaveValue("");
	await expect(who).toBeFocused();
});

test("two people save the same task: each save changes only what that person changed", async ({ as }) => {
	const one = await as("owner"), two = await as("member");
	for (const page of [one, two]) await go(page, "/board/");
	await editTask(one, 111);
	await editTask(two, 111);
	await one.locator(`${PANEL} [name="title"]`).fill("The owner saved first");
	await write(two, '[name="notes"]', "Notes by the member");
	await save(one);
	await save(two);
	await go(one, "/board/");
	await expect(task(one, 111)).toContainText("The owner saved first");
	await openTask(one, 111);
	await expect(one.locator(PANEL)).toContainText("Notes by the member");
});

test("two people save the same task: every kind of input, and a save that was refused first", async ({ as }) => {
	const one = await as("owner"), two = await as("member");
	const form = (page) => page.locator(PANEL).locator("#task-panel-form").evaluate((f) => Object.fromEntries([...new FormData(f)].filter(([name]) => name !== "was")));
	for (const page of [one, two]) { await go(page, "/board/"); await editTask(page, 111); }
	// The member's first try is refused: a person without a reason.
	await saveWithoutReason(two);
	await two.locator(`${PANEL} [name="title"]`).fill("Title by the member");
	// Meanwhile the owner changes everything else.
	await one.locator(`${PANEL} [name="due_date"]`).fill("2026-12-24");
	await one.locator(`${PANEL} [name="recurrence_days"]`).fill("9");
	await one.locator(`${PANEL} [name="recurrence_from"]`).selectOption("due_date");
	await one.locator(`${PANEL} .tag-input-field`).first().fill("fromowner");
	await one.locator(`${PANEL} [name="field_f11"]`).selectOption("opt-l");
	await one.locator(`${PANEL} [name="field_f13"]`).fill("42");
	await one.locator(`${PANEL} [name="field_f14"][type="checkbox"]`).click();
	await one.locator(`${PANEL} [name="field_f15"]`).fill("2026-12-25");
	await one.locator(`${PANEL} [name="field_f16"]`).fill("Text by the owner");
	await write(one, '[name="notes"]', "Notes by the owner");
	const owners = await form(one);
	await save(one);
	await two.locator(`${PANEL} [name="field_reason_f12"]`).fill("Please look");
	await save(two);
	await expect(two.locator(PANEL)).toContainText("Title by the member");
	await go(one, "/board/");
	await editTask(one, 111);
	const now = await form(one);
	expect(now.title).toBe("Title by the member");
	expect(now.field_f12).not.toBe("");
	expect(now.tags).toContain("fromowner");
	for (const name of ["notes", "due_date", "recurrence_days", "recurrence_from", "assignee", "field_f11", "field_f13", "field_f14", "field_f15", "field_f16"]) expect(now[name], name).toBe(owners[name]);
	// Saving without a change isn't one.
	await save(one);
	await editTask(one, 111);
	expect(await form(one)).toEqual(now);
});

test("My work: done, more, a new date and a new task", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/my-work/");
	await task(page, 412).locator(".task-row-check").click();
	await settle(page);
	const later = page.locator("[data-lazy-group='later']");
	await later.locator("summary").click();
	await expect(later.locator(".task-row").first()).toBeVisible();
	const few = await later.locator(".task-row").count();
	await later.locator(".lazy-more button").click();
	await settle(page);
	expect(await later.locator(".task-row").count()).toBeGreaterThan(few);
	await editTask(page, 400);
	await page.locator(`${PANEL} [name="due_date"]`).fill("2026-11-05");
	await save(page);
	await expect(page.locator(PANEL)).toContainText("Nov 5");
	await page.keyboard.press("Escape");
	await newTask(page);
	await page.locator(`${PANEL} [name="title"]`).fill("Made on My work");
	await page.locator(`${PANEL} [name="due_date"]`).fill("2026-11-02");
	await save(page);
	await go(page, "/my-work/");
	await expect(page.locator("main")).toContainText("Made on My work");
});

test("the Calendar: dragging gives a task another day, or none", async ({ as }) => {
	const page = await as("owner");
	await page.setViewportSize({ width: 1366, height: 3000 });
	await go(page, "/calendar/?year=2026&month=11&everyone=1");
	const posted = [];
	page.on("request", (r) => {
		if (r.method() === "POST" && new URL(r.url()).pathname === "/calendar/") posted.push(r.postDataBuffer());
	});
	const matches = (want) => posted.filter((body) => body && body.equals(want)).length;
	const view = { year: 2026, month: 11, scope: "", everyone: true };
	const drag = async (what, where) => { await what.dragTo(where); await settle(page); };
	await drag(task(page, 106), day(page, "2026-11-17"));
	await expect(day(page, "2026-11-17").locator('[data-task-id="106"]')).toHaveCount(1);
	expect(matches(askReschedule({ taskId: 106, dueDate: "2026-11-17", view }))).toBe(1);
	const undated = page.locator("[data-lazy-group='undated']");
	await undated.locator("summary").click();
	await undated.locator(".task-row").first().waitFor();
	const firstPage = await undated.locator(".task-row").count();
	await undated.locator(".lazy-more button").click();
	await settle(page);
	expect(await undated.locator(".task-row").count()).toBeGreaterThan(firstPage);
	const row = undated.locator(".task-row[draggable]").first();
	const id = await row.getAttribute("data-task-id");
	await drag(row, day(page, "2026-11-18"));
	await expect(day(page, "2026-11-18").locator(`[data-task-id="${id}"]`)).toHaveCount(1);
	expect(matches(askReschedule({ taskId: Number(id), dueDate: "2026-11-18", view }))).toBe(1);
	await drag(task(page, 106), undated.locator("summary"));
	await expect(page.locator('.calendar-grid-wrap [data-task-id="106"]')).toHaveCount(0);
	expect(matches(askReschedule({ taskId: 106, dueDate: "", view }))).toBe(1);
	const before = posted.length;
	await drag(day(page, "2026-11-18").locator(`.task-card[data-task-id="${id}"]`), day(page, "2026-11-18"));
	expect(posted.length, "the day it is already on").toBe(before);
});

test("the Calendar: change, add and delete a task, and look at another month", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/calendar/?year=2026&month=11");
	await page.evaluate(() => { window.stillHere = true; });
	await editTask(page, 106);
	await page.locator(`${PANEL} [name="due_date"]`).fill("2026-11-19");
	await save(page);
	await expect(day(page, "2026-11-19").locator('[data-task-id="106"]')).toHaveCount(1);
	await page.keyboard.press("Escape");
	await page.waitForTimeout(200);
	await page.locator('.calendar-day-add[data-panel$="due_date=2026-11-20"]').click({ force: true });
	await page.waitForSelector(`${PANEL} #task-panel-form`);
	await page.locator(`${PANEL} [name="title"]`).fill("Made on the Calendar");
	await save(page);
	await expect(day(page, "2026-11-20")).toContainText("Made on the Calendar");
	await page.keyboard.press("Escape");
	await page.waitForTimeout(200);
	await openTask(page, 106);
	await page.locator(`${PANEL} button[title="Delete task"]`).click({ force: true });
	await confirm(page);
	await expect(page.locator('.calendar-grid-wrap [data-task-id="106"]')).toHaveCount(0);
	await page.locator('a[aria-label="Next month"]').click();
	await page.waitForURL(/month=12/);
	const month = page.locator(".calendar-month-label");
	await expect(month).toHaveText("December 2026");
	await page.locator("#calendar-scope").selectOption("ws:10");
	await page.waitForURL(/scope=ws(%3A|:)10/);
	await expect(page.locator("#calendar-scope")).toHaveValue("ws:10");
	await page.getByLabel("Everyone's").check();
	await page.waitForURL(/everyone=1/);
	await expect(page.locator(".page-kicker")).toContainText("Everyone's");
	await expect(month).toHaveText("December 2026");
	await page.getByRole("link", { name: "Today", exact: true }).click();
	await expect(month).toHaveText("November 2026");
	expect(await page.evaluate(() => window.stillHere)).toBe(true);
});

test("the Calendar: month buttons, filters and Back work without loading the page", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/calendar/?year=2026&month=11");
	await page.evaluate(() => { window.stillHere = true; });
	const loads = [];
	page.on("request", (r) => { if (r.resourceType() === "document") loads.push(r.url()); });
	const month = page.locator(".calendar-month-label"), kicker = page.locator(".page-kicker");
	const scope = page.locator("#calendar-scope"), everyone = page.getByLabel("Everyone's");
	await expect(month).toHaveText("November 2026");
	expect(await page.locator('a[aria-label="Previous month"]').getAttribute("href")).toBe("/calendar/?year=2026&month=10");
	expect(await page.locator('a[aria-label="Next month"]').getAttribute("href")).toBe("/calendar/?year=2026&month=12");
	await page.locator('a[aria-label="Next month"]').click();
	await page.waitForURL(/\/calendar\/\?year=2026&month=12$/);
	await expect(month).toHaveText("December 2026");
	await expect(page.getByRole("link", { name: "Today", exact: true })).toHaveAttribute("href", "/calendar/?year=2026&month=11");
	await page.goBack();
	await page.waitForURL(/\/calendar\/\?year=2026&month=11$/);
	await expect(month).toHaveText("November 2026");
	await scope.selectOption("ws:10");
	await page.waitForURL(/\/calendar\/\?year=2026&month=11&scope=ws(%3A|:)10$/);
	await expect(scope).toHaveValue("ws:10");
	await expect(kicker).toContainText("one workspace");
	await everyone.check();
	await page.waitForURL(/everyone=1/);
	await expect(kicker).toContainText("Everyone's");
	await page.goBack();
	await expect(kicker).toContainText("Your tasks, from one workspace");
	await expect(scope).toHaveValue("ws:10");
	await expect(everyone).not.toBeChecked();
	await page.goBack();
	await expect(kicker).toContainText("every workspace");
	await expect(scope).toHaveValue("");
	expect(await page.evaluate(() => window.stillHere)).toBe(true);
	expect(loads).toEqual([]);
});

test("the Calendar: a drag that is refused goes back with a message", async ({ as }) => {
	const page = await as("owner");
	await page.setViewportSize({ width: 1366, height: 3000 });
	await go(page, "/calendar/?year=2026&month=11");
	const refusal = await page.evaluate(async (bytes) => {
		const res = await fetch("/calendar/", {
			method: "POST", headers: { "content-type": "application/octet-stream" }, body: new Uint8Array(bytes),
		});
		if (!res.ok) throw new Error(`refusal answer: ${res.status}`);
		return Array.from(new Uint8Array(await res.arrayBuffer()));
	}, Array.from(askReschedule({ taskId: 106, dueDate: "not a date", view: { year: 2026, month: 11, scope: "", everyone: false } })));
	let release;
	const held = new Promise((resolve) => { release = resolve; });
	await page.route("**/calendar/", async (route) => {
		if (route.request().method() !== "POST") { await route.continue(); return; }
		await held;
		await route.fulfill({ status: 200, contentType: "application/octet-stream", body: Buffer.from(refusal) });
	});
	const from = day(page, "2026-11-05"), to = day(page, "2026-11-17");
	await expect(from.locator('[data-task-id="106"]')).toHaveCount(1);
	const dragging = task(page, 106).dragTo(to);
	await expect(to.locator('[data-task-id="106"]')).toHaveCount(1);
	await expect(from.locator('[data-task-id="106"]')).toHaveCount(0);
	release();
	await dragging;
	await settle(page);
	await expect(to.locator('[data-task-id="106"]')).toHaveCount(0);
	await expect(from.locator('[data-task-id="106"]')).toHaveCount(1);
	await expect(page.locator(".page-shell .toast")).toBeVisible();
	await expect(page.locator(".page-shell .toast")).toContainText("That task can't have that date.");
});

test("the Calendar: a task ticked off in the agenda goes", async ({ as }) => {
	const page = await as("owner", { size: "phone" });
	await go(page, "/calendar/?year=2026&month=11");
	const row = page.locator('.calendar-agenda .task-row[data-task-id="111"]');
	await expect(row).toBeVisible();
	await row.locator(".task-row-check").click();
	await settle(page);
	await expect(page.locator('.calendar-agenda [data-task-id="111"]')).toHaveCount(0);
});

test("a calendar file is looked at first and then imported", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/settings/board/");
	const todo = (uid, title) => `BEGIN:VTODO\r\nUID:${uid}\r\nSUMMARY:${title}\r\nDUE;VALUE=DATE:20261103\r\nEND:VTODO\r\n`;
	const ics = `BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//test//EN\r\n${todo("one", "Out of the file")}${Array.from({ length: 200 }, (_, i) => todo(`many-${i}`, `Imported ${i}`)).join("")}END:VCALENDAR\r\n`;
	await page.locator('input[type="file"][name="file"]').setInputFiles({ name: "tasks.ics", mimeType: "text/calendar", buffer: Buffer.from(ics) });
	const form = page.locator('form:has(input[type="file"][name="file"])');
	await form.locator('[type="submit"]').first().click();
	await settle(page);
	await expect(page.locator("main")).toContainText("201");
	await page.getByRole("button", { name: /^Import/ }).last().click();
	await settle(page);
	await go(page, "/list/?q=Out+of+the+file");
	await expect(page.locator("main")).toContainText("Out of the file");
});

test("the sidebar goes to My work as an ordinary page", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/board/");
	await page.evaluate(() => { window.stillHere = true; });
	await page.locator('nav a[href="/my-work/"]:visible, aside a[href="/my-work/"]:visible').first().click();
	await page.waitForURL(/\/my-work\//);
	await settle(page);
	// A new document was loaded.
	expect(await page.evaluate(() => window.stillHere)).toBeUndefined();
	await openTask(page, 400);
	await expect(page.locator(PANEL)).toContainText("Own overdue no time");
});

test("a menu closes with Escape and with a click beside it, and one opens at a time", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/list/");
	const open = page.locator(":popover-open");
	for (const close of [() => page.keyboard.press("Escape"), () => page.mouse.click(700, 700)]) {
		await page.getByRole("button", { name: "Account menu" }).click();
		await expect(open).toHaveAttribute("id", "account-menu");
		await page.getByRole("button", { name: "Display" }).click();
		await expect(open).toHaveAttribute("id", "display-menu");
		await close();
		await expect(open).toHaveCount(0);
	}
});

test("a task opens from the rest of a full day", async ({ as }) => {
	const page = await as("owner");
	await go(page, "/calendar/?year=2026&month=11");
	const more = page.locator(".calendar-day-more").first();
	const cell = await page.locator(".calendar-day-cell").filter({ has: more }).first().boundingBox();
	await more.click();
	const list = page.locator(":popover-open");
	const at = await list.boundingBox();
	expect(at.x).toBeGreaterThanOrEqual(cell.x);
	expect(at.x + at.width).toBeLessThanOrEqual(cell.x + cell.width);
	expect(Math.abs(at.y - (cell.y + cell.height))).toBeLessThan(10);
	await list.locator(".task-title-btn").first().click();
	await page.waitForSelector(`${PANEL} .task-panel-header`);
	await expect(list).toHaveCount(0);
});

test("the theme that someone picks stays, and Auto follows the device", async ({ as }) => {
	const page = await as("owner");
	const html = page.locator("html"), choice = (name) => page.locator("#account-menu").getByRole("button", { name });
	// Picked in an earlier version of the app.
	await page.addInitScript(() => { if (!localStorage.length) localStorage.setItem("vtodo-theme", "dark"); });
	await go(page, "/list/");
	await expect(html).toHaveAttribute("data-theme", "dark");
	await page.getByRole("button", { name: "Account menu" }).click();
	await expect(choice("Dark")).toHaveAttribute("aria-pressed", "true");
	await choice("Light").click();
	await page.locator(".sidebar").getByRole("link", { name: "My work" }).click({ force: true });
	await settle(page);
	await expect(html).toHaveAttribute("data-theme", "light");
	await page.reload();
	await expect(html).toHaveAttribute("data-theme", "light");
	await page.getByRole("button", { name: "Account menu" }).click();
	await expect(choice("Light")).toHaveAttribute("aria-pressed", "true");
	await choice("Auto").click();
	await page.emulateMedia({ colorScheme: "dark" });
	await expect(html).toHaveAttribute("data-theme", "dark");
});

test("the API's documentation is drawn, and tries out a request", async ({ as }) => {
	const page = await as("owner");
	// Swagger UI opens a request only once some time has passed, so here the clock runs.
	await page.clock.setSystemTime(NOW * 1000);
	await page.goto("/api/redoc/");
	await expect(page).toHaveURL(/\/api\/docs\/$/);
	const agents = page.locator("#operations-v1-v1_agents_list");
	await agents.locator(".opblock-summary-control").click();
	await agents.getByRole("button", { name: "Try it out" }).click();
	await agents.getByRole("button", { name: "Execute" }).click();
	await expect(agents.locator(".live-responses-table tbody .response-col_status")).toContainText("200");
});

test("nobody sees what isn't theirs", async ({ as }) => {
	// Words that are in exactly one place of the fixture, and who may see them on these pages.
	const secrets = {
		ZMARKOWNER9137: ["owner", "agent"], ZMARKVIEWER5512: ["viewer"], ZMARKTEAM4421: ["owner", "member", "viewer", "agent"],
		ZMARKARCHIVED7788: [], ZMARKCOMMENT3311: [], ZMARKDEVICE9911: ["owner"], ZMARKOAUTH7722: ["owner"], zmarkwaitlist8811: ["owner"],
	};
	const seen = Object.fromEntries(Object.keys(secrets).map((word) => [word, new Set()]));
	for (const who of ["owner", "member", "viewer", "outsider", "agent"]) {
		const page = await as(who);
		for (const path of ["/board/", "/list/", "/my-work/", "/calendar/?year=2026&month=11&everyone=1", "/settings/", ...(who === "owner" ? ["/admin-panel/"] : [])]) {
			await go(page, path);
			const html = await page.content();
			for (const word of Object.keys(secrets)) if (html.includes(word)) seen[word].add(who);
		}
	}
	expect(Object.fromEntries(Object.entries(seen).map(([word, who]) => [word, [...who].sort()]))).toEqual(Object.fromEntries(Object.entries(secrets).map(([word, who]) => [word, [...who].sort()])));
});
