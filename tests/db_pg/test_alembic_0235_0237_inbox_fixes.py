from __future__ import annotations

import importlib.util
from datetime import date
from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0234_admin_queue_backlog"
_RESOLVED_BY = "0235_notifications_resolved_by"
_SEEN = "0236_notification_inbox_seen"
_REWRITE = "0237_rewrite_inbox_row_wording"
_O, _C = "“", "”"


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _rewrite_module():
    path = REPO_ROOT / "migrations" / "versions" / f"{_REWRITE}.py"
    spec = importlib.util.spec_from_file_location("rewrite_inbox_row_wording", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_0233_adds_resolved_by_and_downgrades_cleanly(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    command.upgrade(cfg, _RESOLVED_BY)
    with pg_engine.connect() as conn:
        assert "resolved_by" in {c["name"] for c in sa.inspect(conn).get_columns("notifications")}
    command.downgrade(cfg, _PREV)
    with pg_engine.connect() as conn:
        assert "resolved_by" not in {c["name"] for c in sa.inspect(conn).get_columns("notifications")}


def test_0234_creates_the_seen_table_and_downgrades_cleanly(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _RESOLVED_BY)
    command.upgrade(cfg, _SEEN)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES ('u1', 'u1@test.com', 'U1')"))
        conn.execute(sa.text("INSERT INTO notification_inbox_seen (user_id, seen_at) VALUES ('u1', now())"))
        conn.execute(sa.text("DELETE FROM users WHERE id = 'u1'"))
        assert conn.execute(sa.text("SELECT count(*) FROM notification_inbox_seen")).scalar() == 0
    command.downgrade(cfg, _RESOLVED_BY)
    with pg_engine.connect() as conn:
        assert "notification_inbox_seen" not in sa.inspect(conn).get_table_names()


_OLD_ROWS = [
    ("artifact_share", f"Dana Novak shared {_O}Q3 churn by segment{_C} with you as editor", None),
    ("artifact_share", f"dana.novak@example.com shared {_O}Q3 churn{_C} with you as reader", None),
    ("artifact_mention", f"Petr Svoboda mentioned you in {_O}Roadmap{_C}", None),
    ("artifact_access_request", f"Eva Dvorak requests access to {_O}Pricing model{_C}", None),
    ("artifact_code_review", f"Live data held on {_O}Funnel{_C} version 3", "Needs review"),
    ("agent_schedule_attention", "Nightly sync failed", None),
    ("agent_schedule_attention", "Weekly digest is asking you something", None),
    ("agent_schedule_attention", "Nightly sync had a tool call refused", None),
    ("artifact_watch", f"Watch {_O}Churn{_C}: your agent answered", None),
    ("artifact_watch", f"Watch {_O}Churn{_C}: your agent could not finish", None),
    ("artifact_expiry", f"{_O}Board deck{_C} expires on 2026-10-12", None),
    ("artifact_expiry", f"{_O}Board deck{_C} expired on 2026-10-01 15:00 UTC", None),
    ("store_verification", f"{_O}Sales Helper{_C} was verified", None),
    ("store_verification", f"Changes were requested on {_O}Sales Helper{_C}", None),
    ("store_verification", f"Verification was removed from {_O}Sales Helper{_C}", None),
    ("store_submission", f"{_O}Sales Helper{_C} passed review", None),
    ("store_submission", f"An admin approved {_O}Sales Helper{_C}", None),
    ("store_submission", f"{_O}Sales Helper{_C} was blocked by the automatic review", None),
    ("store_submission", f"An admin removed {_O}Sales Helper{_C}", None),
    ("store_submission", f"Your submission {_O}Sales Helper{_C} was reviewed", None),
    ("agent_share_decision", f"Everyone can now use {_O}Revenue agent{_C}", None),
    ("agent_share_decision", f"Sharing {_O}Revenue agent{_C} with Finance was declined", "Too broad"),
    ("agent_share_changed", f"Finance can now use {_O}Revenue agent{_C}", "Changed by Dana Novak from Share."),
    ("agent_share_changed", f"Finance can no longer use {_O}Revenue agent{_C}", "Changed by Dana Novak."),
    ("issue_support_reply", f"Support replied on #12 {_O}Tables render raw{_C}", None),
    ("issue_support_reply", "Support is waiting for your reply on KEY-7", None),
]


def test_rewrite_row_maps_every_known_old_sentence_to_a_name_and_an_event():
    rewrite = _rewrite_module().rewrite_row
    created_on = date(2026, 10, 8)
    got = [rewrite(kind, title, body, created_on) for kind, title, body in _OLD_ROWS]
    assert got == [
        ("Q3 churn by segment", "Shared with you · Dana Novak · Editor"),
        ("Q3 churn", "Shared with you · Dana Novak · Reader"),
        ("Roadmap", "Mentioned you · Petr Svoboda"),
        ("Pricing model", "Wants access · Eva Dvorak"),
        ("Funnel", "Live data on hold · security check · Version 3"),
        ("Nightly sync", "Run failed"),
        ("Weekly digest", "Asking you a question"),
        ("Nightly sync", "Tool call refused"),
        ("Churn", "Watch agent answered"),
        ("Churn", "Watch agent couldn't finish"),
        ("Board deck", "Expires in 4 days · Oct 12"),
        ("Board deck", "Expired · Oct 1"),
        ("Sales Helper", "Verified"),
        ("Sales Helper", "Changes requested"),
        ("Sales Helper", "Verification removed"),
        ("Sales Helper", "Approved"),
        ("Sales Helper", "Approved by an admin"),
        ("Sales Helper", "Blocked by AI review"),
        ("Sales Helper", "Removed by an admin"),
        ("Sales Helper", "Reviewed"),
        ("Revenue agent", "Shared with Everyone"),
        ("Revenue agent", "Share with Finance declined"),
        ("Revenue agent", "Shared with Finance · Dana Novak"),
        ("Revenue agent", "Removed from Finance · Dana Novak"),
        ("Tables render raw", "Support replied · #12"),
        ("Issue", "Support is waiting for you · KEY-7"),
    ]


@pytest.mark.parametrize(
    ("kind", "title", "body"),
    [
        ("artifact_share", "Q3 churn by segment", "Shared with you · Dana Novak · Editor"),
        ("artifact_share", "Something we never wrote", None),
        ("artifact_mention", "Roadmap", "Mentioned you · Petr Svoboda"),
        ("agent_schedule_attention", "Nightly sync failed", "Run failed"),
        ("artifact_expiry", "Board deck", "Expires tomorrow · Oct 9"),
        ("some_other_kind", f"Dana shared {_O}X{_C} with you as reader", None),
        ("store_submission", "Plain agent name", "Approved"),
    ],
)
def test_rewrite_row_leaves_rows_it_cannot_parse_or_that_are_already_new_alone(kind, title, body):
    assert _rewrite_module().rewrite_row(kind, title, body, date(2026, 10, 8)) is None


def _insert(conn, nid, kind, title, body=None, target_type=None, target_id=None):
    conn.execute(
        sa.text(
            "INSERT INTO notifications (id, user_id, kind, title, body, event_key, target_type, target_id, created_at) "
            "VALUES (:id, 'u1', :kind, :title, :body, :ek, :tt, :tid, '2026-10-08T10:00:00+00')"
        ),
        {"id": nid, "kind": kind, "title": title, "body": body, "ek": f"k:{nid}", "tt": target_type, "tid": target_id},
    )


def test_0235_rewrites_stored_rows_leaves_the_rest_and_downgrades_as_a_no_op(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _SEEN)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES ('u1', 'u1@test.com', 'U1')"))
        conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES ('owner', 'owner@test.com', 'Olga Owner')"))
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, status) "
                "VALUES ('art1', 'art1', 'owner', 'Pricing   model', 'draft')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_access_requests (id, artifact_id, requester_user_id, status, decided_by) "
                "VALUES ('req1', 'art1', 'u1', 'declined', 'owner')"
            )
        )
        _insert(conn, "share", "artifact_share", f"Dana Novak shared {_O}Q3 churn{_C} with you as editor")
        _insert(conn, "expiry", "artifact_expiry", f"{_O}Board deck{_C} expires on 2026-10-12")
        _insert(
            conn,
            "declined",
            "artifact_access_request_declined",
            "Your access request was declined",
            target_type="artifact_access_request",
            target_id="req1",
        )
        _insert(
            conn,
            "orphan_declined",
            "artifact_access_request_declined",
            "Your access request was declined",
            target_type="artifact_access_request",
            target_id="missing",
        )
        _insert(conn, "unknown", "artifact_share", "Totally different wording")
        _insert(conn, "new", "artifact_mention", "Roadmap", "Mentioned you · Petr Svoboda")

    command.upgrade(cfg, _REWRITE)

    with pg_engine.connect() as conn:
        rows = {r.id: (r.title, r.body) for r in conn.execute(sa.text("SELECT id, title, body FROM notifications"))}
    assert rows == {
        "share": ("Q3 churn", "Shared with you · Dana Novak · Editor"),
        "expiry": ("Board deck", "Expires in 4 days · Oct 12"),
        "declined": ("Pricing model", "Access declined · Olga Owner"),
        "orphan_declined": ("Your access request was declined", None),
        "unknown": ("Totally different wording", None),
        "new": ("Roadmap", "Mentioned you · Petr Svoboda"),
    }

    command.downgrade(cfg, _SEEN)
    with pg_engine.connect() as conn:
        again = {r.id: (r.title, r.body) for r in conn.execute(sa.text("SELECT id, title, body FROM notifications"))}
    assert again == rows
