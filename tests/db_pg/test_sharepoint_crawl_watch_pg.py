from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import sqlalchemy as sa

from app.services import sharepoint_crawl_watch as watch

pytestmark = pytest.mark.pg_only


class Env:
    def __init__(self, monkeypatch, admins, inbox):
        self.admins = admins
        self.inbox = inbox
        self.engine = inbox.engine
        self.config: dict[tuple[str, str], object] = {
            ("extraction", "schedule"): "every 1h",
            ("notifications", "alert_webhook_url"): "https://hooks.example.com/x",
        }
        self.toasts: list[tuple[str, str]] = []
        self.webhooks: list[str] = []
        monkeypatch.setattr(
            "app.instance_config.get_value",
            lambda *keys, default=None: self.config.get(tuple(keys), default),
        )
        monkeypatch.setattr("app.instance_config.feature_enabled", lambda *a, **kw: True)
        monkeypatch.delenv("AGNES_ALERT_WEBHOOK_URL", raising=False)
        monkeypatch.setattr("services.telegram_bot.sender.httpx.post", self._post)
        monkeypatch.setattr(
            "app.notifications.publish_notification",
            lambda user, payload, **kw: self.toasts.append((user, payload["event_key"])),
        )

    def _post(self, url, json, **kwargs):
        self.webhooks.append(json["text"])
        return httpx.Response(200)

    def connection(self, cid, *, age_hours=24 * 30, crawl=None):
        from src.repositories import source_connections_repo

        source_connections_repo().create(id=cid, name=f"Site {cid}", source_type="sharepoint", config={})
        with self.engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE source_connections SET created_at = :at WHERE id = :id"),
                {"at": datetime.now(UTC) - timedelta(hours=age_hours), "id": cid},
            )
        if crawl:
            self.crawl(cid, hours_ago=crawl)

    def crawl(self, cid, *, hours_ago, status="done"):
        from src.repositories import extraction_runs_repo

        run_id = extraction_runs_repo().start(connection_id=cid)
        finished = datetime.now(UTC) - timedelta(hours=hours_ago)
        with self.engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE extraction_runs SET status = :status, started_at = :started, finished_at = :finished "
                    "WHERE id = :id"
                ),
                {"status": status, "started": finished - timedelta(minutes=5), "finished": finished, "id": run_id},
            )

    def add_admin(self, user_id):
        from src.db import SYSTEM_ADMIN_GROUP
        from src.repositories import user_group_members_repo, user_groups_repo, users_repo

        users_repo().create(id=user_id, email=f"{user_id}@test.com", name=user_id)
        group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
        user_group_members_repo().add_member(user_id, group["id"], source="system_seed")
        return user_id

    def row(self, event_key, user_id=None):
        for row in self.inbox.list_for_user(user_id or self.admins[0], limit=500):
            if row["event_key"] == event_key:
                return row
        return None


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("The crawl watch writes the Postgres-only inbox (A3 ratchet)")
    from app.notifications import admin_recipients
    from src.repositories import notifications_inbox_repo

    admins = [r["id"] for r in admin_recipients()]
    assert admins, "the seeded instance has a human admin"
    return Env(monkeypatch, admins, notifications_inbox_repo())


def test_an_overdue_connection_alerts_every_admin_once_and_a_crawl_resolves_it(env):
    env.connection("late", crawl=30)
    env.connection("fresh", crawl=2)
    env.connection("failing", crawl=30)
    env.crawl("failing", hours_ago=1, status="failed")

    report = watch.run_sharepoint_crawl_watch()

    assert sorted(report["overdue"]) == ["failing", "late"]
    late = env.row(watch.connection_event_key("late"))
    assert late["kind"] == watch.OVERDUE_KIND
    assert late["target_id"] == "late"
    assert late["resolved_at"] is None
    assert late["url"] == watch.FLEET_URL
    assert env.row(watch.connection_event_key("fresh")) is None
    assert sorted(env.toasts) == sorted(
        (admin, watch.connection_event_key(cid)) for admin in env.admins for cid in ("late", "failing")
    )
    assert len(env.webhooks) == 2 and any("Site late" in text for text in env.webhooks)

    watch.run_sharepoint_crawl_watch()
    assert len(env.webhooks) == 2
    assert len(env.toasts) == 2 * len(env.admins)

    newcomer = env.add_admin("admin-new")
    watch.run_sharepoint_crawl_watch()
    assert env.row(watch.connection_event_key("late"), newcomer)["resolved_at"] is None
    assert (newcomer, watch.connection_event_key("late")) in env.toasts
    assert len(env.webhooks) == 2

    env.crawl("late", hours_ago=0)
    watch.run_sharepoint_crawl_watch()
    resolved = env.row(watch.connection_event_key("late"))
    assert resolved["resolved_at"] is not None
    assert resolved["resolution"] == "Crawled"
    assert env.row(watch.connection_event_key("failing"))["resolved_at"] is None


