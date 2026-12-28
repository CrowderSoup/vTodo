#!/usr/bin/env python3
"""Differential proof of vTodo's Markdown renderer (worker/app/t19_md_*.blood) against
Django's real _render_markdown: Python-Markdown 3.10.2 with fenced_code + tables, the task
checkbox regex, and nh3.clean.

Runs the hand corpus (>=300 cases), >=30,000 generated realistic task-note documents on
fixed seeds plus one new seed per run, with mutations, byte for byte. Sends many documents
per request through the test-only /_test/markdown entry. Hostile 100 KB inputs are checked
for bounded time and no panic. Remain differences are printed with examples; none are
silently allowed.
"""
from __future__ import annotations

import atexit
import datetime
import json
import os
import random
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKER = HERE.parent
REPO = WORKER.parent
CROWDER = REPO.parent
DJANGO_REPO = CROWDER / "vTodo"
TMP = os.environ.get("VTODO_TMP") or ("/tmp/opencode" if os.path.isdir("/tmp/opencode") else tempfile.gettempdir())
LOADER = "markdown-check-loader-token"
USER_AGENT = "vtodo-markdown-check/1"

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
if str(DJANGO_REPO) not in sys.path:
    sys.path.insert(0, str(DJANGO_REPO))
import django
django.setup()
from apps.boards.views import _render_markdown  # Django reference; never changed

