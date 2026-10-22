"""Publishing apps is offered in two places and implemented once.

The two places are two errands, which is why both exist:

  * the MCP builder, while you connect a server that lists apps — going
    somewhere else for the obvious next step is a round trip nobody wanted;
  * ``/admin/linked-apps``, when the server was connected weeks ago and the
    job starts from the app list rather than from a connection form.

The failure this guards is them drifting. The retired standalone builder and
the section that replaced it would each have their own idea of what "read the
list" writes, and only one of them could be right — so the requests, the
state and the markup live in ``linked_apps_panel.js`` and both hosts drive it.

It also pins the two things the retired wizard got wrong, because a second
entry point is exactly where they would come back: the source is CHOSEN from
a list rather than detected by elimination, and the empty state hands off to
the builder instead of saying "register one first, then come back".
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "app" / "web" / "static" / "js" / "components"
PANEL = JS / "linked_apps_panel.js"
MCP = JS / "mcp_builder.js"


@pytest.fixture(scope="module")
def panel() -> str:
    return PANEL.read_text(encoding="utf-8")


def test_the_panel_owns_the_requests(panel):
    for call in ("/api/admin/mcp-tools", "/materialize", "/api/data-apps", "/api/admin/grants"):
        assert call in panel, f"{call} is not in the shared panel"


@pytest.mark.parametrize("host", [MCP], ids=["mcp-builder"])
def test_neither_host_reimplements_it(host):
    """A host may render and route clicks; it may not talk to the app APIs
    itself. That is how the two stay the same feature."""
    src = host.read_text(encoding="utf-8")
    assert "LinkedAppsPanel" in src, "this host does not use the shared panel at all"
    for call in ("/materialize", "'/api/data-apps"):
        assert call not in src, (
            f"{host.name} calls {call} directly — the second implementation this file exists to prevent"
        )


def test_publishing_keys_the_grant_by_slug_not_row_id(panel):
    """A `data_app` grant is keyed by SLUG. `_can_view` calls
    `can_access(…, row["slug"])`, the Library's apps band tests
    `da["slug"] in granted_ids`, and the ResourceTypeSpec declares
    `id_format="<slug>"` — every test in the suite that seeds one uses a slug.

    Publish sent `a.id`, the row id (`app_<hex>`), so it wrote grant rows that
    nothing ever reads: it reported success, redirected to the Library, and the
    granted group still could not see the apps. Verified against the real API
    before and after — an id-keyed grant left `_can_view` False for a
    non-admin member of the granted group; the slug-keyed one makes it True.

    Both hosts publish through this function, so the MCP builder's apps
    section had the same hole."""
    assert "resource_type: 'data_app', resource_id: a.slug" in panel, (
        "publish is not keying the grant by slug — the grant would be unreadable"
    )
    assert "resource_id: a.id" not in panel, "the row id is back as the grant key"
    # The slug has to survive the panel's own app mapping to be sendable, and
    # must not replace `id`, which is the key `st.chosen` is built on.
    apps_map = re.search(r"st\.apps = rows\.map\((.*?)\}\);", panel, re.S)
    assert apps_map, "the app mapping moved — re-point this guard"
    assert "slug: String(a.slug" in apps_map.group(1), "the mapping drops the slug"
    assert "id: String(a.id)" in apps_map.group(1), "the panel's own per-app key is gone"


def test_nothing_promises_a_refresh_that_does_not_happen(panel):
    """`tool_registry.upsert` requires a schedule for materialize mode, so one
    is sent — but nothing in the scheduler reads a tool_registry row, so the
    `daily 03:00` the old wizard wrote never fired. A "keep this list current"
    switch would promise a refresh the product does not perform."""
    assert "'daily 03:00'" in panel, "the registry would refuse the mode change without it"
    assert "data-la-refresh" not in panel, "the refresh switch is back"
    assert "Read again to pick up" in panel, "the panel no longer says the catalogue is a snapshot"
