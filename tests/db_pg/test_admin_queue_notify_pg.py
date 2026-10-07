from __future__ import annotations

import pytest

from app.services import admin_queue_notify as aqn
from app.services.admin_dashboard import ResolvedSignal
from app.web.admin_signals import Signal


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("Admin queue notifications use the Postgres-only inbox (A3 ratchet)")
    from app.notifications import admin_recipients
    from src.repositories import notifications_inbox_repo

    queues: dict[str, ResolvedSignal] = {}
    monkeypatch.setattr(
        "app.services.admin_dashboard.resolve_waiting_decisions",
        lambda: list(queues.values()),
    )
    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: default)
    admins = [r["id"] for r in admin_recipients()]
    assert admins, "the seeded instance has a human admin"
    return {"queues": queues, "inbox": notifications_inbox_repo(), "admins": admins}


def _waiting(env, key: str, count: int, blurb: str, href: str) -> None:
    env["queues"][key] = ResolvedSignal(
        key=key,
        title=key,
        zone="needs_you",
        severity="action",
        signal=Signal(count=count, href=href, blurb=blurb),
    )


def _submissions(env, count: int) -> None:
    blurb = "submission needs review before publishing." if count == 1 else "submissions need review before publishing."
    _waiting(env, "store_submissions", count, blurb, "/admin/store/submissions?status=blocked_inline")


def _cleared(env, key: str) -> None:
    env["queues"].pop(key, None)


def _item(env, user_id: str, key: str = "store_submissions") -> dict | None:
    for row in env["inbox"].list_for_user(user_id):
        if row["kind"] == "admin_queue" and row["target_id"] == key:
            return row
    return None


def test_a_waiting_queue_gives_every_admin_one_unread_item(env):
    _submissions(env, 3)
    report = aqn.run_admin_queue_notifications()
    assert report["queues"]["store_submissions"] == 3
    for admin in env["admins"]:
        row = _item(env, admin)
        assert row["title"] == "3 submissions need review before publishing"
        assert row["url"] == "/admin/store/submissions?status=blocked_inline"
        assert row["read_at"] is None and row["resolved_at"] is None
        assert env["inbox"].unread_count(admin) == 1


def test_running_again_with_the_same_count_adds_nothing(env):
    _submissions(env, 3)
    aqn.run_admin_queue_notifications()
    aqn.run_admin_queue_notifications()
    admin = env["admins"][0]
    assert len([r for r in env["inbox"].list_for_user(admin) if r["kind"] == "admin_queue"]) == 1


def test_a_shrinking_queue_updates_the_count_quietly(env):
    _submissions(env, 3)
    aqn.run_admin_queue_notifications()
    admin = env["admins"][0]
    env["inbox"].mark_read(admin, _item(env, admin)["id"])
    _submissions(env, 1)
    aqn.run_admin_queue_notifications()
    row = _item(env, admin)
    assert row["title"] == "1 submission needs review before publishing"
    assert row["read_at"] is not None
    assert env["inbox"].unread_count(admin) == 0


def test_a_queue_that_refills_to_the_size_already_announced_stays_quiet(env):
    _submissions(env, 3)
    aqn.run_admin_queue_notifications()
    admin = env["admins"][0]
    env["inbox"].mark_read(admin, _item(env, admin)["id"])
    _submissions(env, 2)
    aqn.run_admin_queue_notifications()
    _submissions(env, 3)
    aqn.run_admin_queue_notifications()
    row = _item(env, admin)
    assert row["title"] == "3 submissions need review before publishing"
    assert row["read_at"] is not None
    _submissions(env, 4)
    aqn.run_admin_queue_notifications()
    assert _item(env, admin)["read_at"] is None


def test_a_growing_queue_comes_back_as_unread(env):
    _submissions(env, 2)
    aqn.run_admin_queue_notifications()
    admin = env["admins"][0]
    env["inbox"].mark_read(admin, _item(env, admin)["id"])
    _submissions(env, 5)
    aqn.run_admin_queue_notifications()
    row = _item(env, admin)
    assert row["title"] == "5 submissions need review before publishing"
    assert row["read_at"] is None
    assert env["inbox"].unread_count(admin) == 1