# ---------------- hand-made corpus (>= 300 cases) ----------------
HAND = [
    # paragraphs, whitespace, line breaks
    "", " ", "\n", "\n\n", "\t", "hello", "hello world", "hello\nworld", "hello\n\nworld",
    "hello  \nworld", "hello   \nworld", "hello \nworld", "hello\\\nworld", "a\r\nb", "a\rb", "a\r\n\r\nb",
    "  leading", "trailing  ", "\nleading blank", "a\n\n\nb", "a\n \n b", "a\n   \nb", "\tindented?",
    "line one\nline two\nline three", "one  two   three", "x\u00a0y", "\u3000full width\u3000", "emoji 🙂 here",
    "café naïve Größe", "日本語のテキスト", "a\u0002b\u0003c", "one\n\tstill text", " \t \n",
    # headings and rules
    "# h1", "## h2", "### h3", "#### h4", "##### h5", "###### h6", "####### seven", "#no space", "# h1 #",
    "# h1 ###", "## h2 ## trailing", "# h1 \\# not close", "# h1 with *em* and `code`", "  # indented 2",
    "   # indented 3", "    # indented 4", "text\n# heading", "text\n## heading\ntext",
    "title\n===", "title\n---", "title\n= = =", "title\n- - -", "title\n-- --", "two\nlines\n===",
    "title\n===  ", "title\n=====\nbody", "a\n===\nb\n---\nc", "=== not setext", "---", "***", "___",
    "- - -", "* * *", "_ _ _", "  ---", "    ---", "---  ", "----", "--", "-- --", "- -- - --",
    "before\n---\nafter", "before\n* * *\nafter", "a\n===\n\nb\n---",
    # emphasis and code
    "*em*", "_em_", "**strong**", "__strong__", "***both***", "___both___", "**a *b* c**", "***strong em***",
    "**a _b_ c**", "*a **b** c*", "**a** and **b**", "SOME_LONG_NAME", "list_items", "__init__", "_x_",
    "__x__", "___x___", "a_b_c", "a__b__c", "foo_bar_baz_qux", "_ leading", "trailing _", "* star *",
    "a * b", "a ** b", "a *** b", "****", "*****", "******", "*a* *b*", "_a_ _b_", "__a__ __b__",
    "**unclosed", "*unclosed", "___a__", "__a___", "**a*b*c**", "*a**b**c*", "***a**b*", "***a*b**",
    "*a *b* c*", "**a **b** c**", "__a _b_ c__", "___a _b_ c___", "*a_b*", "_a*b*", "*a_b_*", "_a_b_",
    "**a_b_c**", "__a*b*c__", "`code`", "``code``", "```code```", "`a *b* c`", "``a ` b``", "`a_b_`",
    "**`code`**", "*`code`*", "`**not bold**`", "**a `b` c**", "`` ` ``", "` unclosed", "````x````",
    "` spaced `", "`a\nb`", "`a\\`b`", "\\*not em\\*", "\\_not em\\_", "\\`not code\\`", "\\[not link\\]",
    "\\# not heading", "\\> not quote", "\\- not list", "\\. not ol", "\\! not bang", "\\\\ backslash",
    "\\a not escape", "a\\b", "a\\\\b", "trailing \\", "back\\slash\\*star", "\\<tag>", "line\\\nbreak",
    # links, images, references, autolinks
    "[text](https://example.com)", "[text](https://example.com \"title\")", "[text](https://example.com 'title')",
    "[text](<https://example.com/a b> \"t\")", "[text](url)", "[text](/relative/path)", "[text](#anchor)",
    "[text](?q=1&b=2)", "[text](url (parens))", "[text](url 'title' extra)", "[text]()", "[text]( )",
    "[a [nested] b](https://e.test)", "[a\\]b](https://e.test)", "![alt](https://e.test/a.png)",
    "![alt](https://e.test/a.png \"title\")", "![a [b]](x)", "![alt]()", "![](x)", "[bad](javascript:alert(1))",
    "[bad](data:text/html,x)", "[ok](mailto:a@b.c)", "[ok](HTTPS://E.TEST)", "[x](https://e.test/a?b=1&c=2 \"a & b\")",
    "[**bold**](https://e.test)", "[`code`](https://e.test)", "[x](url \"multi\nline\")", "[x](url\"title\")",
    "[x](url 'title' junk)", "[x](url \"title\" junk)", "[]()", "[x]()", "![x](a b)", "[x](<>)",
    "(*x*) [y] ![z]", "[ref][id]\n\n[id]: https://e.test", "[ref][ID]\n\n[id]: https://e.test",
    "[ref][]\n\n[ref]: https://e.test \"T\"", "[ref]\n\n[ref]: /u", "[missing][none]", "[missing]",
    "![img][id]\n\n[id]: /i.png \"pic\"", "![img][id]\n\n[id]: /i.png", "[a][b]\n\n[b]: /u (paren title)",
    "[a][b]\n\n[b]: /u \"q title\"", "[a][b]\n\n[b]: /u 'q title'", "[a][b]\n\n[b]: /u", "[a][b]\n\n[b]: /u\n[c]: /v",
    "[a b][c d]\n\n[c d]: /u", "[a\nb][c]\n\n[c]: /u", "[a][b]\n\n[b]: <https://e.test> \"t\"",
    "[a][b]\n\n[b]: https://e.test \"a & b\"", "[a][b]\n\n[b]: https://e.test \"say \\\"hi\\\"\"",
    "<https://example.com>", "<http://example.com/a?b=1&c=2>", "<ftp://example.com/x>", "<https://e.test/a b>",
    "<https://e.test/<x>>", "<me@example.com>", "<a.b+c@sub.example.co.uk>", "<mailto:me@example.com>",
    "<not@mail>", "<user@host>", "https://plain.example.com", "http://x.y/z", "www.example.com",
    "me@example.com", "(.name.<user>/)", "(x < y && y > z)", "<>", "< >", "<a>", "<a href=\"x\">y</a>",
    # lists and checkboxes
    "- a", "* a", "+ a", "1. a", "2. b", "10. ten", "0. zero", "3) paren", "1.no space",
    "- a\n- b", "* a\n* b", "+ a\n+ b", "1. a\n2. b", "1. a\n3. c", "- a\n\n- b",
    "- [ ] x", "- [x] x", "- [X] x", "* [ ] a", "+ [x] b", "1. [ ] c", "- [  ] d", "- [] e",
    "- [ ]", "- [ ] x\n- [x] y", "**Setup:**\n- one\n- two", "Flow:\n1. a\n2. b",
    "- [ ] x after para\n\n- [x] y", "- a\n  - b", "- a\n   - b", "- a\n    - b", "- a\n     - b",
    "* a\n    * b\n        * c", "1. a\n   - b\n2. c", "1. a\n   1. b", "- a\n  1. b\n  2. c",
    "- #596 word", "- ## H2\n  text", "- a\n  continuation", "- a\n    continuation indent",
    "- a\n  - nested\n    - deeper\n- z", "1. one\n   - bullet\n2. two", "- a\n\n  para2",
    "- a\n\n    code?", "- a\n\n  > quote", "- a\n- b\ntext right after", "1. a\n2. b\nparagraph",
    "- a\n  b\n  c\n- d", "- [ ] #596 word", "- [x] **bold**", "- [ ] <b>x</b>",
    "- a\n    - b\n- c", "1. a\n    - b\n        - c", "1. one\n2. two\n\n- a\n- b",
    "- a\n---\n- b", "- a\n> q", "> - a\n> - b", "> [ ] q", "- \n- x", "1. \n2. x",
    # lists edge cases
    "- a\n  continuation\n   more", "- a\n\t- b", "-a\n-b", " - a\n  - b", "   - a\n    - b",
    "- a\n\n\n- b", "1. a\n\n2. b", "1. a\n\n   para", "1. a\n   1. b\n      2. c",
    "- [ ] a\n  - [x] b\n    - [ ] c", "- a\n  - b\n      - c", "- a\n    * b\n  * c",
    "- a\n  - b\n  - c\n- d", "- a\n   - b\n      - c", "1. a\n    - b\n        - c",
    # blockquotes
    "> quote", ">quote", "> quote\n> second", "> quote\n>second", "> a\n\n> b", "> a\n>\n> b",
    "> > nested", "> > a\n> > b", "> # heading", "> - a\n> - b", "> ```\n> code\n> ```",
    "> text\ncontinued", "a\n> quote\nc", "> quote\n\nplain", "> > > deep", ">", "> ", ">   spaced",
    "> *em* [link](https://e.test)", "> <div>x</div>", "> [ ] task", "> 1. one\n> 2. two",
    # code blocks and fences
    "    code", "    code\n    more", "    code\n\n    more", "    code\nunindented", "    a < b & c",
    "    - not list", "text\n    indented", "    line1\n    line2\n\ntext",
    "```\ncode\n```", "```\ncode\nmore\n```", "```python\nx < y & z\n```", "``` c++\nint x;\n```",
    "~~~\ncode\n~~~", "~~~~\ncode\n~~~~", "```{.foo}\ncode\n```", "```{.foo #bar}\ncode\n```",
    "```python hl_lines=\"1 2\"\na\nb\n```", "```\n\n```", "```\n```", "```unclosed\ncode",
    "before\n```\ncode\n```\nafter", "```\n```\n```\nx\n```", "```\na & b < c > d \"q\"\n```",
    "```python\n# not heading\n- not list\n```", "````\n```\n````", "~~~js\n~~~", "```lang with space\nx\n```",
    "text\n    \n    code", "    code\n    \n    tail", "```\nline  \nnext\n```",
    # tables
    "a | b\n--- | ---\n1 | 2", "a | b\n:--- | ---:\n1 | 2", "| a | b |\n| --- | :---: |\n| 1 | 2 |",
    "|a|b|\n|-|-|\n|x|y|", "a | b\n--- | ---", "a | b\n--- | ---\n1 | 2\n3 | 4",
    "a | b\n--- | ---\n1 | 2 | extra", "a | b | c\n--- | --- | ---\n1 | 2",
    "a | b\n:---: | :---:\n`x|y` | z", "a | b\n--- | ---\n1 \\| 2 | 3", "a\\|b | c\n--- | ---\n1 | 2",
    "a | b\n--- | :---\nx | y\n\nparagraph", "before\n\na | b\n--- | ---\n1 | 2\nafter",
    "| one |\n| --- |\n| x |", "no | table\nhere", "a|b\n-|-\nx|y", "a | b\n--- | --\n1 | 2",
    "a | b\n---|---\n**x** | `y`", "a | b\n---|---\n[x](https://e.test) | y",
    "a | b\n---|---\n\n", "a | b\n---|---\n" + "\n".join(f"{i} | {i*i}" for i in range(5)),
    # raw HTML and entities
    "<b>hi</b>", "<div>block</div>", "a <span>x</span> b", "<hr>", "<br>", "<br/>", "<img src=x>",
    "<a href=\"x\">y</a>", "<span style=x>y</span>", "<custom>z</custom>", "<div>\nmarkdown?\n</div>",
    "<div>x</div>tail", "text <div>x</div>", "<!-- comment -->", "<!-- multi\nline -->", "<!DOCTYPE html>",
    "<?pi x?>", "<script>alert(1)</script>", "<style>p{}</style>", "<iframe>x</iframe>",
    "<math><mi>x</mi></math>", "<p>a</p><p>b</p>", "<p>one\n\ntwo</p>", "<table><tr><td>x</td></tr></table>",
    "<b onclick=x>hi</b>", "<a href=\"javascript:x\">y</a>", "<a href=\"https://e.test\" title=\"t & q\">y</a>",
    "<ul><li>a<li>b</ul>", "<div><b>x</b></div>", "<DIV CLASS=X>Y</DIV>", "<a href=\"a>b\">t</a>",
    "&copy; &#169; &#xA9; &nbsp; &amp; &lt; &gt; &quot;", "&unknown; &#0; &#x1f600;", "a & b", "a < b > c",
    "x &notanentity; y", "&AMP; &amp", "&#x; &#; &;", "&copy &copy;", "5 < 6 && 7 > 4",
    "<div>&copy; <b>x</b></div>", "<b>&copy; *em*</b>", "<span>a\nb</span>", "<abbr title=\"x\">y</abbr>",
    "<del>d</del> <s>s</s> <sub>1</sub> <sup>2</sup>", "<img src=\"https://e.test/a.png\" alt=\"x\">",
    "<a href=\"mailto:a@b.c\">a</a>", "<code class=\"language-py\">x</code>", "<li>raw</li>", "<p>raw</p>",
    # combinations and realistic notes
    "**Setup:**\n- one\n- two\n- three", "Flow:\n1. a\n2. b\n3. c",
    "Notes for `my_dir/file.py` and SOME_LONG_NAME.", "Call Bob at <bob@example.com> or <https://example.com>.",
    "Check [the docs](https://example.com/docs \"Docs\") and __init__.py.", "Use `pip install -r requirements.txt`.\n\nThen run **tests**.",
    "## Plan\n\n1. Do *first* thing\n2. Do **second** thing\n   - [ ] detail\n   - [x] done detail\n\n> Remember: keep it simple.",
    "| Name | Value |\n| :--- | ---: |\n| `a` | 1 |\n| b | 2 |",
    "```python\ndef f(x):\n    return x < 10 and x > 0\n```\n\nCall `f(5)`.",
    "- item with **bold**\n  continuation with [link](https://e.test)\n  - nested `code`\n\nAfter list text.",
    "A paragraph with a_b_c and x_y_z, and [a link][ref].\n\n[ref]: https://example.com \"Title\"",
    "#596 task style text", "- #596 word\n- [x] checked\n- [ ] unchecked",
    "(.name.<user>/) remains", "path (my_dir/file.py) and list_items",
    "</a >", "</ div>", "<>", "<a\nhref=x>y</a>", "<a `x`>y</a>", "<tag attr='v'>text</tag>",
    "<div title=\"a>b\">x</div>", "<p>a<p>b", "<b><i>x</b>y</i>", "<img src='' onerror=x>",
    "<script>x<b>y</b></script>", "<!-- c --><p>x</p>", "text <!-- inline --> more",
    "<br/><hr />", "<custom><span>ok</span></custom>", "<table><thead><tr><th align=left>x</th></tr></thead></table>",
    "a\tb\tc", "    tab\tcode", "x\u2003y", "x\u2028y", "a\u00a0\u00a0b",
    "**a** _b_ `c` [d](e) <f@example.com>", "~~strike~~", "a --> b", "<!-- unclosed", "<!-->",
    "1. [ ] item\n2. [x] item", "- [ ] item\n  1. [x] sub\n  2. [ ] sub2",
    "- a\n  > quote\n  - b", "> quote with `code`\n> and **bold**", "text\n\n    code\n\n    more",
    "a\\\nb", "a  \nb", "a   \nb", "line  \nline 2  \nline 3",
]

