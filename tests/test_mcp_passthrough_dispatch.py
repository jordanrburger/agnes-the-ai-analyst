from __future__ import annotations

import asyncio
import inspect
import json
import uuid
from collections import Counter
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.shared.exceptions import MCPError
from mcp.types import CallToolResult
from mcp_types.jsonrpc import HEADER_MISMATCH
from starlette.datastructures import Headers

from app.api.mcp import tools_generator as tg
from connectors.mcp.client import ToolCallResult
from src.repositories import (
    mcp_sources_repo,
    tool_registry_repo,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.repositories.tool_registry import PASSTHROUGH

SCHEMA = {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}
HEADER_SCHEMA = {
    "type": "object",
    "properties": {"region": {"type": "string", "x-mcp-header": "Region"}, "q": {"type": "string"}},
}


def _group_for_analyst() -> str:
    group = user_groups_repo().create(name=f"dispatch-{uuid.uuid4().hex[:8]}", description=None)
    user_group_members_repo().add_member("analyst1", group["id"], source="admin")
    return group["id"]


def _source(source_id: str | None = None, *, enabled: bool = True) -> str:
    source_id = source_id or f"src_{uuid.uuid4().hex[:8]}"
    mcp_sources_repo().upsert(
        id=source_id, name=source_id, transport="stdio", command="/bin/true", args=[], enabled=enabled
    )
    return source_id


def _tool(
    source_id: str,
    exposed_name: str,
    *,
    group_id: str | None = None,
    schema=SCHEMA,
    original_name: str = "run",
    enabled: bool = True,
    tool_id: str | None = None,
    rate_limit_pm: int | None = None,
) -> str:
    tool_id = tool_id or f"{source_id}.{exposed_name}"
    tool_registry_repo().upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name=original_name,
        exposed_name=exposed_name,
        mode=PASSTHROUGH,
        description="dispatch test",
        input_schema=schema,
        enabled=enabled,
        rate_limit_pm=rate_limit_pm,
    )
    if group_id:
        tool_registry_repo().add_grant(tool_id, group_id)
    return tool_id


def _server(caller: str | None = "analyst1") -> MCPServer:
    mcp = MCPServer("dispatch")
    tg.install_passthrough(mcp, caller_id_fn=lambda: caller)
    return mcp


def _context(headers) -> SimpleNamespace:
    return SimpleNamespace(transport=SimpleNamespace(headers=headers))


def _call(mcp, name, arguments, headers=None):
    context = _context(headers) if headers is not None else None
    return asyncio.run(mcp.call_tool(name, arguments, context))


def _upstream(text: str = "hello"):
    return patch(
        "app.api.mcp.tools_generator.call_tool_async",
        new=AsyncMock(return_value=ToolCallResult(text=text, data=None, is_error=False)),
    )


def _listed(mcp) -> dict:
    return {tool.name: tool for tool in asyncio.run(mcp.list_tools())}


def test_a_call_returns_the_sdk_result_contract(seeded_app):
    _tool(_source(), "wire_tool", group_id=_group_for_analyst())
    mcp = _server()

    with _upstream("hello"):
        result = _call(mcp, "wire_tool", {"q": "x"})

    assert isinstance(result, CallToolResult)
    assert result.is_error is False
    assert [block.text for block in result.content] == ["hello"]


def test_an_embedded_file_reaches_the_caller_unless_the_tool_masks_fields(seeded_app):
    from app.api.mcp_policy import EMBEDDED_FILE_WITHHELD
    from src.mcp_tooling import passthrough_max_chars

    source_id = _source()
    group_id = _group_for_analyst()
    _tool(source_id, "plain_file", group_id=group_id)
    masked_id = _tool(source_id, "masked_file", group_id=group_id)
    row = tool_registry_repo().get(masked_id)
    tool_registry_repo().upsert(**{**_upsert_fields(row), "pii_fields": ["secret"]})
    mcp = _server()
    upstream = ToolCallResult(text="downloaded", data=None, is_error=False, resource_text='{"secret": "s3"}\x1b[2J\x07')

    cap = passthrough_max_chars()
    huge = ToolCallResult(text="downloaded", data=None, is_error=False, resource_text="x" * (cap + 10))

    with patch("app.api.mcp.tools_generator.call_tool_async", new=AsyncMock(return_value=upstream)):
        plain = _call(mcp, "plain_file", {"q": "x"})
        masked = _call(mcp, "masked_file", {"q": "x"})
    with patch("app.api.mcp.tools_generator.call_tool_async", new=AsyncMock(return_value=huge)):
        shortened = _call(mcp, "plain_file", {"q": "x"})

    assert plain.content[0].text == 'downloaded\n{"secret": "s3"}[2J'
    assert masked.content[0].text == f"downloaded\n{EMBEDDED_FILE_WITHHELD}"
    assert "s3" not in masked.content[0].text
    assert len(shortened.content[0].text) <= cap
    assert "shortened" in shortened.content[0].text


