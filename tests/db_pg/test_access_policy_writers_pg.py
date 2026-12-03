from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest
import sqlalchemy as sa
import yaml

from tests._wait import wait_until
from tests.db_pg._parity_sweep_util import build_seeded_client


@pytest.fixture
def writer_env(tmp_path, monkeypatch, pg_engine):
    from app import instance_config
    from src.repositories import data_app_deployments_repo, data_apps_repo

    client, token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    config = {
        "features": {
            "service_accounts_v2": True,
            "data_app_jobs": True,
            "data_app_service_identity": True,
            "synced_row_rules": True,
        },
        "access_policies": {"enabled": True},
        "data_apps": {"enabled": True},
    }
    (tmp_path / "state" / "instance.yaml").write_text(yaml.safe_dump(config))
    instance_config._instance_config = None
    admin = {"Authorization": f"Bearer {token}"}
    response = client.post(
        "/api/admin/service-accounts",
        headers=admin,
        json={"name": "Policy sync", "slug": "policy-sync", "job_scopes": ["write:access-policies"]},
    )
    assert response.status_code == 201, response.text
    account = response.json()
    response = client.post(
        "/api/admin/register-table",
        headers=admin,
        json={"name": "orders", "source_type": "keboola", "query_mode": "local", "server_only": True},
    )
    assert response.status_code == 201, response.text
    table = response.json()["id"]
    app_id = data_apps_repo().create(slug="policy-sync", name="Policy sync", owner_user_id="admin1")
    data_apps_repo().set_data_identity("policy-sync", f"service_account:{account['id']}")
    deployment = data_app_deployments_repo().begin(
        app_id=app_id,
        sha="a" * 40,
        mode="prod",
        ref="main",
        trigger="manual",
        triggered_by="admin1",
        rollback_of=None,
        keep=10,
    )
    yield {
        "client": client,
        "admin": admin,
        "account": account,
        "table": table,
        "app_id": app_id,
        "deployment_id": deployment["id"],
        "engine": pg_engine,
        "allow": f"/api/admin/service-accounts/{account['id']}/policy-tables/{table}",
    }


def _start(env):
    from src.repositories import data_app_jobs_repo

    return data_app_jobs_repo().start_run(
        run_id=uuid4().hex,
        app_id=env["app_id"],
        app_slug="policy-sync",
        job_name=uuid4().hex,
        deployment_id=env["deployment_id"],
        sha="a" * 40,
        triggered_by="admin1",
        container_name="job-test",
        timeout_s=600,
        keep=20,
    )


def _credentials(env, run):
    from app.services.data_app_jobs import _mint_job_token
    from src.repositories import data_apps_repo, users_repo

    _, token = _mint_job_token(
        data_apps_repo().get_by_slug("policy-sync"),
        users_repo().get_by_id(env["account"]["id"]),
        run_id=run["id"],
        lifetime=timedelta(minutes=10),
    )
    return {"Authorization": f"Bearer {token}"}


def _write(env, headers, sql=None):
    return env["client"].put(
        f"/api/access-policies/{env['table']}",
        headers=headers,
        json={"sql": sql or "SELECT * FROM orders WHERE TRUE", "note": "Generated row rule"},
    )


def test_writer_admin_roundtrip_and_real_job_write(writer_env):
    from src.repositories import access_policy_revisions_repo, data_app_deployments_repo, table_registry_repo
    from src.rbac import can_access_table

    env = writer_env
    client, admin = env["client"], env["admin"]
    added = client.put(env["allow"], headers=admin)
    assert added.status_code == 200, added.text
    assert client.put(env["allow"], headers=admin).json() == added.json()
    listed = client.get(env["allow"].rsplit("/", 1)[0], headers=admin)
    assert listed.json()["data"] == [added.json()]
    assert not can_access_table(env["account"], env["table"])
    run = _start(env)
    deployments = data_app_deployments_repo()
    deployments.begin(
        app_id=env["app_id"],
        sha="b" * 40,
        mode="prod",
        ref="main",
        trigger="manual",
        triggered_by="admin1",
        rollback_of=None,
        keep=1,
    )
    assert deployments.get(env["app_id"], env["deployment_id"]) is None
    headers = _credentials(env, run)
    saved = _write(env, headers)
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"table_id": env["table"], "updated": True}
    assert _write(env, headers).json()["updated"] is False
    assert table_registry_repo().get(env["table"])["access_policy_updated_by"] == env["account"]["email"]
    assert access_policy_revisions_repo().count_for_table(env["table"]) == 1
    with env["engine"].connect() as conn:
        audit = conn.execute(
            sa.text("SELECT params FROM audit_log WHERE action = 'access_policy.set' ORDER BY timestamp DESC")
        ).scalar()
    assert audit["job_run_id"] == run["id"]
    assert audit["deployment_id"] == env["deployment_id"]
    assert audit["sha"] == "a" * 40
    assert audit["data_app_slug"] == "policy-sync"
    rival = client.post("/api/admin/service-accounts", headers=admin, json={"name": "Other", "slug": "other"}).json()
    conflict = client.put(env["allow"].replace(env["account"]["id"], rival["id"]), headers=admin)
    assert (conflict.status_code, conflict.json()["detail"]["code"]) == (409, "access_policy_writer_conflict")
    assert client.put(env["allow"], headers=headers).status_code in (401, 403)
    assert _write(env, admin).status_code == 403
    refused = client.put(f"/api/access-policies/{env['table']}", headers=headers, json={"sql": " ", "note": "clear"})
    assert refused.status_code == 422
    distributed = client.post(
        "/api/admin/register-table",
        headers=admin,
        json={"name": "distributed", "source_type": "keboola", "query_mode": "local"},
    ).json()["id"]
    refused = client.put(env["allow"].rsplit("/", 1)[0] + "/" + distributed, headers=admin)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (422, "access_policy_table_ineligible")


