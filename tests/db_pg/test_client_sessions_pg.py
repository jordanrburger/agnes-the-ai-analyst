from __future__ import annotations

import importlib
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from src.repositories.usage_turns_pg import refresh_turn_days_in
from src.session_telemetry.events import make_event
from tests._wait import wait_until

T0 = datetime(2026, 10, 3, 8, 0, tzinfo=UTC)


@pytest.fixture
def repo(pg_engine_with_schema):
    from src.repositories.client_sessions_pg import ClientSessionsPgRepository

    return ClientSessionsPgRepository(pg_engine_with_schema)


def _turn(sid="s1", client="claude_code"):
    return [
        make_event(client, sid, "p:1", "prompt", T0, content="hi"),
        make_event(
            client,
            sid,
            "u:req1",
            "usage",
            T0 + timedelta(seconds=1),
            model="m",
            input_tokens=1,
            output_tokens=2,
            cache_read_tokens=3,
            cache_write_tokens=4,
            ref="req1",
        ),
        make_event(
            client,
            sid,
            "t:a",
            "tool_call",
            T0 + timedelta(seconds=2),
            tool_name="Bash",
            ref="a",
            content='{"command": "ls"}',
        ),
        make_event(
            client, sid, "r:a", "tool_result", T0 + timedelta(seconds=3), ref="a", content="out", is_error=False
        ),
        make_event(client, sid, "m:x", "response", T0 + timedelta(seconds=4), ref="req2", content="done"),
    ]


def _state(repo, sid="s1"):
    row = repo.find("claude_code", sid)
    return row["revision"], row["events"], [(e["event_key"], e["content"]) for e in repo.events(row["id"])]


def _only_event(repo, sid="s1"):
    [event] = repo.events(repo.find("claude_code", sid)["id"])
    return event


def test_append_creates_session_and_reads_back_in_order(repo):
    [result] = repo.append(_turn(), source="telemetry", received_at=T0)
    assert result.created and result.inserted == 5 and result.changed and result.revision == 1
    assert [e["event_key"] for e in repo.events(result.session_id)] == ["p:1", "u:req1", "t:a", "r:a", "m:x"]
    row = repo.get(result.session_id)
    assert row["part"] == date(2026, 10, 1) and row["has_telemetry"] and not row["has_file"]


def test_second_delivery_changes_nothing(repo):
    repo.append(_turn(), source="telemetry", received_at=T0)
    before = _state(repo)
    [result] = repo.append(_turn(), source="telemetry", received_at=T0)
    assert result.inserted == 0 and not result.changed and result.revision == 1 and _state(repo) == before


def test_reverse_order_and_parallel_delivery_give_the_same_rows(repo, pg_engine_with_schema):
    repo.append(list(reversed(_turn("s2"))), source="telemetry", received_at=T0)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda e: repo.append([e], source="telemetry", received_at=T0), _turn("s3") * 2))

    def keys(sid):
        return [e["event_key"] for e in repo.events(repo.find("claude_code", sid)["id"])]

    assert keys("s2") == keys("s3") == ["p:1", "u:req1", "t:a", "r:a", "m:x"]
    assert repo.find("claude_code", "s3")["events"] == 5


def test_file_row_replaces_telemetry_row_but_not_the_other_way(repo):
    repo.append(
        [make_event("claude_code", "s1", "m:x", "response", T0, content="trunc")], source="telemetry", received_at=T0
    )
    [r1] = repo.append(
        [make_event("claude_code", "s1", "m:x", "response", T0, content="full text")], source="file", received_at=T0
    )
    assert r1.replaced == 1
    [r2] = repo.append(
        [make_event("claude_code", "s1", "m:x", "response", T0, content="trunc")], source="telemetry", received_at=T0
    )
    assert r2.replaced == 0 and r2.inserted == 0
    row = repo.find("claude_code", "s1")
    assert [e["content"] for e in repo.events(row["id"])] == ["full text"]
    assert row["has_file"] and row["has_telemetry"]


def test_same_key_from_log_and_span_fills_empty_columns(repo):
    repo.append(
        [make_event("claude_code", "s1", "t:a", "tool_call", T0, ref="a", content='{"command": "ls"}')],
        source="telemetry",
        received_at=T0,
    )
    repo.append(
        [
            make_event(
                "claude_code", "s1", "t:a", "tool_call", T0, ref="a", tool_name="Bash", content='{"command": "ls -la"}'
            )
        ],
        source="telemetry",
        received_at=T0,
    )
    event = _only_event(repo)
    assert event["tool_name"] == "Bash" and event["content"] == '{"command": "ls"}'


def _span_call():
    return make_event("claude_code", "s1", "t:a", "tool_call", T0, ref="a", tool_name="Bash", attrs={"command": "ls"})


def _log_call():
    return make_event(
        "claude_code", "s1", "t:a", "tool_call", T0, ref="a", tool_name="Bash", content='{"command":"ls"}'
    )


@pytest.mark.parametrize("order", [("span", "log"), ("log", "span")])
def test_span_and_log_of_one_call_merge_into_one_row_in_either_order(repo, order):
    shapes = {"span": _span_call, "log": _log_call}
    for name in order:
        repo.append([shapes[name]()], source="telemetry", received_at=T0)
    event = _only_event(repo)
    assert event["content"] == '{"command":"ls"}'
    assert event["attrs"] == {"command": "ls"}


def test_result_keeps_its_error_verdict_and_gains_content(repo):
    repo.append(
        [make_event("claude_code", "s1", "r:a", "tool_result", T0, ref="a", is_error=False)],
        source="telemetry",
        received_at=T0,
    )
    repo.append(
        [make_event("claude_code", "s1", "r:a", "tool_result", T0, ref="a", content="out")],
        source="telemetry",
        received_at=T0,
    )
    event = _only_event(repo)
    assert event["is_error"] is False and event["content"] == "out"


def test_result_and_answer_are_anchored_to_their_call(repo):
    late_result = make_event(
        "claude_code", "s1", "r:a", "tool_result", T0 + timedelta(seconds=30), ref="a", content="out"
    )
    early_next = make_event(
        "claude_code",
        "s1",
        "u:req2",
        "usage",
        T0 + timedelta(seconds=10),
        ref="req2",
        input_tokens=1,
        output_tokens=1,
        cache_read_tokens=0,
        cache_write_tokens=0,
    )
    call = make_event("claude_code", "s1", "t:a", "tool_call", T0 + timedelta(seconds=5), ref="a", tool_name="Bash")
    repo.append([late_result, early_next], source="telemetry", received_at=T0)
    repo.append([call], source="telemetry", received_at=T0)
    keys = [e["event_key"] for e in repo.events(repo.find("claude_code", "s1")["id"])]
    assert keys == ["t:a", "r:a", "u:req2"]


def test_events_of_a_session_started_last_month_stay_in_its_partition(repo, pg_engine_with_schema):
    repo.append(_turn()[:1], source="telemetry", received_at=datetime(2026, 9, 30, 23, 59, tzinfo=UTC))
    repo.append(_turn()[1:], source="telemetry", received_at=datetime(2026, 10, 1, 0, 1, tzinfo=UTC))
    row = repo.find("claude_code", "s1")
    assert row["part"] == date(2026, 9, 1) and row["events"] == 5
    with pg_engine_with_schema.connect() as conn:
        tables = {r[0] for r in conn.execute(sa.text("select tableoid::regclass::text from client_session_events"))}
    assert tables == {"client_session_events_2026_09"}


