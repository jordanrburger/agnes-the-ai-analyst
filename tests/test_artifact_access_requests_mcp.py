from __future__ import annotations

from tests.test_artifacts_mcp import REF, _call


def test_tools_registered_and_have_posture():
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES
    from src.audit_posture import MCP_TOOL_POSTURE

    for name in ("artifact_access_requests", "artifact_access_request_decide"):
        assert name in FOUNDATION_TOOL_NAMES
        assert name in MCP_TOOL_POSTURE


def test_list_tool_defaults_to_pending_for_all_artifacts():
    _result, client = _call("artifact_access_requests")
    assert client.get.call_args[0][0].endswith("/api/artifacts/access-requests?status=pending")


def test_list_tool_scopes_to_one_artifact_resolved_from_a_link():
    _result, client = _call("artifact_access_requests", REF, status="declined")
    url = client.get.call_args[0][0]
    assert url.endswith("/api/artifacts/access-requests?status=declined&artifact_id=P1"), url


def test_decide_tool_reaches_each_route():
    for decision in ("approve", "decline"):
        result, client = _call("artifact_access_request_decide", "rq1", decision)
        assert client.post.call_args[0][0].endswith("/api/artifacts/access-requests/rq1/decision")
        assert client.post.call_args.kwargs["json"] == {"decision": decision}
        assert result == {"ok": True}