def test_writer_admin_surface_obeys_live_rollout_switch(writer_env, tmp_path):
    from app import instance_config

    env = writer_env
    assert env["client"].put(env["allow"], headers=env["admin"]).status_code == 200
    path = tmp_path / "state" / "instance.yaml"
    config = yaml.safe_load(path.read_text())
    config["features"]["synced_row_rules"] = False
    path.write_text(yaml.safe_dump(config))
    instance_config._instance_config = None
    for method, path in (
        ("get", env["allow"].rsplit("/", 1)[0]),
        ("put", env["allow"]),
        ("delete", env["allow"]),
    ):
        response = getattr(env["client"], method)(path, headers=env["admin"])
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["error"] == "synced_row_rules_disabled"
    response = env["client"].post(
        "/api/admin/service-accounts",
        headers=env["admin"],
        json={"name": "Disabled writer", "slug": "disabled-writer", "job_scopes": ["write:access-policies"]},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["error"] == "synced_row_rules_disabled"
    response = env["client"].patch(
        env["allow"].split("/policy-tables")[0],
        headers=env["admin"],
        json={"purpose": "Existing rights retained", "job_scopes": ["write:access-policies"]},
    )
    assert response.status_code == 200, response.text


def test_allowances_only_reach_future_runs_even_during_mint_or_regrant(writer_env):
    from src.repositories import data_app_jobs_repo, table_registry_repo

    env = writer_env
    early = _start(env)
    assert env["client"].put(env["allow"], headers=env["admin"]).status_code == 200
    data_app_jobs_repo().mark_started(early["id"])
    assert data_app_jobs_repo().get_run_by_id(early["id"])["created_at"] == early["created_at"]
    old_headers = _credentials(env, early)
    denied = _write(env, old_headers)
    assert (denied.status_code, denied.json()["detail"]["code"]) == (403, "access_policy_writer_required")
    new_headers = _credentials(env, _start(env))
    assert _write(env, new_headers).status_code == 200
    before = table_registry_repo().get(env["table"])["access_policy_sql"]
    removed = env["client"].delete(env["allow"], headers=env["admin"])
    assert (removed.status_code, removed.content) == (204, b"")
    assert _write(env, new_headers, "SELECT * FROM orders WHERE FALSE").status_code == 403
    assert env["client"].put(env["allow"], headers=env["admin"]).status_code == 200
    assert _write(env, new_headers, "SELECT * FROM orders WHERE FALSE").status_code == 403
    assert table_registry_repo().get(env["table"])["access_policy_sql"] == before
    assert _write(env, _credentials(env, _start(env)), "SELECT * FROM orders WHERE FALSE").status_code == 200


def test_context_is_narrow_and_job_liveness_still_binds(writer_env):
    from src.repositories import data_app_jobs_repo, table_registry_repo, user_groups_repo

    env = writer_env
    env["client"].put(env["allow"], headers=env["admin"])
    run = _start(env)
    headers = _credentials(env, run)
    table_registry_repo().set_policy_mapping(env["table"], True)
    group = user_groups_repo().create(name="Full readers", created_by="admin1")
    with env["engine"].begin() as conn:
        conn.execute(sa.text("INSERT INTO sync_state (table_id, last_sync) VALUES (:id, now())"), {"id": env["table"]})
    payload = {"mapping_table_ids": [env["table"], "missing"], "full_access_group": group["name"]}
    response = env["client"].post("/api/access-policies/context", headers=headers, json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["last_sync"][env["table"]].endswith("Z")
    assert response.json()["last_sync"]["missing"] is None
    assert response.json()["full_access_group"] == {"exists": True, "owned_by_caller": False}
    table_registry_repo().set_policy_mapping(env["table"], False)
    assert (
        env["client"]
        .post("/api/access-policies/context", headers=headers, json=payload)
        .json()["last_sync"][env["table"]]
        is None
    )
    assert env["client"].post("/api/access-policies/context", headers=env["admin"], json=payload).status_code == 403
    assert env["client"].get("/api/admin/groups", headers=headers).status_code in (401, 403)
    data_app_jobs_repo().finish_run(run["id"], status="succeeded", exit_code=0, summary="done", log_tail="")
    assert _write(env, headers).status_code in (401, 403)


def test_revoke_waits_for_policy_write_and_blocks_the_next_one(writer_env):
    from src.repositories import access_policy_revisions_repo

    env = writer_env
    env["client"].put(env["allow"], headers=env["admin"])
    headers = _credentials(env, _start(env))

    def waiting():
        with env["engine"].connect() as conn:
            return conn.execute(
                sa.text(
                    "SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND NOT granted "
                    "AND database=(SELECT oid FROM pg_database WHERE datname=current_database())"
                )
            ).scalar()

    with ThreadPoolExecutor(max_workers=2) as pool:
        with access_policy_revisions_repo().policy_write_lock(env["table"]):
            write = pool.submit(_write, env, headers)
            wait_until(lambda: waiting() == 1, timeout=10)
            revoke = pool.submit(env["client"].delete, env["allow"], headers=env["admin"])
            wait_until(lambda: waiting() == 2, timeout=10)
        assert write.result(timeout=20).status_code == 200
        removed = revoke.result(timeout=20)
        assert (removed.status_code, removed.content) == (204, b"")
    assert _write(env, headers).status_code == 403


def test_allowance_admin_surface_fails_clean_on_duckdb(tmp_path, monkeypatch):
    client, token = build_seeded_client("duckdb", tmp_path, monkeypatch, None)
    headers = {"Authorization": f"Bearer {token}"}
    response = client.get("/api/admin/service-accounts/example/policy-tables", headers=headers)
    assert response.status_code == 501
    assert response.json()["error"] == "requires_postgres_backend"


def test_cli_policy_allowance_roundtrip(writer_env, monkeypatch):
    import json

    from cli.main import app as cli_app
    from tests._cli import CliRunner
    from tests.test_cli_api_parity import _patch_cli_to_testclient

    env = writer_env
    token = env["admin"]["Authorization"].removeprefix("Bearer ")
    _patch_cli_to_testclient(monkeypatch, ["cli.commands.admin_service_account"], env["client"], token)
    runner = CliRunner()
    prefix = ["admin", "service-account", "policy-tables"]
    result = runner.invoke(cli_app, [*prefix, "add", "policy-sync", env["table"], "--json"])
    assert result.exit_code == 0, result.output
    allowance = json.loads(result.output)
    result = runner.invoke(cli_app, [*prefix, "list", "policy-sync", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"] == [allowance]
    result = runner.invoke(cli_app, [*prefix, "remove", "policy-sync", env["table"], "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {"table_id": env["table"]}
    assert env["client"].get(env["allow"].rsplit("/", 1)[0], headers=env["admin"]).json()["data"] == []


def test_writer_migration_roundtrip_and_existing_run_backfill(writer_env):
    from alembic import command

    from src.repositories import data_app_jobs_repo
    from tests.db_pg.test_alembic_roundtrip import _alembic_config
    from tests.db_pg.snapshot import snapshot_schema

    env = writer_env
    run = _start(env)
    cfg = _alembic_config(env["engine"].url.render_as_string(hide_password=False))
    before = snapshot_schema(env["engine"])
    command.downgrade(cfg, "0564_connector_shares_people")
    with env["engine"].connect() as conn:
        started = conn.execute(
            sa.text("SELECT started_at FROM data_app_job_runs WHERE id = :id"), {"id": run["id"]}
        ).scalar_one()
    command.upgrade(cfg, "heads")
    assert snapshot_schema(env["engine"]) == before
    assert data_app_jobs_repo().get_run_by_id(run["id"])["created_at"] == started
    assert data_app_jobs_repo().run_provenance(run["id"])["sha"] == "a" * 40
