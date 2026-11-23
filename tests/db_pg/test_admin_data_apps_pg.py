from __future__ import annotations

import pytest
import sqlalchemy as sa
import yaml

from app.auth.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("admin data apps need the Postgres backend")

    from app import instance_config

    state_dir = seeded_app_both["data_dir"] / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "instance.yaml").write_text(yaml.dump({"data_apps": {"enabled": True}}))
    instance_config._instance_config = None

    from src.repositories import data_apps_repo, users_repo

    for uid in ("owner1", "heir1", "viewer1"):
        users_repo().create(id=uid, email=f"{uid}@test.local", name=uid)
    apps = data_apps_repo()
    apps.create(slug="board", name="Board", owner_user_id="owner1")
    old_id = apps.create(slug="relic", name="Relic", owner_user_id="owner1")
    with apps._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE data_apps SET last_request_at = now() - interval '200 days' WHERE id = :id"),
            {"id": old_id},
        )
    tokens = {uid: create_access_token(uid, f"{uid}@test.local") for uid in ("owner1", "heir1", "viewer1")}
    tokens["admin"] = seeded_app_both["admin_token"]
    return {"client": seeded_app_both["client"], "tokens": tokens}


def test_admin_sees_every_app_and_a_person_does_not(env):
    client, tokens = env["client"], env["tokens"]
    rows = client.get("/api/admin/data-apps/usage", headers=_auth(tokens["admin"]))
    assert rows.status_code == 200, rows.text
    body = rows.json()
    assert {a["slug"] for a in body["apps"]} == {"board", "relic"}
    assert body["apps"][0]["slug"] == "relic" and body["apps"][0]["idle_days"] >= 199
    assert client.get("/api/admin/data-apps/usage", headers=_auth(tokens["viewer1"])).status_code == 403
    assert client.get("/api/data-apps?view=instance", headers=_auth(tokens["viewer1"])).status_code == 403


def test_the_admin_list_shows_every_app_and_marks_the_ones_only_an_admin_sees(env):
    client, tokens = env["client"], env["tokens"]
    listed = client.get("/api/data-apps", headers=_auth(tokens["admin"]))
    assert listed.status_code == 200, listed.text
    assert {a["slug"]: a["visible_as_admin"] for a in listed.json()} == {"board": True, "relic": True}
    owner = client.get("/api/data-apps", headers=_auth(tokens["owner1"])).json()
    assert {a["slug"]: a["visible_as_admin"] for a in owner} == {"board": False, "relic": False}
    assert client.get("/api/data-apps?view=mine", headers=_auth(tokens["admin"])).json() == []


def test_transfer_moves_the_app_after_the_owner_data_access_is_confirmed(env):
    client, tokens = env["client"], env["tokens"]
    url = "/api/admin/data-apps/board/transfer-ownership"
    from src.repositories import data_apps_repo

    parent = data_apps_repo().get_by_slug("board")
    data_apps_repo().create_draft(parent_app_id=parent["id"], slug="board-d1", branch="d1", owner_user_id="owner1")
    data_apps_repo().update(data_apps_repo().get_by_slug("board-d1")["id"], service_token_id="tok_old")
    refused = client.post(url, json={"to": "heir1@test.local"}, headers=_auth(tokens["admin"]))
    assert refused.status_code == 409
    assert refused.json()["detail"]["error"] == "transfer_needs_confirmation"
    done = client.post(
        url, json={"to": "heir1@test.local", "confirm_owner_data_access": True}, headers=_auth(tokens["admin"])
    )
    assert done.status_code == 200, done.text
    assert done.json()["new_owner_email"] == "heir1@test.local" and done.json()["redeploy_required"] is True
    mine = client.get("/api/data-apps?view=mine", headers=_auth(tokens["heir1"])).json()
    assert [a["slug"] for a in mine] == ["board"]
    from src.repositories import notifications_inbox_repo

    inbox = notifications_inbox_repo()
    assert [n["kind"] for n in inbox.list_for_user("owner1")] == ["data_app_transferred_away"]
    assert [n["kind"] for n in inbox.list_for_user("heir1")] == ["data_app_transferred"]
    assert client.get("/api/data-apps/board", headers=_auth(tokens["heir1"])).json()["state"] == "stopped"
    draft = data_apps_repo().get_by_slug("board-d1")
    assert (
        draft["state"] == "stopped" and draft["owner_user_id"] == data_apps_repo().get_by_slug("board")["owner_user_id"]
    )
    assert not draft.get("service_token_id")
    again = client.post(
        url, json={"to": "heir1@test.local", "confirm_owner_data_access": True}, headers=_auth(tokens["admin"])
    )
    assert again.status_code == 409 and again.json()["detail"] == "already_owner"


