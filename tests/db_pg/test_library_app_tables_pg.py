from __future__ import annotations

import pytest

from app.auth_context import build_auth_context
from app.library_model import LibraryQuery, build_library_model

pytestmark = pytest.mark.pg_only

VIEW = "app_survey_responses"


@pytest.fixture
def seeded(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("data_app_tables is PG-only")
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")

    from src.repositories import data_app_tables_repo, data_apps_repo, table_registry_repo, users_repo

    users_repo().create(id="owner1", email="owner@test.local", name="Owner")
    app_id = data_apps_repo().create(slug="survey", name="Survey", owner_user_id="owner1")
    data_app_tables_repo().create(
        app_id=app_id,
        app_slug="survey",
        table_name="responses",
        view_name=VIEW,
        source_name=f"data_app_{app_id}",
        columns=[{"name": "respondent_email", "type": "VARCHAR"}, {"name": "score", "type": "INTEGER"}],
        primary_key=None,
        description="Survey answers",
        declared_via="api",
        created_by="owner1",
    )
    table_registry_repo().register(
        id=VIEW,
        name=VIEW,
        source_type="data_app",
        bucket=app_id,
        source_table="responses",
        query_mode="local",
        server_only=True,
        description="Survey answers",
        registered_by="owner1",
    )
    return seeded_app_both


def _rows(user: dict, query: LibraryQuery | None = None) -> list[dict]:
    model = build_library_model(build_auth_context(user), query or LibraryQuery(), conn=None)
    return [r.wire for r in model["rows"] if r.wire["kind"] == "data_app_table"]


def test_app_table_visible_to_owner_and_admin_but_not_a_stranger(seeded):
    owner = _rows({"id": "owner1", "email": "owner@test.local"})
    assert [r["id"] for r in owner] == [VIEW]
    assert owner[0]["detail_path"] == "/apps/detail/survey#data-tables"
    assert owner[0]["access"]["actions"]["add"]["reason"] == "unsupported_kind"
    assert owner[0]["sharing"]["label"] == "Only the app's owner and collaborators"

    admin = _rows({"id": "admin1", "email": "admin@test.com"})
    assert [r["id"] for r in admin] == [VIEW]

    stranger_model = build_library_model(
        build_auth_context({"id": "analyst1", "email": "analyst@test.com"}), LibraryQuery(), conn=None
    )
    assert not [r for r in stranger_model["rows"] if r.wire["kind"] == "data_app_table"]
    assert VIEW not in str(stranger_model["counts"]) and "survey" not in str([r.wire for r in stranger_model["rows"]])


def test_search_matches_app_and_column_names(seeded):
    owner = {"id": "owner1", "email": "owner@test.local"}
    assert _rows(owner, LibraryQuery(query="respondent_email"))
    assert _rows(owner, LibraryQuery(query="survey"))
    assert not _rows(owner, LibraryQuery(query="nonexistent-column"))
