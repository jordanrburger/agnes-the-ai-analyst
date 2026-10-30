"""The Library's Artifacts section as something you READ (#2141).

Four faults reported against one surface on a live instance, all the same
reading: a list is a claim, and it may not change under the reader after they
have started acting on it.

  1. the tabs are a partition, so the MARKUP already reflects them — nothing
     appears, disappears or renumbers after first paint;
  2. an expanded folder is a PEEK, and the Library's search still reaches the
     files that peek left out;
  3. "back" from a file page returns to the list the reader came from, with
     the folder they left reopened — the collection stays as a breadcrumb;
  4. a crawled file's source path is navigable rather than decorative.

Item 5 of the issue (general sluggishness) has no profile behind it and is not
asserted here; (2) is the part of it this change actually answers, by not
rendering thousands of hidden rows.
"""

from __future__ import annotations

import io
import re

import pytest


@pytest.fixture(autouse=True)
def _rail_layout(monkeypatch):
    """Same gate as tests/test_web_library_files_folders.py — this file
    exercises the RAIL redesign's unified /library."""
    monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _collection(seeded_app, name: str, token: str) -> dict:
    r = seeded_app["client"].post("/api/collections", json={"name": name}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _upload(seeded_app, cid: str, filename: str, token: str, path: str | None = None):
    data = {"paths": path} if path else None
    return seeded_app["client"].post(
        f"/api/collections/{cid}/files",
        files={"files": (filename, io.BytesIO(b"# doc\n" + b"x" * 300), "text/markdown")},
        data=data,
        headers=_auth(token),
    )


def _folder(seeded_app, name: str, token: str, count: int, prefix: str = "f") -> dict:
    """A collection holding `count` files, named `<prefix>-000.md` upward."""
    col = _collection(seeded_app, name, token)
    for i in range(count):
        assert _upload(seeded_app, col["id"], f"{prefix}-{i:03d}.md", token).status_code in (200, 201)
    return col


def _page(seeded_app, slug: str, token: str, q: str | None = None) -> dict:
    r = seeded_app["client"].get(
        f"/api/library/collections/{slug}", params={"q": q} if q else None, headers=_auth(token)
    )
    assert r.status_code == 200, r.text
    return r.json()


def _rows_of(html: str, parent_id: str) -> list[str]:
    """The child <tr> blocks nested under one folder row."""
    return [m for m in re.findall(r"<tr[^>]*>", html) if f'data-parent-id="{parent_id}"' in m]


# ---------------------------------------------------------------------------
# 1. Nothing moves after first paint
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 2. The expansion is a peek, and search reaches past it
# ---------------------------------------------------------------------------


def test_a_folders_peek_is_fetched_lazily_from_its_own_route(seeded_app):
    """The rows a folder's twisty reveals — however many files it holds —
    live at `GET /library/{slug}/peek`, never the index response. Same
    contract as `matching-files`: real Library child rows, through the same
    macro, capped at `_LIBRARY_FOLDER_PEEK`."""
    from app.web.router import _LIBRARY_FOLDER_PEEK

    tok = seeded_app["admin_token"]
    big = _folder(seeded_app, "Peek Route Big", tok, 25)
    small = _folder(seeded_app, "Peek Route Small", tok, 3)

    r = seeded_app["client"].get(f"/library/{big['slug']}/peek", headers=_auth(tok))
    assert r.status_code == 200
    kids = _rows_of(r.text, big["id"])
    assert len(kids) == _LIBRARY_FOLDER_PEEK
    assert all("data-more-row" not in k for k in kids)
    assert 'data-filename="f-000.md"' in r.text
    assert "f-024.md" not in r.text  # past the peek — that is what matching-files is for

    r_small = seeded_app["client"].get(f"/library/{small['slug']}/peek", headers=_auth(tok))
    assert r_small.status_code == 200
    assert len(_rows_of(r_small.text, small["id"])) == 3


def test_matching_files_route_returns_the_rows_the_peek_left_out(seeded_app):
    """The fix for the review finding on the cap: a search that names a file
    the peek did not render must still SHOW that file, not offer a link to go
    looking for it. The rows come from the server through the page's own
    macro."""
    tok = seeded_app["admin_token"]
    col = _folder(seeded_app, "Match Folder", tok, 25)

    r = seeded_app["client"].get(f"/library/{col['slug']}/matching-files?q=f-024", headers=_auth(tok))
    assert r.status_code == 200
    kids = _rows_of(r.text, col["id"])
    assert len(kids) == 1
    assert 'data-filename="f-024.md"' in r.text
    # A real Library child row: the fragment shares the page's macro, so it
    # carries the row contract — its own sharing control included.
    assert 'data-share-type="corpus_file"' in r.text
    assert 'data-visibility="private"' in r.text
    assert "lib-row--child" in r.text


def test_matching_files_answers_a_search_and_nothing_else(seeded_app):
    """A blank q returns nothing rather than the whole collection: this route
    answers a search, and the unfiltered list is what the peek already is."""
    tok = seeded_app["admin_token"]
    col = _folder(seeded_app, "Blank Query Folder", tok, 25)

    for q in ("", "   "):
        r = seeded_app["client"].get(f"/library/{col['slug']}/matching-files?q={q}", headers=_auth(tok))
        assert r.status_code == 200
        assert r.text.strip() == ""

    r = seeded_app["client"].get(f"/library/{col['slug']}/matching-files?q=nothing-matches-this", headers=_auth(tok))
    assert r.status_code == 200
    assert r.text.strip() == ""


def test_matching_files_is_capped_too(seeded_app):
    """It is a fragment for a list, not a dump: a query matching everything
    returns at most `_LIBRARY_MATCH_LIMIT` rows, and the page's "Browse all"
    row is what continues past them."""
    from app.web.router import _LIBRARY_MATCH_LIMIT

    tok = seeded_app["admin_token"]
    col = _folder(seeded_app, "Capped Match Folder", tok, 25)

    r = seeded_app["client"].get(f"/library/{col['slug']}/matching-files?q=f-", headers=_auth(tok))
    assert r.status_code == 200
    assert len(_rows_of(r.text, col["id"])) == min(25, _LIBRARY_MATCH_LIMIT)


def test_matching_files_404s_for_unknown_and_for_no_access(seeded_app):
    """Same contract as /library/{slug}: 404 for both, so the URL space cannot
    be probed for collection existence."""
    admin = seeded_app["admin_token"]
    other = seeded_app["analyst_token"]
    col = _folder(seeded_app, "Private Match Folder", admin, 12)

    assert (
        seeded_app["client"].get("/library/no-such-collection/matching-files?q=x", headers=_auth(admin)).status_code
        == 404
    )
    r = seeded_app["client"].get(f"/library/{col['slug']}/matching-files?q=f-", headers=_auth(other))
    assert r.status_code == 404, "a caller with no grant enumerated a collection's files"


def test_a_per_file_grant_does_not_open_the_collections_file_list(seeded_app):
    """The gate is deliberately NARROWER than the file page's.

    `library_file_detail` falls back to a per-file grant, so a caller handed
    one file inside a folder can open that file. This route lists the folder's
    files, so it must not accept that same grant — otherwise sharing one file
    would leak the names of every file beside it. Hence
    `can_access_collection`, not the per-file rule.

    `ensure_everyone_membership` is called explicitly for the reason given in
    the empty-menu test above: without it the Everyone grant resolves to
    nothing, the file page 404s too, and this test would pass while proving
    the opposite of what it claims.
    """
    from app.auth.group_sync import ensure_everyone_membership
    from app.resource_types import ResourceType

    admin = seeded_app["admin_token"]
    other = seeded_app["analyst_token"]
    col = _folder(seeded_app, "One File Shared Folder", admin, 12)
    fid = (
        seeded_app["client"]
        .get(f"/api/collections/{col['id']}/files", headers=_auth(admin))
        .json()["files"][0]["file_id"]
    )

    assert ensure_everyone_membership("analyst1", added_by="test")
    groups = seeded_app["client"].get("/api/sharing/groups", headers=_auth(admin)).json()
    everyone = next(g for g in groups if g["is_everyone"])
    r = seeded_app["client"].put(
        f"/api/sharing/{ResourceType.CORPUS_FILE.value}/{fid}",
        json={"group_ids": [everyone["id"]]},
        headers=_auth(admin),
    )
    assert r.status_code == 200, r.text

    # The premise: that ONE file is now openable by the other caller…
    assert (
        seeded_app["client"]
        .get(f"/api/library/collections/{col['slug']}/files/{fid}", headers=_auth(other))
        .status_code
        == 200
    ), "the per-file grant did not reach the caller — the assertion below would prove nothing"
    # …and its siblings are still not enumerable.
    assert (
        seeded_app["client"].get(f"/library/{col['slug']}/matching-files?q=f-", headers=_auth(other)).status_code == 404
    )


# ---------------------------------------------------------------------------
# 3. Back goes where the reader came from
# ---------------------------------------------------------------------------


def test_the_library_rows_declare_where_they_came_from(seeded_app):
    """The other half of the pair above: the Library's file rows must carry
    `?from=library`, or the arrow silently falls back to the collection for
    the very path #2141 reported. Child rows are fetched lazily from
    `/library/{slug}/peek` (round 2 of the incident fix), never pre-rendered
    on the index — this checks the fragment they actually land from."""
    tok = seeded_app["admin_token"]
    col = _folder(seeded_app, "From Folder", tok, 3)
    text = seeded_app["client"].get(f"/library/{col['slug']}/peek", headers=_auth(tok)).text

    kids = _rows_of(text, col["id"])
    assert kids, "no child rows rendered"
    assert all("?from=library" in k for k in kids if "data-more-row" not in k)
    # The fragment's rows are Library rows too — same builder, same marker.
    r = seeded_app["client"].get(f"/library/{col['slug']}/matching-files?q=f-", headers=_auth(tok))
    assert "?from=library" in r.text


# ---------------------------------------------------------------------------
# 4. A crawled file's path is navigable
# ---------------------------------------------------------------------------


def test_a_source_path_renders_as_links_that_narrow_the_file_list(seeded_app):
    """The path was plain text, so the one piece of structure a crawled
    collection has could be read and not used: a reader looking at a file could
    see the folder it came from and had no way to see its siblings."""
    tok = seeded_app["admin_token"]
    col = _collection(seeded_app, "Crawled Folder", tok)
    assert _upload(seeded_app, col["id"], "deep.md", tok, path="Shared Documents/Reports/2026/deep.md").status_code in (
        200,
        201,
    )

    [row] = _page(seeded_app, col["slug"], tok)["files"]
    assert row["path_segments"] == ["Shared Documents", "Reports", "2026"], row


def test_the_filename_is_not_offered_as_a_folder_to_browse(seeded_app):
    """The trailing segment is the FILE when the path carries it, and a link
    that narrows the list to the row you are looking at is noise."""
    tok = seeded_app["admin_token"]
    col = _collection(seeded_app, "Trailing Folder", tok)
    assert _upload(seeded_app, col["id"], "leaf.md", tok, path="Docs/leaf.md").status_code in (200, 201)

    [row] = _page(seeded_app, col["slug"], tok)["files"]
    assert row["path_segments"] == ["Docs"]


def test_the_path_narrowing_actually_narrows(seeded_app):
    """End to end, because the link is only useful if the page it opens agrees:
    ?q=<prefix> matches on PATH, so a folder prefix selects that folder's
    files and excludes the rest."""
    tok = seeded_app["admin_token"]
    col = _collection(seeded_app, "Narrowing Folder", tok)
    for path in ("A/2026/one.md", "A/2026/two.md", "A/2025/old.md", "B/other.md"):
        assert _upload(seeded_app, col["id"], path.rsplit("/", 1)[-1], tok, path=path).status_code in (200, 201)

    page = _page(seeded_app, col["slug"], tok, q="A/2026")
    assert (page["files_total"], page["files_total_all"]) == (2, 4)
    assert sorted(f["filename"] for f in page["files"]) == ["one.md", "two.md"]


@pytest.mark.parametrize("external_access, offers_public", [("allow", True), ("deny", False)])
def test_the_publish_dialog_offers_a_public_link_only_while_the_instance_allows_it(
    seeded_app, monkeypatch, external_access, offers_public
):
    monkeypatch.setattr(
        "app.instance_config.artifacts_config",
        lambda: {"enabled": True, "host": "reader.example.com", "external_access": external_access},
    )
    tok = seeded_app["admin_token"]
    col = _folder(seeded_app, f"Publish {external_access}", tok, 1)
    fid = (
        seeded_app["client"]
        .get(f"/api/collections/{col['id']}/files", headers=_auth(tok))
        .json()["files"][0]["file_id"]
    )
    r = seeded_app["client"].get(f"/api/library/collections/{col['slug']}/files/{fid}", headers=_auth(tok))
    assert r.status_code == 200, r.text
    assert r.json()["publishable"] is True
    assert r.json()["public_links"] is offers_public
