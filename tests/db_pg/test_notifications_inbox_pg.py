from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(pg_engine_at_head):
    with pg_engine_at_head.begin() as conn:
        for uid in ("u1", "u2"):
            conn.execute(
                sa.text("INSERT INTO users (id, email, name) VALUES (:id, :email, :name)"),
                {"id": uid, "email": f"{uid}@test.com", "name": uid.upper()},
            )

    from src.repositories.notifications_inbox_pg import NotificationsInboxPgRepository

    return NotificationsInboxPgRepository(pg_engine_at_head)


def _add(repo, user_id="u1", key="k1", **kw):
    return repo.add(
        user_id=user_id, kind=kw.pop("kind", "artifact_mention"), title=kw.pop("title", "T"), event_key=key, **kw
    )


def _set_created(pg_engine_at_head, notification_id, when):
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text("UPDATE notifications SET created_at = :t WHERE id = :id"), {"t": when, "id": notification_id}
        )


def test_add_stores_the_envelope_and_lists_it(repo):
    assert _add(repo, body="B", url="/artifacts/a1", target_type="artifact", target_id="a1") is True
    [row] = repo.list_for_user("u1")
    assert row["kind"] == "artifact_mention"
    assert row["title"] == "T" and row["body"] == "B" and row["url"] == "/artifacts/a1"
    assert row["target_type"] == "artifact" and row["target_id"] == "a1"
    assert row["read_at"] is None and row["created_at"] is not None


def test_add_for_an_unknown_user_stores_nothing(repo):
    assert _add(repo, user_id="telegram_username") is False
    assert repo.list_for_user("telegram_username") == []


def test_a_duplicate_event_key_keeps_the_first_row_and_its_read_state(repo):
    _add(repo, title="first")
    [row] = repo.list_for_user("u1")
    assert repo.mark_read("u1", row["id"]) is True
    assert _add(repo, title="second") is False
    [again] = repo.list_for_user("u1")
    assert again["id"] == row["id"] and again["title"] == "first"
    assert again["read_at"] is not None


def test_the_same_event_key_for_two_users_is_two_rows(repo):
    _add(repo, user_id="u1")
    _add(repo, user_id="u2")
    assert len(repo.list_for_user("u1")) == 1
    assert len(repo.list_for_user("u2")) == 1


def test_list_is_newest_first_and_paginates_by_cursor(repo, pg_engine_at_head):
    base = datetime(2026, 10, 1, tzinfo=UTC)
    for i in range(5):
        _add(repo, key=f"k{i}")
    ids = [r["id"] for r in repo.list_for_user("u1", limit=10)]
    for offset, nid in enumerate(sorted(ids)):
        _set_created(pg_engine_at_head, nid, base + timedelta(minutes=offset // 2))
    full = repo.list_for_user("u1", limit=10)
    assert [(r["created_at"], r["id"]) for r in full] == sorted(
        [(r["created_at"], r["id"]) for r in full], reverse=True
    )
    first = repo.list_for_user("u1", limit=2)
    last = first[-1]
    second = repo.list_for_user("u1", limit=2, before=(last["created_at"], last["id"]))
    third_last = second[-1]
    third = repo.list_for_user("u1", limit=2, before=(third_last["created_at"], third_last["id"]))
    assert [r["id"] for r in first + second + third] == [r["id"] for r in full]


def test_unread_only_and_count(repo):
    _add(repo, key="a")
    _add(repo, key="b")
    _add(repo, user_id="u2", key="c")
    rows = repo.list_for_user("u1")
    repo.mark_read("u1", rows[0]["id"])
    assert repo.unread_count("u1") == 1
    assert [r["id"] for r in repo.list_for_user("u1", unread_only=True)] == [rows[1]["id"]]
    assert repo.unread_count("u2") == 1


def test_mark_read_is_idempotent_and_keeps_the_first_read_time(repo):
    _add(repo)
    [row] = repo.list_for_user("u1")
    assert repo.mark_read("u1", row["id"]) is True
    first = repo.list_for_user("u1")[0]["read_at"]
    assert repo.mark_read("u1", row["id"]) is True
    assert repo.list_for_user("u1")[0]["read_at"] == first


def test_mark_read_never_touches_another_users_row(repo):
    _add(repo, user_id="u2")
    [row] = repo.list_for_user("u2")
    assert repo.mark_read("u1", row["id"]) is False
    assert repo.list_for_user("u2")[0]["read_at"] is None
    assert repo.mark_read("u1", "missing") is False


def test_mark_all_read_uses_the_database_clock(repo, pg_engine_at_head):
    _add(repo, key="now")
    _add(repo, key="later")
    _add(repo, user_id="u2", key="other")
    rows = {r["event_key"]: r["id"] for r in repo.list_for_user("u1")}
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text("UPDATE notifications SET created_at = now() + interval '5 seconds' WHERE id = :id"),
            {"id": rows["later"]},
        )
    assert repo.mark_all_read("u1") == 1
    state = {r["event_key"]: r["read_at"] for r in repo.list_for_user("u1")}
    assert state["now"] is not None and state["later"] is None
    assert repo.unread_count("u2") == 1


def test_mark_all_read_leaves_a_row_inserted_afterwards_unread(repo):
    _add(repo, key="before")
    assert repo.mark_all_read("u1") == 1
    _add(repo, key="after")
    state = {r["event_key"]: r["read_at"] for r in repo.list_for_user("u1")}
    assert state["before"] is not None and state["after"] is None


def test_concurrent_duplicate_adds_store_exactly_one_row(repo, pg_engine_at_head):
    from concurrent.futures import ThreadPoolExecutor

    barrier = threading.Barrier(8)

    def add_once(_):
        barrier.wait()
        return _add(repo, key="race")

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(add_once, range(8)))
    assert results.count(True) == 1
    with pg_engine_at_head.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM notifications")).scalar() == 1


