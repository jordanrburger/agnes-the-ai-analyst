from __future__ import annotations

import threading

import pytest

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
