from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from app.services import admin_queue_notify as aqn
from app.services.admin_dashboard import ResolvedSignal
from app.web.admin_signals import Signal

pytestmark = pytest.mark.pg_only

_FAR_FUTURE = datetime(9999, 1, 1, tzinfo=UTC)
_HREFS = {
    "store_submissions": "/admin/store/submissions?status=blocked_inline",
    "store_verification": "/admin/store",
    "agent_share_requests": "/admin/store",
    "studio_suggestions": "/admin/studio/suggestions",
    "issue_reports": "/admin/issues",
    "semantic_findings": "/admin/improvement/source-gaps",
    "semantic_reports": "/admin/semantic-layer?tab=feedback",
    "certification_requests": "/metric-catalog/requests",
    "data_requests": "/admin/improvement/data-requests",
    "orphaned_agents": "/admin/directory?tab=review",
}


class Env:
    def __init__(self, monkeypatch, admins, inbox, items, engine):
        self.monkeypatch = monkeypatch
        self.admins = admins
        self.inbox = inbox
        self.items = items
        self.engine = engine
        self.gated_off: set[str] = set()
        self.failed: set[str] = set()
        self.signal_counts: dict[str, int] = {}
        self.published: list[tuple[str, str]] = []
        self.counter = 0

    def _resolve(self):
        out = []
        for key in aqn._decision_queue_keys():
            if key in self.failed:
                out.append(
                    ResolvedSignal(key=key, title=key, zone="needs_you", severity="warn", signal=None, failed=True)
                )
                continue
            if key in self.gated_off:
                continue
            count = self.signal_counts.get(key, len(self.items.waiting_ids(key)))
            if count:
                out.append(
                    ResolvedSignal(
                        key=key,
                        title=key,
                        zone="needs_you",
                        severity="action",
                        signal=Signal(count=count, href=_HREFS[key], blurb=f"{key} waiting."),
                    )
                )
        return out

    def run(self):
        self.monkeypatch.setattr("app.services.admin_dashboard.resolve_waiting_decisions", self._resolve)
        return aqn.run_admin_queue_notifications()

    def rows(self, user_id, queue_key=None):
        return [
            r
            for r in self.inbox.list_for_user(user_id, limit=500)
            if r["kind"] == "admin_queue" and (queue_key is None or r["target_type"] == queue_key)
        ]

    def item_row(self, user_id, queue_key, item_id):
        for row in self.rows(user_id, queue_key):
            if row["target_id"] == item_id:
                return row
        return None

    def backlog_row(self, user_id, queue_key):
        for row in self.inbox.list_for_user(user_id, limit=500):
            if row["event_key"] == aqn.queue_event_key(queue_key):
                return row
        return None

    def sql(self, statement, **params):
        with self.engine.begin() as conn:
            conn.execute(sa.text(statement), params)

    def age(self, table, item_id, column="created_at"):
        self.sql(f"UPDATE {table} SET {column} = now() - interval '2 days' WHERE id = :id", id=item_id)

    def submission(self, status="blocked_llm", name="Sales Helper", old=False):
        from src.repositories import store_submissions_repo

        sid = store_submissions_repo().create(
            submitter_id="analyst1",
            submitter_email="analyst@test.com",
            type="plugin",
            name=name,
            version="1.2.0",
            status=status,
        )
        if old:
            self.age("store_submissions", sid)
        return sid

    def set_submission(self, sid, status, override_by=None):
        self.sql(
            "UPDATE store_submissions SET status = :s, override_by = :o WHERE id = :id",
            s=status,
            o=override_by,
            id=sid,
        )

    def verification(self, old=False):
        from src.repositories import store_entities_repo

        self.counter += 1
        eid = f"ent{self.counter}"
        store_entities_repo().create(
            id=eid,
            owner_user_id="analyst1",
            owner_username="analyst",
            type="skill",
            name=f"skill-{eid}",
            description="d",
            category="Other",
            version="1",
            title="Quarterly Report",
        )
        self.sql("UPDATE store_entities SET verification_state = 'requested' WHERE id = :id", id=eid)
        if old:
            self.age("store_entities", eid, "updated_at")
        return eid

    def share(self, old=False):
        from src.repositories import share_requests_repo, user_groups_repo

        self.counter += 1
        group = user_groups_repo().get_by_name("Everyone")
        self.sql(
            "INSERT INTO agents (id, owner_user_id, name, slug) VALUES (:id, 'analyst1', :name, :id)",
            id=f"agent{self.counter}",
            name=f"agent{self.counter}",
        )
        row = share_requests_repo().create(
            resource_type="agent",
            resource_id=f"agent{self.counter}",
            requested_group_id=group["id"],
            requested_by="analyst1",
            note="Please approve",
        )
        if old:
            self.age("share_requests", row["id"])
        return row["id"]

    def suggestion(self, old=False):
        from src.repositories import authoring_suggestions_repo

        sid = authoring_suggestions_repo().create(
            domain="data-package", payload={"name": "Finance pack"}, created_by="analyst@test.com"
        )
        if old:
            self.age("authoring_suggestions", sid)
        return sid

    def issue(self, old=False, title="Export fails"):
        from src.repositories import issue_reports_repo

        row = issue_reports_repo().create(
            title=title,
            body="b",
            kind="bug",
            created_by="analyst1",
            created_by_email="analyst@test.com",
            source_surface="web",
            page_url=None,
            context=None,
        )
        if old:
            self.age("issue_reports", row["id"])
        return row["id"], row["number"]

    def finding(self, address="m1#metric:mrr/description"):
        from src.repositories import improvement_proposals_repo

        return improvement_proposals_repo().create(
            action="update",
            subject="Refunds are excluded",
            payload={"address": address},
            target_kind="semantic_model",
            created_by="analyst1",
        )["id"]

    def gap(self):
        from src.repositories import improvement_proposals_repo

        self.counter += 1
        return improvement_proposals_repo().create(
            action="create",
            subject=f"gap {self.counter}",
            payload={},
            target_kind="source_gap",
            created_by="improvement-agent",
        )["id"]

    def wrong_answer(self, question="Why is revenue zero in March?"):
        from src.repositories import semantic_feedback_repo

        return semantic_feedback_repo().create(question=question, created_by="analyst@test.com")["id"]

    def certification(self, question="Monthly churn"):
        from src.repositories import certification_requests_repo

        return certification_requests_repo().file(
            requester_user_id="analyst1", question=question, proposed_metric_description=question
        )["request"]["id"]

    def memory_on(self):
        self.monkeypatch.setattr(
            "app.instance_config.get_value",
            lambda *keys, default=None: True if keys == ("corporate_memory_v2", "enabled") else default,
        )

    def switches(self, **values):
        from app import switches

        original = switches.switch_value
        self.monkeypatch.setattr("app.switches.switch_value", lambda name: values.get(name, original(name)))

    def unresolved_admin_queue_rows(self, user_id):
        return [r for r in self.rows(user_id) if r["resolved_at"] is None]


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("Admin queue notifications use the Postgres-only inbox (A3 ratchet)")
    from app.notifications import admin_recipients
    from src.repositories import admin_queue_items_repo, notifications_inbox_repo

    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: default)
    admins = [r["id"] for r in admin_recipients()]
    assert admins, "the seeded instance has a human admin"
    inbox = notifications_inbox_repo()
    e = Env(monkeypatch, admins, inbox, admin_queue_items_repo(), inbox.engine)
    monkeypatch.setattr(
        "app.notifications.publish_notification",
        lambda user, payload, **kw: e.published.append((user, payload["event_key"])),
    )
    e.run()
    return e


