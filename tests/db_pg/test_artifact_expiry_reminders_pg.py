"""Expiry reminders — the scan and delivery of ``artifacts-expiry-reminders``
(spec 2026-09-26 §1 "Scheduling and delivery").

PG-side by necessity: ``artifact_expiry_notices`` is Postgres-only (A3). The
scan and the delivery run against the real repository; every outbound
channel (email, Telegram/Slack, the webhook job queue, the agent job queue)
is a fake, so a test sees exactly what would have been sent.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifact_reminders_telemetry_pg import _upgrade

DEADLINE = datetime(2099, 10, 10, tzinfo=UTC)


@pytest.fixture
def repo(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        for uid, email, active in (
            ("owner", "owner@example.com", True),
            ("ed1", "ed1@example.com", True),
            ("ed2", "ed2@example.com", True),
            ("reader", "reader@example.com", True),
            ("gone", "gone@example.com", False),
        ):
            conn.execute(
                sa.text("INSERT INTO users (id, email, name, active, created_at) VALUES (:id, :e, :n, :a, now())"),
                {"id": uid, "e": email, "n": uid.title(), "a": active},
            )
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, status, expires_at, created_at, updated_at) "
                "VALUES ('p1', 's1', 'owner', :t, 'final', :exp, now(), now())"
            ),
            {"t": "Q3 <plan>", "exp": DEADLINE},
        )

    from src.repositories.artifacts_pg import ArtifactsPgRepository

    return ArtifactsPgRepository(pg_engine)


class _FakeWebhooks:
    def __init__(self, rows: list[dict] | None = None) -> None:
        self.rows = rows or []

    def list(self, artifact_id: str) -> list[dict]:
        return [dict(r) for r in self.rows if r["artifact_id"] == artifact_id]


class _FakeJobs:
    def __init__(self) -> None:
        self.enqueued: list[tuple[str, dict, str | None]] = []

    def enqueue(self, kind: str, payload: dict, idempotency_key: str | None = None, **_kw) -> dict:
        self.enqueued.append((kind, payload, idempotency_key))
        return {"id": f"job_{len(self.enqueued)}", "deduped": False}

    def list_by_idempotency_prefix(self, prefix: str) -> list[dict]:
        return [
            {"id": f"job_{i + 1}", "idempotency_key": k, "created_at": ""}
            for i, (_kind, _p, k) in enumerate(self.enqueued)
            if k and k.startswith(prefix)
        ]


@pytest.fixture
def svc(repo):
    from src.artifacts.service import ArtifactsService

    service = ArtifactsService(
        repo=repo,
        comments_repo=None,
        store=None,
        limits={},
        config={"host": "hub.example.com", "expiry_reminders_default_days": 14, "expiry_reminders_enforce": False},
    )
    service._webhooks = _FakeWebhooks()
    return service


@pytest.fixture
def sent(monkeypatch):
    """Capture every outbound message; the jobs queue is a fake. SMTP is
    "configured" for these tests (``smtp_configured()`` is a real env-var
    check, not mocked) — the not-configured case has its own test below."""
    monkeypatch.setenv("SMTP_HOST", "smtp.test.invalid")
    out: dict[str, list] = {"email": [], "telegram": [], "slack": []}
    jobs = _FakeJobs()
    out["jobs"] = jobs

    def _smtp(to, subject, text, html):
        out["email"].append({"to": to, "subject": subject, "text": text, "html": html})

    def _telegram(user_id, text):
        out["telegram"].append((user_id, text))
        return True

    def _slack(user_id, text):
        out["slack"].append((user_id, text))
        return True

    monkeypatch.setattr("app.auth._common.send_smtp_email", _smtp)
    monkeypatch.setattr("app.artifacts.watch_delivery.send_telegram", _telegram)
    monkeypatch.setattr("app.artifacts.watch_delivery.send_slack", _slack)
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: jobs)
    monkeypatch.setattr("app.artifacts.headers.main_origin", lambda: "https://agnes.example.com")
    return out


def _notices(repo) -> list[dict]:
    with repo.engine.connect() as conn:
        return [
            dict(r) for r in conn.execute(sa.text("SELECT * FROM artifact_expiry_notices ORDER BY phase")).mappings()
        ]


def _run(repo, svc, now):
    from app.worker.kinds_artifact_expiry import deliver_pending, scan

    claimed = scan(repo, svc, now=now)
    return claimed, deliver_pending(repo, svc, now=now)


# -- phase boundaries ------------------------------------------------------


def test_before_the_window_nothing_is_claimed(repo, svc, sent):
    claimed, _ = _run(repo, svc, DEADLINE - timedelta(days=14, seconds=1))
    assert claimed == 0
    assert _notices(repo) == []
    assert sent["email"] == []


def test_inside_the_window_claims_and_sends_expiring(repo, svc, sent):
    claimed, result = _run(repo, svc, DEADLINE - timedelta(days=14))
    assert claimed == 1
    (notice,) = _notices(repo)
    assert notice["phase"] == "expiring" and notice["delivered_at"] is not None and notice["last_error"] is None
    assert result["delivered"] == 1
    (mail,) = sent["email"]
    assert mail["to"] == "owner@example.com"
    assert mail["subject"] == "“Q3 <plan>” expires in 13 days"
    assert "https://agnes.example.com/artifacts/p1#lifecycle" in mail["text"]
    assert "Expires Fri 9 Oct 2099" in mail["text"]
    assert "Q3 &lt;plan&gt;" in mail["html"] and "<plan>" not in mail["html"]
    assert ">Change expiry date</a>" in mail["html"]
    assert sent["telegram"] == [
        ("owner", "“Q3 <plan>” expires on 2099-10-09\nReview expiry: https://agnes.example.com/artifacts/p1#lifecycle")
    ]


def test_last_day_is_still_expiring(repo, svc, sent):
    _run(repo, svc, DEADLINE - timedelta(seconds=1))
    assert [n["phase"] for n in _notices(repo)] == ["expiring"]


def test_past_the_deadline_after_downtime_sends_only_expired(repo, svc, sent):
    _run(repo, svc, DEADLINE + timedelta(days=3))
    assert [n["phase"] for n in _notices(repo)] == ["expired"]
    (mail,) = sent["email"]
    assert mail["subject"] == "“Q3 <plan>” expired"
    assert "Expired Fri 9 Oct 2099" in mail["text"]


def test_exactly_once_across_runs(repo, svc, sent):
    now = DEADLINE - timedelta(days=2)
    _run(repo, svc, now)
    _run(repo, svc, now + timedelta(minutes=15))
    assert len(_notices(repo)) == 1
    assert len(sent["email"]) == 1
    # Then the deadline passes: one more (the expired phase), once.
    _run(repo, svc, DEADLINE + timedelta(minutes=1))
    _run(repo, svc, DEADLINE + timedelta(minutes=16))
    assert [n["phase"] for n in _notices(repo)] == ["expired", "expiring"]
    assert len(sent["email"]) == 2


def test_revision_change_drops_the_pending_notice(repo, svc, sent):
    from app.worker.kinds_artifact_expiry import deliver_pending, scan

    now = DEADLINE - timedelta(days=2)
    assert scan(repo, svc, now=now) == 1
    with repo.engine.begin() as conn:
        repo.bump_expiry_revision(conn, "p1")
    result = deliver_pending(repo, svc, now=now)
    (notice,) = _notices(repo)
    assert notice["delivered_at"] is not None and notice["last_error"] == "stale"
    assert result == {"delivered": 0, "stale": 1, "skipped": 0}
    assert sent["email"] == []


def test_not_final_or_reminder_off_drops_the_notice(repo, svc, sent):
    from app.worker.kinds_artifact_expiry import deliver_pending, scan

    now = DEADLINE - timedelta(days=2)
    scan(repo, svc, now=now)
    repo.update_settings("p1", expiry_reminder_days=0)
    assert deliver_pending(repo, svc, now=now)["stale"] == 1
    assert sent["email"] == []


def test_reminder_off_claims_nothing(repo, svc, sent):
    repo.update_settings("p1", expiry_reminder_days=0)
    claimed, _ = _run(repo, svc, DEADLINE + timedelta(days=1))
    assert claimed == 0


def test_explicit_days_and_enforced_default(repo, svc, sent):
    repo.update_settings("p1", expiry_reminder_days=3)
    claimed, _ = _run(repo, svc, DEADLINE - timedelta(days=5))
    assert claimed == 0
    svc.config["expiry_reminders_enforce"] = True  # the instance default (14) wins
    claimed, _ = _run(repo, svc, DEADLINE - timedelta(days=5))
    assert claimed == 1


# -- recipients ------------------------------------------------------------


def test_editors_are_reminded_only_when_asked(repo, svc, sent):
    with repo.engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO user_groups (id, name, created_at) VALUES ('g1', 'Editors', now())"))
        for uid in ("ed2", "gone", "owner"):
            conn.execute(
                sa.text(
                    "INSERT INTO user_group_members (user_id, group_id, source, added_by) "
                    "VALUES (:u, 'g1', 'admin', 'test')"
                ),
                {"u": uid},
            )
        conn.execute(
            sa.text("INSERT INTO artifact_grants (artifact_id, group_id, level) VALUES ('p1', 'g1', 'manage')")
        )
        for uid, level in (("ed1", "manage"), ("reader", "read")):
            conn.execute(
                sa.text("INSERT INTO artifact_user_grants (artifact_id, user_id, level) VALUES ('p1', :u, :l)"),
                {"u": uid, "l": level},
            )
    assert [u["id"] for u in repo.expiry_reminder_recipients("p1", include_editors=False)] == ["owner"]
    repo.update_settings("p1", expiry_remind_editors=True)
    _run(repo, svc, DEADLINE - timedelta(days=1))
    # Owner once (also a group member), direct and group Editors, never a
    # reader or an inactive member.
    assert sorted(m["to"] for m in sent["email"]) == ["ed1@example.com", "ed2@example.com", "owner@example.com"]


# -- channels --------------------------------------------------------------


def test_a_failed_channel_does_not_block_the_others(repo, svc, sent, monkeypatch):
    def _boom(*_a, **_kw):
        raise RuntimeError("smtp down")

    monkeypatch.setattr("app.auth._common.send_smtp_email", _boom)
    _, result = _run(repo, svc, DEADLINE - timedelta(days=1))
    assert result["delivered"] == 1
    assert sent["telegram"] and sent["telegram"][0][0] == "owner"


def test_telegram_unlinked_falls_back_to_slack(repo, svc, sent, monkeypatch):
    monkeypatch.setattr("app.artifacts.watch_delivery.send_telegram", lambda _u, _t: False)
    _run(repo, svc, DEADLINE - timedelta(days=1))
    assert [u for u, _t in sent["slack"]] == ["owner"]


def test_webhooks_subscribed_to_expiry_get_the_expiry_kind(repo, svc, sent):
    svc._webhooks = _FakeWebhooks(
        [
            {"id": "awh_1", "artifact_id": "p1", "events": ["expiry"], "active": True},
            {"id": "awh_2", "artifact_id": "p1", "events": ["version", "comment"], "active": True},
            {"id": "awh_3", "artifact_id": "p1", "events": ["expiry"], "active": False},
        ]
    )
    _run(repo, svc, DEADLINE + timedelta(hours=1))
    hooks = [(k, p) for k, p, _key in sent["jobs"].enqueued if k == "artifact-webhook-deliver"]
    assert len(hooks) == 1
    _kind, payload = hooks[0]
    body = payload["body"]
    assert payload["webhook_id"] == "awh_1"
    assert body["event"] == "artifact.changed" and body["artifact_id"] == "p1"
    assert body["kinds"] == ["expiry.expired"]
    assert body["expires_at"] == DEADLINE.isoformat()
    assert body["expiry_revision"] == 0
    assert body["url"] == "https://hub.example.com/p/s1"
    assert body["event_id"].startswith("evt_")


def test_one_failed_webhook_enqueue_does_not_skip_the_rest(repo, svc, sent, monkeypatch):
    """Devin 4113437137: an exception enqueueing the 2nd of 3 webhooks must
    not drop the 3rd, and the notice records the incomplete fan-out."""
    svc._webhooks = _FakeWebhooks(
        [
            {"id": "awh_1", "artifact_id": "p1", "events": ["expiry"], "active": True},
            {"id": "awh_2", "artifact_id": "p1", "events": ["expiry"], "active": True},
            {"id": "awh_3", "artifact_id": "p1", "events": ["expiry"], "active": True},
        ]
    )
    jobs = sent["jobs"]
    real_enqueue = jobs.enqueue

    def _flaky_enqueue(kind, payload, idempotency_key=None, **kw):
        if kind == "artifact-webhook-deliver" and payload.get("webhook_id") == "awh_2":
            raise RuntimeError("enqueue boom")
        return real_enqueue(kind, payload, idempotency_key, **kw)

    monkeypatch.setattr(jobs, "enqueue", _flaky_enqueue)
    _, result = _run(repo, svc, DEADLINE + timedelta(hours=1))
    assert result["delivered"] == 1
    hook_ids = [p["webhook_id"] for k, p, _key in jobs.enqueued if k == "artifact-webhook-deliver"]
    assert hook_ids == ["awh_1", "awh_3"]
    (notice,) = _notices(repo)
    assert notice["last_error"] == "failed: webhooks"


@pytest.fixture
def agent_env(monkeypatch):
    state = {"runnable": True}

    monkeypatch.setattr("src.artifacts.watches.agent_profiles_enabled", lambda: True)
    monkeypatch.setattr("src.artifacts.watches.agent_runs_available", lambda: True)
    monkeypatch.setattr("app.auth.access.can_access", lambda *_a, **_kw: True)
    monkeypatch.setattr(
        "src.artifacts.watches.runnable_agent",
        lambda user_id, ref: (
            {"id": ref, "slug": "helper", "owner_user_id": user_id}
            if state["runnable"] and user_id == "owner"
            else None
        ),
    )

    def _create_legacy_job(payload, *, run, idempotency_key=None, **_kw):
        from src.repositories import jobs_repo

        return jobs_repo().enqueue("agent_response", payload, idempotency_key=idempotency_key)

    monkeypatch.setattr("app.chat.agent_jobs.create_legacy_job", _create_legacy_job)
    return state


def test_chosen_agent_runs_as_the_owner(repo, svc, sent, agent_env):
    repo.update_settings("p1", expiry_reminder_agent_id="agt_1")
    _run(repo, svc, DEADLINE - timedelta(days=1))
    runs = [(p, key) for k, p, key in sent["jobs"].enqueued if k == "agent_response"]
    assert len(runs) == 1
    payload, key = runs[0]
    assert payload["owner_user_id"] == "owner" and payload["agent_id"] == "agt_1"
    assert payload["metadata"]["trigger"] == "artifact_expiry"
    assert "expires on 2099-10-09" in payload["prompt"]
    assert key and key.startswith("artifact-expiry:")


def test_agent_the_owner_may_no_longer_run_is_skipped(repo, svc, sent, agent_env):
    repo.update_settings("p1", expiry_reminder_agent_id="agt_1")
    agent_env["runnable"] = False
    _, result = _run(repo, svc, DEADLINE - timedelta(days=1))
    assert [k for k, _p, _key in sent["jobs"].enqueued if k == "agent_response"] == []
    # The other channels still went out.
    assert result["delivered"] == 1 and len(sent["email"]) == 1
    (notice,) = _notices(repo)
    assert "agent" in (notice["last_error"] or "")


def test_agents_turned_off_on_the_instance_is_not_a_failure(repo, svc, sent, agent_env, monkeypatch):
    # Agent profiles / chat off = the channel is deliberately absent here
    # (WatchDeliveryError(skip=True)); the notice must not read as failed.
    monkeypatch.setattr("src.artifacts.watches.agent_profiles_enabled", lambda: False)
    repo.update_settings("p1", expiry_reminder_agent_id="agt_1")
    _, result = _run(repo, svc, DEADLINE - timedelta(days=1))
    assert result["delivered"] == 1
    assert [k for k, _p, _key in sent["jobs"].enqueued if k == "agent_response"] == []
    (notice,) = _notices(repo)
    assert notice["last_error"] is None


def test_no_agent_chosen_starts_no_run(repo, svc, sent, agent_env):
    _run(repo, svc, DEADLINE - timedelta(days=1))
    assert [k for k, _p, _key in sent["jobs"].enqueued if k == "agent_response"] == []


# -- fix round 1: at-most-once, recorded failures, bounded scan --------------


def test_overlapping_deliveries_send_each_notice_once(repo, svc, sent):
    from app.worker.kinds_artifact_expiry import deliver_one, scan

    now = DEADLINE - timedelta(days=1)
    scan(repo, svc, now=now)
    pending = repo.pending_expiry_notices(limit=10)
    # Two runs that both read the same pending rows before either sends.
    for notice in pending:
        deliver_one(repo, svc, notice, now=now)
    for notice in pending:
        assert deliver_one(repo, svc, notice, now=now) == "skipped"
    assert len(sent["email"]) == 1 and len(sent["telegram"]) == 1


def test_parallel_threads_send_once(repo, svc, sent):
    import threading

    from app.worker.kinds_artifact_expiry import deliver_one, scan

    now = DEADLINE - timedelta(days=1)
    scan(repo, svc, now=now)
    (notice,) = repo.pending_expiry_notices(limit=10)
    barrier = threading.Barrier(4)

    def _go():
        barrier.wait()
        deliver_one(repo, svc, notice, now=now)

    threads = [threading.Thread(target=_go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(sent["email"]) == 1


def test_failed_email_and_chat_are_recorded(repo, svc, sent, monkeypatch):
    monkeypatch.setattr("app.auth._common.send_smtp_email", lambda *_a: (_ for _ in ()).throw(RuntimeError("x")))
    monkeypatch.setattr("app.artifacts.watch_delivery.send_telegram", lambda _u, _t: False)
    monkeypatch.setattr("app.artifacts.watch_delivery.send_slack", lambda _u, _t: False)
    monkeypatch.setattr("src.artifacts.share_notify._chat_linked", lambda _u: True)
    _run(repo, svc, DEADLINE - timedelta(days=1))
    (notice,) = _notices(repo)
    assert notice["delivered_at"] is not None
    assert "email" in notice["last_error"] and "chat" in notice["last_error"]


def test_smtp_not_configured_is_not_a_failure(repo, svc, sent, monkeypatch):
    """SMTP simply not being set up on this instance must not be recorded
    as ``failed: email`` — only a configured relay whose send fails does."""
    monkeypatch.delenv("SMTP_HOST", raising=False)

    def _fail_if_called(*_a, **_k):
        raise AssertionError("send_smtp_email must not be called when SMTP isn't configured")

    monkeypatch.setattr("app.auth._common.send_smtp_email", _fail_if_called)
    _run(repo, svc, DEADLINE - timedelta(days=1))
    (notice,) = _notices(repo)
    assert notice["delivered_at"] is not None
    assert sent["email"] == []
    assert notice["last_error"] is None or "email" not in notice["last_error"]


def test_unlinked_chat_is_not_a_failure(repo, svc, sent, monkeypatch):
    monkeypatch.setattr("app.artifacts.watch_delivery.send_telegram", lambda _u, _t: False)
    monkeypatch.setattr("app.artifacts.watch_delivery.send_slack", lambda _u, _t: False)
    monkeypatch.setattr("src.artifacts.share_notify._chat_linked", lambda _u: False)
    _run(repo, svc, DEADLINE - timedelta(days=1))
    (notice,) = _notices(repo)
    assert notice["last_error"] is None


def test_title_whitespace_is_collapsed(repo, svc, sent):
    with repo.engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET title = :t WHERE id = 'p1'"), {"t": "Q3\n\n  plan\tfinal"})
    _run(repo, svc, DEADLINE - timedelta(days=1))
    (mail,) = sent["email"]
    assert mail["subject"] == "“Q3 plan final” expires today"
    assert sent["telegram"][0][1].startswith("“Q3 plan final” expires on")


def test_candidates_skip_reminder_off_unless_enforced(repo):
    horizon = DEADLINE + timedelta(days=400)
    assert [r["id"] for r in repo.expiry_reminder_candidates(horizon=horizon, enforced=False)] == ["p1"]
    repo.update_settings("p1", expiry_reminder_days=0)
    assert repo.expiry_reminder_candidates(horizon=horizon, enforced=False) == []
    assert [r["id"] for r in repo.expiry_reminder_candidates(horizon=horizon, enforced=True)] == ["p1"]


def test_candidates_skip_an_already_expired_and_reminded_artifact(repo, svc, sent):
    _run(repo, svc, DEADLINE + timedelta(days=1))
    assert repo.expiry_reminder_candidates(horizon=DEADLINE + timedelta(days=400), enforced=False) == []


# -- usage telemetry: one lifecycle event per delivered phase (spec §2) ------


def test_each_delivered_phase_emits_one_lifecycle_event(repo, svc, sent, monkeypatch):
    from app.worker.kinds_artifact_expiry import deliver_pending, scan

    emitted: list[tuple] = []
    monkeypatch.setattr(
        "src.artifacts.usage_telemetry.emit",
        lambda name, artifact, **kw: emitted.append((name, artifact["id"], kw.get("attributes"))),
    )
    _run(repo, svc, DEADLINE - timedelta(days=2))
    _run(repo, svc, DEADLINE + timedelta(minutes=1))
    assert emitted == [
        ("agnes.artifact.lifecycle", "p1", {"agnes.lifecycle.action": "expiry.expiring"}),
        ("agnes.artifact.lifecycle", "p1", {"agnes.lifecycle.action": "expiry.expired"}),
    ]
    # A stale (dropped) notice is not an expiry event.
    with repo.engine.begin() as conn:
        repo.bump_expiry_revision(conn, "p1")
    scan(repo, svc, now=DEADLINE + timedelta(minutes=2))
    with repo.engine.begin() as conn:
        repo.bump_expiry_revision(conn, "p1")
    deliver_pending(repo, svc, now=DEADLINE + timedelta(minutes=2))
    assert len(emitted) == 2


# -- review round 1 (PR #2972) -----------------------------------------------


def _add_editors(repo, *uids):
    with repo.engine.begin() as conn:
        for uid in uids:
            conn.execute(
                sa.text("INSERT INTO artifact_user_grants (artifact_id, user_id, level) VALUES ('p1', :u, 'manage')"),
                {"u": uid},
            )
    repo.update_settings("p1", expiry_remind_editors=True)


def test_one_failed_email_still_emails_every_later_recipient(repo, svc, sent, monkeypatch):
    """Devin 4112546153: a failed send to one recipient must not stop the
    email to the recipients after them; the notice records ``email``."""
    _add_editors(repo, "ed1", "ed2")
    tried: list[str] = []

    def _smtp(to, subject, text, html):
        tried.append(to)
        if to == "owner@example.com":  # the first recipient
            raise RuntimeError("mailbox full")
        sent["email"].append({"to": to})

    monkeypatch.setattr("app.auth._common.send_smtp_email", _smtp)
    _run(repo, svc, DEADLINE - timedelta(days=1))
    assert sorted(tried) == ["ed1@example.com", "ed2@example.com", "owner@example.com"]
    assert sorted(m["to"] for m in sent["email"]) == ["ed1@example.com", "ed2@example.com"]
    assert sorted(u for u, _ in sent["telegram"]) == ["ed1", "ed2", "owner"]
    (notice,) = _notices(repo)
    assert "email" in notice["last_error"] and "chat" not in notice["last_error"]


def test_a_raising_email_transport_still_reaches_every_recipient(repo, svc, sent, monkeypatch):
    """Same rule when the transport itself raises instead of returning
    ``False``: the loop must not abort on the first recipient."""
    _add_editors(repo, "ed1", "ed2")
    tried: list[str] = []

    def _send(user, subject, text, html):
        tried.append(user["id"])
        if user["id"] == "owner":
            raise RuntimeError("transport bug")
        return True

    monkeypatch.setattr("src.artifacts.share_notify.send_user_email", _send)
    _run(repo, svc, DEADLINE - timedelta(days=1))
    assert sorted(tried) == ["ed1", "ed2", "owner"]
    assert sorted(u for u, _ in sent["telegram"]) == ["ed1", "ed2", "owner"]
    (notice,) = _notices(repo)
    assert notice["last_error"] == "failed: email"


def test_default_lead_time_change_does_not_drop_a_queued_expiring_notice(repo, svc, sent):
    """Devin 4112546275: an admin shortening the instance default after the
    ``expiring`` notice was claimed must not silently drop it — the revision
    did not move, so no replacement would ever be claimed."""
    from app.worker.kinds_artifact_expiry import deliver_pending, scan

    now = DEADLINE - timedelta(days=10)
    assert scan(repo, svc, now=now) == 1  # inside the 14-day default window
    svc.config["expiry_reminders_default_days"] = 3  # now outside it
    assert deliver_pending(repo, svc, now=now) == {"delivered": 1, "stale": 0, "skipped": 0}
    assert sent["email"]


def test_an_expiring_notice_past_its_deadline_is_still_stale(repo, svc, sent):
    from app.worker.kinds_artifact_expiry import deliver_pending, scan

    scan(repo, svc, now=DEADLINE - timedelta(days=1))
    assert deliver_pending(repo, svc, now=DEADLINE + timedelta(minutes=1))["stale"] == 1
    assert sent["email"] == []


# -- Devin review round 2: a queued expiry webhook re-checks the artifact ----


class _FakeArtifactWebhooksRepo:
    def get(self, webhook_id: str) -> dict:
        return {"id": webhook_id, "url": "https://hook.example.com/x", "signing_key": "k", "active": True}

    def record_success(self, _webhook_id: str) -> None:
        pass

    def record_failure(self, _webhook_id: str) -> int:
        return 1


@pytest.fixture
def queued_expiry_hook(repo, svc, sent, monkeypatch):
    """One ``expiry.expiring`` webhook job queued by a real tick, plus a
    worker wired to a fake transport that records what it would POST."""
    svc._webhooks = _FakeWebhooks([{"id": "awh_1", "artifact_id": "p1", "events": ["expiry"], "active": True}])
    _run(repo, svc, DEADLINE - timedelta(days=1))
    (payload,) = [p for k, p, _key in sent["jobs"].enqueued if k == "artifact-webhook-deliver"]
    posted: list[dict] = []
    monkeypatch.setattr("src.repositories.artifact_webhooks_repo", lambda: _FakeArtifactWebhooksRepo())
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    monkeypatch.setattr("app.chat.webhook_delivery.validate_and_resolve", lambda _url: "93.184.216.34")
    monkeypatch.setattr(
        "app.chat.webhook_delivery._post_to_pinned_ip",
        lambda _u, _k, _ip, body, extra_headers=None: posted.append(body) or True,
    )
    return payload, posted


def test_expiry_webhook_job_carries_what_it_was_queued_for(queued_expiry_hook):
    payload, _posted = queued_expiry_hook
    notice_id = payload["expiry"].pop("notice_id")
    assert notice_id
    assert payload["expiry"] == {"artifact_id": "p1", "expiry_revision": 0, "phase": "expiring"}


def test_an_expiry_webhook_that_finally_fails_is_recorded_on_the_notice(repo, queued_expiry_hook, monkeypatch):
    """Devin 4113370381: enqueueing is not delivering. When the delivery
    job for an ``expiry.*`` kind is finally failed, ``webhook`` is appended
    to the notice's ``last_error`` (once, beside any other failed channel)."""
    from app.worker.kinds_artifact_expiry import record_webhook_delivery_failed

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    payload, _posted = queued_expiry_hook
    (notice,) = [n for n in _notices(repo) if n["id"] == payload["expiry"]["notice_id"]]
    assert notice["last_error"] is None
    job = {"kind": "artifact-webhook-deliver", "payload_json": payload}
    record_webhook_delivery_failed(job)
    record_webhook_delivery_failed(job)  # a second failed hook: not repeated
    (notice,) = [n for n in _notices(repo) if n["id"] == payload["expiry"]["notice_id"]]
    assert notice["last_error"] == "failed: webhook"
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_expiry_notices SET last_error = 'failed: email' WHERE id = :id"),
            {"id": notice["id"]},
        )
    record_webhook_delivery_failed(job)
    (notice,) = [n for n in _notices(repo) if n["id"] == payload["expiry"]["notice_id"]]
    assert notice["last_error"] == "failed: email,webhook"
    # Any other job kind, or a change webhook without a notice, is ignored.
    record_webhook_delivery_failed({"kind": "webhook-deliver", "payload_json": payload})
    record_webhook_delivery_failed({"kind": "artifact-webhook-deliver", "payload_json": {"webhook_id": "x"}})