# ---------------- generated realistic task-note grammar ----------------
WORDS = ["fix", "bug", "setup", "deploy", "review", "notes", "server", "the", "a", "with", "and", "today",
         "SOME_LONG_NAME", "list_items", "my_dir/file.py", "café", "naïve", "Größe", "日本語", "🙂", "x_y_z",
         "a_b", "f()", "C++", "v2.0", "#596", "1st", "TODO", "CHECK"]
PUNCT = ["", "", "", ".", "!", "?", ",", ":", ";", " - ", " / ", " | "]
URLS = ["https://example.com", "https://e.test/a?b=1&c=2", "http://x.y/z", "/relative/path", "#anchor", "mailto:a@b.c"]
EMAILS = ["a@example.com", "bob.smith+tag@sub.example.co.uk", "me@x.y"]
RAWS = ["<b>x</b>", "<span>y</span>", "<user>", "<a href=\"https://e.test\">link</a>", "<br>", "<!-- c -->",
        "<img src=x>", "&copy;", "&amp;", "&#169;", "&#x1f600;", "<custom>z</custom>", "<i>i</i>"]

def wi(r):
    w = r.choice(WORDS)
    if r.random() < 0.18: w += r.choice(PUNCT)
    return w

def inline(r, depth=0):
    k = r.random()
    if k < 0.18:
        return wi(r)
    if k < 0.25:
        return f"{r.choice(['*','_'])}{inline(r, depth+1)}{r.choice(['*','_'])}"
    if k < 0.32:
        return f"{r.choice(['**','__'])}{inline(r, depth+1)}{r.choice(['**','__'])}"
    if k < 0.36:
        return f"***{inline(r, depth+1)}***"
    if k < 0.44:
        return "`" + r.choice(["code", "x < y", "a_b_c", "**not**", "a ` b", "()", "日本"]) + "`"
    if k < 0.51:
        txt = r.choice(["text", "docs", "a b", "**bold**", "`code`", "x_y"])
        url = r.choice(URLS)
        if r.random() < 0.35: url += " \"" + r.choice(["title", "a & b", "say hi", ""]) + "\""
        return f"[{txt}]({url})"
    if k < 0.55:
        return f"![{r.choice(['alt','pic','x y'])}]({r.choice(URLS)}" + (" \"t\"" if r.random() < 0.5 else "") + ")"
    if k < 0.61:
        return r.choice([f"<{r.choice(['https://example.com','http://e.test/a?b=1&c=2','ftp://x.y/z'])}>",
                         f"<{r.choice(EMAILS)}>", "SOME_LONG_NAME", "list_items (my_dir/file.py)", "(.name.<user>/)"])
    if k < 0.68:
        return r.choice(RAWS)
    if k < 0.72:
        return r.choice(["\\*not em\\*", "\\_not\\_", "\\`x\\`", "\\# x", "\\\\", "\\a", "\\[x\\]"])
    if k < 0.76:
        return r.choice(["a_b_c", "a__b__c", "__init__", "SOME_NAME", "x_y", "_ leading", "trailing _"])
    if k < 0.82:
        # several inline pieces with spaces
        return " ".join(inline(r, depth+1) for _ in range(r.randint(2,4)))
    return wi(r)