def test_an_existing_partition_is_found_without_taking_a_lock(repo, pg_engine_with_schema):
    repo.append(_turn()[:1], source="telemetry", received_at=T0)
    with pg_engine_with_schema.begin() as conn:
        repo.ensure_partition(conn, "client_session_events", date(2026, 10, 1), date(2026, 11, 1))
        held = conn.execute(
            sa.text(
                "select count(*) from pg_locks where pid = pg_backend_pid() "
                "and (locktype = 'advisory' or (locktype = 'relation' and relation = 'client_session_events'::regclass "
                "and mode <> 'AccessShareLock'))"
            )
        ).scalar_one()
    assert held == 0


def test_replace_source_drops_the_old_rows_of_that_source(repo):
    repo.append(_turn(client="codex"), source="telemetry", received_at=T0)
    repo.append(
        [make_event("codex", "s1", "p:f", "prompt", T0, content="from file")],
        source="file",
        received_at=T0,
        replace_source="telemetry",
    )
    row = repo.find("codex", "s1")
    assert [e["event_key"] for e in repo.events(row["id"])] == ["p:f"] and row["events"] == 1


def test_the_stored_count_and_span_match_the_events_after_every_kind_of_write(repo, pg_engine_with_schema):
    hashed = "u:h:" + "d" * 32
    steps = [
        ({"source": "telemetry"}, _turn()),
        ({"source": "telemetry"}, _turn()),
        (
            {"source": "telemetry"},
            [make_event("claude_code", "s1", "r:b", "tool_result", T0 + timedelta(seconds=60), ref="b", content="o")],
        ),
        (
            {"source": "telemetry"},
            [
                make_event(
                    "claude_code", "s1", "t:b", "tool_call", T0 + timedelta(seconds=50), ref="b", tool_name="Bash"
                )
            ],
        ),
        ({"source": "file"}, [make_event("claude_code", "s1", "m:x", "response", T0, ref="req2", content="all")]),
        ({"source": "telemetry"}, [make_event("claude_code", "s1", hashed, "usage", T0, model="m", input_tokens=5)]),
        (
            {"source": "file", "drop_hashed_usage": True},
            [make_event("claude_code", "s1", "u:req9", "usage", T0, model="m", input_tokens=5)],
        ),
        (
            {"source": "file", "replace_source": "telemetry"},
            [make_event("claude_code", "s1", "p:f", "prompt", T0 - timedelta(seconds=5), content="from file")],
        ),
    ]
    for options, events in steps:
        repo.append(events, received_at=T0, **options)
        row = repo.find("claude_code", "s1")
        with pg_engine_with_schema.connect() as conn:
            actual = conn.execute(
                sa.text(
                    "select count(*), min(occurred_at), max(occurred_at) from client_session_events "
                    "where part = :p and session_id = :s"
                ),
                {"p": row["part"], "s": row["id"]},
            ).one()
        assert (row["events"], row["first_event_at"], row["last_event_at"]) == tuple(actual)
    assert row["events"] == 3


def test_telemetry_may_not_replace_file_events(repo, pg_engine_with_schema):
    repo.append([make_event("claude_code", "s1", "m:x", "response", T0, content="full")], source="file", received_at=T0)
    with pytest.raises(ValueError):
        repo.append(
            [make_event("claude_code", "s1", "m:x", "response", T0, content="cut")],
            source="telemetry",
            received_at=T0,
            replace_source="file",
        )
    with pg_engine_with_schema.begin() as conn, pytest.raises(ValueError):
        repo.append_in(
            conn,
            [make_event("claude_code", "s1", "m:x", "response", T0, content="cut")],
            source="telemetry",
            received_at=T0,
            replace_source="file",
        )
    assert _only_event(repo)["content"] == "full"


def test_an_owner_change_without_new_events_advances_the_revision(repo):
    from src.repositories.client_sessions_pg import Owner

    repo.append(_turn(), source="telemetry", owner=Owner("u1", "client", "id1"), received_at=T0)
    [result] = repo.append(_turn(), source="telemetry", owner=Owner("u1", "token"), received_at=T0)
    assert result.inserted == 0 and result.changed and result.revision == 2
    [again] = repo.append(_turn(), source="telemetry", owner=Owner("u1", "token"), received_at=T0)
    assert not again.changed and again.revision == 2


def _owner_after(repo, *owners, sid="s1"):
    for i, owner in enumerate(owners):
        repo.append(
            [make_event("claude_code", sid, f"p:{i}", "prompt", T0)], source="telemetry", owner=owner, received_at=T0
        )
    row = repo.find("claude_code", sid)
    return row["owner_user_id"], row["owner_source"], row["identity_id"]


def test_a_session_without_an_owner_takes_the_first_one(repo):
    from src.repositories.client_sessions_pg import Owner

    assert _owner_after(repo, None, Owner("u1", "client", "id1")) == ("u1", "client", "id1")


@pytest.mark.parametrize("weak", ["management", "client", "admin"])
@pytest.mark.parametrize("strong", ["token", "upload"])
def test_a_verified_owner_confirms_their_own_claimed_or_assigned_session(repo, weak, strong):
    from src.repositories.client_sessions_pg import Owner

    assert _owner_after(repo, Owner("u1", weak, "id1"), Owner("u1", strong)) == ("u1", strong, None)


@pytest.mark.parametrize(
    "current",
    [("u1", "management", "id1"), ("u1", "client", "id1"), ("u1", "admin", "id1"), (None, None, "id1"), None],
)
def test_a_token_cannot_take_over_another_persons_session_by_its_id(repo, current):
    from src.repositories.client_sessions_pg import Owner, SessionOwnerConflict

    repo.append(_turn()[:1], source="telemetry", owner=Owner(*current) if current else None, received_at=T0)
    with pytest.raises(SessionOwnerConflict):
        repo.append(_turn()[1:], source="telemetry", owner=Owner("u2", "token"), received_at=T0)
    assert repo.find("claude_code", "s1")["owner_user_id"] == (current[0] if current else None)


@pytest.mark.parametrize("weak", ["management", "client", "admin"])
def test_an_upload_of_the_transcript_adopts_a_claimed_or_assigned_session(repo, weak):
    from src.repositories.client_sessions_pg import Owner

    assert _owner_after(repo, Owner("u1", weak, "id1"), Owner("u2", "upload")) == ("u2", "upload", None)


def test_a_verified_owner_is_kept_for_the_same_user(repo):
    from src.repositories.client_sessions_pg import Owner

    assert _owner_after(repo, Owner("u1", "token", "id1"), Owner("u1", "upload", "id2")) == ("u1", "token", "id1")


@pytest.mark.parametrize("weak", ["management", "client", "admin"])
def test_a_verified_owner_is_never_replaced_by_a_claim(repo, weak):
    from src.repositories.client_sessions_pg import Owner

    assert _owner_after(repo, Owner("u1", "token"), Owner("u2", weak, "id2")) == ("u1", "token", None)


def test_a_claimed_owner_is_not_replaced_by_another_claim(repo):
    from src.repositories.client_sessions_pg import Owner

    assert _owner_after(repo, Owner("u1", "client", "id1"), Owner("u2", "admin", "id2")) == ("u1", "client", "id1")


def test_another_verified_user_cannot_append_into_the_session(repo):
    from src.repositories.client_sessions_pg import Owner, SessionOwnerConflict

    repo.append(_turn()[:1], source="telemetry", owner=Owner("u1", "token"), received_at=T0)
    before = _state(repo)
    with pytest.raises(SessionOwnerConflict) as raised:
        repo.append(_turn()[1:], source="telemetry", owner=Owner("u2", "upload"), received_at=T0)
    assert (raised.value.client, raised.value.client_session_id) == ("claude_code", "s1")
    assert (raised.value.current_user_id, raised.value.new_user_id) == ("u1", "u2")
    assert _state(repo) == before and repo.find("claude_code", "s1")["owner_user_id"] == "u1"


