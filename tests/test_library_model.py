"""build_library_model — the rows the Library page and GET /api/library share."""

import pytest

from app.auth_context import build_auth_context
from app.library_model import LibraryQuery, build_library_model

#: Seeded by `tests/conftest.py::_seed_users_and_mint_tokens` — a plain,
#: non-admin user (only `admin1` is placed in the Admin group).
_MEMBER = {"id": "analyst1", "email": "analyst@test.com"}


@pytest.fixture
def ctx(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return seeded_app


def test_model_has_both_tabs_in_web_order(ctx):
    auth = build_auth_context(_MEMBER)
    model = build_library_model(auth, LibraryQuery(), conn=None)
    assert [t["key"] for t in model["tabs"]] == ["knowledge", "capabilities"]
    assert [t["label"] for t in model["tabs"]] == ["Knowledge", "Capabilities"]


def test_every_row_carries_the_structured_access_block(ctx):
    auth = build_auth_context(_MEMBER)
    model = build_library_model(auth, LibraryQuery(), conn=None)
    for row in model["rows"]:
        assert set(row["access"]) == {"member", "requirement", "label", "actions"}
        assert set(row["access"]["actions"]) == {"add", "remove"}
        assert row["access"]["requirement"] in {"required", "available", "none"}
        assert row["owner"]["kind"] in {"me", "user", "workspace", "organization"}
        assert row["sharing"]["kind"] in {"private", "everyone", "shared_with_me", "group"}


def test_section_total_counts_all_matches_not_the_page(ctx):
    auth = build_auth_context(_MEMBER)
    full = build_library_model(auth, LibraryQuery(), conn=None)
    paged = build_library_model(auth, LibraryQuery(limit=1), conn=None)
    assert len(paged["rows"]) <= 1
    totals_full = {s["key"]: s["total"] for t in full["tabs"] for s in t["sections"]}
    totals_paged = {s["key"]: s["total"] for t in paged["tabs"] for s in t["sections"]}
    assert totals_paged == totals_full
