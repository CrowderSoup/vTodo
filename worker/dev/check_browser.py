#!/usr/bin/env python3
"""Drive Django and the Worker in real browsers, the same way, and compare.

Uses check_actions.py's servers and seed plus seed_t20.py's rows. Two parts:
  flows: drag, bulk, comments, dependencies, keyboard, two people, a lost answer, My work
         and Calendar changes; every table and session must end up the same on both sides.
  shots: every panel, menu and form error on a phone, a laptop and a wide screen, light and
         dark; the pictures must be the same.
No page may log an error or break its Content-Security-Policy on one side only, and the
Worker may log none that isn't the browser reporting an answer Django gives too.

  python3 worker/dev/check_browser.py [--no-build] [--flows | --shots] [--name TEXT]... [--keep]
"""
from __future__ import annotations

import hashlib
import http.server
import importlib.util
import json
import os
import re
import sys
import threading
import urllib.parse
import uuid
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import check_actions as ca  # noqa: E402
import check_pages as cp  # noqa: E402

ARGS = sys.argv[1:]
NAMES = [ARGS[i + 1] for i, a in enumerate(ARGS) if a == "--name" and i + 1 < len(ARGS)]
VUPLOAD_BASE = ""

JS = r"""
import fs from "node:fs";
import { pathToFileURL } from "node:url";
const cfg = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const pw = await import(pathToFileURL(cfg.playwright).href);
const chromium = pw.chromium ?? pw.default?.chromium;
let browser = null;
async function launchBrowser() {
  return chromium.launch({ headless: true, args: ["--disable-gpu", "--font-render-hinting=none", "--force-color-profile=srgb", "--num-raster-threads=1", "--disable-partial-raster", "--disable-composited-antialiasing"], ...(cfg.chrome ? { executablePath: cfg.chrome } : {}) });
}
const SIZES = { phone: [390, 844], laptop: [1366, 768], wide: [1920, 1080] };

async function open(side, role, size = "laptop", theme = "light") {
  const base = cfg[side].base;
  const ctx = await browser.newContext({
    viewport: { width: SIZES[size][0], height: SIZES[size][1] }, colorScheme: theme, reducedMotion: "reduce",
    locale: "en-US", timezoneId: "America/Denver", extraHTTPHeaders: { "x-vtodo-now": String(cfg.nowSec) },
  });
  await ctx.addCookies([{ name: "sessionid", value: cfg[side].tokens[role], url: base }]);
  const page = await ctx.newPage();
  await page.clock.setFixedTime(cfg.nowSec * 1000);
  page.errors = [];
  page.on("pageerror", (e) => page.errors.push("pageerror: " + e.message));
  page.on("console", (m) => {
    if (m.type() !== "error") return;
    let text = m.text();
    if (text.startsWith("Failed to load resource")) {
      const stat = (text.match(/status of (\d+)/) || [])[1] || "";
      const url = (m.location()?.url || "").split(base).join("");
      text = `Failed to load resource: status of ${stat} ${url}`;
    }
    page.errors.push("console: " + text.split(base).join(""));
  });
  await page.addInitScript(() => document.addEventListener("securitypolicyviolation", (e) => console.error("CSP " + e.violatedDirective + " " + e.blockedURI)));
  page.base = base;
  page.ctx = ctx;
  page.on("dialog", (d) => d.accept());
  return page;
}

// Wait until the page has no request in flight and htmx has settled.
async function settle(page) {
  await page.waitForLoadState("networkidle");
  await page.waitForFunction(() => !document.querySelector(".htmx-request, .htmx-swapping, .htmx-settling"), null, { timeout: 15000 });
  await page.waitForTimeout(150);
}
async function go(page, path) {
  await page.goto(page.base + path, { waitUntil: "load", timeout: 60000 });
  await page.evaluate(() => document.fonts ? document.fonts.ready : null);
  await settle(page);
}
function require(cond, msg) { if (!cond) throw new Error(msg); }
async function acceptConfirm(page) {
  const btn = page.locator("#confirm-modal-confirm");
  await btn.waitFor({ state: "visible", timeout: 5000 });
  await btn.click();
}
async function waitPanel(page) {
  await page.waitForSelector(`${panel} .task-panel-header`, { timeout: 15000 });
  await settle(page);
}
async function waitFieldError(page) {
  await page.waitForSelector(`${panel} .field-help--danger`, { timeout: 15000 });
  await settle(page);
}
async function setEditor(page, selector, text) {
  const ta = page.locator(`${panel} ${selector}`);
  const ed = ta.locator("xpath=preceding-sibling::div[contains(@class,'editor-live')][1]//div[@contenteditable='true']");
  if (await ed.count()) {
    const e = ed.first();
    await e.click();
    await page.keyboard.press("Control+A");
    await page.keyboard.press("Backspace");
    await page.keyboard.insertText(text);
  } else {
    await ta.fill(text);
  }
}
async function submitPanel(page) {
  const btn = page.locator(`${panel} button[type="submit"][form="task-panel-create-form"], ${panel} button[type="submit"][form="task-panel-form"]`).first();
  await btn.click();
  await settle(page);
}
async function newTaskButton(page) {
  const btn = page.locator(".page-head .new-task-btn:visible, .bottombar [data-new-task]:visible, [data-new-task]:visible").first();
  await btn.click();
  await waitPanel(page);
}
async function triggerFieldError(page) {
  const sel = page.locator(`${panel} select[name="field_f12"]`).first();
  await sel.selectOption({ index: 1 });
  await page.evaluate(() => {
    const f = document.querySelector("#task-panel-create-form, #task-panel-form");
    if (f) f.noValidate = true;
  });
  await submitPanel(page);
  await waitFieldError(page);
}
const panel = "#task-panel-content";
async function openPanel(page, id) {
  await page.locator(`[data-task-id="${id}"] [data-opens-panel].task-title-btn:visible, [data-task-id="${id}"] [data-panel-task]:visible`).first().click();
  await page.waitForSelector(`${panel} .task-panel-header`, { timeout: 15000 });
  await settle(page);
}
const card = (id) => `.task-card[data-task-id="${id}"], .task-row[data-task-id="${id}"]`;

// What a person sees of the page, for comparing flows without pictures.
async function seen(page) {
  return page.evaluate(() => {
    const clean = (s) => (s || "").replace(/\s+/g, " ").trim();
    return [clean(document.querySelector("main")?.innerText), clean(document.querySelector("#task-panel-content")?.innerText), clean(document.querySelector("#toast")?.innerText), location.pathname + location.search];
  });
}

const FLOWS = {
  async "board-drag"(side) {
    const page = await open(side, "owner");
    await go(page, "/board/");
    const lanes = page.locator(".task-list");
    const first = lanes.nth(1).locator(".task-card[draggable]").first();
    const id = await first.getAttribute("data-task-id");
    require(!!id, "board drag: no draggable card in the second lane");
    const targetLaneId = await lanes.nth(2).getAttribute("id");
    let moves = 0;
    page.on("request", (req) => { if (req.url().includes(`/board/tasks/${id}/move/`)) moves++; });
    await first.dragTo(lanes.nth(2), { sourcePosition: { x: 20, y: 20 }, targetPosition: { x: 20, y: 20 } });
    await settle(page);
    await page.waitForFunction(({ taskId, laneId }) => {
      const c = document.querySelector(`.task-card[data-task-id="${taskId}"]`);
      return !!(c && c.closest(".task-list") && c.closest(".task-list").id === laneId);
    }, { taskId: id, laneId: targetLaneId }, { timeout: 8000 }).catch(() => {});
    const a = await seen(page);
    const info = await page.evaluate((taskId) => {
      const c = document.querySelector(`.task-card[data-task-id="${taskId}"]`);
      return {
        parent: c && c.closest(".task-list") ? c.closest(".task-list").id : "",
        lists: [...document.querySelectorAll(".task-list")].map((l) => l.id + ":" + l.querySelectorAll(".task-card").length),
      };
    }, id);
    require(info.parent === targetLaneId, `board drag: card ${id} did not move to lane ${targetLaneId} (moves=${moves} errs=${JSON.stringify(page.errors)}): ${JSON.stringify(info)}`);
    // Within one lane: the new order is saved.
    const lane = lanes.nth(1);
    const cards = lane.locator(".task-card[draggable]");
    require((await cards.count()) > 1, "board drag: need at least two cards in a lane to reorder");
    const firstBefore = await cards.nth(0).getAttribute("data-task-id");
    const secondBox = await cards.nth(1).boundingBox();
    await cards.nth(0).dragTo(cards.nth(1), { sourcePosition: { x: 20, y: 20 }, targetPosition: { x: 20, y: Math.max(5, Math.floor((secondBox?.height || 60) - 5)) } });
    await settle(page);
    await go(page, "/board/");
    const firstAfter = await lanes.nth(1).locator(".task-card[draggable]").nth(0).getAttribute("data-task-id");
    require(firstBefore !== firstAfter, "board drag: lane order did not change");
    return [page, [id, a, await seen(page)]];
  },
  async "list-bulk"(side) {
    const page = await open(side, "owner");
    await go(page, "/list/");
    const rows = page.locator(".task-row[data-task-id]");
    await rows.nth(0).click({ modifiers: ["Shift"], position: { x: 8, y: 8 } });
    await rows.nth(2).click({ modifiers: ["Shift"], position: { x: 8, y: 8 } });
    await page.waitForTimeout(150);
    const a = await seen(page);
    await page.locator('[data-bulk-action="status"]').selectOption({ index: 2 });
    await settle(page);
    return [page, [a, await seen(page)]];
  },
  async "list-bulk-move"(side) {
    const page = await open(side, "owner");
    await go(page, "/list/");
    const rows = page.locator(".task-row[data-task-id]");
    await rows.nth(1).click({ modifiers: ["Shift"], position: { x: 8, y: 8 } });
    await page.waitForTimeout(100);
    await page.locator('[data-bulk-action="move"], [data-bulk-action="project"]').first().selectOption({ index: 1 });
    await settle(page);
    return [page, [await seen(page)]];
  },
  async "comments"(side) {
    const page = await open(side, "owner");
    await go(page, "/board/");
    await openPanel(page, 111);
    await setEditor(page, 'textarea[name="body"]', "From the browser <b>not bold</b>\n\n- [ ] a box");
    await page.locator(`${panel} #task-comment-form [type="submit"]`).click();
    await settle(page);
    const commentsText = async () => {
      const loc = page.locator("#task-comments");
      return (await loc.count()) ? await loc.innerText() : "";
    };
    require((await commentsText()).includes("From the browser"), `comment was not created: ${JSON.stringify(await commentsText())}`);
    const a = await seen(page);
    const dels = page.locator(`${panel} [hx-post*="/comments/"][hx-post$="/delete/"]`);
    require((await dels.count()) > 0, "comment delete button not found");
    await dels.last().click({ force: true });
    await acceptConfirm(page);
    await settle(page);
    const after = await seen(page);
    require(!(await commentsText()).includes("From the browser"), `comment was not deleted: ${JSON.stringify(await commentsText())}`);
    return [page, [a, after]];
  },
  async "comments-file"(side) {
    // The page's own way: pick a file; sending the comment asks the start address, sends the file
    // to the (fake) vUpload, and the comment's own address finishes it.
    const asked = [];
    const page = await open(side, "owner");
    page.on("response", (r) => { if (r.request().method() !== "GET") asked.push(`${r.request().method()} ${new URL(r.url()).pathname.replace(/[0-9a-f-]{36}/, "<id>")} ${r.status()}`); });
    await go(page, "/board/");
    await openPanel(page, 111);
    const file = (name, text) => ({ name, mimeType: "text/plain", buffer: Buffer.from(text) });
    const pick = page.locator(`${panel} input[data-comment-file-input]`);
    require((await pick.count()) === 1, "comment file input is absent");
    await pick.setInputFiles(file("browser-note.txt", "hello from the browser\n"));
    await settle(page);
    await setEditor(page, 'textarea[name="body"]', "Comment with a new file");
    const a = await seen(page);
    require(a[1].includes("browser-note.txt"), "comment file was not selected");
    await page.locator(`${panel} #task-comment-form [type="submit"]`).click();
    await page.waitForFunction(() => document.getElementById("task-comments")?.innerText.includes("browser-note.txt"), null, { timeout: 15000 }).catch(() => {});
    await settle(page);
    const b = await seen(page);
    const ctext = async () => {
      const loc = page.locator("#task-comments");
      return (await loc.count()) ? await loc.innerText() : "";
    };
    require((await ctext()).includes("Comment with a new file"), `comment with file was not created: errors=${JSON.stringify(page.errors).slice(0, 1200)}`);
    require((await ctext()).includes("browser-note.txt"), `uploaded comment file is not shown: ${JSON.stringify(await ctext())}`);
    const dels = page.locator(`${panel} [hx-post*="/comments/"][hx-post$="/delete/"]`);
    require((await dels.count()) > 0, "comment-with-file delete button not found");
    await dels.last().click({ force: true });
    await acceptConfirm(page);
    await settle(page);
    const after = await seen(page);
    require(!(await ctext()).includes("Comment with a new file"), `comment with file was not deleted: ${JSON.stringify(await ctext())}`);
    // A file on the task itself: start, the upload, and the finish address.
    await page.locator(`${panel} input[data-attachment-input]`).setInputFiles(file("task-note.txt", "a file on the task\n"));
    await page.waitForFunction((sel) => document.querySelector(sel)?.innerText.includes("task-note.txt"), panel, { timeout: 15000 });
    await settle(page);
    const added = await seen(page);
    for (const want of ["POST /tasks/111/attachments/start/ 201", "PUT /bucket/<id> 200", "POST /tasks/111/attachments/finish/ 200", "POST /board/tasks/111/comments/ 200"])
      require(asked.includes(want), `${want} wasn't asked: ${JSON.stringify(asked)}`);
    require(asked.filter((x) => x.includes("/start/")).length === 2, `two starts: ${JSON.stringify(asked)}`);
    return [page, [a, b, after, added, asked]];
  },
  async "dependencies"(side) {
    const page = await open(side, "owner");
    await go(page, "/board/");
    await openPanel(page, 111);
    const field = page.locator(`${panel} input[name="task"]`).first();
    await field.fill("nothing like this", { force: true });
    await page.locator(`${panel} .dependency-form button[type="submit"]`).click();
    await settle(page);
    const a = await seen(page);
    const again = page.locator(`${panel} input[name="task"]`).first();
    await again.fill("#104", { force: true });
    await page.locator(`${panel} .dependency-form button[type="submit"]`).click();
    await settle(page);
    const b = await seen(page);
    const remove = page.locator(`${panel} button[title="Remove link to #104"]`);
    require((await remove.count()) > 0, "dependency link was not added");
    await remove.first().click({ force: true });
    await settle(page);
    const after = await seen(page);
    require((await page.locator(`${panel} button[title="Remove link to #104"]`).count()) === 0, "dependency link was not removed");
    return [page, [a, b, after]];
  },
  async "keyboard"(side) {
    const page = await open(side, "owner");
    await go(page, "/board/");
    const initial = await seen(page);
    await page.keyboard.press("f");
    await page.waitForSelector("[data-filter-menu].open");
    await page.keyboard.type("week");
    await page.keyboard.press("Enter");
    await settle(page);
    const a = await seen(page);
    require(JSON.stringify(a) !== JSON.stringify(initial), "keyboard: Filter search for week did not change the tasks");
    await page.keyboard.press("Escape");
    await page.locator("body").click({ position: { x: 600, y: 700 } });
    await page.keyboard.press("v");
    await page.waitForURL(/\/list\//);
    await settle(page);
    const b = await seen(page);
    await page.keyboard.press("/");
    await page.waitForSelector("[data-filter-menu].open");
    await page.keyboard.press("ArrowDown");
    const focused = await page.evaluate(() => {
      const a = document.activeElement;
      return !!(a && a.matches && a.matches("[data-menu-open], [data-menu-option], [data-filter-search]"));
    });
    require(focused, "keyboard: ArrowDown from Filter did not move focus to a menu item");
    await page.keyboard.press("Enter");
    await page.waitForTimeout(200);
    await page.keyboard.press("Escape");
    await page.keyboard.press("Escape");
    await settle(page);
    return [page, [a, b, await seen(page)]];
  },
  async "two-people"(side) {
    const one = await open(side, "owner");
    const two = await open(side, "member");
    for (const page of [one, two]) {
      await go(page, "/board/");
      await openPanel(page, 111);
      await page.locator(`${panel} [hx-get$="/panel/edit/"]`).first().click();
      await settle(page);
    }
    await one.locator(`${panel} [name="title"]`).fill("Owner saved first");
    await setEditor(two, '[name="notes"]', "member notes, older title");
    for (const page of [one, two]) { await submitPanel(page); }
    await go(one, "/board/");
    one.errors.push(...two.errors);
    const out = [await seen(one), (await seen(two))[1]];
    await two.ctx.close();
    return [one, out];
  },
  async "lost-answer"(side) {
    const page = await open(side, "owner");
    await go(page, "/board/");
    // The server gets the move and answers; the answer never arrives.
    let sent = 0;
    const lanes = page.locator(".task-list");
    const first = lanes.nth(1).locator(".task-card[draggable]").first();
    const id = await first.getAttribute("data-task-id");
    require(!!id, "lost-answer: no draggable card");
    await page.route("**/board/tasks/*/move/", async (route) => { if (route.request().url().includes(`/board/tasks/${id}/move/`)) sent++; await route.fetch(); await route.abort("connectionreset"); });
    await first.dragTo(lanes.nth(2), { sourcePosition: { x: 20, y: 20 }, targetPosition: { x: 20, y: 20 } });
    await settle(page);
    require(sent === 1, `lost-answer: expected one move request for ${id}, saw ${sent}`);
    const a = await seen(page);
    await page.unroute("**/board/tasks/*/move/");
    let retried = 0;
    await page.route("**/board/tasks/*/move/", async (route) => { if (route.request().url().includes(`/board/tasks/${id}/move/`)) retried++; await route.continue(); });
    // The person tries again: the move is already made, so nothing happens twice.
    await page.locator(`.task-card[data-task-id="${id}"]`).dragTo(lanes.nth(2), { sourcePosition: { x: 20, y: 20 }, targetPosition: { x: 20, y: 20 } });
    await settle(page);
    require(retried >= 1, "lost-answer: the retry drag sent no move request");
    await page.unroute("**/board/tasks/*/move/");
    await go(page, "/board/");
    page.errors = page.errors.filter((e) => !e.includes("ERR_CONNECTION_RESET") && !e.includes("htmx:sendError") && !e.startsWith("console: Failed to load resource: status of  ") && e !== "console: htmx:afterRequest" && e !== "pageerror: undefined");
    return [page, [id, a, await seen(page)]];
  },
  async "mywork"(side) {
    const page = await open(side, "owner");
    await go(page, "/my-work/");
    await page.locator(`.task-row[data-task-id="412"] .task-row-check`).click();
    await settle(page);
    const a = await seen(page);
    await page.locator("[data-lazy-group='later'] summary").click();
    await settle(page);
    await page.locator("[data-lazy-group='later'] .lazy-more button").click();
    await settle(page);
    const b = await seen(page);
    await openPanel(page, 400);
    await page.locator(`${panel} [hx-get$="/panel/edit/"]`).first().click();
    await settle(page);
    await page.locator(`${panel} [name="due_date"]`).fill("2026-11-05");
    await submitPanel(page);
    const c = await seen(page);
    await page.locator("[data-new-task]:visible").first().click();
    await waitPanel(page);
    await page.locator(`${panel} [name="title"]`).fill("Made on My work");
    await submitPanel(page);
    const d = await seen(page);
    require((d[0] + " " + d[1]).includes("Made on My work"), "task made on My work is not shown");
    return [page, [a, b, c, d]];
  },
  async "calendar-drag"(side) {
    const page = await open(side, "owner");
    await page.setViewportSize({ width: 1366, height: 3000 });
    await go(page, "/calendar/?year=2026&month=11&everyone=1");
    const day = (d) => page.locator(`.calendar-day-tasks[data-date="${d}"]`);
    const resched = [];
    await page.evaluate(() => { window.__dragstart = 0; window.__drop = 0; document.addEventListener("dragstart", () => { window.__dragstart++; }); document.addEventListener("drop", () => { window.__drop++; }); });
    page.on("request", (req) => { if (req.url().includes("/reschedule/")) resched.push(req.url()); });
    const out = [];
    await page.locator(`.calendar-grid-wrap .task-card[data-task-id="106"]:visible`).first().dragTo(day("2026-11-17"));
    await settle(page);
    await page.waitForFunction(() => !!document.querySelector('.calendar-day-tasks[data-date="2026-11-17"] .task-card[data-task-id="106"]'), null, { timeout: 8000 }).catch(() => {});
    require((await day("2026-11-17").locator('.task-card[data-task-id="106"]:visible').count()) > 0, "calendar drag: task 106 did not move to the 17th");
    require(resched.length === 1, `calendar drag: expected one reschedule, saw ${resched.length}`);
    out.push(await seen(page));
    await page.locator("[data-lazy-group='undated'] summary").click();
    await settle(page);
    const undatedFirst = page.locator(`[data-lazy-group='undated'] .task-row[draggable]`).first();
    const movedId = await undatedFirst.getAttribute("data-task-id");
    require(!!movedId, "calendar drag: no undated task row");
    await undatedFirst.dragTo(day("2026-11-18"));
    await settle(page);
    await page.waitForFunction((taskId) => !!document.querySelector(`.calendar-day-tasks[data-date="2026-11-18"] .task-card[data-task-id="${taskId}"]`), movedId, { timeout: 8000 }).catch(() => {});
    const dragEvents = await page.evaluate(() => [window.__dragstart, window.__drop]);
    require((await day("2026-11-18").locator(`.task-card[data-task-id="${movedId}"]`).count()) > 0, `calendar drag: undated task ${movedId} did not move to the 18th (resched=${resched.length} events=${JSON.stringify(dragEvents)})`);
    require(resched.length === 2, `calendar drag: expected two reschedules, saw ${resched.length}`);
    out.push(await seen(page));
    await page.locator(`.calendar-grid-wrap .task-card[data-task-id="106"]:visible`).first().dragTo(page.locator("[data-lazy-group='undated'] summary"));
    await settle(page);
    await page.waitForFunction(() => !document.querySelector('.calendar-grid-wrap .task-card[data-task-id="106"]'), null, { timeout: 8000 }).catch(() => {});
    require((await page.locator('.calendar-grid-wrap .task-card[data-task-id="106"]').count()) === 0, "calendar drag: task 106 was not moved to undated");
    require(resched.length === 3, `calendar drag: expected three reschedules, saw ${resched.length}`);
    out.push(await seen(page));
    // Onto the day it is already on: nothing is sent.
    await day("2026-11-18").locator(`.task-card[data-task-id="${movedId}"]:visible`).first().dragTo(day("2026-11-18"));
    await settle(page);
    require(resched.length === 3, `calendar drag: dropping on the same day sent a request (${resched.length})`);
    out.push(await seen(page));
    return [page, out];
  },
  async "calendar-panel"(side) {
    const page = await open(side, "owner");
    await go(page, "/calendar/?year=2026&month=11");
    const out = [];
    await openPanel(page, 106);
    await page.locator(`${panel} [hx-get$="/panel/edit/"]`).first().click();
    await settle(page);
    await page.locator(`${panel} [name="due_date"]`).fill("2026-11-19");
    await submitPanel(page);
    require((await page.locator('.calendar-day-tasks[data-date="2026-11-19"] .task-card[data-task-id="106"]').count()) > 0, "calendar panel: edited task did not move to the 19th");
    out.push(await seen(page));
    await page.keyboard.press("Escape");
    await page.waitForTimeout(200);
    await page.locator('.calendar-day-add[data-due-date="2026-11-20"]').click({ force: true });
    await waitPanel(page);
    await page.locator(`${panel} [name="title"]`).fill("Made on the Calendar");
    await submitPanel(page);
    require((await page.locator('.calendar-day-tasks[data-date="2026-11-20"] .task-card').filter({ hasText: "Made on the Calendar" }).count()) > 0, "calendar panel: new task is not on the 20th");
    out.push(await seen(page));
    await page.keyboard.press("Escape");
    await page.waitForTimeout(200);
    await openPanel(page, 106);
    await page.locator(`${panel} [hx-post$="/delete/"]`).first().click({ force: true });
    await acceptConfirm(page);
    await settle(page);
    require((await page.locator('.calendar-grid-wrap .task-card[data-task-id="106"]').count()) === 0, "calendar panel: task 106 was not deleted");
    out.push(await seen(page));
    await page.locator('a[aria-label="Next month"]').click();
    await settle(page);
    require(/month=12/.test(page.url()), "calendar panel: next month did not navigate");
    out.push(await seen(page));
    await page.locator("#calendar-scope").selectOption("ws:10");
    await settle(page);
    require(/scope=ws(%3A|:)10/.test(page.url()), "calendar panel: scope did not navigate");
    out.push(await seen(page));
    await page.locator('input[name="everyone"]').check();
    await settle(page);
    require(/everyone=1/.test(page.url()), "calendar panel: everyone did not navigate");
    out.push(await seen(page));
    return [page, out];
  },
};

// Each state: (page, size) => Promise, run one after another in one tab per screen and theme.
const SHOTS = {
  async "board-panel"(p) { await go(p, "/board/"); await openPanel(p, 111); },
  async "board-panel-edit"(p) { await go(p, "/board/"); await openPanel(p, 111); await p.locator(`${panel} [hx-get$="/panel/edit/"]`).first().click(); await waitPanel(p); },
  async "board-create"(p) { await go(p, "/board/"); await newTaskButton(p); },
  async "board-create-error"(p) {
    await go(p, "/board/"); await newTaskButton(p);
    await p.locator(`${panel} [name="title"]`).fill("Needs a reason"); await triggerFieldError(p);
  },
  async "board-edit-error"(p) {
    await go(p, "/board/"); await openPanel(p, 111); await p.locator(`${panel} [hx-get$="/panel/edit/"]`).first().click(); await waitPanel(p);
    await p.locator(`${panel} [name="title"]`).fill("Needs a reason"); await triggerFieldError(p);
  },
  async "dependency-error"(p) {
    await go(p, "/board/"); await openPanel(p, 111);
    const f = p.locator(`${panel} input[name="task"]`).first();
    await f.fill("nothing like this", { force: true }); await p.locator(`${panel} .dependency-form button[type="submit"]`).click(); await waitFieldError(p);
  },
  async "filter-menu"(p) { await go(p, "/board/"); await p.locator("[data-filter-trigger]").click(); await p.waitForSelector("[data-filter-menu].open"); },
  async "filter-pane"(p) { await go(p, "/board/"); await p.locator("[data-filter-trigger]").click(); await p.locator("[data-menu-open]").first().click(); },
  async "display-menu"(p) { await go(p, "/list/"); await p.locator('button[aria-label="Display"]').click(); await p.waitForSelector(".display-popover.open"); },
  async "list-selecting"(p, size) {
    await go(p, "/list/"); await p.locator('button[aria-label="Display"]').click(); await p.locator("[data-select-start]").click();
    await p.locator(".task-row[data-task-id]").first().click({ position: { x: 8, y: 8 } }); await p.waitForTimeout(150);
    require((await p.locator("#task-list-content .task-row-select:checked").count()) > 0, "list-selecting: no row was selected");
  },
  async "mywork"(p) { await go(p, "/my-work/"); },
  async "mywork-later"(p) {
    await go(p, "/my-work/"); await p.locator("[data-lazy-group='later'] summary").click(); await settle(p);
    await p.waitForSelector("[data-lazy-group='later'] .task-row", { timeout: 8000 });
    await p.locator("[data-lazy-group='later']").scrollIntoViewIfNeeded();
  },
  async "mywork-panel"(p) { await go(p, "/my-work/"); await openPanel(p, 400); },
  async "mywork-create"(p) { await go(p, "/my-work/"); await newTaskButton(p); },
  async "calendar"(p) { await go(p, "/calendar/?year=2026&month=11"); },
  async "calendar-everyone"(p) { await go(p, "/calendar/?year=2026&month=11&everyone=1"); },
  async "calendar-more"(p, size) {
    await go(p, "/calendar/?year=2026&month=11");
    if (size !== "phone") await p.locator(".calendar-day-more").first().click();
  },
  async "calendar-undated"(p) {
    await go(p, "/calendar/?year=2026&month=11"); await p.locator("[data-lazy-group='undated'] summary").click(); await settle(p);
    await p.waitForSelector("[data-lazy-group='undated'] .task-row", { timeout: 8000 });
    await p.locator("[data-lazy-group='undated']").scrollIntoViewIfNeeded();
  },
  async "calendar-panel"(p) {
    await go(p, "/calendar/?year=2026&month=11");
    await p.locator('[data-panel-task="106"]:visible').first().click(); await waitPanel(p);
  },
  async "calendar-create"(p, size) {
    await go(p, "/calendar/?year=2026&month=11");
    if (size === "phone") await p.locator("[data-new-task]:visible").first().click();
    else await p.locator('.calendar-day-add[data-due-date="2026-11-20"]').click({ force: true });
    await waitPanel(p);
  },
  async "calendar-create-error"(p) {
    await go(p, "/calendar/?year=2026&month=11"); await newTaskButton(p);
    await p.locator(`${panel} [name="title"]`).fill("Needs a reason"); await triggerFieldError(p);
  },
  async "calendar-empty"(p) { await go(p, "/calendar/?year=2019&month=4"); },
};

const out = {};
async function side(name) {
  if (cfg.kind === "flow") {
    browser = await launchBrowser();
    try {
      const [page, seenList] = await FLOWS[cfg.name](name);
      const errors = page.errors;
      await page.ctx.close();
      return { errors, seen: seenList };
    } catch (e) { return { errors: [], seen: [], failed: String(e.message || e).slice(0, 600) }; }
    finally { try { await browser.close(); } catch (e) {} }
  }
  if (cfg.kind === "leaks") {
    const rows = [];
    const errors = [];
    const roles = ["owner", "member", "viewer", "outsider", "agent"];
    const paths = ["/board/", "/list/", "/my-work/", "/my-work/later/", "/calendar/?year=2026&month=11&everyone=1", "/calendar/undated/?everyone=1",
      // Where the seed's device, OAuth app and waitlist markers do belong.
      "/settings/", "/admin-panel/"];
    browser = await launchBrowser();
    try {
      for (const role of roles) for (const path of paths) {
        if (path === "/admin-panel/" && role !== "owner") continue; // a 403, checked in check_t22
        try {
          const page = await open(name, role);
          await go(page, path);
          rows.push({ role, path, html: await page.content() });
          errors.push(...page.errors.map((e) => `${role} ${path}: ${e}`));
          await page.ctx.close();
        } catch (e) { errors.push(`${role} ${path}: ${String(e.message || e).split("\n")[0].slice(0, 200)}`); }
      }
    } finally { try { await browser.close(); } catch (e) {} }
    return { rows, errors };
  }
  const result = { errors: [], failed: "", shots: [] };
  for (const size of Object.keys(SIZES)) for (const theme of ["light", "dark"]) {
    for (const [state, steps] of Object.entries(SHOTS)) {
      if (cfg.names.length && !cfg.names.some((n) => state.includes(n))) continue;
      browser = await launchBrowser();
      const page = await open(name, "owner", size, theme);
      page.setDefaultTimeout(8000);
      const key = `${state}-${size}-${theme}`;
      const before = page.errors.length;
      try {
        await steps(page, size);
        await page.evaluate(() => {
          if (document.activeElement) document.activeElement.blur();
          if (!document.getElementById("__shot_no_motion")) {
            const st = document.createElement("style");
            st.id = "__shot_no_motion";
            st.textContent = "*,*::before,*::after{transition:none!important;animation:none!important}";
            document.head.appendChild(st);
          }
        });
        await page.mouse.move(0, 0);
        await page.waitForTimeout(450);
        await page.screenshot({ path: `${cfg.out}/${name}-${key}.png`, animations: "disabled", caret: "hide" });
        if (cfg.debugRects) {
          const rects = await page.evaluate(() => [...document.querySelectorAll("*")].map((el) => {
            const r = el.getBoundingClientRect();
            const cs = getComputedStyle(el);
            return [el.tagName, el.id, String(el.className || "").slice(0, 80), Math.round(r.x * 100) / 100, Math.round(r.y * 100) / 100, Math.round(r.width * 100) / 100, Math.round(r.height * 100) / 100, cs.color, cs.backgroundColor, cs.borderTopLeftRadius];
          }));
          fs.writeFileSync(`/tmp/opencode/rects_${name}_${key}.json`, JSON.stringify(rects));
        }
        result.shots.push(key);
      } catch (e) { result.failed += `${key}: ${String(e.message || e).split("\n")[0].slice(0, 200)}\n`; }
      for (const err of page.errors.slice(before)) result.errors.push(`${state}: ${err}`);
      try { await page.ctx.close(); } catch (e) {}
      try { await browser.close(); } catch (e) {}
    }
  }
  return result;
}
try {
  out.django = await side("django");
  out.worker = await side("worker");
} finally {
  try { if (browser) await browser.close(); } catch (e) {}
}
fs.writeFileSync(cfg.result, JSON.stringify(out));
"""

