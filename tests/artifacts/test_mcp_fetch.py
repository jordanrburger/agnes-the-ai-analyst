from __future__ import annotations

import asyncio
import inspect
import math
import threading
import time
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.api.mcp_policy import CallerAuthority
from app.services.passthrough_call import UPSTREAM_ERROR, Attribution, PassthroughContext, PassthroughOutcome
from connectors.mcp.client import ToolCallResult
from src.artifacts.mcp_fetch import (
    FetchLimits,
    fetch_digest,
    reserve_fetch_call,
    resolve_arguments,
    resolved_args_digest,
    run_fetches,
)
from src.artifacts import run_dispatch
from src.artifacts.run_dispatch import SharedDispatch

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

    async def __call__(self, tool_id, arguments, ctx, before_dispatch=None):
        if before_dispatch is not None:
            held = before_dispatch()
            if inspect.isawaitable(held):
                held = await held
            if held is not None:
                return held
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


def _admit_all(fetch):
    return None


def _run(
    fetches,
    upstream,
    *,
    limits=None,
    budget=None,
    deadline_s: float = 30.0,
    run_date: date = RUN_DATE,
    admit=_admit_all,
    resolve_tool=None,
    clock=None,
    **extra,
):
    return asyncio.run(
        _runner(fetches, upstream, limits, budget, deadline_s, run_date, admit, resolve_tool, clock, **extra)
    )


def _runner(fetches, upstream, limits, budget, deadline_s, run_date, admit, resolve_tool, clock=None, **extra):
    now = clock or time.monotonic
    return run_fetches(
        fetches,
        {"id": "u1"},
        run_date=run_date,
        deadline=now() + deadline_s,
        attribution=Attribution("art1", 2, "run1"),
        limits=limits or FetchLimits(),
        call=upstream,
        budget=budget or (lambda artifact_id, cap: True),
        admit=admit,
        resolve_tool=resolve_tool or (lambda source, tool: f"{source}.{tool}"),
        context_factory=_ctx,
        clock=now,
        **extra,
    )


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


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


def _hinted_fetch(per_page: int, start: int = 1, max_pages: int = 10):
    return _fetch(
        arguments={"q": "x", "perPage": per_page},
        paging={"page_arg": "page", "per_page_arg": "perPage", "start": start, "total_path": "total"},
        max_pages=max_pages,
    )


def test_total_path_fetches_later_pages_in_parallel_and_keeps_page_order():
    active = {"now": 0, "peak": 0}
    pages = []
    gates: dict = {}

    def gate(name):
        return gates.setdefault(name, asyncio.Event())

    async def upstream(tool_id, arguments, ctx, before_dispatch=None):
        page = arguments["page"]
        pages.append(page)
        active["now"] += 1
        active["peak"] = max(active["peak"], active["now"])
        if page > 1:
            if active["now"] == 3:
                gate("all_in").set()
            await asyncio.wait_for(gate("all_in").wait(), timeout=10)
            if page < 4:
                await asyncio.wait_for(gate(page + 1).wait(), timeout=10)
        active["now"] -= 1
        gate(page).set()
        size = 2 if page < 4 else 1
        return _ok({"total": 7, "items": [{"id": page * 10 + n} for n in range(size)]})

    result = _run([_hinted_fetch(2)], upstream, limits=FetchLimits(page_concurrency=3)).fetches["issues"]
    assert result.ok and result.complete and result.pages == 4
    assert [row[0] for row in result.rows] == [10, 11, 20, 21, 30, 31, 40]
    assert sorted(pages) == [1, 2, 3, 4] and active["peak"] == 3


def test_the_first_short_page_in_order_ends_the_fetch_and_later_pages_are_ignored():
    later_failed = asyncio.Event()

    async def upstream(tool_id, arguments, ctx, before_dispatch=None):
        page = arguments["page"]
        if page == 1:
            return _ok({"total": 10, "items": [{"id": 1}, {"id": 2}]})
        if page == 2:
            await asyncio.wait_for(later_failed.wait(), timeout=10)
            return _ok({"total": 10, "items": [{"id": 3}]})
        later_failed.set()
        return PassthroughOutcome("upstream_error", "upstream_failed", "boom")

    result = _run([_hinted_fetch(2)], upstream, limits=FetchLimits(page_concurrency=4)).fetches["issues"]
    assert result.ok and result.complete
    assert [row[0] for row in result.rows] == [1, 2, 3] and result.pages == 2


def test_a_stale_low_total_continues_page_by_page_instead_of_truncating():
    seen = []

    async def upstream(tool_id, arguments, ctx, before_dispatch=None):
        page = arguments["page"]
        seen.append(page)
        size = 2 if page < 2 else 1
        return _ok({"total": 2, "items": [{"id": page * 10 + n} for n in range(size)]})

    result = _run([_hinted_fetch(2, start=0)], upstream).fetches["issues"]
    assert result.ok and result.complete and result.row_count == 5
    assert seen == [0, 1, 2]


@pytest.mark.parametrize("total", ["7", True, -1, None, 2.5])
def test_a_total_that_is_not_a_non_negative_whole_number_fails_the_fetch(total):
    upstream = Upstream(_ok({"total": total, "items": [{"id": 1}, {"id": 2}]}))
    result = _run([_hinted_fetch(2)], upstream).fetches["issues"]
    assert (result.kind, result.reason) == ("invalid", "fetch_shape_changed")
    assert len(upstream.calls) == 1


def test_parallel_pages_cannot_together_pass_the_fetch_byte_cap():
    caps = []
    both_in_flight = asyncio.Event()

    async def upstream(tool_id, arguments, ctx, before_dispatch=None):
        if arguments["page"] == 1:
            return _ok({"total": 3, "items": [{"id": 1}]}, "x" * 300)
        caps.append(ctx.max_response_bytes)
        if len(caps) == 2:
            both_in_flight.set()
        await asyncio.wait_for(both_in_flight.wait(), timeout=10)
        return _ok({"total": 3, "items": [{"id": arguments["page"]}]}, "x" * 400)

    limits = FetchLimits(max_fetch_bytes=1000, max_run_bytes=10_000, page_concurrency=4)
    result = _run([_hinted_fetch(1)], upstream, limits=limits).fetches["issues"]
    assert caps == [700, 700]
    assert (result.kind, result.reason) == ("too_large", "response_too_large")
    assert result.rows == ()


def test_the_page_concurrency_limit_spans_every_fetch_of_the_run():
    active = {"now": 0, "peak": 0}
    pair = asyncio.Event()

    async def upstream(tool_id, arguments, ctx, before_dispatch=None):
        active["now"] += 1
        active["peak"] = max(active["peak"], active["now"])
        if active["now"] == 2:
            pair.set()
        await asyncio.wait_for(pair.wait(), timeout=10)
        for _ in range(5):
            await asyncio.sleep(0)
        active["now"] -= 1
        page = arguments["page"]
        return _ok({"total": 6, "items": [{"id": page}] if page <= 6 else []})

    fetches = [{**_hinted_fetch(1), "name": name} for name in ("a", "b")]
    run = _run(fetches, upstream, limits=FetchLimits(concurrency=4, page_concurrency=2))
    assert run.ok and all(result.row_count == 6 for result in run.fetches.values())
    assert active["peak"] == 2