def test_a_new_item_gives_every_admin_one_unread_row_that_opens_it(env):
    sid = env.submission(status="blocked_inline")
    report = env.run()
    assert report["queues"]["store_submissions"] == 1
    for admin in env.admins:
        row = env.item_row(admin, "store_submissions", sid)
        assert row["title"] == "Sales Helper 1.2.0"
        assert row["body"] == "Failed upload checks · Analyst"
        assert row["url"] == f"/admin/store/submissions/{sid}"
        assert row["kind"] == "admin_queue"
        assert row["event_key"] == f"admin_queue:store_submissions:{sid}"
        assert row["read_at"] is None and row["resolved_at"] is None
        assert env.inbox.unread_count(admin) == 1


@pytest.mark.parametrize(
    "queue_key,make,title,body,url",
    [
        (
            "store_verification",
            lambda e: e.verification(),
            "Quarterly Report",
            "Wants verification · Analyst",
            lambda i: f"/marketplace/flea/{i}?from=admin-moderation",
        ),
        (
            "agent_share_requests",
            lambda e: e.share(),
            "agent{n}",
            "Share with Everyone? · Analyst",
            lambda i: f"/admin/agents/requests#request-{i}",
        ),
        (
            "studio_suggestions",
            lambda e: e.suggestion(),
            "Finance pack",
            "Suggested data package · Analyst",
            lambda i: f"/admin/studio/suggestions?suggestion={i}",
        ),
        (
            "issue_reports",
            lambda e: e.issue()[0],
            "Export fails",
            "Report #{n} · Analyst",
            lambda i: None,
        ),
        (
            "semantic_findings",
            lambda e: e.finding(),
            "mrr",
            "Proposed change · Analyst",
            lambda i: f"/admin/improvement/proposals/{i}",
        ),
        (
            "semantic_reports",
            lambda e: e.wrong_answer(),
            "Why is revenue zero in March?",
            "Answer looked wrong · Analyst",
            lambda i: "/admin/semantic-layer?tab=feedback",
        ),
        (
            "certification_requests",
            lambda e: e.certification(),
            "Monthly churn",
            "Wants a certified number · 1 vote",
            lambda i: "/metric-catalog/requests",
        ),
    ],
)
def test_every_queue_announces_its_own_items(env, queue_key, make, title, body, url):
    item_id = make(env)
    env.run()
    row = env.item_row(env.admins[0], queue_key, item_id)
    assert row is not None
    number = str(env.counter)
    if queue_key == "issue_reports":
        with env.engine.connect() as conn:
            number = str(
                conn.execute(sa.text("SELECT number FROM issue_reports WHERE id = :id"), {"id": item_id}).scalar()
            )
        assert row["url"] == f"/admin/issues?report={item_id}"
    else:
        assert row["url"] == url(item_id)
    assert row["title"] == title.format(n=number)
    assert row["body"] == body.format(n=number)


def test_running_again_adds_nothing_and_announces_nothing(env):
    env.submission()
    env.run()
    first = len(env.published)
    env.run()
    assert len(env.published) == first
    for admin in env.admins:
        assert len(env.rows(admin, "store_submissions")) == 1


