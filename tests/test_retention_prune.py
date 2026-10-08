"""Track E3 Slice 1: per-trail retention.

Generalizes the B8 ``audit_log`` retention pattern (``tests/test_audit_retention.py``)
to the other unbounded audit/activity trails: ``sync_history``, ``llm_usage``,
``agent_scope_snapshots``, and (design 2026-09-08) ``llm_calls`` — the LLM
observability ledger, Postgres-only. Covers:

  1. ``src/audit_retention.py::prune_trail`` / ``run_retention_sweep`` — the
     generalized dispatcher.
  2. The four new config knobs (``app/instance_config.py``): ``retention.
     sync_history_days``, ``retention.llm_usage_days``, ``retention.
     agent_scope_snapshots_days`` (all default 0 = off), plus ``retention.
     usage_events_days`` reconciled with the pre-existing
     ``USAGE_EVENTS_RETENTION_DAYS`` env var.
  3. ``POST /api/admin/run-retention-prune`` — the scheduler-driven trigger.
  4. Scheduler job registration (``services/scheduler/__main__.py``).
  5. The safe default: with nothing configured, the sweep prunes nothing.

Dual-backend parity for the new repo methods
(``SyncStateRepository.prune_history_older_than``,
``LlmUsageRepository.prune_older_than``,
``AgentsRepository.prune_scope_snapshots_older_than``, and their ``_pg``
siblings) lives in the respective ``tests/db_pg/test_*_contract.py`` files.
This file is DuckDB-only / dispatcher-level, matching
``tests/test_audit_retention.py``'s split.
"""

from __future__ import annotations

import logging

import pytest


# ---------------------------------------------------------------------------
# src/audit_retention.py::prune_trail / run_retention_sweep
# ---------------------------------------------------------------------------