def test_a_deactivated_user_can_still_receive_an_item_harmlessly(repo, pg_engine_at_head):
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = FALSE WHERE id = 'u1'"))
    assert _add(repo) is True
    assert repo.unread_count("u1") == 1


def test_prune_deletes_rows_older_than_the_window(repo, pg_engine_at_head):
    _add(repo, key="old")
    _add(repo, key="fresh")
    old_id = next(r["id"] for r in repo.list_for_user("u1"))
    _set_created(pg_engine_at_head, old_id, datetime.now(UTC) - timedelta(days=91))
    assert repo.prune_older_than(90) == 1
    assert old_id not in [r["id"] for r in repo.list_for_user("u1")]
    assert len(repo.list_for_user("u1")) == 1


def test_deleting_the_user_removes_their_notifications(repo, pg_engine_at_head):
    _add(repo)
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("DELETE FROM users WHERE id = 'u1'"))
        assert conn.execute(sa.text("SELECT count(*) FROM notifications")).scalar() == 0


def test_resolve_marks_the_event_handled_for_every_recipient(repo):
    _add(repo, user_id="u1", key="access_request:r1:created")
    _add(repo, user_id="u2", key="access_request:r1:created")
    _add(repo, user_id="u1", key="other")
    assert repo.resolve("access_request:r1:created") == 2
    for uid in ("u1", "u2"):
        handled = [r for r in repo.list_for_user(uid) if r["resolved_at"] is not None]
        assert [r["title"] for r in handled] == ["T"]
    assert repo.unread_count("u1") == 1
    assert repo.unread_count("u2") == 0


def test_a_handled_item_is_left_out_of_the_unread_list_but_kept_in_the_full_list(repo):
    _add(repo, key="handled")
    _add(repo, key="open")
    repo.resolve("handled")
    assert [r["read_at"] for r in repo.list_for_user("u1", unread_only=True)] == [None]
    assert len(repo.list_for_user("u1", unread_only=True)) == 1
    assert len(repo.list_for_user("u1")) == 2


def test_resolve_twice_keeps_the_first_time_and_reports_nothing_new(repo):
    _add(repo, key="k")
    assert repo.resolve("k") == 1
    [first] = repo.list_for_user("u1")
    assert repo.resolve("k") == 0
    [again] = repo.list_for_user("u1")
    assert again["resolved_at"] == first["resolved_at"]


def test_resolve_does_not_mark_the_item_read(repo):
    _add(repo, key="k")
    repo.resolve("k")
    [row] = repo.list_for_user("u1")
    assert row["read_at"] is None and row["resolved_at"] is not None


def test_resolving_an_unknown_event_changes_nothing(repo):
    _add(repo, key="k")
    assert repo.resolve("missing") == 0
    assert repo.unread_count("u1") == 1