def test_a_second_item_is_announced_without_touching_the_first(env):
    first = env.submission(name="One")
    env.run()
    env.inbox.mark_read(env.admins[0], env.item_row(env.admins[0], "store_submissions", first)["id"])
    env.published.clear()
    second = env.submission(name="Two")
    env.run()
    assert env.published == [(a, f"admin_queue:store_submissions:{second}") for a in env.admins]
    assert env.item_row(env.admins[0], "store_submissions", first)["read_at"] is not None
    assert env.inbox.unread_count(env.admins[0]) == 1


@pytest.mark.parametrize(
    "setup,expected",
    [
        (lambda e, sid: e.set_submission(sid, "approved"), "Approved"),
        (lambda e, sid: e.set_submission(sid, "overridden", "admin1"), "Overridden by Admin"),
        (lambda e, sid: e.set_submission(sid, "deleted"), "Deleted"),
        (lambda e, sid: e.sql("DELETE FROM store_submissions WHERE id = :id", id=sid), "Deleted"),
    ],
)
def test_a_handled_item_is_handled_for_every_admin_with_the_outcome(env, setup, expected):
    sid = env.submission()
    env.run()
    setup(env, sid)
    env.run()
    for admin in env.admins:
        row = env.item_row(admin, "store_submissions", sid)
        assert row["resolved_at"] is not None
        assert row["resolution"] == expected
        assert env.inbox.unread_count(admin) == 0
        assert env.inbox.counts(admin, ["admin_queue"])["needs_you"] == 0


def test_outcomes_of_the_other_queues_name_who_decided(env):
    ver = env.verification()
    shr = env.share()
    sug = env.suggestion()
    iss, _ = env.issue()
    by_tracker, _ = env.issue()
    env.run()
    env.sql("UPDATE store_entities SET verification_state = 'verified', verified_by = 'admin1' WHERE id = :id", id=ver)
    env.sql("UPDATE share_requests SET status = 'rejected', decided_by = 'admin1' WHERE id = :id", id=shr)
    env.sql(
        "UPDATE issue_reports SET status = 'resolved', external_resolved_by = 'Automation' WHERE id = :id",
        id=by_tracker,
    )
    env.sql(
        "UPDATE authoring_suggestions SET status = 'approved', resolved_by = 'admin@test.com' WHERE id = :id", id=sug
    )
    env.sql("UPDATE issue_reports SET status = 'resolved', resolved_by = 'admin@test.com' WHERE id = :id", id=iss)
    fnd = env.finding()
    moved = env.finding(address="m1#dataset:orders/field:status/ai_context")
    rep = env.wrong_answer()
    cer = env.certification()
    env.run()
    env.sql("UPDATE improvement_proposals SET status = 'applied', decided_by = 'admin1' WHERE id = :id", id=fnd)
    env.sql(
        "UPDATE improvement_proposals SET status = 'rejected', policy_decision = 'retargeted', decided_by = 'admin1' "
        "WHERE id = :id",
        id=moved,
    )
    env.sql("UPDATE semantic_feedback SET status = 'resolved', resolved_by = 'admin@test.com' WHERE id = :id", id=rep)
    env.sql(
        "UPDATE semantic_feedback SET status = 'resolved', resolution_kind = 'duplicate', resolved_by = 'admin1' "
        "WHERE id = :id",
        id=cer,
    )
    env.run()
    admin = env.admins[0]
    assert env.item_row(admin, "semantic_findings", fnd)["resolution"] == "Approved by Admin"
    assert env.item_row(admin, "semantic_findings", moved)["resolution"] == "Moved to memory by Admin"
    assert env.item_row(admin, "semantic_reports", rep)["resolution"] == "Resolved by Admin"
    assert env.item_row(admin, "certification_requests", cer)["resolution"] == "Marked duplicate by Admin"
    assert env.item_row(admin, "store_verification", ver)["resolution"] == "Verified by Admin"
    assert env.item_row(admin, "agent_share_requests", shr)["resolution"] == "Declined by Admin"
    assert env.item_row(admin, "studio_suggestions", sug)["resolution"] == "Approved by Admin"
    assert env.item_row(admin, "issue_reports", iss)["resolution"] == "Resolved by Admin"
    assert "Automation" in env.item_row(admin, "issue_reports", by_tracker)["resolution"]


def test_a_decision_keeps_the_id_of_the_admin_who_made_it(env):
    ver = env.verification()
    sug = env.suggestion()
    iss, _ = env.issue()
    sid = env.submission()
    env.run()
    env.sql("UPDATE store_entities SET verification_state = 'verified', verified_by = 'admin1' WHERE id = :id", id=ver)
    env.sql(
        "UPDATE authoring_suggestions SET status = 'approved', resolved_by = 'admin@test.com' WHERE id = :id", id=sug
    )
    env.sql("UPDATE issue_reports SET status = 'resolved', resolved_by = 'admin@test.com' WHERE id = :id", id=iss)
    env.set_submission(sid, "overridden", override_by="admin1")
    env.run()
    admin = env.admins[0]
    assert env.item_row(admin, "store_verification", ver)["resolved_by"] == "admin1"
    assert env.item_row(admin, "studio_suggestions", sug)["resolved_by"] == "admin1"
    assert env.item_row(admin, "issue_reports", iss)["resolved_by"] == "admin1"
    assert env.item_row(admin, "store_submissions", sid)["resolved_by"] == "admin1"


