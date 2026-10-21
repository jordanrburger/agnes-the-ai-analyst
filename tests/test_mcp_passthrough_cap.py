import json

import pytest

from app import instance_config, switches
from src import mcp_tooling


@pytest.fixture
def capped(monkeypatch):
    monkeypatch.setattr(mcp_tooling, "passthrough_max_chars", lambda: 2000)


def _payload():
    return {"total": 300, "items": [{"id": i, "name": 'x"' * 15} for i in range(300)]}


def test_list_result_keeps_whole_items_with_a_count(capped):
    payload = _payload()
    text, data = mcp_tooling.cap_passthrough_result(json.dumps(payload), payload, tool_name="get_issues")
    body, _, note = text.partition("\n\n[")
    kept = json.loads(body)["items"]
    assert 0 < len(kept) < 300
    assert data["items"] == kept
    assert f"showing {len(kept):,} of 300" in note


def test_text_with_nothing_list_shaped_is_cut_within_the_limit(capped):
    text, data = mcp_tooling.cap_passthrough_result("a" * 5000, None, tool_name="plain")
    assert data is None
    assert len(text) <= 2000
    assert "shortened from 5,000 to 2,000" in text


def test_a_small_result_and_a_disabled_cap_leave_the_result_untouched(monkeypatch):
    monkeypatch.setattr(mcp_tooling, "passthrough_max_chars", lambda: 2000)
    assert mcp_tooling.cap_passthrough_result("ok", {"a": 1}, tool_name="t") == ("ok", {"a": 1})
    monkeypatch.undo()
    monkeypatch.setattr(switches, "switch_value", lambda name: False)
    assert mcp_tooling.passthrough_max_chars() == 0
    huge = "z" * 500_000
    assert mcp_tooling.cap_passthrough_result(huge, None, tool_name="t") == (huge, None)


def test_a_configured_limit_below_the_minimum_is_raised(monkeypatch):
    monkeypatch.setattr(switches, "switch_value", lambda name: True)
    for configured in (1, 0, -5):
        monkeypatch.setattr(instance_config, "get_value", lambda *keys, default=None, v=configured: v)
        assert mcp_tooling.passthrough_max_chars() == mcp_tooling.MIN_PASSTHROUGH_MAX_CHARS


def test_list_returned_as_text_and_as_a_wrapping_string_stays_within_the_limit(capped):
    body = json.dumps(_payload())
    text, data = mcp_tooling.cap_passthrough_result(body, {"result": body}, tool_name="list_things")
    kept = json.loads(text.partition("\n\n[")[0])["items"]
    assert 0 < len(kept) < 300
    assert json.loads(data["result"])["items"] == kept
    assert len(text) <= 2000
    assert len(json.dumps(data)) <= 2000


def test_summary_beside_an_oversized_list_is_kept_with_its_items(capped):
    payload = _payload()
    text, data = mcp_tooling.cap_passthrough_result("Found 300 things", payload, tool_name="list_things")
    assert text.startswith("Found 300 things")
    assert len(text) <= 2000
    kept = len(data["items"])
    assert 0 < kept < 300
    assert f'"id": {kept - 1}' in text