def _upsert_fields(row: dict) -> dict:
    keys = ("tool_id", "source_id", "original_name", "exposed_name", "mode", "input_schema", "description", "enabled")
    return {key: row[key] for key in keys}


def test_a_tool_registered_after_the_server_was_built_is_listed_and_callable(seeded_app):
    mcp = _server()
    assert "late_tool" not in _listed(mcp)

    _tool(_source(), "late_tool", group_id=_group_for_analyst())

    assert _listed(mcp)["late_tool"].input_schema == SCHEMA
    with _upstream("late") as upstream:
        result = _call(mcp, "late_tool", {"q": "x"})
    assert result.content[0].text == "late"
    upstream.assert_awaited_once()


def test_a_rename_is_followed_and_the_old_name_is_unknown(seeded_app):
    source_id = _source()
    group_id = _group_for_analyst()
    tool_id = _tool(source_id, "old_name", group_id=group_id)
    mcp = _server()
    assert "old_name" in _listed(mcp)

    _tool(source_id, "new_name", tool_id=tool_id)

    listed = _listed(mcp)
    assert "old_name" not in listed
    assert "new_name" in listed
    with _upstream(), pytest.raises(ToolError, match="Unknown tool"):
        _call(mcp, "old_name", {"q": "x"})
    with _upstream():
        assert _call(mcp, "new_name", {"q": "x"}).content[0].text == "hello"


def test_repointing_a_tool_forwards_the_new_upstream_name(seeded_app):
    source_id = _source()
    tool_id = _tool(source_id, "repoint", group_id=_group_for_analyst(), original_name="first_op")
    mcp = _server()
    _tool(source_id, "repoint", tool_id=tool_id, original_name="second_op")

    with _upstream() as upstream:
        _call(mcp, "repoint", {"q": "x"})

    assert upstream.await_args.args[1] == "second_op"


@pytest.mark.parametrize("change", ["input_schema", "original_name", "source_id"])
def test_a_row_edited_between_resolve_and_forward_is_refused(seeded_app, monkeypatch, change):
    source_id = _source()
    other_source = _source()
    tool_id = _tool(source_id, "racy", group_id=_group_for_analyst())
    mcp = _server()
    real_catalog = tg.passthrough_catalog

    def stale_catalog(is_taken=None):
        catalog = real_catalog(is_taken)
        _tool(
            other_source if change == "source_id" else source_id,
            "racy",
            tool_id=tool_id,
            schema={"type": "object", "properties": {"z": {"type": "string"}}} if change == "input_schema" else SCHEMA,
            original_name="changed_op" if change == "original_name" else "run",
        )
        return catalog

    monkeypatch.setattr(tg, "passthrough_catalog", stale_catalog)

    with _upstream() as upstream, pytest.raises(ToolError, match="changed while the call was starting"):
        _call(mcp, "racy", {"q": "x"})

    upstream.assert_not_awaited()


def test_arguments_are_validated_against_the_fresh_row(seeded_app):
    _tool(_source(), "needs_q", group_id=_group_for_analyst())
    mcp = _server()

    with _upstream() as upstream, pytest.raises(ToolError, match="missing required argument"):
        _call(mcp, "needs_q", {})

    upstream.assert_not_awaited()


