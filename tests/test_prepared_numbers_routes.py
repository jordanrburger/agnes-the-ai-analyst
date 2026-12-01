from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.auth.jwt import create_access_token

ARTIFACT = "art_missing_for_prepared"


@pytest.fixture
def client(seeded_app, monkeypatch):
    from src.artifacts import prepared_numbers

    monkeypatch.setattr(prepared_numbers, "enabled", lambda: True)
    monkeypatch.setattr("app.artifacts.access.ensure_artifacts_enabled", lambda: None)
    monkeypatch.setattr(
        "app.api.me_prepared_numbers._readable", lambda artifact_id, user: {"id": artifact_id, "data_mode": "viewer"}
    )
    return seeded_app["client"]


def _carried() -> dict:
    token = create_access_token(
        "analyst1", "analyst@test.com", extra_claims={"driving_chat_session_id": "chat-session-1"}
    )
    return {"Authorization": f"Bearer {token}"}


def _session() -> dict:
    return {"Authorization": f"Bearer {create_access_token('analyst1', 'analyst@test.com')}"}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/me/prepared-numbers"),
        ("GET", f"/api/me/prepared-numbers/{ARTIFACT}"),
        ("PUT", f"/api/me/prepared-numbers/{ARTIFACT}"),
        ("DELETE", f"/api/me/prepared-numbers/{ARTIFACT}"),
        ("DELETE", "/api/me/prepared-numbers"),
    ],
)
def test_a_session_driven_by_a_chat_cannot_reach_consent(client, method, path):
    answer = client.request(method, path, headers=_carried())
    assert answer.status_code == 403
    assert answer.json()["detail"]["error"] == "interactive_session_required"


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_a_consent_change_without_the_page_csrf_token_is_refused(client, method):
    refused = client.request(method, f"/api/me/prepared-numbers/{ARTIFACT}", headers=_session())
    assert refused.status_code == 403
    assert refused.json()["detail"]["error"] == "csrf_check_failed"

    client.cookies.set("web_csrf", "page-token")
    try:
        passed = client.request(
            method, f"/api/me/prepared-numbers/{ARTIFACT}", headers={**_session(), "X-CSRF-Token": "page-token"}
        )
    finally:
        client.cookies.delete("web_csrf")
    assert passed.status_code not in (401, 403), passed.text


def test_a_queued_preparation_outside_the_morning_window_does_nothing(monkeypatch):
    from app.worker import kinds_artifact_prepare
    from src.artifacts import prepared_numbers

    monkeypatch.setattr(kinds_artifact_prepare, "_available", lambda: None)
    ran: list[str] = []
    monkeypatch.setattr(prepared_numbers, "prepare", lambda *a, **k: ran.append("ran") or {"status": "prepared"})
    today = datetime.now(UTC).date().isoformat()
    payload = {"artifact_id": "a", "user_id": "u", "generation": 1, "day": today}

    monkeypatch.setattr(prepared_numbers, "window", lambda now: (False, today, UTC))
    assert kinds_artifact_prepare.run_prepare_pair(payload) == {"status": "skipped", "error_code": "outside_window"}
    monkeypatch.setattr(prepared_numbers, "window", lambda now: (True, "2026-12-03", UTC))
    assert kinds_artifact_prepare.run_prepare_pair({**payload, "day": "2026-12-02"})["error_code"] == "outside_window"
    assert ran == []
