from __future__ import annotations

import asyncio
import math
import time
from datetime import date, datetime

import pytest

from app.api.mcp_policy import CallerAuthority
from app.services.passthrough_call import Attribution, PassthroughContext, PassthroughOutcome
from src.artifacts.mcp_fetch import (
    FetchLimits,
    fetch_digest,
    reserve_fetch_call,
    resolve_arguments,
    resolved_args_digest,
    run_fetches,
)

RUN_DATE = date(2026, 3, 1)
COLUMNS = [
    {"name": "id", "path": "id", "type": "BIGINT", "required": True},
    {"name": "login", "path": "user.login", "type": "VARCHAR"},
]


def _ctx(principal, attribution):
    return PassthroughContext(
        authority=CallerAuthority(user_id=principal["id"]), reader_credential_only=True, attribution=attribution
    )


def _ok(data, text: str | None = None) -> PassthroughOutcome:
    body = text if text is not None else "x" * 10
    return PassthroughOutcome("ok", "ok", text=body, data=data, response_bytes=len(body))


class Upstream:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list[tuple[str, dict, PassthroughContext]] = []

    async def __call__(self, tool_id, arguments, ctx):
        self.calls.append((tool_id, dict(arguments), ctx))
        answer = self.answers.pop(0)
        return answer(arguments) if callable(answer) else answer


def _fetch(**overrides) -> dict:
    fetch = {
        "name": "issues",
        "source": "github",
        "tool": "search_issues",
        "arguments": {"q": "repo:x"},
        "rows_path": "items",
        "columns": COLUMNS,
    }
    fetch.update(overrides)
    return fetch


def _run(fetches, upstream, *, limits=None, budget=None, deadline_s: float = 30.0, run_date: date = RUN_DATE):
    return asyncio.run(
        run_fetches(
            fetches,
            {"id": "u1"},
            run_date=run_date,
            deadline=time.monotonic() + deadline_s,
            attribution=Attribution("art1", 2, "run1"),
            limits=limits or FetchLimits(),
            call=upstream,
            budget=budget or (lambda artifact_id, cap: True),
            resolve_tool=lambda source, tool: f"{source}.{tool}",
            context_factory=_ctx,
        )
    )


def _cursor_fetch(**overrides):
    fields = {"paging": {"cursor_arg": "after", "next_cursor_path": "next", "has_more_path": "more"}, "max_pages": 5}
    return _fetch(**{**fields, **overrides})


def test_cursor_pages_are_followed_until_upstream_says_done():
    upstream = Upstream(
        _ok({"items": [{"id": 1, "user": {"login": "a"}}], "next": "c2", "more": True}),
        _ok({"items": [{"id": 2}], "next": None, "more": False}),
    )
    result = _run([_cursor_fetch()], upstream).fetches["issues"]
    assert result.kind == "ok" and result.complete
    assert result.rows == ((1, "a"), (2, None))
    assert result.columns == (("id", "BIGINT"), ("login", "VARCHAR"))
    assert [call[1].get("after") for call in upstream.calls] == [None, "c2"]
    assert result.pages == 2 and result.row_count == 2


def test_a_repeated_cursor_fails_the_fetch_as_a_loop():
    upstream = Upstream(
        _ok({"items": [{"id": 1}], "next": "c2", "more": True}),
        _ok({"items": [{"id": 2}], "next": "c2", "more": True}),
    )
    result = _run([_cursor_fetch()], upstream).fetches["issues"]
    assert (result.kind, result.reason) == ("invalid", "fetch_paging_loop")
    assert result.rows == ()


def test_more_pages_without_a_cursor_fails_the_fetch_as_a_loop():
    upstream = Upstream(_ok({"items": [{"id": 1}], "more": True}))
    result = _run([_cursor_fetch()], upstream).fetches["issues"]
    assert (result.kind, result.reason) == ("invalid", "fetch_paging_loop")


def test_a_page_failing_midway_fails_the_whole_fetch_with_its_outcome():
    upstream = Upstream(
        _ok({"items": [{"id": 1}], "next": "c2", "more": True}),
        PassthroughOutcome("upstream_error", "upstream_failed", "boom"),
    )
    result = _run([_cursor_fetch()], upstream).fetches["issues"]
    assert (result.kind, result.reason) == ("upstream_error", "upstream_failed")
    assert result.rows == ()