def test_the_deadline_cancels_parallel_pages_before_the_run_closes_its_sessions():
    events = []

    class Sessions:
        async def aclose(self):
            events.append("closed")

    sessions = Sessions()

    async def upstream(tool_id, arguments, ctx, before_dispatch=None):
        assert ctx.sessions is sessions
        page = arguments["page"]
        if page == 1:
            return _ok({"total": 3, "items": [{"id": 1}]})
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            events.append(f"cancelled {page}")
            raise

    run = _run([_hinted_fetch(1)], upstream, deadline_s=0.5, sessions=sessions)
    assert run.fetches["issues"].kind == "deadline" and run.deadline_hit
    assert sorted(events[:-1]) == ["cancelled 2", "cancelled 3"] and events[-1] == "closed"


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


@pytest.mark.parametrize(
    ("answer", "missing_rows_are_empty", "outcome"),
    [
        ({"total_count": 0, "incomplete_results": False}, True, "ok"),
        ({"total_count": 0, "items": None}, True, "ok"),
        ({"total_count": 0, "incomplete_results": False}, False, "fetch_not_tabular"),
        ({"total_count": 0, "items": None}, False, "fetch_not_tabular"),
        ({"items": {"id": 1}}, True, "fetch_not_tabular"),
        ({"items": "none"}, True, "fetch_not_tabular"),
        ({"items": {"id": 1}}, False, "fetch_not_tabular"),
    ],
)
def test_missing_rows_are_zero_rows_only_when_the_fetch_says_so(answer, missing_rows_are_empty, outcome):
    fetch = _fetch(missing_rows_are_empty=missing_rows_are_empty)
    result = _run([fetch], Upstream(_ok(answer))).fetches["issues"]
    if outcome == "ok":
        assert (result.kind, result.rows, result.complete) == ("ok", (), True)
        assert result.columns == (("id", "BIGINT"), ("login", "VARCHAR"))
    else:
        assert (result.kind, result.reason) == ("invalid", outcome)


def test_missing_rows_under_a_missing_parent_still_fail_when_the_fetch_allows_empty():
    fetch = _fetch(rows_path="data.items", missing_rows_are_empty=True)
    result = _run([fetch], Upstream(_ok({"result": {"items": []}}))).fetches["issues"]
    assert (result.kind, result.reason) == ("invalid", "fetch_not_tabular")
    nested = _run([fetch], Upstream(_ok({"data": {"total": 0}}))).fetches["issues"]
    assert (nested.kind, nested.rows) == ("ok", ())


def test_an_empty_search_page_ends_page_paging_and_keeps_the_upstream_incomplete_flag():
    fetch = _fetch(
        arguments={"q": "repo:x", "perPage": 2},
        paging={"page_arg": "page", "per_page_arg": "perPage", "start": 1},
        max_pages=5,
        incomplete_path="incomplete_results",
        missing_rows_are_empty=True,
    )
    upstream = Upstream(_ok({"total_count": 0, "incomplete_results": True}))
    result = _run([fetch], upstream).fetches["issues"]
    assert (result.kind, result.rows, result.complete, result.reason) == ("ok", (), False, "upstream_incomplete")
    assert len(upstream.calls) == 1


@pytest.mark.parametrize(
    ("flag", "outcome"),
    [
        (None, ("ok", True, None)),
        (False, ("ok", True, None)),
        (True, ("ok", False, "upstream_incomplete")),
        ("yes", ("invalid", None, "fetch_shape_changed")),
    ],
)
def test_an_empty_answer_reads_its_incomplete_flag_only_when_present(flag, outcome):
    fetch = _fetch(incomplete_path="incomplete_results", missing_rows_are_empty=True)
    answer = {"total_count": 0} if flag is None else {"total_count": 0, "incomplete_results": flag}
    result = _run([fetch], Upstream(_ok(answer))).fetches["issues"]
    kind, complete, reason = outcome
    assert (result.kind, result.reason) == (kind, reason)
    if kind == "ok":
        assert (result.rows, result.complete) == ((), complete)


def test_an_empty_answer_without_has_more_ends_cursor_paging_and_keeps_earlier_pages():
    upstream = Upstream(_ok({"items": [{"id": 1}], "more": True, "next": "c1"}), _ok({}))
    result = _run([_cursor_fetch(missing_rows_are_empty=True)], upstream).fetches["issues"]
    assert (result.kind, result.complete, result.pages) == ("ok", True, 2)
    assert [row[0] for row in result.rows] == [1]
    assert len(upstream.calls) == 2


@pytest.mark.parametrize(
    ("second", "kind", "reason"),
    [
        ({"more": False}, "ok", None),
        ({"more": True}, "invalid", "fetch_paging_loop"),
        ({"more": "no"}, "invalid", "fetch_shape_changed"),
    ],
)
def test_a_present_has_more_on_an_empty_answer_still_applies(second, kind, reason):
    upstream = Upstream(_ok({"items": [{"id": 1}], "more": True, "next": "c1"}), _ok(second))
    result = _run([_cursor_fetch(missing_rows_are_empty=True)], upstream).fetches["issues"]
    assert (result.kind, result.reason) == (kind, reason)


@pytest.mark.parametrize(
    ("missing_rows_are_empty", "second"),
    [(True, {"items": []}), (False, {"items": []}), (False, {})],
)
def test_a_missing_has_more_still_fails_unless_the_rows_list_was_absent_and_allowed(missing_rows_are_empty, second):
    upstream = Upstream(_ok({"items": [{"id": 1}], "more": True, "next": "c1"}), _ok(second))
    result = _run([_cursor_fetch(missing_rows_are_empty=missing_rows_are_empty)], upstream).fetches["issues"]
    assert result.kind == "invalid"
    assert result.reason == ("fetch_shape_changed" if second else "fetch_not_tabular")


def test_a_non_list_at_rows_path_is_not_tabular():
    result = _run([_fetch()], Upstream(_ok({"items": {"id": 1}}))).fetches["issues"]
    assert (result.kind, result.reason) == ("invalid", "fetch_not_tabular")


def test_a_missing_required_column_is_a_shape_change():
    result = _run([_fetch()], Upstream(_ok({"items": [{"user": {"login": "a"}}]}))).fetches["issues"]
    assert (result.kind, result.reason) == ("invalid", "fetch_shape_changed")
    assert "id" in result.message


REGIONS_COLUMNS = (("region", "VARCHAR"), ("orders", "BIGINT"), ("is_open", "BOOLEAN"))


