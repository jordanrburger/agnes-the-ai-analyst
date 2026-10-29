from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

TENANT = "11111111-1111-1111-1111-111111111111"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _next_due() -> str | None:
    from connectors.sharepoint.access.memberships import entra_provider_type
    from src.repositories import sharepoint_memberships_repo

    now = datetime.now(UTC)
    user = sharepoint_memberships_repo().next_due_user(
        TENANT,
        now - timedelta(hours=4),
        provider_type=entra_provider_type(),
        retry_failed_before=now - timedelta(minutes=10),
        pass_started_at=now,
    )
    return user["user_id"] if user else None


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only")
    monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "true")
    from app.coordination.factory import reset_coordination_for_tests
    from connectors.sharepoint.access.memberships import entra_provider_type
    from src.db_pg import get_engine
    from src.repositories import sharepoint_memberships_repo, source_connections_repo

    source_connections_repo().create(
        id="conn1", name="sp", source_type="sharepoint", config={"tenant_id": TENANT, "client_id": "c"}
    )
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO user_external_identities (user_id, provider_type, subject, tenant_id, email_at_link) "
                "VALUES ('analyst1', :pt, 'oid-a', :t, 'analyst@test.com')"
            ),
            {"pt": entra_provider_type(), "t": TENANT},
        )
    sharepoint_memberships_repo().replace_user_snapshot(
        "analyst1", tenant_id=TENANT, object_id="oid-a", account_enabled=True, user_type="Member", members=[]
    )
    reset_coordination_for_tests()
    return seeded_app_both


def _users_part_jobs() -> list[dict]:
    from src.repositories import jobs_repo

    return jobs_repo().list_by_idempotency_prefix("sp-membership-part:conn1:users:", statuses=["queued"])


def test_admin_refresh_now_for_one_user_puts_them_first_and_queues_the_users_part(env):
    client = env["client"]
    assert _next_due() is None
    resp = client.post("/api/admin/sharepoint/users/analyst1/membership-refresh", headers=_auth(env["admin_token"]))
    assert resp.status_code == 202, resp.text
    assert [j["connection_id"] for j in resp.json()["jobs"]] == ["conn1"]
    assert _next_due() == "analyst1"
    assert len(_users_part_jobs()) == 1
    again = client.post("/api/admin/sharepoint/users/analyst1/membership-refresh", headers=_auth(env["admin_token"]))
    assert again.json()["jobs"][0]["deduped"] is True and len(_users_part_jobs()) == 1


def test_admin_refresh_now_is_refused_without_a_linked_identity_and_for_a_non_admin(env):
    client = env["client"]
    unlinked = client.post("/api/admin/sharepoint/users/admin1/membership-refresh", headers=_auth(env["admin_token"]))
    assert unlinked.status_code == 409 and unlinked.json()["detail"]["error"] == "no_linked_entra_identity"
    denied = client.post("/api/admin/sharepoint/users/analyst1/membership-refresh", headers=_auth(env["analyst_token"]))
    assert denied.status_code == 403
    assert _next_due() is None


def test_connection_refresh_now_marks_every_linked_user_of_the_tenant_due(env):
    resp = env["client"].post(
        "/api/admin/sharepoint/connections/conn1/access/membership-refresh", headers=_auth(env["admin_token"])
    )
    assert resp.status_code == 202, resp.text
    assert _next_due() == "analyst1"


@pytest.fixture
def document_mode(monkeypatch):
    from src.sharepoint_access import read_model

    monkeypatch.setattr(read_model, "current", lambda: "document")


def test_self_refresh_puts_me_first_and_a_second_click_within_a_minute_is_refused(env, document_mode):
    client = env["client"]
    resp = client.post("/api/me/sharepoint-access/membership-refresh", headers=_auth(env["analyst_token"]))
    assert resp.status_code == 202, resp.text
    assert [j["connection_id"] for j in resp.json()["jobs"]] == ["conn1"]
    assert _next_due() == "analyst1"
    again = client.post("/api/me/sharepoint-access/membership-refresh", headers=_auth(env["analyst_token"]))
    assert again.status_code == 429
    assert 1 <= again.json()["detail"]["retry_after_seconds"] <= 60
    assert int(again.headers["Retry-After"]) == again.json()["detail"]["retry_after_seconds"]


def test_self_refresh_is_refused_without_a_linked_identity_or_outside_the_document_model(env, monkeypatch):
    client = env["client"]
    collection = client.post("/api/me/sharepoint-access/membership-refresh", headers=_auth(env["analyst_token"]))
    assert collection.status_code == 409 and collection.json()["detail"]["error"] == "document_read_model_off"
    from src.sharepoint_access import read_model

    monkeypatch.setattr(read_model, "current", lambda: "document")
    unlinked = client.post("/api/me/sharepoint-access/membership-refresh", headers=_auth(env["admin_token"]))
    assert unlinked.status_code == 409 and unlinked.json()["detail"]["error"] == "no_linked_entra_identity"
    assert (
        client.post("/api/me/sharepoint-access/membership-refresh", headers=_auth(env["analyst_token"])).status_code
        == 202
    )


def test_sign_in_queues_a_refresh_only_when_the_snapshot_is_missing_or_stale(env, document_mode):
    from connectors.sharepoint.access.memberships import entra_provider_type
    from src.db_pg import get_engine
    from src.sharepoint_access.sign_in import on_identity_bound

    on_identity_bound("analyst1", entra_provider_type())
    assert _users_part_jobs() == []
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE sp_membership_snapshots SET completed_at = :old, last_attempt_at = :old"),
            {"old": datetime.now(UTC) - timedelta(days=1)},
        )
    on_identity_bound("analyst1", entra_provider_type())
    assert _next_due() == "analyst1"
    assert len(_users_part_jobs()) == 1


def test_sign_in_keeps_the_retry_backoff_after_a_failed_first_attempt(env, document_mode):
    from connectors.sharepoint.access.memberships import entra_provider_type
    from src.db_pg import get_engine
    from src.sharepoint_access.sign_in import on_identity_bound

    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE sp_membership_snapshots SET completed_at = NULL, last_attempt_status = 'failed', "
                "last_attempt_at = :now"
            ),
            {"now": datetime.now(UTC)},
        )
    on_identity_bound("analyst1", entra_provider_type())
    assert _users_part_jobs() == []
