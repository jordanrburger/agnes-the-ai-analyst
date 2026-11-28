from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC

import pytest
import sqlalchemy as sa

from src.semantic import certified_query as binder
from src.semantic import certified_query_notices as notices
from tests.db_pg import test_certified_queries_api as api_tests

cq_env = api_tests.cq_env

SQL = "SELECT SUM(amount) AS secret_total FROM subs WHERE amount > $n"
PARAMETERS = [{"name": "n", "type": "int", "min": 0}]


class Env:
    def __init__(self, engine, toasts):
        from src.repositories import artifact_webhooks_repo, certified_queries_repo

        self.engine = engine
        self.toasts = toasts
        self.repo = certified_queries_repo()
        self.webhooks = artifact_webhooks_repo()
        snapshot = self._snapshot(SQL, PARAMETERS)
        self.query = self.repo.create(
            slug="big-values",
            title="Secret query title",
            question="q",
            sql=SQL,
            parameters=PARAMETERS,
            inputs=[],
            metric_id=None,
            definition=snapshot,
            definition_hash=binder.hash_snapshot(snapshot),
            canon_version=binder.CANON_VERSION,
            created_by="admin1",
        )

    @staticmethod
    def _snapshot(sql, parameters):
        return binder.definition_snapshot(
            binder.parse_template(sql).canonical_sql(), binder.normalize_parameters(parameters), None
        )

    def certify(self, owner="admin1", expected_hash=None):
        self.repo.set_owner(self.query["id"], owner)
        return self.repo.certify(
            query_id=self.query["id"],
            expected_definition_hash=expected_hash or self.query["definition_hash"],
            owner_user_id=owner,
            reference_params={"n": 1},
            expected_result={"columns": ["secret_total"], "rows": [[1]]},
            tolerance={},
            certified_by="admin1",
            admin_override=False,
        )

    def change(self, sql=SQL, parameters=PARAMETERS):
        snapshot = self._snapshot(sql, parameters)
        self.query = self.repo.update(
            self.query["id"],
            sql=sql,
            parameters=parameters,
            definition=snapshot,
            definition_hash=binder.hash_snapshot(snapshot),
        )

    def execute(self, sql, **params):
        with self.engine.begin() as conn:
            return conn.execute(sa.text(sql), params)

    def artifact(self, artifact_id, owner, title, certification, entries=("a",)):
        self.execute(
            "INSERT INTO artifacts (id, share_id, owner_user_id, title, status, created_at, updated_at) "
            "VALUES (:id, :id, :owner, :title, 'final', now(), now())",
            id=artifact_id,
            owner=owner,
            title=title,
        )
        for name in entries:
            self.execute(
                "INSERT INTO artifact_certified_query_usage "
                "(artifact_id, query_name, certified_query_id, certification_id) VALUES (:a, :n, :q, :c)",
                a=artifact_id,
                n=name,
                q=self.query["id"],
                c=certification["id"],
            )

    def webhook(self, artifact_id, events):
        return self.webhooks.create(
            artifact_id, url="https://receiver.example.com/h", signing_key="k", events=events, created_by="admin1"
        )

    def run(self, certification):
        from app.worker.kinds_certified_query_notices import run_certified_query_recertified

        return run_certified_query_recertified({"certification_id": certification["id"]})

    def rows(self, sql, **params):
        with self.engine.connect() as conn:
            return [dict(r) for r in conn.execute(sa.text(sql), params).mappings()]

    def inbox(self, user_id):
        return self.rows(
            "SELECT * FROM notifications WHERE user_id = :u AND kind = :k ORDER BY created_at, id",
            u=user_id,
            k=notices.NOTIFICATION_KIND,
        )

    def jobs(self, kind):
        out = self.rows("SELECT payload_json FROM jobs WHERE kind = :k ORDER BY created_at, id", k=kind)
        payloads = [r["payload_json"] for r in out]
        return [json.loads(p) if isinstance(p, str) else p for p in payloads]

    def deliveries(self):
        return self.jobs("artifact-webhook-deliver")


@pytest.fixture
def env(cq_env, pg_engine, monkeypatch):
    toasts = []
    monkeypatch.setattr(
        "app.notifications.publish_notification", lambda user, payload, **kw: toasts.append((user, payload, kw))
    )
    return Env(pg_engine, toasts)