def _keyed(**overrides) -> dict:
    fetch = {
        "name": "regions",
        "source": "crm",
        "tool": "breakdown",
        "arguments": {},
        "rows_path": "data.by_region",
        "key_column": "region",
        "columns": [
            {"name": "orders", "path": "orders", "type": "BIGINT", "required": True},
            {"name": "is_open", "path": "status.open", "type": "BOOLEAN"},
        ],
    }
    fetch.update(overrides)
    return fetch


def _regions(entries) -> PassthroughOutcome:
    return _ok({"data": {"by_region": entries}})


def test_a_keyed_object_is_one_row_per_entry_with_the_key_column_first():
    upstream = Upstream(_regions({"emea": {"orders": 12, "status": {"open": True}}, "amer": {"orders": 7}}))
    result = _run([_keyed()], upstream).fetches["regions"]
    assert (result.kind, result.complete) == ("ok", True)
    assert result.columns == REGIONS_COLUMNS
    assert result.rows == (("emea", 12, True), ("amer", 7, None))


def test_a_keyed_column_path_reads_through_a_key_with_an_inner_space():
    fetch = _keyed(
        rows_path="series.total",
        key_column="month",
        columns=[{"name": "new_accounts", "path": "movements.Net New.accounts", "type": "BIGINT"}],
    )
    answer = {
        "series": {
            "total": {
                "2026-09": {"movements": {"Net New": {"accounts": 0}}},
                "2026-10": {"movements": {"Net New": {"accounts": 3}}},
            }
        }
    }
    result = _run([fetch], Upstream(_ok(answer))).fetches["regions"]
    assert result.columns == (("month", "VARCHAR"), ("new_accounts", "BIGINT"))
    assert result.rows == (("2026-09", 0), ("2026-10", 3))


@pytest.mark.parametrize(
    "answer",
    [{"data": {"by_region": [{"orders": 1}]}}, {"data": {"by_region": 3}}, {"data": {}}, {"data": {"by_region": None}}],
)
def test_a_keyed_fetch_without_an_object_at_rows_path_is_not_tabular(answer):
    result = _run([_keyed()], Upstream(_ok(answer))).fetches["regions"]
    assert (result.kind, result.reason) == ("invalid", "fetch_not_tabular")
    assert result.columns == REGIONS_COLUMNS


def test_a_keyed_entry_that_is_not_an_object_is_a_shape_change_naming_its_row():
    result = _run([_keyed()], Upstream(_regions({"emea": {"orders": 1}, "amer": 7}))).fetches["regions"]
    assert (result.kind, result.reason) == ("invalid", "fetch_shape_changed")
    assert "row 1" in result.message


@pytest.mark.parametrize(
    "overrides",
    [
        {"key_column": "Region"},
        {"key_column": ""},
        {"key_column": 7},
        {"key_column": "orders"},
        {"columns": [{"name": f"c{n}", "path": f"c{n}", "type": "BIGINT"} for n in range(64)]},
    ],
)
def test_a_bad_key_column_refuses_the_spec_before_any_call(overrides):
    upstream = Upstream()
    result = _run([_keyed(**overrides)], upstream).fetches["regions"]
    assert (result.kind, result.reason) == ("invalid", "fetch_spec_invalid")
    assert upstream.calls == []


def test_a_keyed_fetch_refused_before_running_still_lists_the_key_column():
    result = _run([_keyed(max_pages=0)], Upstream()).fetches["regions"]
    assert result.kind == "invalid" and result.columns == REGIONS_COLUMNS


def test_keyed_pages_append_in_order_dedupe_on_the_key_and_end_on_a_short_page():
    fetch = _keyed(
        arguments={"size": 2}, paging={"page_arg": "page", "per_page_arg": "size"}, max_pages=5, dedupe_on="region"
    )
    upstream = Upstream(
        _regions({"emea": {"orders": 1}, "amer": {"orders": 2}}),
        _regions({"amer": {"orders": 9}, "apac": {"orders": 3}}),
        _regions({"latam": {"orders": 4}}),
    )
    result = _run([fetch], upstream).fetches["regions"]
    assert (result.kind, result.complete, result.pages) == ("ok", True, 3)
    assert result.rows == (("emea", 1, None), ("amer", 2, None), ("apac", 3, None), ("latam", 4, None))
    assert [call[1]["page"] for call in upstream.calls] == [1, 2, 3]


def test_keyed_entries_count_against_the_row_limit_and_row_indexes_span_pages():
    fetch = _keyed(arguments={"size": 2}, paging={"page_arg": "page", "per_page_arg": "size"}, max_pages=5)
    first = _regions({"emea": {"orders": 1}, "amer": {"orders": 2}})
    capped = _run([fetch], Upstream(first, _regions({"apac": {"orders": 3}})), limits=FetchLimits(max_rows=2)).fetches[
        "regions"
    ]
    assert (capped.kind, capped.reason) == ("too_large", "fetch_too_large")
    broken = _run([fetch], Upstream(first, _regions({"apac": {"orders": 3}, "latam": 4}))).fetches["regions"]
    assert broken.reason == "fetch_shape_changed" and "row 3" in broken.message


@pytest.mark.parametrize(
    ("answer", "outcome"),
    [
        ({"data": {}}, "ok"),
        ({"data": {"by_region": None}}, "ok"),
        ({"data": {"by_region": {}}}, "ok"),
        ({"other": {}}, "fetch_not_tabular"),
        ({"data": {"by_region": []}}, "fetch_not_tabular"),
    ],
)
def test_missing_keyed_rows_are_zero_rows_with_the_key_column_when_allowed(answer, outcome):
    result = _run([_keyed(missing_rows_are_empty=True)], Upstream(_ok(answer))).fetches["regions"]
    if outcome == "ok":
        assert (result.kind, result.rows, result.columns) == ("ok", (), REGIONS_COLUMNS)
    else:
        assert (result.kind, result.reason) == ("invalid", outcome)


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
    assert result.rows == ((42, 1.0, True, date(2026, 3, 1), datetime(2026, 3, 1, 10, 0), '{"a":[1]}', None),)  # noqa: DTZ001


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

    async def stuck(tool_id, arguments, ctx, before_dispatch=None):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(tool_id)
            raise

    run = _run([_fetch()], stuck, deadline_s=0.3)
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
    both_running = asyncio.Event()

    async def tracked(tool_id, arguments, ctx, before_dispatch=None):
        active["now"] += 1
        active["peak"] = max(active["peak"], active["now"])
        if active["now"] >= 2:
            both_running.set()
        await asyncio.wait_for(both_running.wait(), timeout=10)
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
    assert fetch_digest(base, RUN_DATE) == fetch_digest({**base, "missing_rows_are_empty": False}, RUN_DATE)
    assert fetch_digest(base, RUN_DATE) != fetch_digest({**base, "missing_rows_are_empty": True}, RUN_DATE)


