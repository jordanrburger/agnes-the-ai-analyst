import json

import pytest

from src import mcp_tooling


@pytest.fixture
def capped(monkeypatch):
    monkeypatch.setattr(mcp_tooling, "passthrough_max_chars", lambda: 2000)


def _payload():
    return {"total": 300, "items": [{"id": i, "name": "x" * 30} for i in range(300)]}


def test_list_result_keeps_whole_items_and_names_the_detail_tool(capped):
    payload = _payload()
    text, data = mcp_tooling.cap_passthrough_result(
        json.dumps(payload), payload, tool_name="get_issues", sibling_names=lambda: ["get_issue"]
    )
    body, _, note = text.partition("\n\n[")
    kept = json.loads(body)["items"]
    assert 0 < len(kept) < 300
    assert data["items"] == kept
    assert f"showing {len(kept):,} of 300" in note
    assert "`get_issue`" in note


def test_unstructured_oversized_text_is_cut_with_a_note(capped):
    text, data = mcp_tooling.cap_passthrough_result("a" * 5000, None, tool_name="plain")
    assert data is None
    assert len(text) <= 2000
    assert "shortened from 5,000 to 2,000" in text
    assert "List only identifiers" not in text


def test_result_within_the_cap_is_untouched(capped):
    assert mcp_tooling.cap_passthrough_result("ok", {"a": 1}, tool_name="t") == ("ok", {"a": 1})


def test_large_structured_data_with_short_text_is_still_capped(capped):
    payload = _payload()
    text, data = mcp_tooling.cap_passthrough_result("42 items", payload, tool_name="list_things")
    assert len(text) <= 2000
    assert len(json.dumps(data)) <= 2000
    assert len(data["items"]) < 300


def test_large_structured_object_without_a_list_keeps_a_prefix_of_its_content(capped):
    report = {f"field_{i}": "v" * 40 for i in range(200)}
    text, data = mcp_tooling.cap_passthrough_result("summary", report, tool_name="report")
    assert data is None
    assert len(text) <= 2000
    assert "field_0" in text


def test_compact_form_that_fits_is_returned_whole_without_a_note(capped):
    items = [{"id": i} for i in range(150)]
    indented = json.dumps(items, indent=4)
    assert len(indented) > 2000 > len(json.dumps(items))
    text, _ = mcp_tooling.cap_passthrough_result(indented, items, tool_name="list_things")
    assert json.loads(text) == items
    assert "showing" not in text


def test_summary_text_beside_an_oversized_list_is_kept(capped):
    payload = _payload()
    text, data = mcp_tooling.cap_passthrough_result("Found 300 things", payload, tool_name="list_things")
    assert text.startswith("Found 300 things")
    assert len(text) <= 2000
    kept = len(data["items"])
    assert 0 < kept < 300
    assert f'"id": {kept - 1}' in text


def test_long_summary_gives_way_to_the_list_items(capped):
    payload = _payload()
    text, data = mcp_tooling.cap_passthrough_result("s" * 5000, payload, tool_name="list_things")
    assert len(text) <= 2000
    assert data["items"]
    assert f'"id": {len(data["items"]) - 1}' in text


def test_list_returned_as_text_and_as_a_wrapping_string_is_shortened_by_items(capped):
    body = json.dumps(_payload())
    text, data = mcp_tooling.cap_passthrough_result(body, {"result": body}, tool_name="list_things")
    kept = json.loads(text.partition("\n\n[")[0])["items"]
    assert 0 < len(kept) < 300
    assert json.loads(data["result"])["items"] == kept
    assert len(json.dumps(data)) <= 2000
