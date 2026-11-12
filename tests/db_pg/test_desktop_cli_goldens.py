from __future__ import annotations

import json
import os
import re
import sys
import uuid
from pathlib import Path

import pytest

from tests.artifacts.fakes import FakeObjectStore
from tests.test_cli_app_edition import _route_cli_through, _run_desktop_form

pytestmark = pytest.mark.pg_only

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "desktop_cli"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
CONTRACTS = MANIFEST["contracts"]
ENTRIES = MANIFEST["entries"]
REGENERATE = os.environ.get("AGNES_REGEN_GOLDENS") == "1"
SWITCHES_ON = {"agent_conversations", "agent_topics", "chat_channels", "standing_instructions"}
FREE_KEYS = {"cli_version"}
VOLATILE = [
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})?"), "<timestamp>"),
    (re.compile(r"^\d{4}-\d{2}(-\d{2})?$"), "<date>"),
    (re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"), "<uuid>"),
    (re.compile(r"(?<![0-9a-zA-Z])[0-9a-f]{12,64}(?![0-9a-zA-Z])"), "<hex>"),
]
JSON_TYPES = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: (
        isinstance(v, (int, float)) and not isinstance(v, bool) and float(v).is_integer() and abs(v) <= 2**53
    ),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
}


def _steps(path: str) -> list[str]:
    steps: list[str] = []
    for segment in filter(None, path.split(".")):
        name = segment.removesuffix("[]")
        steps += [name] if name else []
        steps += ["[]"] if segment.endswith("[]") else []
    return steps


def _locate(node, steps: list[str]) -> list[tuple[bool, object]]:
    if not steps:
        return [(True, node)]
    head, rest = steps[0], steps[1:]
    if head == "[]":
        return [found for item in node for found in _locate(item, rest)] if isinstance(node, list) else []
    if not isinstance(node, dict):
        return []
    return _locate(node[head], rest) if head in node else [(False, None)]


def _contract_violations(document, contract: dict, min_items: int) -> list[str]:
    violations = []
    for field in contract["fields"]:
        allowed = field["type"].split("|")
        for present, value in _locate(document, _steps(field["path"])):
            if not present:
                if field["required"]:
                    violations.append(f"{field['path']} is missing")
            elif not any(JSON_TYPES[name](value) for name in allowed):
                violations.append(f"{field['path']} is {type(value).__name__}, expected {field['type']}")
    if contract.get("rows") is not None:
        located = _locate(document, _steps(contract["rows"]))
        rows = sum(len(value) for present, value in located if present and isinstance(value, list))
        if rows < min_items:
            violations.append(f"{contract['rows'] or 'the document'} has {rows} rows, expected at least {min_items}")
    return violations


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