def test_key_column_changes_the_digest_and_leaves_every_digest_without_it_as_before():
    paged = _fetch(
        arguments={"q": "repo:x", "perPage": 2},
        paging={"page_arg": "page", "per_page_arg": "perPage", "start": 1, "total_path": "total_count"},
        max_pages=5,
        dedupe_on="id",
        incomplete_path="incomplete_results",
    )
    assert fetch_digest(_fetch(), RUN_DATE) == "81ea572765960a714cbbe8ab83bc3c4e940452b12ecc40e30c640083e17c01c0"
    assert (
        fetch_digest(_cursor_fetch(missing_rows_are_empty=True), RUN_DATE)
        == "ae19270d90b66f3c960593332857a9094188bc998af54195153d6f325e6cd41e"
    )
    assert fetch_digest(paged, RUN_DATE) == "cbc318af0fd8735b743dc4e7e013f22b70c3b425458dd5af636a58b5184a634b"
    keyed = fetch_digest(_fetch(key_column="month"), RUN_DATE)
    assert keyed != fetch_digest(_fetch(), RUN_DATE)
    assert keyed != fetch_digest(_fetch(key_column="region"), RUN_DATE)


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
    assert reserve_fetch_call("art-budget-timeout", 2, repo=repo, timeout_ms=5000) is True


def test_admission_is_checked_before_every_page():
    from src.artifacts.mcp_fetch import AdmissionRefused

    checks = []

    def admit(fetch):
        checks.append(fetch["name"])
        if len(checks) == 2:
            raise AdmissionRefused("forbidden", "tool_not_allowlisted", "removed from the allowlist")

    upstream = Upstream(_ok({"items": [{"id": 1}], "next": "c2", "more": True}), _ok({"items": [], "more": False}))
    result = _run([_cursor_fetch()], upstream, admit=admit).fetches["issues"]
    assert (result.kind, result.reason) == ("forbidden", "tool_not_allowlisted")
    assert result.rows == ()
    assert len(upstream.calls) == 1


def test_a_refresh_that_stops_while_a_page_waits_for_its_slot_makes_no_further_call():
    from src.artifacts.mcp_fetch import while_proceeding

    going = {"on": True}
    queued = threading.Event()
    admitted: list[str] = []

    def admit(fetch):
        admitted.append(fetch["name"])
        if len(admitted) == 2:
            queued.set()

    async def upstream(tool_id, arguments, ctx, before_dispatch=None):
        await asyncio.to_thread(queued.wait, 5)
        going["on"] = False
        return _ok({"items": [{"id": 1}]})

    calls: list[str] = []

    async def counted(tool_id, arguments, ctx, before_dispatch=None):
        calls.append(tool_id)
        return await upstream(tool_id, arguments, ctx, before_dispatch)

    fetches = [_fetch(name="a"), _fetch(name="b", arguments={"q": "repo:y"})]
    run = _run(
        fetches,
        counted,
        admit=while_proceeding(admit, lambda: going["on"]),
        limits=FetchLimits(concurrency=4, page_concurrency=1),
    )
    assert len(calls) == 1 and sorted(admitted) == ["a", "b"]
    kinds = sorted((result.kind, result.reason if result.kind != "ok" else "") for result in run.fetches.values())
    assert kinds == [("ok", ""), ("unavailable", "refresh_stopped")]


def test_an_admission_error_with_an_unavailable_code_is_unavailable():
    class Refusal(Exception):
        code = "tool_disabled"

    def admit(fetch):
        raise Refusal("the tool was disabled")

    upstream = Upstream()
    result = _run([_fetch()], upstream, admit=admit).fetches["issues"]
    assert (result.kind, result.reason) == ("unavailable", "tool_disabled")
    assert upstream.calls == []


def test_a_run_without_an_admission_check_is_refused():
    from src.artifacts.mcp_fetch import AdmissionRequired

    upstream = Upstream(_ok({"items": []}))
    with pytest.raises(AdmissionRequired):
        _run([_fetch()], upstream, admit=None)
    assert upstream.calls == []


def test_cancelling_the_run_cancels_and_drains_every_fetch():
    events = []

    async def stuck(tool_id, arguments, ctx, before_dispatch=None):
        events.append("started")
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            events.append("cancelled")
            raise
        events.append("finished")

    async def scenario():
        both_started = asyncio.Event()

        async def call(tool_id, arguments, ctx, before_dispatch=None):
            if events.count("started") == 1:
                both_started.set()
            return await stuck(tool_id, arguments, ctx)

        run = asyncio.create_task(
            _runner([_fetch(name="a"), _fetch(name="b")], call, None, None, 30, RUN_DATE, _admit_all, None)
        )
        await asyncio.wait_for(both_started.wait(), 10)
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
        return [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]

    leftover = asyncio.run(scenario())
    assert events.count("cancelled") == 2
    assert "finished" not in events
    assert leftover == []


def test_an_answer_that_arrives_after_the_deadline_is_not_accepted():
    clock = FakeClock()

    async def late(tool_id, arguments, ctx, before_dispatch=None):
        clock.advance(60)
        return _ok({"items": [{"id": 1}]})

    run = _run([_fetch()], late, deadline_s=5, clock=clock)
    assert run.fetches["issues"].kind == "deadline"
    assert run.fetches["issues"].rows == ()
    assert run.deadline_hit


def test_a_deadline_reached_during_admission_reserves_no_budget():
    clock = FakeClock()
    reserved = []

    def admit(fetch):
        clock.advance(60)

    run = _run(
        [_fetch()],
        Upstream(_ok({"items": []})),
        admit=admit,
        budget=lambda artifact_id, cap: reserved.append(artifact_id) or True,
        deadline_s=5,
        clock=clock,
    )
    assert run.fetches["issues"].kind == "deadline"
    assert reserved == []


def test_a_refused_call_reserves_no_budget():
    reserved = []

    async def refusing(tool_id, arguments, ctx, before_dispatch=None):
        return PassthroughOutcome("needs_connection", "credential_missing", "connect first")

    result = _run([_fetch()], refusing, budget=lambda a, c: reserved.append(a) or True).fetches["issues"]
    assert result.kind == "needs_connection"
    assert reserved == []


@pytest.mark.parametrize("flag", ["yes", 1, None])
def test_a_has_more_flag_that_is_not_a_boolean_is_a_shape_change(flag):
    page = {"items": [{"id": 1}], "next": "c2"}
    if flag is not None:
        page["more"] = flag
    result = _run([_cursor_fetch()], Upstream(_ok(page))).fetches["issues"]
    assert (result.kind, result.reason) == ("invalid", "fetch_shape_changed")


@pytest.mark.parametrize("flag", ["true", None])
def test_an_incomplete_flag_that_is_not_a_boolean_is_a_shape_change(flag):
    page = {"items": [{"id": 1}]}
    if flag is not None:
        page["incomplete_results"] = flag
    result = _run([_fetch(incomplete_path="incomplete_results")], Upstream(_ok(page))).fetches["issues"]
    assert (result.kind, result.reason) == ("invalid", "fetch_shape_changed")