def _fail_inbox_for(monkeypatch, failing):
    from src.repositories.notifications_inbox_pg import NotificationsInboxPgRepository

    real = NotificationsInboxPgRepository.add_on

    def add_on(self, conn, *, user_id, **kw):
        if user_id in failing:
            raise RuntimeError("inbox unavailable")
        return real(self, conn, user_id=user_id, **kw)

    monkeypatch.setattr(NotificationsInboxPgRepository, "add_on", add_on)


def test_one_notice_per_owner_and_one_delivery_per_subscribed_webhook(env):
    first = env.certify()
    env.artifact("p1", "admin1", "Revenue", first, entries=("a", "b"))
    env.artifact("p2", "admin1", "Costs", first)
    env.artifact("p3", "analyst1", "Analyst plan", first)
    env.artifact("p4", "admin1", "Binned", first)
    env.execute("UPDATE artifacts SET status = 'trashed' WHERE id = 'p4'")
    hook = env.webhook("p1", ["certification", "read"])
    env.webhook("p2", ["version"])
    assert env.run(first) == {"status": "sent", "owners": 0}
    assert env.jobs(notices.JOB_KIND) == []

    env.change(SQL.replace("amount > $n", "amount >= $n"))
    again = env.certify()
    assert env.jobs(notices.JOB_KIND) == [{"certification_id": again["id"]}]
    assert env.run(again)["owners"] == 2
    assert env.run(again)["owners"] == 0

    (notice,) = env.inbox("admin1")
    assert notice["title"] == "Certified query big-values was certified again"
    assert notice["body"] == 'By Admin · Changed: SQL · Used in "Costs" and "Revenue"'
    assert (notice["url"], notice["target_type"], notice["target_id"]) == (
        "/artifacts",
        "certified_query",
        env.query["id"],
    )
    (other,) = env.inbox("analyst1")
    assert other["body"] == 'By Admin · Changed: SQL · Used in "Analyst plan"'
    assert other["url"] == "/artifacts/p3#pd-data"
    (delivery,) = env.deliveries()
    assert delivery["webhook_id"] == hook["id"]
    body = delivery["body"]
    assert set(body) == {"event", "artifact_id", "url", "kinds", "ts", "event_id"}
    assert (body["event"], body["artifact_id"], body["kinds"]) == ("artifact.changed", "p1", ["certification"])
    assert [(user, kw) for user, _, kw in env.toasts] == [
        ("admin1", {"inbox": False}),
        ("analyst1", {"inbox": False}),
    ]
    told = json.dumps([env.inbox("admin1"), env.inbox("analyst1"), env.deliveries()], default=str)
    assert "secret_total" not in told and "Secret query title" not in told and "subs" not in told


def test_a_deleted_notice_does_not_come_back(env):
    first = env.certify()
    env.artifact("p1", "admin1", "Revenue", first)
    env.webhook("p1", ["certification"])
    again = env.certify()
    env.run(again)
    assert env.inbox("admin1")[0]["body"].startswith("By Admin · Same definition, checked again")
    env.execute("DELETE FROM notifications")
    env.run(again)
    assert env.inbox("admin1") == []
    assert len(env.deliveries()) == 1


def test_a_retry_sends_only_to_the_owner_that_failed(env, monkeypatch):
    first = env.certify()
    env.artifact("p1", "admin1", "Revenue", first)
    env.artifact("p2", "analyst1", "Costs", first)
    env.webhook("p1", ["certification"])
    env.webhook("p2", ["certification"])
    again = env.certify()
    failing = {"analyst1"}
    _fail_inbox_for(monkeypatch, failing)
    with pytest.raises(RuntimeError, match="1 owners failed, 1 sent"):
        env.run(again)
    assert [d["body"]["artifact_id"] for d in env.deliveries()] == ["p1"]
    failing.clear()
    env.run(again)
    assert len(env.inbox("admin1")) == len(env.inbox("analyst1")) == 1
    assert sorted(d["body"]["artifact_id"] for d in env.deliveries()) == ["p1", "p2"]


