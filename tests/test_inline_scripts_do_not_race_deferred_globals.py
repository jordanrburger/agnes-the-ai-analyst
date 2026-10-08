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

What the markup CAN state, and what these tests pin, is three things about
every shared global an inline page script reaches:

  1. every `<script src>` that loads it is blocking — not `defer`, not
     `type="module"`. One blocking tag somewhere is not enough: the page in
     front of the user is the one whose tag decides.
  2. the page that reaches it actually loads it — through its own markup or
     the layout it extends, not through some other layout.
  3. it is loaded from `<head>`. Blocking alone only narrows the window:
     `_app_scripts.html` sits at the end of `<body>`, AFTER the content
     block, so a helper loaded there is parsed after the inline script that
     calls it and the ordering is still only probabilistic. `<head>` is what
     makes it structural. `HEAD_EXEMPT` below records the globals that
     predate this rule; it may shrink, never grow.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "app/web/templates"
STATIC_JS = ROOT / "app/web/static/js"

# Shared globals still loaded from the end of <body> rather than from <head>.
# What is left here are page-feature COMPONENTS (27-115 KB, all but one of
# them touching the DOM), not helpers: each is reached from a mount block or
# behind a `window.X ? … : ""` guard, so losing the race costs a panel or a
# band, never the page. Moving one means loading a page's whole feature module
# into every page's <head> — a different, costlier change than the three pure
# helpers in _shared_globals.html.
#
# AgnesKindGlyph was in this set and should not have been: /admin/users calls
# `AgnesKindGlyph.groupGlyph()` unguarded from its `GET /api/users` handler,
# so it was the same blank-table ReferenceError as AgnesIdentity, one call
# deeper. It is loaded from <head> now. AgnesTablePolicy is the nearest thing
# left — guarded, so it degrades to a missing per-table band on three pages
# rather than throwing — and it is loaded per page, not app-wide, so closing
# it means a `head_extra` tag on each.
#
# Nothing may be ADDED here: a new shared global that inline page scripts call
# is loaded from <head>.
HEAD_EXEMPT = {
    "AgnesLinkedApps",
    "AgnesMcpBuilder",
    "AgnesPackageDrawer",
    "AgnesTablePolicy",
}

# `window.AgnesFoo = {...}` / `window.AgnesFoo = function` — how every shared
# helper in static/js publishes itself.
DEFINES = re.compile(r"\bwindow\.(Agnes\w+)\s*=(?!=)")
SCRIPT_TAG = re.compile(r"<script\b([^>]*)>", re.IGNORECASE)
# The src is a Jinja call (`src="{{ static_url('js/identity.js') }}"`), so the
# file name is read out of the attribute text rather than by parsing a URL.
HAS_SRC = re.compile(r"\bsrc\s*=", re.IGNORECASE)
JS_NAME = re.compile(r"([A-Za-z0-9_.\-]+\.js)\b")
DEFER = re.compile(r"\bdefer\b", re.IGNORECASE)
MODULE = re.compile(r"""\btype\s*=\s*["']module["']""", re.IGNORECASE)
INLINE_BLOCK = re.compile(r"<script\b(?![^>]*\bsrc\s*=)[^>]*>(.*?)</script>", re.IGNORECASE | re.DOTALL)
REFERENCES = re.compile(r"\b(?:window\.)?(Agnes\w+)\b")
LINE_COMMENT = re.compile(r"//[^\n]*")
BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
HEAD_SPAN = re.compile(r"<head\b[^>]*>.*?</head>", re.IGNORECASE | re.DOTALL)
HEAD_EXTRA_BLOCK = re.compile(r"\{%-?\s*block\s+head_extra\s*-?%\}(.*?)\{%-?\s*endblock", re.DOTALL)
INCLUDE = re.compile(r"""\{%-?\s*include\s+["']([^"']+)["']""")
EXTENDS = re.compile(r"""\{%-?\s*extends\s+["']([^"']+)["']""")


def _templates() -> dict[str, str]:
    """template path (as `{% include %}` spells it) -> source."""
    return {
        str(tpl.relative_to(TEMPLATES)): tpl.read_text(encoding="utf-8") for tpl in sorted(TEMPLATES.rglob("*.html"))
    }


def _head_extra_is_head(sources: dict[str, str]) -> bool:
    slots = [
        (name, m.start())
        for name, src in sources.items()
        if HEAD_SPAN.search(src)
        for m in HEAD_EXTRA_BLOCK.finditer(src)
    ]
    head_spans = {name: [m.span() for m in HEAD_SPAN.finditer(src)] for name, src in sources.items()}
    return bool(slots) and all(_in_head(name, off, head_spans, set()) for name, off in slots)