def test_mark_all_read_counts_only_items_that_were_still_unread(repo):
    _add(repo, key="open")
    _add(repo, key="handled")
    repo.resolve("handled")
    assert repo.mark_all_read("u1") == 1


def _roll(repo, *, rearm, title="2 waiting", user_id="u1", key="admin_queue:q"):
    return repo.upsert_rolling(user_id=user_id, kind="admin_queue", title=title, event_key=key, rearm=rearm)


def test_upsert_rolling_inserts_once_then_updates_in_place(repo):
    assert _roll(repo, rearm=True) is True
    assert _roll(repo, rearm=False, title="1 waiting") is False
    [row] = repo.list_for_user("u1")
    assert row["title"] == "1 waiting"


def test_a_quiet_update_keeps_read_and_handled_state(repo):
    _roll(repo, rearm=True)
    [row] = repo.list_for_user("u1")
    repo.mark_read("u1", row["id"])
    _roll(repo, rearm=False, title="1 waiting")
    [again] = repo.list_for_user("u1")
    assert again["read_at"] is not None and again["created_at"] == row["created_at"]


def test_rearming_makes_the_item_unread_unhandled_and_newest(repo, pg_engine_at_head):
    _roll(repo, rearm=True)
    [row] = repo.list_for_user("u1")
    _set_created(pg_engine_at_head, row["id"], datetime.now(UTC) - timedelta(days=2))
    repo.mark_read("u1", row["id"])
    repo.resolve("admin_queue:q")
    _roll(repo, rearm=True, title="5 waiting")
    [again] = repo.list_for_user("u1")
    assert again["read_at"] is None and again["resolved_at"] is None
    assert again["created_at"] > datetime.now(UTC) - timedelta(minutes=5)
    assert repo.unread_count("u1") == 1


def test_upsert_rolling_for_an_unknown_user_stores_nothing(repo):
    assert _roll(repo, rearm=True, user_id="nobody") is False
    assert repo.list_for_user("nobody") == []


def test_resolve_except_handles_the_item_for_everyone_not_kept(repo):
    _roll(repo, rearm=True, user_id="u1")
    _roll(repo, rearm=True, user_id="u2")
    assert repo.resolve_except("admin_queue:q", ["u1"]) == 1
    assert repo.unread_count("u1") == 1
    assert repo.unread_count("u2") == 0
    assert repo.resolve_except("admin_queue:q", []) == 1
    assert repo.unread_count("u1") == 0


def test_a_quiet_update_of_a_handled_item_brings_it_back_unread(repo):
    _roll(repo, rearm=True)
    [row] = repo.list_for_user("u1")
    repo.mark_read("u1", row["id"])
    repo.resolve_except("admin_queue:q", [])
    assert _roll(repo, rearm=False) is True
    [again] = repo.list_for_user("u1")
    assert again["resolved_at"] is None and again["read_at"] is None


def test_resolve_target_closes_every_open_item_about_one_object_and_says_how(repo):
    _add(repo, key="e1", kind="artifact_expiry", target_type="artifact", target_id="a1")
    _add(repo, user_id="u2", key="e1", kind="artifact_expiry", target_type="artifact", target_id="a1")
    _add(repo, key="e2", kind="artifact_expiry", target_type="artifact", target_id="a2")
    _add(repo, key="m1", kind="artifact_mention", target_type="artifact", target_id="a1")
    assert repo.resolve_target("artifact_expiry", "artifact", "a1", "Expiry removed") == 2
    rows = {(r["event_key"], r["resolution"]) for r in repo.list_for_user("u1")}
    assert rows == {("e1", "Expiry removed"), ("e2", None), ("m1", None)}


def test_resolve_target_can_be_limited_to_one_person(repo):
    _add(repo, key="s1", kind="artifact_expiry", target_type="artifact", target_id="a1")
    _add(repo, user_id="u2", key="s2", kind="artifact_expiry", target_type="artifact", target_id="a2")
    assert repo.resolve_target("artifact_expiry", "artifact", None, "Dismissed", "u1") == 1
    assert repo.unread_count("u2") == 1


def test_agent_run_alerts_stay_out_of_the_inbox_list_and_counts(repo):
    _add(repo, key="a1", kind="agent_schedule_attention", target_type="agent_schedule", target_id="sch_1")
    _add(repo, key="m1", kind="artifact_mention")
    assert [r["kind"] for r in repo.list_for_user("u1")] == ["artifact_mention"]
    assert repo.unread_count("u1") == 1
    counts = repo.counts("u1", ["agent_schedule_attention"])
    assert counts["unread"] == 1 and counts["needs_you"] == 0


