"""Library Files section: collections as folders, per-file pages, drag-to-move.

Every file format (images, documents, anything else) shares ONE top-level
"Files" section, with multi-file collections nested inside it as folders:

  - a single-file artifact IS its file — a loose row, draggable into a folder;
  - a multi-file collection is a folder row: a drop target that expands to its
    files, each of which has its own detail page AND its own sharing;
  - non-file kinds (skills, data packages, memory, …) stay separate top-level
    sections and are never drop targets.

Drag-and-drop is `POST /api/collections/{src}/files/{fid}/move`.
"""

from __future__ import annotations
import pytest

import io


@pytest.fixture(autouse=True)
def _rail_layout(monkeypatch):
    """This file exercises the RAIL redesign's unified /library. Topnav keeps
    the legacy collections page (the /catalog pattern) — guarded by
    tests/test_ui_layout_theme.py::TestDefaultContentParity."""
    monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _collection(seeded_app, name: str, token: str) -> dict:
    r = seeded_app["client"].post("/api/collections", json={"name": name}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _upload(
    seeded_app,
    cid: str,
    filename: str,
    token: str,
    content: bytes = b"# doc\n" + b"x" * 300,
    ctype: str = "text/markdown",
):
    return seeded_app["client"].post(
        f"/api/collections/{cid}/files",
        files={"files": (filename, io.BytesIO(content), ctype)},
        headers=_auth(token),
    )


def _files(seeded_app, cid: str, token: str) -> list:
    r = seeded_app["client"].get(f"/api/collections/{cid}/files", headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["files"]


def _folder(seeded_app, name: str, token: str, names=("a.md", "b.md")) -> dict:
    col = _collection(seeded_app, name, token)
    for n in names:
        assert _upload(seeded_app, col["id"], n, token).status_code in (200, 201)
    return col


# ---------------------------------------------------------------------------
# Structure
# ---------------------------------------------------------------------------


def test_group_headers_are_sticky_and_replace_one_another(seeded_app):
    """The band and its column header pin per group. Both offsets read the same
    `--lib-bandh` token so the column header lands exactly under its band, and
    the sticky boxes are the group's own section and table — a sticky table CELL
    is not constrained by its row group, so one table per group is what keeps the
    headers replacing each other instead of stacking up."""
    tok = seeded_app["admin_token"]
    _folder(seeded_app, "Sticky Deck", tok)

    text = seeded_app["client"].get("/library", headers=_auth(tok)).text
    # `top` is the page's top-chrome height: 0px under the column rail (what
    # this test renders), the bar's height under `nav_style: topbar` — one
    # variable, so the band never pins under a bar (Devin Review on #2524).
    assert ".lib-band { position: sticky; top: var(--app-header-height, 0px);" in text
    # Column header lands exactly under its band: the band's own offset (the
    # top-chrome height) plus the band's height.
    assert "position: sticky; top: calc(var(--app-header-height, 0px) + var(--lib-bandh));" in text
    assert "--lib-bandh: 40px;" in text
    assert "height: var(--lib-bandh);" in text
    # Sticky dies inside a scroll container: the primitive's `overflow: hidden`
    # on the table is overridden, the one-frame wrapper clips instead of hiding,
    # and horizontal scroll is scoped to the narrow breakpoint.
    assert ".lib-table { overflow: visible; }" in text
    assert "overflow: clip" in text
    assert "@media (max-width: 980px)" in text
    # A folded group must not leave a column header pinned behind it.
    assert ".lib-group.is-collapsed .lib-tablewrap" in text


def test_grid_view_drops_the_frame_and_the_filled_band(seeded_app):
    """The frame and the FILL are TABLE chrome. In grid view the cards carry
    their own border and background, so the list frame is dropped, the group
    header goes transparent and unpadded, and it stands off its cards by the
    grid's own gap. Which view is on is read off the projected grid being
    visible, so the styling needs no JS of its own. What does NOT come off is
    the pinning — see the sticky test below."""
    tok = seeded_app["admin_token"]
    _folder(seeded_app, "Grid Chrome Deck", tok)

    text = seeded_app["client"].get("/library", headers=_auth(tok)).text
    grid_on = ":has(> .fbar-grid:not([hidden]))"
    # The frame goes.
    assert ".lib-list:has(> .lib-group > .fbar-grid:not([hidden]))" in text
    # The band goes transparent and unbordered — and off the cards by the grid's
    # own gap, which is a token both that padding and the veil's ramp read.
    assert f".lib-group{grid_on} > .lib-band" in text
    assert "background: none; border-bottom: 0; box-shadow: none;" in text
    assert "--lib-band-gap: 14px;" in text
    assert "padding-top: var(--lib-band-gap);" in text
    # No hover fill either — that would put the filled bar back.
    assert f".lib-group{grid_on} > .lib-band .fbar-grouptoggle" in text
    assert "padding-left: 0; padding-right: 0; background: none;" in text
    # Folded → header only, no gap kept for cards that aren't shown.
    assert f".lib-group.is-collapsed{grid_on} > .lib-band" in text
    # …while table view keeps its frame.
    assert ".lib-list { border: 1px solid var(--ds-border);" in text


def test_grid_view_keeps_the_sticky_header_and_veils_it(seeded_app):
    """Grid view pins its group headers exactly as the table does — same box
    (the group's own section), same offset (the viewport top), so switching view
    doesn't move the header. Two things make it work over cards rather than rows:

    · BOTH gaps — band-to-cards and group-to-group — are padding on the GRID,
      and while the grid is folded away the band carries a gap of its own so a
      run of folded groups doesn't close up to bare headings 40px apart. It
      takes the narrower `--lib-band-gap` for that: the wider group gap is sized
      to clear a bordered card's bottom edge, and a folded group has no card.
      Everywhere it is PADDING, never a margin and never on the group: a sticky
      box is confined to its parent's CONTENT box, so group padding does not
      extend the pin and a bottom margin shortens it; either way the outgoing
      header unpins early and leaves a strip of page with no header on it.
    · a frosted veil instead of a fill — a wash of the surface the page actually
      paints (`--ds-surface`, what the index shell puts behind the list, NOT
      `--ds-bg`, which would read as a grey bar over a white page) plus a blur,
      ramped out at both ends, on a pseudo-element so `backdrop-filter` does not
      become the containing block for the cards' fixed row menus.
    """
    tok = seeded_app["admin_token"]
    _folder(seeded_app, "Grid Sticky Deck", tok)

    text = seeded_app["client"].get("/library", headers=_auth(tok)).text
    css = text.split("</style>")[0]
    grid_on = ":has(> .fbar-grid:not([hidden]))"
    # ONE sticky rule, both views — grid never unpins the band.
    # `top` is the page's top-chrome height: 0px under the column rail (what
    # this test renders), the bar's height under `nav_style: topbar` — one
    # variable, so the band never pins under a bar (Devin Review on #2524).
    assert ".lib-band { position: sticky; top: var(--app-header-height, 0px);" in text
    # Nothing unpins the BAND. (The blanket ban this used to be also caught the
    # narrow-viewport rule that unpins the column HEADER, which is a different
    # element solving a different problem: below the shell's breakpoint the
    # scrollport that header resolves against changes and it lands a band-height
    # below where it belongs, covering the first row of its own group.)
    for rule in css.split("}"):
        if "position: static" in rule:
            assert ".lib-band" not in rule, f"the band must never be unpinned: {rule.strip()}"
            assert "thead th" in rule, f"unexpected `position: static`: {rule.strip()}"
    # Both gaps sit inside the grid, so the group's content box runs right up to
    # the next group's band and the handoff is exact.
    assert f".lib-group{grid_on} > .fbar-grid" in text
    assert "--lib-group-gap: 22px;" in text
    assert "padding-bottom: var(--lib-group-gap);" in text
    assert f".lib-group{grid_on}:last-child > .fbar-grid {{ padding-bottom: 0; }}" in text
    # Folded, the band carries the narrower gap in the grid's place — 54px of
    # pitch rather than a bare 40 — and the last group still trails nothing.
    assert f".lib-group.is-collapsed{grid_on} > .lib-band" in text
    assert "padding-bottom: var(--lib-band-gap);" in text
    assert f".lib-group.is-collapsed{grid_on}:last-child > .lib-band" in text
    # Neither of the two things that would shorten the pin may come back.
    assert f".lib-group{grid_on} + .lib-group" not in text
    assert "margin-bottom: var(--lib-band-gap)" not in css
    assert "margin-bottom: var(--lib-group-gap)" not in css
    # The veil: pseudo-element, behind the type, blurred, ramped at both ends,
    # and washed in the colour the page itself paints.
    assert f".lib-group{grid_on} > .lib-band::before" in text
    assert "backdrop-filter: blur(8px);" in text
    assert "background: color-mix(in srgb, var(--ds-surface) 92%, transparent);" in text
    assert "--lib-veil-up: 10px;" in text
    assert "--lib-veil-down: var(--lib-band-gap);" in text
    assert "mask-image: linear-gradient(to bottom, transparent 0, black var(--lib-veil-up)," in text
    # Reduced transparency gets the readability without the glass.
    assert "@media (prefers-reduced-transparency: reduce)" in text


def test_loose_file_is_draggable_and_folder_is_not(seeded_app):
    """Files drag INTO folders; folders don't nest, so they never drag."""
    tok = seeded_app["admin_token"]
    solo = _collection(seeded_app, "Draggable One", tok)
    _upload(seeded_app, solo["id"], "one.md", tok)
    _folder(seeded_app, "Target Folder", tok)
    text = seeded_app["client"].get("/library", headers=_auth(tok)).text
    assert 'draggable="true"' in text
    assert 'draggable="false"' in text


def test_section_count_reflects_the_hierarchy(seeded_app):
    """The Files badge counts TOP-LEVEL entries — a folder counts once, not
    once per file inside it."""
    import re

    tok = seeded_app["admin_token"]
    solo = _collection(seeded_app, "Count Solo", tok)
    _upload(seeded_app, solo["id"], "s.md", tok)
    _folder(seeded_app, "Count Folder", tok, names=("x.md", "y.md", "z.md"))

    text = seeded_app["client"].get("/library", headers=_auth(tok)).text
    m = re.search(r'data-lib-sec="files".*?data-sec-count>(\d+)<', text, re.S)
    assert m, "files section badge not found"
    # 2 top-level entries (one loose file + one folder), not 4 files.
    assert int(m.group(1)) == 2


def test_collections_are_listed_before_loose_files(seeded_app):
    """Inside Files the collections form their own block at the top — the
    containers first, the loose files after them."""
    import re

    tok = seeded_app["admin_token"]
    # Created loose-file-first, so recency order alone would put it on top.
    solo = _collection(seeded_app, "Order Solo", tok)
    _upload(seeded_app, solo["id"], "solo.md", tok)
    _folder(seeded_app, "Order Folder", tok)

    text = seeded_app["client"].get("/library", headers=_auth(tok)).text
    # Scoped to the group's own <tbody> — every group shares one table now, so
    # reading to `</table>` would sweep in the groups below it.
    body = re.search(r'data-lib-sec="files".*?</tbody>', text, re.S)
    assert body, "files section not found"
    rows = re.findall(r'<tr class="lib-row([^"]*)"', body.group(0))
    tops = [r for r in rows if "lib-row--child" not in r]
    # Every folder row precedes every loose-file row.
    kinds = ["folder" if "lib-row--folder" in r else "file" for r in tops]
    assert kinds == sorted(kinds, key=lambda k: 0 if k == "folder" else 1), kinds
    assert "folder" in kinds and "file" in kinds


def test_collection_rows_wear_a_folder_glyph_and_files_do_not(seeded_app):
    """A collection is visually a folder in the Files table; a loose file keeps
    the document glyph, so the two never read as the same kind of thing."""
    import re

    tok = seeded_app["admin_token"]
    solo = _collection(seeded_app, "Glyph Solo", tok)
    _upload(seeded_app, solo["id"], "g.md", tok)
    _folder(seeded_app, "Glyph Folder", tok)

    text = seeded_app["client"].get("/library", headers=_auth(tok)).text
    folder_row = re.search(r'<tr class="lib-row lib-row--folder".*?</tr>', text, re.S)
    file_row = re.search(r'<tr class="lib-row lib-row--file".*?</tr>', text, re.S)
    assert folder_row and file_row
    assert "lib-icon--folder" in folder_row.group(0)
    assert "M4 7.5A1.5 1.5 0 0 1 5.5 6" in folder_row.group(0)  # folder glyph
    assert "lib-icon--folder" not in file_row.group(0)
    assert "M7 4h7l4 4v12H7z" in file_row.group(0)  # single-document glyph


def test_every_row_is_the_link_and_carries_no_open_button(seeded_app):
    """The whole row opens the item — there is no per-row Open button."""
    import re

    tok = seeded_app["admin_token"]
    col = _folder(seeded_app, "Clickable Folder", tok)

    text = seeded_app["client"].get("/library", headers=_auth(tok)).text
    row = re.search(r'<tr class="lib-row lib-row--folder".*?</tr>', text, re.S)
    assert row
    assert f'data-href="/library/{col["slug"]}"' in row.group(0)
    assert ">Open" not in row.group(0)


def test_every_section_shares_one_fixed_column_grid(seeded_app):
    """Each section owns its own <table>, so without a shared colgroup their
    columns drift apart and Type/Sharing/Actions land at a different x per
    section. Fixed layout + one colgroup is what keeps the page on one grid —
    and what makes a nested file row ride its folder's columns exactly."""
    import re

    tok = seeded_app["admin_token"]
    _folder(seeded_app, "Grid Folder", tok)

    text = seeded_app["client"].get("/library", headers=_auth(tok)).text
    assert "table-layout: fixed" in text
    tables = re.findall(r"<table class=\"data-table lib-table\">(.*?)</table>", text, re.S)
    assert tables, "no library tables rendered"
    groups = [re.search(r"<colgroup>.*?</colgroup>", t, re.S) for t in tables]
    assert all(groups), "a section rendered without the shared column grid"
    # Byte-identical colgroup in every section = identical widths everywhere.
    assert len({re.sub(r"\s+", " ", g.group(0)) for g in groups}) == 1


def test_nested_files_use_the_plain_row_with_a_connector(seeded_app):
    """Nesting is carried by indentation + a connector rail, not a tinted band:
    a child row is the same white row as any other, and the last child is marked
    so its rail can stop at the elbow.

    Child rows are never pre-rendered on the index (round 2 of the incident
    fix) — they are fetched lazily from `/library/{slug}/peek` the first time
    the reader expands the folder, so that is what this asserts against."""
    import re

    tok = seeded_app["admin_token"]
    col = _folder(seeded_app, "Connector Folder", tok, names=("c1.md", "c2.md"))

    text = seeded_app["client"].get(f"/library/{col['slug']}/peek", headers=_auth(tok)).text
    kids = re.findall(r'<tr class="lib-row lib-row--file lib-row--child[^"]*"', text)
    assert len(kids) >= 2
    assert any("lib-row--lastchild" in k for k in kids), "last child not marked"
    # Exactly one last-child per folder.
    assert sum(1 for k in kids if "lib-row--lastchild" in k) == 1


def test_sharing_vocabulary_has_one_source():
    """One set of words for who-can-see-this, owned by the server.

    The card used to keep its own map ("Only you" / "Specific groups" /
    "Everyone") against the table's ("Private" / "Shared" / "Workspace"), so most
    rows called their own state something different depending on the view — and
    because that map only knew the three scope keys, a skill pending review
    (correctly "In review" on its row) printed "Only you" on its card, which was
    not a wording difference but a false statement.

    The card now prints `data-sharing` — whatever the server rendered — so review
    states arrive without being enumerated client-side and the views cannot drift.
    """
    from pathlib import Path

    from app.services.artefact_access import VISIBILITY_LABELS

    assert VISIBILITY_LABELS == {
        "private": "Private",
        "shared": "Specific groups",
        # "Everyone", never "Workspace": `workspace` is the internal key, and the
        # product calls that scope the organization everywhere it addresses a user.
        "workspace": "Everyone",
    }

    library = Path("app/web/templates/library.html").read_text(encoding="utf-8")
    # The competing card-side maps are gone for good.
    assert "ACCESS_LABEL" not in library
    assert "ACCESS_TITLE" not in library
    # The card reads the server's word off the row…
    assert "row.dataset.sharing" in library
    # …and a saved share change refreshes that attribute, or the card (and the
    # Sharing column's sort, which reads the same attribute) would go stale.
    upd = library.split("function updateRowVisibility(", 1)[1].split("\n  }", 1)[0]
    assert "row.dataset.sharing = label" in upd


def test_sections_carry_their_detail_page_accent(seeded_app):
    """A type's section is coloured with the SAME --ds-kind-* token its detail
    page hero resolves, so the colour is the type's identity end to end."""
    tok = seeded_app["admin_token"]
    _folder(seeded_app, "Accent Folder", tok)

    text = seeded_app["client"].get("/library", headers=_auth(tok)).text
    assert "--lib-kind: var(--ds-kind-library)" in text
    assert "--lib-kind-soft: var(--ds-kind-library-soft)" in text


# ---------------------------------------------------------------------------
# Per-file detail page + per-file sharing
# ---------------------------------------------------------------------------


def test_file_detail_404s_for_wrong_collection_and_unknown_file(seeded_app):
    tok = seeded_app["admin_token"]
    col = _folder(seeded_app, "Guard Folder", tok)
    other = _folder(seeded_app, "Other Folder", tok)
    fid = _files(seeded_app, col["id"], tok)[0]["file_id"]

    c = seeded_app["client"]
    assert c.get(f"/library/{other['slug']}/f/{fid}", headers=_auth(tok)).status_code == 404
    assert c.get(f"/library/{col['slug']}/f/cf_nope", headers=_auth(tok)).status_code == 404
    # Someone with no access to the parent gets 404, not 403.
    assert c.get(f"/library/{col['slug']}/f/{fid}", headers=_auth(seeded_app["analyst_token"])).status_code == 404


def test_a_single_file_can_be_shared_without_its_folder(seeded_app):
    """The point of per-file sharing: one file goes out, the folder stays put."""
    tok = seeded_app["admin_token"]
    col = _folder(seeded_app, "Mixed Folder", tok)
    fid = _files(seeded_app, col["id"], tok)[0]["file_id"]

    c = seeded_app["client"]
    gs = c.get("/api/sharing/groups", headers=_auth(tok)).json()
    everyone = next(g for g in gs if g["is_everyone"])
    r = c.put(f"/api/sharing/corpus_file/{fid}", json={"group_ids": [everyone["id"]]}, headers=_auth(tok))
    assert r.status_code == 200, r.text
    assert r.json()["visibility"] == "workspace"
    # The folder itself is untouched.
    assert c.get(f"/api/sharing/collection/{col['id']}", headers=_auth(tok)).json()["visibility"] == "private"
    # And the Library shows the file's own state — on its peek row, fetched
    # lazily on expand rather than pre-rendered on the index (round 2 of the
    # incident fix: a folder's files are never listed at index-render time).
    text = c.get(f"/library/{col['slug']}/peek", headers=_auth(tok)).text
    assert 'data-share-type="corpus_file"' in text


def test_sharing_badge_is_a_read_out_when_the_caller_cannot_reshare(seeded_app, monkeypatch):
    """A badge that opens a dialog whose save would 404 is worse than a plain
    read-out, so the control is only rendered for a caller who owns the item.
    An admin-owned collection granted to the analyst's group is readable by
    them — and re-shareable by nobody but its owner."""
    import re

    monkeypatch.setenv("AGNES_INSTANCE_THEME", "paper")
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    tok = seeded_app["admin_token"]
    col = _folder(seeded_app, "Granted Folder", tok)

    conn = get_system_db()
    groups = UserGroupsRepository(conn)
    grp = groups.get_by_name("readers-badge") or groups.create(
        name="readers-badge", description="t", created_by="admin1"
    )
    UserGroupMembersRepository(conn).add_member("analyst1", grp["id"], source="admin", added_by="admin1")
    ResourceGrantsRepository(conn).create(
        group_id=grp["id"], resource_type="collection", resource_id=col["id"], assigned_by="admin1"
    )

    text = seeded_app["client"].get(f"/library/{col['slug']}", headers=_auth(seeded_app["analyst_token"])).text
    # A plain read-out (`<span>`), not the control (`<button>`) — matched on the
    # markup, since the scaffold's stylesheet always carries the editable rule.
    chip = re.search(r'<(span|button)[^>]*class="detail-vis[^"]*"', text)
    assert chip, "the reader still learns who can see this"
    assert chip.group(1) == "span"
    assert "detail-vis--editable" not in chip.group(0)
    assert "data-share-open" not in text
    # Nothing to open, so the dialog is not shipped either.
    assert "js/components/share_dialog.js" not in text


def test_per_file_sharing_is_owner_scoped(seeded_app):
    """A non-owner can neither read nor change a file's sharing (404)."""
    col = _folder(seeded_app, "Owned Folder", seeded_app["admin_token"])
    fid = _files(seeded_app, col["id"], seeded_app["admin_token"])[0]["file_id"]
    other = _auth(seeded_app["analyst_token"])
    c = seeded_app["client"]
    assert c.get(f"/api/sharing/corpus_file/{fid}", headers=other).status_code == 404
    assert c.put(f"/api/sharing/corpus_file/{fid}", json={"group_ids": []}, headers=other).status_code == 404


# ---------------------------------------------------------------------------
# Drag-and-drop move
# ---------------------------------------------------------------------------


def test_move_puts_a_loose_file_into_a_folder_and_tidies_the_husk(seeded_app):
    """Dragging a single-file artifact into a folder must not strand an empty
    collection in the listing — a loose file IS its collection."""
    tok = seeded_app["admin_token"]
    solo = _collection(seeded_app, "Lonely File", tok)
    _upload(seeded_app, solo["id"], "lonely.md", tok)
    folder = _folder(seeded_app, "Home Folder", tok)
    fid = _files(seeded_app, solo["id"], tok)[0]["file_id"]

    c = seeded_app["client"]
    r = c.post(
        f"/api/collections/{solo['id']}/files/{fid}/move",
        json={"target_collection_id": folder["id"]},
        headers=_auth(tok),
    )
    assert r.status_code == 200, r.text
    assert r.json()["source_emptied"] is True
    assert len(_files(seeded_app, folder["id"], tok)) == 3
    # The emptied source is gone from the Library.
    assert "Lonely File" not in c.get("/library", headers=_auth(tok)).text


def test_move_between_folders_keeps_both(seeded_app):
    tok = seeded_app["admin_token"]
    src = _folder(seeded_app, "Src Folder", tok, names=("p.md", "q.md"))
    dst = _folder(seeded_app, "Dst Folder", tok, names=("r.md", "s.md"))
    fid = _files(seeded_app, src["id"], tok)[0]["file_id"]

    r = seeded_app["client"].post(
        f"/api/collections/{src['id']}/files/{fid}/move",
        json={"target_collection_id": dst["id"]},
        headers=_auth(tok),
    )
    assert r.status_code == 200, r.text
    assert r.json()["source_emptied"] is False
    assert len(_files(seeded_app, src["id"], tok)) == 1
    assert len(_files(seeded_app, dst["id"], tok)) == 3


def test_move_rejects_same_collection_and_unknown_target(seeded_app):
    tok = seeded_app["admin_token"]
    col = _folder(seeded_app, "Reject Folder", tok)
    fid = _files(seeded_app, col["id"], tok)[0]["file_id"]
    c = seeded_app["client"]

    r = c.post(
        f"/api/collections/{col['id']}/files/{fid}/move", json={"target_collection_id": col["id"]}, headers=_auth(tok)
    )
    assert r.status_code == 400
    assert r.json()["detail"] == "same_collection"

    r = c.post(
        f"/api/collections/{col['id']}/files/{fid}/move", json={"target_collection_id": "col_nope"}, headers=_auth(tok)
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "target_not_found"


def test_move_requires_access_to_the_target(seeded_app):
    """Both ends are gated — a caller can't push a file into a collection they
    can't reach (and gets 404, never a hint that it exists)."""
    admin, analyst = seeded_app["admin_token"], seeded_app["analyst_token"]
    mine = _folder(seeded_app, "Analyst Folder", analyst)
    theirs = _collection(seeded_app, "Admin Only", admin)
    fid = _files(seeded_app, mine["id"], analyst)[0]["file_id"]

    r = seeded_app["client"].post(
        f"/api/collections/{mine['id']}/files/{fid}/move",
        json={"target_collection_id": theirs["id"]},
        headers=_auth(analyst),
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "target_not_found"


# ---------------------------------------------------------------------------
# Drop one file on another: propose a new collection
# ---------------------------------------------------------------------------


def test_a_file_inside_a_collection_is_not_a_pair_target(seeded_app):
    """A child already lives in a collection, so the gesture that would put a
    file beside it is the move its FOLDER row already offers."""
    import re

    tok = seeded_app["admin_token"]
    _folder(seeded_app, "Children Folder", tok)

    text = seeded_app["client"].get("/library", headers=_auth(tok)).text
    for child in re.findall(r"<tr[^>]*lib-row--child.*?</tr>", text, re.S):
        assert "data-pair-target" not in child


def test_a_file_shared_with_you_is_not_a_pair_target(seeded_app):
    """Pairing MOVES both files, which consumes the single-file collection each
    one sits in. Doing that to a file someone shared with you would delete their
    collection out from under them, so their row offers no pair."""
    import re

    from app.resource_types import ResourceType
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    admin, analyst = seeded_app["admin_token"], seeded_app["analyst_token"]
    theirs = _collection(seeded_app, "Their Loose File", admin)
    _upload(seeded_app, theirs["id"], "theirs.md", admin)

    conn = get_system_db()
    groups = UserGroupsRepository(conn)
    grp = groups.get_by_name("pair-share-grp") or groups.create(name="pair-share-grp", description="t", created_by="t")
    UserGroupMembersRepository(conn).add_member("analyst1", grp["id"], source="admin", added_by="t")
    ResourceGrantsRepository(conn).create(
        group_id=grp["id"],
        resource_type=ResourceType.COLLECTION.value,
        resource_id=theirs["id"],
        assigned_by="admin",
    )

    text = seeded_app["client"].get("/library", headers=_auth(analyst)).text
    row = re.search(r'<tr[^>]*data-item-id="' + theirs["id"] + r'".*?</tr>', text, re.S).group(0)
    assert 'data-ownership="shared_with_me"' in row
    assert "data-pair-target" not in row
    # It can still be moved into a collection of the analyst's own — that is the
    # existing gesture and this changes nothing about it.
    assert 'draggable="true"' in row


def test_grid_cards_mirror_the_pair_hooks_and_name_files_off_the_row(seeded_app):
    """Grid cards are projected from the rows by `buildCard`, so anything the
    gesture reads has to travel with them — and anything it reads that ONLY a row
    carries has to be resolved through the row, or the gesture works in the table
    and fails silently one view switch later.

    Both halves are asserted here because both were real: the pair hook has to be
    mirrored onto the card, and ownership + filename have to be read back off the
    row (a card has no `data-filename`, so naming a file off the card gave the
    dialog one filename and one display title)."""
    tok = seeded_app["admin_token"]
    solo = _collection(seeded_app, "Grid Pair File", tok)
    _upload(seeded_app, solo["id"], "grid.md", tok)

    text = seeded_app["client"].get("/library", headers=_auth(tok)).text
    # The card projection carries the hook and the hint.
    assert "if (row.dataset.pairTarget) card.dataset.pairTarget = '1';" in text
    assert "'New collection'" in text
    # …and the per-item facts are resolved through the row, in both views.
    assert "function rowForFile(" in text
    assert "dragOwned = isOwnedByCaller(rowForFile(dragFileId) || src);" in text
    assert "pairLabelOf(rowForFile(targetFileId) || target)" in text


def test_pairing_two_loose_files_leaves_one_collection_and_no_husks(seeded_app):
    """The server contract behind the gesture: create, then one move per file.
    There is no pairing endpoint and none is needed — `move` already tidies away
    each single-file collection it empties, which is exactly what has to happen
    to the two files' current homes."""
    tok = seeded_app["admin_token"]
    a = _collection(seeded_app, "Pair Left", tok)
    _upload(seeded_app, a["id"], "left.md", tok)
    b = _collection(seeded_app, "Pair Right", tok)
    _upload(seeded_app, b["id"], "right.md", tok)
    fa = _files(seeded_app, a["id"], tok)[0]["file_id"]
    fb = _files(seeded_app, b["id"], tok)[0]["file_id"]

    c = seeded_app["client"]
    new = _collection(seeded_app, "Paired Up", tok)
    for src, fid in ((a["id"], fa), (b["id"], fb)):
        r = c.post(
            f"/api/collections/{src}/files/{fid}/move",
            json={"target_collection_id": new["id"]},
            headers=_auth(tok),
        )
        assert r.status_code == 200, r.text
        assert r.json()["source_emptied"] is True

    assert len(_files(seeded_app, new["id"], tok)) == 2
    text = c.get("/library", headers=_auth(tok)).text
    assert "Paired Up" in text
    # Both husks are gone — the two files are now children of the new collection.
    assert "Pair Left" not in text
    assert "Pair Right" not in text