FLOW_NAMES = [
    "board-drag", "list-bulk", "list-bulk-move", "comments", "comments-file", "dependencies", "keyboard",
    "two-people", "lost-answer", "mywork", "calendar-drag", "calendar-panel",
]


def browser_checks(servers, helper, meta):
    problems = []
    pw_path = next((p for p in cp.PLAYWRIGHT_CANDIDATES if p and os.path.exists(p)), "")
    if not pw_path:
        return ["playwright module not found"]
    chrome = next((p for p in cp.CHROME_CANDIDATES if p and os.path.exists(p)), "")
    shots = ca.WORK / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    script = ca.WORK / "browser.mjs"
    script.write_text(JS)

    schema = helper.call({"cmd": "meta"})
    json_cols = {tuple(x) for x in schema["json_cols"]}
    schema["temp_cols_set"] = {tuple(x) for x in schema["temp_cols"]}
    spec = importlib.util.spec_from_file_location("vtodo_move_export", os.path.join(ca.ROOT, "move", "export.py"))
    move_export = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(move_export)

    def run(kind, name):
        cfg = {
            "playwright": pw_path, "chrome": chrome, "nowSec": ca.FIXED_SEC, "kind": kind, "name": name,
            "names": NAMES, "out": str(shots), "result": str(ca.WORK / "result.json"), "vuploadBase": VUPLOAD_BASE,
            "debugRects": os.environ.get("VTODO_DEBUG_RECTS") == "1",
            "django": {"base": f"http://127.0.0.1:{servers.django_port}", "tokens": {r: s["django"] for r, s in meta["sessions"].items()}},
            "worker": {"base": f"http://127.0.0.1:{servers.worker_port}", "tokens": {r: s["port"] for r, s in meta["sessions"].items()}},
        }
        (ca.WORK / "cfg.json").write_text(json.dumps(cfg))
        Path(cfg["result"]).unlink(missing_ok=True)
        r = cp.run(["node", str(script), str(ca.WORK / "cfg.json")], cwd=ca.ROOT, timeout=1500)
        if r.returncode or not Path(cfg["result"]).exists():
            raise RuntimeError(f"browser script failed ({r.returncode}): {(r.stderr or '')[-1500:]}")
        return json.loads(Path(cfg["result"]).read_text())

    def reset():
        helper.call({"cmd": "reset"})
        ca.restore_worker(servers.worker_port)

    def allowed_console(err):
        if "status of 422" in err or "Response Status Error Code 422" in err:
            return True
        if re.search(r"Failed to load resource: status of 404 /favicon\.ico$", err):
            return True
        return False

    def console(name, django, worker):
        found = []
        if sorted(django) != sorted(worker):
            found.append(f"{name}: console differs django={django[:4]} worker={worker[:4]}")
        odd = [e for e in worker if not allowed_console(e)]
        if odd:
            found.append(f"{name}: worker console errors {odd[:4]}")
        csp = [e for e in list(django) + list(worker) if "CSP " in e]
        if csp:
            found.append(f"{name}: CSP errors {csp[:4]}")
        return found

    if "--shots" not in ARGS:
        for name in FLOW_NAMES:
            if NAMES and not any(n in name for n in NAMES):
                continue
            reset()
            res = run("flow", name)
            d, w = res["django"], res["worker"]
            probs = []
            for side, r in (("django", d), ("worker", w)):
                if r.get("failed"):
                    probs.append(f"{name}: {side} flow failed: {r['failed']}")
            probs += console(name, d["errors"], w["errors"])
            if d["seen"] != w["seen"]:
                for i, (a, b) in enumerate(zip(d["seen"], w["seen"])):
                    if a != b:
                        a, b = json.dumps(a), json.dumps(b)
                        at = max(0, next((k for k in range(min(len(a), len(b))) if a[k] != b[k]), 0) - 150)
                        probs.append(f"{name}: step {i} shows differently\n      django={a[at:at + 700]}\n      worker={b[at:at + 700]}")
                        break
            dd = helper.call({"cmd": "dump"})
            wd = ca.dump_worker(servers.worker_port)
            probs += [f"{name}: {p}" for p in ca.compare_sessions(dd, wd, meta)]
            probs += [f"{name}: {p}" for p in ca.compare_tables(dd, wd, schema, move_export, json_cols)][:6]
            ca.log(f"{'PASS' if not probs else 'FAIL'} flow {name}")
            for p in probs:
                ca.log("    " + p[:1500])
            problems += probs

    if "--flows" not in ARGS:
        res = run("leaks", "")
        d, w = res["django"], res["worker"]
        probs = []
        markers = meta.get("markers", [])
        allowed_by_marker = {m["word"]: set(m["allowed"]) for m in markers}
        leak_checks = 0
        for side, r in (("django", d), ("worker", w)):
            if r.get("failed"):
                probs.append(f"leaks: {side} failed: {r['failed'][:500]}")
            for e in r.get("errors", []):
                if e.endswith("Failed to load resource: status of 404 /favicon.ico"):
                    continue
                probs.append(f"leaks: {side} console/page error: {e[:300]}")
            for row in r.get("rows", []):
                for word, allowed in allowed_by_marker.items():
                    if row["role"] in allowed:
                        continue
                    leak_checks += 1
                    if word in row["html"]:
                        probs.append(f"leaks: marker {word} leaked to {side} {row['role']} on {row['path']}")
        for m in markers:
            if not m["allowed"]:
                continue
            for side, r in (("django", d), ("worker", w)):
                seen_m = any(
                    m["word"] in row["html"]
                    for row in r.get("rows", [])
                    if row["role"] in m["allowed"]
                )
                if not seen_m:
                    probs.append(f"leaks: marker sanity {m['word']} not visible to allowed roles in {side} browser pages")
        dset = {(row["role"], row["path"]) for row in d.get("rows", [])}
        wset = {(row["role"], row["path"]) for row in w.get("rows", [])}
        if dset != wset:
            probs.append(f"leaks: pages reached differ django={sorted(dset - wset)[:3]} worker={sorted(wset - dset)[:3]}")
        ca.log(f"{'PASS' if not probs else 'FAIL'} leaks: {len(markers)} markers checked in {leak_checks} browser page DOMs")
        for p in probs[:30]:
            ca.log("    " + p)
        problems += probs

    if "--flows" not in ARGS:
        reset()
        res = run("shots", "")
        d, w = res["django"], res["worker"]
        probs = []
        for side, r in (("django", d), ("worker", w)):
            if r.get("failed"):
                probs.append(f"shots: {side} could not reach:\n{r['failed'][:2000]}")
        probs += console("shots", d["errors"], w["errors"])
        same = 0
        for key in sorted(set(d["shots"]) | set(w["shots"])):
            op, wp = shots / f"django-{key}.png", shots / f"worker-{key}.png"
            if not op.exists() or not wp.exists():
                probs.append(f"shot {key}: missing on one side")
                continue
            got = cp.compare_png(op, wp)
            if got.get("error"):
                probs.append(f"shot {key}: {got['error']}")
            elif got["pixels"] and (got["max_delta"] > 2 or got["pixels"] > 16):
                probs.append(f"shot {key}: {got['pixels']} pixels differ, bbox={got['bbox']} max_delta={got['max_delta']}")
            else:
                same += 1
        ca.log(f"{'PASS' if not probs else 'FAIL'} screenshots: {same} of {len(set(d['shots']) | set(w['shots']))} pairs the same")
        for p in probs[:60]:
            ca.log("    " + p)
        problems += probs
    return problems


