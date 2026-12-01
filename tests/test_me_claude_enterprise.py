from datetime import UTC, datetime, timedelta

from app.services.claude_enterprise_activity import ENGAGEMENT_METRICS, NO_AGNES_ACCOUNT
from connectors.claude_enterprise import extractor

USAGE = "claude_enterprise_usage_daily"
ENGAGEMENT = "claude_enterprise_engagement_daily"
SETTINGS = {"api_key": "k", "base_url": "https://api.anthropic.com", "backfill_days": 90, "refresh_days": 2}


class FakeAnalytics:
    def close(self):
        pass

    def usage_rows(self, start, end):
        yesterday = datetime.now(UTC).date() - timedelta(days=1)
        person = {
            "analyst": ("analyst@test.com", "u1"),
            "other": ("other@test.com", "u2"),
            "coder": ("coder@test.com", "u3"),
        }
        actors = {
            name: {"type": "user_actor", "email_address": email, "user_id": uid}
            for name, (email, uid) in person.items()
        }
        rows = [
            (yesterday, actors["analyst"], "chat", 10),
            (yesterday, actors["analyst"], "claude_code", 500),
            (yesterday, actors["other"], "cowork", 7),
            (yesterday, actors["coder"], "claude_code", 40),
            (yesterday, {"type": "service_account_actor"}, "chat", 9000),
            (yesterday - timedelta(days=60), actors["analyst"], "chat", 4000),
        ]
        return [
            {
                "starting_at": f"{day}T00:00:00Z",
                "group": {"actor": actor, "product": product, "model": "m"},
                "usage": {"total_tokens": tokens, "requests": 1},
            }
            for day, actor, product, tokens in rows
        ]

    def user_activity_for_day(self, day):
        if day != datetime.now(UTC).date() - timedelta(days=2):
            return []
        return [
            {
                "user": {"id": uid, "email_address": email},
                "chat_metrics": {"message_count": messages},
                "claude_code_metrics": {"core_metrics": {"lines_of_code": {"added_count": added}}},
            }
            for uid, email, messages, added in (
                ("u1", "analyst@test.com", 3, 120),
                ("u2", "other@test.com", 40, 0),
            )
        ]


