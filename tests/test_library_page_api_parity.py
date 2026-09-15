"""The /library page and build_library_model must show the same rows.

The parity fixture is the seam this whole design rests on (spec 2.3): the
page route is now a *caller* of the model, so a row that renders on the page
and a row the API serves can only differ if the route re-derived something.
"""

import re

import pytest

from app.auth_context import build_auth_context
from app.library_model import LibraryQuery, build_library_model

#: Real row ids are plain identifiers (uuids, slugs, `<marketplace>/<plugin>`
#: paths); anything containing `'`, `+` or whitespace is JS source that
#: happens to contain the literal string `data-item-id="` inside a built-up
#: selector (e.g. `'[data-item-id="' + id + '"]'`), not a rendered attribute.
_ROW_ID_RE = re.compile(r'data-item-id="([^"\'+\s]+)"')


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return seeded_app["client"]


def test_page_rows_equal_model_rows_for_the_same_user(client, seeded_app):
    # An empty Library would let this test pass by having nothing to compare
    # — seed one real row (the same fixture `tests/test_web_library.py` uses)
    # so the assertion actually exercises the row set, not just its absence.
    admin_headers = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
    created = client.post("/api/collections", json={"name": "Parity Demo"}, headers=admin_headers)
    assert created.status_code == 201, created.text

    html = client.get("/library", headers=admin_headers).text
    page_ids = set(_ROW_ID_RE.findall(html))
    assert page_ids, "expected at least the seeded collection to render"

    user = {"id": "admin1", "email": "admin@test.com"}
    model = build_library_model(build_auth_context(user), LibraryQuery(), conn=None)
    assert page_ids == {row["id"] for row in model["rows"]}
