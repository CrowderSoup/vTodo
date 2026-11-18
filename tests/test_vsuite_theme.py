"""vTodo's copy of vSuite's shared theme (static/vendor/vsuite-theme/).

The copy is exactly what SOURCE.json says came from vJournal, and app.css
doesn't define the shared tokens again. That hand copy is what drifted
before; scripts/vsuite_theme.py is the only way the copy changes."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import vsuite_theme  # noqa: E402

# A custom property declared at the start of a line, not a class like
# .icon-btn--danger:hover.
DECLARED = re.compile(r"^\s*(--[\w-]+)\s*:", re.MULTILINE)

# A shared token vTodo still sets for itself, and why. (None: vTodo's
# sidebar is the shared 272px since it moved to the vSuite frame.)
OWN = {}


def test_the_copy_is_what_vjournal_made():
    assert vsuite_theme.problems() == []


def test_app_css_does_not_redefine_shared_tokens():
    shared = set(DECLARED.findall((vsuite_theme.VENDOR / "tokens.css").read_text()))
    app = (ROOT / "static" / "app.css").read_text()
    redefined = set(DECLARED.findall(app)) & shared
    assert redefined <= set(OWN), sorted(redefined - set(OWN))


def test_the_page_loads_the_shared_tokens_before_app_css():
    base = (ROOT / "templates" / "base.html").read_text()
    tokens = base.index("vendor/vsuite-theme/tokens.css")
    assert tokens < base.index("'app.css'")