def _seed(client, admin: dict, tmp_path: Path, monkeypatch, capsys) -> dict[str, str]:
    from app.chat.types import Surface
    from src.repositories import (
        agents_repo,
        chat_message_repo,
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
    comment = tmp_path / "comment.md"
    comment.write_text("Looks right.", encoding="utf-8")
    _run_desktop_form(
        monkeypatch, capsys, "artifact", "comment", "--file", str(comment), "--json", "--", artifact.json()["id"]
    )
    watch_channel = client.post(
        "/api/me/artifact-watch-channels",
        json={
            "name": "Digest",
            "digest_minutes": 15,
            "target_kind": "agent",
            "agent": "support-bot",
            "instruction": "Summarise the changes.",
            "deliver_to": "agnes",
        },
        headers=admin,
    )
    assert watch_channel.status_code == 201, watch_channel.text
    _run_desktop_form(
        monkeypatch,
        capsys,
        "artifact",
        "watch",
        "add",
        "--channel",
        watch_channel.json()["id"],
        "--events",
        "version,comment",
        "--json",
        "--",
        artifact.json()["id"],
    )
    notifications_inbox_repo().add(user_id="admin1", kind="artifact_mention", title="Plan", event_key="golden-1")
    session = chat_session_repo().create_session(user_email="admin@test.com", surface=Surface.API, title="Q3")
    chat_message_repo().append_message(session_id=session.id, role="user", content="How did Q3 go?")
    chat_message_repo().append_message(session_id=session.id, role="assistant", content="Revenue grew.")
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
    document = json.loads(_run_desktop_form(monkeypatch, capsys, *argv))
    for name, path in entry.get("capture", {}).items():
        known[name] = str(_locate(document, _steps(path))[0][1])
    return document


@pytest.mark.parametrize("phase", ["empty", "seeded"])
def test_every_desktop_command_keeps_the_fields_the_app_reads(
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
        known.update(_seed(client, admin, tmp_path, monkeypatch, capsys))

    broken = {}
    for entry in [entry for entry in ENTRIES if entry["phase"] == phase]:
        document = _run_entry(monkeypatch, capsys, entry, known)
        violations = _contract_violations(document, CONTRACTS[entry["call"]], entry["min_items"])
        if violations:
            broken[entry["name"]] = violations
        if REGENERATE:
            sample = json.dumps(_normalise(document, known), indent=2, ensure_ascii=False) + "\n"
            (FIXTURES / entry["file"]).write_text(sample, encoding="utf-8")
    assert not broken, f"the macOS desktop would misread this output: {broken}"


def test_every_recorded_sample_meets_its_contract():
    names = [entry["name"] for entry in ENTRIES]
    assert len(names) == len(set(names))
    assert {entry["call"] for entry in ENTRIES} == set(CONTRACTS)
    assert {entry["file"] for entry in ENTRIES} == {path.name for path in FIXTURES.glob("*.json")} - {"manifest.json"}
    broken = {}
    for entry in ENTRIES:
        sample = json.loads((FIXTURES / entry["file"]).read_text(encoding="utf-8"))
        violations = _contract_violations(sample, CONTRACTS[entry["call"]], entry["min_items"])
        if violations:
            broken[entry["name"]] = violations
    assert not broken


def test_the_contract_check_ignores_additions_text_and_order_and_refuses_a_missing_or_retyped_field():
    contract = {
        "rows": "items",
        "fields": [
            {"path": "items", "type": "array", "required": True},
            {"path": "items[].id", "type": "string", "required": True},
            {"path": "items[].seen", "type": "boolean", "required": False},
            {"path": "next_cursor", "type": "string|null", "required": True},
        ],
    }
    kept = {"items": [{"id": "b", "title": "new text"}, {"id": "a", "seen": True, "extra": 1}], "next_cursor": None}
    assert _contract_violations(kept, contract, 2) == []
    assert _contract_violations({**kept, "items": kept["items"][::-1], "added": {}}, contract, 2) == []
    counted = {"rows": None, "fields": [{"path": "seq", "type": "integer", "required": True}]}
    assert _contract_violations({"seq": 1.0}, counted, 0) == []
    assert _contract_violations({"seq": 1.5}, counted, 0) == ["seq is float, expected integer"]
    assert _contract_violations({"seq": 2**54}, counted, 0) == ["seq is int, expected integer"]
    assert _contract_violations({"items": [{"title": "x"}], "next_cursor": 3}, contract, 2) == [
        "items[].id is missing",
        "next_cursor is int, expected string|null",
        "items has 1 rows, expected at least 2",
    ]


def test_a_change_to_any_command_group_the_desktop_runs_selects_this_test():
    repo = Path(__file__).resolve().parents[2]
    rules = json.loads((repo / "scripts" / "ci" / "selection_rules.json").read_text(encoding="utf-8"))["rules"]
    [rule] = [rule for rule in rules if "tests/db_pg/test_desktop_cli_goldens.py" in rule["tests"]]
    assert rule.get("impacted") is True
    groups = {f"cli/commands/{entry['argv'][0]}.py" for entry in ENTRIES}
    assert {group for group in groups if (repo / group).is_file()} <= set(rule["paths"])
