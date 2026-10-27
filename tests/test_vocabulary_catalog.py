"""The shared chrome-string catalog (spec §4, desktop/web IA parity design).

Two guards, both about the SAME risk — the desktop and the web saying
different words for one thing:

1. structure — every key declares its text, its interpolation variables and
   the web location that owns it (a template selector, or a documented
   ``js: true`` exception for a string that only ever exists inside a
   ``<script>`` block or a standalone ``.js`` file);
2. rendered check — the text really appears at that location: rendered
   through the real Jinja templates (via the seeded FastAPI app) for a
   template-owned string, or literally present in the named source file
   (with its own ``{var}`` placeholders treated as wildcards) for a
   ``js: true`` string. Rendered, not grepped, wherever a real render is
   possible: escaping and markup changes must not fail the check, and an
   unused template must not pass it.

``clients/shared/vocabulary.json`` is authored on the desktop side (see its
own ``notes`` field); this test is the server-side half of spec §4 — filling
in every ``web.selector`` the desktop left ``null`` and correcting any
``web.file``/``selector`` pair that does not actually resolve on the web.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
CATALOG = REPO_ROOT / "clients" / "shared" / "vocabulary.json"

_VAR_RE = re.compile(r"\{([a-z_]+)\}")


# ── A minimal stdlib-only HTML tree + CSS-subset selector engine ──────────
#
# The repo has no HTML-parsing library as a DECLARED dependency (bs4/lxml are
# present in this venv only transitively, via the optional `extraction`
# extra's `markitdown[all]` — not installed by the documented `uv pip install
# ".[dev,server]"` setup). Rather than depend on that accident, parse with
# `html.parser` (stdlib) and implement just enough of CSS selectors to cover
# what the catalog actually uses: `#id`, `.class`, `tag`, attribute matches
# (`[attr='value']` / `[attr="value"]` / `[attr=value]`), compounds of those
# (`tag.class`, `tag[attr='v']`), and the descendant combinator (space).

_VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}


class _Node:
    __slots__ = ("attrs", "children", "parent", "tag")

    def __init__(self, tag: str, attrs: dict[str, str], parent: _Node | None):
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.children: list[_Node | str] = []

    def get_text(self) -> str:
        out = []
        for child in self.children:
            out.append(child if isinstance(child, str) else child.get_text())
        return "".join(out)

    def iter_elements(self):
        yield self
        for child in self.children:
            if isinstance(child, _Node):
                yield from child.iter_elements()


_ATTR_RE = re.compile(r"\[([a-zA-Z_:-]+)(?:=(\"[^\"]*\"|'[^']*'|[^\]]*))?\]")
_ID_RE = re.compile(r"#([a-zA-Z0-9_-]+)")
_CLASS_RE = re.compile(r"\.([a-zA-Z0-9_-]+)")


#: A compound is: an optional tag name, then any number of `#id`, `.class`
#: or `[attr...]` tokens — nothing else. Catches a combinator (`>`, `~`,
#: `+`, `,`) or a pseudo-class (`:not(...)`) landing in a compound BEFORE it
#: silently loosens into "matches every node" (M2) — no catalog selector
#: uses any of those today, so this only ever fires for a new, unsupported
#: one, which must fail loudly rather than pass a weaker check than authored.
_COMPOUND_RE = re.compile(
    r"^[a-zA-Z][a-zA-Z0-9]*"
    r"(?:#[a-zA-Z0-9_-]+|\.[a-zA-Z0-9_-]+|\[[a-zA-Z_:-]+(?:=(?:\"[^\"]*\"|'[^']*'|[^\]]*))?\])*$"
    r"|^(?:#[a-zA-Z0-9_-]+|\.[a-zA-Z0-9_-]+|\[[a-zA-Z_:-]+(?:=(?:\"[^\"]*\"|'[^']*'|[^\]]*))?\])+$"
)


@pytest.fixture(scope="module")
def catalog():
    return json.loads(CATALOG.read_text())


# ── Structure ────────────────────────────────────────────────────────────


def test_catalog_shape(catalog):
    assert catalog["version"] == 1
    assert catalog["keys"], "an empty catalog would pass every other test vacuously"
    for key, entry in catalog["keys"].items():
        assert re.fullmatch(r"[a-z_]+(\.[a-z_]+)+", key), f"{key} is not a semantic id"
        assert entry["text"].strip()
        assert sorted(entry["vars"]) == sorted(set(_VAR_RE.findall(entry["text"]))), key
        web = entry["web"]
        assert web["file"], key
        selector = web.get("selector")
        if selector is None:
            assert web.get("js") is True, (
                f"{key}: a null selector must carry the documented 'js: true' "
                "exception (a string that only exists inside a <script> block "
                "or a standalone .js file) — a silent null is not allowed"
            )
        else:
            assert isinstance(selector, str) and selector.strip(), key


# ── Rendered check ───────────────────────────────────────────────────────

# Every Jinja template a `keys` entry names, and how to render a real page
# that includes it. `setup` (optional) prepares any data the route needs and
# returns the URL to GET; default is just the literal URL string.
_JINJA_FILES = {
    "app/web/templates/_app_rail.html",
    "app/web/templates/chat.html",
    "app/web/templates/agents.html",
    "app/web/templates/marketplace_plugin_detail.html",
}


def _brand() -> str:
    from app.instance_config import get_instance_brand

    return get_instance_brand()


def _brand_short() -> str:
    """The instance's SHORT brand — what the conversation list calls the
    default agent (its own row is literally named "Default", which answers
    "who am I talking to" with the mechanism)."""
    from app.instance_config import get_instance_brand_short

    return get_instance_brand_short()


def _escape_collapsing_whitespace(literal: str) -> str:
    """`re.escape`, but any run of whitespace in the literal becomes `\\s+`.

    A catalog string is authored as one line; the same text server-rendered
    can wrap across several lines of Jinja source, and `_Node.get_text()`
    preserves that as embedded newlines/indentation. Matching literal
    spaces would fail on nothing but formatting."""
    tokens = re.split(r"(\s+)", literal)
    return "".join(r"\s+" if re.fullmatch(r"\s+", t) else re.escape(t) for t in tokens if t)


def _pattern(text: str) -> re.Pattern:
    """Turn a catalog string into a regex: `{brand}` / `{brand_short}` become
    the real instance brand (known and stable within a test run), every other
    `{var}` becomes a wildcard (its value is runtime data — a session id,
    a first name, a count — that this test has no reason to predict)."""
    brand = _brand()
    parts = re.split(r"(\{[a-z_]+\})", text)
    out = []
    for part in parts:
        m = re.fullmatch(r"\{([a-z_]+)\}", part)
        if not m:
            out.append(_escape_collapsing_whitespace(part))
        elif m.group(1) == "brand":
            out.append(_escape_collapsing_whitespace(brand))
        elif m.group(1) == "brand_short":
            out.append(_escape_collapsing_whitespace(_brand_short()))
        else:
            out.append(r".*?")
    return re.compile("".join(out), re.DOTALL)


# ── The anchored js:true literal check (fix round 1, I1) ──────────────────
#
# A `js: true` key's string exists only inside a <script> block (an .html
# `web.file`) or a standalone .js file. The FIRST version of this check read
# the whole file as one blob of text — which a comment (`// the menu offering
# "Pin" on a row it had just pinned`) or a CSS rule satisfies just as well as
# the real `label: s.pinned ? "Unpin" : "Pin"`. Anchoring means: (a) restrict
# to <script> contents for an .html file — never the surrounding Jinja/HTML;
# (b) inside that, only a genuine JS string literal counts — comments are
# stripped FIRST (by the same tokenizer, so a quote inside a `//` or `/* */`
# comment is consumed as comment text, never mistaken for a string start).

_SCRIPT_BLOCK_RE = re.compile(r"<script\b[^>]*>(.*?)</script>", re.IGNORECASE | re.DOTALL)

#: Characters after which a bare `/` starts a REGEX literal rather than a
#: division operator — the standard heuristic (a division only ever follows
#: something a regex cannot: an identifier, number, `)`, `]`). Needed because
#: a naive quote-scanner run over source containing a regex like
#: `/[&<>"\']/g` (marketplace_plugin_detail.html) mistakes the quote INSIDE
#: the character class for the start of a real string and swallows
#: everything up to some much later, unrelated quote — silently deleting
#: real string literals (including the very ones a key needed to match)
#: from the extracted set.
_REGEX_CONTEXT_CHARS = set("([{,;:=!&|?+-*%^~<>")


def _js_string_literals(js_text: str) -> list[str]:
    """Every genuine JS string-literal BODY in `js_text` (quotes stripped) —
    comments and regex literals never contribute one — PLUS, for each
    string, its concatenation with immediately-following `+`-joined strings
    (`'"' + name + '" ...'`), so an interpolated value built by
    concatenation rather than a template literal is still one matchable
    unit. A `${...}` inside a template literal, or the raw `+ expr +` glue
    text of a concatenation, is left verbatim — the catalog's own `.*?`
    wildcard for `{var}` matches through either just fine."""
    n = len(js_text)
    i = 0
    last_significant = ""  # last non-space character emitted, for the regex heuristic
    # tokens: ("str", content) or ("gap", raw_text_between_recognized_tokens)
    tokens: list[tuple[str, str]] = []
    gap_start = 0

    def _flush_gap(end: int) -> None:
        if end > gap_start:
            tokens.append(("gap", js_text[gap_start:end]))

    while i < n:
        c = js_text[i]
        if c == "/" and i + 1 < n and js_text[i + 1] == "/":
            _flush_gap(i)
            j = js_text.find("\n", i)
            i = n if j == -1 else j
            gap_start = i
            continue
        if c == "/" and i + 1 < n and js_text[i + 1] == "*":
            _flush_gap(i)
            j = js_text.find("*/", i + 2)
            i = n if j == -1 else j + 2
            gap_start = i
            continue
        if c in ("'", '"', "`"):
            _flush_gap(i)
            quote = c
            j = i + 1
            buf = []
            while j < n and js_text[j] != quote:
                if js_text[j] == "\\" and j + 1 < n:
                    buf.append(js_text[j + 1])
                    j += 2
                    continue
                buf.append(js_text[j])
                j += 1
            tokens.append(("str", "".join(buf)))
            i = min(j + 1, n)
            gap_start = i
            last_significant = quote
            continue
        if c == "/" and (not last_significant or last_significant in _REGEX_CONTEXT_CHARS):
            j = i + 1
            in_class = False
            ok = False
            while j < n:
                ch = js_text[j]
                if ch == "\\" and j + 1 < n:
                    j += 2
                    continue
                if ch == "\n":
                    break
                if ch == "[":
                    in_class = True
                elif ch == "]":
                    in_class = False
                elif ch == "/" and not in_class:
                    ok = True
                    break
                j += 1
            if ok:
                j += 1
                while j < n and js_text[j].isalpha():
                    j += 1
                _flush_gap(i)
                i = j
                gap_start = i
                last_significant = "/"
                continue
            # Not a real regex literal after all (no closing `/` on this
            # line) — fall through and treat `/` as ordinary gap text.
        if not c.isspace():
            last_significant = c
        i += 1
    _flush_gap(n)

    literals: list[str] = []
    #: Only pure `+`-concatenation glue merges two strings into one
    #: matchable unit — anything else (`;`, `{`, another quote character)
    #: means the strings belong to different expressions/statements.
    _GLUE_RE = re.compile(r"^[\s+]*[A-Za-z_$][\w$.]*[\s+]*$|^[\s+]+$")
    for idx, (kind, content) in enumerate(tokens):
        if kind != "str":
            continue
        literals.append(content)
        merged = content
        j = idx + 1
        while (
            j + 1 < len(tokens) and tokens[j][0] == "gap" and tokens[j + 1][0] == "str" and _GLUE_RE.match(tokens[j][1])
        ):
            merged += tokens[j][1] + tokens[j + 1][1]
            literals.append(merged)
            j += 2
    return literals


def _js_source_for(file: str, repo_root: Path) -> list[str]:
    """The JS text to search for `file`: the whole file for a `.js` module,
    or only the concatenated contents of its <script> blocks for an `.html`
    template — the surrounding Jinja/HTML markup is never in scope for a
    `js: true` claim."""
    source_path = repo_root / file
    text = source_path.read_text(encoding="utf-8", errors="replace")
    if file.endswith((".js", ".ts", ".tsx")):
        return [text]
    return _SCRIPT_BLOCK_RE.findall(text)


def _js_literal_matches(file: str, pattern: re.Pattern) -> bool:
    repo_root = REPO_ROOT
    source_path = repo_root / file
    if not source_path.exists():
        return False
    for block in _js_source_for(file, repo_root):
        for literal in _js_string_literals(block):
            if pattern.search(literal):
                return True
    return False


# ── Unit tests for the anchoring mechanism itself (fix round 1, I1) ───────


def test_js_literal_check_ignores_a_comment_only_occurrence(monkeypatch, tmp_path):
    """A quoted word inside a `//` or `/* */` comment must NOT satisfy the
    check — the exact failure mode the un-anchored whole-file grep had
    (chat_row_menu.js's own doc comment mentions `"Pin"` while the real
    label lives three lines later in an actual string literal)."""
    js = tmp_path / "comment_only.js"
    js.write_text(
        '// the menu offering "Pin" on a row it had just pinned\n'
        "/* also mentions 'Pin' here, in a block comment */\n"
        "const label = computeSomethingElse();\n"
    )
    monkeypatch.setattr(sys.modules[__name__], "REPO_ROOT", tmp_path)
    assert not _js_literal_matches("comment_only.js", _pattern("Pin")), (
        "a comment-only occurrence of the target text must not count as a match"
    )


def test_js_literal_check_matches_inside_a_template_literal_placeholder(monkeypatch, tmp_path):
    """A template-literal occurrence with a `${...}` placeholder must be
    found — the wildcard the catalog compiles for `{var}` matches straight
    through the interpolation syntax."""
    js = tmp_path / "template_literal.js"
    js.write_text("const label = `Hello, ${name}! Welcome back.`;\n")
    monkeypatch.setattr(sys.modules[__name__], "REPO_ROOT", tmp_path)
    assert _js_literal_matches("template_literal.js", _pattern("Hello, {name}! Welcome back.")), (
        "a real template-literal occurrence with a placeholder must be found"
    )


def test_js_literal_check_scopes_html_to_script_blocks_only(monkeypatch, tmp_path):
    """For an `.html` `web.file`, text outside <script>...</script> (plain
    Jinja/HTML, including its own comments) must never satisfy the check,
    even though `_js_string_literals` alone cannot tell an HTML comment from
    markup — that scoping happens one level up, in `_js_source_for`."""
    html = tmp_path / "page.html"
    html.write_text(
        "<!-- 'Ghost text' lives only in an HTML comment, never in script -->\n"
        "<p>'Ghost text' also just sits here as plain text, not JS</p>\n"
        "<script>const other = 'Something unrelated';</script>\n"
    )
    monkeypatch.setattr(sys.modules[__name__], "REPO_ROOT", tmp_path)
    assert not _js_literal_matches("page.html", _pattern("Ghost text"))
    assert _js_literal_matches("page.html", _pattern("Something unrelated"))