def test_the_page_cap_keeps_rows_and_marks_the_fetch_incomplete():
    upstream = Upstream(*[_ok({"items": [{"id": n}], "next": f"c{n}", "more": True}) for n in range(1, 4)])
    result = _run([_cursor_fetch(max_pages=2)], upstream).fetches["issues"]
    assert result.kind == "ok"
    assert (result.complete, result.reason) == (False, "page_cap")
    assert result.rows == ((1, None), (2, None))
    assert len(upstream.calls) == 2


def test_the_instance_page_limit_caps_the_declared_max_pages():
    upstream = Upstream(*[_ok({"items": [{"id": n}], "next": f"c{n}", "more": True}) for n in range(1, 6)])
    result = _run([_cursor_fetch(max_pages=5)], upstream, limits=FetchLimits(max_pages=3)).fetches["issues"]
    assert (result.complete, result.reason, result.pages) == (False, "page_cap", 3)


def test_an_upstream_incomplete_flag_marks_the_fetch_incomplete():
    upstream = Upstream(_ok({"items": [{"id": 1}], "incomplete_results": True}))
    result = _run([_fetch(incomplete_path="incomplete_results")], upstream).fetches["issues"]
    assert result.kind == "ok"
    assert (result.complete, result.reason) == (False, "upstream_incomplete")


def test_page_paging_stops_on_a_short_page():
    upstream = Upstream(
        _ok({"items": [{"id": 1}, {"id": 2}]}),
        _ok({"items": [{"id": 3}]}),
    )
    fetch = _fetch(
        arguments={"q": "x", "perPage": 2},
        paging={"page_arg": "page", "start": 1, "per_page_arg": "perPage"},
        max_pages=10,
    )
    result = _run([fetch], upstream).fetches["issues"]
    assert result.complete and result.row_count == 3
    assert [call[1]["page"] for call in upstream.calls] == [1, 2]


def test_relative_dates_resolve_once_from_the_frozen_run_date():
    seen = []

    def answer(arguments):
        seen.append(arguments["since"])
        return _ok(
            {"items": [{"id": len(seen)}], "next": f"c{len(seen)}" if len(seen) < 2 else None, "more": len(seen) < 2}
        )

    fetch = _cursor_fetch(arguments={"since": {"$relative_date": {"days_ago": 1}}})
    run = _run([fetch], Upstream(answer, answer), run_date=date(2026, 1, 1))
    assert seen == ["2025-12-31", "2025-12-31"]
    assert run.resolved_args_digest == resolved_args_digest([fetch], date(2026, 1, 1))
    assert run.resolved_args_digest != resolved_args_digest([fetch], date(2026, 1, 2))


def test_the_resolver_never_reads_the_clock(monkeypatch):
    import src.artifacts.mcp_fetch as module

    class Midnight(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, 2, 0, 0, 1, tzinfo=tz)

    monkeypatch.setattr(module, "datetime", Midnight)
    marker = {"$relative_date": {"days_ago": 0, "format": "datetime"}}
    assert resolve_arguments({"a": marker, "b": [{"$relative_date": "today"}]}, date(2026, 1, 1)) == {
        "a": "2026-01-01T00:00:00Z",
        "b": ["2026-01-01"],
    }


def test_concat_joins_strings_and_dates():
    resolved = resolve_arguments(
        {"q": {"$concat": ["repo:x updated:>", {"$relative_date": {"days_ago": 7}}]}}, date(2026, 3, 8)
    )
    assert resolved == {"q": "repo:x updated:>2026-03-01"}


def test_a_literal_today_is_left_alone():
    assert resolve_arguments({"q": "today", "n": ["today"]}, RUN_DATE) == {"q": "today", "n": ["today"]}


@pytest.mark.parametrize(
    "arguments",
    [
        {"q": {"$now": {}}},
        {"q": {"$relative_date": {"days_ago": -1}}},
        {"q": {"$relative_date": {"days_ago": True}}},
        {"q": {"$concat": ["a", 1]}},
        {"q": {"$concat": ["a" * 2001]}},
    ],
)
def test_bad_argument_operators_fail_the_fetch_without_a_call(arguments):
    upstream = Upstream()
    result = _run([_fetch(arguments=arguments)], upstream).fetches["issues"]
    assert (result.kind, result.reason) == ("invalid", "fetch_arguments_invalid")
    assert upstream.calls == []