def test_a_deleted_item_has_no_deciding_admin(env):
    sid = env.submission()
    env.run()
    env.sql("DELETE FROM store_submissions WHERE id = :id", id=sid)
    env.run()
    row = env.item_row(env.admins[0], "store_submissions", sid)
    assert row["resolution"] == "Deleted" and row["resolved_by"] is None


def test_a_share_request_whose_agent_was_deleted_leaves_the_queue(env):
    shr = env.share()
    env.run()
    env.sql(
        "UPDATE agents SET deleted_at = now() WHERE id = (SELECT resource_id FROM share_requests WHERE id = :id)",
        id=shr,
    )
    env.run()
    assert env.item_row(env.admins[0], "agent_share_requests", shr)["resolution"] == "Agent deleted"


def test_a_withdrawn_share_request_names_the_owner_who_withdrew_it(env):
    shr = env.share()
    env.run()
    env.sql("UPDATE share_requests SET status = 'withdrawn', decided_by = 'analyst1' WHERE id = :id", id=shr)
    env.run()
    assert env.item_row(env.admins[0], "agent_share_requests", shr)["resolution"] == "Withdrawn by Analyst"
    other = env.share()
    env.run()
    env.sql("UPDATE share_requests SET status = 'withdrawn' WHERE id = :id", id=other)
    env.run()
    assert env.item_row(env.admins[0], "agent_share_requests", other)["resolution"] == "Withdrawn"


def test_a_waiting_item_follows_its_current_state_without_coming_back_as_new(env):
    sid = env.submission(status="blocked_inline")
    env.run()
    for admin in env.admins:
        env.inbox.mark_read(admin, env.item_row(admin, "store_submissions", sid)["id"])
    env.set_submission(sid, "blocked_llm")
    env.published.clear()
    env.run()
    assert env.published == []
    for admin in env.admins:
        row = env.item_row(admin, "store_submissions", sid)
        assert row["body"] == "Blocked by AI review · Analyst"
        assert row["read_at"] is not None and row["resolved_at"] is None
        assert env.inbox.unread_count(admin) == 0


def test_a_report_sent_to_the_support_tracker_leaves_needs_you(env):
    iss, _ = env.issue()
    env.run()
    env.sql("UPDATE issue_reports SET external_key = 'EXT-7' WHERE id = :id", id=iss)
    env.run()
    for admin in env.admins:
        row = env.item_row(admin, "issue_reports", iss)
        assert row["resolution"] == "Sent to the support tracker" and row["resolved_by"] is None
        assert env.inbox.counts(admin, ["admin_queue"])["needs_you"] == 0


def test_a_report_already_in_the_support_tracker_gets_no_item(env):
    linked, _ = env.issue()
    done, _ = env.issue()
    env.sql("UPDATE issue_reports SET external_key = 'EXT-' || number WHERE id IN (:a, :b)", a=linked, b=done)
    env.sql("UPDATE issue_reports SET status = 'resolved', resolved_by = 'admin@test.com' WHERE id = :id", id=done)
    report = env.run()
    assert report["queues"]["issue_reports"] == 0
    assert env.items.waiting_ids("issue_reports") == set()
    for admin in env.admins:
        assert env.item_row(admin, "issue_reports", linked) is None
    states = env.items.states("issue_reports", [linked, done])
    assert (states[linked]["waiting"], states[linked]["state"]) == (False, "linked")
    assert (states[done]["waiting"], states[done]["state"]) == (False, "resolved")
    assert aqn.outcome_text("issue_reports", states[done]) == "Resolved by Admin"


def test_a_report_whose_tracker_link_is_cleared_needs_you_again(env):
    iss, _ = env.issue()
    env.run()
    env.sql("UPDATE issue_reports SET external_key = 'EXT-7' WHERE id = :id", id=iss)
    env.run()
    env.published.clear()
    env.sql("UPDATE issue_reports SET external_key = NULL WHERE id = :id", id=iss)
    env.run()
    for admin in env.admins:
        row = env.item_row(admin, "issue_reports", iss)
        assert row["resolved_at"] is None and row["read_at"] is None
    assert env.published == [(a, f"admin_queue:issue_reports:{iss}") for a in env.admins]


def test_the_backlog_leaves_out_reports_in_the_support_tracker(env):
    _unrolled(env)
    env.issue(title="Old one")
    linked, _ = env.issue(title="Old linked")
    env.sql("UPDATE issue_reports SET external_key = 'EXT-7' WHERE id = :id", id=linked)
    env.run()
    assert env.backlog_row(env.admins[0], "issue_reports")["title"] == "1 issue report from before the Inbox"


def test_the_admin_decision_leaves_out_reports_in_the_support_tracker(env):
    from app.web.admin_signals import _resolve_issue_reports

    env.switches(issue_reports=True)
    first, _ = env.issue()
    second, _ = env.issue()
    env.sql("UPDATE issue_reports SET external_key = 'EXT-7' WHERE id = :id", id=first)
    signal = _resolve_issue_reports()
    assert signal.count == 1
    env.sql("UPDATE issue_reports SET external_key = 'EXT-8' WHERE id = :id", id=second)
    assert _resolve_issue_reports() is None