def test_a_failed_credential_revocation_keeps_the_owner_so_a_retry_finishes_the_cleanup(env, monkeypatch):
    client, tokens = env["client"], env["tokens"]
    url = "/api/admin/data-apps/board/transfer-ownership"
    body = {"to": "heir1@test.local", "confirm_owner_data_access": True}
    from app.api import data_apps
    from src.repositories import access_token_repo, data_apps_repo

    access_token_repo().create(id="tok_live", user_id="owner1", name="svc", token_hash="h", prefix="p")
    board = data_apps_repo().get_by_slug("board")
    data_apps_repo().update(board["id"], service_token_id="tok_live")
    real = data_apps.access_token_repo

    def broken():
        raise RuntimeError("token store down")

    monkeypatch.setattr(data_apps, "access_token_repo", broken)
    failed = client.post(url, json=body, headers=_auth(tokens["admin"]))
    assert failed.status_code == 503 and failed.json()["detail"] == "credential_revocation_failed"
    assert data_apps_repo().get_by_slug("board")["owner_user_id"] == "owner1"
    monkeypatch.setattr(data_apps, "access_token_repo", real)
    retried = client.post(url, json=body, headers=_auth(tokens["admin"]))
    assert retried.status_code == 200, retried.text
    assert data_apps_repo().get_by_slug("board")["owner_user_id"] == "heir1"
    assert access_token_repo().get_by_id("tok_live")["revoked_at"] is not None


def test_a_deploy_authorized_before_a_transfer_is_refused_and_frees_its_lease(env, monkeypatch):
    client, tokens = env["client"], env["tokens"]
    from app.api import data_apps
    from src.repositories import data_apps_repo

    real = data_apps._deploy_lease

    def transfer_while_waiting(slug, row):
        holder = real(slug, row)
        data_apps_repo().transfer_owner(row["id"], "heir1")
        return holder

    monkeypatch.setattr(data_apps, "_deploy_lease", transfer_while_waiting)
    refused = client.post("/api/data-apps/board/deploy", json={}, headers=_auth(tokens["admin"]))
    assert refused.status_code == 409 and refused.json()["detail"] == "app_ownership_changed"
    acquired, holder = data_apps.try_acquire_op_lease("board")
    assert acquired
    data_apps.release_op_lease("board", holder)


def test_a_cancelled_deploy_frees_its_lease(env, monkeypatch):
    import threading

    import anyio

    from app.api import data_apps
    from src.repositories import data_apps_repo

    started = threading.Event()
    proceed = threading.Event()

    def blocked_read(row):
        started.set()
        proceed.wait(10)
        return False

    monkeypatch.setattr(data_apps, "_owner_changed_since", blocked_read)
    row = data_apps_repo().get_by_slug("board")

    async def scenario():
        async with anyio.create_task_group() as tg:

            async def call():
                await data_apps.run_recorded_deploy(
                    "board", data_apps.DeployRequest(), {"id": "admin"}, None, row, trigger="manual"
                )

            tg.start_soon(call)
            assert await anyio.to_thread.run_sync(started.wait, 10)
            tg.cancel_scope.cancel()
            proceed.set()

    anyio.run(scenario)
    acquired, holder = data_apps.try_acquire_op_lease("board")
    assert acquired
    data_apps.release_op_lease("board", holder)


def test_cleanup_previews_first_and_deletes_only_with_confirmation(env):
    client, tokens = env["client"], env["tokens"]
    admin = _auth(tokens["admin"])
    preview = client.post("/api/admin/data-apps/gc", json={"idle_days": 90}, headers=admin)
    assert preview.status_code == 200
    assert [c["slug"] for c in preview.json()["candidates"]] == ["relic"]
    assert preview.json()["deleted"] == []
    assert (
        client.post("/api/admin/data-apps/gc", json={"idle_days": 90, "dry_run": False}, headers=admin).status_code
        == 400
    )
    assert client.post("/api/admin/data-apps/gc", json={"idle_days": 3}, headers=admin).status_code == 422
    done = client.post(
        "/api/admin/data-apps/gc",
        json={"idle_days": 90, "dry_run": False, "confirm": True, "slugs": ["relic", "board"]},
        headers=admin,
    )
    assert done.status_code == 200, done.text
    assert done.json()["deleted"] == ["relic"]
    assert done.json()["skipped"] == ["board"]
    slugs = {a["slug"] for a in client.get("/api/admin/data-apps/usage", headers=admin).json()["apps"]}
    assert slugs == {"board"}
