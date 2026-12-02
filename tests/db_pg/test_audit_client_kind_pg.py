from __future__ import annotations

import hashlib
import uuid

import pytest

pytestmark = pytest.mark.pg_only


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")


def _pat(user_id: str, email: str) -> str:
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(user_id, email, token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="client-kind-pat",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
    )
    return token


def _created_kind(artifact_id: str) -> str | None:
    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action="artifact.create", resource=artifact_id)
    assert len(rows) == 1, rows
    return rows[0]["client_kind"]


def test_artifact_create_row_names_the_credential_channel(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Artifacts are Postgres-only (A3 ratchet)")
    client = seeded_app_both["client"]
    body = {"markdown": "# kind\n\nbody", "title": "Kind"}

    by_pat = client.post(
        "/api/artifacts", json=body, headers={"Authorization": f"Bearer {_pat('analyst1', 'analyst@test.com')}"}
    )
    assert by_pat.status_code == 201, by_pat.text
    assert _created_kind(by_pat.json()["id"]) == "cli"

    client.cookies.set("access_token", seeded_app_both["analyst_token"])
    try:
        by_session = client.post("/api/artifacts", json=body)
    finally:
        client.cookies.clear()
    assert by_session.status_code == 201, by_session.text
    assert _created_kind(by_session.json()["id"]) == "web"