def test_an_event_without_a_session_id_is_rejected(repo):
    with pytest.raises(ValueError):
        repo.append([make_event("claude_code", "", "p:1", "prompt", T0)], source="telemetry", received_at=T0)


def test_a_fill_only_write_reports_a_change(repo):
    repo.append(
        [make_event("claude_code", "s1", "r:a", "tool_result", T0, ref="a", is_error=False)],
        source="telemetry",
        received_at=T0,
    )
    [result] = repo.append(
        [make_event("claude_code", "s1", "r:a", "tool_result", T0, ref="a", content="out")],
        source="telemetry",
        received_at=T0,
    )
    assert result.inserted == 0 and result.replaced == 0
    assert result.changed and result.revision == 2


@pytest.mark.parametrize("order", [("file", "telemetry"), ("telemetry", "file")])
def test_telemetry_never_changes_a_file_row(repo, order):
    shapes = {
        "file": make_event(
            "claude_code", "s1", "t:a", "tool_call", T0, ref="a", tool_name="Bash", content='{"command": "ls"}'
        ),
        "telemetry": make_event(
            "claude_code",
            "s1",
            "t:a",
            "tool_call",
            T0 + timedelta(seconds=1),
            ref="a",
            tool_name="Shell",
            agent="helper",
            attrs={"command": "ls -la"},
            is_error=True,
        ),
    }
    results = [repo.append([shapes[src]], source=src, received_at=T0)[0] for src in order]
    event = _only_event(repo)
    event.pop("session_id")
    assert event == {
        "part": date(2026, 10, 1),
        "event_key": "t:a",
        "occurred_at": T0,
        "rank": 3,
        "seq": 0,
        "kind": "tool_call",
        "model": None,
        "input_tokens": None,
        "output_tokens": None,
        "cache_read_tokens": None,
        "cache_write_tokens": None,
        "agent": None,
        "tool_name": "Bash",
        "ref": "a",
        "is_error": None,
        "attrs": {},
        "content": '{"command": "ls"}',
        "source": "file",
        "received_at": T0,
    }
    if order[0] == "file":
        assert not results[1].changed and results[1].revision == results[0].revision


def test_a_caller_transaction_holds_batch_sessions_and_events_together(repo, pg_engine_with_schema):
    assert repo.ensure_day(T0) == date(2026, 10, 3)
    assert repo.ensure_month(T0) == date(2026, 10, 1)
    with pytest.raises(RuntimeError), pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("set local synchronous_commit = off"))
        conn.execute(
            sa.text(
                "insert into telemetry_batches (received_on, received_at, signal, body) values (:d, :at, 'logs', :b)"
            ),
            {"d": date(2026, 10, 3), "at": T0, "b": b"raw"},
        )
        [result] = repo.append_in(conn, _turn(), source="telemetry", received_at=T0)
        assert result.inserted == 5
        assert conn.execute(sa.text("show synchronous_commit")).scalar_one() == "off"
        raise RuntimeError("roll back")
    with pg_engine_with_schema.connect() as conn:
        counts = [
            conn.execute(sa.text(f"select count(*) from {t}")).scalar_one()
            for t in ("telemetry_batches", "client_sessions", "client_session_events")
        ]
    assert counts == [0, 0, 0]
    with pg_engine_with_schema.begin() as conn:
        repo.append_in(conn, _turn(), source="telemetry", received_at=T0)
    assert repo.find("claude_code", "s1")["events"] == 5


def test_registry_resolves_the_repository(pg_engine_with_schema, monkeypatch):
    import src.repositories
    from src import db_pg

    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    db_pg.dispose()
    importlib.reload(src.repositories)
    try:
        from src.repositories import client_sessions_repo
        from src.repositories.client_sessions_pg import ClientSessionsPgRepository

        assert isinstance(client_sessions_repo(), ClientSessionsPgRepository)
    finally:
        monkeypatch.undo()
        db_pg.dispose()
        importlib.reload(src.repositories)


def test_a_session_straddling_a_month_rollover_does_not_deadlock(repo, monkeypatch):
    real_insert = repo._insert_events
    holder_locked = threading.Event()
    roller_done = threading.Event()
    pause = threading.local()

    def roller_waits_on_a_lock() -> bool:
        with repo._engine.connect() as probe:
            return bool(
                probe.execute(
                    sa.text(
                        "SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid"
                        " WHERE NOT l.granted AND a.datname = current_database()"
                    )
                ).scalar_one()
            )

    def slow_insert(conn, rows):
        if getattr(pause, "on", False):
            pause.on = False
            holder_locked.set()
            wait_until(lambda: roller_done.is_set() or roller_waits_on_a_lock(), timeout=10)
        return real_insert(conn, rows)

    monkeypatch.setattr(repo, "_insert_events", slow_insert)

    def holder(sid, at):
        pause.on = True
        repo.append([make_event("claude_code", sid, "p:2", "prompt", at)], source="telemetry", received_at=at)

    def roller(sid, at):
        holder_locked.wait(5)
        repo.append([make_event("claude_code", sid, "p:3", "prompt", at)], source="telemetry", received_at=at)
        roller_done.set()

    for year in (2031, 2032, 2033):
        holder_locked.clear()
        roller_done.clear()
        sid = f"straddle-{year}"
        before = datetime(year, 1, 31, 23, 59, tzinfo=UTC)
        after = datetime(year, 2, 1, 0, 1, tzinfo=UTC)
        repo.append([make_event("claude_code", sid, "p:1", "prompt", before)], source="telemetry", received_at=before)
        with ThreadPoolExecutor(2) as pool:
            done = [pool.submit(holder, sid, before), pool.submit(roller, sid, after)]
            for future in done:
                future.result()
        row = repo.find("claude_code", sid)
        assert row["part"] == date(year, 1, 1) and row["events"] == 3


def test_only_the_two_partitioned_tables_get_partitions(repo, pg_engine_with_schema):
    with pg_engine_with_schema.begin() as conn, pytest.raises(ValueError):
        repo.ensure_partition(conn, "client_sessions", date(2026, 10, 1), date(2026, 11, 1))


def test_a_non_utc_receive_time_files_the_session_under_its_utc_month(repo):
    local = timezone(timedelta(hours=2))
    repo.append(_turn()[:1], source="telemetry", received_at=datetime(2026, 11, 1, 1, 0, tzinfo=local))
    assert repo.find("claude_code", "s1")["part"] == date(2026, 10, 1)


def test_captured_session_through_the_store_keeps_the_summary(repo):
    from services.session_processors.usage_lib import compute_summary, iter_events
    from src.session_telemetry.claude_code import events_from_logs, events_from_spans
    from src.session_telemetry.legacy_turns import legacy_turns
    from src.session_telemetry.otlp import decode_logs, decode_traces
    from tests.session_telemetry_fixtures import batches, transcript_lines

    for signal, body in batches("claude_rich"):
        events = events_from_logs(decode_logs(body)) if signal == "logs" else events_from_spans(decode_traces(body))
        if events:
            repo.append(events, source="telemetry", received_at=T0)
    sid = events_from_logs([r for s, b in batches("claude_rich") if s == "logs" for r in decode_logs(b)])[
        0
    ].client_session_id
    row = repo.find("claude_code", sid)
    turns = legacy_turns(repo.events(row["id"]), client_session_id=sid, include_agents=False)
    file_turns = transcript_lines("claude_rich")
    a = compute_summary(turns, [e.__dict__ for e in iter_events(turns)])
    b = compute_summary(file_turns, [e.__dict__ for e in iter_events(file_turns)])
    for key in (
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_creation_tokens",
        "tool_calls",
        "tool_errors",
    ):
        assert a[key] == b[key], key