def test_a_webhook_failure_recorded_before_the_tick_finishes_is_kept(repo):
    """The delivery job can fail before the tick records the notice's
    outcome; that outcome must not wipe the webhook failure."""
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_expiry_notices (id, artifact_id, expiry_revision, phase, last_error) "
                "VALUES ('n1', 'p1', 0, 'expiring', 'failed: webhook'), ('n2', 'p1', 0, 'expired', 'failed: webhook')"
            )
        )
        repo.mark_expiry_notice(conn, "n1", delivered=True, error=None)
        repo.mark_expiry_notice(conn, "n2", delivered=True, error="failed: chat")
    errors = {n["id"]: n["last_error"] for n in _notices(repo)}
    assert errors == {"n1": "failed: webhook", "n2": "failed: chat,webhook"}


def test_expiry_webhook_still_current_is_delivered(queued_expiry_hook):
    from app.worker.kinds import _run_artifact_webhook_deliver

    payload, posted = queued_expiry_hook
    _run_artifact_webhook_deliver(payload)
    assert [b["kinds"] for b in posted] == [["expiry.expiring"]]


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE artifacts SET expiry_revision = expiry_revision + 1",  # the expiry moved
        "UPDATE artifacts SET status = 'draft'",  # no longer final
        "UPDATE artifacts SET expiry_reminder_days = 0",  # reminders off
        "UPDATE artifacts SET expires_at = now() - interval '1 hour'",  # the deadline passed
    ],
)
def test_expiry_webhook_whose_settings_changed_since_is_dropped(repo, queued_expiry_hook, change):
    """Devin 4113011614: an ``expiry.*`` delivery queued before the artifact's
    expiry settings changed is dropped at delivery time, never sent."""
    from app.worker.kinds import _run_artifact_webhook_deliver

    payload, posted = queued_expiry_hook
    with repo.engine.begin() as conn:
        conn.execute(sa.text(change + " WHERE id = 'p1'"))
    _run_artifact_webhook_deliver(payload)
    assert posted == []