def test_bringing_a_handled_item_back_clears_how_it_was_handled(repo):
    _roll(repo, rearm=True)
    repo.resolve("admin_queue:q", "Queue cleared")
    _roll(repo, rearm=True, title="1 waiting")
    [row] = repo.list_for_user("u1")
    assert row["resolved_at"] is None and row["resolution"] is None


def test_a_handled_item_sorts_by_when_it_was_handled(repo, pg_engine_at_head):
    base = datetime(2026, 10, 1, tzinfo=UTC)
    _add(repo, key="old")
    _add(repo, key="new")
    rows = {r["event_key"]: r["id"] for r in repo.list_for_user("u1")}
    _set_created(pg_engine_at_head, rows["old"], base)
    _set_created(pg_engine_at_head, rows["new"], base + timedelta(days=2))
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text("UPDATE notifications SET resolved_at = :t WHERE id = :id"),
            {"t": base + timedelta(days=3), "id": rows["old"]},
        )
    assert [r["event_key"] for r in repo.list_for_user("u1")] == ["old", "new"]
    [first] = repo.list_for_user("u1", limit=1)
    [second] = repo.list_for_user("u1", limit=1, before=(first["resolved_at"], first["id"]))
    assert second["event_key"] == "new"


def _item(repo, user_id, item_id, queue="studio_suggestions"):
    return repo.add(
        user_id=user_id,
        kind="admin_queue",
        title="T",
        event_key=f"admin_queue:{queue}:{item_id}",
        target_type=queue,
        target_id=item_id,
    )


def test_open_target_pairs_lists_unresolved_per_item_rows_of_one_queue(repo):
    _item(repo, "u1", "a")
    _item(repo, "u2", "a")
    _item(repo, "u1", "b")
    _item(repo, "u1", "c", queue="issue_reports")
    repo.add(user_id="u1", kind="admin_queue", title="R", event_key="admin_queue:studio_suggestions")
    repo.resolve_target("admin_queue", "studio_suggestions", "b")
    assert sorted(repo.open_target_pairs("admin_queue", "studio_suggestions")) == [("u1", "a"), ("u2", "a")]


def test_resolve_target_except_users_handles_rows_of_everyone_else(repo):
    _item(repo, "u1", "a")
    _item(repo, "u2", "a")
    _item(repo, "u2", "b", queue="issue_reports")
    assert repo.resolve_target_except_users("admin_queue", "studio_suggestions", ["u1"], "You are no longer an admin") == 1
    assert repo.open_target_pairs("admin_queue", "studio_suggestions") == [("u1", "a")]
    assert repo.open_target_pairs("admin_queue", "issue_reports") == [("u2", "b")]
    [row] = [r for r in repo.list_for_user("u2") if r["target_type"] == "studio_suggestions"]
    assert row["resolution"] == "You are no longer an admin"


def test_update_open_text_rewrites_every_open_row_of_one_item_and_keeps_read_state(repo):
    _item(repo, "u1", "a")
    _item(repo, "u2", "a")
    _item(repo, "u1", "b")
    repo.mark_read("u1", [r for r in repo.list_for_user("u1") if r["target_id"] == "a"][0]["id"])
    assert repo.update_open_text("admin_queue", "studio_suggestions", "a", title="New", body="B", url="/x") == 2
    assert repo.update_open_text("admin_queue", "studio_suggestions", "a", title="New", body="B", url="/x") == 0
    rows = {r["target_id"]: r for r in repo.list_for_user("u1")}
    assert rows["a"]["title"] == "New" and rows["a"]["read_at"] is not None
    assert rows["b"]["title"] == "T"
    open_rows = repo.open_target_rows("admin_queue", "studio_suggestions")
    assert ("u2", "a", "New") in {(r["user_id"], r["target_id"], r["title"]) for r in open_rows}


