from pathlib import Path


CSS_PATH = Path(__file__).resolve().parents[3] / "static" / "app.css"


def test_inline_task_edit_form_stacks_two_column_fields():
    css = CSS_PATH.read_text()

    assert (
        ".task-card--editing .form-grid--two {\n"
        "  grid-template-columns: 1fr;\n"
        "}\n"
    ) in css


def test_mobile_two_column_form_grid_stacks_fields():
    css = CSS_PATH.read_text()

    assert "@media (max-width: 640px)" in css
    assert (
        "  .form-grid--two {\n"
        "    grid-template-columns: 1fr;\n"
        "  }\n"
    ) in css


def test_sidebar_becomes_the_browse_sheet_on_narrow_screens():
    """Below 900px (vSuite's frame breakpoint) the sidebar is a sheet from the
    bottom, opened from the floating bar's Browse, instead of taking a column
    of a phone's width. The bar only shows there."""
    css = CSS_PATH.read_text()

    assert "@media (max-width: 899.98px)" in css
    assert "transform: translateY(104%);" in css
    assert "html.sidebar-open .sidebar {\n    transform: none;" in css
    assert ".sidebar-scrim,\n.bottombar,\n.sheet-handle {\n  display: none;\n}" in css
    assert "  html.sidebar-open .bottombar,\n  body.panel-open .bottombar,\n  html.is-selecting body.page-list .bottombar {\n    display: none;" in css


def test_page_tools_space_their_buttons():
    """List | Board, search, Filter, Display and ⋯ sit side by side in the
    view bar; without a gap they butt right up against each other."""
    css = CSS_PATH.read_text()

    assert (
        ".view-bar {\n"
        "  display: flex;\n"
        "  flex-wrap: wrap;\n"
        "  align-items: center;\n"
        "  gap: 0.5rem;\n"
    ) in css