def paragraph(r):
    lines = []
    for _ in range(r.randint(1, 3)):
        parts = [inline(r) for _ in range(r.randint(1, 5))]
        line = r.choice(["", "", "", " "]).join(parts)
        if r.random() < 0.15: line += "  "
        lines.append(line)
    return "\n".join(lines)

def list_block(r, depth=0):
    ordered = r.random() < 0.4
    marker = r.choice(["-", "*", "+"]) if not ordered else None
    out = []
    n = r.randint(1, 4)
    start = r.choice([1, 1, 1, 2, 3, 10]) if ordered else 0
    indent = "" if depth == 0 else " " * (2 * depth)
    for i in range(n):
        if ordered:
            m = f"{start + i}."
        else:
            m = marker
        cb = r.choice(["", "", "", "[ ] ", "[x] ", "[X] "])
        content = cb + inline(r)
        line = f"{indent}{m} {content}"
        out.append(line)
        if r.random() < 0.25 and depth < 2:
            # nested list with 2/3/4 space indent
            sub = list_block(r, depth + 1)
            sub_indent = " " * r.choice([2, 3, 4])
            for sl in sub.split("\n"):
                out.append(sub_indent + sl.lstrip() if r.random() < 0.3 else sub_indent + sl)
        if r.random() < 0.15:
            out.append(f"{indent}  continuation {inline(r)}")
    if r.random() < 0.15:
        out.append("text right after list")
    return "\n".join(out)

