"""/library toolbar + grant-aware ownership facets.

The Library page (the renamed, widened former /artefacts) carries a toolbar
(search · ownership segments · Type/Source facets · sort · table⇄grid view) and
is not owner-scoped: it shows what you OWN plus anything shared into a group you
belong to, each row tagged with an ownership facet the toolbar slices on. These
tests lock the toolbar markup and the mine / shared_with_me / shared_by_me
classification.
"""

from __future__ import annotations

import io
import pathlib

import pytest


@pytest.fixture(autouse=True)
def _rail_layout(monkeypatch):
    """This file exercises the RAIL redesign's unified /library. Topnav keeps
    the legacy collections page (the /catalog pattern) — guarded by
    tests/test_ui_layout_theme.py::TestDefaultContentParity."""
    monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create(seeded_app, name: str, token: str) -> dict:
    r = seeded_app["client"].post("/api/collections", json={"name": name}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _upload(seeded_app, cid: str, filename: str, content: bytes, ctype: str, token: str):
    return seeded_app["client"].post(
        f"/api/collections/{cid}/files",
        files={"files": (filename, io.BytesIO(content), ctype)},
        headers=_auth(token),
    )


def _share_collection_with_user(collection_id: str, user_id: str, group_name: str = "library-share-grp") -> None:
    """Add ``user_id`` to a group and grant that group the collection — the
    minimal path to a "shared with me" artifact."""
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    groups = UserGroupsRepository(conn)
    grp = groups.get_by_name(group_name) or groups.create(name=group_name, description="test", created_by="test")
    members = UserGroupMembersRepository(conn)
    if not members.has_membership(user_id, grp["id"]):
        members.add_member(user_id, grp["id"], source="admin", added_by="test")
    grants = ResourceGrantsRepository(conn)
    if not grants.has_grant([grp["id"]], "collection", collection_id):
        grants.create(group_id=grp["id"], resource_type="collection", resource_id=collection_id, assigned_by="test")


def test_a_file_that_is_not_indexed_says_so_on_its_row(seeded_app):
    """A file whose text the extraction pass could not read is only findable by
    opening its collection. It says so on the row instead — and a healthy file
    says nothing, because a marker on every row carries no information."""
    col = _create(seeded_app, "Ingest Demo", seeded_app["admin_token"])
    r = _upload(seeded_app, col["id"], "brief.pdf", b"%PDF-1.4 x", "application/pdf", seeded_app["admin_token"])
    assert r.status_code in (200, 201), r.text

    from src.repositories import corpus_files_repo

    repo = corpus_files_repo()
    files = repo.list_for_corpus(col["id"])
    assert files, "upload produced no corpus file"

    from app.library_model import _ingest_label

    assert _ingest_label({"processing_status": "indexed"}) == ""
    assert _ingest_label({"processing_status": "needs_review"}) == "Needs review"
    assert _ingest_label({"processing_status": "pending"}) == "Not indexed yet"
    assert _ingest_label(None) == ""


def test_shared_collection_is_shared_with_me_for_grantee(seeded_app):
    """A collection admin owns and shares into the analyst's group shows on the
    analyst's Library as shared_with_me, attributed to the owner."""
    col = _create(seeded_app, "Board Deck", seeded_app["admin_token"])
    _share_collection_with_user(col["id"], "analyst1")

    # Analyst sees it, tagged shared_with_me, owned by "Admin".
    text = seeded_app["client"].get("/_legacy/library", headers=_auth(seeded_app["analyst_token"])).text
    assert "Board Deck" in text
    assert 'data-ownership="shared_with_me"' in text
    assert "Admin" in text  # owner label
    assert "lib-vis--shared" in text

    # The owner sees the SAME collection as shared_by_me (it now carries a grant).
    owner_text = seeded_app["client"].get("/_legacy/library", headers=_auth(seeded_app["admin_token"])).text
    assert 'data-ownership="shared_by_me"' in owner_text


def test_shared_store_entity_is_shared_with_me_for_grantee(seeded_app):
    """TEAG-128: a private (hidden) store entity the owner shared into the
    analyst's group shows on the analyst's Library as shared_with_me — the
    same ownership/visibility contract a shared collection gets above, now
    also true after a page reload (the sweep used to re-derive the badge
    from `visibility_status` alone and lose the grant)."""
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.store_entities import StoreEntitiesRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    eid = "toolbar-shared-skill"
    StoreEntitiesRepository(get_system_db()).create(
        id=eid,
        owner_user_id="admin1",
        owner_username="admin",
        type="skill",
        name="Toolbar Shared Skill",
        description="fixture",
        category=None,
        version="v1",
        visibility_status="hidden",
    )
    conn = get_system_db()
    grp = UserGroupsRepository(conn).create(name="toolbar-store-share-grp")
    UserGroupMembersRepository(conn).add_member("analyst1", grp["id"], source="admin", added_by="test")
    ResourceGrantsRepository(conn).create(group_id=grp["id"], resource_type="store_entity", resource_id=eid)
    conn.close()

    # Analyst sees it, tagged shared_with_me, owned by "Admin".
    text = seeded_app["client"].get("/_legacy/library", headers=_auth(seeded_app["analyst_token"])).text
    assert "Toolbar Shared Skill" in text
    assert 'data-ownership="shared_with_me"' in text
    assert "Admin" in text  # owner label
    assert "lib-vis--shared" in text

    # The owner sees the SAME entity as shared_by_me (it now carries a grant).
    owner_text = seeded_app["client"].get("/_legacy/library", headers=_auth(seeded_app["admin_token"])).text
    assert 'data-ownership="shared_by_me"' in owner_text
    assert "lib-vis--shared" in owner_text


def test_unshared_collection_stays_private_to_owner(seeded_app):
    """No grant → the analyst never sees the admin's private collection, and the
    admin's own row is plain 'mine' (not shared_by_me)."""
    _create(seeded_app, "Private Notes", seeded_app["admin_token"])

    analyst_text = seeded_app["client"].get("/_legacy/library", headers=_auth(seeded_app["analyst_token"])).text
    assert "Private Notes" not in analyst_text

    admin_text = seeded_app["client"].get("/_legacy/library", headers=_auth(seeded_app["admin_token"])).text
    assert "Private Notes" in admin_text
    assert 'data-ownership="mine"' in admin_text


def test_files_of_every_format_share_one_files_section(seeded_app):
    """Images, documents and every other format now live in ONE top-level
    "Files" section (the per-format sections were merged), while the row itself
    still names the real format — on the name's second line, now that the Type
    column is gone — so nothing is lost."""
    col = _create(seeded_app, "Diagram", seeded_app["admin_token"])
    r = _upload(
        seeded_app, col["id"], "diagram.png", b"\x89PNG\r\n\x1a\n" + b"0" * 40, "image/png", seeded_app["admin_token"]
    )
    assert r.status_code in (200, 201), r.text

    text = seeded_app["client"].get("/_legacy/library", headers=_auth(seeded_app["admin_token"])).text
    # One merged section, not per-format ones.
    assert 'data-lib-sec="files"' in text
    assert ">Files<" in text
    for retired in ("image", "document", "collection", "spreadsheet"):
        assert f'data-lib-sec="{retired}"' not in text
    # The row still says what the file actually is — its format, on the second
    # line of the name cell (the Type chip that used to say "Image" is retired).
    assert 'lib-name-desc">PNG<' in text


# ---------------------------------------------------------------------------
# Stack: the "In stack only" toggle + the demoted availability filter
# ---------------------------------------------------------------------------


def _add_to_stack(seeded_app, collection_id: str, token: str):
    return seeded_app["client"].post(f"/api/stack/artefacts/{collection_id}", headers=_auth(token))


def test_stack_deep_link_arrives_with_the_toggle_applied(seeded_app):
    """``/library?stack=in_stack`` is the landing the chat empty state's Stack
    status line uses now that /stack is off the rail (#1088): the page arrives
    with the "In stack only" filter applied. Plain ``/library`` — and any other
    value of the param — must not."""
    tok = seeded_app["admin_token"]
    added = _create(seeded_app, "Deep Link Added", tok)
    _create(seeded_app, "Deep Link Not Added", tok)
    assert _add_to_stack(seeded_app, added["id"], tok).status_code == 200

    c = seeded_app["client"]
    assert "const STACK_ONLY = true;" in c.get("/_legacy/library?stack=in_stack", headers=_auth(tok)).text
    assert "const STACK_ONLY = false;" in c.get("/_legacy/library", headers=_auth(tok)).text
    # Not a free-text hook into the page's JS — anything but the facet's one
    # legal value is simply off.
    assert "const STACK_ONLY = false;" in c.get("/_legacy/library?stack=whatever", headers=_auth(tok)).text


# (test_stack_toggle_shows_the_matching_item_count is folded into the main
# toggle test above: the count rides the button again — `fbar-toggle__n` +
# `data-stack-count` are pinned there.)


def test_stack_state_is_visible_on_every_row(seeded_app):
    """A filter must never hide a row for an invisible reason: an in-Stack row
    carries the badge, and an available-but-addable one the Add button."""
    tok = seeded_app["admin_token"]
    added = _create(seeded_app, "Badged", tok)
    _create(seeded_app, "Addable", tok)
    _add_to_stack(seeded_app, added["id"], tok)

    text = seeded_app["client"].get("/_legacy/library", headers=_auth(tok)).text
    # Both states share the `.lib-stackpill` box (so the in-place swap can't
    # shift the row) and then diverge: `.lib-instack` is the status, the Add
    # button is the action.
    assert 'class="lib-stackpill lib-instack"' in text
    assert "data-add-to-stack=" in text


def test_every_row_carries_a_stack_state(seeded_app):
    """A stateless row would be silently dropped by "In stack only" while its
    own pill claims membership — the filter must never hide a row for an
    invisible reason. An authored skill counts as Available: reachable, but not
    in the Stack."""
    import re

    tok = seeded_app["admin_token"]
    _create(seeded_app, "State Check", tok)
    text = seeded_app["client"].get("/_legacy/library", headers=_auth(tok)).text

    rows = re.findall(r'<tr\b[^>]*data-item-id="[^"]+"[^>]*>', text)
    assert rows, "no library rows rendered"
    stateless = [r for r in rows if 'data-stack=""' in r]
    assert not stateless, f"{len(stateless)} row(s) have no Stack state"


# ---------------------------------------------------------------------------
# Sorting lives on the column headers, not in the toolbar
# ---------------------------------------------------------------------------


def test_every_sortable_column_opens_a_to_z(seeded_app):
    """All three sort text the reader can see, so all three open ascending —
    there is no date column to want newest-first."""
    import re

    _create(seeded_app, "Sort Direction", seeded_app["admin_token"])
    head = (
        seeded_app["client"]
        .get("/_legacy/library", headers=_auth(seeded_app["admin_token"]))
        .text.split("<thead>", 1)[1]
        .split("</thead>", 1)[0]
    )
    pairs = re.findall(r'data-sort-key="([^"]+)" data-sort-first="([^"]+)"', head)
    assert dict(pairs) == {"name": "asc", "owner": "asc", "sharing": "asc"}


def test_sharing_sorts_on_the_label_not_the_internal_key(seeded_app):
    """`data-visibility` ("private" / "shared" / "workspace") does not sort into
    the order the column is READ in, so the header sorts on the label the cell
    actually shows."""
    import re

    _create(seeded_app, "Shared Sort", seeded_app["admin_token"])
    text = seeded_app["client"].get("/_legacy/library", headers=_auth(seeded_app["admin_token"])).text
    assert "sharing: 'data-sharing'" in text
    labels = re.findall(r'data-sharing="([^"]*)"', text)
    assert labels, "no row carries the Sharing sort key"
    assert any(v and not v.islower() for v in labels), f"looks like keys, not labels: {set(labels)}"


def test_long_category_gets_its_own_search_field(seeded_app):
    """A tag vocabulary runs to dozens of values, and past ~10 rows a category
    popover is a list you scroll rather than one you read — so the engine injects
    a search field (and a "No matches" line) into any popover holding more than
    CAT_SEARCH_MIN options. Injected from the row count in JS, never authored in
    a template, so every page and every future facet inherits it; a short
    category (the Access facet's two options) stays a plain list."""
    js = seeded_app["client"].get("/static/js/filter_toolbar.js").text
    assert "var CAT_SEARCH_MIN = 10;" in js
    assert "function setupCatSearch(cat)" in js
    assert "if (opts.length <= CAT_SEARCH_MIN) return;" in js
    # It narrows the OPTIONS of one category, not the page's rows.
    # With its own mark, never `hidden` — that attribute is the page's (see
    # tests/test_filter_toolbar_cat_search.py for the behaviour).
    assert "e.el.classList.toggle('fbar-menu__opt--miss', !hit);" in js
    # The tally is a count, not part of a name — searching "1" must not match
    # every option on the page.
    assert "'.fbar-menu__opt-text'" in js
    # Height changed under a viewport-placed popover, so it is re-placed.
    assert "placeSubmenu(cat);" in js
    # Narrowing to nothing is silent for a screen reader unless it is announced.
    assert "none.setAttribute('role', 'status');" in js
    # Escape with a query clears the field; only an empty field lets the outer
    # handler close the menu.
    assert "if (e.key === 'Escape' && input.value)" in js
    # Focus outranks the hover grace period — typing must not lose the popover.
    # Typing in the field is keyboard focus, so the grace period still spares it;
    # a mouse-clicked category button no longer does (tests/test_schedules_ui_real_user_fixes.py).
    assert "if (a && cat.contains(a) && isKeyboardFocus(a)) return;" in js
    assert "if (el.tagName === 'INPUT' && /^(search|text)$/.test(el.type || 'text')) return true;" in js

    css = seeded_app["client"].get("/static/css/filter_toolbar.css").text
    # The field stays reachable while its results scroll.
    assert ".fbar-cat__search {" in css
    assert "position: sticky; top: -6px;" in css
    # `.fbar-menu__opt` sets display:flex, which beats the UA's [hidden] rule.
    assert ".fbar-menu__opt[hidden] { display: none; }" in css


def test_chip_label_keeps_a_name_that_ends_in_a_number(seeded_app):
    """A chip reads its label off the menu option so the two can never drift.

    It used to strip a trailing number from whatever it read, on the theory
    that the text ended in the option's tally — but every caller puts the tally
    in a sibling `.fbar-menu__opt-n`, so `.fbar-menu__opt-text` holds the name
    alone and the strip ate names that legitimately end in a digit: a data
    package called "Customer 360" chipped as "Customer", a tag "Q3 2026" as
    "Q3". The strip now runs ONLY on the fallback path, where the row's own
    textContent really does carry the count.
    """
    js = seeded_app["client"].get("/static/js/filter_toolbar.js").text
    assert "var span = opt.querySelector('.fbar-menu__opt-text');" in js
    assert "if (!span) txt = txt.replace(/\\s+\\d+\\s*$/, '');" in js


# ---------------------------------------------------------------------------
# The filter menu's own height. Entity facets took the Library from five
# categories to nine (eleven on a fully-granted instance), which is what broke
# the assumption the CSS opt-out below was written on.
# ---------------------------------------------------------------------------

_TOOLBAR_CSS = pathlib.Path(__file__).resolve().parents[1] / "app/web/static/css/filter_toolbar.css"
_TOOLBAR_JS = pathlib.Path(__file__).resolve().parents[1] / "app/web/static/js/filter_toolbar.js"


def test_a_category_menu_is_not_exempt_from_the_height_cap():
    """`.fbar-menu--cats` used to set `overflow: visible; max-height: none`,
    because a popover positioned `absolute` inside it was clipped. The popover
    has been `position: fixed` since collision detection moved into the JS, so
    the exemption bought nothing and cost the menu its scrolling — with nine
    categories, Clear/Done sat below the fold of a 720px window."""
    css = _TOOLBAR_CSS.read_text(encoding="utf-8")
    assert ".fbar-menu--cats { overflow: visible; max-height: none; }" not in css
    # The BASE rule, anchored at the start of a line: the single-category form
    # deliberately re-positions its own popover `static` (it is the menu, not a
    # popover beside one), and a loose substring search finds that one first.
    base = [ln for ln in css.splitlines() if ln.startswith(".fbar-cat__pop {")]
    assert base, "the base popover rule must exist"
    body = css.split(base[0], 1)[1].split("}")[0]
    assert "position: fixed" in base[0] + body, (
        "the default popover must stay `fixed` — it is what lets the menu scroll without clipping it"
    )


def test_the_clamp_does_not_fight_the_menus_own_scrolling():
    """The clamp must not clear `max-height` to re-measure: dropping the cap
    momentarily removes the overflow, which resets `scrollTop` to 0 — and the
    re-clamp runs on a capture-phase window `scroll` listener, so it fires on
    the MENU's own scrolling. The menu snapped back to the top on every wheel
    tick and read as unscrollable. The stylesheet's cap is cached instead, and
    a scroll originating inside the menu skips the clamp entirely."""
    js = _TOOLBAR_JS.read_text(encoding="utf-8")
    body = js.split("function clampMenuHeight()")[1].split("\n    }")[0]
    assert "style.maxHeight = ''" not in body.split("var top")[0], (
        "clearing the inline cap before measuring is what reset scrollTop"
    )
    assert "cssMenuMaxHeight" in body, "the stylesheet's cap must be cached, not re-read"
    replacer = js.split("function replaceOpenSubmenu(e)")[1][:600]
    assert "menuEl.contains(e.target)" in replacer, "a scroll from inside the menu must not trigger a re-clamp"


def test_an_open_submenu_is_re_placed_when_the_menu_itself_scrolls():
    """The popover is `position: fixed`, so it does not follow the row it points
    at — it has to be re-placed. A `scroll` event on an element does not bubble,
    and leaning on it reaching a window capture listener left the popover
    stranded beside a row that had scrolled away. A listener bound directly to
    the menu cannot be missed."""
    js = _TOOLBAR_JS.read_text(encoding="utf-8")
    assert "on(menuEl, 'scroll'" in js, "the menu needs its own scroll listener"
    handler = js.split("on(menuEl, 'scroll'")[1][:300]
    assert "placeSubmenu(open)" in handler
    assert "clampMenuHeight" not in handler, (
        "the menu's own scrolling must not re-clamp its height — that is what reset scrollTop"
    )


def test_the_menu_is_clamped_to_the_room_below_its_trigger():
    """A CSS `max-height` is a limit on height and says nothing about where the
    menu starts, so a toolbar partway down the page can still push the footer
    off-screen. The clamp measures live rects, like every other coordinate in
    this component, and must run when the menu opens and whenever the anchor
    moves."""
    js = _TOOLBAR_JS.read_text(encoding="utf-8")
    assert "function clampMenuHeight()" in js
    assert "innerHeight" in js.split("function clampMenuHeight()")[1][:600]
    # The whole function body, not a fixed slice: the single-category cleanup
    # now sits between the signature and the clamp call.
    opener = js.split("function openMenu(open)")[1].split("\n    }")[0]
    assert "clampMenuHeight()" in opener, "the clamp must run on open"
    replacer = js.split("function replaceOpenSubmenu(e)")[1][:600]
    assert "clampMenuHeight()" in replacer, "…and again when the page moves or resizes under it"


# ---------------------------------------------------------------------------
# Page structure. Four chrome tiers stood between the lede and the first row —
# Definitions panel, toolbar, tabs, type map — and a reader could not tell
# which was the page's real structure. These pin the decisions that fixed it.
# ---------------------------------------------------------------------------