def test_an_empty_list_is_zero_rows_with_the_declared_schema():
    result = _run([_fetch()], Upstream(_ok({"items": []}))).fetches["issues"]
    assert result.kind == "ok" and result.rows == ()
    assert result.columns == (("id", "BIGINT"), ("login", "VARCHAR"))


def test_a_non_list_at_rows_path_is_not_tabular():
    result = _run([_fetch()], Upstream(_ok({"items": {"id": 1}}))).fetches["issues"]
    assert (result.kind, result.reason) == ("invalid", "fetch_not_tabular")


def test_a_missing_required_column_is_a_shape_change():
    result = _run([_fetch()], Upstream(_ok({"items": [{"user": {"login": "a"}}]}))).fetches["issues"]
    assert (result.kind, result.reason) == ("invalid", "fetch_shape_changed")
    assert "id" in result.message


def test_a_value_that_does_not_cast_is_a_type_error():
    result = _run([_fetch()], Upstream(_ok({"items": [{"id": "twelve"}]}))).fetches["issues"]
    assert (result.kind, result.reason) == ("invalid", "fetch_type_error")
    assert "issues" in result.message and "id" in result.message


@pytest.mark.parametrize("value", [math.nan, math.inf, "NaN", "-inf"])
def test_non_finite_numbers_are_refused(value):
    fetch = _fetch(columns=[{"name": "score", "path": "score", "type": "DOUBLE"}])
    result = _run([fetch], Upstream(_ok({"items": [{"score": value}]}))).fetches["issues"]
    assert result.reason == "fetch_type_error"


def test_non_finite_numbers_inside_json_columns_are_refused():
    fetch = _fetch(columns=[{"name": "raw", "path": "raw", "type": "JSON"}])
    result = _run([fetch], Upstream(_ok({"items": [{"raw": {"x": math.nan}}]}))).fetches["issues"]
    assert result.reason == "fetch_type_error"


def test_binary_values_are_refused():
    fetch = _fetch(columns=[{"name": "raw", "path": "raw", "type": "JSON"}])
    result = _run([fetch], Upstream(_ok({"items": [{"raw": [b"\x00"]}]}))).fetches["issues"]
    assert result.reason == "fetch_type_error"


def test_values_come_back_typed_for_insertion():
    columns = [
        {"name": "n", "path": "n", "type": "BIGINT"},
        {"name": "f", "path": "f", "type": "DOUBLE"},
        {"name": "b", "path": "b", "type": "BOOLEAN"},
        {"name": "d", "path": "d", "type": "DATE"},
        {"name": "t", "path": "t", "type": "TIMESTAMP"},
        {"name": "j", "path": "j", "type": "JSON"},
        {"name": "s", "path": "s", "type": "VARCHAR"},
    ]
    row = {"n": "42", "f": 1, "b": True, "d": "2026-03-01", "t": "2026-03-01T10:00:00Z", "j": {"a": [1]}, "s": None}
    result = _run([_fetch(columns=columns)], Upstream(_ok({"items": [row]}))).fetches["issues"]
    assert result.rows == ((42, 1.0, True, date(2026, 3, 1), datetime(2026, 3, 1, 10, 0), '{"a":[1]}', None),)


def test_dedupe_keeps_the_first_row_per_key():
    upstream = Upstream(
        _ok({"items": [{"id": 1, "user": {"login": "a"}}, {"id": 2}], "next": "c2", "more": True}),
        _ok({"items": [{"id": 1, "user": {"login": "again"}}, {"id": 3}], "more": False}),
    )
    result = _run([_cursor_fetch(dedupe_on="id")], upstream).fetches["issues"]
    assert result.rows == ((1, "a"), (2, None), (3, None))


def test_rows_over_the_cap_fail_the_fetch():
    upstream = Upstream(_ok({"items": [{"id": n} for n in range(5)]}))
    result = _run([_fetch()], upstream, limits=FetchLimits(max_rows=4)).fetches["issues"]
    assert (result.kind, result.reason) == ("too_large", "fetch_too_large")
    assert result.rows == ()