def test_an_item_that_appears_after_the_count_does_not_reset_its_queue(env):
    iss, _ = env.issue()
    env.run()
    calls = []

    def resolve():
        calls.append(1)
        return [] if len(calls) == 1 else env._resolve()

    env.monkeypatch.setattr("app.services.admin_dashboard.resolve_waiting_decisions", resolve)
    aqn.run_admin_queue_notifications()
    assert len(calls) == 2
    for admin in env.admins:
        assert env.item_row(admin, "issue_reports", iss)["resolved_at"] is None
    from src.repositories import admin_queue_notification_state_repo

    assert "issue_reports" in admin_queue_notification_state_repo().cutoffs()


def test_an_item_whose_text_did_not_change_is_not_rewritten(env):
    env.submission()
    env.run()
    calls = []
    original = type(env.inbox).update_open_text
    env.monkeypatch.setattr(
        type(env.inbox), "update_open_text", lambda self, *a, **k: calls.append(a) or original(self, *a, **k)
    )
    env.run()
    assert calls == []


def test_a_submission_approved_by_the_automatic_review_says_so(env):
    sid = env.submission(status="blocked_llm")
    env.run()
    env.sql("UPDATE store_submissions SET status = 'approved', reviewed_by_model = 'm' WHERE id = :id", id=sid)
    env.run()
    assert env.item_row(env.admins[0], "store_submissions", sid)["resolution"] == "Approved by the automatic review"


def test_an_item_that_comes_back_is_unread_and_needs_you_again(env):
    sid = env.submission(status="blocked_llm")
    env.run()
    admin = env.admins[0]
    env.inbox.mark_read(admin, env.item_row(admin, "store_submissions", sid)["id"])
    env.set_submission(sid, "pending_llm")
    env.run()
    assert env.item_row(admin, "store_submissions", sid)["resolution"] == "Being reviewed again"
    env.published.clear()
    env.set_submission(sid, "blocked_llm")
    env.run()
    row = env.item_row(admin, "store_submissions", sid)
    assert row["resolved_at"] is None and row["read_at"] is None
    assert env.inbox.unread_count(admin) == 1
    assert env.published == [(a, f"admin_queue:store_submissions:{sid}") for a in env.admins]


def test_an_item_that_comes_back_for_a_queue_with_a_late_row_still_needs_you(env):
    iss, _ = env.issue()
    env.run()
    env.sql("UPDATE issue_reports SET status = 'resolved', resolved_by = 'admin1' WHERE id = :id", id=iss)
    env.run()
    env.sql("UPDATE issue_reports SET status = 'open' WHERE id = :id", id=iss)
    env.run()
    row = env.item_row(env.admins[0], "issue_reports", iss)
    assert row["resolved_at"] is None
    assert env.inbox.counts(env.admins[0], ["admin_queue"])["needs_you"] == 1


def test_items_already_waiting_on_rollout_become_one_backlog_row_per_queue(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("Admin queue notifications use the Postgres-only inbox (A3 ratchet)")
    from app.notifications import admin_recipients
    from src.repositories import admin_queue_items_repo, notifications_inbox_repo

    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: default)
    inbox = notifications_inbox_repo()
    e = Env(monkeypatch, [r["id"] for r in admin_recipients()], inbox, admin_queue_items_repo(), inbox.engine)
    monkeypatch.setattr("app.notifications.publish_notification", lambda user, payload, **kw: None)
    old = [e.issue(old=True, title=f"Old {i}")[0] for i in range(3)]
    e.run()
    admin = e.admins[0]
    assert e.rows(admin, "issue_reports") == []
    backlog = e.backlog_row(admin, "issue_reports")
    assert backlog["title"] == "3 issue reports from before the Inbox"
    assert backlog["url"] == "/admin/issues"
    assert backlog["read_at"] is None
    assert e.inbox.unread_count(admin) == 1

    fresh = e.issue(title="Fresh one")[0]
    e.run()
    assert e.item_row(admin, "issue_reports", fresh)["title"] == "Fresh one"
    assert e.backlog_row(admin, "issue_reports")["title"] == "3 issue reports from before the Inbox"
    assert e.inbox.unread_count(admin) == 2

    e.inbox.mark_read(admin, e.backlog_row(admin, "issue_reports")["id"])
    e.sql("UPDATE issue_reports SET status = 'resolved' WHERE id = :id", id=old[0])
    e.run()
    shrunk = e.backlog_row(admin, "issue_reports")
    assert shrunk["title"] == "2 issue reports from before the Inbox"
    assert shrunk["read_at"] is not None

    e.sql("UPDATE issue_reports SET status = 'resolved' WHERE id = ANY(CAST(:ids AS text[]))", ids=old[1:])
    e.run()
    cleared = e.backlog_row(admin, "issue_reports")
    assert cleared["resolved_at"] is not None and cleared["resolution"] == "Queue cleared"
    assert e.item_row(admin, "issue_reports", fresh)["resolved_at"] is None


def test_a_backlog_of_one_reads_in_the_singular(env):
    env.sql("UPDATE admin_queue_notification_state SET per_item_since = NULL")
    env.issue()
    env.run()
    assert env.backlog_row(env.admins[0], "issue_reports")["title"] == "1 issue report from before the Inbox"