def test_page_and_page_size_must_be_different_arguments():
    fetch = _fetch(
        arguments={"perPage": 2}, paging={"page_arg": "perPage", "start": 1, "per_page_arg": "perPage"}, max_pages=3
    )
    upstream = Upstream()
    result = _run([fetch], upstream).fetches["issues"]
    assert (result.kind, result.reason) == ("invalid", "fetch_spec_invalid")
    assert upstream.calls == []


def test_an_internal_error_in_one_fetch_is_typed_and_spares_the_others():
    def resolve(source, tool):
        if tool == "broken":
            raise RuntimeError("database went away")
        return f"{source}.{tool}"

    run = _run(
        [_fetch(name="good"), _fetch(name="bad", tool="broken")],
        Upstream(_ok({"items": [{"id": 1}]})),
        resolve_tool=resolve,
    )
    assert run.fetches["good"].ok
    assert (run.fetches["bad"].kind, run.fetches["bad"].reason) == ("upstream_error", "internal_error")
    assert "database" not in run.fetches["bad"].message


def test_dedupe_compares_json_canonically_and_keeps_null_keys():
    columns = [{"name": "key", "path": "key", "type": "JSON"}, {"name": "n", "path": "n", "type": "BIGINT"}]
    items = [
        {"key": {"a": 1, "b": 2}, "n": 1},
        {"key": {"b": 2, "a": 1}, "n": 2},
        {"n": 3},
        {"key": None, "n": 4},
    ]
    result = _run([_fetch(columns=columns, dedupe_on="key")], Upstream(_ok({"items": items}))).fetches["issues"]
    assert result.rows == (('{"a":1,"b":2}', 1), (None, 3), (None, 4))


def test_the_digest_follows_the_effective_page_cap():
    fetch = _cursor_fetch(max_pages=8)
    assert resolved_args_digest([fetch], RUN_DATE, FetchLimits(max_pages=10)) != resolved_args_digest(
        [fetch], RUN_DATE, FetchLimits(max_pages=5)
    )
    assert resolved_args_digest([fetch], RUN_DATE, FetchLimits(max_pages=10)) == resolved_args_digest(
        [fetch], RUN_DATE, FetchLimits(max_pages=20)
    )


def test_outcome_kinds_have_one_definition():
    import app.services.passthrough_call as service
    import src.artifacts.mcp_fetch as executor

    for kind in ("OK", "FORBIDDEN", "UNAVAILABLE", "UPSTREAM_ERROR", "TOO_LARGE"):
        assert getattr(executor, kind) is getattr(service, kind)
    assert {executor.BUDGET_EXHAUSTED, executor.DEADLINE, executor.INVALID}.isdisjoint(service.OUTCOME_KINDS)


def test_a_reservation_that_finishes_after_the_deadline_stays_counted_and_is_never_dispatched():
    clock = FakeClock()
    reserved = []

    def slow_budget(artifact_id, cap):
        clock.advance(60)
        reserved.append(artifact_id)
        return True

    upstream = Upstream(_ok({"items": []}))
    run = _run([_fetch()], upstream, budget=slow_budget, deadline_s=5, clock=clock)
    assert run.fetches["issues"].kind == "deadline"
    assert upstream.calls == []
    assert reserved == ["art1"]


def test_a_reader_with_blocked_workers_does_not_starve_another_reader():
    slots = threading.BoundedSemaphore(2)
    blocked = threading.Event()
    entered = threading.Event()

    def stuck_admit(fetch):
        entered.set()
        blocked.wait(10)

    async def scenario():
        first = asyncio.create_task(
            _runner(
                [_fetch()],
                Upstream(_ok({"items": []})),
                FetchLimits(concurrency=1),
                None,
                30,
                RUN_DATE,
                stuck_admit,
                None,
                worker_slots=slots,
            )
        )
        assert await asyncio.to_thread(entered.wait, 10)
        second = await _runner(
            [_fetch()],
            Upstream(_ok({"items": [{"id": 1}]})),
            FetchLimits(concurrency=1),
            None,
            30,
            RUN_DATE,
            _admit_all,
            None,
            worker_slots=slots,
        )
        blocked.set()
        return second, await first

    second, first = asyncio.run(scenario())
    assert second.fetches["issues"].ok
    assert first.fetches["issues"].ok


def test_a_run_with_no_free_worker_slot_is_throttled_promptly():
    exhausted = threading.BoundedSemaphore(1)
    exhausted.acquire()
    upstream = Upstream(_ok({"items": []}))
    run = _run([_fetch()], upstream, worker_slots=exhausted, slot_wait_s=0.05)
    assert (run.fetches["issues"].kind, run.fetches["issues"].reason) == ("throttled", "workers_busy")
    assert upstream.calls == []
    exhausted.release()


def test_a_blocked_worker_keeps_its_global_slot_until_it_returns():
    slots = threading.BoundedSemaphore(1)
    blocked = threading.Event()
    entered = threading.Event()

    def stuck_admit(fetch):
        entered.set()
        blocked.wait(10)

    async def scenario():
        first = await _runner(
            [_fetch()], Upstream(), None, None, 0.5, RUN_DATE, stuck_admit, None, worker_slots=slots, slot_wait_s=0.05
        )
        assert entered.is_set()
        second = await _runner(
            [_fetch()], Upstream(), None, None, 30, RUN_DATE, _admit_all, None, worker_slots=slots, slot_wait_s=0.05
        )
        blocked.set()
        return first, second

    first, second = asyncio.run(scenario())
    assert first.fetches["issues"].kind == "deadline"
    assert (second.fetches["issues"].kind, second.fetches["issues"].reason) == ("throttled", "workers_busy")


def test_response_sizing_stops_once_the_cap_is_passed():
    from connectors.mcp.client import response_size

    rendered = []

    class Cell:
        def __str__(self):
            rendered.append(1)
            return "x" * 50

    size = response_size("", [Cell() for _ in range(10000)], limit=200)
    assert size > 200
    assert len(rendered) < 20
    assert response_size("ok", {"a": "xxxxxx"}, limit=None) == 15


@pytest.mark.parametrize(
    "fetches",
    [
        [_fetch(name="issues"), _fetch(name="issues")],
        [_fetch(name="issues"), {k: v for k, v in _fetch().items() if k != "name"}],
        [_fetch(name="")],
    ],
)
def test_fetches_without_their_own_name_refuse_the_whole_run(fetches):
    from src.artifacts.mcp_fetch import FetchSpecError

    upstream = Upstream(_ok({"items": []}), _ok({"items": []}))
    reserved = []
    with pytest.raises(FetchSpecError) as refused:
        _run(fetches, upstream, budget=lambda artifact_id, cap: reserved.append(artifact_id) or True)
    assert refused.value.code == "fetch_names_invalid"
    assert upstream.calls == [] and reserved == []


