import json
import re
from pathlib import Path

import pytest
from opentelemetry.proto.collector.logs.v1 import logs_service_pb2

FIXTURES = Path(__file__).parent / "fixtures" / "session_telemetry"
FORBIDDEN = (
    b"/Users/",
    b"-Users-",
    b"/private/tmp",
    b"-private-tmp",
    b"/var/folders",
    b"claude-worktrees",
    b"sk-ant-",
    b"Bearer ey",
)
EMAIL = re.compile(rb"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
INVENTORY_EVENTS = {
    "plugin_loaded",
    "mcp_server_connection",
    "hook_registered",
    "hook_execution_start",
    "hook_execution_complete",
    "managed_settings_resolved",
}
ALL_FILES = sorted(p for p in FIXTURES.rglob("*") if p.is_file())


@pytest.mark.parametrize("path", ALL_FILES, ids=lambda p: str(p.relative_to(FIXTURES)))
def test_fixture_holds_no_personal_data(path):
    data = path.read_bytes()
    found = [token.decode() for token in FORBIDDEN if token in data]
    domains = {m.group(1) for m in EMAIL.finditer(data)} - {b"example.com"}
    assert found == [] and domains == set()


def test_every_fixture_set_is_present():
    assert {p.name for p in FIXTURES.iterdir() if p.is_dir()} == {
        "claude_rich",
        "claude_slash",
        "claude_subagent_tool",
        "codex_basic",
        "codex_multi",
    }


@pytest.mark.parametrize("path", [p for p in ALL_FILES if p.name.endswith(".logs.bin")], ids=lambda p: str(p.relative_to(FIXTURES)))
def test_logs_carry_no_inventory_events(path):
    message = logs_service_pb2.ExportLogsServiceRequest()
    message.ParseFromString(path.read_bytes())
    names = {
        kv.value.string_value
        for rl in message.resource_logs
        for sl in rl.scope_logs
        for record in sl.log_records
        for kv in record.attributes
        if kv.key == "event.name"
    }
    attribute_keys = {kv.key for rl in message.resource_logs for sl in rl.scope_logs for record in sl.log_records for kv in record.attributes}
    assert names.isdisjoint(INVENTORY_EVENTS) and "mcp_servers" not in {
        kv.key
        for rl in message.resource_logs
        for sl in rl.scope_logs
        for record in sl.log_records
        for kv in record.attributes
        if kv.value.string_value
    }
    assert attribute_keys


@pytest.mark.parametrize("path", [p for p in ALL_FILES if p.name == "transcript.jsonl"], ids=lambda p: str(p.relative_to(FIXTURES)))
def test_transcripts_carry_no_attachment_lines(path):
    types = {json.loads(line).get("type") for line in path.read_text().splitlines() if line.strip()}
    assert "attachment" not in types
