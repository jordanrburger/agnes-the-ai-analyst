from __future__ import annotations

import json

import pytest

from tests.remote._client import brief, error_code, json_or_none

pytestmark = pytest.mark.remote

MCP_PATH = "/api/mcp/http"
MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
ARTIFACT_TOOL_PREFIXES = ("artifact_", "design_system_", "admin_artifacts_")
ARTIFACT_PLUGIN = "artifact-publisher"
ARTIFACT_API_PATHS = ("/api/artifacts", "/api/artifacts/tags", "/api/me/artifact-watches", "/api/artifacts/people?q=ab")
ARTIFACT_MENU_MARKER = 'data-upload-action="artifact"'
REFUSED_APPROVAL_STATUSES = (400, 422)


@pytest.fixture(scope="module", autouse=True)
def artifacts_flag_is_off(admin):
    response = admin.get("/api/admin/server-config")
    if response.status_code != 200:
        pytest.skip(f"cannot read the artifacts feature flag; {brief(response)}")
    flags = (json_or_none(response) or {}).get("feature_flags") or []
    artifacts = next((f for f in flags if isinstance(f, dict) and f.get("name") == "artifacts"), None)
    if artifacts is None:
        pytest.skip("server-config lists no 'artifacts' feature flag")
    if artifacts.get("effective") is True:
        pytest.skip("artifacts feature flag is ON on this instance; the flag-off guards (R1) do not apply")


def _rpc_messages(response) -> list[dict]:
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        messages = []
        for line in response.text.splitlines():
            if line.startswith("data:"):
                try:
                    messages.append(json.loads(line[len("data:") :].strip()))
                except json.JSONDecodeError:
                    continue
        return messages
    body = json_or_none(response)
    if isinstance(body, list):
        return body
    return [body] if isinstance(body, dict) else []


def _rpc(client, headers: dict[str, str], request_id: int, method: str, params: dict) -> dict:
    payload = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
    response = client.post(MCP_PATH, json=payload, headers=headers, follow_redirects=True)
    assert response.status_code == 200, f"MCP {method} must answer 200; {brief(response)}"
    reply = next((m for m in _rpc_messages(response) if m.get("id") == request_id), None)
    assert reply is not None and "result" in reply, f"MCP {method} returned no result for id={request_id}"
    return reply["result"]


def list_mcp_tool_names(client) -> list[str]:
    headers = dict(MCP_HEADERS)
    init = client.post(
        MCP_PATH,
        json={
            "jsonrpc": "2.0",
            "id": 0,
            "method": "initialize",
            "params": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "agnes-rc-regression", "version": "1"},
            },
        },
        headers=headers,
        follow_redirects=True,
    )
    assert init.status_code == 200, f"MCP initialize must answer 200; {brief(init)}"
    session_id = init.headers.get("mcp-session-id")
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    client.post(
        MCP_PATH, json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=headers, follow_redirects=True
    )
    names: list[str] = []
    cursor = None
    request_id = 1
    while True:
        result = _rpc(client, headers, request_id, "tools/list", {"cursor": cursor} if cursor else {})
        names += [str(t.get("name")) for t in result.get("tools") or [] if isinstance(t, dict)]
        cursor = result.get("nextCursor")
        if not cursor:
            return names
        request_id += 1


def test_mcp_tools_list_hides_artifact_tools(analyst_a):
    names = list_mcp_tool_names(analyst_a)
    leaked = sorted(n for n in names if n.startswith(ARTIFACT_TOOL_PREFIXES))
    assert not leaked, (
        "C8-002: with artifacts off, tools/list must hide the artifact/design-system tool families "
        f"(like graph/data_apps); {len(leaked)} of {len(names)} advertised, e.g. {leaked[:5]}"
    )


def test_my_stack_has_no_artifact_publisher(analyst_a):
    response = analyst_a.get("/api/my-stack")
    assert response.status_code == 200, f"C8-001: /api/my-stack must answer 200; {brief(response)}"
    curated = (json_or_none(response) or {}).get("curated") or []
    hits = [
        {k: p.get(k) for k in ("plugin_name", "enabled", "is_required")}
        for p in curated
        if ARTIFACT_PLUGIN in (str(p.get("plugin_name")), str(p.get("manifest_name")))
    ]
    assert not hits, f"C8-001: with artifacts off, the {ARTIFACT_PLUGIN} plugin must not be in the stack; {hits}"


@pytest.mark.parametrize("path", ARTIFACT_API_PATHS, ids=ARTIFACT_API_PATHS)
def test_artifact_api_answers_disabled(analyst_a, path):
    response = analyst_a.get(path)
    code = error_code(response)
    assert response.status_code == 404 and code == "artifacts_disabled", (
        "C8-003: with artifacts off, every artifact route must answer 404 artifacts_disabled "
        f"(not 503 storage_unavailable); {brief(response)}"
    )


def test_artifact_watches_page_redirects(analyst_a):
    response = analyst_a.get("/me/artifact-watches")
    assert response.is_redirect, (
        "C8-004: with artifacts off, /me/artifact-watches must redirect like the other /artifacts* pages, "
        f"not render the backend error; {brief(response)}"
    )


def test_chat_menu_hides_artifact_entry(analyst_a):
    response = analyst_a.get("/chat")
    if response.is_redirect:
        pytest.skip(f"chat is not available to the persona; {brief(response)}")
    assert response.status_code == 200, f"C4-005: /chat must render; {brief(response)}"
    offers_artifact = ARTIFACT_MENU_MARKER in response.text
    assert not offers_artifact, "C4-005: with artifacts off, the composer '+' menu must not offer the Artifact entry"