def start_fake_vupload():
    files = {}
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass
        def _json(self, code, obj):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.send_header("access-control-allow-origin", "*")
            self.end_headers()
            self.wfile.write(data)
        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("access-control-allow-origin", "*")
            self.send_header("access-control-allow-methods", "GET, POST, PUT, DELETE, OPTIONS")
            self.send_header("access-control-allow-headers", "content-type, authorization, x-vtodo-now, x-vtodo-now-iso")
            self.send_header("content-length", "0")
            self.end_headers()
        def do_POST(self):
            n = int(self.headers.get("content-length", "0") or "0")
            raw = self.rfile.read(n) if n else b""
            if self.path == "/v1/uploads":
                try:
                    body = json.loads(raw or b"{}")
                except Exception:
                    body = {}
                key = f"{body.get('owner', '')}/{body.get('filename', 'x.txt')}/{body.get('size', 0)}"
                fid = str(uuid.uuid5(uuid.NAMESPACE_URL, "vtodo-browser-vupload:" + key))
                f = {"id": fid, "owner": body.get("owner", ""), "filename": body.get("filename", "x.txt"), "content_type": body.get("content_type", "text/plain"), "size": int(body.get("size") or 0), "status": "pending"}
                files[fid] = f
                self._json(201, {"file": f, "upload_url": f"{self.server.base}/bucket/{fid}", "upload_method": "PUT", "upload_headers": {"Content-Type": f["content_type"]}, "expires_at": "2030-01-01T00:00:00Z"})
                return
            if self.path.startswith("/v1/files/") and self.path.endswith("/complete"):
                fid = self.path[len("/v1/files/"):-len("/complete")]
                f = files.get(fid)
                if not f:
                    self._json(404, {"error": {"code": "not_found", "message": "no such file"}})
                    return
                f["status"] = "ready"
                self._json(200, f)
                return
            self._json(404, {"error": {"code": "not_found", "message": "no such endpoint"}})
        def do_GET(self):
            if self.path.startswith("/v1/files/") and self.path.endswith("/url"):
                fid = self.path[len("/v1/files/"):-len("/url")]
                f = files.get(fid)
                if not f:
                    self._json(404, {"error": {"code": "not_found", "message": "no such file"}})
                    return
                self._json(200, {"url": f"{self.server.base}/bucket/{fid}", "expires_at": "2030-01-01T00:00:00Z"})
                return
            if self.path.startswith("/v1/files/"):
                fid = self.path[len("/v1/files/"):]
                f = files.get(fid)
                if not f:
                    self._json(404, {"error": {"code": "not_found", "message": "no such file"}})
                    return
                self._json(200, f)
                return
            self._json(404, {"error": {"code": "not_found", "message": "no such endpoint"}})
        def do_PUT(self):
            n = int(self.headers.get("content-length", "0") or "0")
            if n:
                self.rfile.read(n)
            self.send_response(200)
            self.send_header("content-length", "0")
            self.send_header("access-control-allow-origin", "*")
            self.end_headers()
        def do_DELETE(self):
            if self.path.startswith("/v1/files/"):
                fid = self.path[len("/v1/files/"):]
                files.pop(fid, None)
                self._json(200, {"deleted": True})
                return
            self._json(404, {"error": {"code": "not_found", "message": "no such endpoint"}})
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    srv.base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv


