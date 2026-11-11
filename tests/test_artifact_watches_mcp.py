"""MCP tools for readers' artifact watches — each self-calls its REST route.

Same harness as ``tests/test_artifacts_mcp.py`` (``httpx.AsyncClient``
mocked, assert on verb/URL/body); server behaviour is covered by
``tests/db_pg/test_artifact_watches_api_pg.py``.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from tests.test_artifacts_mcp import REF, _call, _import_mod, _mock_resp, _run

_TOOLS = (
    "artifact_webhook_test_url",
    "artifact_watch_channel_add",
    "artifact_watch_channel_list",
    "artifact_watch_channel_update",
    "artifact_watch_channel_remove",
    "artifact_watch_channel_test",
    "artifact_watch_add",
    "artifact_watch_list",
    "artifact_watch_remove",
)


def test_watch_tools_registered():
    mod = _import_mod()
    listed = {tool.name for tool in _run(mod.mcp.list_tools())}

    assert sorted(set(_TOOLS) - listed) == []


@pytest.mark.parametrize(
    ("tool", "args", "kwargs", "verb", "suffix", "body"),
    [
        (
            "artifact_watch_channel_add",
            ("policy", "agent"),
            {"agent": "policy-bot", "instruction": "Assess it.", "deliver_to": "telegram"},
            "post",
            "/api/me/artifact-watch-channels",
            {
                "name": "policy",
                "target_kind": "agent",
                "deliver_to": "telegram",
                "digest_minutes": 15,
                "agent": "policy-bot",
                "instruction": "Assess it.",
            },
        ),
        ("artifact_watch_channel_list", (), {}, "get", "/api/me/artifact-watch-channels", None),
        (
            "artifact_watch_channel_update",
            ("my hook",),
            {"active": False, "url": "https://receiver.example.com/moved"},
            "patch",
            "/api/me/artifact-watch-channels/my%20hook",
            {"active": False, "url": "https://receiver.example.com/moved"},
        ),
        ("artifact_watch_channel_test", ("policy",), {}, "post", "/api/me/artifact-watch-channels/policy/test", None),
        (
            "artifact_watch_add",
            (REF, "policy"),
            {"events": ["version", "feedback"]},
            "post",
            "/api/artifacts/P1/watches",
            {"channel": "policy", "events": ["version", "feedback"]},
        ),
        ("artifact_watch_list", (), {}, "get", "/api/me/artifact-watches", None),
        ("artifact_watch_list", (REF,), {}, "get", "/api/artifacts/P1/watches", None),
        (
            "artifact_webhook_test_url",
            (REF, "https://receiver.example.com/hook"),
            {},
            "post",
            "/api/artifacts/P1/webhooks/test-url",
            {"url": "https://receiver.example.com/hook"},
        ),
    ],
)
def test_watch_tool_reaches_its_route(tool, args, kwargs, verb, suffix, body):
    _result, client = _call(tool, *args, **kwargs)
    mock = getattr(client, verb)
    assert mock.called, f"{tool} never issued {verb.upper()}"
    assert mock.call_args[0][0].endswith(suffix), mock.call_args[0][0]
    if body is not None:
        assert mock.call_args[1]["json"] == body


@pytest.mark.parametrize(
    ("tool", "args", "suffix"),
    [
        ("artifact_watch_channel_remove", ("policy",), "/api/me/artifact-watch-channels/policy"),
        ("artifact_watch_remove", (REF, "awt_1"), "/api/artifacts/P1/watches/awt_1"),
    ],
)
def test_watch_delete_tools(tool, args, suffix):
    mod = _import_mod()
    with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
        tv.get.return_value = "tok"
        client = MC.return_value.__aenter__.return_value
        client.delete = AsyncMock(return_value=_mock_resp(None, status=204))
        result = _run(getattr(mod, tool)(*args))
    assert client.delete.call_args[0][0].endswith(suffix)
    assert result["ok"] is True
