from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml

CONNECTIONS = "/api/admin/source-connections"


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _connection(conn_id, *, mode, is_default):
    from src.repositories import source_connections_repo

    source_connections_repo().create(
        id=conn_id,
        name=conn_id,
        source_type="bigquery",
        config={"project": "my-test-project", "enforcement_mode": mode},
        token_env=None,
        is_default=is_default,
        created_by="admin1",
    )


def _seed(row_id, *, connection_id=None, bq_fqn=None):
    from src.repositories import table_registry_repo

    table_registry_repo().register(
        id=row_id,
        name=row_id,
        source_type="bigquery",
        bucket="fin",
        source_table="shared",
        query_mode="remote",
        connection_id=connection_id,
        bq_fqn=bq_fqn,
    )


@pytest.fixture
def overlay(seeded_app):
    from app.instance_config import reset_cache

    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"data_source": {"bigquery": {"project": "my-test-project"}}}))
    reset_cache()
    yield seeded_app
    reset_cache()


def _save_project(env, project, **flags):
    return env["client"].post(
        "/api/admin/server-config",
        json={
            "sections": {"data_source": {"bigquery": {"project": project}}},
            "confirm_connection_change": True,
            **flags,
        },
        headers=_auth(env["admin_token"]),
    )


def _stored_project():
    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    return yaml.safe_load(path.read_text())["data_source"]["bigquery"]["project"]


def _passthrough_twin():
    _connection("bq-pt", mode="passthrough", is_default=False)
    _seed("bq_pinned", connection_id="bq-pt", bq_fqn="my-test-project.fin.shared")
    _seed("bq_twin")


def test_moving_the_instance_data_project_off_a_passthrough_twin_needs_confirmation(overlay):
    _passthrough_twin()

    r = _save_project(overlay, "other-project")

    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "enforcement_mode_would_widen"
    assert detail["tables"] == ["bq_twin"]
    assert _stored_project() == "my-test-project"

    r = _save_project(overlay, "other-project", confirm_widen=True)

    assert r.status_code == 200, r.text
    assert _stored_project() == "other-project"


def test_a_billing_project_edit_does_not_widen(overlay):
    _passthrough_twin()

    r = overlay["client"].post(
        "/api/admin/server-config",
        json={
            "sections": {"data_source": {"bigquery": {"billing_project": "billing-only"}}},
            "confirm_connection_change": True,
        },
        headers=_auth(overlay["admin_token"]),
    )

    assert r.status_code == 200, r.text


def test_the_instance_project_is_not_gated_while_a_default_connection_answers(overlay):
    _connection("bq-default", mode="service", is_default=True)
    _passthrough_twin()

    assert _save_project(overlay, "other-project").status_code == 200


def test_an_unresolvable_data_project_after_a_connection_change_needs_confirmation(seeded_app, monkeypatch):
    import connectors.bigquery.access as access

    c, token = seeded_app["client"], seeded_app["admin_token"]
    _connection("bq-default", mode="service", is_default=True)
    _connection("bq-pt", mode="passthrough", is_default=False)
    _seed("bq_pinned", connection_id="bq-pt")
    _seed("bq_twin")

    def unresolvable(*_a, **_k):
        raise RuntimeError("project lookup failed")

    monkeypatch.setattr(access, "bq_projects_for_default_connection", unresolvable)
    body = {"config": {"project": "other-project", "enforcement_mode": "service"}, "confirm_connection_change": True}

    r = c.put(f"{CONNECTIONS}/bq-default", json=body, headers=_auth(token))

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "enforcement_mode_would_widen"
    assert r.json()["detail"]["tables"] == ["bq_twin"]

    r = c.put(f"{CONNECTIONS}/bq-default", json={**body, "confirm_widen": True}, headers=_auth(token))

    assert r.status_code == 200, r.text


@pytest.fixture
def static_other_project(overlay, monkeypatch):
    import config.loader

    monkeypatch.setattr(
        config.loader,
        "load_instance_config",
        lambda: {"data_source": {"type": "bigquery", "bigquery": {"project": "other-project"}}},
    )
    return overlay


def _post_sections(env, sections, **flags):
    return env["client"].post(
        "/api/admin/server-config",
        json={"sections": sections, "confirm_connection_change": True, **flags},
        headers=_auth(env["admin_token"]),
    )


def _overlay_bigquery():
    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    return (yaml.safe_load(path.read_text()).get("data_source") or {}).get("bigquery")