def main():
    ca.CASES = []
    ca.EXTRA_SEEDS = [os.path.join(HERE, "seed_t20.py")]
    ca.WORK = Path(os.environ.get("VTODO_CHECK_WORK", f"{os.environ.get('VTODO_TMP', '/tmp/opencode')}/vtodo-browser-check"))
    ca.PG_PREFIX = "vtodo-browser-pg"
    ca.run_extra_checks = browser_checks
    sys.argv = [sys.argv[0], "--extra"] + [a for a in ARGS if a in ("--no-build", "--keep")]
    global VUPLOAD_BASE
    fake = start_fake_vupload()
    VUPLOAD_BASE = fake.base
    keys = {
        "VUPLOAD_URL": fake.base, "VUPLOAD_APP_KEY": "dev-vupload-key",
        "VUPLOAD_UPLOAD_ORIGIN": fake.base,
        "VTODO_CHECK_VUPLOAD_URL": "https://vupload.internal",
        "VTODO_CHECK_VUPLOAD_KEY": "dev-vupload-key",
        "VTODO_CHECK_VUPLOAD_FAKE_URL": fake.base,
        "VTODO_CHECK_VUPLOAD_ORIGIN": fake.base,
    }
    old = {k: os.environ.get(k) for k in keys}
    os.environ.update(keys)
    try:
        return ca.main()
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        try:
            fake.shutdown()
            fake.server_close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