def test_an_unadvertised_argument_is_refused_before_forwarding(seeded_app):
    _tool(_source(), "strict_tool", group_id=_group_for_analyst())
    mcp = _server()

    with _upstream() as upstream, pytest.raises(ToolError) as excinfo:
        _call(mcp, "strict_tool", {"q": "Alice", "nn": 1})

    assert str(excinfo.value) == "strict_tool does not take: nn. It takes q (required)."
    upstream.assert_not_awaited()


def test_none_arguments_are_dropped_before_forwarding(seeded_app):
    schema = {"type": "object", "properties": {"q": {"type": "string"}, "n": {"type": "integer"}}}
    _tool(_source(), "drops_none", group_id=_group_for_analyst(), schema=schema)
    mcp = _server()

    with _upstream() as upstream:
        _call(mcp, "drops_none", {"q": "x", "n": None})

    assert upstream.await_args.kwargs["arguments"] == {"q": "x"}


@pytest.mark.parametrize(
    ("arguments", "headers"),
    [
        ({"region": "eu"}, {"mcp-param-region": "eu"}),
        ({"region": "eu", "q": "x"}, {"mcp-param-region": "eu"}),
        ({}, {}),
        ({"q": "x"}, {}),
    ],
)
def test_matching_mcp_param_headers_are_forwarded(seeded_app, arguments, headers):
    _tool(_source(), "header_ok", group_id=_group_for_analyst(), schema=HEADER_SCHEMA)
    mcp = _server()

    with _upstream() as upstream:
        _call(mcp, "header_ok", arguments, Headers(headers))

    upstream.assert_awaited_once()


@pytest.mark.parametrize(
    ("label", "arguments", "raw_headers"),
    [
        ("missing", {"region": "eu"}, []),
        ("extra", {"q": "x"}, [(b"mcp-param-region", b"eu")]),
        ("unequal", {"region": "eu"}, [(b"mcp-param-region", b"us")]),
        ("duplicate", {"region": "eu"}, [(b"mcp-param-region", b"eu"), (b"mcp-param-region", b"eu")]),
        ("malformed", {"region": "eu"}, [(b"mcp-param-region", b"=?base64?%%%?=")]),
    ],
)
def test_mismatched_mcp_param_headers_are_rejected_before_dispatch(seeded_app, label, arguments, raw_headers):
    _tool(_source(), "header_bad", group_id=_group_for_analyst(), schema=HEADER_SCHEMA)
    mcp = _server()

    with _upstream() as upstream, pytest.raises(MCPError) as excinfo:
        _call(mcp, "header_bad", arguments, Headers(raw=raw_headers))

    assert excinfo.value.code == HEADER_MISMATCH, label
    upstream.assert_not_awaited()


def test_an_ungranted_caller_learns_nothing_from_header_validation(seeded_app):
    _tool(_source(), "header_private", schema=HEADER_SCHEMA)
    mcp = _server()

    with _upstream() as upstream, pytest.raises(ToolError, match="no grant"):
        _call(mcp, "header_private", {"region": "eu"}, Headers(raw=[]))

    upstream.assert_not_awaited()


def test_the_oldest_registration_wins_a_name_collision(seeded_app):
    group_id = _group_for_analyst()
    older = _tool(_source(), "shared", group_id=group_id, schema={"type": "object", "properties": {"old": {}}})
    newer = _tool(_source(), "shared", group_id=group_id, schema={"type": "object", "properties": {"new": {}}})
    mcp = _server()

    assert _listed(mcp)["shared"].input_schema == {"type": "object", "properties": {"old": {}}}
    catalog = tg.passthrough_catalog()
    assert catalog.by_tool_id.keys() >= {older}
    assert newer not in catalog.by_tool_id
    assert catalog.skipped[newer] == "name_collision"


def test_a_grant_on_the_loser_alone_shows_and_serves_nothing(seeded_app):
    group_id = _group_for_analyst()
    _tool(_source(), "contested", schema={"type": "object", "properties": {"old": {}}})
    _tool(_source(), "contested", group_id=group_id, schema={"type": "object", "properties": {"new": {}}})
    mcp = _server()

    assert "contested" not in _listed(mcp)
    with _upstream() as upstream, pytest.raises(ToolError, match="no grant"):
        _call(mcp, "contested", {})
    upstream.assert_not_awaited()


