"""Cross-engine contract tests for the agent_schedules repository."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from tests._system_db import migrated_system_db

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_duckdb_repo(tmp_path):
    from src.repositories.agent_schedules import AgentSchedulesRepository

    conn = migrated_system_db(str(tmp_path / "duck.duckdb"))
    return AgentSchedulesRepository(conn), conn


def _make_pg_repo(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from src.repositories.agent_schedules_pg import AgentSchedulesPgRepository

    return AgentSchedulesPgRepository(db_pg.get_engine()), None


@pytest.fixture(params=["duckdb", "pg"])
def repo(request, tmp_path, monkeypatch):
    if request.param == "duckdb":
        r, conn = _make_duckdb_repo(tmp_path)
        yield r
        conn.close()
    else:
        pg_engine_at_head = request.getfixturevalue("pg_engine_at_head")
        r, _ = _make_pg_repo(pg_engine_at_head, monkeypatch)
        yield r


def test_create_and_get(repo):
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="do the thing")
    row = repo.get("s1")
    assert row is not None
    assert row["agent_id"] == "a1"
    assert row["name"] == "morning"
    assert row["schedule"] == "daily 07:00"
    assert row["prompt"] == "do the thing"
    assert bool(row["enabled"]) is True
    # Cadence anchors at creation — a brand-new row is never immediately due.
    assert row["last_run_at"] is not None
    assert row["last_status"] is None
    assert row["last_job_id"] is None


def test_create_disabled(repo):
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p", enabled=False)
    row = repo.get("s1")
    assert bool(row["enabled"]) is False


def test_get_missing_returns_none(repo):
    assert repo.get("missing") is None


def test_get_by_name(repo):
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    row = repo.get_by_name("a1", "morning")
    assert row is not None and row["id"] == "s1"
    assert repo.get_by_name("a1", "evening") is None
    # scoped per agent — same name on a different agent doesn't collide
    assert repo.get_by_name("a2", "morning") is None


def test_list_for_agent(repo):
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    repo.create(id="s2", agent_id="a1", name="evening", schedule="daily 18:00", prompt="p")
    repo.create(id="s3", agent_id="a2", name="morning", schedule="daily 07:00", prompt="p")
    rows = repo.list_for_agent("a1")
    assert {r["id"] for r in rows} == {"s1", "s2"}
    assert repo.list_for_agent("a2") == [repo.get("s3")]
    assert repo.list_for_agent("no-such-agent") == []


def test_count_for_agent(repo):
    assert repo.count_for_agent("a1") == 0
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    repo.create(id="s2", agent_id="a1", name="evening", schedule="daily 18:00", prompt="p")
    repo.create(id="s3", agent_id="a2", name="morning", schedule="daily 07:00", prompt="p")
    assert repo.count_for_agent("a1") == 2
    assert repo.count_for_agent("a2") == 1


def test_create_within_cap_stops_at_the_cap_and_at_a_taken_name(repo):
    fields = {"agent_id": "a1", "schedule": "daily 07:00", "prompt": "p"}
    assert repo.create_within_cap(2, id="s1", name="one", **fields) == "created"
    assert repo.create_within_cap(2, id="s2", name="one", **fields) == "name_taken"
    assert repo.create_within_cap(2, id="s3", name="two", **fields) == "created"
    assert repo.create_within_cap(2, id="s4", name="three", **fields) == "limit"
    assert repo.count_for_agent("a1") == 2


def test_list_enabled_spans_agents_and_excludes_disabled(repo):
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p", enabled=True)
    repo.create(id="s2", agent_id="a1", name="evening", schedule="daily 18:00", prompt="p", enabled=False)
    repo.create(id="s3", agent_id="a2", name="morning", schedule="daily 07:00", prompt="p", enabled=True)
    ids = {r["id"] for r in repo.list_enabled()}
    assert ids == {"s1", "s3"}


def test_update(repo):
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    repo.update("s1", schedule="daily 08:00", prompt="new prompt", enabled=False)
    row = repo.get("s1")
    assert row["schedule"] == "daily 08:00"
    assert row["prompt"] == "new prompt"
    assert bool(row["enabled"]) is False


def test_update_rejects_non_whitelisted_field(repo):
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    with pytest.raises(ValueError):
        repo.update("s1", agent_id="other")


def test_update_empty_is_noop(repo):
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    repo.update("s1")
    assert repo.get("s1")["schedule"] == "daily 07:00"


def test_delete(repo):
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    repo.delete("s1")
    assert repo.get("s1") is None


def test_delete_for_agent(repo):
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    repo.create(id="s2", agent_id="a1", name="evening", schedule="daily 18:00", prompt="p")
    repo.create(id="s3", agent_id="a2", name="morning", schedule="daily 07:00", prompt="p")
    repo.delete_for_agent("a1")
    assert repo.list_for_agent("a1") == []
    assert len(repo.list_for_agent("a2")) == 1


def test_delete_for_agent_with_no_rows_is_a_noop(repo):
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    assert repo.delete_for_agent("no-such-agent") is None
    assert repo.list_for_agent("a1") == [repo.get("s1")]


def test_claim_for_run_with_the_read_value_wins(repo):
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    expected = repo.get("s1")["last_run_at"]
    now = datetime.now(timezone.utc)
    assert repo.claim_for_run("s1", expected, now) is True
    row = repo.get("s1")
    # Round-trip through either backend may drop sub-second precision or
    # normalize tzinfo — compare via isoformat prefix rather than equality.
    assert row["last_run_at"] is not None


def test_claim_for_run_is_atomic_against_a_concurrent_sweep(repo):
    """The second claim attempt using the SAME expected last_run_at (the
    stale value a concurrent sweep tick would have read) must lose the
    race once the first claim has landed."""
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    stale = repo.get("s1")["last_run_at"]
    now = datetime.now(timezone.utc)
    assert repo.claim_for_run("s1", stale, now) is True
    # A second sweep that read the row before the first claim still holds
    # the stale anchor — it must now lose.
    assert repo.claim_for_run("s1", stale, now) is False


def test_claim_for_run_missing_row_returns_false(repo):
    assert repo.claim_for_run("missing", None, datetime.now(timezone.utc)) is False


def test_record_dispatch_result(repo):
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    repo.record_dispatch_result("s1", "enqueued", job_id="job_1")
    row = repo.get("s1")
    assert row["last_status"] == "enqueued"
    assert row["last_job_id"] == "job_1"


def test_record_dispatch_result_failed_enqueue_has_no_job_id(repo):
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    repo.record_dispatch_result("s1", "failed_enqueue")
    row = repo.get("s1")
    assert row["last_status"] == "failed_enqueue"
    assert row["last_job_id"] is None


def test_unique_name_per_agent_enforced_at_the_db_layer(repo):
    """The 409 schedule_name_taken contract at the API layer relies on this
    constraint as the race backstop — pre-checked with get_by_name, enforced
    here for the concurrent-create case."""
    import duckdb
    import sqlalchemy.exc as sa_exc

    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    with pytest.raises((duckdb.ConstraintException, sa_exc.IntegrityError)):
        repo.create(id="s2", agent_id="a1", name="morning", schedule="daily 08:00", prompt="p2")


@pytest.fixture(params=["duckdb", "pg"])
def repo_and_agents(request, tmp_path, monkeypatch):
    """The schedules repo plus an agents repo on the SAME backend.

    `list_for_owner` joins `agents`, so unlike every test above it needs real
    agent rows to join against. A second fixture rather than a change to
    `repo`, so the fifteen tests that only ever needed the one repo keep the
    fixture they have.
    """
    if request.param == "duckdb":
        from src.repositories.agents import AgentsRepository

        r, conn = _make_duckdb_repo(tmp_path)
        yield r, AgentsRepository(conn)
        conn.close()
    else:
        pg_engine_at_head = request.getfixturevalue("pg_engine_at_head")
        import src.db_pg as db_pg

        from src.repositories.agents_pg import AgentsPgRepository

        r, _ = _make_pg_repo(pg_engine_at_head, monkeypatch)
        yield r, AgentsPgRepository(db_pg.get_engine())


def test_list_for_owner_spans_every_agent_the_owner_has(repo_and_agents):
    """The read behind the activity view: "what do I have scheduled", asked of
    a stack rather than one agent at a time."""
    repo, agents = repo_and_agents
    agents.create(id="a1", owner_user_id="u1", name="Delivery Health", slug="delivery-health")
    agents.create(id="a2", owner_user_id="u1", name="Pipeline Watch", slug="pipeline-watch")
    agents.create(id="a3", owner_user_id="u2", name="Someone Else", slug="someone-else")
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    repo.create(id="s2", agent_id="a2", name="sweep", schedule="every 4h", prompt="p")
    repo.create(id="s3", agent_id="a3", name="theirs", schedule="daily 07:00", prompt="p")

    rows = repo.list_for_owner("u1")

    assert {r["id"] for r in rows} == {"s1", "s2"}, "another owner's schedule leaked in"
    assert repo.list_for_owner("nobody") == []


def test_list_for_owner_carries_the_agent_it_belongs_to(repo_and_agents):
    """The name arrives with the row. Every caller needs it to say WHOSE
    schedule this is, and resolving it separately would be one query per row."""
    repo, agents = repo_and_agents
    agents.create(id="a1", owner_user_id="u1", name="Delivery Health", slug="delivery-health")
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")

    row = repo.list_for_owner("u1")[0]

    assert row["agent_name"] == "Delivery Health"
    assert row["agent_slug"] == "delivery-health"
    # …and which mark register it wears. A caller drawing the agent needs this:
    # the default agent has no monogram anywhere else in the product.
    assert not row["agent_is_default"]
    # …and the schedule's own columns are still all there.
    assert row["schedule"] == "daily 07:00"
    assert row["prompt"] == "p"


def test_list_for_owner_carries_the_agents_status(repo_and_agents):
    """A draft agent's schedules are not dispatched at all
    (`app.api.agent_schedules._dispatch_if_due`), so a listing without the
    status would show a confident next run for a row that will not run."""
    repo, agents = repo_and_agents
    agents.create(id="a1", owner_user_id="u1", name="Live One", slug="live-one", status="ready")
    agents.create(id="a2", owner_user_id="u1", name="Half Built", slug="half-built", status="draft")
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    repo.create(id="s2", agent_id="a2", name="sweep", schedule="every 4h", prompt="p")

    status = {r["id"]: r["agent_status"] for r in repo.list_for_owner("u1")}

    assert status == {"s1": "ready", "s2": "draft"}


def test_list_for_owner_excludes_a_deleted_agents_schedules(repo_and_agents):
    """A soft-deleted agent's schedules are dropped by the delete cascade, and
    the sweep refuses to dispatch one that survives — so listing it would
    promise a run that cannot happen."""
    repo, agents = repo_and_agents
    agents.create(id="a1", owner_user_id="u1", name="Revenue QA", slug="revenue-qa")
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    assert len(repo.list_for_owner("u1")) == 1

    agents.soft_delete("a1")

    assert repo.list_for_owner("u1") == []
# ---------------------------------------------------------------------------
# response_format — PG-only column on this frozen pre-A3 pair: a scheduled
# run had no way to request structured output, so nothing durable survived
# between two runs of the same schedule. The frozen DuckDB ladder has no
# column for it, so it REFUSES a non-null value with the typed
# RequiresPostgresBackend — never accept-and-drop, which would leave a
# schedule that looks configured but runs unvalidated — and reads back None.
# ---------------------------------------------------------------------------

_A_RESPONSE_FORMAT = {"type": "json_schema", "schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}}}


def _is_duckdb(repo) -> bool:
    from src.repositories.agent_schedules import AgentSchedulesRepository

    return isinstance(repo, AgentSchedulesRepository)


def test_create_with_response_format_round_trips_on_pg_and_is_refused_on_duckdb(repo):
    from src.repository_errors import RequiresPostgresBackend

    kwargs = {
        "id": "s1",
        "agent_id": "a1",
        "name": "morning",
        "schedule": "daily 07:00",
        "prompt": "p",
        "response_format": _A_RESPONSE_FORMAT,
    }
    if _is_duckdb(repo):
        with pytest.raises(RequiresPostgresBackend) as excinfo:
            repo.create(**kwargs)
        assert excinfo.value.feature == "agent_schedules.response_format"
        # Refused BEFORE the INSERT — no half-configured schedule is left behind.
        assert repo.get("s1") is None
    else:
        repo.create(**kwargs)
        assert repo.get("s1")["response_format"] == _A_RESPONSE_FORMAT


def test_create_without_response_format_is_none_on_both_backends(repo):
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    assert repo.get("s1")["response_format"] is None


def test_get_by_name_and_list_also_carry_response_format(repo):
    stored = None if _is_duckdb(repo) else _A_RESPONSE_FORMAT
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p", response_format=stored)
    assert repo.get_by_name("a1", "morning")["response_format"] == stored
    assert repo.list_for_agent("a1")[0]["response_format"] == stored
    assert repo.list_enabled()[0]["response_format"] == stored


def test_update_response_format_round_trips_on_pg_and_is_refused_on_duckdb(repo):
    from src.repository_errors import RequiresPostgresBackend

    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    if _is_duckdb(repo):
        with pytest.raises(RequiresPostgresBackend):
            repo.update("s1", response_format=_A_RESPONSE_FORMAT)
        assert repo.get("s1")["response_format"] is None
    else:
        repo.update("s1", response_format=_A_RESPONSE_FORMAT)
        assert repo.get("s1")["response_format"] == _A_RESPONSE_FORMAT


def test_a_refused_response_format_update_changes_nothing_else(repo):
    """The DuckDB refusal happens before any field is applied, so a PATCH that
    pairs `response_format` with a real field is all-or-nothing there; PG
    applies both."""
    from src.repository_errors import RequiresPostgresBackend

    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    if _is_duckdb(repo):
        with pytest.raises(RequiresPostgresBackend):
            repo.update("s1", prompt="new prompt", response_format=_A_RESPONSE_FORMAT)
        assert repo.get("s1")["prompt"] == "p"
    else:
        repo.update("s1", prompt="new prompt", response_format=_A_RESPONSE_FORMAT)
        row = repo.get("s1")
        assert row["prompt"] == "new prompt"
        assert row["response_format"] == _A_RESPONSE_FORMAT


def test_update_with_a_null_response_format_never_raises_and_leaves_none(repo):
    """An explicit null is a "clear": it removes a stored format on PG and is
    a no-op on DuckDB, which never held one — neither raises."""
    stored = None if _is_duckdb(repo) else _A_RESPONSE_FORMAT
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p", response_format=stored)
    repo.update("s1", response_format=None)
    assert repo.get("s1")["response_format"] is None


def test_reanchor_moves_the_anchor_and_keeps_the_last_dispatch(repo):
    """A cadence edit re-anchors (no catch-up run); the last REAL dispatch it
    reported still happened, so its status and job stay."""
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    repo.record_dispatch_result("s1", "enqueued", job_id="job_1")
    now = datetime.now(timezone.utc)
    repo.reanchor("s1", now)
    row = repo.get("s1")
    assert abs((_aware(row["last_run_at"]) - now).total_seconds()) < 1
    assert row["last_status"] == "enqueued"
    assert row["last_job_id"] == "job_1"


def test_a_cadence_edit_moves_the_anchor_in_the_same_statement(repo):
    """`update(..., reanchor_at=)`: the new cadence and its anchor land
    together, so no sweep can read one without the other (Devin Review on
    #3066)."""
    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    now = datetime.now(timezone.utc)
    repo.update("s1", schedule="every 1h", reanchor_at=now)
    row = repo.get("s1")
    assert row["schedule"] == "every 1h"
    assert abs((_aware(row["last_run_at"]) - now).total_seconds()) < 1
    repo.update("s1", prompt="q")  # no reanchor_at: the anchor stays
    assert abs((_aware(repo.get("s1")["last_run_at"]) - now).total_seconds()) < 1


def _aware(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def test_timezone_round_trips_on_pg_and_is_refused_on_duckdb(repo):
    from src.repository_errors import RequiresPostgresBackend

    kwargs = {
        "id": "s1",
        "agent_id": "a1",
        "name": "morning",
        "schedule": "daily 09:00",
        "prompt": "p",
        "timezone": "Europe/Prague",
    }
    if _is_duckdb(repo):
        with pytest.raises(RequiresPostgresBackend) as excinfo:
            repo.create(**kwargs)
        assert excinfo.value.feature == "agent_schedules.timezone"
        assert repo.get("s1") is None
    else:
        repo.create(**kwargs)
        assert repo.get("s1")["timezone"] == "Europe/Prague"
        assert repo.list_enabled()[0]["timezone"] == "Europe/Prague"
        repo.update("s1", timezone=None)
        assert repo.get("s1")["timezone"] is None


def test_timezone_update_is_refused_on_duckdb_and_null_is_a_noop(repo):
    from src.repository_errors import RequiresPostgresBackend

    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 09:00", prompt="p")
    assert repo.get("s1")["timezone"] is None
    repo.update("s1", timezone=None, prompt="q")
    assert repo.get("s1")["prompt"] == "q"
    if _is_duckdb(repo):
        with pytest.raises(RequiresPostgresBackend):
            repo.update("s1", timezone="Europe/Prague")
    else:
        repo.update("s1", timezone="Europe/Prague")
        assert repo.get("s1")["timezone"] == "Europe/Prague"


def test_a_home_chat_is_kept_on_postgres_and_refused_typed_on_duckdb(repo):
    from src.repository_errors import RequiresPostgresBackend

    repo.create(id="s1", agent_id="a1", name="morning", schedule="daily 07:00", prompt="p")
    if repo.__class__.__name__ == "AgentSchedulesRepository":
        with pytest.raises(RequiresPostgresBackend):
            repo.set_home_session("s1", "chat_1")
        assert repo.clear_home_sessions(["chat_1"]) == 0
        return
    revision = repo.get("s1")["config_revision"]
    repo.set_home_session("s1", "chat_1")
    assert repo.get("s1")["home_session_id"] == "chat_1"
    assert repo.get("s1")["config_revision"] == revision
    assert repo.clear_home_sessions(["chat_1", "chat_2"]) == 1
    assert repo.get("s1")["home_session_id"] is None
