from __future__ import annotations

import json
import os
import re
import sys
import uuid
from pathlib import Path

import pytest

from tests.artifacts.fakes import FakeObjectStore
from tests.test_cli_app_edition import _last_error_log, _route_cli_through, _run_main

pytestmark = pytest.mark.pg_only

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "desktop_cli"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))["entries"]
REGENERATE = os.environ.get("AGNES_REGEN_GOLDENS") == "1"
SWITCHES_ON = {"agent_conversations", "agent_topics", "chat_channels", "standing_instructions"}
FREE_KEYS = {"cli_version"}
VOLATILE = [
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})?"), "<timestamp>"),
    (re.compile(r"^\d{4}-\d{2}(-\d{2})?$"), "<date>"),
    (re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"), "<uuid>"),
    (re.compile(r"(?<![0-9a-zA-Z])[0-9a-f]{12,64}(?![0-9a-zA-Z])"), "<hex>"),
]


def _normalise(value, known: dict[str, str]):
    if isinstance(value, dict):
        return {key: "<free>" if key in FREE_KEYS else _normalise(item, known) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalise(item, known) for item in value]
    if not isinstance(value, str):
        return value
    for raw, token in sorted(known.items(), key=lambda pair: -len(pair[1])):
        value = value.replace(token, f"<{raw}>")
    for pattern, token in VOLATILE:
        value = pattern.sub(token, value)
    return value


def _pick(document, path: list):
    for step in path:
        document = document[step]
    return document


def _install_app_edition(tmp_path: Path, monkeypatch) -> None:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "agnes-app-bundle.json").write_text(json.dumps({"edition": "app"}), encoding="utf-8")
    monkeypatch.setattr(sys, "prefix", str(bundle))
    (tmp_path / "config").mkdir()
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")


def _enable_desktop_features(monkeypatch, client) -> None:
    from app import switches
    from app.chat.persistence import ChatRepository

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name in SWITCHES_ON else real(name))
    monkeypatch.setenv("AGNES_CHAT_ENABLED", "true")
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    client.app.state.chat_repo = ChatRepository(None)


def _seed(client, admin: dict, tmp_path: Path) -> dict[str, str]:
    from app.chat.types import Surface
    from src.repositories import (
        agents_repo,
        chat_session_repo,
        data_packages_repo,
        notifications_inbox_repo,
        resource_grants_repo,
        table_registry_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="admin1", name="Support Bot", slug="support-bot")
    allowed = client.put("/api/v1/agents/support-bot/allow-in-channels", json={"allowed": True}, headers=admin)
    assert allowed.status_code == 200, allowed.text
    table_registry_repo().register(
        id="t_orders", name="t_orders", source_type="local", query_mode="local", registered_by="admin1"
    )
    package_id = data_packages_repo().create(
        name="Sales", slug="sales", description="", icon=None, color=None, created_by="admin1"
    )
    data_packages_repo().add_table(package_id, "t_orders", added_by="admin1")
    team = user_groups_repo().create(name="Data team", created_by="admin1")
    user_group_members_repo().add_member("admin1", team["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(team["id"], "data_package", package_id, assigned_by="admin1")
    channel = client.post(
        "/api/v1/chat-channels",
        json={"name": "Pricing", "agent": "support-bot", "scope": [{"type": "data_package", "id": package_id}]},
        headers=admin,
    )
    assert channel.status_code == 201, channel.text
    artifact = client.post("/api/artifacts", json={"markdown": "# Plan", "title": "Plan"}, headers=admin)
    assert artifact.status_code in (200, 201), artifact.text
    notifications_inbox_repo().add(user_id="admin1", kind="artifact_mention", title="Plan", event_key="golden-1")
    session = chat_session_repo().create_session(user_email="admin@test.com", surface=Surface.API, title="Q3")
    upload = tmp_path / "pricing-notes.txt"
    upload.write_text("quarterly pricing notes\n", encoding="utf-8")
    return {
        "agent_id": agent_id,
        "package_id": package_id,
        "channel_id": channel.json()["id"],
        "artifact_id": artifact.json()["id"],
        "session_id": session.id,
        "upload_path": str(upload),
    }


def _run_entry(monkeypatch, capsys, entry: dict, known: dict[str, str]):
    argv = [re.sub(r"\{(\w+)\}", lambda m: known[m.group(1)], arg) for arg in entry["argv"]]
    code, out, err = _run_main(monkeypatch, capsys, *argv)
    assert code == 0, f"agnes {' '.join(argv)} exited {code}: {out}{err}\n{_last_error_log()}"
    document = json.loads(out)
    for name, path in entry.get("capture", {}).items():
        known[name] = str(_pick(document, path))
    return document


@pytest.mark.parametrize("phase", ["empty", "seeded"])
def test_every_desktop_command_prints_the_recorded_shape(
    phase, state_backend, seeded_app_both, tmp_path, monkeypatch, capsys
):
    if state_backend != "pg":
        pytest.skip("the desktop reads a Postgres-backed instance")
    _install_app_edition(tmp_path, monkeypatch)
    client = seeded_app_both["client"]
    admin = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    _enable_desktop_features(monkeypatch, client)
    _route_cli_through(monkeypatch, client)
    monkeypatch.setenv("AGNES_SERVER", "http://testserver")
    monkeypatch.setenv("AGNES_TOKEN", seeded_app_both["admin_token"])
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(workspace))
    known = {"tmp_path": str(tmp_path)}
    if phase == "seeded":
        known.update(_seed(client, admin, tmp_path))

    mismatches = []
    for entry in [entry for entry in MANIFEST if entry["phase"] == phase]:
        produced = _normalise(_run_entry(monkeypatch, capsys, entry, known), known)
        golden = FIXTURES / entry["file"]
        if REGENERATE:
            golden.write_text(json.dumps(produced, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        elif not golden.exists() or json.loads(golden.read_text(encoding="utf-8")) != produced:
            mismatches.append(entry["name"])
    assert not mismatches, f"desktop CLI output drifted from {FIXTURES}: {mismatches}; AGNES_REGEN_GOLDENS=1 rewrites"


def test_the_manifest_and_the_golden_directory_agree():
    names = [entry["name"] for entry in MANIFEST]
    assert len(names) == len(set(names))
    listed = {entry["file"] for entry in MANIFEST}
    on_disk = {path.name for path in FIXTURES.glob("*.json")} - {"manifest.json"}
    assert listed == on_disk
    for entry in MANIFEST:
        assert "--json" in entry["argv"], entry["name"]
        assert entry["phase"] in {"empty", "seeded"}
