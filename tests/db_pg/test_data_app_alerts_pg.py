from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifacts_pg import _upgrade


@pytest.fixture
def repos(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, name, created_at) VALUES ('u1', 'alice@example.com', 'u1', now()) "
                "ON CONFLICT DO NOTHING"
            )
        )
    from src.repositories.data_app_alerts_pg import DataAppAlertsPgRepository
    from src.repositories.data_apps_pg import DataAppsPgRepository

    return DataAppsPgRepository(pg_engine), DataAppAlertsPgRepository(pg_engine)


def test_defaults_dedupe_cooldown_and_log_pruning(repos):
    apps, alerts = repos
    app_id = apps.create(slug="planner", name="Planner", owner_user_id="u1")

    assert alerts.get_settings(app_id)["events"] == ["deploy_succeeded", "deploy_failed", "app_error"]
    assert alerts.get_settings(app_id)["bell"] is True
    assert alerts.get_settings(app_id)["telegram"] is False

    first = alerts.record_event(app_id, event="app_error", dedupe_key="k1", reason_key="boom", cooldown_minutes=60)
    assert first is not None and first["suppressed"] is False
    assert alerts.record_event(app_id, event="app_error", dedupe_key="k1", reason_key="boom") is None
    again = alerts.record_event(app_id, event="app_error", dedupe_key="k2", reason_key="boom", cooldown_minutes=60)
    assert again is not None and again["suppressed"] is True
    other = alerts.record_event(app_id, event="app_error", dedupe_key="k3", reason_key="other", cooldown_minutes=60)
    assert other is not None and other["suppressed"] is False

    for _ in range(55):
        alerts.add_delivery(event_id=first["id"], app_id=app_id, event="app_error", channel="bell", status="sent")
    assert len(alerts.list_deliveries(app_id)) == 50

    alerts.add_webhook(
        app_id,
        webhook_id="whk_1",
        url="https://example.com/h",
        signing_key_enc=b"x",
        events=["app_error"],
        user_id="u1",
    )
    assert alerts.record_webhook_failure("whk_1", max_failures=2, reason="r") is False
    assert alerts.record_webhook_failure("whk_1", max_failures=2, reason="r") is True
    assert alerts.get_webhook("whk_1")["active"] is False
    apps.delete(app_id)
    assert alerts.get_webhook("whk_1") is None


def test_partial_settings_updates_keep_what_they_omit_and_tests_are_capped(repos):
    apps, alerts = repos
    app_id = apps.create(slug="capped", name="Capped", owner_user_id="u1")

    alerts.update_settings(app_id, user_id="u1", bell=False)
    alerts.update_settings(app_id, user_id="u1", telegram=True)
    settings = alerts.get_settings(app_id)
    assert settings["bell"] is False and settings["telegram"] is True
    assert settings["events"] == ["deploy_succeeded", "deploy_failed", "app_error"]
    alerts.update_settings(app_id, user_id="u1", events=["deploy_failed"])
    assert alerts.get_settings(app_id)["events"] == ["deploy_failed"]
    assert alerts.get_settings(app_id)["bell"] is False

    first = alerts.reserve_test_event(app_id, dedupe_key="t1", limit=2)
    second = alerts.reserve_test_event(app_id, dedupe_key="t2", limit=2)
    assert first is not None and second is not None
    assert alerts.reserve_test_event(app_id, dedupe_key="t3", limit=2) is None