def _head_spans(sources: dict[str, str]) -> dict[str, list[tuple[int, int]]]:
    spans = {name: [m.span() for m in HEAD_SPAN.finditer(src)] for name, src in sources.items()}
    if _head_extra_is_head(sources):
        for name, src in sources.items():
            if not HEAD_SPAN.search(src):
                spans[name].extend(m.span(1) for m in HEAD_EXTRA_BLOCK.finditer(src))
    return spans


def _head_scope(sources: dict[str, str]) -> set[str]:
    """Templates whose WHOLE body is parsed inside <head>.

    A partial qualifies when every `{% include %}` of it sits in a head region
    of the including template — which is itself either a literal <head>…</head>
    span or another template already known to be head-scoped. Iterated to a
    fixpoint so a partial included only from another head-only partial counts.
    """
    spans = _head_spans(sources)
    sites: dict[str, list[tuple[str, int]]] = {}
    for name, src in sources.items():
        for m in INCLUDE.finditer(src):
            sites.setdefault(m.group(1), []).append((name, m.start()))

    scope: set[str] = set()
    for _ in range(len(sources) + 1):
        grown = {
            partial
            for partial, places in sites.items()
            if partial not in scope and places and all(_in_head(host, off, spans, scope) for host, off in places)
        }
        if not grown:
            break
        scope |= grown
    return scope


def _in_head(template: str, offset: int, spans: dict[str, list[tuple[int, int]]], scope: set[str]) -> bool:
    if template in scope:
        return True
    return any(start <= offset < end for start, end in spans.get(template, []))


class Tag:
    """One `<script src>` tag: which file, deferred or not, in <head> or not."""

    def __init__(self, template: str, js: str, deferred: bool, in_head: bool) -> None:
        self.template, self.js, self.deferred, self.in_head = template, js, deferred, in_head


def _script_tags(sources: dict[str, str]) -> list[Tag]:
    scope = _head_scope(sources)
    spans = _head_spans(sources)
    tags: list[Tag] = []
    for name, src in sources.items():
        for m in SCRIPT_TAG.finditer(src):
            attrs = m.group(1)
            if not HAS_SRC.search(attrs):
                continue
            js = JS_NAME.search(attrs)
            if not js:
                continue
            tags.append(
                Tag(
                    template=name,
                    js=js.group(1),
                    deferred=bool(DEFER.search(attrs)) or bool(MODULE.search(attrs)),
                    in_head=_in_head(name, m.start(), spans, scope),
                )
            )
    return tags


def _definitions() -> dict[str, str]:
    """global name -> the static/js file that assigns it."""
    out: dict[str, str] = {}
    for js in sorted(STATIC_JS.rglob("*.js")):
        for name in DEFINES.findall(js.read_text(encoding="utf-8")):
            out.setdefault(name, js.name)
    return out


def _closure(page: str, sources: dict[str, str]) -> set[str]:
    """Every template whose markup ends up in `page`'s document: the page, the
    layouts it extends, and everything any of them includes."""
    seen: set[str] = set()
    todo = [page]
    while todo:
        name = todo.pop()
        if name in seen or name not in sources:
            continue
        seen.add(name)
        todo.extend(EXTENDS.findall(sources[name]))
        todo.extend(INCLUDE.findall(sources[name]))
    return seen


def _inline_references(src: str) -> set[str]:
    found: set[str] = set()
    for body in INLINE_BLOCK.findall(src):
        body = LINE_COMMENT.sub("", BLOCK_COMMENT.sub("", body))
        found.update(REFERENCES.findall(body))
    return found


def _reached_globals(sources: dict[str, str]) -> list[tuple[str, str, str]]:
    """(template, global name, defining js file) for every inline reference to
    a global some static/js file publishes."""
    defined_in = _definitions()
    out: list[tuple[str, str, str]] = []
    for name, src in sources.items():
        for ref in sorted(_inline_references(src)):
            js = defined_in.get(ref)
            if js:
                out.append((name, ref, js))
    return out


def test_no_inline_page_script_reaches_a_deferred_global():
    sources = _templates()
    tags = _script_tags(sources)
    deferred_tags: dict[str, list[str]] = {}
    for tag in tags:
        if tag.deferred:
            deferred_tags.setdefault(tag.js, []).append(tag.template)

    racing = [
        f"{tpl}: {ref} (from {js}, loaded deferred by {', '.join(sorted(set(deferred_tags[js])))})"
        for tpl, ref, js in _reached_globals(sources)
        if js in deferred_tags
    ]

    assert not racing, (
        "These inline template scripts reach a global that does not exist until "
        "after parsing, so whether they work is decided by a race:\n  "
        + "\n  ".join(racing)
        + "\n\nDrop `defer` from EVERY <script src> tag that loads that file — one "
        "blocking tag elsewhere does not help the page that carries the deferred "
        "one — or stop calling it from an inline block."
    )


