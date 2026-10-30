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