def test_progress_reports_pages_and_the_total_implied_count_without_breaking_the_run():
    seen = []

    def progress(name, pages, expected, state):
        seen.append((name, pages, expected, state))
        raise RuntimeError("sink down")

    async def upstream(tool_id, arguments, ctx, before_dispatch=None):
        page = arguments["page"]
        size = 2 if page < 3 else 1
        return _ok({"total": 5, "items": [{"id": page * 10 + n} for n in range(size)]})

    result = _run([_hinted_fetch(2)], upstream, progress=progress).fetches["issues"]
    assert result.ok and result.row_count == 5
    assert seen == [
        ("issues", 1, None, "running"),
        ("issues", 1, 3, "running"),
        ("issues", 2, 3, "running"),
        ("issues", 3, 3, "running"),
        ("issues", 3, 3, "done"),
    ]


MONEY = [{"name": "amount", "path": "amount", "type": "DECIMAL(18,2)"}]


def test_a_decimal_column_keeps_amounts_exact_on_every_run():
    answer = {"items": [{"amount": "0.10"}] * 8 + [{"amount": 0.1}, {"amount": " 0.1000 "}]}
    first, second = (_run([_fetch(columns=MONEY)], Upstream(_ok(answer))).fetches["issues"] for _ in range(2))
    assert first.columns == (("amount", "DECIMAL(18,2)"),)
    assert [str(row[0]) for row in first.rows] == ["0.10"] * 10
    assert sum(row[0] for row in first.rows) == Decimal("1.00")
    assert first.rows == second.rows
    whole = _run([_fetch(columns=MONEY)], Upstream(_ok({"items": [{"amount": "1234.50"}, {"amount": 7}]})))
    assert whole.fetches["issues"].rows == ((Decimal("1234.50"),), (Decimal("7.00"),))


@pytest.mark.parametrize(
    "value",
    [
        "1.234",
        "12345678901234567.00",
        "1e3",
        "twelve",
        True,
        [1],
        math.inf,
        0.125,
        1234567890123456.78,
        12345678901234.56,
    ],
)
def test_a_value_that_is_not_an_exact_decimal_of_the_declared_shape_is_a_type_error(value):
    result = _run([_fetch(columns=MONEY)], Upstream(_ok({"items": [{"amount": value}]}))).fetches["issues"]
    assert (result.kind, result.reason) == ("invalid", "fetch_type_error")


@pytest.mark.parametrize(
    "column_type", ["DECIMAL(0,0)", "DECIMAL(39,2)", "DECIMAL(5,6)", "DECIMAL(18, 2)", "DECIMAL(18,02)", "DECIMAL"]
)
def test_a_malformed_decimal_type_is_refused_where_a_spec_is_saved_and_where_it_runs(column_type):
    from src.artifacts.queries import _column_error

    column = {"name": "amount", "path": "amount", "type": column_type}
    assert "DECIMAL(p,s)" in (_column_error(column) or "")
    result = _run([_fetch(columns=[column])], Upstream()).fetches["issues"]
    assert (result.kind, result.reason) == ("invalid", "fetch_spec_invalid")


def test_a_json_number_of_at_most_fifteen_significant_digits_is_kept_and_a_longer_amount_passes_as_text():
    values = [9999999999999.99, 990691.91, 1e15, "1234567890123456.78"]
    result = _run([_fetch(columns=MONEY)], Upstream(_ok({"items": [{"amount": v} for v in values]}))).fetches["issues"]
    assert [str(row[0]) for row in result.rows] == [
        "9999999999999.99",
        "990691.91",
        "1000000000000000.00",
        "1234567890123456.78",
    ]


def _throttled(retry_after):
    return PassthroughOutcome("throttled", "upstream_rate_limited", "slow down", retry_after=retry_after)


def test_a_throttled_page_is_called_again_after_its_wait_only_when_the_run_honours_it(monkeypatch):
    import src.artifacts.mcp_fetch as mcp_fetch

    answer = _ok({"items": [{"id": 1}]})
    spent: list[str] = []
    waits: list[float] = []
    sleep = asyncio.sleep

    async def record(delay, *args, **kwargs):
        waits.append(delay)
        await sleep(0)

    monkeypatch.setattr(mcp_fetch.asyncio, "sleep", record)

    def budget(key, cap):
        spent.append(key)
        return True

    upstream = Upstream(_throttled(2.5), _throttled(0), answer)
    result = _run([_fetch()], upstream, budget=budget, honour_retry_after=True).fetches["issues"]
    assert (result.kind, result.rows, len(upstream.calls), len(spent)) == ("ok", ((1, None),), 3, 3)
    assert [wait for wait in waits if wait] == [2.5, mcp_fetch.MIN_RETRY_WAIT_S]

    upstream = Upstream(_throttled(0.01), answer)
    result = _run([_fetch()], upstream).fetches["issues"]
    assert (result.kind, result.reason, result.retry_after, len(upstream.calls)) == (
        "throttled",
        "upstream_rate_limited",
        0.01,
        1,
    )


@pytest.mark.parametrize("retry_after", [None, 5.0, 60.0])
def test_a_throttled_page_fails_at_once_when_no_wait_fits_before_the_deadline(retry_after, monkeypatch):
    import src.artifacts.mcp_fetch as mcp_fetch

    waits: list[float] = []
    sleep = asyncio.sleep

    async def record(delay, *args, **kwargs):
        waits.append(delay)
        await sleep(0)

    monkeypatch.setattr(mcp_fetch.asyncio, "sleep", record)
    upstream = Upstream(_throttled(retry_after), _ok({"items": [{"id": 1}]}))
    result = _run([_fetch()], upstream, deadline_s=5.0, honour_retry_after=True).fetches["issues"]
    assert (result.kind, result.reason, len(upstream.calls)) == ("throttled", "upstream_rate_limited", 1)
    assert not [wait for wait in waits if wait]


def test_a_throttled_page_is_admitted_again_before_it_is_repeated(monkeypatch):
    import src.artifacts.mcp_fetch as mcp_fetch

    monkeypatch.setattr(mcp_fetch, "MIN_RETRY_WAIT_S", 0.01)
    upstream = Upstream(_throttled(0.01), _ok({"items": [{"id": 1}]}))

    def admit(fetch):
        if upstream.calls:
            raise mcp_fetch.AdmissionRefused("forbidden", "tool_not_read_only", "no longer read only")

    result = _run([_fetch()], upstream, deadline_s=5.0, honour_retry_after=True, admit=admit).fetches["issues"]
    assert (result.kind, result.reason, len(upstream.calls)) == ("forbidden", "tool_not_read_only", 1)


def test_a_result_names_the_declared_columns_whose_path_was_in_any_row():
    rows = [{"id": 1, "user": None}, {"id": 2}]
    result = _run([_fetch()], Upstream(_ok({"items": rows}))).fetches["issues"]
    assert (result.rows, result.present_columns) == (((1, None), (2, None)), {"id"})
    rows.append({"id": 3, "user": {"login": None}})
    result = _run([_fetch()], Upstream(_ok({"items": rows}))).fetches["issues"]
    assert (result.rows[2], result.present_columns) == ((3, None), {"id", "login"})


