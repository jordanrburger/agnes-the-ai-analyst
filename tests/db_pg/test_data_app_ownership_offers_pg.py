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
        pytest.skip("data app ownership offers need the Postgres backend")

    from app import instance_config

    state_dir = seeded_app_both["data_dir"] / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "instance.yaml").write_text(yaml.dump({"data_apps": {"enabled": True}}))
    instance_config._instance_config = None

    from src.repositories import data_apps_repo, users_repo

    for uid in ("owner1", "heir1", "other1"):
        users_repo().create(id=uid, email=f"{uid}@test.local", name=uid)
    apps = data_apps_repo()
    apps.create(slug="board", name="Board", owner_user_id="owner1")
    tokens = {uid: create_access_token(uid, f"{uid}@test.local") for uid in ("owner1", "heir1", "other1")}
    tokens["admin"] = seeded_app_both["admin_token"]
    return {"client": seeded_app_both["client"], "tokens": tokens}


def _offer(env, **body):
    payload = {"to_email": "heir1@test.local", "confirm_owner_data_access": True, **body}
    return env["client"].post(
        "/api/data-apps/board/ownership-offers", json=payload, headers=_auth(env["tokens"]["owner1"])
    )


def _owner_of(slug: str) -> str:
    from src.repositories import data_apps_repo

    return data_apps_repo().get_by_slug(slug)["owner_user_id"]


def test_offer_then_accept_moves_the_app_and_keeps_the_previous_owner_as_collaborator(env):
    client, tokens = env["client"], env["tokens"]
    refused = _offer(env, confirm_owner_data_access=False)
    assert refused.status_code == 409
    assert refused.json()["detail"]["error"] == "transfer_needs_confirmation"
    created = _offer(env, message="yours now")
    assert created.status_code == 201, created.text
    offer = created.json()
    assert offer["status"] == "pending" and offer["keep_as_collaborator"] is True and offer["owner_data_access"]
    assert _offer(env).json()["detail"]["error"] == "transfer_pending"
    incoming = client.get("/api/data-app-ownership-offers", headers=_auth(tokens["heir1"])).json()
    assert [o["id"] for o in incoming["data"]] == [offer["id"]]
    assert client.get("/api/data-app-ownership-offers", headers=_auth(tokens["other1"])).json()["data"] == []
    url = f"/api/data-app-ownership-offers/{offer['id']}/accept"
    assert client.post(url, json={}, headers=_auth(tokens["other1"])).status_code == 404
    unconfirmed = client.post(url, json={}, headers=_auth(tokens["heir1"]))
    assert unconfirmed.status_code == 409
    assert unconfirmed.json()["detail"]["error"] == "transfer_needs_confirmation"
    done = client.post(url, json={"confirm_owner_data_access": True}, headers=_auth(tokens["heir1"]))
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "accepted" and done.json()["redeploy_required"] is True
    assert _owner_of("board") == "heir1"
    from src.repositories import data_app_collaborators_repo, data_apps_repo

    rows = data_app_collaborators_repo().list_for_app(data_apps_repo().get_by_slug("board")["id"])
    assert [(r["principal_type"], r["principal_id"]) for r in rows] == [("user", "owner1")]
    again = client.post(url, json={"confirm_owner_data_access": True}, headers=_auth(tokens["heir1"]))
    assert again.status_code == 200 and again.json()["status"] == "accepted"


def test_decline_and_cancel_leave_the_owner_in_place(env):
    client, tokens = env["client"], env["tokens"]
    first = _offer(env, keep_as_collaborator=False).json()
    declined = client.post(f"/api/data-app-ownership-offers/{first['id']}/decline", headers=_auth(tokens["heir1"]))
    assert declined.status_code == 200 and declined.json()["status"] == "declined"
    second = _offer(env).json()
    assert (
        client.post(f"/api/data-app-ownership-offers/{second['id']}/cancel", headers=_auth(tokens["heir1"])).status_code
        == 404
    )
    cancelled = client.post(f"/api/data-app-ownership-offers/{second['id']}/cancel", headers=_auth(tokens["owner1"]))
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    late = client.post(
        f"/api/data-app-ownership-offers/{second['id']}/accept",
        json={"confirm_owner_data_access": True},
        headers=_auth(tokens["heir1"]),
    )
    assert late.status_code == 409 and late.json()["detail"]["error"] == "transfer_closed"
    assert _owner_of("board") == "owner1"