def test_the_activity_sections_follow_the_table_grants_and_row_policies(seeded_app, monkeypatch):
    from app.services.claude_enterprise_activity import read_seat_tokens_by_email
    from src.db import get_system_db
    from src.orchestrator import SyncOrchestrator
    from src.repositories import audit_repo, sync_state_repo, table_registry_repo, users_repo
    from src.session_telemetry import cowork
    from tests.conftest import grant_table_via_package

    monkeypatch.setenv("AGNES_ACCESS_POLICIES_ENABLED", "true")
    monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
    env = seeded_app["env"]
    for source_table, table in (("usage_daily", USAGE), ("engagement_daily", ENGAGEMENT)):
        extractor.materialize_query(
            table,
            output_dir=str(env["extracts_dir"] / "claude_enterprise"),
            source_table=source_table,
            settings=SETTINGS,
            client_factory=lambda settings: FakeAnalytics(),
            today=datetime.now(UTC).date(),
        )
    SyncOrchestrator(analytics_db_path=env["analytics_db"]).rebuild()
    conn = get_system_db()
    registry = table_registry_repo()

    def policy(table, sql):
        registry.set_access_policy(table, sql=sql, note="test", updated_by="admin")

    for source_table, table in (("usage_daily", USAGE), ("engagement_daily", ENGAGEMENT)):
        registry.register(
            id=table,
            name=table,
            source_type="claude_enterprise",
            source_table=source_table,
            query_mode="materialized",
            server_only=True,
        )
        policy(table, f"SELECT * FROM {table} WHERE email = lower($user_email)")

    def read():
        response = seeded_app["client"].get(
            "/api/me/stats/claude-enterprise",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
        )
        assert response.status_code == 200, response.text
        return response.json()

    def summary_board():
        response = seeded_app["client"].get(
            "/api/me/stats/summary",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
        )
        assert response.status_code == 200, response.text
        return response.json()["leaderboard"]

    def audited():
        return len(audit_repo().query(action="usage.claude_enterprise_view", user_id="analyst1")[0])

    nothing = read()
    assert (nothing["usage"], nothing["engagement"], audited()) == (None, None, 0)

    grant_table_via_package(conn, USAGE, "analyst1")
    first = read()
    own = first["usage"]
    assert audited() == 1
    assert first["engagement"] is None
    assert (own["people"], own["only_you"], own["tokens_outside_claude_code"]) == (1, True, 10)
    assert own["leaderboard"] is None
    assert summary_board()["rows"] == []
    assert own["synced_at"] is None
    sync_state_repo().update_sync(table_id=USAGE, rows=5, file_size_bytes=1, hash="h")
    assert read()["usage"]["synced_at"] is not None
    assert [(p["product"], p["tokens"], p["counted_by_otel"]) for p in own["products"]] == [
        ("claude_code", 500, True),
        ("chat", 10, False),
    ]

    grant_table_via_package(conn, ENGAGEMENT, "analyst1", group_name="engagement-readers")
    engagement = read()["engagement"]
    assert engagement["people"] == 1
    assert [(c["metric"], c["value"]) for c in engagement["counts"]] == [
        ("chat_messages", 3),
        ("claude_code_lines_added", 120),
    ]

    policy(USAGE, None)
    policy(ENGAGEMENT, f"SELECT * EXCLUDE (email) FROM {ENGAGEMENT}")
    open_usage = read()
    everyone = open_usage["usage"]
    assert open_usage["engagement"] is None
    assert (everyone["people"], everyone["only_you"], everyone["tokens_outside_claude_code"]) == (3, False, 17)
    assert everyone["last_day"] == (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
    board = everyone["leaderboard"]
    assert [
        (r["rank"], r["display_name"], r["tokens"], r["claude_code_tokens"], r["is_me"]) for r in board["rows"]
    ] == [(1, "Analyst", 10, 500, True), (2, NO_AGNES_ACCOUNT, 7, 0, False)]
    assert board["top_count"] == 2
    merged = summary_board()
    assert [(r["display_name"], r["tokens"], r["seat_tokens"], r["enterprise"]) for r in merged["rows"]] == [
        ("Analyst", 10, 10, True)
    ]
    analyst = users_repo().get_by_id("analyst1")
    assert read_seat_tokens_by_email(analyst, 30, conn)["other@test.com"]["tokens"] == 7
    with monkeypatch.context() as scope:
        scope.setattr(cowork, "enabled", lambda: True)
        assert read_seat_tokens_by_email(analyst, 30, conn)["other@test.com"] == {"tokens": 0, "days": 0}
    policy(USAGE, f"SELECT * REPLACE ('redacted' AS user_id) FROM {USAGE}")
    redacted = read()["usage"]
    assert [r["tokens"] for r in redacted["leaderboard"]["rows"]] == [10, 7]
    policy(USAGE, f"SELECT * REPLACE (CAST(NULL AS VARCHAR) AS user_id) FROM {USAGE}")
    assert [r["tokens"] for r in read()["usage"]["leaderboard"]["rows"]] == [10, 7]
    policy(USAGE, f'SELECT "date", email, actor_type, product, total_tokens FROM {USAGE}')
    assert summary_board()["rows"] == merged["rows"]
    policy(USAGE, f"SELECT * FROM {USAGE} WHERE product = 'claude_code'")
    assert read()["usage"]["leaderboard"] is None
    policy(USAGE, None)

    listed = ", ".join(
        f"CAST(NULL AS BIGINT) AS {metric}" if metric == "cowork_sessions" else metric for metric in ENGAGEMENT_METRICS
    )
    policy(ENGAGEMENT, f'SELECT "date", user_id, email, {listed} FROM {ENGAGEMENT}')
    partly = {count["metric"]: count["value"] for count in read()["engagement"]["counts"]}
    assert partly == {"chat_messages": 43, "cowork_sessions": None, "claude_code_lines_added": 120}

    redacted = ", ".join(
        "'Redacted' AS claude_code_lines_added" if metric == "claude_code_lines_added" else metric
        for metric in ENGAGEMENT_METRICS
        if metric != "claude_code_lines_removed"
    )
    policy(ENGAGEMENT, f'SELECT "date", user_id, email, {redacted} FROM {ENGAGEMENT}')
    policy(
        USAGE,
        f"SELECT \"date\", user_id, email, actor_type, product, 'Redacted' AS total_tokens, requests FROM {USAGE}",
    )
    text = read()
    assert {count["metric"]: count["value"] for count in text["engagement"]["counts"]} == {
        "chat_messages": 43,
        "claude_code_lines_added": None,
        "claude_code_lines_removed": None,
    }
    assert {(p["tokens"], p["requests"]) for p in text["usage"]["products"]} == {(None, 1), (None, 2)}
    assert text["usage"]["leaderboard"] is None
    assert summary_board()["rows"] == []

    policy(USAGE, f"SELECT * REPLACE (CAST(NULL AS BIGINT) AS total_tokens) FROM {USAGE}")
    masks = ", ".join(f"CAST(NULL AS BIGINT) AS {metric}" for metric in ENGAGEMENT_METRICS)
    policy(ENGAGEMENT, f"SELECT * REPLACE ({masks}) FROM {ENGAGEMENT}")
    masked = read()
    assert masked["usage"]["tokens_outside_claude_code"] is None
    assert masked["usage"]["leaderboard"] is None
    assert summary_board()["rows"] == []
    assert {(p["tokens"], p["requests"]) for p in masked["usage"]["products"]} == {(None, 1), (None, 2)}
    assert {count["value"] for count in masked["engagement"]["counts"]} == {None}