def test_a_queued_webhook_is_not_sent_once_the_owner_is_deactivated(repo, queued_expiry_hook, monkeypatch):
    from app.worker.kinds import _run_artifact_webhook_deliver
    from src.repositories.users_pg import UsersPgRepository

    payload, posted = queued_expiry_hook
    sendable = _FakeArtifactWebhooksRepo().get("awh_1")
    monkeypatch.setattr(_FakeArtifactWebhooksRepo, "get", lambda self, wid: {**sendable, "artifact_id": "p1"})
    monkeypatch.setattr("src.repositories.users_repo", lambda: UsersPgRepository(repo.engine))
    with repo.engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = false WHERE id = 'owner'"))
    _run_artifact_webhook_deliver(payload)
    assert posted == []


def test_each_recipient_gets_an_inbox_notice_even_when_email_fails(repo, svc, sent, monkeypatch):
    inbox: list[tuple[str, dict]] = []
    monkeypatch.setattr("app.notifications.publish_notification", lambda user, payload: inbox.append((user, payload)))

    def _boom(*a, **k):
        raise RuntimeError("smtp down")

    monkeypatch.setattr("app.auth._common.send_smtp_email", _boom)
    _run(repo, svc, DEADLINE - timedelta(days=14))
    (notice,) = _notices(repo)
    assert inbox == [
        (
            "owner",
            {
                "kind": "artifact_expiry",
                "title": "Q3 <plan>",
                "body": "Expires in 13 days · Oct 9",
                "url": "/artifacts/p1#lifecycle",
                "event_key": f"artifact_expiry:{notice['id']}",
                "target_type": "artifact",
                "target_id": "p1",
            },
        )
    ]


