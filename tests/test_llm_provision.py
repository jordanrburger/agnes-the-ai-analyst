from __future__ import annotations

import pytest

from app.instance_config import get_value, reset_cache

PROVISION = "/auth/llm/provision"
BOOTSTRAP = "b" * 40
BODY = {"provider": "vertex", "vertex": {"project_id": "agnes-fleet-vertex", "region": "eu"}}


@pytest.fixture
def client(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_BOOTSTRAP_TOKEN", BOOTSTRAP)
    reset_cache()
    yield seeded_app
    reset_cache()


def _post(client, body=BODY, token=BOOTSTRAP):
    headers = {"X-Bootstrap-Token": token} if token is not None else {}
    return client["client"].post(PROVISION, json=body, headers=headers)


REFUSED = [
    (BODY, None, 403),
    (BODY, "w" * 40, 403),
    ({**BODY, "chat": {"enabled": True}}, BOOTSTRAP, 422),
    ({**BODY, "vertex": {**BODY["vertex"], "model": "claude-opus-5-5"}}, BOOTSTRAP, 422),
    ({**BODY, "vertex": {"project_id": "Bad_Project", "region": "eu"}}, BOOTSTRAP, 422),
    ({**BODY, "vertex": {"project_id": "agnes-fleet-vertex", "region": "eu/../x"}}, BOOTSTRAP, 422),
    ({**BODY, "provider": "anthropic"}, BOOTSTRAP, 422),
    ({**BODY, "request_labels": {"agnes_workload": "chat"}}, BOOTSTRAP, 422),
    ({**BODY, "request_labels": {"agnes_instance": "Not Valid"}}, BOOTSTRAP, 422),
    ({**BODY, "request_labels": {"agnes_instance": "-prod-"}}, BOOTSTRAP, 422),
    ({**BODY, "request_labels": {f"k{i}": "v" for i in range(28)}}, BOOTSTRAP, 422),
    ({**BODY, "request_labels": {"gcp_project_id": "spoof"}}, BOOTSTRAP, 422),
    ({**BODY, "instance_slug": "9lives"}, BOOTSTRAP, 422),
    ({**BODY, "instance_slug": "prod-"}, BOOTSTRAP, 422),
    ({**BODY, "instance_slug": None}, BOOTSTRAP, 422),
    ({**BODY, "chat_enabled": False}, BOOTSTRAP, 422),
    ({**BODY, "chat_enabled": None}, BOOTSTRAP, 422),
    ({**BODY, "chat_enabled": "true"}, BOOTSTRAP, 422),
    ({**BODY, "chat_enabled": 1}, BOOTSTRAP, 422),
    ({**BODY, "model": "gpt-5"}, BOOTSTRAP, 422),
    ({**BODY, "model": "Claude-Opus-5-5"}, BOOTSTRAP, 422),
    ({**BODY, "model": None}, BOOTSTRAP, 422),
    ({**BODY, "background_model": "claude-" + "a" * 100}, BOOTSTRAP, 422),
]


def test_refused_calls_change_nothing(client):
    for body, token, status in REFUSED:
        assert _post(client, body, token).status_code == status, body
    reset_cache()
    assert get_value("chat", "llm", "vertex", "project_id") is None
    assert get_value("ai", "vertex", "project_id") is None
    assert get_value("chat", "enabled") is None
    assert get_value("ai", "model") is None
    assert get_value("instance", "slug") is None


def test_provision_is_idempotent_reports_restart_only_for_chat_and_keeps_an_admin_chat_off(client):
    body = {**BODY, "chat_enabled": True, "model": "claude-opus-5-5", "background_model": "claude-haiku-5-5"}
    first = _post(client, body)
    assert first.status_code == 200, first.text
    assert first.json() == {"changed": True, "restart_required": True}
    reset_cache()
    assert get_value("chat", "enabled") is True
    assert get_value("chat", "llm", "provider") == "vertex"
    assert get_value("chat", "llm", "vertex") == {"project_id": "agnes-fleet-vertex", "region": "eu"}
    assert get_value("ai", "provider") == "vertex"
    assert get_value("ai", "vertex", "region") == "eu"
    assert get_value("chat", "llm", "model") == get_value("ai", "model") == "claude-opus-5-5"
    assert get_value("chat", "vertex_background_model") == "claude-haiku-5-5"

    assert _post(client, body).json() == {"changed": False, "restart_required": False}

    admin = {"Authorization": f"Bearer {client['admin_token']}"}
    moved = client["client"].post(
        "/api/admin/server-config",
        json={
            "sections": {"ai": {"vertex": {"region": "us"}, "model": "claude-sonnet-5-5"}, "chat": {"enabled": False}}
        },
        headers=admin,
    )
    assert moved.status_code == 200, moved.text
    assert _post(client, body).json() == {"changed": True, "restart_required": False}
    reset_cache()
    assert get_value("chat", "enabled") is False
    assert get_value("ai", "vertex", "region") == "eu"
    assert get_value("ai", "model") == "claude-sonnet-5-5"


def test_request_labels_are_saved_without_a_label_switch(client):
    body = {**BODY, "request_labels": {"agnes_instance": "llm-test-b"}}
    assert _post(client, body).json() == {"changed": True, "restart_required": False}
    reset_cache()
    assert get_value("ai", "vertex", "request_labels") == {"agnes_instance": "llm-test-b"}
    assert get_value("features", "vertex_request_labels") is None
    assert _post(client, body).json() == {"changed": False, "restart_required": False}
    assert _post(client, {**BODY, "request_labels": {"team": "x"}}).status_code == 200
    overflow = _post(client, {**BODY, "request_labels": {f"k{i}": "v" for i in range(27)}})
    assert overflow.status_code == 422 and overflow.json()["detail"]["error"] == "too_many_labels"
    assert _post(client, {**BODY, "instance_slug": "llm-test-b"}).json()["changed"] is True
    reset_cache()
    assert get_value("instance", "slug") == "llm-test-b"
    fleet = {**BODY, "instance_slug": "llm-test-b", "request_labels": {}}
    assert _post(client, fleet).json() == {"changed": False, "restart_required": False}


def test_instance_slug_alone_is_saved_and_a_leftover_switch_key_never_counts_as_a_change(client):
    import os
    from pathlib import Path

    import yaml

    assert _post(client, {**BODY, "instance_slug": "llm-test-a"}).json()["changed"] is True
    reset_cache()
    assert get_value("instance", "slug") == "llm-test-a"
    overlay = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    stored = yaml.safe_load(overlay.read_text())
    stored.setdefault("features", {})["vertex_request_labels"] = False
    overlay.write_text(yaml.safe_dump(stored))
    reset_cache()
    assert get_value("ai", "vertex", "request_labels") is None
    for body in (
        {**BODY, "instance_slug": "llm-test-a"},
        {**BODY, "instance_slug": "llm-test-a", "request_labels": {}},
    ):
        assert _post(client, body).json() == {"changed": False, "restart_required": False}
        assert yaml.safe_load(overlay.read_text())["features"]["vertex_request_labels"] is False
