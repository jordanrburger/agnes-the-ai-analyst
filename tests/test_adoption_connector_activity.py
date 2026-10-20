import pytest

from src.connector_activity import is_connector_call
from src.repositories import audit_repo

ANALYST_ID = "analyst1"


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _call(client_ip, client=None, surface=None):
    params = {"tool": "catalog"}
    if client:
        params["client"] = client
    if surface:
        params["surface"] = surface
    audit_repo().log(
        user_id=ANALYST_ID,
        action="mcp.tool_call",
        resource="mcp_tool:catalog",
        params=params,
        result="success",
        client_ip=client_ip,
    )


@pytest.mark.parametrize(
    ("client_ip", "client", "expected"),
    [
        ("8.8.8.8", None, True),
        ("10.0.0.5", None, False),
        ("127.0.0.1", "claude_code", False),
        ("10.0.0.5", "claude_ai", True),
        ("192.168.1.9", "claude_desktop", True),
        (None, None, False),
        ("not-an-ip", None, False),
    ],
)
def test_connector_call_classification(client_ip, client, expected):
    assert is_connector_call(client_ip, client) is expected


def test_connector_only_user_appears_on_adoption(seeded_app):
    _call("8.8.8.8")
    _call("10.0.0.5", "claude_ai")
    _call("10.0.0.5", "claude_code")
    _call("8.8.4.4", surface="channel")
    headers = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]

    kpis = client.get("/api/admin/adoption/kpis?window=7d", headers=headers).json()
    assert kpis["connector_calls"] == 2
    assert kpis["connector_users"] == 1
    assert kpis["active_users"] >= 1

    rows = client.get("/api/admin/adoption/top-users?window=7d&limit=100", headers=headers).json()["rows"]
    row = next(r for r in rows if r["user_id"] == ANALYST_ID)
    assert row["connector_calls"] == 2
    assert row["sessions"] == 0

    user_kpis = client.get(f"/api/admin/adoption/users/{ANALYST_ID}/kpis?window=7d", headers=headers).json()
    assert user_kpis["connector_calls"] == 2

    series = client.get("/api/admin/adoption/series", headers=headers).json()["days"]
    assert sum(d["connector_calls"] for d in series) == 2
    user_series = client.get(f"/api/admin/adoption/users/{ANALYST_ID}/series", headers=headers).json()["days"]
    assert sum(d["connector_calls"] for d in user_series) == 2