class TestPruneTrail:
    def test_unknown_trail_raises(self):
        from src.audit_retention import prune_trail

        with pytest.raises(ValueError):
            prune_trail("chat_messages", retention_days=30)

    def test_retention_days_zero_is_noop_and_never_touches_repo(self):
        from src.audit_retention import prune_trail

        class _ExplodingRepo:
            def prune_history_older_than(self, days):
                raise AssertionError("repo must not be called when retention_days<=0")

        result = prune_trail("sync_history", retention_days=0, repo=_ExplodingRepo())
        assert result == {"pruned": 0, "skipped": True}

    def test_retention_days_negative_is_noop(self):
        from src.audit_retention import prune_trail

        class _ExplodingRepo:
            def prune_older_than(self, days):
                raise AssertionError("repo must not be called when retention_days<=0")

        result = prune_trail("llm_usage", retention_days=-5, repo=_ExplodingRepo())
        assert result == {"pruned": 0, "skipped": True}

    def test_dispatches_sync_history_to_prune_history_older_than(self):
        from src.audit_retention import prune_trail

        calls = {}

        class _FakeRepo:
            def prune_history_older_than(self, days):
                calls["days"] = days
                return 3

        result = prune_trail("sync_history", retention_days=10, repo=_FakeRepo())
        assert result == {"pruned": 3, "skipped": False}
        assert calls["days"] == 10

    def test_dispatches_llm_usage_to_prune_older_than(self):
        from src.audit_retention import prune_trail

        class _FakeRepo:
            def prune_older_than(self, days):
                return 7

        result = prune_trail("llm_usage", retention_days=10, repo=_FakeRepo())
        assert result == {"pruned": 7, "skipped": False}

    def test_dispatches_agent_scope_snapshots_to_prune_scope_snapshots_older_than(self):
        from src.audit_retention import prune_trail

        class _FakeRepo:
            def prune_scope_snapshots_older_than(self, days):
                return 2

        result = prune_trail("agent_scope_snapshots", retention_days=10, repo=_FakeRepo())
        assert result == {"pruned": 2, "skipped": False}

    def test_dispatches_llm_calls_to_prune_older_than(self):
        from src.audit_retention import prune_trail

        class _FakeRepo:
            def prune_older_than(self, days):
                return 6

        result = prune_trail("llm_calls", retention_days=10, repo=_FakeRepo())
        assert result == {"pruned": 6, "skipped": False}

    def test_dispatches_chat_feedback_to_prune_older_than(self):
        """Review finding: the feedback table had a pruner nobody called, so
        a person's free-text comment about an answer was kept forever with
        no way for an operator to put a clock on it."""
        from src.audit_retention import prune_trail

        class _FakeRepo:
            def prune_older_than(self, days):
                return 4

        result = prune_trail("chat_feedback", retention_days=10, repo=_FakeRepo())
        assert result == {"pruned": 4, "skipped": False}

    def test_chat_feedback_swallows_requires_postgres_backend(self, monkeypatch):
        from src.audit_retention import prune_trail
        from src.repositories import RequiresPostgresBackend

        def _raise():
            raise RequiresPostgresBackend("chat_message_feedback")

        monkeypatch.setattr("src.repositories.chat_message_feedback_repo", _raise)
        result = prune_trail("chat_feedback", retention_days=10)
        assert result == {"pruned": 0, "skipped": False}

    def test_llm_calls_swallows_requires_postgres_backend(self, monkeypatch):
        """The DuckDB backend answer: nothing pruned, never an unhandled
        raise — the ledger simply does not exist there. The pruner resolves
        ``llm_calls_repo()`` itself (no injected repo, so the factory call
        inside ``_prune_llm_calls`` actually runs)."""
        from src.audit_retention import prune_trail
        from src.repositories import RequiresPostgresBackend

        def _raise():
            raise RequiresPostgresBackend("llm_calls")

        monkeypatch.setattr("src.repositories.llm_calls_repo", _raise)
        result = prune_trail("llm_calls", retention_days=10)
        assert result == {"pruned": 0, "skipped": False}

    def test_dispatches_web_journeys_to_prune_older_than(self):
        """web_journey_samples (#2951 phase 1) joins the same sweep, same
        shape as chat_feedback/llm_calls above."""
        from src.audit_retention import prune_trail

        class _FakeRepo:
            def prune_older_than(self, days):
                return 5

        result = prune_trail("web_journeys", retention_days=10, repo=_FakeRepo())
        assert result == {"pruned": 5, "skipped": False}

    def test_web_journeys_swallows_requires_postgres_backend(self, monkeypatch):
        from src.audit_retention import prune_trail
        from src.repositories import RequiresPostgresBackend

        def _raise():
            raise RequiresPostgresBackend("web_journey_samples")

        monkeypatch.setattr("src.repositories.web_journeys_repo", _raise)
        result = prune_trail("web_journeys", retention_days=10)
        assert result == {"pruned": 0, "skipped": False}

    def test_dispatches_client_sessions_to_prune_sessions(self):
        from src.audit_retention import prune_trail

        class _Repo:
            def prune_sessions(self, days):
                self.days = days
                return 4

        repo = _Repo()
        assert prune_trail("client_sessions", retention_days=30, repo=repo) == {"pruned": 4, "skipped": False}
        assert repo.days == 30

    def test_dispatches_notifications_to_the_inbox_repo(self):
        from src.audit_retention import prune_trail

        class _Repo:
            def prune_older_than(self, days):
                assert days == 90
                return 4

        assert prune_trail("notifications", retention_days=90, repo=_Repo()) == {"pruned": 4, "skipped": False}

    def test_dispatches_telemetry_batches_to_drop_batches_before(self):
        from datetime import UTC, datetime, timedelta

        from src.audit_retention import prune_trail

        class _Repo:
            def drop_batches_before(self, day):
                self.day = day
                return 2

        repo = _Repo()
        assert prune_trail("telemetry_batches", retention_days=7, repo=repo) == {"pruned": 2, "skipped": False}
        assert repo.day == (datetime.now(UTC) - timedelta(days=7)).date()

    @pytest.mark.parametrize("trail", ["client_sessions", "telemetry_batches"])
    def test_session_telemetry_trails_swallow_requires_postgres_backend(self, monkeypatch, trail):
        from src.audit_retention import prune_trail
        from src.repositories import RequiresPostgresBackend

        def _raise():
            raise RequiresPostgresBackend("client_sessions")

        monkeypatch.setattr("src.repositories.client_sessions_repo", _raise)
        assert prune_trail(trail, retention_days=7) == {"pruned": 0, "skipped": False}

    def test_uses_repo_factory_by_default(self, monkeypatch):
        from src.audit_retention import prune_trail

        class _FakeRepo:
            def prune_history_older_than(self, days):
                return 5

        monkeypatch.setattr("src.repositories.sync_state_repo", lambda: _FakeRepo())
        result = prune_trail("sync_history", retention_days=10)
        assert result == {"pruned": 5, "skipped": False}

    def test_logs_the_pruned_count(self, caplog):
        from src.audit_retention import prune_trail

        class _FakeRepo:
            def prune_older_than(self, days):
                return 4

        with caplog.at_level(logging.INFO, logger="src.audit_retention"):
            prune_trail("llm_usage", retention_days=30, repo=_FakeRepo())

        assert any("4" in rec.getMessage() and "llm_usage" in rec.getMessage() for rec in caplog.records)