@pytest.mark.parametrize("file_first", [False, True])
def test_telemetry_and_file_of_one_session_keep_the_files_summary(repo, file_first):
    from services.session_processors.usage_lib import compute_summary, iter_events
    from src.session_telemetry.claude_code import events_from_logs, events_from_spans
    from src.session_telemetry.legacy_turns import legacy_turns
    from src.session_telemetry.otlp import decode_logs, decode_traces
    from src.session_telemetry.transcript import events_from_transcript
    from tests.session_telemetry_fixtures import batches, transcript_lines

    lines = transcript_lines("claude_rich")
    client, sid, file_events = events_from_transcript(lines)

    def write_file():
        repo.append(file_events, source="file", received_at=T0)

    def write_telemetry():
        for signal, body in batches("claude_rich"):
            decoded = (
                events_from_logs(decode_logs(body)) if signal == "logs" else events_from_spans(decode_traces(body))
            )
            if decoded:
                repo.append(decoded, source="telemetry", received_at=T0)

    for write in (write_file, write_telemetry) if file_first else (write_telemetry, write_file):
        write()
    row = repo.find(client, sid)
    turns = legacy_turns(repo.events(row["id"]), client_session_id=sid, include_agents=False)
    stored = compute_summary(turns, [e.__dict__ for e in iter_events(turns)])
    expected = compute_summary(lines, [e.__dict__ for e in iter_events(lines)])
    fields = (
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_creation_tokens",
        "tool_calls",
        "tool_errors",
        "skill_invocations",
        "subagent_dispatches",
        "slash_commands",
        "distinct_tools",
        "primary_model",
    )
    assert {k: stored[k] for k in fields} == {k: expected[k] for k in fields}
    assert expected["input_tokens"] + expected["output_tokens"] > 0 and expected["tool_calls"] > 0
    assert row["has_file"] and row["has_telemetry"]


def _telemetry_of(signal, body):
    from src.session_telemetry import claude_code, codex
    from src.session_telemetry.otlp import decode_logs, decode_traces

    if signal == "logs":
        records = decode_logs(body)
        return claude_code.events_from_logs(records) + codex.events_from_logs(records)
    return claude_code.events_from_spans(decode_traces(body))


@pytest.mark.parametrize("with_file", [False, True])
@pytest.mark.parametrize("name", ["codex_basic", "codex_multi", "claude_subagent_tool"])
def test_a_captured_session_through_the_store_keeps_the_files_summary(repo, name, with_file):
    from services.session_pipeline.codex_rollout import convert
    from services.session_processors.usage_lib import compute_summary, iter_events
    from src.session_telemetry.legacy_turns import legacy_turns
    from src.session_telemetry.transcript import events_from_transcript
    from tests.session_telemetry_fixtures import batches, transcript_lines

    lines = transcript_lines(name)
    client, sid, file_events = events_from_transcript(lines)
    for signal, body in batches(name):
        events = _telemetry_of(signal, body)
        if events:
            repo.append(events, source="telemetry", received_at=T0)
    if with_file:
        replace = "telemetry" if client == "codex" else None
        repo.append(file_events, source="file", received_at=T0, replace_source=replace)
    row = repo.find(client, sid)
    turns = legacy_turns(repo.events(row["id"]), client_session_id=sid, include_agents=False)
    expected_lines = convert(lines) if client == "codex" else lines
    stored = compute_summary(turns, [e.__dict__ for e in iter_events(turns)])
    expected = compute_summary(expected_lines, [e.__dict__ for e in iter_events(expected_lines)])
    fields = (
        "assistant_messages",
        "tool_calls",
        "tool_errors",
        "distinct_tools",
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_creation_tokens",
    )
    assert {k: stored[k] for k in fields} == {k: expected[k] for k in fields}


def test_an_identity_is_stored_once_and_reports_its_assignment(repo, pg_engine_with_schema):
    from src.session_telemetry.ownership import ClientIdentity

    with pg_engine_with_schema.begin() as conn:
        first = repo.upsert_identity_in(conn, ClientIdentity("email", "a@example.com"), T0)
        second = repo.upsert_identity_in(conn, ClientIdentity("email", "a@example.com"), T0 + timedelta(hours=1))
    assert first[0] == second[0] and first[1] is None


def test_a_stale_identity_refresh_does_not_wait_for_a_concurrent_refresh(repo, pg_engine_with_schema):
    from src.session_telemetry.ownership import ClientIdentity

    identity = ClientIdentity("install", "i-hot")
    with pg_engine_with_schema.begin() as conn:
        first_id, _ = repo.upsert_identity_in(conn, identity, T0)
    holder = pg_engine_with_schema.connect()
    try:
        holder.execute(sa.text("select id from client_identities where id = :i for no key update"), {"i": first_id})
        with pg_engine_with_schema.begin() as conn:
            conn.execute(sa.text("set local lock_timeout = '500ms'"))
            second_id, _ = repo.upsert_identity_in(conn, identity, T0 + timedelta(hours=1))
    finally:
        holder.rollback()
        holder.close()
    assert second_id == first_id


def test_an_admin_reassignment_waits_for_an_in_flight_ingest_of_the_identity(repo, pg_engine_with_schema):
    from src.repositories.client_sessions_pg import ClientSessionsPgRepository
    from src.session_telemetry.ownership import ClientIdentity

    identity = ClientIdentity("install", "i-hot")
    with pg_engine_with_schema.begin() as conn:
        identity_id, _ = repo.upsert_identity_in(conn, identity, T0)
    impatient = sa.create_engine(
        pg_engine_with_schema.url.render_as_string(hide_password=False),
        connect_args={"options": "-c lock_timeout=500ms"},
    )
    try:
        admin = ClientSessionsPgRepository(impatient)
        with pg_engine_with_schema.begin() as ingest:
            repo.upsert_identity_in(ingest, identity, T0 + timedelta(minutes=1))
            with pytest.raises(sa.exc.OperationalError, match="lock timeout"):
                admin.unassign_identity_sessions(identity_id)
            with pytest.raises(sa.exc.OperationalError, match="lock timeout"):
                admin.assign_identity_sessions(identity_id, "u1", "u2")
    finally:
        impatient.dispose()


def _partition_exists(engine, name):
    with engine.connect() as conn:
        return conn.execute(sa.text("select to_regclass(:n)"), {"n": name}).scalar() is not None


def _events_in(engine, sid):
    with engine.connect() as conn:
        return conn.execute(
            sa.text(
                "select count(*) from client_session_events e join client_sessions s on s.part = e.part "
                "where s.client = 'claude_code' and s.client_session_id = :s and e.session_id = s.id"
            ),
            {"s": sid},
        ).scalar()


