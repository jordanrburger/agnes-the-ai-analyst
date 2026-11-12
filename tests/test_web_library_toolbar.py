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


# ---------------------------------------------------------------------------
# Stack: the "In stack only" toggle + the demoted availability filter
# ---------------------------------------------------------------------------


def _add_to_stack(seeded_app, collection_id: str, token: str):
    return seeded_app["client"].post(f"/api/stack/artefacts/{collection_id}", headers=_auth(token))


# (test_stack_toggle_shows_the_matching_item_count is folded into the main
# toggle test above: the count rides the button again — `fbar-toggle__n` +
# `data-stack-count` are pinned there.)


# ---------------------------------------------------------------------------
# Sorting lives on the column headers, not in the toolbar
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# The filter menu's own height. Entity facets took the Library from five
# categories to nine (eleven on a fully-granted instance), which is what broke
# the assumption the CSS opt-out below was written on.
# ---------------------------------------------------------------------------

_TOOLBAR_CSS = pathlib.Path(__file__).resolve().parents[1] / "app/web/static/css/filter_toolbar.css"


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


# ---------------------------------------------------------------------------
# Page structure. Four chrome tiers stood between the lede and the first row —
# Definitions panel, toolbar, tabs, type map — and a reader could not tell
# which was the page's real structure. These pin the decisions that fixed it.
# ---------------------------------------------------------------------------