class TestRunRetentionSweep:
    def test_raw_batches_are_dropped_even_when_the_session_prune_fails(self, monkeypatch):
        from src import audit_retention

        dropped = []

        def _fail(days, repo=None):
            raise RuntimeError("session prune failed")

        monkeypatch.setitem(audit_retention._TRAIL_PRUNERS, "client_sessions", _fail)
        monkeypatch.setitem(
            audit_retention._TRAIL_PRUNERS, "telemetry_batches", lambda days, repo=None: dropped.append(days) or 1
        )
        with pytest.raises(RuntimeError):
            audit_retention.run_retention_sweep({"client_sessions": 30, "telemetry_batches": 7})
        assert dropped == [7]

    def test_default_config_prunes_nothing(self):
        """The safe-default proof: an empty windows dict (every trail
        implicitly 0 = keep forever) must not touch any repo at all."""
        from src.audit_retention import run_retention_sweep

        result = run_retention_sweep({})
        assert result == {
            "sync_history": {"pruned": 0, "skipped": True},
            "llm_usage": {"pruned": 0, "skipped": True},
            "agent_scope_snapshots": {"pruned": 0, "skipped": True},
            "llm_calls": {"pruned": 0, "skipped": True},
            "chat_feedback": {"pruned": 0, "skipped": True},
            "web_journeys": {"pruned": 0, "skipped": True},
            "session_transcripts": {"pruned": 0, "skipped": True},
            "client_sessions": {"pruned": 0, "skipped": True},
            "telemetry_batches": {"pruned": 0, "skipped": True},
            "notifications": {"pruned": 0, "skipped": True},
        }

    def test_zero_windows_prunes_nothing(self):
        from src.audit_retention import run_retention_sweep

        result = run_retention_sweep({"sync_history": 0, "llm_usage": 0, "agent_scope_snapshots": 0, "llm_calls": 0})
        assert all(v["skipped"] for v in result.values())
        assert all(v["pruned"] == 0 for v in result.values())

    def test_only_configured_trail_is_pruned(self, monkeypatch):
        from src.audit_retention import run_retention_sweep

        class _FakeSyncRepo:
            def prune_history_older_than(self, days):
                return 9

        class _ExplodingLlmRepo:
            def prune_older_than(self, days):
                raise AssertionError("llm_usage must stay skipped (window=0)")

        class _ExplodingSnapshotRepo:
            def prune_scope_snapshots_older_than(self, days):
                raise AssertionError("agent_scope_snapshots must stay skipped (window=0)")

        monkeypatch.setattr("src.repositories.sync_state_repo", lambda: _FakeSyncRepo())
        monkeypatch.setattr("src.repositories.llm_usage_repo", lambda: _ExplodingLlmRepo())
        monkeypatch.setattr("src.repositories.agents_repo", lambda: _ExplodingSnapshotRepo())

        result = run_retention_sweep({"sync_history": 90})

        assert result["sync_history"] == {"pruned": 9, "skipped": False}
        assert result["llm_usage"] == {"pruned": 0, "skipped": True}
        assert result["agent_scope_snapshots"] == {"pruned": 0, "skipped": True}

    def test_unregistered_trail_key_in_input_is_ignored(self):
        from src.audit_retention import run_retention_sweep

        result = run_retention_sweep({"chat_messages": 30, "sync_history": 0})
        assert "chat_messages" not in result
        assert set(result) == {
            "sync_history",
            "llm_usage",
            "agent_scope_snapshots",
            "llm_calls",
            "chat_feedback",
            "web_journeys",
            "session_transcripts",
            "client_sessions",
            "telemetry_batches",
            "notifications",
        }


# ---------------------------------------------------------------------------
# app/instance_config.py — the four new retention knobs
# ---------------------------------------------------------------------------