def test_purge_owner_removes_sessions_events_and_batches(repo, pg_engine_with_schema):
    from src.repositories.client_sessions_pg import Owner

    repo.append(_turn("p1"), source="telemetry", owner=Owner("u-gone", "token"), received_at=T0)
    repo.append(_turn("p2"), source="telemetry", owner=Owner("u-stays", "token"), received_at=T0)
    gone_id = repo.find("claude_code", "p1")["id"]
    repo.ensure_day(T0)
    with pg_engine_with_schema.begin() as conn:
        repo.insert_batch_in(
            conn,
            received_at=T0,
            signal="logs",
            token_id=None,
            owner_user_id="u-gone",
            body=b"x",
            session_refs=[repo.find("claude_code", "p1")["id"]],
        )
        repo.insert_batch_in(
            conn,
            received_at=T0,
            signal="logs",
            token_id=None,
            owner_user_id="u-stays",
            body=b"y",
            session_refs=[repo.find("claude_code", "p2")["id"]],
        )
    assert repo.purge_owner("u-gone") == 1
    assert repo.find("claude_code", "p1") is None and repo.find("claude_code", "p2") is not None
    assert repo.events(gone_id) == [] and _events_in(pg_engine_with_schema, "p2") == 5
    with pg_engine_with_schema.connect() as conn:
        assert (
            conn.exec_driver_sql("select count(*) from telemetry_batches where owner_user_id = 'u-gone'").scalar() == 0
        )
        assert conn.exec_driver_sql("select count(*) from telemetry_batches").scalar() == 1
    assert repo.purge_owner("u-gone") == 0


def test_purge_owner_deletes_the_account_s_e_mail_identity_and_releases_the_others(repo, pg_engine_with_schema):
    from src.repositories.client_sessions_pg import Owner
    from src.session_telemetry.ownership import ClientIdentity

    with pg_engine_with_schema.begin() as conn:
        mail, _ = repo.upsert_identity_in(conn, ClientIdentity("email", "gone@example.com"), T0)
        install, _ = repo.upsert_identity_in(conn, ClientIdentity("install", "i-gone"), T0)
        kept, _ = repo.upsert_identity_in(conn, ClientIdentity("email", "stays@example.com"), T0)
    repo.assign_identity(install, "u-gone", "u-admin")
    repo.assign_identity(kept, "u-stays", "u-gone")
    repo.append(_turn("e1"), source="telemetry", owner=Owner("u-gone", "admin", mail), received_at=T0)
    repo.append(_turn("e2"), source="telemetry", owner=Owner("u-stays", "token", mail), received_at=T0)

    assert repo.purge_owner("u-gone", "Gone@Example.com") == 1

    assert repo.get_identity(mail) is None
    assert repo.find("claude_code", "e1") is None
    survivor = repo.find("claude_code", "e2")
    assert survivor["identity_id"] is None and survivor["owner_user_id"] == "u-stays"
    released = repo.get_identity(install)
    assert released["user_id"] is None and released["assigned_by"] is None
    other = repo.get_identity(kept)
    assert other["user_id"] == "u-stays" and other["assigned_by"] is None


def test_purge_owner_without_an_e_mail_keeps_every_identity_row(repo, pg_engine_with_schema):
    from src.session_telemetry.ownership import ClientIdentity

    with pg_engine_with_schema.begin() as conn:
        mail, _ = repo.upsert_identity_in(conn, ClientIdentity("email", "gone@example.com"), T0)
    assert repo.purge_owner("u-gone") == 0
    assert repo.get_identity(mail) is not None


def test_prune_drops_a_fully_expired_month_and_keeps_a_live_one(repo, pg_engine_with_schema):
    old = datetime(2026, 6, 10, tzinfo=UTC)
    repo.append(_turn("old"), source="telemetry", received_at=old)
    repo.append(_turn("new"), source="telemetry", received_at=T0)
    removed = repo.prune_sessions(30, now=T0)
    assert removed == 1 and repo.find("claude_code", "old") is None and repo.find("claude_code", "new") is not None
    assert not _partition_exists(pg_engine_with_schema, "client_session_events_2026_06")
    assert _partition_exists(pg_engine_with_schema, "client_session_events_2026_10")
    assert _events_in(pg_engine_with_schema, "new") == 5


def test_prune_deletes_an_expired_session_of_the_current_month_but_keeps_its_partition(repo, pg_engine_with_schema):
    repo.append(_turn("early"), source="telemetry", received_at=datetime(2026, 10, 1, tzinfo=UTC))
    early_id = repo.find("claude_code", "early")["id"]
    assert repo.prune_sessions(1, now=T0) == 1
    assert repo.find("claude_code", "early") is None and repo.events(early_id) == []
    assert _partition_exists(pg_engine_with_schema, "client_session_events_2026_10")


def test_prune_keeps_a_live_session_of_the_current_month(repo, pg_engine_with_schema):
    repo.append(_turn("dead"), source="telemetry", received_at=datetime(2026, 10, 1, tzinfo=UTC))
    repo.append(_turn("live"), source="telemetry", received_at=T0)
    assert repo.prune_sessions(1, now=T0) == 1
    assert repo.find("claude_code", "dead") is None and repo.find("claude_code", "live") is not None
    assert _events_in(pg_engine_with_schema, "live") == 5


def test_prune_keeps_a_month_whose_sessions_are_not_yet_expired(repo, pg_engine_with_schema):
    repo.append(_turn("recent"), source="telemetry", received_at=datetime(2026, 9, 20, tzinfo=UTC))
    assert repo.prune_sessions(30, now=T0) == 0
    assert repo.find("claude_code", "recent") is not None
    assert _partition_exists(pg_engine_with_schema, "client_session_events_2026_09")


def test_a_recently_held_back_month_deletes_its_expired_sessions_and_keeps_the_live_one(repo, pg_engine_with_schema):
    old = datetime(2026, 6, 10, tzinfo=UTC)
    repo.append(_turn("dead"), source="telemetry", received_at=old)
    dead_id = repo.find("claude_code", "dead")["id"]
    repo.append(_turn("alive")[:1], source="telemetry", received_at=old)
    repo.append(_turn("alive")[1:], source="telemetry", received_at=datetime(2026, 7, 20, tzinfo=UTC))
    assert repo.prune_sessions(30, now=datetime(2026, 7, 25, tzinfo=UTC)) == 1
    assert repo.find("claude_code", "dead") is None and repo.events(dead_id) == []
    assert repo.find("claude_code", "alive") is not None and _events_in(pg_engine_with_schema, "alive") == 5
    assert _partition_exists(pg_engine_with_schema, "client_session_events_2026_06")


def test_a_month_held_back_by_a_live_session_deletes_only_its_expired_sessions(repo, pg_engine_with_schema):
    old = datetime(2026, 6, 10, tzinfo=UTC)
    repo.append(_turn("dead"), source="telemetry", received_at=old)
    dead_id = repo.find("claude_code", "dead")["id"]
    repo.append(_turn("alive")[:1], source="telemetry", received_at=old)
    repo.append(_turn("alive")[1:], source="telemetry", received_at=T0)
    removed = repo.prune_sessions(30, now=T0)
    assert removed == 1 and repo.find("claude_code", "alive") is not None
    assert repo.find("claude_code", "dead") is None and repo.events(dead_id) == []
    assert _events_in(pg_engine_with_schema, "alive") == 5
    assert _partition_exists(pg_engine_with_schema, "client_session_events_2026_06")


def test_prune_with_retention_off_touches_nothing(repo):
    repo.append(_turn("old"), source="telemetry", received_at=datetime(2026, 6, 10, tzinfo=UTC))
    assert repo.prune_sessions(0, now=T0) == 0
    assert repo.find("claude_code", "old") is not None