def quote_block(r):
    inner = r.choice([paragraph(r), list_block(r), f"# {inline(r)}", f"```\n{inline(r)}\n```", f"> {inline(r)}"])
    lines = inner.split("\n")
    return "\n".join("> " + l if r.random() < 0.85 else ">" + l for l in lines)

def code_block(r):
    code = "\n".join(r.choice(["x = 1", "a < b & c", "- not list", "# not heading", "def f():", "    indented", "", inline(r)]) for _ in range(r.randint(1,4)))
    if r.random() < 0.5:
        fence = r.choice(["```", "~~~", "````"])
        lang = r.choice(["", "python", "js", "c++", "{.foo}", "{.foo #bar}", "python hl_lines=\"1\""])
        return f"{fence}{lang}\n{code}\n{fence}"
    return "\n".join("    " + l for l in code.split("\n"))

def table_block(r):
    cols = r.randint(1, 4)
    sep = r.choice(["---", ":---", "---:", ":---:"])
    header = " | ".join(r.choice([inline(r), f"Col {i}"]) for i in range(cols))
    underline = " | ".join(sep for _ in range(cols))
    rows = []
    for _ in range(r.randint(0, 3)):
        rows.append(" | ".join(r.choice([inline(r), "x", "`a|b`", "1"]) for _ in range(cols)))
    return "\n".join([header, underline] + rows)