def test_each_call_carries_the_byte_cap_so_the_service_refuses_before_parsing():
    upstream = Upstream(PassthroughOutcome("too_large", "response_too_large", "too big"))
    result = _run([_fetch()], upstream, limits=FetchLimits(max_fetch_bytes=1000)).fetches["issues"]
    assert upstream.calls[0][2].max_response_bytes == 1000
    assert upstream.calls[0][2].reader_credential_only is True
    assert (result.kind, result.reason) == ("too_large", "response_too_large")


def test_the_run_byte_cap_spans_every_fetch():
    first = _fetch(name="a")
    second = _fetch(name="b")
    upstream = Upstream(_ok({"items": [{"id": 1}]}, "x" * 600), _ok({"items": [{"id": 2}]}, "x" * 600))
    run = _run([first, second], upstream, limits=FetchLimits(max_fetch_bytes=1000, max_run_bytes=1000, concurrency=1))
    assert run.fetches["a"].ok
    assert run.fetches["b"].kind == "too_large"
    assert upstream.calls[1][2].max_response_bytes == 400


def test_the_deadline_cancels_in_flight_calls():
    cancelled = []

    async def slow(tool_id, arguments, ctx):
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.append(tool_id)
            raise

    started = time.monotonic()
    run = _run([_fetch()], slow, deadline_s=0.3)
    assert time.monotonic() - started < 5
    assert run.deadline_hit
    assert run.fetches["issues"].kind == "deadline"
    assert cancelled == ["github.search_issues"]
    assert not run.complete


def test_an_exhausted_budget_stops_before_the_call_and_is_shared_across_runs():
    used: dict[str, int] = {}

    def budget(artifact_id, cap):
        used[artifact_id] = used.get(artifact_id, 0) + 1
        return used[artifact_id] <= cap

    limits = FetchLimits(max_calls_per_day=3)
    pages = [_ok({"items": [{"id": n}], "next": f"c{n}", "more": True}) for n in range(1, 3)]
    first = _run([_cursor_fetch()], Upstream(*pages, _ok({"items": [], "more": False})), limits=limits, budget=budget)
    assert first.fetches["issues"].ok
    upstream = Upstream()
    second = _run([_fetch()], upstream, limits=limits, budget=budget)
    assert second.fetches["issues"].kind == "budget_exhausted"
    assert upstream.calls == []
    assert used == {"art1": 4}


def test_concurrency_is_bounded_across_fetches():
    active = {"now": 0, "peak": 0}

    async def tracked(tool_id, arguments, ctx):
        active["now"] += 1
        active["peak"] = max(active["peak"], active["now"])
        await asyncio.sleep(0.05)
        active["now"] -= 1
        return _ok({"items": []})

    fetches = [_fetch(name=f"f{n}") for n in range(5)]
    run = _run(fetches, tracked, limits=FetchLimits(concurrency=2))
    assert run.ok and active["peak"] == 2


def test_the_digest_covers_the_resolved_arguments_and_the_extraction():
    base = _fetch(arguments={"since": {"$relative_date": {"days_ago": 3}}})
    assert fetch_digest(base, RUN_DATE) == fetch_digest(dict(base), RUN_DATE)
    assert fetch_digest(base, RUN_DATE) != fetch_digest(
        _fetch(arguments={"since": "2026-02-26"}, rows_path="x"), RUN_DATE
    )
    assert fetch_digest(base, RUN_DATE) != fetch_digest({**base, "columns": COLUMNS[:1]}, RUN_DATE)


def test_the_daily_budget_counter_is_atomic_and_per_artifact(pg_engine):
    from alembic.config import Config

    from src.repositories.artifacts_pg import ArtifactsPgRepository
    from tests.db_pg._schema_replay import migrate_to_head
    from tests.db_pg.test_issue_reports_pg import REPO_ROOT

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    repo = ArtifactsPgRepository(pg_engine)
    assert [reserve_fetch_call("art-budget", 2, repo=repo) for _ in range(3)] == [True, True, False]
    assert reserve_fetch_call("art-other", 2, repo=repo) is True
    assert reserve_fetch_call("art-budget", 0, repo=repo) is True