@pytest.mark.parametrize(
    "sections",
    [
        {"data_source": {"bigquery": None}},
        {"data_source": {"bigquery": {"project": None}}},
        {"data_source": {"type": "bigquery", "bigquery": None}},
    ],
    ids=["drop-block", "drop-key", "drop-block-with-sibling-key"],
)
def test_falling_back_to_the_static_data_project_needs_confirmation(static_other_project, sections):
    _passthrough_twin()

    r = _post_sections(static_other_project, sections)

    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "enforcement_mode_would_widen"
    assert detail["tables"] == ["bq_twin"]
    assert _overlay_bigquery() == {"project": "my-test-project"}

    r = _post_sections(static_other_project, sections, confirm_widen=True)

    assert r.status_code == 200, r.text


def test_an_unrelated_section_save_is_not_gated(static_other_project):
    _passthrough_twin()

    r = _post_sections(static_other_project, {"instance": {"name": "Renamed"}})

    assert r.status_code == 200, r.text


def _configure(env, project, **flags):
    return env["client"].post(
        "/api/admin/configure",
        json={"data_source": "bigquery", "bigquery_project": project, "confirm_connection_change": True, **flags},
        headers=_auth(env["admin_token"]),
    )


def test_configure_moving_the_data_project_needs_confirmation(overlay):
    _passthrough_twin()

    r = _configure(overlay, "other-project")

    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "enforcement_mode_would_widen"
    assert detail["tables"] == ["bq_twin"]
    assert _stored_project() == "my-test-project"

    r = _configure(overlay, "other-project", confirm_widen=True)

    assert r.status_code == 200, r.text
    assert _stored_project() == "other-project"


def test_configure_keeping_the_data_project_is_not_gated(overlay):
    _passthrough_twin()

    assert _configure(overlay, "my-test-project").status_code == 200


def test_two_unresolvable_data_projects_count_as_a_change(overlay, monkeypatch):
    import connectors.bigquery.access as access

    _passthrough_twin()

    def unresolvable(*_a, **_k):
        raise RuntimeError("project lookup failed")

    monkeypatch.setattr(access, "bq_projects_for_default_connection", unresolvable)

    r = _save_project(overlay, "other-project")

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "enforcement_mode_would_widen"
    assert r.json()["detail"]["tables"] == ["bq_twin"]


def _other_project_passthrough_twin():
    from src.repositories import source_connections_repo

    _connection("bq-default", mode="service", is_default=True)
    source_connections_repo().create(
        id="bq-pt",
        name="bq-pt",
        source_type="bigquery",
        config={"project": "other-project", "enforcement_mode": "passthrough"},
        token_env=None,
        is_default=False,
        created_by="admin1",
    )
    _seed("x_protected", connection_id="bq-pt", bq_fqn="other-project.fin.shared")
    _seed("y_service")


def _service_view_project():
    from connectors.bigquery.extractor import _resolve_bq_project_id

    return _resolve_bq_project_id()


def test_the_service_views_attach_the_gated_data_project(overlay):
    from src.source_access.modes import default_data_project

    _other_project_passthrough_twin()

    assert _service_view_project() == default_data_project() == "my-test-project"


@pytest.mark.parametrize("surface", ["server-config", "configure"])
def test_moving_the_instance_project_under_a_default_connection_leaves_the_service_views(overlay, surface):
    _other_project_passthrough_twin()
    save = _save_project if surface == "server-config" else _configure
    r = save(overlay, "other-project")

    assert r.status_code == 200, r.text
    assert _service_view_project() == "my-test-project"


def test_the_service_views_follow_the_project_override(overlay, monkeypatch):
    _other_project_passthrough_twin()
    monkeypatch.setenv("BIGQUERY_PROJECT", "env-project")

    assert _service_view_project() == "env-project"


@pytest.fixture
def rebuilds(overlay, monkeypatch):
    import app.api.admin as admin

    calls: list[int] = []
    monkeypatch.setattr(admin, "_schedule_bq_materialize", lambda background: calls.append(1) or False)
    return calls


def _put_connection(env, conn_id, **body):
    return env["client"].put(
        f"{CONNECTIONS}/{conn_id}",
        json={"confirm_connection_change": True, "confirm_widen": True, **body},
        headers=_auth(env["admin_token"]),
    )