def test_old_raw_batch_partitions_are_dropped(repo, pg_engine_with_schema):
    repo.drop_batches_before(T0.date() + timedelta(days=1))
    for day in (T0 - timedelta(days=10), T0 - timedelta(days=7), T0):
        repo.ensure_day(day)
    assert repo.drop_batches_before((T0 - timedelta(days=7)).date()) == 1
    assert not _partition_exists(pg_engine_with_schema, "telemetry_batches_2026_09_23")
    assert _partition_exists(pg_engine_with_schema, "telemetry_batches_2026_09_26")
    assert _partition_exists(pg_engine_with_schema, "telemetry_batches_2026_10_03")
    assert repo.drop_batches_before((T0 - timedelta(days=7)).date()) == 0


def test_purge_owner_releases_identities_assigned_to_the_account(repo, pg_engine_with_schema):
    from src.session_telemetry.ownership import ClientIdentity

    with pg_engine_with_schema.begin() as conn:
        identity_id, _ = repo.upsert_identity_in(conn, ClientIdentity("email", "gone@example.com"), T0)
    repo.assign_identity(identity_id, "u-gone", "admin")
    repo.purge_owner("u-gone")
    assert repo.get_identity(identity_id)["user_id"] is None


def test_purge_owner_forgets_the_account_as_the_assigner_of_other_identities(repo, pg_engine_with_schema):
    from src.session_telemetry.ownership import ClientIdentity

    with pg_engine_with_schema.begin() as conn:
        identity_id, _ = repo.upsert_identity_in(conn, ClientIdentity("email", "kept@example.com"), T0)
    repo.assign_identity(identity_id, "u-stays", "u-gone")
    repo.purge_owner("u-gone")
    identity = repo.get_identity(identity_id)
    assert identity["user_id"] == "u-stays" and identity["assigned_by"] is None


def test_a_busy_partition_is_skipped_and_dropped_on_the_next_run(repo, pg_engine_with_schema, monkeypatch):
    old = T0 - timedelta(days=10)
    repo.drop_batches_before(T0.date() + timedelta(days=1))
    repo.ensure_day(old)
    with pg_engine_with_schema.connect() as holder:
        holder.exec_driver_sql("begin")
        holder.exec_driver_sql("select count(*) from telemetry_batches_2026_09_23")
        with monkeypatch.context() as short_wait:
            short_wait.setattr("src.repositories.client_sessions_pg._DROP_LOCK_TIMEOUT", "100ms")
            assert repo.drop_batches_before(T0.date()) == 0
        holder.exec_driver_sql("rollback")
    assert _partition_exists(pg_engine_with_schema, "telemetry_batches_2026_09_23")
    assert repo.drop_batches_before(T0.date()) == 1


def _projected(engine, key: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "insert into usage_session_summary (session_file, session_id, username, processor_version) "
                "values (:k, 's', 'a@x', 13)"
            ),
            {"k": key},
        )
        conn.execute(sa.text("insert into session_annotations (session_file) values (:k)"), {"k": key})
        conn.execute(
            sa.text(
                "insert into session_processor_state (processor_name, session_file, username) values ('p', :k, 'a@x')"
            ),
            {"k": key},
        )
        conn.execute(
            sa.text("insert into usage_turns (id, session_file, turn_uuid) values (:i, :k, 't1')"),
            {"i": f"turn-{key}", "k": key},
        )
        refresh_turn_days_in(conn, [key])
        conn.execute(
            sa.text(
                "insert into usage_events (id, session_id, session_file, username, event_type, source, "
                "occurred_at, processor_version) values (:i, 's', :k, 'a@x', 'tool_use', 'builtin', now(), 13)"
            ),
            {"i": f"event-{key}", "k": key},
        )


def _projected_count(engine, key: str) -> int:
    with engine.connect() as conn:
        return sum(
            conn.execute(sa.text(f"select count(*) from {t} where session_file = :k"), {"k": key}).scalar_one()
            for t in (
                "usage_session_summary",
                "usage_turns",
                "usage_turn_days",
                "usage_events",
                "session_annotations",
                "session_processor_state",
            )
        )


def test_a_legacy_key_is_reserved_once_and_falls_back_when_taken(repo):
    repo.append(_turn("k1"), source="telemetry", received_at=T0)
    repo.append(_turn("k2"), source="telemetry", received_at=T0)
    one, two = repo.find("claude_code", "k1")["id"], repo.find("claude_code", "k2")["id"]
    assert repo.reserve_legacy_key(one, "telemetry/k.jsonl", "telemetry/f1.jsonl") == "telemetry/k.jsonl"
    assert repo.reserve_legacy_key(one, "telemetry/other.jsonl", "telemetry/f9.jsonl") == "telemetry/k.jsonl"
    assert repo.reserve_legacy_key(two, "telemetry/k.jsonl", "telemetry/f2.jsonl") == "telemetry/f2.jsonl"
    assert repo.find_by_legacy_key("telemetry/f2.jsonl")["id"] == two
    assert repo.find_by_legacy_key("telemetry/none.jsonl") is None
    assert repo.reserve_legacy_key("gone", "telemetry/x.jsonl", "telemetry/y.jsonl") is None


def test_a_projection_claim_holds_only_for_the_revision_it_read(repo, pg_engine_with_schema):
    repo.append(_turn("c1"), source="telemetry", received_at=T0)
    session = repo.find("claude_code", "c1")
    with pg_engine_with_schema.begin() as conn:
        assert repo.claim_projection_in(conn, session["id"], session["revision"]) is True
        repo.mark_projected_in(conn, session["id"], session["revision"])
    with pg_engine_with_schema.begin() as conn:
        assert repo.claim_projection_in(conn, session["id"], session["revision"] - 1) is False
        assert repo.claim_projection_in(conn, "gone", 0) is False
    assert repo.get(session["id"])["projected_revision"] == session["revision"]
    assert repo.forget_projections() == [session["id"]]
    assert repo.get(session["id"])["projected_revision"] is None


def test_assignment_returns_the_sessions_it_moved(repo, pg_engine_with_schema):
    from src.repositories.client_sessions_pg import Owner
    from src.session_telemetry.ownership import ClientIdentity

    with pg_engine_with_schema.begin() as conn:
        identity, _ = repo.upsert_identity_in(conn, ClientIdentity("install", "i-1"), T0)
    repo.append(_turn("a1"), source="telemetry", owner=Owner(None, None, identity), received_at=T0)
    sid = repo.find("claude_code", "a1")["id"]
    assert repo.assign_identity_sessions(identity, "u-1", "u-admin") == [sid]
    assert repo.assign_identity_sessions(identity, "u-1", "u-admin") == []
    assert repo.unassign_identity_sessions(identity) == [sid]
    assert repo.assign_identity_sessions("nope", "u-1", "u-admin") is None
    assert repo.unassign_identity_sessions("nope") is None


def test_prune_deletes_the_projected_rows_of_the_sessions_it_removes(repo, pg_engine_with_schema):
    repo.append(_turn("dead"), source="telemetry", received_at=datetime(2026, 10, 1, tzinfo=UTC))
    repo.append(_turn("live"), source="telemetry", received_at=T0)
    for name in ("dead", "live"):
        repo.reserve_legacy_key(
            repo.find("claude_code", name)["id"], f"telemetry/{name}.jsonl", f"telemetry/x-{name}.jsonl"
        )
        _projected(pg_engine_with_schema, f"telemetry/{name}.jsonl")
    _projected(pg_engine_with_schema, "u1/upload.jsonl")
    assert repo.prune_sessions(1, now=T0) == 1
    assert _projected_count(pg_engine_with_schema, "telemetry/dead.jsonl") == 0
    assert _projected_count(pg_engine_with_schema, "telemetry/live.jsonl") == 6
    assert _projected_count(pg_engine_with_schema, "u1/upload.jsonl") == 6


