from __future__ import annotations

import threading

import pytest

pytestmark = pytest.mark.pg_only

CONNECTIONS = "/api/admin/source-connections"


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def pg_app(seeded_app_both, state_backend, monkeypatch):
    if state_backend != "pg":
        pytest.skip("the enforcement lease is a Postgres advisory lock")
    from app.instance_config import reset_cache

    fake_cfg = {"data_source": {"type": "bigquery", "bigquery": {"project": "my-test-project", "location": "us"}}}
    monkeypatch.setattr("app.instance_config.load_instance_config", lambda: fake_cfg, raising=False)
    reset_cache()
    yield seeded_app_both
    reset_cache()


def _bigquery_connections():
    from src.repositories import source_connections_repo

    return {r["id"]: r for r in source_connections_repo().list(source_type="bigquery")}


def test_the_seed_never_demotes_a_passthrough_default_an_admin_creates_meanwhile(pg_app, monkeypatch):
    import app.connections_seed as seed
    from src.repositories import source_connections_repo
    from src.source_access import modes

    monkeypatch.setenv("BIGQUERY_PROJECT", "seed-project")
    real_repo = source_connections_repo()
    admin_done = threading.Event()

    def admin_creates_a_passthrough_default():
        with modes.enforcement_write_lease():
            real_repo.create(
                id="admin-pt",
                name="admin-pt",
                source_type="bigquery",
                config={"project": "admin-project", "enforcement_mode": "passthrough"},
                token_env=None,
                is_default=True,
                created_by="admin1",
            )
        admin_done.set()

    class _RacingRepo:
        def __getattr__(self, name):
            return getattr(real_repo, name)

        def list(self, *args, **kwargs):
            rows = real_repo.list(*args, **kwargs)
            if kwargs.get("source_type") == "bigquery" and not admin_done.is_set():
                threading.Thread(target=admin_creates_a_passthrough_default, daemon=True).start()
                admin_done.wait(timeout=3)
            return rows

    monkeypatch.setattr("src.repositories.source_connections_repo", lambda: _RacingRepo())
    seed.seed_default_connections()
    assert admin_done.wait(timeout=30)

    rows = _bigquery_connections()
    assert rows["admin-pt"]["is_default"] is True
    assert rows["admin-pt"]["config"]["enforcement_mode"] == "passthrough"
    assert [r["id"] for r in rows.values() if r["is_default"]] == ["admin-pt"]


def test_an_edit_racing_a_mode_change_cannot_revert_the_mode(pg_app, monkeypatch):
    import app.api.admin_source_connections as connections
    from src.repositories import source_connections_repo

    source_connections_repo().create(
        id="bq-default",
        name="bq-default",
        source_type="bigquery",
        config={"project": "my-test-project", "enforcement_mode": "service"},
        token_env=None,
        is_default=True,
        created_by="admin1",
    )
    client, headers = pg_app["client"], _auth(pg_app["admin_token"])
    mode_done = threading.Event()
    results: dict[str, object] = {}

    def change_mode():
        results["mode"] = client.put(
            f"{CONNECTIONS}/bq-default", json={"enforcement_mode": "passthrough"}, headers=headers
        )
        mode_done.set()

    real_top_level = connections._top_level_enforcement_mode

    def edit_waits_for_the_mode_change(existing_row, body):
        if body.enforcement_mode is None and not mode_done.is_set():
            threading.Thread(target=change_mode, daemon=True).start()
            mode_done.wait(timeout=3)
        return real_top_level(existing_row, body)

    monkeypatch.setattr(connections, "_top_level_enforcement_mode", edit_waits_for_the_mode_change)

    def edit():
        results["edit"] = client.put(
            f"{CONNECTIONS}/bq-default",
            json={"config": {"project": "my-test-project", "location": "EU"}},
            headers=headers,
        )

    edit()
    assert mode_done.wait(timeout=30)

    assert results["edit"].status_code == 200, results["edit"].text
    assert results["mode"].status_code == 200, results["mode"].text
    stored = source_connections_repo().get("bq-default")["config"]
    assert stored["enforcement_mode"] == "passthrough"
    assert stored["location"] == "EU"


