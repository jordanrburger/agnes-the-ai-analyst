"""An inline `<script>` in a template runs while the parser is still in the
body; a `defer`red `<script src>` runs after parsing, just before
`DOMContentLoaded`. So a page whose inline block calls `fetch()` at parse time
and reaches a deferred global from the response handler is a race, decided by
how fast the endpoint answers — and on a warm local server the handler wins.

/admin/users rendered "Failed to load people: AgnesIdentity is not defined"
that way (the pixel-parity gate had the page skipped for it), /admin/adoption
rendered nothing at all because its `.catch(() => {})` swallowed the same
ReferenceError, and the same page's `window.AgnesTime.formatRelative` would
have thrown next for any user with a `last_pull_at`. Three symptoms, one
defect: an ordering the markup never actually states.

A `if (!window.AgnesX) return;` guard does not state it either — it tests
PRESENCE, so it cannot distinguish "not loaded yet" from "not loaded at all"
and quietly renders the degraded output on both.

The rule this pins is the one the markup can state: a shared global that any
inline page script reaches is loaded BLOCKING (no `defer`), so it exists
before the parser reaches the block that uses it. Deferring one is a
legitimate choice only for a global nothing inline touches.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "app/web/templates"
STATIC_JS = ROOT / "app/web/static/js"

# `window.AgnesFoo = {...}` / `window.AgnesFoo = function` — how every shared
# helper in static/js publishes itself.
DEFINES = re.compile(r"\bwindow\.(Agnes\w+)\s*=(?!=)")
SCRIPT_TAG = re.compile(r"<script\b([^>]*)>", re.IGNORECASE)
# The src is a Jinja call (`src="{{ static_url('js/identity.js') }}"`), so the
# file name is read out of the attribute text rather than by parsing a URL.
HAS_SRC = re.compile(r"\bsrc\s*=", re.IGNORECASE)
JS_NAME = re.compile(r"([A-Za-z0-9_.\-]+\.js)\b")
INLINE_BLOCK = re.compile(r"<script\b(?![^>]*\bsrc\s*=)[^>]*>(.*?)</script>", re.IGNORECASE | re.DOTALL)
REFERENCES = re.compile(r"\b(?:window\.)?(Agnes\w+)\b")
LINE_COMMENT = re.compile(r"//[^\n]*")
BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)


def _definitions() -> dict[str, str]:
    """global name -> the static/js file that assigns it."""
    out: dict[str, str] = {}
    for js in sorted(STATIC_JS.rglob("*.js")):
        for name in DEFINES.findall(js.read_text(encoding="utf-8")):
            out.setdefault(name, js.name)
    return out


def _loads_blocking() -> dict[str, bool]:
    """basename of a loaded js file -> True if ANY tag loads it blocking.

    `defer` and `type="module"` both postpone execution to the deferred phase;
    a classic tag without them executes the moment the parser reaches it.
    """
    out: dict[str, bool] = {}
    for tpl in sorted(TEMPLATES.rglob("*.html")):
        for attrs in SCRIPT_TAG.findall(tpl.read_text(encoding="utf-8")):
            if not HAS_SRC.search(attrs):
                continue
            src = JS_NAME.search(attrs)
            if not src:
                continue
            deferred = bool(re.search(r"\bdefer\b", attrs, re.IGNORECASE)) or bool(
                re.search(r"""\btype\s*=\s*["']module["']""", attrs, re.IGNORECASE)
            )
            out[src.group(1)] = out.get(src.group(1), False) or not deferred
    return out


def _inline_references(src: str) -> set[str]:
    found: set[str] = set()
    for body in INLINE_BLOCK.findall(src):
        body = LINE_COMMENT.sub("", BLOCK_COMMENT.sub("", body))
        found.update(REFERENCES.findall(body))
    return found


def test_no_inline_page_script_reaches_a_deferred_global():
    defined_in = _definitions()
    blocking = _loads_blocking()

    racing: list[str] = []
    for tpl in sorted(TEMPLATES.rglob("*.html")):
        for name in sorted(_inline_references(tpl.read_text(encoding="utf-8"))):
            js = defined_in.get(name)
            if js and not blocking.get(js, False):
                racing.append(f"{tpl.relative_to(TEMPLATES)}: {name} (from {js}, loaded deferred)")

    assert not racing, (
        "These inline template scripts reach a global that does not exist until "
        "after parsing, so whether they work is decided by a race:\n  "
        + "\n  ".join(racing)
        + "\n\nDrop `defer` from that file's <script src> tag (these helpers are "
        "small and DOM-independent, which is why kind_glyph.js and modal.js are "
        "already loaded blocking), or stop calling it from an inline block."
    )


def test_the_definitions_and_the_tags_are_actually_being_found():
    """A scan that silently matches nothing would pass forever. These two are
    the globals the defect was found in; they must stay visible to the scan."""
    defined_in = _definitions()
    assert defined_in.get("AgnesIdentity") == "identity.js"
    assert defined_in.get("AgnesTime") == "datetime.js"
    blocking = _loads_blocking()
    assert "identity.js" in blocking and "datetime.js" in blocking
    assert _inline_references((TEMPLATES / "admin_users.html").read_text(encoding="utf-8")) >= {
        "AgnesIdentity",
        "AgnesTime",
    }