def test_purge_owner_deletes_the_projected_rows_of_the_owners_sessions(repo, pg_engine_with_schema):
    from src.repositories.client_sessions_pg import Owner

    repo.append(_turn("p1"), source="telemetry", owner=Owner("u-gone", "token"), received_at=T0)
    repo.append(_turn("p2"), source="telemetry", owner=Owner("u-stays", "token"), received_at=T0)
    for name in ("p1", "p2"):
        repo.reserve_legacy_key(
            repo.find("claude_code", name)["id"], f"telemetry/{name}.jsonl", f"telemetry/x-{name}.jsonl"
        )
        _projected(pg_engine_with_schema, f"telemetry/{name}.jsonl")
    assert repo.purge_owner("u-gone") == 1
    assert _projected_count(pg_engine_with_schema, "telemetry/p1.jsonl") == 0
    assert _projected_count(pg_engine_with_schema, "telemetry/p2.jsonl") == 6


def test_ingest_status_counts_a_session_that_also_has_an_uploaded_summary(repo, pg_engine_with_schema):
    repo.append(_turn("dup"), source="telemetry", received_at=T0)
    repo.append(_turn("solo"), source="telemetry", received_at=T0)
    repo.reserve_legacy_key(repo.find("claude_code", "solo")["id"], "telemetry/solo.jsonl", "telemetry/x.jsonl")
    with pg_engine_with_schema.begin() as conn:
        for key, sid in (("u1/dup.jsonl", "dup"), ("u1/chat-solo.jsonl", "solo"), ("telemetry/solo.jsonl", "solo")):
            conn.execute(
                sa.text(
                    "insert into usage_session_summary (session_file, session_id, username, processor_version) "
                    "values (:k, :s, 'a@x', 13)"
                ),
                {"k": key, "s": sid},
            )
    assert repo.ingest_status()["duplicate_summaries"] == 1


def test_owners_by_legacy_key_and_identity(repo):
    from src.repositories.client_sessions_pg import Owner, identity_of

    repo.append(_turn("o1"), source="telemetry", owner=Owner("u-1", "client"), received_at=T0)
    repo.reserve_legacy_key(repo.find("claude_code", "o1")["id"], "telemetry/o1.jsonl", "telemetry/x.jsonl")
    owners = repo.owners_by_legacy_key(["telemetry/o1.jsonl", "telemetry/none.jsonl"])
    assert owners == {
        "telemetry/o1.jsonl": {
            "legacy_key": "telemetry/o1.jsonl",
            "client": "claude_code",
            "owner_user_id": "u-1",
            "owner_source": "client",
            "os_type": None,
            "identity_id": None,
            "identity_kind": None,
        }
    }
    assert identity_of("client", "u-1") == "claimed"
    assert identity_of("token", "u-1") == "verified" and identity_of("upload", "u-1") == "verified"
    assert identity_of("admin", "u-1") == "assigned" and identity_of(None, None) == "unassigned"


def test_search_content_returns_the_first_matching_event_per_session(repo):
    repo.append(_turn("q1"), source="telemetry", received_at=T0)
    repo.reserve_legacy_key(repo.find("claude_code", "q1")["id"], "telemetry/q1.jsonl", "telemetry/x.jsonl")
    assert repo.search_content(["telemetry/q1.jsonl"], "DON") == {"telemetry/q1.jsonl": ("response", "done")}
    assert repo.search_content(["telemetry/q1.jsonl"], "50%_") == {}
    assert repo.search_content([], "done") == {}
    assert repo.search_content(["telemetry/q1.jsonl"], "%") == {}
    assert repo.search_content(["telemetry/q1.jsonl"], "_") == {}


def test_search_content_finds_a_command_kept_only_in_attrs(repo):
    repo.append(
        [
            make_event(
                "claude_code", "q2", "t:b", "tool_call", T0, tool_name="Bash", ref="b", attrs={"command": "make verify"}
            )
        ],
        source="telemetry",
        received_at=T0,
    )
    repo.reserve_legacy_key(repo.find("claude_code", "q2")["id"], "telemetry/q2.jsonl", "telemetry/y.jsonl")
    assert repo.search_content(["telemetry/q2.jsonl"], "make VERIFY") == {
        "telemetry/q2.jsonl": ("tool_call", "make verify")
    }


def test_two_clients_sharing_a_session_id_are_not_duplicates(repo):
    for client, fallback in (("claude_code", "telemetry/c1.jsonl"), ("codex", "telemetry/c2.jsonl")):
        repo.append(_turn("shared", client), source="telemetry", received_at=T0)
        session = repo.find(client, "shared")
        key = repo.reserve_legacy_key(session["id"], "telemetry/shared.jsonl", fallback)
        with repo.engine.begin() as conn:
            conn.execute(
                sa.text(
                    "insert into usage_session_summary (session_file, session_id, processor_version, origin) "
                    "values (:k, 'shared', 13, 'telemetry')"
                ),
                {"k": key},
            )
    assert repo.ingest_status()["duplicate_summaries"] == 0


def test_two_summaries_matching_one_store_session_count_once(repo, pg_engine_with_schema):
    repo.append(_turn("twice"), source="telemetry", received_at=T0)
    with pg_engine_with_schema.begin() as conn:
        for key, sid in (("u1/twice.jsonl", "other"), ("u2/x.jsonl", "twice")):
            conn.execute(
                sa.text(
                    "insert into usage_session_summary (session_file, session_id, username, processor_version) "
                    "values (:k, :s, 'a@x', 13)"
                ),
                {"k": key, "s": sid},
            )
    assert repo.ingest_status()["duplicate_summaries"] == 1


def test_a_summary_matches_by_file_stem_alone(repo, pg_engine_with_schema):
    repo.append(_turn("stem"), source="telemetry", received_at=T0)
    with pg_engine_with_schema.begin() as conn:
        conn.execute(
            sa.text(
                "insert into usage_session_summary (session_file, session_id, username, processor_version) "
                "values ('u1/stem.jsonl', 'unrelated', 'a@x', 13)"
            )
        )
    assert repo.ingest_status()["duplicate_summaries"] == 1


def _rows(engine, table: str, key: str) -> int:
    with engine.connect() as conn:
        return conn.execute(sa.text(f"select count(*) from {table} where session_file = :k"), {"k": key}).scalar_one()


def test_a_file_replaces_hashed_telemetry_usage_but_not_a_named_one(repo):
    repo.append(
        [
            make_event("claude_code", "s1", "u:h:" + "a" * 32, "usage", T0, model="m", input_tokens=5),
            make_event("claude_code", "s1", "u:sub1", "usage", T0, model="m", input_tokens=7, agent="general-purpose"),
        ],
        source="telemetry",
        received_at=T0,
    )
    [result] = repo.append(
        [make_event("claude_code", "s1", "u:req9", "usage", T0, model="m", input_tokens=5)],
        source="file",
        received_at=T0,
        drop_hashed_usage=True,
    )
    assert result.changed
    assert sorted(e["event_key"] for e in repo.events(result.session_id)) == ["u:req9", "u:sub1"]


def test_hashed_usage_stays_when_the_file_brings_none(repo):
    repo.append(
        [make_event("claude_code", "s1", "u:h:" + "b" * 32, "usage", T0, model="m", input_tokens=5)],
        source="telemetry",
        received_at=T0,
    )
    [result] = repo.append(
        [make_event("claude_code", "s1", "p:1", "prompt", T0, content="hi")],
        source="file",
        received_at=T0,
        drop_hashed_usage=True,
    )
    assert sorted(e["event_key"] for e in repo.events(result.session_id)) == ["p:1", "u:h:" + "b" * 32]