def test_moving_the_default_connection_project_rebuilds_the_extract(overlay, rebuilds):
    _connection("bq-default", mode="service", is_default=True)

    r = _put_connection(overlay, "bq-default", config={"project": "other-project", "enforcement_mode": "service"})

    assert r.status_code == 200, r.text
    assert rebuilds == [1]


def test_moving_the_default_connection_billing_project_rebuilds_the_extract(overlay, rebuilds):
    _connection("bq-default", mode="service", is_default=True)

    r = _put_connection(
        overlay,
        "bq-default",
        config={"project": "my-test-project", "billing_project": "bill-proj", "enforcement_mode": "service"},
    )

    assert r.status_code == 200, r.text
    assert rebuilds == [1]


def test_a_connection_edit_that_keeps_the_projects_does_not_rebuild(overlay, rebuilds):
    _connection("bq-default", mode="service", is_default=True)

    r = _put_connection(overlay, "bq-default", name="renamed")

    assert r.status_code == 200, r.text
    assert rebuilds == []


def test_promoting_a_connection_on_another_project_rebuilds_the_extract(overlay, rebuilds):
    from src.repositories import source_connections_repo

    _connection("bq-default", mode="service", is_default=True)
    source_connections_repo().create(
        id="bq-other",
        name="bq-other",
        source_type="bigquery",
        config={"project": "other-project", "enforcement_mode": "service"},
        token_env=None,
        is_default=False,
        created_by="admin1",
    )

    r = _put_connection(overlay, "bq-other", is_default=True)

    assert r.status_code == 200, r.text
    assert rebuilds == [1]


def test_creating_a_default_connection_on_another_project_rebuilds_the_extract(overlay, rebuilds):
    r = overlay["client"].post(
        CONNECTIONS,
        json={
            "name": "bq-new",
            "source_type": "bigquery",
            "config": {"project": "other-project", "enforcement_mode": "service"},
            "is_default": True,
            "confirm_connection_change": True,
            "confirm_widen": True,
        },
        headers=_auth(overlay["admin_token"]),
    )

    assert r.status_code == 201, r.text
    assert rebuilds == [1]


def test_deleting_the_default_connection_rebuilds_the_extract(overlay, rebuilds):
    from src.repositories import source_connections_repo

    source_connections_repo().create(
        id="bq-default",
        name="bq-default",
        source_type="bigquery",
        config={"project": "other-project", "enforcement_mode": "service"},
        token_env=None,
        is_default=True,
        created_by="admin1",
    )

    r = overlay["client"].delete(
        f"{CONNECTIONS}/bq-default",
        params={"confirm_connection_change": True, "confirm_widen": True},
        headers=_auth(overlay["admin_token"]),
    )

    assert r.status_code == 204, r.text
    assert rebuilds == [1]


@pytest.mark.parametrize("surface", ["server-config", "configure"])
def test_moving_the_instance_project_rebuilds_the_extract(overlay, rebuilds, surface):
    save = _save_project if surface == "server-config" else _configure

    r = save(overlay, "other-project", confirm_widen=True)

    assert r.status_code == 200, r.text
    assert rebuilds == [1]


@pytest.mark.parametrize("surface", ["server-config", "configure"])
def test_an_instance_save_that_keeps_the_project_does_not_rebuild(overlay, rebuilds, surface):
    save = _save_project if surface == "server-config" else _configure

    r = save(overlay, "my-test-project")

    assert r.status_code == 200, r.text
    assert rebuilds == []


def test_moving_the_instance_project_under_a_default_connection_does_not_rebuild(overlay, rebuilds):
    _connection("bq-default", mode="service", is_default=True)

    r = _save_project(overlay, "other-project")

    assert r.status_code == 200, r.text
    assert rebuilds == []


def _on_event_loop() -> bool:
    import asyncio

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


@pytest.fixture
def project_reads(rebuilds, monkeypatch):
    import contextlib

    from app.api import admin
    from src.source_access import modes

    leased = {"held": False}
    reads: list[dict[str, bool]] = []

    @contextlib.contextmanager
    def recording_lease():
        leased["held"] = True
        try:
            yield
        finally:
            leased["held"] = False

    real = admin.resolved_bigquery_projects

    def recording_read():
        reads.append({"leased": leased["held"], "on_event_loop": _on_event_loop()})
        return real()

    monkeypatch.setattr(modes, "enforcement_write_lease", recording_lease)
    monkeypatch.setattr(admin, "resolved_bigquery_projects", recording_read)
    return reads