def test_overdue_counts_from_when_the_crawl_was_due_not_when_it_last_ran(env):
    env.config[("extraction", "crawl_overdue_alert_hours")] = 24
    env.connection("inside", crawl=24.5)
    env.connection("past", crawl=25.5)
    env.connection("never", age_hours=25)
    env.connection("new", age_hours=23)

    report = watch.run_sharepoint_crawl_watch()

    assert sorted(report["overdue"]) == ["never", "past"]
    assert env.row(watch.connection_event_key("never"))["resolved_at"] is None


def test_a_missing_schedule_is_one_alert_and_a_connection_crawled_by_hand_is_never_overdue(env):
    from src.repositories import source_connections_repo

    env.config[("extraction", "schedule")] = ""
    source_connections_repo().create(
        id="manual",
        name="Manual",
        source_type="sharepoint",
        config={"extraction": {"crawl": {"schedule": "off"}}},
    )
    watch.run_sharepoint_crawl_watch()
    assert env.row(watch.SCHEDULE_EVENT_KEY) is None

    env.connection("site", crawl=24 * 20)
    report = watch.run_sharepoint_crawl_watch()

    assert report["overdue"] == []
    schedule_row = env.row(watch.SCHEDULE_EVENT_KEY)
    assert schedule_row["target_type"] == watch.SCHEDULE_TARGET
    assert schedule_row["resolved_at"] is None
    assert env.row(watch.connection_event_key("site")) is None

    env.config[("extraction", "schedule")] = "every 1h"
    report = watch.run_sharepoint_crawl_watch()

    assert report["overdue"] == ["site"]
    assert env.row(watch.SCHEDULE_EVENT_KEY)["resolved_at"] is not None
    assert env.row(watch.connection_event_key("manual")) is None


def test_a_connection_the_content_sync_keeps_current_is_never_overdue(env, monkeypatch):
    managed: set[str] = set()
    monkeypatch.setattr(
        "connectors.sharepoint.access.gates.all_drives_content_managed", lambda row: row["id"] in managed
    )
    env.connection("document", crawl=24 * 20)
    env.connection("late", crawl=30)
    assert sorted(watch.run_sharepoint_crawl_watch()["overdue"]) == ["document", "late"]

    managed.add("document")
    report = watch.run_sharepoint_crawl_watch()

    assert report["overdue"] == ["late"]
    resolved = env.row(watch.connection_event_key("document"))
    assert resolved["resolved_at"] is not None
    assert resolved["resolution"] == "No longer crawled on a schedule"


def _schedule_row_after_a_run(env):
    from src.repositories import source_connections_repo

    source_connections_repo().create(id="site", name="Site", source_type="sharepoint", config={})
    watch.run_sharepoint_crawl_watch()
    return env.row(watch.SCHEDULE_EVENT_KEY)


def test_an_empty_schedule_names_the_setting_in_plain_words_and_links_to_it(env):
    env.config[("extraction", "schedule")] = ""

    row = _schedule_row_after_a_run(env)

    assert row["title"] == "SharePoint crawls are not scheduled"
    assert "document crawl schedule" in row["body"]
    assert row["url"] == "/admin/server-config/knowledge#setting-extraction-schedule"
    assert row["target_id"] == "extraction.schedule"
    assert "extraction.schedule" not in row["body"]


def test_an_invalid_schedule_quotes_the_value_without_the_config_key(env):
    env.config[("extraction", "schedule")] = "whenever"

    row = _schedule_row_after_a_run(env)

    assert "document crawl schedule" in row["body"] and "'whenever'" in row["body"]
    assert "extraction.schedule" not in row["body"]


def test_an_invalid_environment_override_does_not_name_the_variable(env, monkeypatch):
    monkeypatch.setenv("SCHEDULER_EXTRACTION_SCHEDULE", "nonsense")

    row = _schedule_row_after_a_run(env)

    assert "SCHEDULER_EXTRACTION_SCHEDULE" not in row["body"]