def test_the_cutoff_is_recorded_once_and_kept(env):
    from src.repositories import admin_queue_notification_state_repo

    state = admin_queue_notification_state_repo()
    cutoffs = state.cutoffs()
    assert set(cutoffs) == set(aqn._decision_queue_keys())
    env.run()
    assert state.cutoffs() == cutoffs


def test_someone_who_is_no_longer_an_admin_sees_every_item_handled(env, monkeypatch):
    first = env.submission(name="One")
    second, _ = env.issue()
    env.run()
    former = env.admins[0]
    remaining = [{"id": "analyst1"}]
    monkeypatch.setattr("app.notifications.admin_recipients", lambda: remaining)
    env.run()
    for queue_key, item_id in (("store_submissions", first), ("issue_reports", second)):
        row = env.item_row(former, queue_key, item_id)
        assert row["resolved_at"] is not None and row["resolution"] == "You are no longer an admin"


def test_an_admin_who_comes_back_sees_what_is_still_waiting(env, monkeypatch):
    sid = env.submission()
    env.run()
    returning = env.admins[0]
    monkeypatch.setattr("app.notifications.admin_recipients", lambda: [{"id": "analyst1"}])
    env.run()
    monkeypatch.setattr("app.notifications.admin_recipients", lambda: [{"id": a} for a in env.admins])
    env.run()
    row = env.item_row(returning, "store_submissions", sid)
    assert row["resolved_at"] is None and row["read_at"] is None


def test_a_queue_that_could_not_be_checked_is_left_as_it_was(env):
    sid = env.submission()
    env.run()
    env.set_submission(sid, "approved")
    env.failed.add("store_submissions")
    report = env.run()
    assert report["queues"]["store_submissions"] == "unchecked"
    assert env.item_row(env.admins[0], "store_submissions", sid)["resolved_at"] is None


def test_a_feature_that_is_switched_off_handles_its_items(env):
    iss, _ = env.issue()
    env.run()
    env.gated_off.add("issue_reports")
    report = env.run()
    assert report["queues"]["issue_reports"] == 0
    row = env.item_row(env.admins[0], "issue_reports", iss)
    assert row["resolved_at"] is not None and row["resolution"] == "Turned off"


def test_capping_never_handles_items_that_are_merely_beyond_the_cap(env, monkeypatch):
    monkeypatch.setattr(aqn, "ITEMS_PER_QUEUE_CAP", 2)
    first = [env.issue(title=f"A{i}")[0] for i in range(2)]
    env.run()
    later = [env.issue(title=f"B{i}")[0] for i in range(2)]
    env.sql(
        "UPDATE issue_reports SET created_at = now() + interval '1 minute' WHERE id = ANY(CAST(:ids AS text[]))",
        ids=later,
    )
    env.run()
    admin = env.admins[0]
    for item_id in first:
        assert env.item_row(admin, "issue_reports", item_id)["resolved_at"] is None
    for item_id in later:
        assert env.item_row(admin, "issue_reports", item_id)["resolved_at"] is None


def test_the_cap_limits_how_many_items_one_run_announces(env, monkeypatch):
    monkeypatch.setattr(aqn, "ITEMS_PER_QUEUE_CAP", 2)
    for i in range(4):
        env.issue(title=f"Item {i}")
    env.run()
    assert len(env.rows(env.admins[0], "issue_reports")) == 2


def test_later_runs_announce_items_beyond_the_cap_once_newer_ones_are_covered(env, monkeypatch):
    monkeypatch.setattr(aqn, "ITEMS_PER_QUEUE_CAP", 2)
    for i in range(4):
        env.issue(title=f"Item {i}")
    env.run()
    env.run()
    assert len(env.rows(env.admins[0], "issue_reports")) == 4


def test_the_rows_explain_why_the_admin_got_them(env):
    from app.notifications import inbox_reason

    sid = env.submission()
    env.run()
    assert inbox_reason(env.item_row(env.admins[0], "store_submissions", sid)["kind"]) == (
        "You are an admin on this instance"
    )


def test_the_bell_counts_each_item(env):
    for _ in range(3):
        env.submission()
    env.run()
    assert env.inbox.counts(env.admins[0], ["admin_queue"])["needs_you"] == 3


def _unrolled(env):
    env.sql("UPDATE admin_queue_notification_state SET per_item_since = NULL")


def test_an_old_item_that_comes_back_gets_its_own_row_instead_of_folding_into_the_backlog(env):
    _unrolled(env)
    old, _ = env.issue(title="Old one")
    env.run()
    admin = env.admins[0]
    assert env.backlog_row(admin, "issue_reports")["title"] == "1 issue report from before the Inbox"
    env.sql("UPDATE issue_reports SET status = 'resolved' WHERE id = :id", id=old)
    env.run()
    assert env.backlog_row(admin, "issue_reports")["resolution"] == "Queue cleared"
    env.sql("UPDATE issue_reports SET status = 'open' WHERE id = :id", id=old)
    env.run()
    row = env.item_row(admin, "issue_reports", old)
    assert row["resolved_at"] is None and row["title"] == "Old one"
    assert env.backlog_row(admin, "issue_reports")["resolved_at"] is not None


def test_editing_a_backlog_verification_request_does_not_make_it_new(env):
    _unrolled(env)
    ver = env.verification()
    env.run()
    env.sql("UPDATE store_entities SET updated_at = now() + interval '1 hour' WHERE id = :id", id=ver)
    env.run()
    assert env.item_row(env.admins[0], "store_verification", ver) is None
    assert env.backlog_row(env.admins[0], "store_verification")["resolved_at"] is None