def test_a_connection_edit_reads_the_before_projects_under_the_lease(overlay, project_reads):
    _connection("bq-default", mode="service", is_default=True)

    r = _put_connection(overlay, "bq-default", config={"project": "other-project", "enforcement_mode": "service"})

    assert r.status_code == 200, r.text
    assert project_reads[0]["leased"] is True


def test_a_connection_create_reads_the_projects_under_the_lease_off_the_event_loop(overlay, project_reads):
    r = overlay["client"].post(
        CONNECTIONS,
        json={
            "name": "bq-new",
            "source_type": "bigquery",
            "config": {"project": "other-project", "enforcement_mode": "service"},
            "is_default": True,
            "confirm_connection_change": True,
            "confirm_widen": True,
        },
        headers=_auth(overlay["admin_token"]),
    )

    assert r.status_code == 201, r.text
    assert project_reads[0]["leased"] is True
    assert not any(read["on_event_loop"] for read in project_reads)


def test_a_connection_delete_reads_the_before_projects_under_the_lease(overlay, project_reads):
    from src.repositories import source_connections_repo

    source_connections_repo().create(
        id="bq-default",
        name="bq-default",
        source_type="bigquery",
        config={"project": "other-project", "enforcement_mode": "service"},
        token_env=None,
        is_default=True,
        created_by="admin1",
    )

    r = overlay["client"].delete(
        f"{CONNECTIONS}/bq-default",
        params={"confirm_connection_change": True, "confirm_widen": True},
        headers=_auth(overlay["admin_token"]),
    )

    assert r.status_code == 204, r.text
    assert project_reads[0]["leased"] is True


@pytest.mark.parametrize("surface", ["server-config", "configure"])
def test_an_instance_project_move_reads_the_before_projects_under_the_lease(overlay, project_reads, surface):
    save = _save_project if surface == "server-config" else _configure

    r = save(overlay, "other-project", confirm_widen=True)

    assert r.status_code == 200, r.text
    assert project_reads[0]["leased"] is True


def _create_default_connection(env, project):
    return env["client"].post(
        CONNECTIONS,
        json={
            "name": "bq-new",
            "source_type": "bigquery",
            "config": {"project": project, "enforcement_mode": "service"},
            "is_default": True,
            "confirm_connection_change": True,
            "confirm_widen": True,
        },
        headers=_auth(env["admin_token"]),
    )


def _delete_default_connection(env):
    return env["client"].delete(
        f"{CONNECTIONS}/bq-default",
        params={"confirm_connection_change": True, "confirm_widen": True},
        headers=_auth(env["admin_token"]),
    )


@pytest.mark.parametrize(
    ("surface", "seed_project", "expected"),
    [
        ("server-config", None, "project=other-project"),
        ("configure", None, "project=other-project"),
        ("connection-update", "my-test-project", "project=other-project"),
        ("connection-create", None, "project=other-project"),
        ("connection-delete", "other-project", "project=my-test-project"),
    ],
)
def test_a_projects_write_refreshes_the_cached_attach_url_at_once(
    overlay, rebuilds, monkeypatch, surface, seed_project, expected
):
    from src.db import cached_bigquery_attach_url, invalidate_bigquery_attach_url_cache

    monkeypatch.delenv("BIGQUERY_PROJECT", raising=False)
    if seed_project is not None:
        from src.repositories import source_connections_repo

        source_connections_repo().create(
            id="bq-default",
            name="bq-default",
            source_type="bigquery",
            config={"project": seed_project, "enforcement_mode": "service"},
            token_env=None,
            is_default=True,
            created_by="admin1",
        )
    invalidate_bigquery_attach_url_cache()
    assert cached_bigquery_attach_url() == f"project={seed_project or 'my-test-project'}"

    if surface == "server-config":
        r = _save_project(overlay, "other-project", confirm_widen=True)
    elif surface == "configure":
        r = _configure(overlay, "other-project", confirm_widen=True)
    elif surface == "connection-update":
        r = _put_connection(overlay, "bq-default", config={"project": "other-project", "enforcement_mode": "service"})
    elif surface == "connection-create":
        r = _create_default_connection(overlay, "other-project")
    else:
        r = _delete_default_connection(overlay)

    assert r.status_code in (200, 201, 204), r.text
    assert cached_bigquery_attach_url() == expected