@pytest.fixture
def inbox(repo, monkeypatch):
    from src.repositories.notifications_inbox_pg import NotificationsInboxPgRepository

    box = NotificationsInboxPgRepository(repo.engine)
    monkeypatch.setattr("src.repositories.notifications_inbox_repo", lambda: box)
    return box


def _reminders(inbox) -> list[tuple[str, str | None]]:
    return [
        (row["body"], row["resolution"])
        for row in reversed(inbox.list_for_user("owner"))
        if row["kind"] == "artifact_expiry"
    ]


def test_the_expired_reminder_replaces_the_expiring_one_in_needs_you(repo, svc, sent, inbox):
    _run(repo, svc, DEADLINE - timedelta(days=2))
    _run(repo, svc, DEADLINE + timedelta(minutes=1))
    assert _reminders(inbox) == [
        ("Expires tomorrow · Oct 9", "Replaced by a newer reminder"),
        ("Expired · Oct 9", None),
    ]


def test_changing_the_expiry_date_marks_the_reminder_handled(repo, svc, sent, inbox):
    _run(repo, svc, DEADLINE - timedelta(days=2))
    svc._write_settings("p1", {"expires_at": DEADLINE + timedelta(days=30)}, bump=False)
    assert _reminders(inbox) == [("Expires tomorrow · Oct 9", "Expiry date changed")]