class TestRetentionDaysConfig:
    @pytest.mark.parametrize(
        "getter_name,config_key",
        [
            ("get_sync_history_retention_days", "sync_history_days"),
            ("get_llm_usage_retention_days", "llm_usage_days"),
            ("get_agent_scope_snapshots_retention_days", "agent_scope_snapshots_days"),
            ("get_llm_calls_retention_days", "llm_calls_days"),
            ("get_chat_feedback_retention_days", "chat_feedback_days"),
        ],
    )
    def test_default_is_zero(self, monkeypatch, getter_name, config_key):
        import app.instance_config as ic

        monkeypatch.setattr(ic, "get_value", lambda *keys, default=None: default)
        assert getattr(ic, getter_name)() == 0

    @pytest.mark.parametrize(
        "getter_name,config_key",
        [
            ("get_sync_history_retention_days", "sync_history_days"),
            ("get_llm_usage_retention_days", "llm_usage_days"),
            ("get_agent_scope_snapshots_retention_days", "agent_scope_snapshots_days"),
            ("get_llm_calls_retention_days", "llm_calls_days"),
            ("get_chat_feedback_retention_days", "chat_feedback_days"),
        ],
    )
    def test_reads_configured_value(self, monkeypatch, getter_name, config_key):
        import app.instance_config as ic

        def _get_value(*keys, default=None):
            return 45 if keys == ("retention", config_key) else default

        monkeypatch.setattr(ic, "get_value", _get_value)
        assert getattr(ic, getter_name)() == 45

    @pytest.mark.parametrize(
        "getter_name",
        [
            "get_sync_history_retention_days",
            "get_llm_usage_retention_days",
            "get_agent_scope_snapshots_retention_days",
            "get_llm_calls_retention_days",
        ],
    )
    def test_negative_value_clamped_to_zero(self, monkeypatch, getter_name):
        import app.instance_config as ic

        monkeypatch.setattr(ic, "get_value", lambda *keys, default=None: -10)
        assert getattr(ic, getter_name)() == 0

    @pytest.mark.parametrize(
        "getter_name",
        [
            "get_sync_history_retention_days",
            "get_llm_usage_retention_days",
            "get_agent_scope_snapshots_retention_days",
            "get_llm_calls_retention_days",
        ],
    )
    def test_invalid_value_falls_back_to_zero(self, monkeypatch, getter_name):
        import app.instance_config as ic

        monkeypatch.setattr(ic, "get_value", lambda *keys, default=None: "garbage")
        assert getattr(ic, getter_name)() == 0


class TestWebJourneyRetentionDaysConfig:
    """``get_web_journey_retention_days`` (#2951 phase 1) deliberately does
    NOT share the zero-default parametrize above: unlike the opt-in-only
    trails, its rows carry no content and no user id, so its default is a
    bounded 90 days, not 0/off."""

    def test_default_is_ninety(self, monkeypatch):
        import app.instance_config as ic

        monkeypatch.setattr(ic, "get_value", lambda *keys, default=None: default)
        assert ic.get_web_journey_retention_days() == 90

    def test_reads_configured_value(self, monkeypatch):
        import app.instance_config as ic

        def _get_value(*keys, default=None):
            return 30 if keys == ("retention", "web_journeys_days") else default

        monkeypatch.setattr(ic, "get_value", _get_value)
        assert ic.get_web_journey_retention_days() == 30

    def test_negative_value_clamped_to_zero(self, monkeypatch):
        import app.instance_config as ic

        monkeypatch.setattr(ic, "get_value", lambda *keys, default=None: -10)
        assert ic.get_web_journey_retention_days() == 0

    def test_invalid_value_falls_back_to_default(self, monkeypatch):
        import app.instance_config as ic

        monkeypatch.setattr(ic, "get_value", lambda *keys, default=None: "garbage")
        assert ic.get_web_journey_retention_days() == 90


class TestUsageEventsRetentionDaysReconciliation:
    def test_default_is_zero(self, monkeypatch):
        import app.instance_config as ic

        monkeypatch.delenv("USAGE_EVENTS_RETENTION_DAYS", raising=False)
        monkeypatch.setattr(ic, "get_value", lambda *keys, default=None: default)
        assert ic.get_usage_events_retention_days() == 0

    def test_env_var_wins_over_config(self, monkeypatch):
        import app.instance_config as ic

        monkeypatch.setenv("USAGE_EVENTS_RETENTION_DAYS", "7")
        monkeypatch.setattr(ic, "get_value", lambda *keys, default=None: 90)
        assert ic.get_usage_events_retention_days() == 7

    def test_config_used_when_env_var_unset(self, monkeypatch):
        import app.instance_config as ic

        monkeypatch.delenv("USAGE_EVENTS_RETENTION_DAYS", raising=False)

        def _get_value(*keys, default=None):
            return 21 if keys == ("retention", "usage_events_days") else default

        monkeypatch.setattr(ic, "get_value", _get_value)
        assert ic.get_usage_events_retention_days() == 21

    def test_empty_env_var_falls_through_to_config(self, monkeypatch):
        import app.instance_config as ic

        monkeypatch.setenv("USAGE_EVENTS_RETENTION_DAYS", "")

        def _get_value(*keys, default=None):
            return 14 if keys == ("retention", "usage_events_days") else default

        monkeypatch.setattr(ic, "get_value", _get_value)
        assert ic.get_usage_events_retention_days() == 14