def test_a_feature_switched_off_is_turned_off_and_comes_back_as_one_backlog_row(env):
    for _ in range(3):
        env.issue()
    env.run()
    admin = env.admins[0]
    assert len(env.rows(admin, "issue_reports")) == 3
    env.gated_off.add("issue_reports")
    env.run()
    assert {r["resolution"] for r in env.rows(admin, "issue_reports")} == {"Turned off"}
    env.gated_off.clear()
    env.published.clear()
    env.run()
    assert env.published == [(a, "admin_queue:issue_reports") for a in env.admins]
    backlog = env.backlog_row(admin, "issue_reports")
    assert backlog["title"] == "3 issue reports from before the Inbox"
    assert backlog["resolved_at"] is None
    assert [r for r in env.rows(admin, "issue_reports") if r["resolved_at"] is None and r["id"] != backlog["id"]] == []


def test_emptiness_is_decided_by_the_items_not_by_the_count(env):
    sid = env.submission()
    env.run()
    env.set_submission(sid, "approved")
    env.signal_counts["store_submissions"] = 5
    env.run()
    assert env.item_row(env.admins[0], "store_submissions", sid)["resolved_at"] is not None


def test_a_run_that_overlaps_another_is_skipped(env):
    from sqlalchemy import text

    from src.repositories.admin_queue_notification_state_pg import _RUN_LOCK_KEY

    with env.engine.connect() as holder:
        assert holder.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": _RUN_LOCK_KEY}).scalar()
        assert env.run() == {"status": "skipped", "reason": "already_running"}
        holder.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _RUN_LOCK_KEY})
    assert env.run()["status"] == "ok"


def test_no_admin_recipients_leaves_every_row_alone(env, monkeypatch):
    sid = env.submission()
    env.run()
    monkeypatch.setattr("app.notifications.admin_recipients", lambda: [])
    result = env.run()
    assert (result["status"], result["reason"]) == ("skipped", "no_admin_recipients")
    assert env.item_row(env.admins[0], "store_submissions", sid)["resolved_at"] is None


def test_a_new_item_is_written_for_all_admins_in_one_call(env, monkeypatch):
    calls = []
    original = type(env.inbox).upsert_rolling_many
    monkeypatch.setattr(
        type(env.inbox), "upsert_rolling_many", lambda self, **kw: calls.append(kw) or original(self, **kw)
    )
    env.submission(name="One")
    env.submission(name="Two")
    env.run()
    assert len(calls) == 2
    assert all(call["user_ids"] == env.admins for call in calls)


def test_a_person_without_a_name_reads_as_a_humanised_email_never_the_address(env):
    env.sql("UPDATE users SET name = NULL WHERE id = 'analyst1'")
    env.sql("UPDATE users SET email = 'marek.svoboda@test.com' WHERE id = 'analyst1'")
    sid = env.submission()
    env.sql("UPDATE store_submissions SET submitter_email = NULL WHERE id = :id", id=sid)
    env.run()
    row = env.item_row(env.admins[0], "store_submissions", sid)
    assert row["body"] == "Blocked by AI review \u00b7 Marek Svoboda"
    assert "@" not in row["body"]


def test_the_backlog_row_has_no_body_and_names_the_queue(env):
    _unrolled(env)
    env.issue()
    env.issue()
    env.run()
    row = env.backlog_row(env.admins[0], "issue_reports")
    assert row["title"] == "2 issue reports from before the Inbox"
    assert row["body"] is None
    assert row["target_type"] == "admin_queue"


def test_pre_rollout_share_requests_each_get_their_own_row_and_no_backlog_row(env):
    _unrolled(env)
    old = [env.share(old=True) for _ in range(3)]
    env.run()
    admin = env.admins[0]
    assert env.backlog_row(admin, "agent_share_requests") is None
    for rid in old:
        assert env.item_row(admin, "agent_share_requests", rid)["resolved_at"] is None
    assert env.inbox.counts(admin, ["admin_queue"])["needs_you"] == 3


def test_an_existing_share_backlog_row_is_replaced_by_one_row_per_request(env):
    _unrolled(env)
    old = [env.share(old=True) for _ in range(2)]
    env.run()
    env.sql(
        "INSERT INTO admin_queue_backlog (queue_key, item_id) SELECT 'agent_share_requests', unnest(CAST(:ids AS text[]))",
        ids=old,
    )
    env.inbox.upsert_rolling(
        user_id=env.admins[0],
        rearm=False,
        **__import__("app.notifications", fromlist=["x"]).inbox_envelope(
            {
                "kind": "admin_queue",
                "title": aqn.backlog_title("agent_share_requests", 2),
                "url": "/admin/agents/requests",
                "event_key": aqn.queue_event_key("agent_share_requests"),
                "target_type": "admin_queue",
                "target_id": "agent_share_requests",
            }
        ),
    )
    env.run()
    admin = env.admins[0]
    assert env.backlog_row(admin, "agent_share_requests")["resolved_at"] is not None
    assert env.backlog_row(admin, "agent_share_requests")["resolution"] == "Split into separate items"
    assert len(env.unresolved_admin_queue_rows(admin)) >= 2
    assert env.inbox.counts(admin, ["admin_queue"])["needs_you"] == 2