def test_upsert_rolling_many_writes_every_user_at_once_and_rearms_a_handled_row(repo):
    kw = {
        "kind": "admin_queue",
        "title": "T",
        "event_key": "admin_queue:studio_suggestions:a",
        "target_type": "studio_suggestions",
        "target_id": "a",
    }
    assert sorted(repo.upsert_rolling_many(user_ids=["u1", "u2", "ghost"], **kw)) == ["u1", "u2"]
    repo.resolve("admin_queue:studio_suggestions:a", "Approved")
    [row] = [r for r in repo.list_for_user("u1") if r["target_id"] == "a"]
    repo.mark_read("u1", row["id"])
    assert sorted(repo.upsert_rolling_many(user_ids=["u1", "u2"], **kw)) == ["u1", "u2"]
    [row] = [r for r in repo.list_for_user("u1") if r["target_id"] == "a"]
    assert row["resolved_at"] is None and row["read_at"] is None


def _push(repo, key="k1"):
    with repo.engine.connect() as conn:
        row = conn.execute(
            sa.text("SELECT push_state, push_generation FROM notifications WHERE event_key = :k"), {"k": key}
        ).one()
    return tuple(row)


def _settle_push(repo):
    with repo.engine.begin() as conn:
        conn.execute(sa.text("UPDATE notifications SET push_state = 'done' WHERE push_state = 'pending'"))


def test_every_writer_raises_a_push_only_for_a_new_or_returning_item(repo):
    item = {"kind": "admin_queue", "title": "T", "event_key": "k1"}
    _add(repo)
    assert _push(repo) == ("pending", 1)
    _settle_push(repo)
    _add(repo)
    assert _push(repo) == ("done", 1)

    repo.upsert_rolling_many(user_ids=["u1"], **item)
    repo.upsert_rolling(user_id="u1", rearm=True, **item)
    assert _push(repo) == ("done", 1)

    [row] = repo.list_for_user("u1")
    repo.mark_read("u1", row["id"])
    repo.upsert_rolling(user_id="u1", rearm=False, **item)
    assert _push(repo) == ("done", 1)
    repo.upsert_rolling(user_id="u1", rearm=True, **item)
    assert _push(repo) == ("pending", 2)
    _settle_push(repo)

    repo.resolve("k1", "Done")
    repo.upsert_rolling(user_id="u1", rearm=False, **item)
    assert _push(repo) == ("pending", 3)
    _settle_push(repo)

    repo.resolve("k1", "Away")
    assert repo.reopen("k1", "Away") == 1
    assert _push(repo) == ("pending", 4)
    _settle_push(repo)

    repo.resolve("k1", "Done")
    repo.upsert_rolling_many(user_ids=["u1"], **item)
    assert _push(repo) == ("done", 4)
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO push_devices (id, user_id, token_jti, topic, environment, device_token, capabilities) "
                "VALUES ('d1', 'u1', 'j', 't', 'sandbox', 'ab', ARRAY['structured_v1'])"
            )
        )
    repo.resolve("k1", "Done")
    repo.upsert_rolling_many(user_ids=["u1"], **item)
    assert _push(repo) == ("pending", 5)


def test_needs_you_counts_only_your_own_rows_once_each(repo, pg_engine_at_head):
    """Step 1 of the attention model: the badge counts rows addressed to you, never shared admin upkeep."""
    from app.notifications import NEEDS_YOU_KINDS, UPKEEP_KINDS

    _add(repo, key="mine:1", kind="artifact_access_request")
    _add(repo, key="mine:2", kind="data_app_signal")  # a finding from an app you follow still counts
    _add(repo, key="metric_owner:m1", kind="metric_owner")  # a repeating item counts as one row
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO rolling_notification_counts (user_id, event_key, last_count) "
                "VALUES ('u1', 'metric_owner:m1', 5)"
            )
        )
    # shared admin work: a rolled-up queue, two items of another queue, a service problem
    _add(repo, key="admin_queue:source_gaps", kind="admin_queue", target_type="source_gaps", title="107 source gaps")
    _add(repo, key="sub:1", kind="admin_queue", target_type="store_submissions")
    _add(repo, key="sub:2", kind="admin_queue", target_type="store_submissions")
    _add(repo, key="service_problem:x", kind="service_problem")

    counts = repo.counts("u1", sorted(NEEDS_YOU_KINDS), sorted(UPKEEP_KINDS))
    assert counts["needs_you"] == 3
    assert counts["needs_you_new"] == 3 and counts["needs_you_badge"] == 3
    assert counts["needs_fixing"] == 3, "one per queue plus the service problem"
    assert counts["updates_unread"] == 0
    listed = {row["kind"] for row in repo.list_for_user("u1")}
    assert {"admin_queue", "service_problem"} <= listed, "upkeep stays listed, only the count leaves"