# ---------------------------------------------------------------------------
# POST /api/admin/run-retention-prune
# ---------------------------------------------------------------------------


class TestRunRetentionPruneEndpoint:
    def test_default_config_reports_all_skipped_and_deletes_nothing(self, seeded_app, admin_user):
        """The end-to-end safe-default proof: on a freshly-seeded instance
        (no retention.* configured), the endpoint must report every trail
        skipped — nothing pruned. ``web_journeys`` is the one deliberate
        exception (#2951): its default is 90 days, not 0, since the rows it
        prunes carry no content and no user id, so it runs (and reports
        nothing pruned since a DuckDB-backed test instance has no such
        Postgres-only table to touch) rather than sitting off by default."""
        c = seeded_app["client"]
        resp = c.post("/api/admin/run-retention-prune", headers=admin_user)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["ok"] is True
        for trail, trail_result in body["details"].items():
            if trail in ("web_journeys", "telemetry_batches", "notifications"):
                assert trail_result == {"pruned": 0, "skipped": False}
            else:
                assert trail_result == {"pruned": 0, "skipped": True}

    def test_admin_can_trigger_prune_when_configured(self, seeded_app, admin_user, monkeypatch):
        import app.instance_config as ic
        from src.db import get_system_db
        from src.repositories.sync_state import SyncStateRepository

        def _get_value(*keys, default=None):
            return 30 if keys == ("retention", "sync_history_days") else default

        monkeypatch.setattr(ic, "get_value", _get_value)

        sys_conn = get_system_db()
        repo = SyncStateRepository(sys_conn)
        repo.update_sync(table_id="t.old", rows=1, file_size_bytes=10, hash="h1")
        old_hist_id = repo.get_sync_history("t.old")[0]["id"]
        from datetime import datetime, timedelta, timezone

        sys_conn.execute(
            "UPDATE sync_history SET synced_at = ? WHERE id = ?",
            [datetime.now(timezone.utc) - timedelta(days=400), old_hist_id],
        )
        sys_conn.close()

        c = seeded_app["client"]
        resp = c.post("/api/admin/run-retention-prune", headers=admin_user)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["details"]["sync_history"]["skipped"] is False
        assert body["details"]["sync_history"]["pruned"] >= 1
        assert body["details"]["llm_usage"] == {"pruned": 0, "skipped": True}
        assert body["details"]["agent_scope_snapshots"] == {"pruned": 0, "skipped": True}

        check_conn = get_system_db()
        remaining = check_conn.execute("SELECT id FROM sync_history WHERE id = ?", [old_hist_id]).fetchall()
        check_conn.close()
        assert remaining == []

    def test_client_sessions_follow_the_transcript_window_and_batches_keep_seven_days(
        self, seeded_app, admin_user, monkeypatch
    ):
        import app.instance_config as ic

        def _get_value(*keys, default=None):
            return 45 if keys == ("retention", "session_transcripts_days") else default

        seen = {}

        def _sweep(windows):
            seen.update(windows)
            return {}

        monkeypatch.setattr(ic, "get_value", _get_value)
        monkeypatch.setattr("src.audit_retention.run_retention_sweep", _sweep)
        resp = seeded_app["client"].post("/api/admin/run-retention-prune", headers=admin_user)
        assert resp.status_code == 200, resp.text
        assert seen["client_sessions"] == 45 and seen["telemetry_batches"] == 7
        assert seen["notifications"] == 90

    def test_writes_its_own_audit_row(self, seeded_app, admin_user):
        c = seeded_app["client"]
        resp = c.post("/api/admin/run-retention-prune", headers=admin_user)
        assert resp.status_code == 200

        from src.db import get_system_db

        check_conn = get_system_db()
        row = check_conn.execute(
            "SELECT action, resource FROM audit_log WHERE action = 'run_retention_prune' "
            "ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
        check_conn.close()
        assert row is not None
        assert row[1] == "job:retention-prune"

    def test_non_admin_blocked(self, seeded_app, analyst_user):
        c = seeded_app["client"]
        resp = c.post("/api/admin/run-retention-prune", headers=analyst_user)
        assert resp.status_code == 403

    def test_unauth_blocked(self, seeded_app):
        c = seeded_app["client"]
        resp = c.post("/api/admin/run-retention-prune")
        assert resp.status_code == 401


# ---------------------------------------------------------------------------
# Scheduler registration — services/scheduler/__main__.py::build_jobs
# ---------------------------------------------------------------------------


class TestRetentionPruneSchedulerJob:
    def test_retention_prune_job_present(self):
        from services.scheduler.__main__ import build_jobs

        jobs = {j[0]: j for j in build_jobs()}
        assert "retention-prune" in jobs
        name, schedule, endpoint, method, timeout_sec = jobs["retention-prune"][:5]
        assert schedule == "daily 05:45"
        assert endpoint == "/api/admin/run-retention-prune"
        assert method == "POST"

    def test_retention_prune_job_not_a_queued_enqueue_body(self):
        """Cheap DELETEs — runs synchronously via HTTP like audit-prune, not
        routed through the /api/jobs queue (no 6th json_body element)."""
        from services.scheduler.__main__ import build_jobs

        job = next(j for j in build_jobs() if j[0] == "retention-prune")
        assert len(job) == 5

    def test_retention_prune_offset_from_audit_prune(self):
        """Both are cheap DELETE-only jobs; distinct ticks so they never
        compete for the same 30s scheduler window."""
        from services.scheduler.__main__ import build_jobs

        jobs = {j[0]: j for j in build_jobs()}
        assert jobs["audit-prune"][1] != jobs["retention-prune"][1]


class TestSessionTranscriptsRetention:
    def test_the_window_is_off_until_an_admin_sets_one(self, monkeypatch):
        import app.instance_config as ic

        monkeypatch.setattr(ic, "get_value", lambda *keys, default=None: default)
        assert ic.get_session_transcripts_retention_days() == 0

    @pytest.mark.parametrize(("configured", "expected"), [(30, 30), ("45", 45), (-5, 0), ("soon", 0), (None, 0)])
    def test_the_window_reads_retention_session_transcripts_days(self, monkeypatch, configured, expected):
        import app.instance_config as ic

        def _get_value(*keys, default=None):
            return configured if keys == ("retention", "session_transcripts_days") else default

        monkeypatch.setattr(ic, "get_value", _get_value)
        assert ic.get_session_transcripts_retention_days() == expected

    def test_the_window_is_read_on_every_call(self, monkeypatch):
        import app.instance_config as ic

        current = {"days": 30}
        monkeypatch.setattr(ic, "get_value", lambda *keys, default=None: current["days"])
        assert ic.get_session_transcripts_retention_days() == 30
        current["days"] = 7
        assert ic.get_session_transcripts_retention_days() == 7

    def test_the_admin_form_declares_the_field(self):
        from app.api.admin import _KNOWN_FIELDS

        field = _KNOWN_FIELDS["retention"]["session_transcripts_days"]
        assert field["kind"] == "int"
        assert field["default"] == 0

    def test_the_sweep_deletes_expired_transcripts_and_reports_them(self, seeded_app, admin_user, monkeypatch):
        import os
        from datetime import datetime, timedelta, timezone

        import app.instance_config as ic

        session_root = seeded_app["env"]["data_dir"] / "user_sessions"
        monkeypatch.setenv("SESSION_DATA_DIR", str(session_root))
        expired = session_root / "u-1" / "old.jsonl"
        fresh = session_root / "u-1" / "new.jsonl"
        expired.parent.mkdir(parents=True)
        expired.write_text('{"type": "user"}\n')
        fresh.write_text('{"type": "user"}\n')
        long_ago = (datetime.now(timezone.utc) - timedelta(days=90)).timestamp()
        os.utime(expired, (long_ago, long_ago))

        def _get_value(*keys, default=None):
            return 30 if keys == ("retention", "session_transcripts_days") else default

        monkeypatch.setattr(ic, "get_value", _get_value)

        resp = seeded_app["client"].post("/api/admin/run-retention-prune", headers=admin_user)

        assert resp.status_code == 200, resp.text
        assert resp.json()["details"]["session_transcripts"] == {"pruned": 1, "skipped": False}
        assert not expired.exists()
        assert fresh.exists()