CRM = {"id": "src-crm"}


def _signed_in(source, user_id):
    return f"cred-{source['id']}-{user_id}"


def _client(
    release: threading.Event | None = None, fail_first: bool = False, first_answer: ToolCallResult | None = None
):
    calls: list[tuple] = []
    lock = threading.Lock()

    async def forward(source, tool_name, arguments=None, **kwargs):
        with lock:
            calls.append((tool_name, arguments, kwargs.get("caller_user_id")))
            first = len(calls) == 1
        if release is not None and (first or not fail_first):
            await asyncio.to_thread(release.wait, 5)
        if fail_first and first:
            raise ConnectionError("upstream reset")
        if first_answer is not None and first:
            return first_answer
        return ToolCallResult(text="{}", data={"items": [{"id": 1}], "args": arguments}, is_error=False)

    return forward, calls


def _send(dispatch, forward, arguments, user="u1"):
    return dispatch.forwarding(forward)(
        CRM, "crm_query", arguments=arguments, caller_user_id=user, reader_credential_only=True, max_text_bytes=100
    )


def test_an_identical_call_of_one_run_reaches_the_upstream_once():
    forward, calls = _client()
    dispatch = SharedDispatch(_signed_in)

    async def scenario():
        return [await _send(dispatch, forward, args) for args in ({"page": 1}, {"page": 1}, {"page": 2})]

    with run_dispatch.reused() as reused:
        first, again, other = asyncio.run(scenario())
    assert [call[1] for call in calls] == [{"page": 1}, {"page": 2}]
    assert again.data == first.data and again.data is not first.data
    assert other.data["args"] == {"page": 2}
    assert len(reused) == 1 and reused[0] <= datetime.now(UTC)


def test_another_reader_or_another_run_never_shares_a_call():
    forward, calls = _client()
    dispatch = SharedDispatch(_signed_in)

    async def scenario():
        await _send(dispatch, forward, {"page": 1}, user="u1")
        await _send(dispatch, forward, {"page": 1}, user="u2")
        await _send(SharedDispatch(_signed_in), forward, {"page": 1}, user="u1")

    asyncio.run(scenario())
    assert [call[2] for call in calls] == ["u1", "u2", "u1"]


def test_the_same_call_under_another_credential_is_sent_again():
    forward, calls = _client()
    credential = {"u1": "oauth-token-1"}
    dispatch = SharedDispatch(lambda _source, user_id: credential.get(user_id))

    async def scenario():
        await _send(dispatch, forward, {"page": 1})
        credential["u1"] = "oauth-token-2"
        await _send(dispatch, forward, {"page": 1})
        credential.pop("u1")
        await _send(dispatch, forward, {"page": 1})
        await _send(dispatch, forward, {"page": 1})

    asyncio.run(scenario())
    assert len(calls) == 4


def test_a_concurrent_identical_call_joins_the_one_in_flight():
    release = threading.Event()
    forward, calls = _client(release)
    dispatch = SharedDispatch(_signed_in)

    async def scenario():
        leader = asyncio.create_task(_send(dispatch, forward, {"page": 1}))
        joiner = asyncio.create_task(_send(dispatch, forward, {"page": 1}))
        while not calls:
            await asyncio.sleep(0)
        for _ in range(3):
            await asyncio.sleep(0)
        pending = (leader.done(), joiner.done(), len(calls))
        release.set()
        return pending, await asyncio.gather(leader, joiner)

    pending, (first, second) = asyncio.run(scenario())
    assert pending == (False, False, 1)
    assert len(calls) == 1 and first.data == second.data


def test_workers_that_start_the_same_call_together_invoke_the_tool_once():
    release = threading.Event()
    together = threading.Barrier(4, action=release.set)
    forward, calls = _client(release)

    def identity(source, user_id):
        together.wait(5)
        return _signed_in(source, user_id)

    dispatch = SharedDispatch(identity)
    outcomes: list = []

    def worker():
        outcomes.append(asyncio.run(_send(dispatch, forward, {"page": 1})).data)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert len(calls) == 1
    assert outcomes == [{"items": [{"id": 1}], "args": {"page": 1}}] * 4


def test_a_failed_call_is_not_shared_and_the_waiting_workers_send_it_themselves(monkeypatch):
    release = threading.Event()
    joined = threading.Event()
    followers: list = []
    wrap = asyncio.wrap_future

    def attach(future):
        followers.append(future)
        if len(followers) == 3:
            joined.set()
        return wrap(future)

    monkeypatch.setattr(asyncio, "wrap_future", attach)
    forward, calls = _client(release, fail_first=True)
    dispatch = SharedDispatch(_signed_in)
    outcomes: list = []

    def worker():
        try:
            outcomes.append(asyncio.run(_send(dispatch, forward, {"page": 1})).data)
        except ConnectionError as exc:
            outcomes.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    assert joined.wait(5)
    release.set()
    for thread in threads:
        thread.join(10)
    assert len(calls) == 4
    assert sum(isinstance(outcome, ConnectionError) for outcome in outcomes) == 1
    assert [o for o in outcomes if isinstance(o, dict)] == [{"items": [{"id": 1}], "args": {"page": 1}}] * 3


def test_an_answer_too_big_to_keep_still_reaches_the_workers_waiting_for_it(monkeypatch):
    release = threading.Event()
    joined = threading.Event()
    followers: list = []
    wrap = asyncio.wrap_future

    def attach(future):
        followers.append(future)
        if len(followers) == 3:
            joined.set()
        return wrap(future)

    monkeypatch.setattr(asyncio, "wrap_future", attach)
    forward, calls = _client(release)
    dispatch = SharedDispatch(_signed_in, max_bytes=1)
    outcomes: list = []

    def worker():
        outcomes.append(asyncio.run(_send(dispatch, forward, {"page": 1})).data)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    assert joined.wait(5)
    release.set()
    for thread in threads:
        thread.join(10)
    assert len(calls) == 1 and outcomes == [{"items": [{"id": 1}], "args": {"page": 1}}] * 4
    asyncio.run(_send(dispatch, forward, {"page": 1}))
    assert len(calls) == 2


@pytest.mark.parametrize(
    "refused",
    [
        ToolCallResult(text="busy", data=None, is_error=True),
        ToolCallResult(text="", data=None, is_error=False, too_large=True),
    ],
    ids=["error", "too_large"],
)
def test_an_error_or_oversized_answer_is_not_shared(refused):
    forward, calls = _client(first_answer=refused)
    dispatch = SharedDispatch(_signed_in)

    async def scenario():
        return [await _send(dispatch, forward, {"page": 1}) for _ in range(3)]

    failed, retried, shared = asyncio.run(scenario())
    assert len(calls) == 2
    assert failed is refused and not retried.is_error and shared.data == retried.data