def test_a_disabled_tool_and_a_disabled_source_are_neither_listed_nor_callable(seeded_app):
    group_id = _group_for_analyst()
    _tool(_source(), "off_tool", group_id=group_id, enabled=False)
    _tool(_source(enabled=False), "off_source", group_id=group_id)
    mcp = _server()

    listed = _listed(mcp)
    assert "off_tool" not in listed
    assert "off_source" not in listed
    for name in ("off_tool", "off_source"):
        with _upstream() as upstream, pytest.raises(ToolError, match="Unknown tool"):
            _call(mcp, name, {"q": "x"})
        upstream.assert_not_awaited()


def test_a_registry_failure_lists_no_passthrough_tool_and_forwards_nothing(seeded_app, monkeypatch):
    _tool(_source(), "boom_tool", group_id=_group_for_analyst())
    mcp = _server()
    monkeypatch.setattr(tg, "passthrough_catalog", lambda is_taken=None: (_ for _ in ()).throw(RuntimeError("down")))

    assert "boom_tool" not in _listed(mcp)
    with _upstream() as upstream, pytest.raises(UnexpectedToolError) as excinfo:
        _call(mcp, "boom_tool", {"q": "x"})

    assert str(excinfo.value) == "Error executing tool boom_tool"
    upstream.assert_not_awaited()


def test_a_deactivated_caller_loses_the_tool(seeded_app):
    _tool(_source(), "alive_only", group_id=_group_for_analyst())
    mcp = _server()
    assert "alive_only" in _listed(mcp)

    users_repo().update("analyst1", active=False)

    assert "alive_only" not in _listed(mcp)
    with _upstream() as upstream, pytest.raises(ToolError, match="no grant"):
        _call(mcp, "alive_only", {"q": "x"})
    upstream.assert_not_awaited()


def test_an_upstream_failure_reaches_the_client_as_a_safe_tool_error(seeded_app):
    _tool(_source(), "flaky", group_id=_group_for_analyst())
    mcp = _server()

    with (
        patch("app.api.mcp.tools_generator.call_tool_async", new=AsyncMock(side_effect=RuntimeError("secret detail"))),
        pytest.raises(ToolError) as excinfo,
    ):
        _call(mcp, "flaky", {"q": "x"})

    assert "Connection to MCP source" in str(excinfo.value)


def _measure(action) -> Counter:
    calls: Counter = Counter()
    with pytest.MonkeyPatch.context() as spy:
        for cls in (type(tool_registry_repo()), type(mcp_sources_repo())):
            for name, fn in list(vars(cls).items()):
                if name.startswith("_") or not inspect.isfunction(fn):
                    continue

                def make(label, original):
                    def wrapper(self, *args, **kwargs):
                        calls[label] += 1
                        return original(self, *args, **kwargs)

                    return wrapper

                spy.setattr(cls, name, make(f"{cls.__name__}.{name}", fn))
        action()
    return calls


def _seed_many(count: int) -> list[str]:
    group_id = _group_for_analyst()
    sources = [_source() for _ in range(5)]
    return [
        _tool(sources[index % len(sources)], f"bulk_{uuid.uuid4().hex[:6]}_{index}", group_id=group_id)
        for index in range(count)
    ]


def _list_cost() -> Counter:
    mcp = _server()
    return _measure(lambda: asyncio.run(mcp.list_tools()))


def _call_cost(name: str) -> Counter:
    mcp = _server()
    with _upstream():
        return _measure(lambda: _call(mcp, name, {"q": "x"}))


def test_listing_reads_the_registry_a_constant_number_of_times(seeded_app):
    _seed_many(3)
    small = _list_cost()
    _seed_many(40)
    large = _list_cost()

    assert small == large
    assert not any(label.endswith(".get") for label in large)
    assert sum(large.values()) <= 6


def test_calling_reads_the_registry_a_constant_number_of_times(seeded_app):
    first = _seed_many(3)
    small = _call_cost(tool_registry_repo().get(first[0])["exposed_name"])
    many = _seed_many(40)
    large = _call_cost(tool_registry_repo().get(many[0])["exposed_name"])

    assert small == large
    assert sum(large.values()) <= 12


