from __future__ import annotations

from argon2 import PasswordHasher

from app.auth.token_hash import ADMIN_RESET_TOKEN_PREFIX
from tests.helpers.auth import LINK_PAGE_CSRF_HEADERS


def _confirm(client, email: str, token: str, password: str):
    return client.post(
        "/auth/password/reset/confirm",
        data={"email": email, "token": token, "password": password, "confirm_password": password},
        headers=LINK_PAGE_CSRF_HEADERS,
        follow_redirects=False,
    )


def test_anonymous_reset_request_leaves_the_admin_link_valid_and_either_link_retires_both(
    tmp_path, monkeypatch, pg_engine
):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from src.repositories import users_repo

    users_repo().create(
        id="target1", email="target@example.com", name="T", password_hash=PasswordHasher().hash("orig-password-1")
    )

    sent: list[str] = []

    def _capture(request, email, token, *, reset_by=None):
        sent.append(token)
        return False

    monkeypatch.setattr("app.auth.providers.password.send_reset_email", _capture)

    issued = client.post("/api/users/target1/reset-password", headers={"Authorization": f"Bearer {admin_token}"})
    assert issued.status_code == 200, issued.text
    admin_link_token = sent[-1]
    assert admin_link_token.startswith(ADMIN_RESET_TOKEN_PREFIX)

    anon = client.post("/auth/password/reset", data={"email": "TARGET@example.com"})
    assert anon.status_code == 200, anon.text
    self_service_token = sent[-1]
    assert not self_service_token.startswith(ADMIN_RESET_TOKEN_PREFIX)

    used = _confirm(client, "target@example.com", admin_link_token, "admin-link-password-1")
    assert used.status_code in (302, 303), used.text

    client.cookies.clear()
    stale = _confirm(client, "target@example.com", self_service_token, "self-service-password-1")
    assert stale.status_code == 400, stale.text
    assert "access_token" not in stale.cookies