def test_a_backlog_row_counts_once_and_admin_queues_leave_the_personal_count(env):
    from app.notifications import NEEDS_YOU_KINDS, UPKEEP_KINDS

    _unrolled(env)
    for _ in range(3):
        env.issue(old=True)
    env.share()
    env.run()
    admin = env.admins[0]
    assert env.backlog_row(admin, "issue_reports") is not None
    counts = env.inbox.counts(admin, ["admin_queue"])
    assert counts["needs_you"] == 2, "the backlog row and the share request, one each"
    assert counts["needs_you_new"] == 2 and counts["needs_you_badge"] == 1
    upkeep = env.inbox.counts(admin, sorted(NEEDS_YOU_KINDS), sorted(UPKEEP_KINDS))
    assert upkeep["needs_you"] == 0 and upkeep["needs_you_badge"] == 0
    assert upkeep["needs_fixing"] == 2, "one per queue"


def test_a_rolled_up_queue_is_one_item_that_comes_back_only_when_it_grows(env):
    from app.notifications import NEEDS_YOU_KINDS

    env.memory_on()
    queue = aqn.ROLLED_UP_QUEUES["source_gaps"]
    first = env.gap()
    env.gap()
    env.run()
    admin = env.admins[0]
    row = env.backlog_row(admin, "source_gaps")
    assert (row["title"], row["body"]) == queue.text(2)
    assert (row["url"], row["target_type"]) == (queue.url, "source_gaps")
    assert env.inbox.counts(admin, sorted(NEEDS_YOU_KINDS))["needs_you"] == 1, "a rolled-up row counts once"
    env.inbox.mark_read(admin, row["id"])

    env.sql("UPDATE improvement_proposals SET status = 'rejected' WHERE id = :id", id=first)
    env.run()
    row = env.backlog_row(admin, "source_gaps")
    assert (row["title"], row["body"]) == queue.text(1)
    assert row["read_at"] is not None

    env.gap()
    env.run()
    row = env.backlog_row(admin, "source_gaps")
    assert (row["title"], row["body"]) == queue.text(2)
    assert row["read_at"] is None

    env.sql("UPDATE improvement_proposals SET status = 'rejected' WHERE target_kind = 'source_gap'")
    env.run()
    assert env.backlog_row(admin, "source_gaps")["resolved_at"] is not None
    assert env.inbox.counts(admin, sorted(NEEDS_YOU_KINDS))["needs_you"] == 0


def test_open_questions_count_every_undecided_or_reopened_question_past_the_listing_limit(env):
    from src.corporate_memory.open_questions import count_open_questions, dismiss_open_question, list_open_questions
    from src.repositories import memory_signals_repo
    from src.repositories.memory_signals_pg import ORIGIN_OPEN_QUESTION

    def ask(subject, thread):
        memory_signals_repo().record_direct(
            origin=ORIGIN_OPEN_QUESTION,
            source="chat",
            thread_id=thread,
            user_id="analyst1",
            subject=subject,
            statement=subject,
            pii_findings=[],
            confirmed_by_user=None,
            signal_kind="knowledge_missing",
        )

    for i, subject in enumerate(["Who owns churn?", "What is ARR?", "Where is the CRM?"]):
        ask(subject, f"t{i}")
    assert len(list_open_questions(include_decided=False, limit=1)) == 1
    assert count_open_questions() == 3

    for question in list_open_questions(include_decided=False, limit=2):
        dismiss_open_question(question.question_id, actor_id="admin1", note=None)
    assert count_open_questions() == 1

    decided = list_open_questions(include_decided=True, limit=10)
    ask(next(q.subject for q in decided if q.status != "open"), "t-new")
    assert count_open_questions() == 2
    assert count_open_questions() == len(list_open_questions(include_decided=False, limit=50))


def test_an_orphaned_agent_notification_closes_with_a_distinct_reason_for_each_change(env):
    env.sql(
        "INSERT INTO users (id, email, deactivated_at) VALUES "
        "('deleted_owner', 'deleted@test.com', now()), "
        "('preview_owner', 'preview@test.com', now()), "
        "('reactivated_owner', 'reactivated@test.com', now())"
    )
    env.sql(
        "INSERT INTO agents (id, owner_user_id, name, slug) VALUES "
        "('deleted_agent', 'deleted_owner', 'Deleted', 'deleted'), "
        "('preview_agent', 'preview_owner', 'Preview', 'preview'), "
        "('reactivated_agent', 'reactivated_owner', 'Reactivated', 'reactivated')"
    )
    env.run()

    resolutions = []
    for update, params, agent_id in (
        ("UPDATE agents SET deleted_at = now() WHERE id = :id", {"id": "deleted_agent"}, "deleted_agent"),
        ("UPDATE agents SET status = 'scratch' WHERE id = :id", {"id": "preview_agent"}, "preview_agent"),
        ("UPDATE users SET deactivated_at = NULL WHERE id = :id", {"id": "reactivated_owner"}, "reactivated_agent"),
    ):
        env.sql(update, **params)
        env.run()
        rows = [env.item_row(admin, "orphaned_agents", agent_id) for admin in env.admins]
        assert all(row["resolved_at"] is not None for row in rows)
        assert len({row["resolution"] for row in rows}) == 1
        resolutions.append(rows[0]["resolution"])

    assert len(set(resolutions)) == 3