def test_an_emptied_queue_is_handled_for_every_admin(env):
    _submissions(env, 2)
    aqn.run_admin_queue_notifications()
    _cleared(env, "store_submissions")
    report = aqn.run_admin_queue_notifications()
    assert report["queues"]["store_submissions"] == 0
    for admin in env["admins"]:
        assert _item(env, admin)["resolved_at"] is not None
        assert _item(env, admin)["resolution"] == "Queue cleared"
        assert env["inbox"].unread_count(admin) == 0


def test_a_queue_that_fills_again_after_being_handled_is_unread_again(env):
    _submissions(env, 2)
    aqn.run_admin_queue_notifications()
    _cleared(env, "store_submissions")
    aqn.run_admin_queue_notifications()
    _submissions(env, 1)
    aqn.run_admin_queue_notifications()
    admin = env["admins"][0]
    row = _item(env, admin)
    assert row["resolved_at"] is None and row["read_at"] is None
    assert row["title"] == "1 submission needs review before publishing"


def test_a_queue_that_could_not_be_checked_is_left_as_it_was(env):
    _submissions(env, 2)
    aqn.run_admin_queue_notifications()
    env["queues"]["store_submissions"] = ResolvedSignal(
        key="store_submissions", title="x", zone="needs_you", severity="warn", signal=None, failed=True
    )
    report = aqn.run_admin_queue_notifications()
    assert report["queues"]["store_submissions"] == "unchecked"
    row = _item(env, env["admins"][0])
    assert row["resolved_at"] is None
    assert row["title"] == "2 submissions need review before publishing"


def test_each_queue_has_its_own_item(env):
    _submissions(env, 2)
    _waiting(env, "memory_items", 4, "Corporate Memory items are awaiting review.", "/admin/corporate-memory")
    aqn.run_admin_queue_notifications()
    admin = env["admins"][0]
    assert _item(env, admin, "memory_items")["title"] == "4 Corporate Memory items are awaiting review"
    assert env["inbox"].unread_count(admin) == 2


def test_turning_off_corporate_memory_notifications_handles_that_queue(env, monkeypatch):
    _waiting(env, "memory_items", 4, "Corporate Memory items are awaiting review.", "/admin/corporate-memory")
    aqn.run_admin_queue_notifications()
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: False if keys == ("corporate_memory", "notify_on_new_items") else default,
    )
    aqn.run_admin_queue_notifications()
    assert _item(env, env["admins"][0], "memory_items")["resolution"] == "Turned off"


def test_someone_who_is_no_longer_an_admin_sees_the_item_handled(env, monkeypatch):
    _submissions(env, 2)
    aqn.run_admin_queue_notifications()
    former = env["admins"][0]
    remaining = [{"id": a} for a in env["admins"][1:]]
    monkeypatch.setattr("app.notifications.admin_recipients", lambda: remaining)
    aqn.run_admin_queue_notifications()
    assert _item(env, former)["resolved_at"] is not None
    assert _item(env, former)["resolution"] == "You are no longer an admin"


def test_the_item_explains_why_the_admin_got_it(env):
    from app.notifications import inbox_reason

    _submissions(env, 1)
    aqn.run_admin_queue_notifications()
    assert inbox_reason(_item(env, env["admins"][0])["kind"]) == "You are an admin on this instance"


def test_an_admin_who_comes_back_sees_the_waiting_queue_again(env, monkeypatch):
    _submissions(env, 2)
    aqn.run_admin_queue_notifications()
    returning = env["admins"][0]
    monkeypatch.setattr("app.notifications.admin_recipients", lambda: [{"id": a} for a in env["admins"][1:]])
    aqn.run_admin_queue_notifications()
    assert _item(env, returning)["resolved_at"] is not None
    monkeypatch.setattr("app.notifications.admin_recipients", lambda: [{"id": a} for a in env["admins"]])
    aqn.run_admin_queue_notifications()
    row = _item(env, returning)
    assert row["resolved_at"] is None and row["read_at"] is None
    assert env["inbox"].unread_count(returning) == 1


def test_a_handled_item_comes_back_even_when_the_stored_count_is_stale(env):
    from src.repositories import admin_queue_notification_state_repo

    _submissions(env, 3)
    aqn.run_admin_queue_notifications()
    env["inbox"].resolve("admin_queue:store_submissions")
    admin_queue_notification_state_repo().set_count("store_submissions", 3)
    _submissions(env, 2)
    aqn.run_admin_queue_notifications()
    assert _item(env, env["admins"][0])["resolved_at"] is None