def gen_doc(r: random.Random) -> str:
    blocks = []
    for _ in range(r.randint(1, 5)):
        k = r.random()
        if k < 0.28: blocks.append(paragraph(r))
        elif k < 0.40: blocks.append(list_block(r))
        elif k < 0.46: blocks.append(quote_block(r))
        elif k < 0.55: blocks.append(code_block(r))
        elif k < 0.63: blocks.append(table_block(r))
        elif k < 0.70:
            h = "#" * r.randint(1, 6)
            blocks.append(f"{h} {inline(r)}" + (r.choice(["", " ##", " ###"]) if r.random() < 0.3 else ""))
        elif k < 0.74: blocks.append(f"{inline(r)}\n" + ("===" if r.random() < 0.5 else "---"))
        elif k < 0.79: blocks.append("\n\n".join([inline(r), r.choice(["---", "***", "___", "- - -"])]))
        elif k < 0.86:
            rid = r.choice(["id", "ref", "a b", "x1"])
            blocks.append(f"[{inline(r)}][{rid}]\n\n[{rid}]: {r.choice(URLS)}" + (f" \"{r.choice(['t','a & b'])}\"" if r.random() < 0.5 else ""))
        elif k < 0.92: blocks.append(r.choice(["<div>block</div>", "<!-- comment -->", "<script>alert(1)</script>", "<p>one</p><p>two</p>", "<hr>", "<div>\ntext\n</div>"]))
        else: blocks.append(paragraph(r) + "\n" + list_block(r))
    sep = r.choice(["\n\n", "\n\n\n", "\n \n"])
    doc = sep.join(blocks)
    if r.random() < 0.08: doc = doc.replace("\n", "\r\n")
    if r.random() < 0.05: doc = doc.replace("\n", "\r")
    if r.random() < 0.12: doc = apply_mutation(r, doc)
    return doc