def test_a_non_bigquery_registration_cannot_take_over_a_bigquery_row_over_http(pg_app, monkeypatch):
    from src.repositories import table_registry_repo
    from src.repository_errors import BigQueryRegistryIdTaken

    table_registry_repo().register(
        id="bq.fin.ue", name="ue", source_type="bigquery", bucket="fin", source_table="ue", query_mode="remote"
    )
    table_registry_repo().register(id="kb_t", name="kb_t", source_type="keboola", query_mode="local")

    def collides(*_a, **_kw):
        raise BigQueryRegistryIdTaken("bq.fin.ue")

    monkeypatch.setattr(type(table_registry_repo()), "register", collides)
    r = pg_app["client"].put(
        "/api/admin/registry/kb_t", json={"description": "d"}, headers=_auth(pg_app["admin_token"])
    )

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "table_id_taken"
    assert r.json()["detail"]["table_id"] == "bq.fin.ue"


def _bigquery_row_is_intact(table_id: str, bucket: str) -> None:
    from src.repositories import table_registry_repo

    row = table_registry_repo().get(table_id)
    assert row["source_type"] == "bigquery"
    assert row["bucket"] == bucket
    assert row["query_mode"] == "remote"


def _data_app_owner(pg_app, monkeypatch):
    from app.auth.jwt import create_access_token
    from app.instance_config import load_instance_config, reset_cache
    from src.repositories import (
        data_apps_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    cfg = {**load_instance_config(), "data_apps": {"enabled": True}}
    monkeypatch.setattr("app.instance_config.load_instance_config", lambda: cfg, raising=False)
    reset_cache()
    users_repo().create(id="owner1", email="owner@test.local", name="Owner")
    app_id = data_apps_repo().create(slug="survey", name="Survey", owner_user_id="owner1")
    authors = user_groups_repo().create(name="App authors", description="test")
    user_group_members_repo().add_member("owner1", authors["id"], source="system_seed")
    resource_grants_repo().create(
        group_id=authors["id"], resource_type="data_app_authoring", resource_id="data_app_authoring"
    )
    return app_id, create_access_token("owner1", "owner@test.local")


@pytest.mark.parametrize("bucket_is_the_app", [False, True])
def test_a_data_app_table_cannot_take_over_a_bigquery_row_over_http(pg_app, monkeypatch, bucket_is_the_app):
    from src.repositories import table_registry_repo

    app_id, owner_token = _data_app_owner(pg_app, monkeypatch)
    bucket = app_id if bucket_is_the_app else "fin"
    table_registry_repo().register(
        id="app_survey_answers",
        name="app_survey_answers",
        source_type="bigquery",
        bucket=bucket,
        source_table="answers",
        query_mode="remote",
    )

    r = pg_app["client"].put(
        "/api/data-apps/survey/tables/answers",
        json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
        headers=_auth(owner_token),
    )

    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert "table_id_taken" in (detail.get("reason"), detail.get("error"))
    _bigquery_row_is_intact("app_survey_answers", bucket)


def test_a_collection_upload_cannot_take_over_a_bigquery_row(pg_app, tmp_path, monkeypatch):
    from src.ingest.tabular import ingest_tabular
    from src.repositories import table_registry_repo
    from src.repository_errors import BigQueryRegistryIdTaken

    monkeypatch.setenv("DATA_DIR", str(pg_app["data_dir"]))
    table_registry_repo().register(
        id="collection_c1_sales_abcd1234",
        name="sales",
        source_type="bigquery",
        bucket="fin",
        source_table="sales",
        query_mode="remote",
    )
    upload = tmp_path / "sales.csv"
    upload.write_text("a,b\n1,2\n")

    with pytest.raises(BigQueryRegistryIdTaken):
        ingest_tabular("c1", "cf_abcd1234ef", str(upload), "csv", filename="sales.csv", rebuild=False)

    _bigquery_row_is_intact("collection_c1_sales_abcd1234", "fin")
