from datetime import UTC, datetime, timedelta

from connectors.claude_enterprise import extractor

OWN_ROWS_ONLY = "SELECT * FROM claude_enterprise_usage_daily WHERE email = lower($user_email)"
SETTINGS = {"api_key": "k", "base_url": "https://api.anthropic.com", "backfill_days": 5, "refresh_days": 2}


class FakeAnalytics:
    def close(self):
        pass

    def usage_rows(self, start, end):
        yesterday = datetime.now(UTC).date() - timedelta(days=1)
        seats = [("analyst@test.com", "u1", "chat", 10), ("analyst@test.com", "u1", "claude_code", 500)]
        seats.append(("other@test.com", "u2", "cowork", 7))
        actors = [({"type": "user_actor", "email_address": email, "user_id": uid}, p, t) for email, uid, p, t in seats]
        actors.append(({"type": "service_account_actor"}, "chat", 9000))
        return [
            {
                "starting_at": f"{yesterday}T00:00:00Z",
                "group": {"actor": actor, "product": product, "model": "m"},
                "usage": {"total_tokens": tokens, "requests": 1},
            }
            for actor, product, tokens in actors
        ]


def test_the_activity_section_follows_the_table_grant_and_row_policy(seeded_app, monkeypatch):
    from src.db import get_system_db
    from src.orchestrator import SyncOrchestrator
    from src.repositories.table_registry import TableRegistryRepository
    from tests.conftest import grant_table_via_package

    monkeypatch.setenv("AGNES_ACCESS_POLICIES_ENABLED", "true")
    env = seeded_app["env"]
    table = "claude_enterprise_usage_daily"
    extractor.materialize_query(
        table,
        output_dir=str(env["extracts_dir"] / "claude_enterprise"),
        source_table="usage_daily",
        settings=SETTINGS,
        client_factory=lambda settings: FakeAnalytics(),
        today=datetime.now(UTC).date(),
    )
    SyncOrchestrator(analytics_db_path=env["analytics_db"]).rebuild()
    conn = get_system_db()
    registry = TableRegistryRepository(conn)
    registry.register(
        id=table,
        name=table,
        source_type="claude_enterprise",
        source_table="usage_daily",
        query_mode="materialized",
        server_only=True,
    )
    registry.set_access_policy(table, sql=OWN_ROWS_ONLY, note="own rows", updated_by="admin")

    def read():
        response = seeded_app["client"].get(
            "/api/me/stats/claude-enterprise",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
        )
        assert response.status_code == 200, response.text
        return response.json()

    assert read()["usage"] is None

    grant_table_via_package(conn, table, "analyst1")
    own = read()["usage"]
    assert (own["people"], own["only_you"], own["tokens_outside_claude_code"]) == (1, True, 10)
    assert [(p["product"], p["tokens"], p["counted_by_otel"]) for p in own["products"]] == [
        ("claude_code", 500, True),
        ("chat", 10, False),
    ]

    registry.set_access_policy(table, sql=None, note=None, updated_by="admin")
    everyone = read()["usage"]
    assert (everyone["people"], everyone["only_you"], everyone["tokens_outside_claude_code"]) == (2, False, 17)
    assert everyone["fetched_at"] and everyone["last_day"]
    assert read()["engagement"] is None