def test_cancel_during_an_accept_cannot_undo_it_and_a_failed_accept_reopens_the_offer(env, monkeypatch):
    import app.api.data_apps as data_apps_api

    client, tokens = env["client"], env["tokens"]
    offer = _offer(env).json()
    accept_url = f"/api/data-app-ownership-offers/{offer['id']}/accept"
    cancel_url = f"/api/data-app-ownership-offers/{offer['id']}/cancel"
    real_revoke = data_apps_api.revoke_app_credentials_or_raise

    def failing(_row):
        raise RuntimeError("vault down")

    monkeypatch.setattr(data_apps_api, "revoke_app_credentials_or_raise", failing)
    failed = client.post(accept_url, json={"confirm_owner_data_access": True}, headers=_auth(tokens["heir1"]))
    assert failed.status_code == 503
    assert _owner_of("board") == "owner1"
    pending = client.get("/api/data-app-ownership-offers?direction=outgoing", headers=_auth(tokens["owner1"])).json()
    assert [o["id"] for o in pending["data"]] == [offer["id"]]

    seen = {}

    def cancelling(row):
        seen["cancel"] = client.post(cancel_url, headers=_auth(tokens["owner1"]))
        return real_revoke(row)

    monkeypatch.setattr(data_apps_api, "revoke_app_credentials_or_raise", cancelling)
    done = client.post(accept_url, json={"confirm_owner_data_access": True}, headers=_auth(tokens["heir1"]))
    assert done.status_code == 200 and done.json()["status"] == "accepted"
    assert seen["cancel"].status_code == 409 and seen["cancel"].json()["detail"]["error"] == "transfer_closed"
    assert _owner_of("board") == "heir1"


def test_an_interrupted_accept_is_reopened_and_the_recipient_search_needs_no_artifacts(env):
    from src.repositories import data_app_ownership_offers_repo

    client, tokens = env["client"], env["tokens"]
    found = client.get("/api/data-app-ownership-offers/people?q=heir", headers=_auth(tokens["owner1"]))
    assert found.status_code == 200
    assert [p["email"] for p in found.json()["data"]] == ["heir1@test.local"]
    offer = _offer(env).json()
    repo = data_app_ownership_offers_repo()
    with repo.engine.begin() as conn:
        assert repo.transition(conn, offer["id"], to="accepted", decided_by="heir1", close_reason="in_progress:old")
        conn.execute(
            sa.text("UPDATE data_app_ownership_offers SET decided_at = now() - interval '1 hour' WHERE id = :id"),
            {"id": offer["id"]},
        )
    assert _owner_of("board") == "owner1"
    done = client.post(
        f"/api/data-app-ownership-offers/{offer['id']}/accept",
        json={"confirm_owner_data_access": True},
        headers=_auth(tokens["heir1"]),
    )
    assert done.status_code == 200 and done.json()["status"] == "accepted"
    assert _owner_of("board") == "heir1"
    assert repo.get(offer["id"])["close_reason"] is None


def test_only_the_owner_offers_to_an_active_other_person_and_within_the_daily_quota(env, monkeypatch):
    client, tokens = env["client"], env["tokens"]
    stranger = client.post(
        "/api/data-apps/board/ownership-offers",
        json={"to_email": "heir1@test.local", "confirm_owner_data_access": True},
        headers=_auth(tokens["other1"]),
    )
    assert stranger.status_code in (403, 404)
    assert _offer(env, to_email="owner1@test.local").json()["detail"]["error"] == "invalid_transfer_target"
    assert _offer(env, to_email="nobody@test.local").json()["detail"]["error"] == "invalid_transfer_target"
    from src.data_apps import ownership_offers

    monkeypatch.setattr(ownership_offers, "OWNER_DAILY_QUOTA", 1)
    first = _offer(env).json()
    client.post(f"/api/data-app-ownership-offers/{first['id']}/cancel", headers=_auth(tokens["owner1"]))
    limited = _offer(env)
    assert limited.status_code == 429 and limited.json()["detail"]["error"] == "quota_exceeded"


def test_an_offer_closes_when_the_app_is_trashed_or_changes_owner_another_way(env):
    client, tokens = env["client"], env["tokens"]
    from src.data_apps import ownership_offers

    offer = _offer(env).json()
    trashed = client.post("/api/data-apps/board/trash", headers=_auth(tokens["owner1"]))
    if trashed.status_code == 200:
        closed = ownership_offers.get_offer(offer["id"], "owner1")
        assert closed["status"] == "closed" and closed["close_reason"] == "trashed"
        client.post("/api/data-apps/board/restore", headers=_auth(tokens["owner1"]))
    second = _offer(env).json()
    moved = client.post(
        "/api/admin/data-apps/board/transfer-ownership",
        json={"to": "other1@test.local", "confirm_owner_data_access": True},
        headers=_auth(tokens["admin"]),
    )
    assert moved.status_code == 200, moved.text
    after = ownership_offers.get_offer(second["id"], "owner1")
    assert after["status"] == "closed" and after["close_reason"] == "owner_changed"
    assert _owner_of("board") == "other1"