def test_every_page_loads_the_globals_its_inline_scripts_reach():
    """Blocking is only a property of the tag that the page in front of the
    user actually carries. A helper loaded by the other base layout, or by a
    page that happens to sit next door, is not loaded here at all."""
    sources = _templates()
    loaded_by: dict[str, set[str]] = {}
    for tag in _script_tags(sources):
        loaded_by.setdefault(tag.template, set()).add(tag.js)

    missing: list[str] = []
    for tpl, ref, js in _reached_globals(sources):
        # Partials are reached through their host, which supplies the layout;
        # judge the pages, which are what a browser is actually served.
        if tpl.startswith("_"):
            continue
        if not any(js in loaded_by.get(member, set()) for member in _closure(tpl, sources)):
            missing.append(f"{tpl}: {ref} (from {js}, which this page never loads)")

    assert not missing, (
        "These inline template scripts reach a global no script tag in their own "
        "document loads — neither the page nor the layout it extends:\n  " + "\n  ".join(missing)
    )


def test_a_shared_global_reached_inline_is_loaded_from_head():
    """`_app_scripts.html` is included at the END of <body>, after the content
    block, so a helper loaded there is parsed AFTER the inline script calling
    it. Blocking narrows that window; <head> is what removes it."""
    sources = _templates()
    body_loaded = {tag.js for tag in _script_tags(sources) if not tag.in_head}

    late = sorted(
        {
            f"{ref} (from {js}, loaded at the end of <body>)"
            for _, ref, js in _reached_globals(sources)
            if js in body_loaded and ref not in HEAD_EXEMPT
        }
    )

    assert not late, (
        "These shared globals are reached from an inline page script but loaded "
        "after it, at the end of <body>:\n  "
        + "\n  ".join(late)
        + "\n\nLoad them from app/web/templates/_shared_globals.html, which both base "
        "layouts include from <head>."
    )


def test_the_head_exemptions_are_all_still_real():
    """An exemption that no longer describes anything is a licence nobody
    revoked. HEAD_EXEMPT may shrink, so make shrinking the failing state."""
    sources = _templates()
    body_loaded = {tag.js for tag in _script_tags(sources) if not tag.in_head}
    still_late = {ref for _, ref, js in _reached_globals(sources) if js in body_loaded}
    stale = sorted(HEAD_EXEMPT - still_late)
    assert not stale, (
        "These names are listed in HEAD_EXEMPT but no longer need it — they are "
        f"either loaded from <head> now or no longer reached inline: {stale}. "
        "Delete them from the set."
    )


def test_the_definitions_and_the_tags_are_actually_being_found():
    """A scan that silently matches nothing would pass forever. These two are
    the globals the defect was found in; they must stay visible to the scan,
    and they must stay in the head partial."""
    defined_in = _definitions()
    assert defined_in.get("AgnesIdentity") == "identity.js"
    assert defined_in.get("AgnesTime") == "datetime.js"

    sources = _templates()
    assert "_shared_globals.html" in _head_scope(sources), (
        "_shared_globals.html is no longer included from <head> in every layout "
        "that includes it — which is the entire reason the partial exists."
    )
    head_tags = {tag.js for tag in _script_tags(sources) if tag.in_head and not tag.deferred}
    assert {"identity.js", "datetime.js"} <= head_tags

    assert _inline_references((TEMPLATES / "admin_users.html").read_text(encoding="utf-8")) >= {
        "AgnesIdentity",
        "AgnesTime",
    }


def test_a_page_head_extra_block_counts_as_head_only_while_the_layouts_render_it_there():
    layout = (
        "<html><head>{% block head_extra %}{% endblock %}</head><body>{% block content %}{% endblock %}</body></html>"
    )
    page = (
        '{% extends "layout.html" %}{% block head_extra %}<script src="early.js"></script>{% endblock %}'
        '{% block content %}<script src="late.js"></script>{% endblock %}'
    )
    tags = {tag.js: tag.in_head for tag in _script_tags({"layout.html": layout, "page.html": page})}
    assert tags == {"early.js": True, "late.js": False}

    body_slot = layout.replace(
        "<head>{% block head_extra %}{% endblock %}</head><body>",
        "<head></head><body>{% block head_extra %}{% endblock %}",
    )
    tags = {tag.js: tag.in_head for tag in _script_tags({"layout.html": body_slot, "page.html": page})}
    assert tags == {"early.js": False, "late.js": False}
    assert _head_extra_is_head(_templates())