def test_moving_the_artifact_to_the_bin_marks_the_reminder_handled(repo, svc, sent, inbox):
    _run(repo, svc, DEADLINE - timedelta(days=2))
    svc._write_settings("p1", {"status": "trashed"}, bump=False)
    assert _reminders(inbox) == [("Expires tomorrow · Oct 9", "Moved to the bin")]


@pytest.fixture
def status_setting(monkeypatch):
    from app import switches

    real = switches.switch_value
    state = {"on": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: state["on"] if name == "artifact_status" else real(name))
    return state


@pytest.mark.parametrize("kinds", [None, ["final"]])
def test_a_queued_status_delivery_is_dropped_while_status_is_off(queued_expiry_hook, status_setting, kinds):
    from app.worker.kinds import _run_artifact_webhook_deliver

    payload, posted = queued_expiry_hook
    if kinds is not None:
        payload = {"webhook_id": payload["webhook_id"], "body": {"event": "artifact.changed", "kinds": kinds}}
    status_setting["on"] = False
    _run_artifact_webhook_deliver(payload)
    assert posted == []
    status_setting["on"] = True
    _run_artifact_webhook_deliver(payload)
    assert len(posted) == 1


def test_while_status_is_off_the_job_holds_claimed_notices_until_it_is_back(
    repo, svc, sent, status_setting, monkeypatch
):
    from app.worker.kinds_artifact_expiry import run_expiry_reminders, scan

    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True})
    monkeypatch.setattr("src.artifacts.access_requests.reconcile_open_notices", lambda: 0)
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    assert scan(repo, svc, now=DEADLINE - timedelta(days=2)) == 1
    status_setting["on"] = False

    assert run_expiry_reminders({})["reason"] == "artifact_status_disabled"
    (notice,) = _notices(repo)
    assert notice["delivered_at"] is None and sent["email"] == []

    status_setting["on"] = True
    assert run_expiry_reminders({})["delivered"] == 1
    assert run_expiry_reminders({})["delivered"] == 0
    assert len(sent["email"]) == 1


