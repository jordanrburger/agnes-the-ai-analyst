"""PG-side tests for ``UsageTurnsPgRepository`` — per-assistant-turn token rows.

PG-ONLY by construction (A3 PG-first ratchet — CLAUDE.md -> "Dual-backend
discipline"): ``usage_turns`` is a brand-new app-state table, so there is no
DuckDB sibling to parametrize against and no cross-engine contract test to
write. Shaped after ``tests/db_pg/test_resource_source_tags_pg.py`` — alembic
upgrade head, then drive the repository directly.

The load-bearing property here is IDEMPOTENCE: the usage processor re-walks a
session file every time its hash changes and the chat manager may retry a
persist, so the same ``(session_file, turn_uuid)`` arrives more than once.
Without the unique key + ``ON CONFLICT DO NOTHING`` every re-process would
double-count a user's tokens.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, time, timedelta

import pytest
import sqlalchemy as sa

from src.repositories.usage_pg import UsagePgRepository
from tests._wait import wait_until


@pytest.fixture
def repo(pg_engine_with_schema):
    """Module-scoped ``alembic upgrade head`` (conftest), not per-test.

    Replaying the whole revision chain for each of this file's tests costs
    ~4 s apiece and pushed the per-item pytest-timeout over its 60 s budget
    under xdist. The autouse ``_truncate_pg_user_tables`` fixture still gives
    every test an empty ``usage_turns``, so isolation is unchanged.
    """
    from src.repositories.usage_turns_pg import UsageTurnsPgRepository

    return UsageTurnsPgRepository(pg_engine_with_schema)


def _turn(**over):
    row = {
        "session_file": "u1/s1.jsonl",
        "session_id": "s1",
        "user_id": "u1",
        "surface": "claude_code",
        "turn_uuid": "t1",
        "parent_uuid": None,
        "model": "claude-opus-5",
        "input_tokens": 100,
        "output_tokens": 200,
        "cache_read_tokens": 300,
        "cache_creation_tokens": 40,
        "occurred_at": datetime(2026, 8, 31, 10, 0, tzinfo=UTC),
        "processor_version": 10,
        "agent": None,
    }
    row.update(over)
    return row


def test_insert_batch_returns_the_number_of_rows_stored(repo):
    assert repo.insert_batch([_turn(turn_uuid="t1"), _turn(turn_uuid="t2")]) == 2
    assert len(repo.list_for_session_file("u1/s1.jsonl")) == 2


def test_reinserting_the_same_turn_stores_nothing_new(repo):
    """Re-processing a session file must not double-count its tokens."""
    repo.insert_batch([_turn(turn_uuid="t1"), _turn(turn_uuid="t2")])

    assert repo.insert_batch([_turn(turn_uuid="t1"), _turn(turn_uuid="t2")]) == 0
    rows = repo.list_for_session_file("u1/s1.jsonl")
    assert len(rows) == 2
    totals = repo.totals_for_user("u1", None)
    assert totals["input_tokens"] == 200
    assert totals["output_tokens"] == 400


def test_a_mixed_rerun_stores_only_the_turns_that_are_new(repo):
    """The realistic re-process: a session grew by one turn since last tick."""
    repo.insert_batch([_turn(turn_uuid="t1")])

    assert repo.insert_batch([_turn(turn_uuid="t1"), _turn(turn_uuid="t2")]) == 1
    assert {r["turn_uuid"] for r in repo.list_for_session_file("u1/s1.jsonl")} == {"t1", "t2"}


def test_the_same_turn_uuid_in_a_different_session_file_is_a_different_turn(repo):
    """The unique key is the PAIR — chat surfaces mint their own uuids and two
    files may legitimately collide on one."""
    repo.insert_batch([_turn(turn_uuid="t1"), _turn(session_file="u1/s2.jsonl", session_id="s2", turn_uuid="t1")])

    assert len(repo.list_for_session_file("u1/s1.jsonl")) == 1
    assert len(repo.list_for_session_file("u1/s2.jsonl")) == 1


def test_an_empty_batch_is_a_no_op(repo):
    assert repo.insert_batch([]) == 0


def test_supersede_drops_rows_an_older_processor_version_wrote_that_the_session_no_longer_yields(repo):
    repo.insert_batch(
        [
            _turn(turn_uuid="t1", processor_version=11),
            _turn(turn_uuid="t1-line-2", processor_version=11),
            _turn(turn_uuid="t1-line-3", processor_version=11),
        ]
    )

    result = repo.supersede_for_session_file(
        "u1/s1.jsonl",
        [_turn(turn_uuid="t1", processor_version=12), _turn(turn_uuid="t2", processor_version=12)],
        surface="claude_code",
        processor_version=12,
    )

    assert result == {"inserted": 1, "removed": 2, "elsewhere": []}
    assert {r["turn_uuid"] for r in repo.list_for_session_file("u1/s1.jsonl")} == {"t1", "t2"}


def test_supersede_from_an_older_snapshot_keeps_turns_the_same_version_already_wrote(repo):
    repo.insert_batch([_turn(turn_uuid="t1", processor_version=12), _turn(turn_uuid="t2", processor_version=12)])

    result = repo.supersede_for_session_file(
        "u1/s1.jsonl", [_turn(turn_uuid="t1", processor_version=12)], surface="claude_code", processor_version=12
    )

    assert result == {"inserted": 0, "removed": 0, "elsewhere": []}
    assert {r["turn_uuid"] for r in repo.list_for_session_file("u1/s1.jsonl")} == {"t1", "t2"}


def test_supersede_keeps_the_rows_it_already_has(repo):
    repo.insert_batch([_turn(turn_uuid="t1", processor_version=11)])
    (before,) = repo.list_for_session_file("u1/s1.jsonl")

    result = repo.supersede_for_session_file(
        "u1/s1.jsonl", [_turn(turn_uuid="t1", processor_version=12)], surface="claude_code", processor_version=12
    )

    assert result == {"inserted": 0, "removed": 0, "elsewhere": []}
    (after,) = repo.list_for_session_file("u1/s1.jsonl")
    assert (after["id"], after["extracted_at"]) == (before["id"], before["extracted_at"])


def test_supersede_is_scoped_to_one_session_and_one_surface(repo):
    repo.insert_batch(
        [
            _turn(turn_uuid="stale", processor_version=11),
            _turn(turn_uuid="live", surface="web", processor_version=0),
            _turn(session_file="u1/s2.jsonl", session_id="s2", turn_uuid="elsewhere", processor_version=11),
        ]
    )

    result = repo.supersede_for_session_file(
        "u1/s1.jsonl", [_turn(turn_uuid="t1", processor_version=12)], surface="claude_code", processor_version=12
    )

    assert result == {"inserted": 1, "removed": 1, "elsewhere": []}
    assert {r["turn_uuid"] for r in repo.list_for_session_file("u1/s1.jsonl")} == {"t1", "live"}
    assert [r["turn_uuid"] for r in repo.list_for_session_file("u1/s2.jsonl")] == ["elsewhere"]


def test_supersede_with_no_turns_removes_only_what_older_versions_wrote(repo):
    repo.insert_batch([_turn(turn_uuid="t1", processor_version=11), _turn(turn_uuid="t2", processor_version=12)])

    result = repo.supersede_for_session_file("u1/s1.jsonl", [], surface="claude_code", processor_version=12)

    assert result == {"inserted": 0, "removed": 1, "elsewhere": []}
    assert [r["turn_uuid"] for r in repo.list_for_session_file("u1/s1.jsonl")] == ["t2"]


def test_supersede_refuses_rows_of_another_session(repo):
    with pytest.raises(ValueError):
        repo.supersede_for_session_file(
            "u1/s1.jsonl",
            [_turn(session_file="u1/s2.jsonl", turn_uuid="t1")],
            surface="claude_code",
            processor_version=12,
        )


def _fork_turn(**over):
    return _turn(session_file="u1/fork.jsonl", session_id="fork", **over)


def _supersede(repo, session_file, rows, *, user_id="u1"):
    return repo.supersede_for_session_file(
        session_file, rows, surface="claude_code", processor_version=13, user_id=user_id
    )


def test_a_turn_another_session_of_the_user_already_holds_is_not_recorded_again(repo):
    repo.insert_batch([_turn(turn_uuid="t1"), _turn(turn_uuid="t2")])

    result = _supersede(
        repo, "u1/fork.jsonl", [_fork_turn(turn_uuid="t1"), _fork_turn(turn_uuid="t2"), _fork_turn(turn_uuid="t3")]
    )

    assert result == {"inserted": 1, "removed": 0, "elsewhere": ["t1", "t2"]}
    assert [r["turn_uuid"] for r in repo.list_for_session_file("u1/fork.jsonl")] == ["t3"]
    assert {r["turn_uuid"] for r in repo.list_for_session_file("u1/s1.jsonl")} == {"t1", "t2"}


def test_the_session_that_holds_a_turn_keeps_it_when_reprocessed(repo):
    repo.insert_batch([_turn(turn_uuid="t1")])
    _supersede(repo, "u1/fork.jsonl", [_fork_turn(turn_uuid="t1")])

    result = _supersede(repo, "u1/s1.jsonl", [_turn(turn_uuid="t1")])

    assert result == {"inserted": 0, "removed": 0, "elsewhere": []}
    assert [r["turn_uuid"] for r in repo.list_for_session_file("u1/s1.jsonl")] == ["t1"]
    assert repo.list_for_session_file("u1/fork.jsonl") == []


def test_a_holder_keeps_its_turn_even_when_its_name_sorts_last(repo):
    repo.insert_batch([_turn(session_file="u1/zzz.jsonl", turn_uuid="t1")])

    result = _supersede(repo, "u1/aaa.jsonl", [_turn(session_file="u1/aaa.jsonl", turn_uuid="t1")])

    assert result["elsewhere"] == ["t1"]
    assert [r["turn_uuid"] for r in repo.list_for_session_file("u1/zzz.jsonl")] == ["t1"]


@pytest.mark.parametrize("written_by_version", [12, 13])
@pytest.mark.parametrize("order", [("u1/fork.jsonl", "u1/s1.jsonl"), ("u1/s1.jsonl", "u1/fork.jsonl")])
def test_a_turn_two_sessions_both_hold_goes_to_the_one_that_sorts_first(repo, order, written_by_version):
    rows = {
        "u1/s1.jsonl": [_turn(turn_uuid="t1", processor_version=written_by_version)],
        "u1/fork.jsonl": [_fork_turn(turn_uuid="t1", processor_version=written_by_version)],
    }
    repo.insert_batch([*rows["u1/s1.jsonl"], *rows["u1/fork.jsonl"]])

    for session_file in order:
        _supersede(repo, session_file, rows[session_file])

    assert [r["turn_uuid"] for r in repo.list_for_session_file("u1/fork.jsonl")] == ["t1"]
    assert repo.list_for_session_file("u1/s1.jsonl") == []
    assert repo.totals_for_user("u1", None)["turns"] == 1


def test_a_turn_held_by_another_user_or_surface_does_not_count_as_held(repo):
    repo.insert_batch(
        [
            _turn(session_file="u2/s1.jsonl", user_id="u2", turn_uuid="t1"),
            _turn(session_file="chat-1.jsonl", surface="web", turn_uuid="t1"),
            _turn(session_file="orphan/s1.jsonl", user_id=None, turn_uuid="t1"),
        ]
    )

    result = _supersede(repo, "u1/s1.jsonl", [_turn(turn_uuid="t1")])

    assert result == {"inserted": 1, "removed": 0, "elsewhere": []}


def test_without_a_user_every_turn_of_the_session_is_recorded(repo):
    repo.insert_batch([_turn(session_file="orphan/a.jsonl", user_id=None, turn_uuid="t1")])

    result = _supersede(
        repo, "orphan/b.jsonl", [_turn(session_file="orphan/b.jsonl", user_id=None, turn_uuid="t1")], user_id=None
    )

    assert result == {"inserted": 1, "removed": 0, "elsewhere": []}


def test_a_turn_with_no_timestamp_held_elsewhere_is_still_found(repo):
    repo.insert_batch([_turn(turn_uuid="untimed", occurred_at=None), _turn(turn_uuid="timed")])

    result = _supersede(
        repo, "u1/fork.jsonl", [_fork_turn(turn_uuid="untimed", occurred_at=None), _fork_turn(turn_uuid="timed")]
    )

    assert result["elsewhere"] == ["timed", "untimed"]


def test_a_turn_held_elsewhere_is_found_whatever_timestamp_its_row_carries(repo):
    repo.insert_batch([_turn(turn_uuid="t1", occurred_at=datetime(2020, 1, 1, tzinfo=UTC))])

    result = _supersede(repo, "u1/fork.jsonl", [_fork_turn(turn_uuid="t1")])

    assert result["elsewhere"] == ["t1"]


def test_turns_recorded_elsewhere_answers_without_writing(repo):
    repo.insert_batch([_turn(turn_uuid="t1")])

    held = repo.turns_recorded_elsewhere("u1/fork.jsonl", ["t1", "t3"], user_id="u1", surface="claude_code")

    assert held == {"t1"}
    assert repo.list_for_session_file("u1/fork.jsonl") == []


def test_omitted_columns_fall_back_to_their_defaults(repo):
    """A caller that only knows the identity of a turn still writes a legal
    row: tokens default to 0 and the surface to Claude Code."""
    assert repo.insert_batch([{"session_file": "u2/s9.jsonl", "turn_uuid": "t9"}]) == 1

    (row,) = repo.list_for_session_file("u2/s9.jsonl")
    assert row["surface"] == "claude_code"
    assert row["input_tokens"] == 0
    assert row["cache_read_tokens"] == 0
    assert row["processor_version"] == 0
    assert row["model"] is None
    assert row["occurred_at"] is None
    assert row["id"]


def test_list_for_session_file_is_scoped_and_time_ordered(repo):
    base = datetime(2026, 8, 31, 10, 0, tzinfo=UTC)
    repo.insert_batch(
        [
            _turn(turn_uuid="second", occurred_at=base + timedelta(minutes=5)),
            _turn(turn_uuid="first", occurred_at=base),
            _turn(session_file="u1/other.jsonl", turn_uuid="elsewhere"),
        ]
    )

    rows = repo.list_for_session_file("u1/s1.jsonl")
    assert [r["turn_uuid"] for r in rows] == ["first", "second"]
    assert repo.list_for_session_file("u1/nope.jsonl") == []


def test_occurred_at_accepts_an_iso_string(repo):
    """The Claude Code processor reads the jsonl event ``timestamp`` verbatim —
    an ISO-8601 string, including the trailing ``Z`` form.

    Compared as an instant, not as text: the column is ``timestamptz``, so
    the value comes back rendered in the connection's timezone (a run in
    UTC+2 reads ``12:00+02:00``). Same moment, different rendering — asserting
    on the string would fail depending on where the test runs."""
    repo.insert_batch([_turn(occurred_at="2026-08-31T10:00:00Z")])

    (row,) = repo.list_for_session_file("u1/s1.jsonl")
    assert datetime.fromisoformat(row["occurred_at"]) == datetime(2026, 8, 31, 10, 0, tzinfo=UTC)


def test_cache_totals_for_session_file_sums_both_cache_columns(repo):
    repo.insert_batch(
        [
            _turn(turn_uuid="t1", cache_read_tokens=300, cache_creation_tokens=40),
            _turn(turn_uuid="t2", cache_read_tokens=7, cache_creation_tokens=3),
            _turn(session_file="u1/other.jsonl", turn_uuid="t3", cache_read_tokens=999, cache_creation_tokens=999),
        ]
    )

    assert repo.cache_totals_for_session_file("u1/s1.jsonl") == {
        "cache_read_tokens": 307,
        "cache_creation_tokens": 43,
    }


def test_cache_totals_for_an_unknown_session_file_are_zero_not_none(repo):
    """The chat-summary overlay reads this for every session — a missing file
    must be a measured zero, never a ``None`` that poisons an addition."""
    assert repo.cache_totals_for_session_file("nobody/none.jsonl") == {
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
    }


def test_totals_for_user_groups_by_model(repo):
    repo.insert_batch(
        [
            _turn(turn_uuid="t1", model="claude-opus-5", input_tokens=10, output_tokens=1),
            _turn(turn_uuid="t2", model="claude-opus-5", input_tokens=5, output_tokens=2),
            _turn(turn_uuid="t3", model="claude-haiku-4", input_tokens=1, output_tokens=1),
            _turn(turn_uuid="t4", user_id="other", model="claude-opus-5", input_tokens=999, output_tokens=999),
        ]
    )

    totals = repo.totals_for_user("u1", None)
    assert totals["input_tokens"] == 16
    assert totals["output_tokens"] == 4
    by_model = {r["model"]: r for r in totals["by_model"]}
    assert set(by_model) == {"claude-opus-5", "claude-haiku-4"}
    assert by_model["claude-opus-5"]["input_tokens"] == 15
    assert by_model["claude-opus-5"]["turns"] == 2
    assert by_model["claude-haiku-4"]["input_tokens"] == 1


def test_totals_for_a_user_with_no_turns_are_zero(repo):
    totals = repo.totals_for_user("nobody", None)
    assert totals == {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
        "turns": 0,
        "by_model": [],
    }


def test_totals_for_user_none_is_instance_wide(repo):
    repo.insert_batch(
        [
            _turn(turn_uuid="t1", user_id="u1", input_tokens=10),
            _turn(turn_uuid="t2", user_id="other", input_tokens=5),
            _turn(turn_uuid="t3", user_id=None, input_tokens=1),
        ]
    )

    assert repo.totals_for_user(None, None)["input_tokens"] == 16


def test_since_days_windows_on_occurred_at(repo):
    now = datetime.now(UTC)
    repo.insert_batch(
        [
            _turn(turn_uuid="recent", occurred_at=now - timedelta(days=1), input_tokens=10),
            _turn(turn_uuid="old", occurred_at=now - timedelta(days=40), input_tokens=5),
        ]
    )

    assert repo.totals_for_user("u1", 7)["input_tokens"] == 10
    assert repo.totals_for_user("u1", None)["input_tokens"] == 15


def test_a_windowed_read_drops_turns_with_no_timestamp(repo):
    """A row with no ``occurred_at`` cannot be placed in time, so a windowed
    read must not silently count it as "now" — it only shows up in the
    all-time read."""
    now = datetime.now(UTC)
    repo.insert_batch(
        [
            _turn(turn_uuid="timed", occurred_at=now - timedelta(days=1), input_tokens=10),
            _turn(turn_uuid="untimed", occurred_at=None, input_tokens=5),
        ]
    )

    assert repo.totals_for_user("u1", 7)["input_tokens"] == 10
    assert repo.totals_for_user("u1", None)["input_tokens"] == 15


def test_turns_with_no_model_still_count_in_the_totals(repo):
    """An unattributed turn must not vanish from the headline numbers just
    because the per-model breakdown has nowhere tidy to put it."""
    repo.insert_batch([_turn(turn_uuid="t1", model=None, input_tokens=7)])

    totals = repo.totals_for_user("u1", None)
    assert totals["input_tokens"] == 7
    assert [r["model"] for r in totals["by_model"]] == [None]


def test_a_turn_row_keeps_its_agent(repo):
    repo.insert_batch([_turn(turn_uuid="t1", agent="general-purpose"), _turn(turn_uuid="t2")])
    agents = {r["turn_uuid"]: r["agent"] for r in repo.list_for_session_file("u1/s1.jsonl")}
    assert agents == {"t1": "general-purpose", "t2": None}


def test_replace_for_session_file_in_removes_rows_the_new_set_lacks_whatever_their_version(repo, pg_engine_with_schema):
    repo.insert_batch([_turn(turn_uuid="t1", processor_version=99), _turn(turn_uuid="t2", processor_version=99)])
    with pg_engine_with_schema.begin() as conn:
        written = repo.replace_for_session_file_in(
            conn,
            "u1/s1.jsonl",
            [_turn(turn_uuid="t1", input_tokens=7, agent="general-purpose")],
            surface="claude_code",
            user_id="u1",
        )
    rows = repo.list_for_session_file("u1/s1.jsonl")
    assert [(r["turn_uuid"], r["input_tokens"], r["agent"]) for r in rows] == [("t1", 7, "general-purpose")]
    assert written == {"inserted": 1, "removed": 2, "elsewhere": []}


def test_replace_for_session_file_in_keeps_a_turn_another_session_of_the_user_holds(repo, pg_engine_with_schema):
    repo.insert_batch([_turn(session_file="u1/a.jsonl", turn_uuid="t1")])
    with pg_engine_with_schema.begin() as conn:
        written = repo.replace_for_session_file_in(
            conn,
            "telemetry/s.jsonl",
            [
                _turn(session_file="telemetry/s.jsonl", turn_uuid="t1"),
                _turn(session_file="telemetry/s.jsonl", turn_uuid="t2"),
            ],
            surface="claude_code",
            user_id="u1",
        )
    assert written["elsewhere"] == ["t1"]
    assert [r["turn_uuid"] for r in repo.list_for_session_file("telemetry/s.jsonl")] == ["t2"]
    assert [r["turn_uuid"] for r in repo.list_for_session_file("u1/a.jsonl")] == ["t1"]


def test_replace_for_session_file_in_rolls_back_with_the_callers_transaction(repo, pg_engine_with_schema):
    repo.insert_batch([_turn(turn_uuid="t1")])
    with pytest.raises(RuntimeError):
        with pg_engine_with_schema.begin() as conn:
            repo.replace_for_session_file_in(conn, "u1/s1.jsonl", [], surface="claude_code")
            raise RuntimeError("abort")
    assert [r["turn_uuid"] for r in repo.list_for_session_file("u1/s1.jsonl")] == ["t1"]


_ROLLUP = (
    "SELECT session_file, user_id, day, model, turns, placed, input_tokens, output_tokens, cache_read_tokens, "
    "cache_creation_tokens FROM usage_turn_days ORDER BY 1, 2 NULLS FIRST, 3 NULLS FIRST, 4 NULLS FIRST"
)
_FROM_TURNS = (
    "SELECT session_file, user_id, CAST((occurred_at AT TIME ZONE 'UTC') AS DATE), COALESCE(model, ''), COUNT(*), "
    "COUNT(occurred_at), CAST(SUM(input_tokens) AS bigint), CAST(SUM(output_tokens) AS bigint), "
    "CAST(SUM(cache_read_tokens) AS bigint), CAST(SUM(cache_creation_tokens) AS bigint) FROM usage_turns "
    "GROUP BY 1, 2, 3, 4 ORDER BY 1, 2 NULLS FIRST, 3 NULLS FIRST, 4 NULLS FIRST"
)


def _rollup_matches_turns(engine) -> list:
    with engine.connect() as conn:
        rolled = [tuple(r) for r in conn.execute(sa.text(_ROLLUP))]
        assert rolled == [tuple(r) for r in conn.execute(sa.text(_FROM_TURNS))]
    return rolled


def test_the_day_rollup_follows_every_write_to_usage_turns(repo, pg_engine_with_schema):
    day = datetime(2026, 8, 31, 23, 30, tzinfo=UTC)
    repo.insert_batch(
        [
            _turn(turn_uuid="t1", occurred_at=day),
            _turn(turn_uuid="t7", occurred_at=day, model="other-model"),
            _turn(turn_uuid="t2", occurred_at=day + timedelta(hours=1)),
            _turn(turn_uuid="t3", occurred_at=None),
            _turn(turn_uuid="t4", user_id=None),
            _turn(session_file="u2/s2.jsonl", user_id="u2", turn_uuid="t1"),
        ]
    )
    assert len(_rollup_matches_turns(pg_engine_with_schema)) == 6
    repo.supersede_for_session_file(
        "u1/s1.jsonl",
        [_turn(turn_uuid="t5", processor_version=11)],
        surface="claude_code",
        processor_version=11,
        user_id="u1",
    )
    _rollup_matches_turns(pg_engine_with_schema)
    with pg_engine_with_schema.begin() as conn:
        repo.replace_for_session_file_in(
            conn,
            "u2/s2.jsonl",
            [_turn(session_file="u2/s2.jsonl", user_id="u2", turn_uuid="t9")],
            surface="claude_code",
        )
    _rollup_matches_turns(pg_engine_with_schema)
    repo.delete_for_session_files(["u1/s1.jsonl"])
    _rollup_matches_turns(pg_engine_with_schema)
    repo.insert_batch([_turn(turn_uuid="t6")])
    assert repo.delete_for_user("u2") == 1
    assert [r[0] for r in _rollup_matches_turns(pg_engine_with_schema)] == ["u1/s1.jsonl"]
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("DELETE FROM usage_turn_days"))
    assert repo.rebuild_turn_days(batch_size=1) == 1
    assert len(_rollup_matches_turns(pg_engine_with_schema)) == 1
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("DELETE FROM usage_turns"))
    assert repo.rebuild_turn_days() == 0
    assert _rollup_matches_turns(pg_engine_with_schema) == []


def test_a_write_rebuilds_the_days_a_writer_without_the_model_column_rolled_up(repo, pg_engine_with_schema):
    repo.insert_batch([_turn(turn_uuid="t1"), _turn(turn_uuid="t2", model=None)])
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("DELETE FROM usage_turn_days"))
        conn.execute(
            sa.text(
                "INSERT INTO usage_turn_days (session_file, user_id, day, turns, placed, input_tokens, "
                "output_tokens, cache_read_tokens, cache_creation_tokens) "
                "SELECT session_file, user_id, CAST((occurred_at AT TIME ZONE 'UTC') AS DATE), COUNT(*), "
                "COUNT(occurred_at), SUM(input_tokens), SUM(output_tokens), SUM(cache_read_tokens), "
                "SUM(cache_creation_tokens) FROM usage_turns GROUP BY 1, 2, 3"
            )
        )
    repo.insert_batch([_turn(session_file="u2/s2.jsonl", user_id="u2")])
    assert len(_rollup_matches_turns(pg_engine_with_schema)) == 3


def test_a_write_to_a_session_another_transaction_is_rolling_up_waits_for_it(repo, pg_engine_with_schema):
    def waiting_on_the_rollup_lock() -> bool:
        with pg_engine_with_schema.connect() as conn:
            return bool(
                conn.execute(
                    sa.text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted")
                ).scalar_one()
            )

    with ThreadPoolExecutor(max_workers=1) as pool:
        with pg_engine_with_schema.begin() as conn:
            repo.replace_for_session_file_in(conn, "u1/s1.jsonl", [_turn(turn_uuid="t1")], surface="claude_code")
            later = pool.submit(repo.insert_batch, [_turn(turn_uuid="t2")])
            wait_until(waiting_on_the_rollup_lock)
        assert later.result(timeout=30) == 1
    assert [r[4] for r in _rollup_matches_turns(pg_engine_with_schema)] == [2]


def test_activity_reads_the_same_whether_or_not_a_session_is_rolled_up(repo, pg_engine_with_schema):
    usage = UsagePgRepository(pg_engine_with_schema)
    now = datetime.now(UTC) - timedelta(minutes=5)

    def summary(session_file: str, session_id: str, user_id: str, tokens: int, started: datetime) -> None:
        usage.upsert_summary(
            {
                "session_file": session_file,
                "session_id": session_id,
                "username": user_id,
                "user_id": user_id,
                "started_at": started,
                "ended_at": now,
                "user_messages": 1,
                "distinct_tools": 2,
                "input_tokens": tokens,
            },
            processor_version=13,
        )

    def turns(session_file: str, user_id: str | None, days_ago: list[int]) -> None:
        repo.insert_batch(
            [
                _turn(
                    session_file=session_file,
                    user_id=user_id,
                    turn_uuid=f"{session_file}-{i}",
                    input_tokens=10,
                    output_tokens=0,
                    cache_read_tokens=0,
                    cache_creation_tokens=0,
                    occurred_at=now - timedelta(days=d),
                )
                for i, d in enumerate(days_ago)
            ]
        )

    summary("u1/long.jsonl", "long", "u1", 30, now - timedelta(days=40))
    turns("u1/long.jsonl", "u1", [40, 3, 0])
    summary("u2/short.jsonl", "short", "u2", 20, now - timedelta(days=1))
    turns("u2/short.jsonl", None, [1, 0])
    summary("u1/chat-x.jsonl", "x", "u1", 10, now - timedelta(days=2))
    summary("u2/chat-x.jsonl", "x", "u2", 10, now - timedelta(days=2))
    turns("chat-x.jsonl", "u1", [2])

    def reads() -> tuple:
        since = datetime.combine((now - timedelta(days=29)).date(), datetime.min.time(), tzinfo=UTC)
        board = usage.summary_active_days_by_user(since)
        return (
            board,
            [usage.summary_active_days_by_user(since, user_id=u) for u in ("u1", "u2")],
            usage.summary_activity_by_day("u1", since),
            usage.activity_token_groups(since),
        )

    rolled_up = reads()
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("DELETE FROM usage_turn_days"))
    assert reads() == rolled_up
    board, strips, _, _ = rolled_up
    assert [next(r for r in board if r["user_id"] == u) for u in ("u1", "u2")] == [s[0] for s in strips]


def test_the_haiku_long_prompt_tier_lands_only_on_a_call_that_crossed_it(repo, pg_engine_with_schema, monkeypatch):
    from app.services import usage_stats
    from src.llm_pricing import aggregate_cost_usd

    usage = UsagePgRepository(pg_engine_with_schema)
    monkeypatch.setattr(usage_stats, "usage_repo", lambda: usage)
    now = datetime.now(UTC) - timedelta(minutes=5)
    monkeypatch.setattr(usage_stats, "period_start", lambda _days: datetime.combine(now.date(), time.min, tzinfo=UTC))
    model = "claude-haiku-5-5"

    def session(
        session_file: str, session_id: str, user_id: str, turn_file: str, prompts: list[int], surface: str
    ) -> None:
        usage.upsert_summary(
            {
                "session_file": session_file,
                "session_id": session_id,
                "username": user_id,
                "user_id": user_id,
                "started_at": now - timedelta(minutes=1),
                "ended_at": now,
                "primary_model": model,
                "input_tokens": sum(prompts),
            },
            processor_version=13,
        )
        repo.insert_batch(
            [
                _turn(
                    session_file=turn_file,
                    session_id=session_id,
                    user_id=user_id,
                    surface=surface,
                    turn_uuid=f"{session_id}-{i}",
                    model=model,
                    input_tokens=prompt,
                    output_tokens=0,
                    cache_read_tokens=0,
                    cache_creation_tokens=0,
                    occurred_at=now,
                )
                for i, prompt in enumerate(prompts)
            ]
        )

    session("u1/small.jsonl", "small", "u1", "u1/small.jsonl", [60_000, 60_000], "claude_code")
    session("u2/large.jsonl", "large", "u2", "u2/large.jsonl", [150_000], "claude_code")
    session("u3/chat-c.jsonl", "c", "u3", "chat-c.jsonl", [150_000], "web")
    session("u4/codex.jsonl", "codex", "u4", "u4/codex.jsonl", [150_000], "codex")
    expected = {
        "u1": aggregate_cost_usd(model=model, input_tokens=120_000),
        "u2": aggregate_cost_usd(model=model, input_tokens=150_000, long_prompt_input_tokens=150_000),
        "u3": aggregate_cost_usd(model=model, input_tokens=150_000),
        "u4": aggregate_cost_usd(model=model, input_tokens=150_000),
    }

    def costs() -> dict:
        return {user: usage_stats.token_totals(user, 1)["cost_usd"] for user in expected}

    assert costs() == pytest.approx(expected)
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("DELETE FROM usage_turn_days"))
    assert costs() == pytest.approx(expected)
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("UPDATE usage_turns SET long_prompt = FALSE"))
    assert repo.rebuild_turn_days() == 4
    assert costs() == pytest.approx(expected)

    priced = usage.sessions_priced_token_groups({"since": now - timedelta(days=1)})
    assert sum(g["long_prompt"]["input_tokens"] for g in priced) == 150_000
    split = usage.sessions_model_split(["u1/small.jsonl", "u2/large.jsonl", "u3/chat-c.jsonl", "u4/codex.jsonl"])
    assert {f: [p["long_prompt"]["input_tokens"] for p in parts] for f, parts in split.items()} == {
        "u1/small.jsonl": [0],
        "u2/large.jsonl": [150_000],
        "u3/chat-c.jsonl": [0],
        "u4/codex.jsonl": [0],
    }


def test_a_reprocess_fills_in_the_prompts_an_older_writer_did_not_record(repo, pg_engine_with_schema):
    repo.insert_batch([_turn(turn_uuid="t1"), _turn(turn_uuid="t2")])

    result = repo.supersede_for_session_file(
        "u1/s1.jsonl",
        [
            _turn(turn_uuid="t1", prompts=2, processor_version=16),
            _turn(turn_uuid="t2", prompts=0, processor_version=16),
        ],
        surface="claude_code",
        processor_version=16,
    )

    assert result["inserted"] == 0
    assert {r["turn_uuid"]: r["prompts"] for r in repo.list_for_session_file("u1/s1.jsonl")} == {"t1": 2, "t2": 0}
    with pg_engine_with_schema.connect() as conn:
        assert conn.execute(sa.text("SELECT prompts FROM usage_turn_days")).scalars().all() == [2]
