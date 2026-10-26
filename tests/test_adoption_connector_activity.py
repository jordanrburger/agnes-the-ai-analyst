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
    assert row["last_active"] is not None

    user_kpis = client.get(f"/api/admin/adoption/users/{ANALYST_ID}/kpis?window=7d", headers=headers).json()
    assert user_kpis["connector_calls"] == 2

    series = client.get("/api/admin/adoption/series", headers=headers).json()["days"]
    assert sum(d["connector_calls"] for d in series) == 2
    user_series = client.get(f"/api/admin/adoption/users/{ANALYST_ID}/series", headers=headers).json()["days"]
    assert sum(d["connector_calls"] for d in user_series) == 2


def test_legacy_session_row_keeps_connector_calls_and_shared_names_stay_apart(seeded_app):
    from src.db import get_system_db
    from src.repositories import users_repo

    users_repo().create(id="twin-a", email="alex@a.example", name="Alex A")
    users_repo().create(id="twin-b", email="alex@b.example", name="Alex B")
    users_repo().create(id="solo", email="sam@example.com", name="Sam")
    conn = get_system_db()
    try:
        conn.execute(
            """INSERT INTO usage_session_summary (session_file, session_id, user_messages, assistant_messages,
               tool_calls, tool_errors, skill_invocations, subagent_dispatches, mcp_calls, slash_commands,
               distinct_tools, distinct_skills, processor_version, extracted_at, input_tokens, output_tokens,
               cache_read_tokens, cache_creation_tokens, username, user_id, started_at, ended_at,
               active_seconds, wall_seconds)
               VALUES ('f-legacy', 'legacy', 1, 1, 1, 0, 0, 0, 0, 0, 1, 0, 1, current_timestamp, 1, 1, 0, 0,
                       'sam', NULL, current_timestamp, current_timestamp, 60, 60),
                      ('f-twin', 'twin', 1, 1, 1, 0, 0, 0, 0, 0, 1, 0, 1, current_timestamp, 1, 1, 0, 0,
                       'alex', NULL, current_timestamp, current_timestamp, 60, 60)"""
        )
    finally:
        conn.close()
    for user_id in ("solo", "twin-b"):
        audit_repo().log(
            user_id=user_id,
            action="mcp.tool_call",
            params={"tool": "catalog"},
            result="success",
            client_ip="8.8.8.8",
        )
    headers = _auth(seeded_app["admin_token"])
    rows = seeded_app["client"].get("/api/admin/adoption/top-users?window=7d&limit=100", headers=headers).json()["rows"]
    solo = [r for r in rows if r["email"] == "sam@example.com"]
    assert len(solo) == 1
    assert solo[0]["connector_calls"] == 1
    assert solo[0]["sessions"] == 1
    twin_b = [r for r in rows if r["user_id"] == "twin-b"]
    assert len(twin_b) == 1
    assert twin_b[0]["connector_calls"] == 1