def test_cursor_pages_bypass_the_shared_dispatch_and_numbered_pages_do_not():
    paused: list[bool] = []

    def answer(more):
        def reply(_arguments):
            paused.append(run_dispatch._PAUSED.get())
            return _ok({"items": [{"id": len(paused)}], "next": f"c{len(paused)}" if more else None, "more": more})

        return reply

    _run([_cursor_fetch()], Upstream(answer(True), answer(False)))
    numbered = _fetch(
        arguments={"q": "x", "perPage": 5}, paging={"page_arg": "page", "start": 1, "per_page_arg": "perPage"}
    )
    _run([numbered], Upstream(answer(False)))
    assert paused == [True, True, False]


def test_answers_past_the_byte_budget_or_in_an_unshared_scope_are_not_shared():
    forward, calls = _client()
    dispatch = SharedDispatch(_signed_in, max_bytes=56)

    async def scenario():
        for args in ({"page": 1}, {"page": 1}, {"page": 2}, {"page": 2}):
            await _send(dispatch, forward, args)
        with run_dispatch.unshared():
            await _send(dispatch, forward, {"page": 1})

    asyncio.run(scenario())
    assert [call[1] for call in calls] == [{"page": 1}, {"page": 2}, {"page": 2}, {"page": 1}]
    assert len(dispatch._calls) == 1


def _cursor_transport(pages: int = 3, fail_on: int | None = None):
    sent: list[dict] = []

    async def transport(source, tool_name, arguments=None, **kwargs):
        sent.append(dict(arguments or {}))
        if len(sent) == fail_on:
            raise ConnectionError("upstream reset")
        page = int(str((arguments or {}).get("after") or "1@0").split("@")[0])
        more = page < pages
        data = {"items": [{"id": page}], "next": f"{page + 1}@{len(sent)}" if more else None, "more": more}
        return ToolCallResult(text="{}", data=data, is_error=False)

    return transport, sent


def _passthrough(transport, audit: list, gated: list):
    async def call(tool_id, arguments, ctx, before_dispatch=None):
        gated.append(dict(arguments))
        held = await before_dispatch() if before_dispatch is not None else None
        if held is not None:
            return held
        forward = run_dispatch.active().forwarding(transport)
        try:
            result = await forward(
                CRM,
                tool_id,
                arguments=dict(arguments),
                caller_user_id=ctx.authority.user_id,
                reader_credential_only=True,
                max_text_bytes=ctx.max_response_bytes,
            )
        except Exception as exc:
            return PassthroughOutcome(UPSTREAM_ERROR, "upstream_error", str(exc))
        audit.append(dict(arguments))
        return _ok(result.data)

    return call


def _entry(dispatch, fetches, transport, allowance: int | None = None):
    audit: list = []
    charged: list = []
    gated: list = []

    def budget(key, cap):
        if allowance is not None and len(charged) >= allowance:
            return False
        charged.append(key)
        return True

    token = run_dispatch._ACTIVE.set(dispatch)
    try:
        with run_dispatch.reused() as reused:
            run = _run(fetches, _passthrough(transport, audit, gated), budget=budget)
    finally:
        run_dispatch._ACTIVE.reset(token)
    return run, audit, charged, reused, gated


def _walking(identity=_signed_in):
    return SharedDispatch(identity, source=lambda _tool_id: CRM)


def test_two_entries_walking_the_same_cursor_fetch_read_the_upstream_once_and_each_audit_their_pages():
    transport, sent = _cursor_transport(3)
    dispatch = _walking()
    first, first_audit, first_charged, first_reused, _gated = _entry(dispatch, [_cursor_fetch()], transport)
    second, second_audit, second_charged, second_reused, _gated = _entry(
        dispatch, [_cursor_fetch(name="other")], transport
    )
    assert len(sent) == 3
    assert first.fetches["issues"].complete
    assert second.fetches["other"].rows == first.fetches["issues"].rows == ((1, None), (2, None), (3, None))
    assert second_audit == first_audit and len(first_audit) == 3
    assert len(first_charged) == len(second_charged) == 3
    assert (len(first_reused), len(second_reused)) == (0, 3)


def test_a_follower_of_a_failed_walk_walks_alone_from_page_one_with_its_own_cursors():
    transport, sent = _cursor_transport(3, fail_on=2)
    dispatch = _walking()
    run = _entry(dispatch, [_cursor_fetch(), _cursor_fetch(name="twin")], transport)[0]
    assert run.fetches["issues"].kind == UPSTREAM_ERROR
    assert run.fetches["twin"].rows == ((1, None), (2, None), (3, None))
    assert [call.get("after") for call in sent] == [None, "2@1", None, "2@3", "3@4"]


def test_a_cursor_walk_under_another_credential_is_walked_again():
    transport, sent = _cursor_transport(3)
    credential = {"u1": "oauth-token-1"}
    dispatch = _walking(lambda _source, user_id: credential.get(user_id))
    first = _entry(dispatch, [_cursor_fetch()], transport)[0]
    credential["u1"] = "oauth-token-2"
    second = _entry(dispatch, [_cursor_fetch()], transport)[0]
    assert len(sent) == 6
    assert [call.get("after") for call in sent[3:]] == [None, "2@4", "3@5"]
    assert second.fetches["issues"].rows == first.fetches["issues"].rows


def test_an_incomplete_cursor_walk_is_not_shared():
    transport, sent = _cursor_transport(3)
    dispatch = _walking()
    first = _entry(dispatch, [_cursor_fetch(max_pages=2)], transport)[0]
    _entry(dispatch, [_cursor_fetch(max_pages=2)], transport)
    assert (first.fetches["issues"].complete, first.fetches["issues"].reason) == (False, "page_cap")
    assert len(sent) == 4 and not dispatch._walks and dispatch._stored == 0


def test_a_rejected_replay_reaches_no_gate_charges_no_budget_and_writes_no_audit_row():
    transport, sent = _cursor_transport(3)
    credential = {"u1": "oauth-token-1"}
    dispatch = _walking(lambda _source, user_id: credential.get(user_id))
    _entry(dispatch, [_cursor_fetch()], transport)
    credential["u1"] = "oauth-token-2"
    run, audit, charged, _reused, gated = _entry(dispatch, [_cursor_fetch()], transport, allowance=3)
    assert run.fetches["issues"].kind == "ok" and run.fetches["issues"].complete
    assert len(sent) == 6 and len(charged) == 3 and len(audit) == 3 and len(gated) == 3


def test_walk_keys_tell_whether_every_input_is_a_cursor_walk():
    from src.artifacts.mcp_fetch import walk_keys

    run_date = date(2026, 11, 29)
    keys, only_walks = walk_keys([_cursor_fetch(), _cursor_fetch(name="other")], run_date)
    assert len(keys) == 1 and only_walks is True
    keys, only_walks = walk_keys([_cursor_fetch(), _fetch(name="single")], run_date)
    assert len(keys) == 1 and only_walks is False
    assert walk_keys([_fetch()], run_date) == (frozenset(), False)
