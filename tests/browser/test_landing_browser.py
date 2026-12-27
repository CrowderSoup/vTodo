"""The landing page: the task card in the hero works, the theme button works,
and nothing on the page is blocked by the Content Security Policy."""

import pytest
from playwright.sync_api import expect


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_landing_page(page, transactional_db, width):
    problems = []
    page.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.set_viewport_size({"width": width, "height": 844})
    page.goto("/")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    demo = page.locator("[data-demo]")
    chip = demo.locator("[data-blocked]")
    expect(chip).to_be_visible()
    for name in ("Defeat the Nag", "Defeat the Upseller", "Defeat the Bloat"):
        demo.get_by_label(name).check()
    expect(chip).to_be_hidden()
    expect(demo).to_contain_text("Now go rescue Azure")
    demo.get_by_label("Rescue Azure").check()
    expect(demo).to_contain_text("Clean up")
    demo.get_by_label("Defeat the Bloat").uncheck()
    expect(chip).to_be_visible()

    page.get_by_role("button", name="Theme: Auto").click()
    page.get_by_role("button", name="Theme: Light").click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    assert not problems


def test_a_mistake_in_the_form_is_shown_where_you_land(page, transactional_db):
    page.goto("/")
    form = page.locator("form.join").first
    form.evaluate("form => { form.noValidate = true }")
    form.get_by_label("Email").fill("nope")
    form.get_by_role("button", name="Join the waitlist").click()
    error = page.get_by_text("Enter a valid email address.")
    expect(error).to_be_in_viewport()