def test_invalid_calls_do_not_spend_the_rate_limit(seeded_app):
    _tool(_source(), "limited", group_id=_group_for_analyst(), rate_limit_pm=1)
    mcp = _server()

    with _upstream() as upstream:
        for _ in range(3):
            with pytest.raises(ToolError, match="missing required argument"):
                _call(mcp, "limited", {})
        assert _call(mcp, "limited", {"q": "x"}).content[0].text == "hello"
        with pytest.raises(ToolError, match="rate limit"):
            _call(mcp, "limited", {"q": "x"})

    upstream.assert_awaited_once()


def _pii_tool(name: str) -> None:
    source_id = _source()
    tool_id = _tool(source_id, name, group_id=_group_for_analyst())
    tool_registry_repo().upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="run",
        exposed_name=name,
        mode=PASSTHROUGH,
        input_schema=SCHEMA,
        pii_fields=["email"],
    )


def test_an_unstructured_upstream_error_on_a_pii_tool_carries_no_upstream_text(seeded_app):
    _pii_tool("pii_err")
    mcp = _server()
    failing = ToolCallResult(text="alice@example.com not found", data=None, is_error=True)

    with (
        patch("app.api.mcp.tools_generator.call_tool_async", new=AsyncMock(return_value=failing)),
        pytest.raises(ToolError) as excinfo,
    ):
        _call(mcp, "pii_err", {"q": "x"})

    assert "alice@example.com" not in str(excinfo.value)


def test_a_structured_upstream_error_on_a_pii_tool_keeps_its_reason_without_the_pii_fields(seeded_app):
    _pii_tool("pii_reason")
    mcp = _server()
    payload = {"error": "invalid date filter", "email": "alice@example.com"}
    failing = ToolCallResult(text=json.dumps(payload), data=payload, is_error=True, error_document=json.dumps(payload))

    with (
        patch("app.api.mcp.tools_generator.call_tool_async", new=AsyncMock(return_value=failing)),
        pytest.raises(ToolError) as excinfo,
    ):
        _call(mcp, "pii_reason", {"q": "x"})

    assert "invalid date filter" in str(excinfo.value)
    assert "alice@example.com" not in str(excinfo.value)


def test_a_long_structured_error_on_a_pii_tool_keeps_its_reason(seeded_app):
    _pii_tool("pii_long")
    mcp = _server()
    payload = {"reason": "x" * 400 + " bad filter", "email": "alice@example.com"}
    failing = ToolCallResult(
        text=json.dumps(payload),
        data=payload,
        is_error=True,
        error_text=json.dumps(payload)[:300],
        error_document=json.dumps(payload),
    )

    with (
        patch("app.api.mcp.tools_generator.call_tool_async", new=AsyncMock(return_value=failing)),
        pytest.raises(ToolError) as excinfo,
    ):
        _call(mcp, "pii_long", {"q": "x"})

    assert "xxxxxxxxxx" in str(excinfo.value)
    assert "alice@example.com" not in str(excinfo.value)


def test_an_unreadable_per_user_credential_is_a_retryable_refusal_not_an_upstream_error(seeded_app, monkeypatch):
    from app.api.mcp_policy import credential_read_refusal
    from src import repositories

    class _Unreachable:
        def get(self, *_args, **_kwargs):
            raise ConnectionError("state database unreachable")

    source_id = f"src_{uuid.uuid4().hex[:8]}"
    mcp_sources_repo().upsert(
        id=source_id,
        name=source_id,
        transport="stdio",
        command="/bin/true",
        args=[],
        auth_method="bearer",
        scope="per_user",
    )
    _tool(source_id, "personal", group_id=_group_for_analyst())
    mcp = _server()
    monkeypatch.setattr(repositories, "per_user_secrets_repo", lambda: _Unreachable())

    with _upstream() as upstream, pytest.raises(ToolError) as excinfo:
        _call(mcp, "personal", {"q": "x"})

    assert str(excinfo.value) == credential_read_refusal({"id": source_id, "name": source_id})
    upstream.assert_not_called()