def test_a_tick_already_running_stops_delivering_once_status_is_off(repo, svc, sent, status_setting):
    from app.worker.kinds_artifact_expiry import deliver_pending, scan

    assert scan(repo, svc, now=DEADLINE - timedelta(days=2)) == 1
    status_setting["on"] = False

    assert deliver_pending(repo, svc, now=DEADLINE - timedelta(days=2))["delivered"] == 0
    (notice,) = _notices(repo)
    assert notice["delivered_at"] is None and sent["email"] == []

    status_setting["on"] = True
    assert deliver_pending(repo, svc, now=DEADLINE - timedelta(days=2))["delivered"] == 1


def test_expiry_reminders_leave_the_inbox_while_status_is_off(repo, svc, sent, inbox, status_setting):
    from app.notifications import NEEDS_YOU_KINDS

    _run(repo, svc, DEADLINE - timedelta(days=2))
    (row,) = [r for r in inbox.list_for_user("owner") if r["kind"] == "artifact_expiry"]
    needs_you = inbox.counts("owner", sorted(NEEDS_YOU_KINDS))["needs_you"]

    status_setting["on"] = False
    assert [r for r in inbox.list_for_user("owner") if r["kind"] == "artifact_expiry"] == []
    assert inbox.counts("owner", sorted(NEEDS_YOU_KINDS))["needs_you"] == needs_you - 1
    assert inbox.get_for_user("owner", row["id"]) is None

    status_setting["on"] = True
    assert inbox.get_for_user("owner", row["id"])["resolved_at"] is None
    assert inbox.counts("owner", sorted(NEEDS_YOU_KINDS))["needs_you"] == needs_you