def test_a_files_own_hashed_usage_is_never_dropped(repo):
    key = "u:h:" + "c" * 32
    usage = [make_event("claude_code", "s1", key, "usage", T0, model="m", input_tokens=5)]
    repo.append(usage, source="file", received_at=T0)
    [result] = repo.append(usage, source="file", received_at=T0, drop_hashed_usage=True)
    assert [e["event_key"] for e in repo.events(result.session_id)] == [key]


def _usage(key, at, tokens, **fields):
    return make_event("claude_code", "s1", key, "usage", at, model="m", input_tokens=tokens, **fields)


def _merge_then_retract(repo, *, private):
    from src.repositories.client_sessions_pg import Owner

    owner = Owner("u1", "token")
    telemetry = [
        make_event("claude_code", "s1", "p:1", "prompt", T0, content="typed"),
        make_event("claude_code", "s1", "t:x", "tool_call", T0, ref="x", tool_name="Bash"),
        _usage("u:r1", T0, 5, output_tokens=40),
        _usage("u:h:" + "a" * 32, T0 + timedelta(seconds=9), 7, cache_read_tokens=200),
        _usage("u:h:" + "b" * 32, T0 + timedelta(hours=1), 7, cache_read_tokens=200),
        _usage("u:h:" + "c" * 32, T0, 13),
        _usage("u:h:" + "d" * 32, T0 + timedelta(days=1), 17),
    ]
    repo.append(telemetry, source="telemetry", owner=owner, received_at=T0)
    sid = repo.find("claude_code", "s1")["id"]
    before = {e["event_key"]: e for e in repo.events(sid)}
    upload = [
        make_event("claude_code", "s1", "p:1", "prompt", T0, content="typed, from the file"),
        _usage("u:r1", T0, 5, output_tokens=41),
        _usage("u:r2", T0 + timedelta(seconds=2), 7, cache_read_tokens=200),
        _usage("u:r4", T0 + timedelta(hours=3), 7, cache_read_tokens=200),
        _usage("u:r5", datetime(1970, 1, 1, tzinfo=UTC), 13),
        _usage("u:r6", datetime(1970, 1, 1, tzinfo=UTC), 17),
        _usage("u:r3", T0, 11, attrs={"cwd": "/work"}),
        make_event("claude_code", "s1", "t:x", "tool_call", T0, ref="x", tool_name="Bash", content="{}"),
        make_event("claude_code", "s1", "r:x", "tool_result", T0, ref="x", content="file only"),
    ]
    for redelivered in ([], telemetry[3:4]):
        repo.append(redelivered, source="telemetry", owner=owner, received_at=T0)
        repo.append_adopting_key(
            upload,
            legacy_key="u1/s1.jsonl",
            source="file",
            owner=Owner("u1", "upload"),
            received_at=T0,
            drop_hashed_usage=True,
        )
        merged = {e["event_key"] for e in repo.events(sid)}
        assert merged == {
            "p:1",
            "t:x",
            "u:r1",
            "u:r2",
            "u:r3",
            "u:r4",
            "u:r5",
            "u:r6",
            "r:x",
            "u:h:" + "b" * 32,
            "u:h:" + "d" * 32,
        }
    if private:
        repo.mark_private("s1", "u1")
    traced = make_event("claude_code", "s1", "t:x", "tool_call", T0, ref="x", attrs={"command": "ls"})
    repo.append([_usage("u:r3", T0, 11), traced], source="telemetry", owner=owner, received_at=T0)
    assert repo.retract_files(["u1/s1.jsonl"]) == (1, [sid])
    return before, {e["event_key"]: e for e in repo.events(sid)}


def test_a_retraction_restores_the_telemetry_rows_the_file_took_over_and_drops_the_rest(repo):
    before, after = _merge_then_retract(repo, private=False)
    assert set(after) == {*before, "u:r3"}
    assert {e["source"] for e in after.values()} == {"telemetry"}
    assert after["t:x"]["attrs"] == {"command": "ls"}
    for key, event in before.items():
        if key != "t:x":
            assert {c: after[key][c] for c in event} == event


def test_a_private_mark_scrubs_the_kept_telemetry_row_before_a_retraction_restores_it(repo):
    before, after = _merge_then_retract(repo, private=True)
    assert set(after) == {*before, "u:r3"}
    assert after["p:1"]["content"] is None
    assert [after[k]["input_tokens"] for k in sorted(before)] == [None, None, 7, 7, 13, 17, 5]


def test_adopting_a_key_clears_the_old_projection_and_moves_its_annotation(repo, pg_engine_with_schema):
    repo.append(_turn("a1"), source="telemetry", received_at=T0)
    sid = repo.find("claude_code", "a1")["id"]
    repo.reserve_legacy_key(sid, "telemetry/a1.jsonl", "telemetry/x-a1.jsonl")
    _projected(pg_engine_with_schema, "telemetry/a1.jsonl")
    with pg_engine_with_schema.begin() as conn:
        repo.mark_projected_in(conn, sid, 1)
    assert repo.adopt_legacy_key(sid, "u1/a1.jsonl") == "u1/a1.jsonl"
    session = repo.get(sid)
    assert session["legacy_key"] == "u1/a1.jsonl" and session["projected_revision"] is None
    for table in ("usage_session_summary", "usage_turns", "usage_turn_days", "usage_events"):
        assert _rows(pg_engine_with_schema, table, "telemetry/a1.jsonl") == 0
    assert _rows(pg_engine_with_schema, "session_annotations", "u1/a1.jsonl") == 1
    assert _rows(pg_engine_with_schema, "session_annotations", "telemetry/a1.jsonl") == 0


def test_adopting_a_key_on_an_unprojected_session_just_sets_it(repo):
    repo.append(_turn("a2"), source="telemetry", received_at=T0)
    sid = repo.find("claude_code", "a2")["id"]
    assert repo.adopt_legacy_key(sid, "u1/a2.jsonl") == "u1/a2.jsonl"
    assert repo.get(sid)["legacy_key"] == "u1/a2.jsonl"
    assert repo.adopt_legacy_key(sid, "u1/a2.jsonl") == "u1/a2.jsonl"


def test_an_adopted_upload_key_is_kept_by_a_second_file(repo):
    repo.append(_turn("a3"), source="telemetry", received_at=T0)
    sid = repo.find("claude_code", "a3")["id"]
    repo.adopt_legacy_key(sid, "u1/a3.jsonl")
    assert repo.adopt_legacy_key(sid, "u2/a3.jsonl") == "u1/a3.jsonl"
    assert repo.get(sid)["legacy_key"] == "u1/a3.jsonl"


def test_adopting_a_taken_key_changes_nothing(repo):
    repo.append(_turn("a4"), source="telemetry", received_at=T0)
    repo.append(_turn("a5"), source="telemetry", received_at=T0)
    one, two = repo.find("claude_code", "a4")["id"], repo.find("claude_code", "a5")["id"]
    repo.adopt_legacy_key(one, "u1/shared.jsonl")
    assert repo.adopt_legacy_key(two, "u1/shared.jsonl") is None
    assert repo.get(two)["legacy_key"] is None


def test_adopting_for_an_unknown_session_does_nothing(repo):
    assert repo.adopt_legacy_key("gone", "u1/x.jsonl") is None