def test_a_transfer_between_attempts_neither_repeats_nor_loses_a_delivery(env, monkeypatch):
    first = env.certify()
    env.artifact("p1", "admin1", "Revenue", first)
    env.artifact("p2", "analyst1", "Costs", first)
    for artifact_id in ("p1", "p2"):
        env.webhook(artifact_id, ["certification"])
    again = env.certify()
    failing = {"analyst1"}
    _fail_inbox_for(monkeypatch, failing)
    with pytest.raises(RuntimeError):
        env.run(again)
    env.execute("UPDATE artifacts SET owner_user_id = 'analyst1' WHERE id = 'p1'")
    env.execute("UPDATE artifacts SET owner_user_id = 'admin1' WHERE id = 'p2'")
    env.run(again)
    assert len(env.inbox("admin1")) == 1 and env.inbox("analyst1") == []
    assert sorted(d["body"]["artifact_id"] for d in env.deliveries()) == ["p1", "p2"]


def test_a_transfer_during_the_run_is_retried_for_the_new_owner(env, monkeypatch):
    env.execute("INSERT INTO users (id, email, name, active) VALUES ('a0', 'a0@test.com', 'First', TRUE)")
    first = env.certify()
    env.artifact("p1", "admin1", "Revenue", first)
    env.artifact("p2", "analyst1", "Costs", first)
    hook = env.webhook("p2", ["certification"])
    again = env.certify()
    real = notices._send_owner

    def transfer_first(repo, certification, owner, certifier):
        if owner == "analyst1":
            env.execute("UPDATE artifacts SET owner_user_id = 'a0' WHERE id = 'p2'")
        return real(repo, certification, owner, certifier)

    with monkeypatch.context() as during:
        during.setattr(notices, "_send_owner", transfer_first)
        with pytest.raises(RuntimeError, match="still unsent, 1 owners sent"):
            env.run(again)
    assert env.deliveries() == []
    assert env.run(again)["owners"] == 1
    assert len(env.inbox("admin1")) == 1 and env.inbox("analyst1") == []
    (notice,) = env.inbox("a0")
    assert notice["url"] == "/artifacts/p2#pd-data"
    assert [d["webhook_id"] for d in env.deliveries()] == [hook["id"]]


def test_revoking_before_the_job_still_sends_and_names_the_parts(env):
    first = env.certify()
    env.artifact("p1", "admin1", "Revenue", first)
    env.change(parameters=[{"name": "n", "type": "int", "min": 5}])
    again = env.certify(owner="analyst1")
    env.repo.revoke_active(env.query["id"], "admin1", "wrong")
    env.run(again)
    assert env.inbox("admin1")[0]["body"] == 'By Admin · Changed: parameters, query owner · Used in "Revenue"'


def test_notices_held_while_governance_is_off_go_out_with_the_next_one(env, monkeypatch):
    first = env.certify()
    env.artifact("p1", "admin1", "Revenue", first)
    held = env.certify()
    with monkeypatch.context() as off:
        off.setattr("app.instance_config.get_metric_governance_enabled", lambda: False)
        assert env.run(held)["reason"] == "feature_disabled"
    assert env.inbox("admin1") == []
    newest = env.certify()
    assert env.run(newest)["owners"] == 2
    assert {n["event_key"].split(":")[1] for n in env.inbox("admin1")} == {held["id"], newest["id"]}


def test_a_held_event_keeps_its_time_and_skips_later_webhooks(env):
    first = env.certify()
    env.artifact("p1", "admin1", "Revenue", first)
    early = env.webhook("p1", ["certification"])
    held = env.certify()
    env.webhook("p1", ["certification"])
    env.run(held)
    (delivery,) = env.deliveries()
    assert delivery["webhook_id"] == early["id"]
    assert delivery["body"]["ts"] == env.repo.get_certification(held["id"])["certified_at"].astimezone(UTC).isoformat()


