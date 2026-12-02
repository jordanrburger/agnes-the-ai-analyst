"""Inbound agent triggers on Postgres — management CRUD + the public fire route.

Spec: docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md §C.

`agent_triggers` / `agent_trigger_deliveries` are Postgres-only (A3 ratchet),
so every route behaviour lives here; the signature/filter/template core is
pinned DB-free in `tests/test_agent_triggers_core.py`.

What an operator would notice if it broke:

- a delivery that is not signed with the trigger's secret never starts a run;
- the same delivery redelivered starts ONE run, not two;
- a noisy upstream is capped per trigger;
- the run is the agent OWNER's, recorded as `trigger_kind="webhook"`;
- the secret is shown exactly once and is never listed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from cryptography.fernet import Fernet


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def trig_env(tmp_path, monkeypatch, pg_engine_at_head, _shared_seeded_app):
    """PG-backed app with an owner, an unrelated user, and one agent."""
    pg_engine = pg_engine_at_head
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AGNES_AGENT_INBOUND_TRIGGERS_ENABLED", "1")
    for sub in ("extracts", "analytics", "state", "notifications"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)

    from src import db_pg

    db_pg.dispose()

    from tests.db_pg._parity_sweep_util import _seed_pg_system_groups

    _seed_pg_system_groups(pg_engine)

    from app.auth.jwt import create_access_token
    from src.repositories import agents_repo, users_repo

    users_repo().create(id="owner1", email="owner@test.com", name="Owner")
    users_repo().create(id="other1", email="other@test.com", name="Other")
    agents_repo().create(id="ag_coder", owner_user_id="owner1", name="Coder", slug="coder")

    from tests.db_pg.conftest import _client_for, _shared_app_client_cls

    app, pristine_state = _shared_seeded_app
    yield {
        "client": _client_for(app, _shared_app_client_cls()),
        "owner": _auth(create_access_token("owner1", "owner@test.com")),
        "other": _auth(create_access_token("other1", "other@test.com")),
        "engine": pg_engine,
    }
    app.state._state.clear()
    app.state._state.update(pristine_state)
    app.dependency_overrides.clear()


_TEMPLATE = "Work on {{ payload.ticket }} ({{ event }})"


def _create(env, **overrides):
    body = {"name": "tickets", "verifier": "agnes", "prompt_template": _TEMPLATE}
    body.update(overrides)
    return env["client"].post("/api/v1/agents/coder/triggers", json=body, headers=env["owner"])


def _created(env, **overrides) -> dict:
    r = _create(env, **overrides)
    assert r.status_code == 201, r.text
    return r.json()


def _agnes_fire(env, trig, body_obj=None, *, secret=None, delivery="d-1", event="ticket.created", ts=None, raw=None):
    body = raw if raw is not None else json.dumps(body_obj if body_obj is not None else {"ticket": "T-1"}).encode()
    ts = int(time.time()) if ts is None else ts
    secret = secret or trig["secret"]
    sig = hmac.new(secret.encode(), f"{ts}".encode() + b"." + body, hashlib.sha256).hexdigest()
    headers = {
        "X-Agnes-Signature": f"sha256={sig}",
        "X-Agnes-Timestamp": str(ts),
        "X-Agnes-Event": event,
        "X-Agnes-Delivery": delivery,
        "Content-Type": "application/json",
    }
    return env["client"].post(f"/api/v1/triggers/{trig['id']}/fire", content=body, headers=headers)


def _jobs(env):
    import sqlalchemy as sa

    with env["engine"].connect() as conn:
        rows = conn.execute(
            sa.text("SELECT kind, payload_json, idempotency_key, max_attempts FROM jobs ORDER BY created_at")
        ).all()
    out = []
    for kind, payload, key, max_attempts in rows:
        out.append(
            {
                "kind": kind,
                "payload": payload if isinstance(payload, dict) else json.loads(payload),
                "key": key,
                "max_attempts": max_attempts,
            }
        )
    return [j for j in out if j["kind"] == "agent_response"]


def _audit_actions(env, prefix="agent_trigger."):
    import sqlalchemy as sa

    with env["engine"].connect() as conn:
        rows = conn.execute(
            sa.text("SELECT action, params, result FROM audit_log WHERE action LIKE :p ORDER BY timestamp"),
            {"p": prefix + "%"},
        ).all()
    return rows


# ---------------------------------------------------------------------------
# Management
# ---------------------------------------------------------------------------


class TestManagement:
    def test_create_returns_the_secret_once_and_a_fire_url(self, trig_env):
        env = trig_env
        body = _created(env)
        assert len(body["secret"]) == 64
        assert body["fire_url"].endswith(f"/api/v1/triggers/{body['id']}/fire")
        assert body["verifier"] == "agnes"
        assert body["event_filter"] == []
        assert body["enabled"] is True
        assert body["rate_limit_per_hour"] == 60

        listed = env["client"].get("/api/v1/agents/coder/triggers", headers=env["owner"])
        assert listed.status_code == 200, listed.text
        rows = listed.json()["data"]
        assert [r["id"] for r in rows] == [body["id"]]
        assert "secret" not in rows[0] and "secret_enc" not in rows[0]
        assert rows[0]["fire_url"] == body["fire_url"]

    def test_the_secret_is_stored_encrypted_not_in_clear(self, trig_env):
        import sqlalchemy as sa

        env = trig_env
        body = _created(env)
        with env["engine"].connect() as conn:
            stored = conn.execute(
                sa.text("SELECT secret_enc FROM agent_triggers WHERE id = :i"), {"i": body["id"]}
            ).scalar()
        assert body["secret"].encode() not in bytes(stored)

    def test_create_audits_without_the_secret(self, trig_env):
        env = trig_env
        body = _created(env)
        rows = _audit_actions(env, "agent_trigger.create")
        assert len(rows) == 1
        assert body["secret"] not in json.dumps(rows[0][1])

    @pytest.mark.parametrize(
        "overrides,code",
        [
            ({"verifier": "gitlab"}, "invalid_verifier"),
            ({"prompt_template": "{{ payload.__class__ }}"}, "invalid_prompt_template"),
            ({"prompt_template": "{% if %}"}, "invalid_prompt_template"),
            ({"name": "has space"}, "invalid_name"),
            ({"event_filter": [1]}, "invalid_event_filter"),
            ({"rate_limit_per_hour": 0}, "invalid_rate_limit"),
            ({"payload_filter": ["a nope x"]}, "invalid_payload_filter"),
            ({"payload_filter": ["a exists"] * 11}, "invalid_payload_filter"),
            ({"secret": "supplied-but-agnes-mints-its-own"}, "secret_not_allowed"),
            ({"verifier": "github", "secret": "short"}, "invalid_secret"),
        ],
    )
    def test_invalid_input_is_a_422(self, trig_env, overrides, code):
        r = _create(trig_env, **overrides)
        assert r.status_code == 422, r.text
        assert r.json()["detail"]["code"] == code

    def test_a_duplicate_name_is_a_409(self, trig_env):
        _created(trig_env)
        r = _create(trig_env)
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "trigger_name_taken"

    def test_the_per_agent_trigger_limit_is_enforced(self, trig_env):
        import app.api.agent_triggers as mod

        env = trig_env
        for i in range(mod.MAX_TRIGGERS_PER_AGENT):
            r = _create(env, name=f"t{i}")
            assert r.status_code == 201, r.text
        r = _create(env, name="one-too-many")
        assert r.status_code == 400, r.text
        assert r.json()["detail"]["code"] == "trigger_limit"

    def test_concurrent_creates_never_exceed_the_per_agent_limit(self, trig_env, monkeypatch):
        """19 triggers already exist; two concurrent creates race for the
        last slot. A bare count-then-insert lets both pass the count check
        and land as 21 — the per-agent advisory lock must serialize them so
        exactly one wins."""
        import threading

        import app.api.agent_triggers as mod

        env = trig_env
        for i in range(mod.MAX_TRIGGERS_PER_AGENT - 1):
            assert _create(env, name=f"t{i}").status_code == 201

        n = 5
        barrier = threading.Barrier(n)
        results: list = []
        lock = threading.Lock()

        def _go(i: int) -> None:
            barrier.wait()
            r = _create(env, name=f"race-{i}")
            with lock:
                results.append(r)

        threads = [threading.Thread(target=_go, args=(i,)) for i in range(n)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(timeout=10)

        created = [r for r in results if r.status_code == 201]
        limited = [r for r in results if r.status_code == 400]
        assert len(created) == 1, [r.text for r in results]
        assert len(limited) == n - 1
        for r in limited:
            assert r.json()["detail"]["code"] == "trigger_limit"
        listed = env["client"].get("/api/v1/agents/coder/triggers", headers=env["owner"]).json()["data"]
        assert len(listed) == mod.MAX_TRIGGERS_PER_AGENT

    def test_another_users_agent_is_a_404(self, trig_env):
        env = trig_env
        r = env["client"].post(
            "/api/v1/agents/coder/triggers",
            json={"name": "x", "verifier": "agnes", "prompt_template": "hi"},
            headers=env["other"],
        )
        assert r.status_code == 404
        assert env["client"].get("/api/v1/agents/coder/triggers", headers=env["other"]).status_code == 404

    def test_patch_updates_fields(self, trig_env):
        env = trig_env
        t = _created(env)
        r = env["client"].patch(
            f"/api/v1/agents/coder/triggers/{t['id']}",
            json={"enabled": False, "event_filter": ["ticket"], "rate_limit_per_hour": 5},
            headers=env["owner"],
        )
        assert r.status_code == 200, r.text
        assert r.json()["enabled"] is False
        assert r.json()["event_filter"] == ["ticket"]
        assert r.json()["rate_limit_per_hour"] == 5
        assert "secret" not in r.json()

    def test_payload_filter_round_trips_in_dict_form(self, trig_env):
        env = trig_env
        t = _created(env, payload_filter=["data.labels[].name contains bot", {"path": "a", "op": "exists"}])
        expected = [{"path": "data.labels[].name", "op": "contains", "value": "bot"}, {"path": "a", "op": "exists"}]
        assert t["payload_filter"] == expected
        listed = env["client"].get("/api/v1/agents/coder/triggers", headers=env["owner"]).json()["data"]
        assert listed[0]["payload_filter"] == expected
        url = f"/api/v1/agents/coder/triggers/{t['id']}"
        patched = env["client"].patch(url, json={"payload_filter": ["action in create,update"]}, headers=env["owner"])
        assert patched.status_code == 200, patched.text
        assert patched.json()["payload_filter"] == [{"path": "action", "op": "in", "value": ["create", "update"]}]
        untouched = env["client"].patch(url, json={"enabled": False}, headers=env["owner"])
        assert untouched.json()["payload_filter"] == [{"path": "action", "op": "in", "value": ["create", "update"]}]
        cleared = env["client"].patch(url, json={"payload_filter": []}, headers=env["owner"])
        assert cleared.json()["payload_filter"] == []

    def test_a_trigger_without_a_payload_filter_returns_an_empty_list(self, trig_env):
        assert _created(trig_env)["payload_filter"] == []

    def test_patch_rejects_a_bad_payload_filter(self, trig_env):
        env = trig_env
        t = _created(env)
        r = env["client"].patch(
            f"/api/v1/agents/coder/triggers/{t['id']}", json={"payload_filter": ["a bogus 1"]}, headers=env["owner"]
        )
        assert r.status_code == 422
        assert r.json()["detail"]["code"] == "invalid_payload_filter"
        assert "condition 1" in r.json()["detail"]["message"]

    def test_patch_rejects_an_unsafe_template(self, trig_env):
        env = trig_env
        t = _created(env)
        r = env["client"].patch(
            f"/api/v1/agents/coder/triggers/{t['id']}",
            json={"prompt_template": "{{ payload.__init__ }}"},
            headers=env["owner"],
        )
        assert r.status_code == 422

    def test_rotate_invalidates_the_old_secret(self, trig_env):
        env = trig_env
        t = _created(env)
        r = env["client"].post(f"/api/v1/agents/coder/triggers/{t['id']}/rotate-secret", headers=env["owner"])
        assert r.status_code == 200, r.text
        new_secret = r.json()["secret"]
        assert new_secret != t["secret"]

        assert _agnes_fire(env, t, delivery="old").status_code == 401
        assert _agnes_fire(env, {**t, "secret": new_secret}, delivery="new").status_code == 202

    def test_a_revoked_secret_blocks_turning_on_until_rotated(self, trig_env):
        import sqlalchemy as sa

        env = trig_env
        t = _created(env)
        url = f"/api/v1/agents/coder/triggers/{t['id']}"
        with env["engine"].begin() as conn:
            conn.execute(
                sa.text("UPDATE agent_triggers SET enabled = false, secret_enc = decode('', 'hex') WHERE id = :i"),
                {"i": t["id"]},
            )

        r = env["client"].patch(url, json={"enabled": True}, headers=env["owner"])
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "trigger_secret_missing"

        r = env["client"].post(f"{url}/rotate-secret", headers=env["owner"])
        assert r.status_code == 200, r.text
        new_secret = r.json()["secret"]
        r = env["client"].patch(url, json={"enabled": True}, headers=env["owner"])
        assert r.status_code == 200, r.text
        assert r.json()["enabled"] is True
        assert _agnes_fire(env, {**t, "secret": new_secret}, delivery="after-rotate").status_code == 202

    def test_delete_removes_the_trigger(self, trig_env):
        env = trig_env
        t = _created(env)
        r = env["client"].delete(f"/api/v1/agents/coder/triggers/{t['id']}", headers=env["owner"])
        assert r.status_code == 204
        assert _agnes_fire(env, t).status_code == 404
        r = env["client"].delete(f"/api/v1/agents/coder/triggers/{t['id']}", headers=env["owner"])
        assert r.status_code == 404

    def test_a_user_pat_cannot_create(self, trig_env):
        from app.auth.jwt import create_access_token

        env = trig_env
        # A PAT-shaped token (typ=pat) is refused by require_session_token.
        pat = create_access_token("owner1", "owner@test.com", token_id="tok_x", typ="pat")
        r = env["client"].post(
            "/api/v1/agents/coder/triggers",
            json={"name": "x", "verifier": "agnes", "prompt_template": "hi"},
            headers=_auth(pat),
        )
        assert r.status_code in (401, 403)

    def test_deleting_the_agent_removes_its_triggers(self, trig_env):
        from src.repositories import agent_triggers_repo

        env = trig_env
        t = _created(env)
        r = env["client"].delete("/api/v1/agents/ag_coder", headers=env["owner"])
        assert r.status_code == 204, r.text
        assert agent_triggers_repo().get(t["id"]) is None


# ---------------------------------------------------------------------------
# Fire
# ---------------------------------------------------------------------------


class TestFire:
    def test_a_durable_delivery_creates_the_job_binding_and_run_once(self, trig_env, monkeypatch):
        from app.chat import agent_jobs
        from src.repositories import agent_runs_repo, jobs_repo

        monkeypatch.setattr(agent_jobs, "durable_runs_enabled", lambda: True)
        env = trig_env
        t = _created(env)
        r = _agnes_fire(env, t, {"ticket": "T-7"}, delivery="d-7")
        again = _agnes_fire(env, t, {"ticket": "T-7"}, delivery="d-7")

        assert r.status_code == 202, r.text
        run_id = r.json()["run_id"]
        assert again.json()["run_id"] == run_id
        assert _jobs(env) == []
        run = agent_runs_repo().get(run_id)
        assert (run["trigger_kind"], run["trigger_ref"]) == ("webhook", t["id"])
        job = jobs_repo().get(run["job_id"])
        assert job["kind"] == "agent_run"
        assert job["idempotency_key"] == f"agent-trigger:{t['id']}:d-7"
        assert agent_jobs.protocol().get_binding(job["id"])["run_id"] == run_id

    def test_an_accepted_delivery_enqueues_one_run_as_the_owner(self, trig_env):
        env = trig_env
        t = _created(env)
        r = _agnes_fire(env, t, {"ticket": "T-42"}, delivery="d-42")
        assert r.status_code == 202, r.text
        assert r.json()["status"] == "accepted"
        run_id = r.json()["run_id"]
        assert run_id

        jobs = _jobs(env)
        assert len(jobs) == 1
        p = jobs[0]["payload"]
        assert p["owner_user_id"] == "owner1"
        assert p["owner_email"] == "owner@test.com"
        assert p["agent_id"] == "ag_coder"
        assert p["mode"] == "fresh"
        assert p["origin"] == "webhook"
        assert "T-42" in p["prompt"]
        assert jobs[0]["max_attempts"] == 1
        assert "<untrusted_external_content>T-42</untrusted_external_content>" in p["prompt"]
        assert p["metadata"] == {
            "trigger": "agent_trigger",
            "trigger_id": t["id"],
            "delivery_id": "d-42",
            "event": "ticket.created",
        }
        assert jobs[0]["key"] == f"agent-trigger:{t['id']}:d-42"

        from src.repositories import agent_runs_repo

        run = agent_runs_repo().get(run_id)
        assert run["trigger_kind"] == "webhook"
        assert run["trigger_ref"] == t["id"]
        assert run["owner_user_id"] == "owner1"

        actions = [a for a, _p, _r in _audit_actions(env, "agent_trigger.fire")]
        assert actions == ["agent_trigger.fire"]

        listed = env["client"].get("/api/v1/agents/coder/triggers", headers=env["owner"]).json()["data"][0]
        assert listed["last_status"] == "accepted"
        assert listed["last_fired_at"]

    def test_a_duplicate_delivery_starts_no_second_run(self, trig_env):
        env = trig_env
        t = _created(env)
        first = _agnes_fire(env, t, delivery="dup")
        second = _agnes_fire(env, t, delivery="dup")
        assert first.status_code == 202 and second.status_code == 202
        assert second.json() == {"status": "duplicate", "run_id": first.json()["run_id"]}
        assert len(_jobs(env)) == 1

    def test_a_retry_after_a_failed_enqueue_binds_the_same_run_to_the_same_job(self, trig_env, monkeypatch):
        """The job persisted but the request died: the sender's retry must
        not publish a second run id for that one job."""
        env = trig_env
        t = _created(env)
        from app.chat import agent_jobs

        real = agent_jobs.create_legacy_job
        calls = {"n": 0}

        def _persist_then_fail(*a, **kw):
            job = real(*a, **kw)
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("connection lost after insert")
            return job

        monkeypatch.setattr(agent_jobs, "create_legacy_job", _persist_then_fail)
        first = _agnes_fire(env, t, delivery="retry-me")
        assert first.status_code == 503
        retry = _agnes_fire(env, t, delivery="retry-me")
        assert retry.status_code == 202, retry.text
        assert retry.json()["status"] == "accepted"
        jobs = _jobs(env)
        assert len(jobs) == 1

        from src.repositories import agent_runs_repo, agent_triggers_repo

        run = agent_runs_repo().get(retry.json()["run_id"])
        assert run is not None and run["job_id"]
        assert agent_runs_repo().get_by_job_id(run["job_id"])["id"] == run["id"]
        assert agent_triggers_repo().get_delivery(t["id"], "retry-me")["run_id"] == run["id"]

    def test_a_concurrent_redelivery_never_sees_duplicate_before_the_run_exists(self, trig_env, monkeypatch):
        """The winning delivery's claim is `dispatching`, not `accepted`, until
        its enqueue actually succeeds. A concurrent redelivery of the exact
        same id that lands while the winner is still mid-enqueue must get a
        retryable answer — never `duplicate`, which would promise a run that,
        once the winner's enqueue then fails, never existed."""
        env = trig_env
        t = _created(env)
        import threading

        from app.chat import agent_jobs

        real = agent_jobs.create_legacy_job
        claimed = threading.Event()
        release = threading.Event()

        def _block_then_fail(*a, **kw):
            claimed.set()
            assert release.wait(timeout=10), "second delivery never observed the claim"
            raise RuntimeError("simulated enqueue failure")

        monkeypatch.setattr(agent_jobs, "create_legacy_job", _block_then_fail)
        results: dict[str, Any] = {}

        def _first() -> None:
            results["first"] = _agnes_fire(env, t, delivery="race")

        winner = threading.Thread(target=_first)
        winner.start()
        assert claimed.wait(timeout=10), "the winner's enqueue never ran"
        second = _agnes_fire(env, t, delivery="race")
        release.set()
        winner.join(timeout=10)

        assert results["first"].status_code == 503
        assert results["first"].json()["detail"]["code"] == "enqueue_failed"
        # The one assertion this test exists for: never "duplicate".
        assert second.status_code == 503
        assert second.json()["detail"]["code"] == "delivery_in_progress"

        monkeypatch.setattr(agent_jobs, "create_legacy_job", real)
        retry = _agnes_fire(env, t, delivery="race")
        assert retry.status_code == 202, retry.text
        assert retry.json()["status"] == "accepted"
        assert len(_jobs(env)) == 1

    def test_a_delivery_stuck_dispatching_from_a_crash_is_recoverable_after_the_lease(self, trig_env):
        """A process that crashed right after winning the claim but before
        ever calling enqueue leaves a `dispatching` row nothing will ever
        flip. A redelivery inside the lease is refused (retryable); once the
        lease has expired the SAME redelivery succeeds, enqueuing exactly
        one job and returning a real run — the delivery is never stuck
        forever."""
        from datetime import timedelta as _td

        from src.repositories import agent_triggers_repo
        from src.repositories.agent_triggers_pg import _DISPATCH_LEASE_SECONDS

        env = trig_env
        t = _created(env)
        repo = agent_triggers_repo()
        crashed_at = datetime.now(UTC) - _td(seconds=_DISPATCH_LEASE_SECONDS + 5)
        # Simulate the crash directly: a `dispatching` claim exists, with no
        # job and no run behind it, whose lease has already expired.
        outcome = repo.claim_accepted_within_limit(
            t["id"], "crashed", run_id="orphan-run", limit=60, since=crashed_at - _td(hours=1), received_at=crashed_at
        )
        assert outcome == "dispatching"
        assert _jobs(env) == []

        retry = _agnes_fire(env, t, delivery="crashed")
        assert retry.status_code == 202, retry.text
        assert retry.json()["status"] == "accepted"
        jobs = _jobs(env)
        assert len(jobs) == 1

        from src.repositories import agent_runs_repo

        run = agent_runs_repo().get(retry.json()["run_id"])
        assert run is not None and run["job_id"] == jobs[0].get("id", run["job_id"])
        assert agent_triggers_repo().get_delivery(t["id"], "crashed")["status"] == "accepted"

    @staticmethod
    def _crash_after_enqueue(env, t, delivery: str, *, job_status: str = "completed") -> str:
        """Leave the state a crash between enqueue and the `accepted` flip
        leaves: an expired `dispatching` claim, a job under the delivery's
        idempotency key (here already finished), and no run row."""
        from datetime import timedelta as _td

        import sqlalchemy as sa

        from app.api.agent_triggers import _job_key
        from src.repositories import agent_triggers_repo, jobs_repo
        from src.repositories.agent_triggers_pg import _DISPATCH_LEASE_SECONDS

        crashed_at = datetime.now(UTC) - _td(seconds=_DISPATCH_LEASE_SECONDS + 5)
        assert (
            agent_triggers_repo().claim_accepted_within_limit(
                t["id"], delivery, run_id="x", limit=60, since=crashed_at - _td(hours=1), received_at=crashed_at
            )
            == "dispatching"
        )
        job = jobs_repo().enqueue(
            "agent_response", {"mode": "fresh", "prompt": "first attempt"}, idempotency_key=_job_key(t["id"], delivery)
        )
        with env["engine"].begin() as conn:
            conn.execute(sa.text("UPDATE jobs SET status = :s WHERE id = :i"), {"s": job_status, "i": job["id"]})
        return job["id"]

    def test_a_retry_after_a_crash_past_enqueue_never_runs_the_work_twice(self, trig_env):
        """The first attempt's job already FINISHED (so the jobs table's own
        queued/running idempotency no longer dedupes it): the retry must
        acknowledge that job, not enqueue a second one."""
        from src.repositories import agent_runs_repo, agent_triggers_repo

        env = trig_env
        t = _created(env)
        job_id = self._crash_after_enqueue(env, t, "post-enqueue")
        retry = _agnes_fire(env, t, delivery="post-enqueue")
        assert retry.status_code == 202, retry.text
        assert retry.json()["status"] == "accepted"
        assert len(_jobs(env)) == 1
        run = agent_runs_repo().get(retry.json()["run_id"])
        assert run is not None and run["job_id"] == job_id
        assert agent_triggers_repo().get_delivery(t["id"], "post-enqueue")["status"] == "accepted"

    def test_recovering_a_crashed_delivery_is_not_rate_limited(self, trig_env):
        """Recovering an already-enqueued job consumes no new slot, so a full
        hourly window must not answer it 429."""
        env = trig_env
        t = _created(env, rate_limit_per_hour=1)
        job_id = self._crash_after_enqueue(env, t, "orphan", job_status="queued")
        from src.repositories import agent_triggers_repo

        # Another delivery already holds the window's only accepted slot.
        assert agent_triggers_repo().claim_delivery(t["id"], "other", status="accepted", run_id="r-other")
        retry = _agnes_fire(env, t, delivery="orphan")
        assert retry.status_code == 202, retry.text
        assert retry.json()["status"] == "accepted"
        from src.repositories import agent_runs_repo

        assert agent_runs_repo().get(retry.json()["run_id"])["job_id"] == job_id

    def test_a_retry_of_an_accepted_delivery_after_a_filter_change_is_a_duplicate(self, trig_env):
        env = trig_env
        t = _created(env, event_filter=["ticket.created"])
        first = _agnes_fire(env, t, delivery="d-filter", event="ticket.created")
        assert first.status_code == 202 and first.json()["status"] == "accepted"
        from src.repositories import agent_triggers_repo

        agent_triggers_repo().update(t["id"], event_filter=["ticket.closed"])
        retry = _agnes_fire(env, t, delivery="d-filter", event="ticket.created")
        assert retry.status_code == 202
        assert retry.json() == {"status": "duplicate", "run_id": first.json()["run_id"]}

    def test_a_narrowed_filter_does_not_strand_a_crashed_delivery(self, trig_env):
        from src.repositories import agent_runs_repo, agent_triggers_repo

        env = trig_env
        t = _created(env)
        job_id = self._crash_after_enqueue(env, t, "narrowed", job_status="queued")
        agent_triggers_repo().update(t["id"], payload_filter=[{"path": "never", "op": "exists"}])
        retry = _agnes_fire(env, t, delivery="narrowed")
        assert retry.status_code == 202, retry.text
        assert retry.json()["status"] == "accepted"
        assert agent_runs_repo().get(retry.json()["run_id"])["job_id"] == job_id

    def test_an_abandoned_claim_that_no_longer_matches_starts_no_run(self, trig_env):
        from datetime import timedelta as _td

        from src.repositories import agent_triggers_repo
        from src.repositories.agent_triggers_pg import _DISPATCH_LEASE_SECONDS

        env = trig_env
        t = _created(env)
        crashed_at = datetime.now(UTC) - _td(seconds=_DISPATCH_LEASE_SECONDS + 5)
        assert (
            agent_triggers_repo().claim_accepted_within_limit(
                t["id"], "abandoned", run_id="x", limit=60, since=crashed_at - _td(hours=1), received_at=crashed_at
            )
            == "dispatching"
        )
        agent_triggers_repo().update(t["id"], payload_filter=[{"path": "never", "op": "exists"}])
        retry = _agnes_fire(env, t, delivery="abandoned")
        assert retry.status_code == 202, retry.text
        assert retry.json() == {"status": "ignored"}
        assert _jobs(env) == []

    def test_a_delivery_stuck_dispatching_inside_the_lease_is_retryable_not_stuck(self, trig_env):
        env = trig_env
        t = _created(env)
        from src.repositories import agent_triggers_repo

        repo = agent_triggers_repo()
        outcome = repo.claim_accepted_within_limit(
            t["id"], "fresh-claim", run_id="orphan-run", limit=60, since=datetime.now(UTC) - timedelta(hours=1)
        )
        assert outcome == "dispatching"
        r = _agnes_fire(env, t, delivery="fresh-claim")
        assert r.status_code == 503
        assert r.json()["detail"]["code"] == "delivery_in_progress"
        assert _jobs(env) == []

    def test_concurrent_takeovers_of_a_stale_claim_still_enqueue_exactly_one_job(self, trig_env):
        import threading

        from src.repositories import agent_triggers_repo
        from src.repositories.agent_triggers_pg import _DISPATCH_LEASE_SECONDS

        env = trig_env
        t = _created(env)
        repo = agent_triggers_repo()
        crashed_at = datetime.now(UTC) - timedelta(seconds=_DISPATCH_LEASE_SECONDS + 5)
        repo.claim_accepted_within_limit(
            t["id"],
            "stale",
            run_id="orphan-run",
            limit=60,
            since=crashed_at - timedelta(hours=1),
            received_at=crashed_at,
        )

        barrier = threading.Barrier(5)
        results: list = []
        lock = threading.Lock()

        def _go() -> None:
            barrier.wait()
            r = _agnes_fire(env, t, delivery="stale")
            with lock:
                results.append(r)

        threads = [threading.Thread(target=_go) for _ in range(5)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(timeout=60)

        statuses = [(r.status_code, r.json()) for r in results]
        assert len(statuses) == 5
        accepted = [b for c, b in statuses if c == 202 and b["status"] == "accepted"]
        duplicates = [b for c, b in statuses if c == 202 and b["status"] == "duplicate"]
        refused = [b for c, b in statuses if c == 503]
        assert len(accepted) + len(duplicates) + len(refused) == 5
        # The per-trigger advisory lock serializes the takeover: exactly one
        # concurrent caller wins it, however many raced for it. A caller that
        # arrives after the winner flipped the row to `accepted` is a plain
        # duplicate of that same run (common under load); one that arrives
        # while it is still dispatching is told to retry.
        assert len(accepted) == 1
        for body in duplicates:
            assert body["run_id"] == accepted[0]["run_id"]
        for body in refused:
            assert body["detail"]["code"] == "delivery_in_progress"
        assert len(_jobs(env)) == 1

    def test_a_retry_of_a_delivery_whose_run_already_exists_enqueues_nothing(self, trig_env):
        env = trig_env
        t = _created(env)
        first = _agnes_fire(env, t, delivery="twice")
        assert first.status_code == 202
        from src.repositories import agent_triggers_repo

        # The first attempt ran to completion but was recorded as failed
        # (e.g. the response never reached the sender and it marked a retry).
        agent_triggers_repo().set_delivery_status(t["id"], "twice", "failed")
        again = _agnes_fire(env, t, delivery="twice")
        assert again.status_code == 202, again.text
        assert again.json() == {"status": "accepted", "run_id": first.json()["run_id"]}
        assert len(_jobs(env)) == 1

    def test_a_job_an_older_replica_queued_without_its_run_is_bound_by_the_retry(self, trig_env, monkeypatch):
        env = trig_env
        t = _created(env)
        from app.chat import agent_jobs
        from src.repositories import agent_runs_repo, jobs_repo

        calls = {"n": 0}
        real = agent_jobs.create_legacy_job

        def _old_replica(payload, *, run, **kw):
            calls["n"] += 1
            if calls["n"] > 1:
                return real(payload, run=run, **kw)
            jobs_repo().enqueue("agent_response", payload, idempotency_key=kw["idempotency_key"], max_attempts=1)
            raise RuntimeError("died before opening the run")

        monkeypatch.setattr(agent_jobs, "create_legacy_job", _old_replica)
        first = _agnes_fire(env, t, delivery="lost-row")
        assert first.status_code == 503, first.text
        retry = _agnes_fire(env, t, delivery="lost-row")
        assert retry.status_code == 202, retry.text
        run = agent_runs_repo().get(retry.json()["run_id"])
        assert run is not None and run["job_id"]
        assert len(_jobs(env)) == 1
        assert agent_runs_repo().get_by_job_id(run["job_id"])["id"] == run["id"]

    def test_a_bad_signature_is_401_and_audited(self, trig_env):
        env = trig_env
        t = _created(env)
        r = _agnes_fire(env, t, secret="not-the-right-secret-at-all")
        assert r.status_code == 401
        assert r.json()["detail"]["code"] == "bad_signature"
        assert _jobs(env) == []
        rows = _audit_actions(env, "agent_trigger.rejected")
        assert len(rows) == 1
        assert rows[0][2] == "denied"

    def test_a_stale_timestamp_is_refused(self, trig_env):
        env = trig_env
        t = _created(env)
        r = _agnes_fire(env, t, ts=int(time.time()) - 3600)
        assert r.status_code == 401
        assert r.json()["detail"]["code"] == "stale_timestamp"
        assert _jobs(env) == []

    def test_an_oversized_body_is_413(self, trig_env):
        env = trig_env
        t = _created(env)
        raw = b'{"x": "' + b"a" * (1024 * 1024 + 10) + b'"}'
        r = _agnes_fire(env, t, raw=raw)
        assert r.status_code == 413
        assert _jobs(env) == []

    @pytest.mark.parametrize("raw", [b"", b"  ", b"[]"])
    def test_a_signed_empty_or_non_object_body_is_400(self, trig_env, raw):
        env = trig_env
        t = _created(env)
        r = _agnes_fire(env, t, raw=raw)
        assert r.status_code == 400, r.text
        assert r.json()["detail"]["code"] == "invalid_payload"
        assert _jobs(env) == []

    def test_a_filtered_out_event_is_ignored(self, trig_env):
        env = trig_env
        t = _created(env, event_filter=["ticket.updated"])
        r = _agnes_fire(env, t, event="ticket.created")
        assert r.status_code == 202
        assert r.json() == {"status": "ignored"}
        assert _jobs(env) == []
        # A matching event on the same trigger still runs.
        assert _agnes_fire(env, t, event="ticket.updated", delivery="d-2").json()["status"] == "accepted"

    def test_a_payload_that_fails_the_filter_is_ignored_and_not_counted(self, trig_env):
        env = trig_env
        t = _created(
            env,
            payload_filter=["data.labels[].name contains bot", "updatedFrom.labelIds exists"],
            rate_limit_per_hour=1,
        )
        miss = {"data": {"labels": [{"name": "bug"}]}, "updatedFrom": {"labelIds": []}}
        for n in range(3):
            r = _agnes_fire(env, t, miss, delivery=f"miss-{n}")
            assert r.status_code == 202
            assert r.json() == {"status": "ignored"}
        assert _jobs(env) == []
        rows = env["client"].get(f"/api/v1/agents/coder/triggers/{t['id']}/deliveries", headers=env["owner"]).json()
        assert {d["status"] for d in rows["data"]} == {"ignored"}
        assert len(rows["data"]) == 3
        hit = {"data": {"labels": [{"name": "bot"}]}, "updatedFrom": {"labelIds": ["l1"]}}
        accepted = _agnes_fire(env, t, hit, delivery="hit-1")
        assert accepted.status_code == 202 and accepted.json()["status"] == "accepted"
        assert len(_jobs(env)) == 1

    def test_the_payload_filter_runs_after_the_event_filter(self, trig_env):
        env = trig_env
        t = _created(env, event_filter=["ticket.created"], payload_filter=["ticket eq T-1"])
        wrong_event = _agnes_fire(env, t, {"ticket": "T-1"}, event="ticket.closed", delivery="e-1")
        assert wrong_event.json() == {"status": "ignored"}
        wrong_payload = _agnes_fire(env, t, {"ticket": "T-2"}, delivery="e-2")
        assert wrong_payload.json() == {"status": "ignored"}
        assert _agnes_fire(env, t, {"ticket": "T-1"}, delivery="e-3").json()["status"] == "accepted"

    def test_a_retry_of_an_accepted_delivery_after_a_payload_filter_change_is_a_duplicate(self, trig_env):
        env = trig_env
        t = _created(env, payload_filter=["ticket eq T-1"])
        first = _agnes_fire(env, t, {"ticket": "T-1"}, delivery="d-pf")
        assert first.json()["status"] == "accepted"
        from src.repositories import agent_triggers_repo

        agent_triggers_repo().update(t["id"], payload_filter=[{"path": "ticket", "op": "eq", "value": "T-9"}])
        retry = _agnes_fire(env, t, {"ticket": "T-1"}, delivery="d-pf")
        assert retry.json() == {"status": "duplicate", "run_id": first.json()["run_id"]}

    def test_the_rate_limit_is_per_trigger(self, trig_env):
        env = trig_env
        t = _created(env, rate_limit_per_hour=1)
        other = _created(env, name="other-trigger")
        assert _agnes_fire(env, t, delivery="a").status_code == 202
        r = _agnes_fire(env, t, delivery="b")
        assert r.status_code == 429
        assert r.json()["detail"]["code"] == "rate_limited"
        # A second trigger has its own budget.
        assert _agnes_fire(env, other, delivery="a").status_code == 202
        assert len(_jobs(env)) == 2

    def test_a_stale_precheck_cannot_overshoot_the_limit(self, trig_env, monkeypatch):
        """Simulates the race: the early count saw room (another request's
        accepted row had not landed yet), but the claim itself re-counts under
        the per-trigger lock and refuses."""
        from src.repositories.agent_triggers_pg import AgentTriggersPgRepository

        env = trig_env
        t = _created(env, rate_limit_per_hour=1)
        assert _agnes_fire(env, t, delivery="a").status_code == 202
        monkeypatch.setattr(AgentTriggersPgRepository, "count_accepted_since", lambda self, tid, since: 0)
        r = _agnes_fire(env, t, delivery="b")
        assert r.status_code == 429, r.text
        assert r.json()["detail"]["code"] == "rate_limited"
        assert len(_jobs(env)) == 1

    def test_a_rate_limited_delivery_can_be_redelivered_later(self, trig_env):
        from src.repositories import agent_triggers_repo

        env = trig_env
        t = _created(env, rate_limit_per_hour=1)
        assert _agnes_fire(env, t, delivery="a").status_code == 202
        assert _agnes_fire(env, t, delivery="b").status_code == 429
        # Lift the cap: the refused delivery is NOT a duplicate on retry.
        agent_triggers_repo().update(t["id"], rate_limit_per_hour=10)
        assert _agnes_fire(env, t, delivery="b").json()["status"] == "accepted"

    def test_the_flag_off_is_a_404(self, trig_env, monkeypatch):
        env = trig_env
        t = _created(env)
        monkeypatch.setenv("AGNES_AGENT_INBOUND_TRIGGERS_ENABLED", "0")
        r = _agnes_fire(env, t)
        assert r.status_code == 404
        assert _jobs(env) == []

    def test_creating_a_trigger_with_the_flag_off_is_a_403(self, trig_env, monkeypatch):
        monkeypatch.setenv("AGNES_AGENT_INBOUND_TRIGGERS_ENABLED", "0")
        r = _create(trig_env)
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "inbound_triggers_disabled"

    def test_a_disabled_trigger_is_a_404(self, trig_env):
        env = trig_env
        t = _created(env)
        env["client"].patch(f"/api/v1/agents/coder/triggers/{t['id']}", json={"enabled": False}, headers=env["owner"])
        assert _agnes_fire(env, t).status_code == 404

    def test_an_unknown_trigger_is_a_404(self, trig_env):
        env = trig_env
        r = _agnes_fire(env, {"id": "nope", "secret": "x" * 32})
        assert r.status_code == 404

    def test_a_soft_deleted_agent_stops_firing(self, trig_env):
        from src.repositories import agents_repo

        env = trig_env
        t = _created(env)
        agents_repo().soft_delete("ag_coder")
        assert _agnes_fire(env, t).status_code == 404

    def test_the_fire_route_needs_no_session(self, trig_env):
        # _agnes_fire sends no Authorization header at all.
        env = trig_env
        t = _created(env)
        assert _agnes_fire(env, t).status_code == 202

    def test_github_with_a_supplied_secret(self, trig_env):
        env = trig_env
        supplied = "a-github-webhook-secret-typed-by-admin"
        t = _created(env, verifier="github", secret=supplied, event_filter=["issue_comment"])
        assert t["secret"] == supplied
        body = json.dumps({"action": "created", "ticket": "gh"}).encode()
        sig = hmac.new(supplied.encode(), body, hashlib.sha256).hexdigest()
        r = env["client"].post(
            f"/api/v1/triggers/{t['id']}/fire",
            content=body,
            headers={
                "X-Hub-Signature-256": f"sha256={sig}",
                "X-GitHub-Event": "issue_comment",
                "X-GitHub-Delivery": "gh-guid-1",
            },
        )
        assert r.status_code == 202, r.text
        assert r.json()["status"] == "accepted"
        assert _jobs(env)[0]["payload"]["metadata"]["event"] == "issue_comment.created"

    def test_linear_verifier(self, trig_env):
        env = trig_env
        supplied = "lin_wh_0123456789abcdefghijklmnop"
        t = _created(env, verifier="linear", secret=supplied)
        body = json.dumps(
            {"type": "Comment", "action": "create", "webhookTimestamp": int(time.time() * 1000), "ticket": "L"}
        ).encode()
        sig = hmac.new(supplied.encode(), body, hashlib.sha256).hexdigest()
        r = env["client"].post(
            f"/api/v1/triggers/{t['id']}/fire",
            content=body,
            headers={"Linear-Signature": sig, "Linear-Delivery": "ln-1"},
        )
        assert r.status_code == 202, r.text

    def test_deliveries_list_the_history(self, trig_env):
        env = trig_env
        t = _created(env, event_filter=["ticket.created"])
        _agnes_fire(env, t, delivery="one")
        _agnes_fire(env, t, delivery="two", event="other")
        r = env["client"].get(f"/api/v1/agents/coder/triggers/{t['id']}/deliveries", headers=env["owner"])
        assert r.status_code == 200, r.text
        by_id = {d["delivery_id"]: d for d in r.json()["data"]}
        assert by_id["one"]["status"] == "accepted" and by_id["one"]["run_id"]
        assert by_id["two"]["status"] == "ignored" and by_id["two"]["run_id"] is None

    def test_old_deliveries_are_pruned(self, trig_env):
        from src.repositories import agent_triggers_repo

        env = trig_env
        t = _created(env)
        repo = agent_triggers_repo()
        old = datetime.now(UTC) - timedelta(days=31)
        assert repo.claim_delivery(t["id"], "ancient", status="accepted", run_id="r0", received_at=old)
        _agnes_fire(env, t, delivery="fresh")
        ids = {d["delivery_id"] for d in repo.list_deliveries(t["id"])}
        assert ids == {"fresh"}


# ---------------------------------------------------------------------------
# Repository
# ---------------------------------------------------------------------------


class TestRepository:
    def test_claim_is_first_writer_wins_for_accepted(self, trig_env):
        from src.repositories import agent_triggers_repo

        t = _created(trig_env)
        repo = agent_triggers_repo()
        assert repo.claim_delivery(t["id"], "d", status="accepted", run_id="r1") is True
        assert repo.claim_delivery(t["id"], "d", status="accepted", run_id="r2") is False
        assert repo.get_delivery(t["id"], "d")["run_id"] == "r1"

    def test_a_non_accepted_delivery_can_be_reclaimed(self, trig_env):
        from src.repositories import agent_triggers_repo

        t = _created(trig_env)
        repo = agent_triggers_repo()
        assert repo.claim_delivery(t["id"], "d", status="rate_limited") is True
        assert repo.claim_delivery(t["id"], "d", status="accepted", run_id="r1") is True
        assert repo.get_delivery(t["id"], "d")["status"] == "accepted"

    def test_claim_within_limit_outcomes(self, trig_env):
        from src.repositories import agent_triggers_repo

        t = _created(trig_env)
        repo = agent_triggers_repo()
        since = datetime.now(UTC) - timedelta(hours=1)
        kw = {"limit": 1, "since": since}
        # A winning claim lands as "dispatching", not "accepted" — flipping
        # to "accepted" is the caller's job, once the run is actually queued
        # (app.api.agent_triggers.fire_trigger), never the claim itself.
        assert repo.claim_accepted_within_limit(t["id"], "a", run_id="r1", **kw) == "dispatching"
        assert repo.get_delivery(t["id"], "a")["status"] == "dispatching"
        # While still "dispatching" a same-id retry is "in_progress" — never
        # "duplicate": no run is guaranteed to exist for it yet.
        assert repo.claim_accepted_within_limit(t["id"], "a", run_id="r2", **kw) == "in_progress"
        assert repo.get_delivery(t["id"], "a")["run_id"] == "r1"
        # Only once the row is flipped to "accepted" does a retry become a
        # true duplicate.
        repo.set_delivery_status(t["id"], "a", "accepted")
        assert repo.claim_accepted_within_limit(t["id"], "a", run_id="r2", **kw) == "duplicate"
        assert repo.claim_accepted_within_limit(t["id"], "b", run_id="r3", **kw) == "rate_limited"
        assert repo.get_delivery(t["id"], "b")["status"] == "rate_limited"
        # A rate-limited delivery stays re-claimable once there is room.
        assert repo.claim_accepted_within_limit(t["id"], "b", run_id="r4", limit=5, since=since) == "dispatching"

    def test_a_stale_dispatching_claim_is_taken_over(self, trig_env):
        """A claim whose holder crashed before ever enqueueing (so nothing
        ever flips it to `accepted` or `failed`) must not be `in_progress`
        forever — once its lease expires a retry takes it over exactly like
        any other reclaimable status."""
        from src.repositories import agent_triggers_repo
        from src.repositories.agent_triggers_pg import _DISPATCH_LEASE_SECONDS

        t = _created(trig_env)
        repo = agent_triggers_repo()
        since = datetime.now(UTC) - timedelta(hours=1)
        long_ago = datetime.now(UTC) - timedelta(seconds=_DISPATCH_LEASE_SECONDS + 5)
        kw = {"limit": 5, "since": since}
        assert repo.claim_accepted_within_limit(t["id"], "c", run_id="r1", received_at=long_ago, **kw) == "dispatching"
        # Still within the lease from another caller's point of view "now":
        # a claim right now sees the row is stale and takes it over.
        assert repo.claim_accepted_within_limit(t["id"], "c", run_id="r2", **kw) == "dispatching"
        assert repo.get_delivery(t["id"], "c")["run_id"] == "r2"

    def test_a_stale_claim_is_taken_over_even_at_limit_one(self, trig_env):
        """The retry of an expired claim must not be rate-limited by that
        same claim: at limit=1 its own stale row is the only one in the
        window, and counting it would answer 429 to the very retry that
        recovers it."""
        from src.repositories import agent_triggers_repo
        from src.repositories.agent_triggers_pg import _DISPATCH_LEASE_SECONDS

        t = _created(trig_env)
        repo = agent_triggers_repo()
        since = datetime.now(UTC) - timedelta(hours=1)
        long_ago = datetime.now(UTC) - timedelta(seconds=_DISPATCH_LEASE_SECONDS + 5)
        kw = {"limit": 1, "since": since}
        assert repo.claim_accepted_within_limit(t["id"], "c", run_id="r1", received_at=long_ago, **kw) == "dispatching"
        assert repo.claim_accepted_within_limit(t["id"], "c", run_id="r2", **kw) == "dispatching"
        assert repo.get_delivery(t["id"], "c")["run_id"] == "r2"
        # Another delivery still counts against the single slot.
        assert repo.claim_accepted_within_limit(t["id"], "d", run_id="r3", **kw) == "rate_limited"

    def test_a_non_dispatching_record_never_clobbers_a_dispatching_claim(self, trig_env):
        """A filtered / rate-limited / unrenderable redelivery of an id whose
        dispatch is in flight must leave that claim — and its run id — alone;
        otherwise a later retry answers `duplicate` with no run."""
        from src.repositories import agent_triggers_repo

        t = _created(trig_env)
        repo = agent_triggers_repo()
        since = datetime.now(UTC) - timedelta(hours=1)
        assert repo.claim_accepted_within_limit(t["id"], "D", run_id="R", limit=5, since=since) == "dispatching"
        for status in ("ignored", "rate_limited", "render_failed", "failed"):
            assert repo.claim_delivery(t["id"], "D", status=status) is False
        row = repo.get_delivery(t["id"], "D")
        assert (row["status"], row["run_id"]) == ("dispatching", "R")
        repo.set_delivery_status(t["id"], "D", "accepted")
        assert repo.get_delivery(t["id"], "D")["run_id"] == "R"

    def test_a_fresh_dispatching_claim_is_not_taken_over(self, trig_env):
        from src.repositories import agent_triggers_repo

        t = _created(trig_env)
        repo = agent_triggers_repo()
        since = datetime.now(UTC) - timedelta(hours=1)
        kw = {"limit": 5, "since": since}
        assert repo.claim_accepted_within_limit(t["id"], "c", run_id="r1", **kw) == "dispatching"
        assert repo.claim_accepted_within_limit(t["id"], "c", run_id="r2", **kw) == "in_progress"
        assert repo.get_delivery(t["id"], "c")["run_id"] == "r1"

    def test_claim_within_limit_is_atomic_under_concurrency(self, trig_env):
        """Ten concurrent deliveries against a limit of three: exactly three
        claim the dispatching slot. Without the per-trigger lock each request
        counts the same pre-insert total and all ten win."""
        import threading

        from src.repositories import agent_triggers_repo

        t = _created(trig_env)
        repo = agent_triggers_repo()
        since = datetime.now(UTC) - timedelta(hours=1)
        barrier = threading.Barrier(10)
        outcomes: list[str] = []
        lock = threading.Lock()

        def _go(i: int) -> None:
            barrier.wait()
            out = repo.claim_accepted_within_limit(t["id"], f"d{i}", run_id=f"r{i}", limit=3, since=since)
            with lock:
                outcomes.append(out)

        threads = [threading.Thread(target=_go, args=(i,)) for i in range(10)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(timeout=30)
        assert sorted(outcomes) == ["dispatching"] * 3 + ["rate_limited"] * 7
        dispatching = [d for d in repo.list_deliveries(t["id"], limit=20) if d["status"] == "dispatching"]
        assert len(dispatching) == 3

    def test_count_accepted_since(self, trig_env):
        from src.repositories import agent_triggers_repo

        t = _created(trig_env)
        repo = agent_triggers_repo()
        now = datetime.now(UTC)
        repo.claim_delivery(t["id"], "a", status="accepted", run_id="r", received_at=now)
        repo.claim_delivery(t["id"], "b", status="ignored", received_at=now)
        repo.claim_delivery(t["id"], "c", status="accepted", run_id="r", received_at=now - timedelta(hours=2))
        assert repo.count_accepted_since(t["id"], now - timedelta(hours=1)) == 1


def test_a_delivery_for_a_deactivated_owner_starts_no_run(trig_env):
    from src.repositories import agent_triggers_repo, users_repo

    t = _created(trig_env)
    users_repo().update(id="owner1", active=False)

    r = _agnes_fire(trig_env, t, delivery="d-left")

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "agent_owner_deactivated"
    assert _jobs(trig_env) == []
    assert agent_triggers_repo().get_delivery(t["id"], "d-left")["status"] == "owner_deactivated"
    assert agent_triggers_repo().get(t["id"])["last_status"] == "owner_deactivated"