MUT_POOL = list("*_`[]()<>!\\#+-. \t\n\r'\"&|:~=")

def apply_mutation(r: random.Random, s: str) -> str:
    if not s:
        return r.choice(MUT_POOL)
    op = r.randint(0, 7)
    n = len(s)
    if op == 0:  # delete one char
        i = r.randrange(n)
        return s[:i] + s[i+1:]
    if op == 1:  # insert 1-3 chars
        i = r.randrange(n + 1)
        x = "".join(r.choice(MUT_POOL) for _ in range(r.randint(1, 3)))
        return s[:i] + x + s[i:]
    if op == 2:  # replace one char
        i = r.randrange(n)
        return s[:i] + r.choice(MUT_POOL) + s[i+1:]
    if op == 3:  # duplicate a slice/line
        a = r.randrange(n); b = min(n, a + r.randint(1, 12))
        return s[:b] + s[a:b] + s[b:]
    if op == 4:  # swap adjacent chars
        i = r.randrange(n - 1) if n > 1 else 0
        return s[:i] + s[i+1:i+2] + s[i:i+1] + s[i+2:] if n > 1 else s
    if op == 5:  # truncate
        return s[:r.randrange(n + 1)]
    if op == 6:  # newline/CR mutations
        return s.replace(r.choice(["\n", "  \n", "\n\n"]), r.choice(["\n\n", "\n", "\r\n", " \n"]), 1)
    # prefix/suffix structure
    return r.choice(["", "> ", "- ", "# ", "    ", "```\n", "<div>", "**", "_"]) + s + r.choice(["", "\n```", "**", "</div>", "\n\n", "  "])

def generated_cases(seed: int, count: int) -> list[str]:
    r = random.Random(seed)
    out = []
    for i in range(count):
        d = gen_doc(r)
        if i % 3 == 0:
            d = apply_mutation(r, d)
        out.append(d)
    return out


# ---------------- worker runner ----------------
def free_port() -> int:
    for _ in range(100):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
        s.close()
        return p
    raise RuntimeError("no free port")

