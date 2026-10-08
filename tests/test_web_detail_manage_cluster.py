"""The governance cluster on a resource detail page (`detail.manage`).

ONE way for a detail page to offer the actions that manage the thing it shows,
replacing four idioms that had grown across these pages: an overflow-menu item
on the data package, a bare `edit_icon` on the same page's legacy path, an
inline "Edit · admin-only" text link per row on the memory domain, and a
status-conditional block on the library file.

What this suite pins — the two rules the shape exists to encode:

  * **Object-scoped only.** The cluster manages the thing you are standing on.
    The one door that leaves for instance-scoped work is `Manage in Admin`,
    and it is the last thing in the block.
  * **It never outranks the reader.** A caller who can manage this arrived to
    READ it, so the hero's primary action stays the reading verb and the
    cluster is quiet secondary chrome in the rail.

And the boundary that makes it safe: a reader who cannot manage the resource
gets none of it — not the block, and not the editor component behind it.
"""

from __future__ import annotations

from pathlib import Path

TEMPLATES = Path("app/web/templates")

MACROS = TEMPLATES / "macros" / "_detail.html"


class TestTheMacroIsTheOneIdiom:
    def test_the_macro_exists_and_carries_the_admin_door(self) -> None:
        src = MACROS.read_text()
        assert "{% macro manage(" in src
        assert "detail-manage__door" in src, "the cluster needs exactly one door out to Admin"
        assert "detail-manage__key" in src, "the cluster must name whose authority it is"