def test_a_queued_delivery_waits_while_governance_is_off(env, monkeypatch):
    from app.worker.kinds import _run_artifact_webhook_deliver
    from app.worker.registry import Deferred

    first = env.certify()
    env.artifact("p1", "admin1", "Revenue", first)
    hook = env.webhook("p1", ["certification"])
    env.run(env.certify())
    (delivery,) = env.deliveries()
    posts = []
    monkeypatch.setattr("app.chat.webhook_delivery.validate_and_resolve", lambda url: "203.0.113.9")
    monkeypatch.setattr("app.chat.webhook_delivery._post_to_pinned_ip", lambda *args: posts.append(args) or True)
    with monkeypatch.context() as off:
        off.setattr("app.instance_config.get_metric_governance_enabled", lambda: False)
        assert isinstance(_run_artifact_webhook_deliver(delivery), Deferred)
    assert posts == [] and env.webhooks.get(hook["id"])["failures"] == 0
    assert _run_artifact_webhook_deliver(delivery) is None
    assert posts[0][3]["kinds"] == ["certification"]


def test_a_failed_certify_leaves_no_notice(env, monkeypatch):
    from src.repositories.certified_queries_pg import DefinitionChanged

    first = env.certify()
    env.artifact("p1", "admin1", "Revenue", first)
    with pytest.raises(DefinitionChanged):
        env.certify(expected_hash="0" * 64)

    def broken(*args, **kwargs):
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr("src.repositories.jobs_pg.insert_job_row", broken)
    with pytest.raises(RuntimeError):
        env.certify()
    assert [r["id"] for r in env.rows("SELECT id FROM certified_query_certifications")] == [first["id"]]
    assert env.rows("SELECT 1 FROM certified_query_recertification_notices") == []


def test_certify_does_not_wait_for_a_locked_artifact(env):
    first = env.certify()
    env.artifact("p1", "admin1", "Revenue", first)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with env.engine.begin() as conn:
            conn.execute(sa.text("SELECT 1 FROM artifacts WHERE id = 'p1' FOR UPDATE"))
            assert pool.submit(env.certify).result(timeout=20)["id"] != first["id"]
    assert len(env.rows("SELECT 1 FROM certified_query_recertification_notices")) == 1


def test_a_purged_artifact_is_settled_and_an_inactive_owner_gets_no_toast(env):
    first = env.certify()
    env.artifact("p1", "admin1", "Revenue", first)
    env.artifact("p2", "analyst1", "x" * 200, first)
    again = env.certify()
    env.execute("DELETE FROM artifacts WHERE id = 'p1'")
    env.execute("UPDATE users SET active = FALSE WHERE id = 'analyst1'")
    env.run(again)
    assert env.toasts == []
    assert len(env.inbox("analyst1")) == 1
    assert env.rows("SELECT 1 FROM certified_query_recertification_notices WHERE notified_at IS NULL") == []


def test_only_a_fully_locked_artifact_is_marked_locked(env):
    first = env.certify()
    env.artifact("p1", "admin1", "Both", first, entries=("a", "b"))
    env.artifact("p2", "admin1", "One of two", first, entries=("a", "b"))
    for artifact_id, name in (("p1", "a"), ("p1", "b"), ("p2", "a")):
        env.execute(
            "INSERT INTO artifact_certified_locks (artifact_id, query_name, certified_query_id, certification_id, "
            "definition_hash, sql, parameters, inputs) VALUES (:a, :n, :q, :c, 'h', 'x', '[]', '[]')",
            a=artifact_id,
            n=name,
            q=env.query["id"],
            c=first["id"],
        )
    env.run(env.certify())
    (notice,) = env.inbox("admin1")
    assert notice["body"].endswith('Used in "Both" (locked) and "One of two"')


def test_a_long_artifact_list_fits_the_inbox():
    artifacts = [{"title": f"{i} " + "t" * 100} for i in range(30)]
    body = notices.notice_body({"name": "N" * 300}, "Same definition, checked again", artifacts)
    assert len(body) <= 500 and body.endswith(" more")


def test_the_ordinary_change_fan_out_never_sends_certification(env):
    from src.artifacts.service import ArtifactsService
    from src.repositories import artifacts_repo

    first = env.certify()
    env.artifact("p1", "admin1", "Revenue", first)
    env.webhook("p1", ["certification"])
    service = ArtifactsService(repo=artifacts_repo(), comments_repo=None, store=None, limits={}, config={})
    service.notify_changed("p1", "certification")
    assert env.deliveries() == []