class WorkerServer:
    def __init__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="vtodo-md-check-", dir=TMP))
        self.port = free_port()
        self.ready = self.tmp / "ready"
        self.log = open(self.tmp / "worker.log", "w")
        self.proc = subprocess.Popen([
            "node", str(WORKER / "dev" / "serve_pages.mjs"),
            "--port", str(self.port), "--state", str(self.tmp / "state"),
            "--ready", str(self.ready), "--loader-token", LOADER,
            "--secret-key", "markdown-check-secret-key-0123456789",
        ], cwd=str(WORKER), stdout=self.log, stderr=subprocess.STDOUT, start_new_session=True)
        for _ in range(240):
            if self.ready.exists(): break
            if self.proc.poll() is not None:
                raise RuntimeError("worker exited early:\n" + (self.tmp / "state" / "worker.log").read_text()[-2000:] if False else (self.tmp / "worker.log").read_text()[-3000:])
            time.sleep(0.25)
        if not self.ready.exists():
            raise RuntimeError("worker did not become ready:\n" + (self.tmp / "worker.log").read_text()[-2000:])
        self.base = f"http://127.0.0.1:{self.port}"
        st, body = -1, ""
        for _ in range(80):
            try:
                st, body, _ = self.request("POST", "/_load/open", {"test_open": True})
                if st == 200: break
            except Exception:
                time.sleep(0.25)
        if st != 200:
            raise RuntimeError(f"open failed {st}: {body}")

    def request(self, method, path, body=None, timeout=180):
        h = {"x-loader-token": LOADER, "user-agent": USER_AGENT}
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            h["content-type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                raw = res.read()
                return res.status, raw.decode("utf-8", "replace"), dict(res.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace"), dict(e.headers)

    def render_batch(self, docs: list[str], timeout=180) -> list[str]:
        st, text, _ = self.request("POST", "/_test/markdown", {"docs": docs}, timeout=timeout)
        if st != 200:
            raise RuntimeError(f"/_test/markdown failed {st}: {text[:1000]}")
        data = json.loads(text)
        res = data.get("results")
        if not isinstance(res, list) or len(res) != len(docs):
            raise RuntimeError(f"/_test/markdown bad response shape: {text[:500]}")
        return res

    def close(self):
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
                self.proc.wait(10)
            except Exception:
                try: os.killpg(self.proc.pid, signal.SIGKILL)
                except Exception: pass
        try: self.log.close()
        except Exception: pass
        shutil.rmtree(self.tmp, ignore_errors=True)


def main():
    start_all = time.time()
    hand_n = len(HAND)
    fixed_seeds = [20261228, 596, 314159]
    per_fixed = 8000
    new_seed = secrets.randbits(32)
    per_new = 6000
    gen = []
    for seed in fixed_seeds:
        gen.extend(generated_cases(seed, per_fixed))
    gen.extend(generated_cases(new_seed, per_new))
    print(f"hand cases: {hand_n}; generated: {len(gen)} (fixed seeds {fixed_seeds} x{per_fixed}, new seed {new_seed} x{per_new}); total {hand_n + len(gen)}", flush=True)
    assert hand_n >= 300 and len(gen) >= 30000, (hand_n, len(gen))

    server = WorkerServer()
    try:
        diffs = []
        # hand corpus rendered and checked first
        exp_hand = [_render_markdown(d) for d in HAND]
        got_hand = []
        for i in range(0, len(HAND), 100):
            got_hand.extend(server.render_batch(HAND[i:i+100]))
        for i, (d, e, g) in enumerate(zip(HAND, exp_hand, got_hand)):
            if e != g: diffs.append(("hand", i, d, e, g))
        print(f"hand done: {len(HAND)} cases, {len(diffs)} differences", flush=True)
        # generated in batches, compare against real reference
        BATCH = 250
        total = len(gen)
        t0 = time.time()
        for start in range(0, total, BATCH):
            chunk = gen[start:start+BATCH]
            got = server.render_batch(chunk)
            exp = [_render_markdown(d) for d in chunk]
            for j, (d, e, g) in enumerate(zip(chunk, exp, got)):
                if e != g: diffs.append(("gen", start + j, d, e, g))
            if (start // BATCH) % 20 == 0:
                print(f"  generated {min(start+BATCH, total)}/{total}, diffs {len(diffs)} ({time.time()-t0:.1f}s)", flush=True)
        print(f"generated done: {total} docs, total differences {len(diffs)}", flush=True)
    finally:
        server.close()

    # Hostile inputs: 100 KB of *, [, >, and nested lists; bounded time and no panic.
    hostile = ["*" * 100000, "[" * 100000, ">" * 100000, ("- a\n" * 25000)]
    hostile_ok = True
    server2 = WorkerServer()
    try:
        for idx, doc in enumerate(hostile):
            t0 = time.time()
            out = server2.render_batch([doc], timeout=60)
            dt = time.time() - t0
            good = isinstance(out, list) and len(out) == 1 and len(out[0]) > 0 and dt < 20.0
            print(f"hostile {idx} len={len(doc)} time={dt:.3f}s out={len(out[0]) if out else 0} {'OK' if good else 'FAIL'}", flush=True)
            if not good: hostile_ok = False
    finally:
        server2.close()

    if diffs:
        print(f"REMAINING DIFFERENCES: {len(diffs)}")
        for kind, idx, d, e, g in diffs[:20]:
            print(f"DIFF {kind}[{idx}] input={d!r}\n  expected={e!r}\n  got     ={g!r}")
        print(f"total elapsed {time.time()-start_all:.1f}s")
        sys.exit(1)
    if not hostile_ok:
        print("HOSTILE INPUT FAILED")
        sys.exit(1)
    print(f"MARKDOWN PROOF PASSED: {hand_n} hand + {len(gen)} generated = {hand_n+len(gen)} identical; hostile OK; elapsed {time.time()-start_all:.1f}s")

if __name__ == "__main__":
    main()
