from __future__ import annotations

import pytest
import sqlalchemy as sa
import yaml

from app.auth.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class _PausedRunner:
    def __init__(self):
        self.stop_calls: list[tuple[str, str]] = []

    def stop(self, slug, mode="recreate"):
        self.stop_calls.append((slug, mode))
        return {"container": "absent", "ready": False}

    def status(self, slug):
        return {"container": "paused", "ready": False}


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("stop_paused_after_s is a Postgres-only column")
    import app.api.data_apps as data_apps_api
    from app import instance_config
    from src.repositories import (
        data_apps_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    state_dir = seeded_app_both["data_dir"] / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "instance.yaml").write_text(yaml.dump({"data_apps": {"enabled": True}}))
    instance_config._instance_config = None
    runner = _PausedRunner()
    monkeypatch.setattr(data_apps_api, "_runner", lambda: runner)

    users_repo().create(id="owner1", email="owner@test.local", name="Owner")
    authors = user_groups_repo().create(name="App authors", description="test")
    user_group_members_repo().add_member("owner1", authors["id"], source="system_seed")
    resource_grants_repo().create(
        group_id=authors["id"], resource_type="data_app_authoring", resource_id="data_app_authoring"
    )
    data_apps_repo().create(slug="survey", name="Survey", owner_user_id="owner1", sleep_mode="pause")
    return {**seeded_app_both, "owner_token": create_access_token("owner1", "owner@test.local"), "runner": runner}


def _patch(env, token, body):
    return env["client"].patch("/api/data-apps/survey", json=body, headers=_auth(token))


def _asleep_for(slug: str, hours: int) -> None:
    from src.repositories import data_apps_repo

    repo = data_apps_repo()
    row = repo.get_by_slug(slug)
    repo.set_state(row["id"], "sleeping")
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE data_apps SET asleep_since = now() - make_interval(hours => :h) WHERE slug = :slug"),
            {"h": hours, "slug": slug},
        )


def test_an_owner_may_shorten_a_paused_apps_memory_and_an_admin_may_keep_it_longer(env):
    owner, admin = env["owner_token"], env["admin_token"]

    r = _patch(env, owner, {"stop_paused_after_s": 3600})
    assert r.status_code == 200, r.text
    assert (r.json()["stop_paused_after_s"], r.json()["sleep_limits"]["stop_paused_after_s"]) == (3600, 14400)
    for longer in (28800, 0):
        r = _patch(env, owner, {"stop_paused_after_s": longer})
        assert (r.status_code, r.json()["detail"]) == (
            403,
            {"error": "stop_paused_after_above_limit", "stop_paused_after_s": 14400},
        )
    assert _patch(env, admin, {"stop_paused_after_s": 0}).json()["stop_paused_after_s"] == 0
    r = _patch(env, owner, {"stop_paused_after_s": None})
    assert (r.status_code, r.json()["stop_paused_after_s"]) == (200, None)


def test_reap_idle_frees_a_paused_app_after_its_own_time(env):
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug="kept", name="Kept", owner_user_id="owner1", sleep_mode="pause")
    data_apps_repo().set_stop_paused_after_s("kept", 0)
    data_apps_repo().set_stop_paused_after_s("survey", 3600)
    _asleep_for("survey", 2)
    _asleep_for("kept", 48)

    r = env["client"].post("/api/data-apps/reap-idle", headers=_auth(env["admin_token"]))
    assert r.status_code == 200, r.text
    assert r.json()["released"] == ["survey"]
    assert env["runner"].stop_calls == [("survey", "recreate")]
    assert data_apps_repo().get_by_slug("survey")["state"] == "sleeping"


def test_reap_idle_rechecks_the_limit_under_the_lease(env):
    from datetime import UTC, datetime

    from app.api.data_apps import _release_long_paused
    from src.repositories import data_apps_repo

    repo = data_apps_repo()
    repo.set_stop_paused_after_s("survey", 3600)
    _asleep_for("survey", 2)
    stale = repo.list(state="sleeping", limit=100000)
    repo.set_stop_paused_after_s("survey", 0)

    class _ListsStaleRows:
        def list(self, **_):
            return stale

        def __getattr__(self, name):
            return getattr(repo, name)

    assert _release_long_paused(_ListsStaleRows(), datetime.now(UTC)) == []
    assert env["runner"].stop_calls == []


@pytest.mark.parametrize("extra", [{}, {"env": {"REGION": "eu"}}])
def test_switching_a_sleeping_paused_app_to_recreate_frees_its_memory(env, extra):
    from src.repositories import data_apps_repo

    _asleep_for("survey", 0)

    r = _patch(env, env["owner_token"], {"sleep_mode": "recreate", **extra})
    assert r.status_code == 200, r.text
    assert env["runner"].stop_calls == [("survey", "recreate")]
    assert data_apps_repo().get_by_slug("survey")["state"] == "sleeping"


def test_editing_a_sleeping_app_does_not_restart_its_pause_time(env):
    from src.repositories import data_apps_repo

    data_apps_repo().set_stop_paused_after_s("survey", 3600)
    _asleep_for("survey", 6)
    data_apps_repo().set_description_override("survey", "edited while asleep")

    r = env["client"].post("/api/data-apps/reap-idle", headers=_auth(env["admin_token"]))
    assert r.json()["released"] == ["survey"]


def test_the_sleep_clock_starts_when_an_app_falls_asleep_and_stops_when_it_wakes(env):
    from src.repositories import data_apps_repo

    repo = data_apps_repo()
    app_id = repo.get_by_slug("survey")["id"]
    assert repo.get(app_id)["asleep_since"] is None

    repo.set_state(app_id, "sleeping")
    fell_asleep = repo.get(app_id)["asleep_since"]
    assert fell_asleep is not None
    repo.set_state(app_id, "sleeping", "a new detail")
    assert repo.get(app_id)["asleep_since"] == fell_asleep

    repo.set_state(app_id, "running")
    assert repo.get(app_id)["asleep_since"] is None
