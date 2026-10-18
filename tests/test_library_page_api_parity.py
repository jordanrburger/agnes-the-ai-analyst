"""The /library page and build_library_model must show the same rows.

The parity fixture is the seam this whole design rests on (spec 2.3): the
page route is now a *caller* of the model, so a row that renders on the page
and a row the API serves can only differ if the route re-derived something.

Two checks, per the fix-round ruling:

1. `test_page_renders_the_same_rows_as_before_the_extraction` — the actual
   "before vs after" claim. `tests/fixtures/library_page/<role>.json` was
   recorded by rendering `/library` at the PRE-EXTRACTION base commit
   (`bb9731017`, in a temporary `git worktree`, never a stash) for a fixed
   seed, then normalizing away the one genuinely random bit each row
   carries (its own generated id — `col_...`, `pkg_...` — replaced by a
   stable, rank-based placeholder; see `lib_row_normalize.py`'s own
   docstring for why literal full-page bytes are not comparable across two
   separate worktree checkouts regardless of the code's correctness).
   `tests/fixtures/library_page/render_fixture.py` is the recorder script
   that produced them — committed, not prose-only, so re-recording after a
   deliberate content change is a documented, repeatable command rather
   than "read this docstring and reverse-engineer it". This test re-seeds
   the identical fixture content under the CURRENT code and asserts the
   normalized row content is unchanged, for all four seeded roles.
2. `test_page_rows_equal_an_independently_built_model` — the row-id sets
   from the rendered page and from a SEPARATELY constructed
   `build_library_model(...)` call must agree, for all four roles. Built
   independently (never `model["rows"] is library_page`'s own list) so this
   can actually fail if the route re-derives something instead of calling
   the model.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.auth_context import build_auth_context
from app.library_model import LibraryQuery, build_library_model
from tests.fixtures.library_page.lib_row_normalize import normalized_rows

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "library_page"

_ROW_ID_RE = re.compile(r'data-item-id="([^"\'+\s]+)"')

_ROLES = {
    "admin1": "admin_token",
    "km_admin1": "km_admin_token",
    "analyst1": "analyst_token",
    "viewer1": "viewer_token",
}


def _seed_fixture_content(seeded_app: dict) -> None:
    """The identical fixture content `tests/fixtures/library_page/*.json`
    was recorded from — same names, same grant shape, same owners. Must
    stay in lockstep with `render_fixture.py`'s seeding (the one-off script
    that produced the checked-in fixture from the base commit); a
    deliberate content change means re-recording the fixture, not editing
    only one side.
    """
    from src.db import get_system_db
    from src.repositories import data_packages_repo, store_entities_repo
    from src.repositories.data_apps import DataAppsRepository
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    try:
        grp = UserGroupsRepository(conn).create(name="fixture-group", description="fixture", created_by="admin1")
        for uid in ("analyst1", "viewer1", "km_admin1"):
            UserGroupMembersRepository(conn).add_member(uid, grp["id"], source="admin", added_by="admin1")
        pkg_id = data_packages_repo().create(
            name="Fixture Data Package",
            slug="fixture-data-package",
            description="fixture",
            icon=None,
            color=None,
            created_by="admin1",
        )
        ResourceGrantsRepository(conn).create(
            group_id=grp["id"],
            resource_type="data_package",
            resource_id=pkg_id,
            assigned_by="admin1",
            requirement="required",
        )
        DataAppsRepository(conn).create(
            slug="fixture-data-app",
            name="Fixture Data App",
            owner_user_id="analyst1",
            description="fixture",
        )
        for etype, name in (("skill", "Fixture Skill"), ("plugin", "Fixture Plugin"), ("agent", "Fixture Agent")):
            store_entities_repo().create(
                id=f"fixture-{etype}",
                owner_user_id="admin1",
                owner_username="admin",
                type=etype,
                name=name,
                description="fixture",
                category=None,
                version="v1",
                visibility_status="approved",
            )
    finally:
        conn.close()

    r = seeded_app["client"].post(
        "/api/collections",
        json={"name": "Fixture Collection"},
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert r.status_code == 201, r.text


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
    _seed_fixture_content(seeded_app)
    return seeded_app["client"]


@pytest.mark.parametrize("uid", sorted(_ROLES))
def test_page_renders_the_same_rows_as_before_the_extraction(client, seeded_app, uid):
    token_key = _ROLES[uid]
    html = client.get("/_legacy/library", headers={"Authorization": f"Bearer {seeded_app[token_key]}"}).text
    current = normalized_rows(html)
    with open(FIXTURE_DIR / f"{uid}.json") as f:
        before = json.load(f)
    assert current == before


@pytest.mark.parametrize("uid", sorted(_ROLES))
def test_page_rows_equal_an_independently_built_model(client, seeded_app, uid):
    token_key = _ROLES[uid]
    html = client.get("/_legacy/library", headers={"Authorization": f"Bearer {seeded_app[token_key]}"}).text
    page_ids = set(_ROW_ID_RE.findall(html))
    assert page_ids, f"expected at least one rendered row for {uid}"

    email = {
        "admin1": "admin@test.com",
        "km_admin1": "km@test.com",
        "analyst1": "analyst@test.com",
        "viewer1": "viewer@test.com",
    }[uid]
    # Built independently of the route's own call — a fresh model, from a
    # fresh AuthContext, never `library_page`'s own `model["rows"]` object.
    model = build_library_model(build_auth_context({"id": uid, "email": email}), LibraryQuery(), conn=None)
    assert page_ids == {row.wire["id"] for row in model["rows"]}
