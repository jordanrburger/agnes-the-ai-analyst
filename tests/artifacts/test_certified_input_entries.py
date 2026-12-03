# ruff: noqa: F811
from __future__ import annotations

import copy
import json
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app.services.passthrough_call import (
    FORBIDDEN,
    NEEDS_CONNECTION,
    OK,
    UNAVAILABLE,
    UPSTREAM_ERROR,
    PassthroughOutcome,
)
from src.artifacts import certified_entries, certified_input_live
from src.artifacts.errors import ArtifactError
from src.artifacts.mcp_fetch import _default_call as real_default_call
from src.semantic import certified_query_inputs as query_inputs
from tests.artifacts.test_certified_entries import (  # noqa: F401
    ENTRY,
    VIEWER,
    _artifact,
    _open_directly,
    access,
    audience,
    catalog,
    certified,
    limits,
    live,
    repos,
    runner,
    store,
    svc,
    sync_states,
)
from tests.artifacts.test_fetch_live import BUNDLE, OTHER, _throttled_once, cache, registry, upstream  # noqa: F401
from tests.artifacts.test_compute import review  # noqa: F401
from tests.artifacts.test_filtered_runs import _reader_host_answer, direct_switch  # noqa: F401
from tests.artifacts.test_verified_numbers import _metric_governance_on  # noqa: F401

SQL = "SELECT s.amount, i.id FROM subs s JOIN issues i ON i.id > $n"
PLAIN_SQL = "SELECT SUM(amount) AS total FROM subs WHERE amount > $n"
BAD = PassthroughOutcome(UPSTREAM_ERROR, "upstream_failed", "down", source_id="src-gh")


def _input(tool: str = "search_issues", **extra) -> dict:
    return {
        **extra,
        "name": "issues",
        "source": "github",
        "tool": tool,
        "arguments": {},
        "rows_path": "items",
        "columns": [{"name": "id", "path": "id", "type": "BIGINT"}],
    }


@pytest.fixture
def switch(monkeypatch):
    state = {"on": True}
    monkeypatch.setattr(query_inputs, "enabled", lambda: state["on"])
    monkeypatch.setattr("app.auth.access.is_user_admin", lambda *_a, **_k: False)
    return state


@pytest.fixture
def joined(certified, registry, switch):
    certified["check"](certified["recertify"](SQL, inputs=[_input()]))
    return certified


@pytest.fixture
def pub(svc, repos, joined):
    return _artifact(svc, repos, mode="viewer", queries=[dict(ENTRY)])


def _refresh(live, pub, viewer=VIEWER) -> dict:
    return live.refresh_viewer(pub, viewer=viewer)["results"]["big"]


def _age(live, pub, cache, name: str) -> None:
    key = certified_input_live._key(pub, live.manifest(pub), VIEWER, name)
    entry = json.loads(cache.kv_get(key))
    entry["last_attempt_at"] = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    cache.kv_set(key, json.dumps(entry), ttl_s=3600)


def test_each_reader_gets_rows_fetched_with_their_own_sign_in(live, pub, upstream, runner, cache):
    before = datetime.now(UTC)
    assert _refresh(live, pub)["rows"] == [[1]]
    assert live.snapshot(pub, "big", viewer=OTHER) is None
    _refresh(live, pub, OTHER)
    assert [c["user"] for c in upstream.calls] == ["u2", "u1"]
    assert [c["user"]["id"] for c in runner.calls] == ["u2", "u1"]
    assert runner.calls[0]["inputs"]["issues"].rows == ((900001,), (900002,))

    snapshot = live.snapshot(pub, "big", viewer=VIEWER)
    verification = snapshot["verification"]
    assert snapshot["rows"] == [[1]] and snapshot["complete"] is True
    assert (verification["status"], verification["reason"]) == ("verified", None)
    assert datetime.fromisoformat(verification["data_as_of"]) < before
    assert snapshot["result_id"] is None
    assert not {"input_binding", "evidence"} & set(live.refresh_viewer(pub, viewer=VIEWER)["results"]["big"])
    assert len(upstream.calls) == 2


def test_a_reader_without_a_connection_sees_the_remedy_and_no_call_is_made(live, pub, upstream, access):
    _refresh(live, pub, OTHER)
    upstream.check = PassthroughOutcome(NEEDS_CONNECTION, "credential_missing", "connect", source_id="src-gh")
    assert _refresh(live, pub)["rows"] == []
    snapshot = live.snapshot(pub, "big", viewer=VIEWER)
    assert snapshot["rows"] == [] and snapshot["error_connection"] == "github"
    assert snapshot["refusal"]["kind"] == "needs_connection"
    assert snapshot["refusal"]["connect_url"].endswith("source=src-gh")
    shown = snapshot["verification"]
    assert (shown["status"], shown["reason"]) == ("unverified", "input_needs_connection")
    assert (shown["certified_query_title"], shown["check_health"]) == ("Big values", "healthy")
    access.denied.add(("u2", "subs_tbl"))
    assert live.snapshot(pub, "big", viewer=VIEWER)["verification"]["certified_query_title"] is None
    assert [c["user"] for c in upstream.calls] == ["u1"]


def test_an_entry_with_inputs_follows_the_newest_certification(live, pub, joined, upstream, runner):
    _refresh(live, pub)
    joined["change"](SQL + " AND s.amount > 0", inputs=[_input()])
    withheld = live.snapshot(pub, "big", viewer=VIEWER)
    assert (withheld["rows"], withheld["verification"]["reason"]) == ([], "definition_changed")
    assert _refresh(live, pub)["rows"] == [] and len(upstream.calls) == 1

    joined["certify"]()
    assert live.snapshot(pub, "big", viewer=VIEWER) is None
    assert _refresh(live, pub)["rows"] == [[1]]
    assert len(upstream.calls) == 2 and "s.amount > 0" in runner.calls[-1]["sql"]


def test_a_certification_during_the_run_stores_no_rows(live, pub, joined, upstream):
    upstream.on_call = lambda: joined["recertify"](SQL + " AND s.amount > 0", inputs=[_input()])
    result = _refresh(live, pub)
    assert result["rows"] == [] and result["reason"] == "certification_superseded"


@pytest.mark.parametrize("change", ["grant_revoked", "credential_replaced"])
def test_rows_are_dropped_when_access_changes_between_the_run_and_the_serve(live, pub, upstream, registry, change):
    _refresh(live, pub)
    if change == "grant_revoked":
        upstream.check = PassthroughOutcome(FORBIDDEN, "grant_denied", "no grant", source_id="src-gh")
        snapshot = live.snapshot(pub, "big", viewer=VIEWER)
        assert snapshot["rows"] == [] and snapshot["refusal"]["kind"] == "forbidden"
        assert snapshot["verification"]["status"] == "unverified"
        return
    registry.tokens.delete("src-gh", "u2")
    registry.tokens.upsert("src-gh", "u2", "access-new", refresh_token="refresh-new")
    assert live.snapshot(pub, "big", viewer=VIEWER) is None


def _answer(*items: dict) -> PassthroughOutcome:
    return replace(BAD, kind=OK, reason="ok", text=json.dumps({"items": items}), data={"items": list(items)})


NO_ID = _answer({"title": "a"}, {"title": "b"})


def _standing(verification: dict) -> tuple:
    return verification["status"], verification["reason"], verification["missing_columns"]


MISSING = ("unverified", "input_column_missing", {"issues": ["id"]})


def test_a_column_missing_in_every_row_is_unverified_and_named_for_that_reader_only(
    live, pub, upstream, runner, cache, monkeypatch
):
    from app.api.artifacts_models import ArtifactQueryResult
    from src.artifacts import agent_access

    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *_a, **_k: None)
    monkeypatch.setattr(live, "_interval", lambda _artifact: 60)
    _refresh(live, pub, OTHER)
    upstream.answer = NO_ID
    refreshed = _refresh(live, pub)
    throttled = live.refresh_viewer(pub, viewer=VIEWER)
    snapshot = live.snapshot(pub, "big", viewer=VIEWER)
    assert throttled["refreshed"] is False
    for shown in (refreshed, throttled["results"]["big"], snapshot):
        assert (shown["rows"], _standing(shown["verification"])) == ([[1]], MISSING)
        assert "evidence" not in shown
    read = agent_access.read_query(
        pub, "big", level="read", policy="legacy_snapshot", viewer=VIEWER, live=live, schedule_review=False
    )
    assert ArtifactQueryResult(**read).verification.missing_columns == {"issues": ["id"]}
    (entry,) = live.manifest_for(pub, viewer=VIEWER)["queries"]
    assert entry["missing_columns"] == {"issues": ["id"]} and entry["complete"] is True
    assert "missing_columns" not in live.manifest_for(pub, viewer=OTHER)["queries"][0]
    assert _standing(live.snapshot(pub, "big", viewer=OTHER)["verification"]) == ("verified", None, None)

    _age(live, pub, cache, "big")
    upstream.answer = upstream.ok()
    assert _standing(_refresh(live, pub)["verification"]) == ("verified", None, None)
    assert _standing(live.snapshot(pub, "big", viewer=VIEWER)["verification"]) == ("verified", None, None)
    assert "missing_columns" not in live.manifest_for(pub, viewer=VIEWER)["queries"][0]


@pytest.mark.parametrize(
    ("answer", "rows", "expected"),
    [
        (_answer(), [[1]], ("verified", None, None)),
        (_answer({"id": None}), [[1]], ("verified", None, None)),
        (NO_ID, [], MISSING),
    ],
    ids=["no_input_rows", "explicit_null", "no_result_rows"],
)
def test_only_a_column_absent_from_every_input_row_counts_as_missing(
    live, pub, upstream, runner, answer, rows, expected
):
    upstream.answer, runner.default.rows = answer, rows
    assert _standing(_refresh(live, pub)["verification"]) == expected
    assert _standing(live.snapshot(pub, "big", viewer=VIEWER)["verification"]) == expected


def test_the_same_column_missing_from_two_inputs_is_named_for_each(live, pub, joined, upstream):
    inputs = [_input(), {**_input("search_prs"), "name": "prs"}]
    joined["check"](joined["recertify"](SQL + " JOIN prs p ON p.id = i.id", inputs=inputs))
    upstream.answer = NO_ID
    assert _refresh(live, pub)["verification"]["missing_columns"] == {"issues": ["id"], "prs": ["id"]}


def test_too_old_data_keeps_its_reason_and_the_missing_columns(live, pub, upstream):
    upstream.answer = NO_ID
    _refresh(live, pub)
    entry = certified_input_live.cached(live, pub, live.manifest(pub), VIEWER)["big"]
    query = live.manifest(pub).get("big")

    def shown(**changed) -> tuple:
        row = {**entry, "evidence": {**entry["evidence"], **changed}}
        return _standing(
            certified_entries.evaluate(query, row=row, has_object=True, now=datetime.now(UTC), mode="viewer")
        )

    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    assert shown(expires_at=past) == ("lapsed", "data_too_old", {"issues": ["id"]})
    assert shown(unverified="provenance_unknown") == ("unverified", "provenance_unknown", {"issues": ["id"]})
    assert shown(execution_scope=None) == MISSING


def test_a_result_cached_before_the_check_existed_is_not_shown(live, pub, monkeypatch):
    current = certified_input_live.RESULT_FORMAT
    monkeypatch.setattr(certified_input_live, "RESULT_FORMAT", current - 1)
    _refresh(live, pub)
    assert live.snapshot(pub, "big", viewer=VIEWER) is not None
    monkeypatch.setattr(certified_input_live, "RESULT_FORMAT", current)
    assert live.snapshot(pub, "big", viewer=VIEWER) is None


@pytest.mark.parametrize("change", ["switch_off", "switch_off_mid_run", "grant_revoked", "certification_changed"])
def test_withheld_rows_name_no_missing_columns(live, pub, joined, upstream, switch, change):
    upstream.answer = NO_ID
    if change == "switch_off_mid_run":
        upstream.on_call = lambda: switch.update(on=False)
    first = _refresh(live, pub)
    if change == "switch_off_mid_run":
        assert first["rows"] == [] and first["verification"]["missing_columns"] is None
    elif change == "switch_off":
        switch["on"] = False
    elif change == "grant_revoked":
        upstream.check = PassthroughOutcome(FORBIDDEN, "grant_denied", "no grant", source_id="src-gh")
    else:
        joined["change"](SQL + " AND s.amount > 0", inputs=[_input()])
    for shown in (live.snapshot(pub, "big", viewer=VIEWER), _refresh(live, pub)):
        assert shown["rows"] == [] and shown["verification"]["missing_columns"] is None
    assert "missing_columns" not in live.manifest_for(pub, viewer=VIEWER)["queries"][0]


def test_the_numbers_page_names_missing_columns_as_text():
    from app.artifacts import pages

    verification = {
        "status": "unverified",
        "reason": "input_column_missing",
        "kind": "certified_query",
        "missing_columns": {"sales": ["<b>amount"]},
    }
    item = {"name": "big", "columns": [], "rows": [], "total_rows": 0, "verification": verification}
    page = pages.numbers_page("sharE1", "Report", [item])
    assert "Input column sales.&lt;b&gt;amount is missing in every row. Ask" in page
    assert "<b>amount" not in page


def _left_s(cache, key: str) -> float:
    return cache._kv[key][1] - cache._now()


@pytest.mark.parametrize(
    ("answer", "kept"),
    [
        (BAD, True),
        (PassthroughOutcome(UPSTREAM_ERROR, "tool_error", "denied", source_id="src-gh"), False),
        (PassthroughOutcome(UNAVAILABLE, "upstream_auth_rejected", "rejected", source_id="src-gh"), False),
        (PassthroughOutcome(FORBIDDEN, "grant_denied", "no grant", source_id="src-gh"), False),
        (PassthroughOutcome(NEEDS_CONNECTION, "credential_missing", "connect", source_id="src-gh"), False),
    ],
)
def test_only_a_transient_failure_keeps_the_earlier_rows_and_never_extends_their_life(
    live, pub, upstream, cache, answer, kept
):
    first = _refresh(live, pub)
    key = certified_input_live._key(pub, live.manifest(pub), VIEWER, "big")
    _age(live, pub, cache, "big")
    stored = json.loads(cache.kv_get(key))
    upstream.answer = answer
    live._interval = lambda _artifact: 60
    failed = _refresh(live, pub)
    snapshot = live.snapshot(pub, "big", viewer=VIEWER)
    if not kept:
        assert failed["rows"] == [] and failed["refreshed_at"] is None
        assert snapshot["rows"] == []
        return
    assert failed["rows"] == [[1]] and failed["error"] and failed["stale"] is True
    assert snapshot["rows"] == [[1]] and snapshot["refreshed_at"] == first["refreshed_at"]
    assert snapshot["complete"] is True and snapshot["stale"] is True and snapshot["attempt"]["state"] == "failed"
    assert snapshot["as_of"] == snapshot["verification"]["data_as_of"]
    assert live.verification_detail(pub, "big", VIEWER, None)["certification_id"]
    carried = json.loads(cache.kv_get(key))
    deadline = datetime.fromisoformat(stored["expires_at"])
    assert carried["expires_at"] == stored["expires_at"]
    assert _left_s(cache, key) <= (deadline - datetime.now(UTC)).total_seconds() + 1

    carried["last_attempt_at"] = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    carried["expires_at"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
    cache.kv_set(key, json.dumps(carried), ttl_s=3600)
    assert live.snapshot(pub, "big", viewer=VIEWER) is None
    assert _refresh(live, pub)["rows"] == [] and live.snapshot(pub, "big", viewer=VIEWER)["rows"] == []


def test_a_run_over_its_row_cap_keeps_the_code_and_no_rows(live, pub, upstream, runner, cache, limits):
    assert _refresh(live, pub)["rows"] == [[1]]
    _age(live, pub, cache, "big")
    live._interval = lambda _artifact: 60
    limits["max_rows_per_query"] = 1
    runner.default.truncated = True

    failed = _refresh(live, pub)

    assert failed["rows"] == [] and failed["refreshed_at"] is None
    assert failed["error_code"] == "row_cap_exceeded" and "more than 1 rows" in failed["error"]
    snapshot = live.snapshot(pub, "big", viewer=VIEWER)
    assert snapshot["rows"] == [] and snapshot["error_code"] == "row_cap_exceeded"
    assert snapshot["verification"]["reason"] == "row_cap_exceeded"
    stored = json.loads(cache.kv_get(certified_input_live._key(pub, live.manifest(pub), VIEWER, "big")))
    assert stored["truncated"] is True and stored["evidence"]["failed"] is True


def _rotate(repos, pub) -> dict:
    with repos["pub"].engine.begin() as conn:
        repos["pub"].bump_share_generation(conn, pub["id"])
    return repos["pub"].get(pub["id"])


def test_a_rotated_link_frees_the_cache_limit_its_old_numbers_held(live, pub, repos, runner, cache):
    live.limits.update(max_result_bytes=6000, max_viewer_cache_bytes_per_reader=9000)
    runner.default.rows = [["x" * 3500]]
    assert _refresh(live, pub)["rows"] == [["x" * 3500]]
    old = certified_input_live._key(pub, live.manifest(pub), VIEWER, "big")
    rotated = _rotate(repos, pub)
    runner.default.rows = [["y" * 3500]]
    assert live.refresh_viewer(rotated, viewer=VIEWER)["results"]["big"]["rows"] == [["y" * 3500]]
    inline = json.loads(cache.kv_get(live._viewer_ledger_key(pub, VIEWER)))["inline"]
    assert old not in inline and cache.kv_get(old) is None


@pytest.mark.parametrize("rotated_during_commit", [False, True])
def test_a_run_of_the_old_link_finishing_late_never_deletes_the_new_links_numbers(
    live, pub, repos, runner, cache, monkeypatch, rotated_during_commit
):
    _refresh(live, pub)
    if rotated_during_commit:
        _age(live, pub, cache, "big")
        live._interval = lambda _artifact: 60
        reserve = live.reserve_inline_result
        newer_run: dict = {}

        def rotate_first(*args, **kwargs):
            if not newer_run:
                newer_run["artifact"] = _rotate(repos, pub)
                runner.default.rows = [["new"]]
                live.refresh_viewer(newer_run["artifact"], viewer=VIEWER)
                runner.default.rows = [["late"]]
            return reserve(*args, **kwargs)

        monkeypatch.setattr(live, "reserve_inline_result", rotate_first)
        runner.default.rows = [["late"]]
        assert _refresh(live, pub)["rows"] == [["late"]]
        rotated = newer_run["artifact"]
    else:
        rotated = _rotate(repos, pub)
        runner.default.rows = [["new"]]
        assert live.refresh_viewer(rotated, viewer=VIEWER)["results"]["big"]["rows"] == [["new"]]
        runner.default.rows = [["late"]]
        assert _refresh(live, pub)["rows"] == [["late"]]
    newer = certified_input_live._key(rotated, live.manifest(rotated), VIEWER, "big")
    stored = json.loads(cache.kv_get(newer))
    assert cache.kv_get(certified_input_live._rows_key(newer, stored["run_id"])) is not None
    assert newer in json.loads(cache.kv_get(live._viewer_ledger_key(pub, VIEWER)))["inline"]
    assert live.snapshot(rotated, "big", viewer=VIEWER)["rows"] == [["new"]]


def test_a_due_entry_commits_with_a_pool_of_one_connection(live, pub, repos, cache, monkeypatch):
    import sqlalchemy as sa

    _refresh(live, pub)
    _age(live, pub, cache, "big")
    live._interval = lambda _artifact: 60
    one = sa.create_engine(
        repos["data"].engine.url.render_as_string(hide_password=False), pool_size=1, max_overflow=0, pool_timeout=5
    )
    monkeypatch.setattr(repos["data"], "_engine", one)
    monkeypatch.setattr(repos["pub"], "_engine", one)
    try:
        assert _refresh(live, pub)["rows"] == [[1]]
    finally:
        one.dispose()


def test_a_failure_after_a_new_sign_in_keeps_no_old_rows_and_waits_its_retry_floor(live, pub, upstream, registry):
    _refresh(live, pub)
    registry.tokens.delete("src-gh", "u2")
    registry.tokens.upsert("src-gh", "u2", "access-new", refresh_token="refresh-new")
    upstream.answer = BAD
    assert _refresh(live, pub)["rows"] == []
    calls = len(upstream.calls)
    assert _refresh(live, pub)["rows"] == [] and len(upstream.calls) == calls
    assert live.next_allowed_at(pub, VIEWER) is not None


def test_no_retention_drops_failed_and_earlier_day_numbers_as_before(
    svc, repos, live, joined, upstream, cache, monkeypatch
):
    live.limits["viewer_result_retention_s"] = 0
    joined["check"](joined["recertify"](DATED_SQL, DATED_PARAMETERS, inputs=[_input()]))
    _day(monkeypatch, "2026-11-24")
    pub = _artifact(svc, repos, mode="viewer", queries=[{**ENTRY, "params": {"n": 3, "upto": "today"}}])
    assert _refresh(live, pub)["rows"] == [[1]]
    _day(monkeypatch, "2026-11-25")
    shown = live.snapshot(pub, "big", viewer=VIEWER)
    assert shown is None or shown["rows"] == []
    assert _refresh(live, pub)["rows"] == [[1]]
    _age(live, pub, cache, "big")
    live._interval = lambda _artifact: 60
    upstream.answer = BAD
    assert _refresh(live, pub)["rows"] == [] and live.snapshot(pub, "big", viewer=VIEWER)["rows"] == []


def _outlive(live, pub, cache, retention_s: int) -> str:
    assert _refresh(live, pub)["rows"] == [[1]]
    key = certified_input_live._key(pub, live.manifest(pub), VIEWER, "big")
    entry = json.loads(cache.kv_get(key))
    entry["refreshed_at"] = (datetime.now(UTC) - timedelta(seconds=7300)).isoformat()
    entry["last_attempt_at"] = entry["refreshed_at"]
    cache.kv_set(key, json.dumps(entry), ttl_s=259200)
    assert live.snapshot(pub, "big", viewer=VIEWER)["rows"] == [[1]]
    live.limits["viewer_result_retention_s"] = retention_s
    return key


@pytest.mark.parametrize("retention_s", [0, 1])
def test_lowering_retention_turns_an_outlived_certified_result_into_a_miss(live, pub, upstream, cache, retention_s):
    _outlive(live, pub, cache, retention_s)
    assert live.snapshot(pub, "big", viewer=VIEWER) is None
    query = next(q for q in live.manifest_for(pub, viewer=VIEWER)["queries"] if q["name"] == "big")
    assert query["refreshed_at"] is None
    calls = len(upstream.calls)
    assert _refresh(live, pub)["rows"] == [[1]] and len(upstream.calls) == calls + 1


@pytest.mark.parametrize("retention_s", [0, 1])
def test_a_failed_refresh_never_brings_back_an_outlived_certified_result(live, pub, upstream, cache, retention_s):
    key = _outlive(live, pub, cache, retention_s)
    upstream.answer = BAD
    failed = _refresh(live, pub)
    assert failed["rows"] == [] and failed["error"]
    stored = json.loads(cache.kv_get(key))
    assert stored["error"] and not stored.get("rows") and stored["last_attempt_at"]
    assert live.snapshot(pub, "big", viewer=VIEWER)["rows"] == []

    calls = len(upstream.calls)
    again = _refresh(live, pub)
    assert again["rows"] == [] and len(upstream.calls) == calls


def test_a_certified_entry_without_its_own_result_is_not_dated_by_the_catalog(svc, repos, live, joined):
    raw = {"name": "raw", "sql": "SELECT 1 AS n FROM subs"}
    pub = _artifact(svc, repos, mode="viewer", queries=[raw, dict(ENTRY)])
    live.refresh_viewer(pub, viewer=VIEWER, include_fetches=False)
    entries = {q["name"]: q for q in live.manifest_for(pub, viewer=VIEWER)["queries"]}
    assert entries["raw"]["refreshed_at"] and entries["big"]["refreshed_at"] is None


def test_a_refused_replacement_keeps_the_earlier_rows_and_their_share_of_the_cache_limit(
    svc, repos, live, joined, upstream, runner, cache
):
    _second_query(joined)
    pub = _artifact(svc, repos, mode="viewer", queries=copy.deepcopy(BOTH))
    live.refresh_viewer(pub, viewer=VIEWER)
    ledger = live._viewer_ledger_key(pub, VIEWER)
    before = json.loads(cache.kv_get(ledger))["inline"]
    for name in ("big", "other"):
        _age(live, pub, cache, name)
    live._interval = lambda _artifact: 60
    live.limits.update(max_result_bytes=6000, max_viewer_cache_bytes_per_reader=6000)
    runner.default.rows = [["x" * 3500]]
    results = live.refresh_viewer(pub, viewer=VIEWER)["results"]
    refused = next(name for name, entry in results.items() if entry.get("error"))
    assert results[refused]["rows"] == [[1]] and "over the 6000 byte limit" in results[refused]["error"]
    key = certified_input_live._key(pub, live.manifest(pub), VIEWER, refused)
    assert json.loads(cache.kv_get(ledger))["inline"][key] == before[key]


DATED_SQL = "SELECT s.amount, i.id FROM subs s JOIN issues i ON i.id > $n AND s.day <= $upto"
DATED_PARAMETERS = [{"name": "n", "type": "int", "min": 0}, {"name": "upto", "type": "date"}]


def _day(monkeypatch, day: str) -> None:
    from datetime import date

    monkeypatch.setattr("src.artifacts.reader_params.today", lambda: date.fromisoformat(day))
    monkeypatch.setattr("src.artifacts.fetch_live.today", lambda: date.fromisoformat(day))


@pytest.mark.parametrize("change", [None, "credential_replaced", "definition_changed", "recertified"])
def test_yesterdays_numbers_open_for_their_own_day_and_anything_else_withholds_them(
    svc, repos, live, joined, upstream, registry, runner, monkeypatch, change
):
    joined["check"](joined["recertify"](DATED_SQL, DATED_PARAMETERS, inputs=[_input()]))
    _day(monkeypatch, "2026-11-24")
    pub = _artifact(svc, repos, mode="viewer", queries=[{**ENTRY, "params": {"n": 3, "upto": "today"}}])
    assert _refresh(live, pub)["rows"] == [[1]]
    assert live.next_allowed_at(pub, VIEWER) is not None

    _day(monkeypatch, "2026-11-25")
    if change == "credential_replaced":
        registry.tokens.delete("src-gh", "u2")
        registry.tokens.upsert("src-gh", "u2", "access-new", refresh_token="refresh-new")
    elif change == "definition_changed":
        joined["change"](DATED_SQL + " AND s.amount > 0", DATED_PARAMETERS, inputs=[_input()])
    elif change == "recertified":
        joined["recertify"](DATED_SQL + " AND s.amount > 0", DATED_PARAMETERS, inputs=[_input()])
    shown = live.snapshot(pub, "big", viewer=VIEWER)
    if change is not None:
        assert shown is None or shown["rows"] == []
        return
    assert shown["rows"] == [[1]] and shown["run_date"] == "2026-11-24"
    assert (shown["verification"]["status"], shown["verification"]["reason"]) == ("lapsed", "dates_moved")
    assert shown["as_of"] == shown["verification"]["data_as_of"]
    assert live.next_allowed_at(pub, VIEWER) is None
    fresh = _refresh(live, pub)
    assert fresh["rows"] == [[1]] and fresh["run_date"] == "2026-11-25"
    assert "DATE '2026-11-25'" in runner.calls[-1]["sql"]


def test_a_refresh_repeats_a_throttled_input_after_a_wait_that_ends_before_the_deadline(
    live, pub, upstream, monkeypatch
):
    _throttled_once(upstream, monkeypatch, 0.01)
    assert _refresh(live, pub)["rows"] == [[1]]
    assert len(upstream.calls) == 2


@pytest.mark.parametrize("retry_after", [None, 3600.0])
def test_a_throttled_input_fails_the_refresh_at_once_when_no_wait_fits(live, pub, upstream, monkeypatch, retry_after):
    _throttled_once(upstream, monkeypatch, retry_after)
    assert _refresh(live, pub)["error"]
    assert len(upstream.calls) == 1


def test_the_switch_off_stops_the_next_call_of_a_running_fetch(switch):
    from src.artifacts.mcp_fetch import AdmissionRefused

    declared = query_inputs.normalize_inputs([_input()])
    admit = query_inputs._run_admission({spec.name: spec for spec in declared}, [], VIEWER)
    switch["on"] = False
    with pytest.raises(AdmissionRefused) as refused:
        admit(declared[0].as_dict())
    assert refused.value.reason == "feature_disabled"


def test_the_switch_off_withholds_rows_and_refuses_publishing(live, pub, svc, repos, switch, upstream):
    _refresh(live, pub)
    switch["on"] = False
    snapshot = live.snapshot(pub, "big", viewer=VIEWER)
    verification = snapshot["verification"]
    assert snapshot["rows"] == []
    assert (verification["status"], verification["reason"]) == ("unverified", "feature_disabled")
    for queries in (None, [dict(ENTRY)]):
        with pytest.raises(ArtifactError) as refused:
            svc.submit_version(
                actor={"id": "u1"},
                artifact_id=pub["id"],
                content={"html": "<p>b</p>"},
                note=None,
                base_version=1,
                title=None,
                design_system_ref=None,
                queries=queries,
            )
        assert (refused.value.code, refused.value.status) == ("feature_disabled", 422)


def test_the_switch_turned_off_during_the_run_stores_no_rows(live, pub, switch, upstream, runner):
    upstream.on_call = lambda: switch.update(on=False)
    assert _refresh(live, pub)["rows"] == []
    assert runner.calls == []


def test_shared_data_is_refused_at_create_publish_and_settings(svc, repos, pub, joined, switch):
    def submit():
        svc.submit_version(
            actor={"id": "u1"},
            artifact_id=pub["id"],
            content={"html": "<p>b</p>"},
            note=None,
            base_version=1,
            title=None,
            design_system_ref=None,
        )

    def settings():
        svc.set_data_settings(
            actor={"id": "u1"}, artifact_id=pub["id"], data_mode="shared", data_identity_user_id="svc"
        )

    def create():
        svc.create(
            actor={"id": "u1"},
            title="t",
            content={"html": "<p>a</p>"},
            visibility="instance",
            instance_audience="everyone",
            comments_open=False,
            reader_menu=True,
            password=None,
            design_system_ref=None,
            queries=[dict(ENTRY)],
            data_settings={"data_mode": "shared", "data_identity_user_id": "svc"},
        )

    def refused(attempt) -> None:
        with pytest.raises(ArtifactError) as exc:
            attempt()
        assert (exc.value.code, exc.value.status) == ("input_needs_viewer_mode", 409)

    refused(settings)
    refused(create)
    repos["pub"].set_data_settings(pub["id"], data_mode="shared", data_identity_user_id="svc")
    refused(submit)
    switch["on"] = False
    with pytest.raises(ArtifactError) as off:
        submit()
    assert (off.value.code, off.value.status) == ("feature_disabled", 422)


def test_a_shared_entry_that_gains_inputs_runs_and_serves_nothing(
    svc, repos, live, certified, registry, switch, upstream, runner
):
    certified["recertify"](PLAIN_SQL)
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    live.refresh_shared(pub, actor_user_id="u1")
    assert live.snapshot(pub, "big")["rows"] == [[1]]
    ran = len(runner.calls)
    certified["recertify"](SQL, inputs=[_input()])
    snapshot = live.snapshot(pub, "big")
    assert (snapshot["rows"], snapshot["verification"]["reason"]) == ([], "input_needs_viewer_mode")
    live.refresh_shared(pub, actor_user_id="u1", only=["big"])
    assert len(runner.calls) == ran and upstream.calls == []
    assert live.auto_refresh_candidates(pub) == []


def test_a_view_as_session_and_an_agent_never_fetch(live, pub, upstream, monkeypatch):
    from src.artifacts import agent_access
    from src.source_access.refusals import SourceAccessRefusal

    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *_a, **_k: None)
    with pytest.raises(ArtifactError) as missing:
        agent_access.read_query(
            pub, "big", level="read", policy="legacy_snapshot", viewer=VIEWER, live=live, schedule_review=False
        )
    assert missing.value.code == "no_snapshot"
    monkeypatch.setattr("src.source_access.principal.is_view_as", lambda _user: True)
    with pytest.raises(SourceAccessRefusal):
        live.refresh_viewer(pub, viewer=VIEWER)
    with pytest.raises(SourceAccessRefusal):
        live.snapshot(pub, "big", viewer=VIEWER)
    assert upstream.calls == []


def _second_query(joined, tool: str = "search_prs", **extra) -> None:
    from src.semantic import certified_query as binder

    stored = query_inputs.stored(query_inputs.normalize_inputs([_input(tool, **extra)]))
    specs = binder.normalize_parameters([{"name": "n", "type": "int"}])
    snapshot = binder.definition_snapshot(binder.parse_template(SQL).canonical_sql(), specs, None, stored)
    second = joined["repo"].create(
        slug="other",
        title="Other",
        question="q",
        sql=SQL,
        parameters=[{"name": "n", "type": "int"}],
        inputs=stored,
        metric_id=None,
        definition=snapshot,
        definition_hash=binder.hash_snapshot(snapshot),
        canon_version=binder.CANON_VERSION,
        created_by="u1",
    )
    joined["repo"].set_owner(second["id"], "svc")
    joined["repo"].certify(
        query_id=second["id"],
        expected_definition_hash=second["definition_hash"],
        owner_user_id="svc",
        reference_params={"n": 1},
        expected_result={"columns": ["amount"], "rows": [[1]]},
        tolerance={},
        certified_by="u1",
        admin_override=False,
    )


BOTH = [dict(ENTRY), {"name": "other", "certified_query": "other", "params": {"n": 3}}]


def test_a_failing_entry_never_refetches_the_one_that_succeeded(svc, repos, live, joined, upstream, cache):
    _second_query(joined)
    pub = _artifact(svc, repos, mode="viewer", queries=copy.deepcopy(BOTH))
    upstream.answers = {"t-search_prs": BAD}
    results = live.refresh_viewer(pub, viewer=VIEWER)["results"]
    assert results["big"]["rows"] == [[1]] and results["other"]["error"]
    assert live.next_allowed_at(pub, VIEWER) is not None

    _age(live, pub, cache, "other")
    assert live.next_allowed_at(pub, VIEWER) is None
    results = live.refresh_viewer(pub, viewer=VIEWER)["results"]
    assert results["big"]["rows"] == [[1]]
    assert sorted(c["tool_id"] for c in upstream.calls) == ["t-search_issues", "t-search_prs", "t-search_prs"]


def test_turning_on_viewer_data_is_refused_while_the_switch_is_off(svc, repos, pub, switch, monkeypatch):
    monkeypatch.setattr("src.artifacts.viewer_authors.require_approved_author", lambda *_a, **_k: None)
    repos["pub"].set_data_settings(pub["id"], data_mode="none")
    switch["on"] = False
    with pytest.raises(ArtifactError) as off:
        svc.set_data_settings(actor={"id": "u1"}, artifact_id=pub["id"], data_mode="viewer")
    assert (off.value.code, off.value.status) == ("feature_disabled", 422)


def test_a_failing_input_never_reruns_a_successful_catalog_entry(svc, repos, live, joined, upstream, runner, cache):
    raw = {"name": "raw", "sql": "SELECT 1 AS n FROM subs"}
    pub = _artifact(svc, repos, mode="viewer", queries=[raw, dict(ENTRY)])
    upstream.answer = BAD
    live.refresh_viewer(pub, viewer=VIEWER)
    _age(live, pub, cache, "big")
    results = live.refresh_viewer(pub, viewer=VIEWER)["results"]
    assert len(upstream.calls) == 2
    assert [c["sql"] for c in runner.calls] == [raw["sql"]]
    assert results["raw"]["rows"] == [[1]] and live.snapshot(pub, "raw", viewer=VIEWER)["rows"] == [[1]]


def test_inline_rows_count_towards_the_readers_cache_limit(svc, repos, live, joined, upstream, runner):
    _second_query(joined)
    pub = _artifact(svc, repos, mode="viewer", queries=copy.deepcopy(BOTH))
    live.limits.update(max_result_bytes=6000, max_viewer_cache_bytes_per_reader=6000)
    runner.default.rows = [["x" * 3500]]
    results = live.refresh_viewer(pub, viewer=VIEWER)["results"]
    assert sorted(len(entry["rows"]) for entry in results.values()) == [0, 1]
    refused = next(entry for entry in results.values() if not entry["rows"])
    assert "over the 6000 byte limit" in refused["error"]


def test_one_request_checks_admission_once_per_entry(live, pub, upstream, monkeypatch):
    from src.request_memo import request_memo

    _refresh(live, pub)
    real, calls = query_inputs.admit_run, []
    monkeypatch.setattr(query_inputs, "admit_run", lambda *a: calls.append(a) or real(*a))
    with request_memo():
        live.manifest_for(pub, viewer=VIEWER)
        live.snapshot(pub, "big", viewer=VIEWER)
    assert len(calls) == 1


def test_reading_one_entry_binds_only_that_entrys_inputs(svc, repos, live, joined, upstream, registry, monkeypatch):
    from src.artifacts import certified_entries, fetch_live
    from src.request_memo import request_memo

    _second_query(joined)
    pub = _artifact(svc, repos, mode="viewer", queries=copy.deepcopy(BOTH))
    live.refresh_viewer(pub, viewer=VIEWER)
    real, tools = fetch_live.call_revision, []
    monkeypatch.setattr(fetch_live, "call_revision", lambda spec, *a: tools.append(spec.tool) or real(spec, *a))
    resolve, resolved = certified_entries._resolve, []
    monkeypatch.setattr(certified_entries, "_resolve", lambda q, *a: resolved.append(q.name) or resolve(q, *a))
    with request_memo():
        snapshot = live.snapshot(pub, "big", viewer=VIEWER)
    assert (snapshot["rows"], snapshot["complete"]) == ([[1]], True)
    assert tools == ["search_issues"]
    assert resolved == ["big"]

    registry.tokens.delete("src-gh", "u2")
    registry.tokens.upsert("src-gh", "u2", "access-new", refresh_token="refresh-new")
    with request_memo():
        assert live.snapshot(pub, "big", viewer=VIEWER) is None


def test_an_input_named_like_a_remote_table_publishes(svc, repos, joined, catalog):
    catalog.rows.append({"id": "r1", "name": "issues", "query_mode": "remote"})
    assert _artifact(svc, repos, mode="viewer", queries=[dict(ENTRY)])["id"]


def test_inputs_over_the_instance_cap_have_their_own_reason(live, pub, monkeypatch):
    monkeypatch.setattr(query_inputs, "_fetch_caps", lambda _trusted: (0, 10))
    verification = live.snapshot(pub, "big", viewer=VIEWER)["verification"]
    assert verification["reason"] == "inputs_invalid"


def test_the_detail_of_an_entry_with_inputs_names_its_certification_to_that_reader_only(live, pub, joined, access):
    _refresh(live, pub)
    detail = live.verification_detail(pub, "big", VIEWER, None)
    assert detail["definition_hash"] == joined["query"]["definition_hash"] and detail["certification_id"]
    assert live.verification_detail(pub, "big", OTHER, None) is None
    access.denied.add(("u2", "subs_tbl"))
    assert live.verification_detail(pub, "big", VIEWER, None) is None


@pytest.mark.parametrize("change", ["recertified", "credential", "grant", "switch", "unrecorded"])
def test_a_frozen_task_is_refused_once_its_numbers_may_not_be_shown(
    live, pub, joined, upstream, registry, switch, monkeypatch, change
):
    from src.artifacts import action_runs

    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: live)
    _refresh(live, pub)
    found = {"result_id": None, "computed_at": live.snapshot(pub, "big", viewer=VIEWER)["refreshed_at"]}
    payload = {
        "inputs": [{"alias": "number", "query": "big"}],
        "certified": {"number": live.certified_binding(pub, "big", found, VIEWER)},
    }
    run = {"version_number": 1, "frozen_payload": payload}
    assert action_runs.certified_inputs_allowed(pub, VIEWER, run) is True
    if change == "recertified":
        joined["recertify"](SQL + " AND s.amount > 0", inputs=[_input()])
    elif change == "credential":
        registry.tokens.delete("src-gh", "u2")
        registry.tokens.upsert("src-gh", "u2", "access-new", refresh_token="refresh-new")
    elif change == "grant":
        upstream.check = PassthroughOutcome(FORBIDDEN, "grant_denied", "no grant", source_id="src-gh")
    elif change == "switch":
        switch["on"] = False
    else:
        del payload["certified"]
    assert action_runs.certified_inputs_allowed(pub, VIEWER, run) is False


def test_a_monitoring_descriptor_moves_with_the_certification_and_the_sign_in(live, pub, joined, registry, monkeypatch):
    from types import SimpleNamespace

    from src.monitoring import sources

    monkeypatch.setattr(sources, "_artifact", lambda *_a: pub)
    monkeypatch.setattr(sources, "_live", lambda: live)
    monkeypatch.setattr(sources, "_people", lambda _principal: [VIEWER])

    def definition() -> str:
        return sources._artifact_descriptor(pub["id"], SimpleNamespace(personal_user_id="u2"))["definition"]

    _refresh(live, pub)
    first = definition()
    assert definition() == first
    joined["recertify"](SQL + " AND s.amount > 0", inputs=[_input()])
    _refresh(live, pub)
    second = definition()
    registry.tokens.delete("src-gh", "u2")
    registry.tokens.upsert("src-gh", "u2", "access-new", refresh_token="refresh-new")
    _refresh(live, pub)
    assert len({first, second, definition()}) == 3


def test_a_throttled_refresh_serves_nothing_once_the_grant_is_gone(live, pub, upstream, monkeypatch):
    assert _refresh(live, pub)["rows"] == [[1]]
    real = live.next_allowed_at

    def revoked_after(artifact, viewer=None):
        pending = real(artifact, viewer)
        upstream.check = PassthroughOutcome(FORBIDDEN, "grant_denied", "no grant", source_id="src-gh")
        return pending

    monkeypatch.setattr(live, "next_allowed_at", revoked_after)
    out = live.refresh_viewer(pub, viewer=VIEWER)
    assert out["refreshed"] is False and out["results"]["big"]["rows"] == []


def test_a_failing_input_never_refetches_a_fresh_query_over_fetches(
    svc, repos, live, certified, registry, switch, upstream, cache
):
    certified["recertify"](SQL, inputs=[_input("search_prs")])
    bundle = copy.deepcopy(BUNDLE)
    bundle["queries"] = [bundle["queries"][0], dict(ENTRY)]
    pub = _artifact(svc, repos, mode="viewer", queries=bundle)
    upstream.answers = {"t-search_prs": BAD}
    live.refresh_viewer(pub, viewer=VIEWER)
    _age(live, pub, cache, "big")
    results = live.refresh_viewer(pub, viewer=VIEWER)["results"]
    assert results["open_issues"]["rows"] == [[2, 1800003]] and results["big"]["error"]
    assert sorted(c["tool_id"] for c in upstream.calls) == ["t-search_issues", "t-search_prs", "t-search_prs"]


def test_an_older_action_run_without_certified_numbers_stays_visible(live, svc, repos, pub, joined, monkeypatch):
    from src.artifacts import action_runs

    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: live)
    plain = _artifact(svc, repos, mode="none", queries=None)
    used = {"inputs": [{"alias": "number", "query": "big"}]}

    def allowed(artifact, payload, version=1) -> bool:
        run = {"version_number": version, "frozen_payload": payload}
        return action_runs.certified_inputs_allowed(artifact, VIEWER, run)

    assert allowed(pub, {"inputs": []}, version=99) is True
    assert allowed(plain, used) is True
    assert allowed(pub, used) is False
    assert allowed(pub, used, version=99) is False


def test_recertifying_a_sibling_leaves_a_monitored_query_unchanged(svc, repos, live, joined, upstream, monkeypatch):
    from types import SimpleNamespace

    from src.monitoring import sources

    _second_query(joined)
    pub = _artifact(svc, repos, mode="viewer", queries=copy.deepcopy(BOTH))
    monkeypatch.setattr(sources, "_artifact", lambda *_a: pub)
    monkeypatch.setattr(sources, "_live", lambda: live)
    monkeypatch.setattr(sources, "_people", lambda _principal: [VIEWER])
    person = SimpleNamespace(personal_user_id="u2")

    def definitions() -> list[str]:
        names = ("other", "big", None)
        return [sources._artifact_descriptor(pub["id"], person, name)["definition"] for name in names]

    live.refresh_viewer(pub, viewer=VIEWER)
    other, big, whole = definitions()
    joined["recertify"](SQL + " AND s.amount > 0", inputs=[_input()])
    after = definitions()
    assert after[0] == other and after[1] != big and after[2] != whole


def test_a_failed_input_is_refreshed_on_open_after_its_own_retry_floor(live, pub, upstream, cache, monkeypatch):
    monkeypatch.setattr(live, "_interval", lambda _artifact: 3600)
    upstream.answer = BAD
    _refresh(live, pub)
    assert live.snapshot(pub, "big", viewer=VIEWER)["rows"] == []
    _age(live, pub, cache, "big")
    assert live.snapshot(pub, "big", viewer=VIEWER) is None


def test_input_rows_are_not_committed_once_governance_is_off(live, pub, joined, upstream, monkeypatch):
    governance = {"on": True}
    monkeypatch.setattr("app.instance_config.get_metric_governance_enabled", lambda: governance["on"])
    joined["recertify"](SQL + " AND s.amount > 0", inputs=[_input()])
    take = live.data_repo.lock_viewer_cache
    monkeypatch.setattr(live.data_repo, "lock_viewer_cache", lambda *a: governance.update(on=False) or take(*a))
    result = _refresh(live, pub)
    assert len(upstream.calls) == 1 and result["rows"] == [] and result["reason"] == "certification_superseded"


def test_freshness_never_loads_the_rows_and_rows_belong_to_their_run(live, pub, upstream, runner, cache, monkeypatch):
    runner.default.rows = [[f"row\u2028{n}"] for n in range(100)]
    _refresh(live, pub)
    real, read = cache.kv_get, []
    monkeypatch.setattr(cache, "kv_get", lambda key: read.append(key) or real(key))
    live.manifest_for(pub, viewer=VIEWER)
    live.next_allowed_at(pub, VIEWER)
    assert "rows" not in live.snapshot(pub, "big", viewer=VIEWER, include_rows=False)
    assert read and not [key for key in read if ":rows:" in key]
    snapshot = live.snapshot(pub, "big", viewer=VIEWER)
    assert len(snapshot["rows"]) == snapshot["row_count"] == 100
    throttled = live.refresh_viewer(pub, viewer=VIEWER)
    assert throttled["refreshed"] is False
    assert throttled["results"]["big"]["rows"] == snapshot["rows"]
    assert certified_input_live.ROWS_OF not in throttled["results"]["big"]

    rows_keys = [key for key in dict.fromkeys(read) if ":rows:" in key]
    monkeypatch.setattr(live, "_interval", lambda _artifact: 60)
    _age(live, pub, cache, "big")
    runner.default.rows = [["new"]]
    _refresh(live, pub)
    assert live.snapshot(pub, "big", viewer=VIEWER)["rows"] == [["new"]]
    assert len(rows_keys) == 1 and real(rows_keys[0]) is None
    cache.kv_delete(next(key for key in reversed(read) if ":rows:" in key))
    assert live.snapshot(pub, "big", viewer=VIEWER) is None
    assert live.refresh_viewer(pub, viewer=VIEWER)["refreshed"] is True
    assert live.snapshot(pub, "big", viewer=VIEWER)["rows"] == [["new"]]


def test_the_entries_of_one_refresh_share_its_calls_and_no_other_refresh_does(
    svc, repos, live, joined, upstream, monkeypatch
):
    from src.artifacts import mcp_fetch, run_dispatch

    _second_query(joined)
    pub = _artifact(svc, repos, mode="viewer", queries=copy.deepcopy(BOTH))
    seen: list = []

    async def call(*args, **kwargs):
        seen.append(run_dispatch.active())
        return await upstream.call(*args, **kwargs)

    monkeypatch.setattr(mcp_fetch, "_default_call", call)
    live.refresh_viewer(pub, viewer=VIEWER)
    live.refresh_viewer(pub, viewer=OTHER)
    assert len(seen) == 4 and None not in seen
    assert seen[0] is seen[1] and seen[2] is seen[3] and seen[0] is not seen[2]
    assert run_dispatch.active() is None


CURSOR = {"paging": {"cursor_arg": "after", "next_cursor_path": "next", "has_more_path": "more"}, "max_pages": 3}


def _tool_calls(registry, monkeypatch, pages: int = 1):
    from types import SimpleNamespace

    from app.services import passthrough_call
    from connectors.mcp.client import ToolCallResult
    from src.artifacts import mcp_fetch

    calls = SimpleNamespace(sent=[], charged=[], audited=[])

    async def call_tool_async(source, tool_name, arguments=None, **kwargs):
        calls.sent.append((tool_name, kwargs["caller_user_id"]))
        page = int(str((arguments or {}).get("after") or "c1")[1:])
        more = page < pages
        answer = json.dumps({"items": [{"id": 900000 + page}], "next": f"c{page + 1}" if more else None, "more": more})
        return ToolCallResult(text=answer, data=json.loads(answer), is_error=False, response_bytes=len(answer))

    def gate(tool_id, arguments, ctx, *, consume_rate_limit):
        tool = registry.tools.get(tool_id)
        return passthrough_call._Plan(tool, registry.sources.get(tool["source_id"]), ctx.authority.user_id, None)

    monkeypatch.setattr(mcp_fetch, "_default_call", real_default_call)
    monkeypatch.setattr(mcp_fetch, "reserve_fetch_call", lambda key, *_a, **_k: calls.charged.append(key) or True)
    monkeypatch.setattr(passthrough_call, "_gate", gate)
    monkeypatch.setattr(passthrough_call, "prepare_guard", lambda *_a, **_k: None)
    monkeypatch.setattr(passthrough_call, "call_tool_async", call_tool_async)
    monkeypatch.setattr(passthrough_call, "_audit_call", lambda ctx, tool_id, *_a: calls.audited.append(tool_id))
    return calls


@pytest.mark.parametrize(
    ("paging", "run_bytes", "pages", "upstream_calls"),
    [({}, None, 1, 1), (CURSOR, None, 3, 3), ({}, 60, 1, 2)],
    ids=["shared", "cursor_paged_shared", "past_the_byte_budget_unshared"],
)
def test_a_viewer_refresh_sends_an_identical_input_call_once_and_charges_and_audits_each_entry(
    svc, repos, live, joined, registry, runner, monkeypatch, paging, run_bytes, pages, upstream_calls
):
    from app import instance_config

    if paging:
        joined["check"](joined["recertify"](SQL, inputs=[_input(**paging)]))
    _second_query(joined, tool="search_issues", **paging)
    pub = _artifact(svc, repos, mode="viewer", queries=copy.deepcopy(BOTH))
    if run_bytes is not None:
        monkeypatch.setattr(live, "viewer_query_workers", lambda: 1)
        configured = instance_config.artifacts_limits
        monkeypatch.setattr(
            instance_config, "artifacts_limits", lambda: {**configured(), "max_fetch_run_bytes": run_bytes}
        )
    calls = _tool_calls(registry, monkeypatch, pages)
    results = live.refresh_viewer(pub, viewer=VIEWER)["results"]
    assert results["big"]["rows"] == results["other"]["rows"] == [[1]]
    assert calls.sent == [("search_issues", VIEWER["id"])] * upstream_calls
    assert len(calls.charged) == 2 * pages and calls.audited == ["t-search_issues"] * (2 * pages)
    rows = tuple((900000 + page,) for page in range(1, pages + 1))
    assert [call["inputs"]["issues"].rows for call in runner.calls] == [rows] * 2


def test_plain_sql_entries_run_while_the_certified_entries_fetch(
    svc, repos, live, joined, upstream, runner, monkeypatch
):
    plain = {"name": "amounts", "sql": "SELECT amount FROM subs", "description": None}
    pub = _artifact(svc, repos, mode="viewer", queries=[dict(ENTRY), plain])
    overlapped: list[bool] = []
    released: list[bool] = []
    real = runner.run

    class Gate(threading.Event):
        def wait(self, timeout=None):
            released.append(super().wait(timeout))
            return released[-1]

    upstream.hold = Gate()

    def run(sql, **kwargs):
        if kwargs.get("inputs") is None:
            overlapped.append(upstream.entered.wait(10))
            upstream.hold.set()
        return real(sql, **kwargs)

    monkeypatch.setattr(runner, "run", run)
    results = live.refresh_viewer(pub, viewer=VIEWER)["results"]
    assert overlapped == [True]
    assert released == [True]
    assert results["big"]["rows"] == [[1]]
    assert results["amounts"]["rows"] == [[1]]


def _paged_refresh(svc, repos, live, joined, registry, monkeypatch, *, fail_first: bool):
    from app.services import passthrough_call
    from connectors.mcp.client import ToolCallResult
    from src.artifacts import mcp_fetch

    joined["check"](joined["recertify"](SQL, inputs=[_input(**CURSOR)]))
    _second_query(joined, tool="search_prs", **CURSOR)
    replaying = [{"name": f"a{n}", "certified_query": ENTRY["certified_query"], "params": {"n": n}} for n in (1, 2)]
    queries = [*replaying, {"name": "b", "certified_query": "other", "params": {"n": 3}}]
    queries.append({"name": "a3", "certified_query": ENTRY["certified_query"], "params": {"n": 3}})
    pub = _artifact(svc, repos, mode="viewer", queries=queries)
    sent: list = []
    overlapped: list[bool] = []
    both = threading.Event()
    lock = threading.Lock()

    async def call_tool_async(source, tool_name, arguments=None, **kwargs):
        with lock:
            sent.append(tool_name)
            first = len(sent) == 1
            failing = fail_first and tool_name == "search_issues" and sent.count(tool_name) == 1
            if {"search_issues", "search_prs"} <= set(sent):
                both.set()
        if failing:
            return ToolCallResult(text="down", data=None, is_error=True, response_bytes=4)
        if first:
            overlapped.append(both.wait(5))
        page = int(str((arguments or {}).get("after") or "c1")[1:])
        more = page < 2
        answer = json.dumps({"items": [{"id": 900000 + page}], "next": f"c{page + 1}" if more else None, "more": more})
        return ToolCallResult(text=answer, data=json.loads(answer), is_error=False, response_bytes=len(answer))

    def gate(tool_id, arguments, ctx, *, consume_rate_limit):
        tool = registry.tools.get(tool_id)
        return passthrough_call._Plan(tool, registry.sources.get(tool["source_id"]), ctx.authority.user_id, None)

    monkeypatch.setattr(live, "viewer_query_workers", lambda: 2)
    monkeypatch.setattr(mcp_fetch, "_default_call", real_default_call)
    monkeypatch.setattr(mcp_fetch, "reserve_fetch_call", lambda *_a, **_k: True)
    monkeypatch.setattr(passthrough_call, "_gate", gate)
    monkeypatch.setattr(passthrough_call, "prepare_guard", lambda *_a, **_k: None)
    monkeypatch.setattr(passthrough_call, "call_tool_async", call_tool_async)
    monkeypatch.setattr(passthrough_call, "_audit_call", lambda *_a: None)
    results = live.refresh_viewer(pub, viewer=VIEWER)["results"]
    return results, sent, overlapped


def test_entries_that_fetch_new_data_start_before_entries_that_replay_a_shared_walk(
    svc, repos, live, joined, registry, runner, monkeypatch
):
    from collections import OrderedDict

    from src.artifacts import entry_timings

    monkeypatch.setattr(entry_timings, "_estimates", OrderedDict())
    results, sent, overlapped = _paged_refresh(svc, repos, live, joined, registry, monkeypatch, fail_first=False)
    learned = list(entry_timings._estimates)
    assert len(learned) == 2
    assert all(entry_timings.estimate(timing) >= entry_timings.STEP_S for timing in learned)
    assert overlapped == [True]
    assert all(results[name]["rows"] == [[1]] for name in ("a1", "a2", "b", "a3"))
    assert sorted(sent) == ["search_issues"] * 2 + ["search_prs"] * 2
    rows = ((900001,), (900002,))
    assert [call["inputs"]["issues"].rows for call in runner.calls] == [rows] * 4


def test_entries_waiting_on_a_failed_shared_walk_fetch_it_themselves(
    svc, repos, live, joined, registry, runner, monkeypatch
):
    results, sent, _ = _paged_refresh(svc, repos, live, joined, registry, monkeypatch, fail_first=True)
    assert results["a1"]["error"]
    assert all(results[name]["rows"] == [[1]] for name in ("a2", "b", "a3"))
    assert sent.count("search_issues") >= 3


def test_the_longest_learned_entry_starts_first_and_replays_follow_their_leader():
    from uuid import uuid4

    from src.artifacts import entry_timings
    from src.artifacts.certified_input_live import Plan, _order

    tag = uuid4().hex
    entry_timings.record(f"{tag}-long", 10.0)
    entry_timings.record(f"{tag}-short", 1.0)
    walk = frozenset({"walk-a"})
    plans = {
        "a_short": Plan(walk, True, f"{tag}-short", 6.0),
        "a_plus_own": Plan(walk, False, f"{tag}-own", 0.2),
        "cold_one": Plan(frozenset(), False, f"{tag}-one", 0.2),
        "a_long": Plan(walk, True, f"{tag}-long", 0.2),
        "cold_paged": Plan(frozenset({"walk-c"}), True, f"{tag}-paged", 4.0),
        "a_replay": Plan(walk, True, f"{tag}-replay", 0.2),
    }
    names = list(plans)
    order = _order(list(plans.values()), len(plans))
    assert [names[index] for index in order] == [
        "a_long",
        "cold_paged",
        "a_plus_own",
        "cold_one",
        "a_short",
        "a_replay",
    ]
    mixed = _order(list(plans.values()), 3)
    assert [names[index] for index in mixed] == [
        "a_long",
        "cold_paged",
        "cold_one",
        "a_plus_own",
        "a_short",
        "a_replay",
    ]
    pairs = _order(list(plans.values()), 2)
    assert [names[index] for index in pairs][:4] == ["a_long", "cold_one", "cold_paged", "a_plus_own"]


def test_an_access_change_after_the_run_keeps_the_measured_attempt(monkeypatch):
    from types import SimpleNamespace

    from app.coordination.memory import MemoryCoordinationBackend
    from src.artifacts import query_timing

    attempt = "2026-12-01T10:00:00+00:00"
    done = {"rows": [[1]], "error": None, "refreshed_at": attempt, "last_attempt_at": attempt}
    monkeypatch.setattr(certified_input_live, "_cached_one", lambda *a, **k: None)
    monkeypatch.setattr(certified_input_live, "_execute", lambda run, query: (done, ["[1]"], 1.0))
    ticks = iter([0.0, 3.0])
    monkeypatch.setattr(query_timing, "_clock", lambda: next(ticks, 999.0))
    run = certified_input_live.Run(
        live=SimpleNamespace(limits={"query_timeout_s": 5}, cache=MemoryCoordinationBackend()),
        artifact={"id": "a1"},
        manifest=SimpleNamespace(hash="h"),
        viewer={"id": "u1"},
        http_request=None,
        attempt=attempt,
        expires_at="2026-12-02T10:00:00+00:00",
        ttl_s=60,
        enforcement_mode="service",
        watch=SimpleNamespace(proceed=lambda: True, holds=lambda: False),
    )

    entry = certified_input_live._refresh_entry(run, SimpleNamespace(name="q"))

    assert entry["reason"] == "access_changed" and entry["rows"] == []
    assert (entry["result_duration_ms"], entry["last_attempt_duration_ms"], entry["last_attempt_status"]) == (
        None,
        3000,
        "failed",
    )


RAW = {"name": "raw", "sql": "SELECT 1 AS n FROM subs"}


@pytest.mark.parametrize("answer", ["complete", "column_missing", "over_the_byte_cap"])
def test_a_direct_open_shows_what_a_refresh_shows_and_keeps_nothing_for_the_reader(
    live, pub, upstream, runner, cache, limits, review, direct_switch, answer
):
    from src.artifacts import ledger_access
    from tests.artifacts.test_compute import _delta, _ledger_accesses

    if answer == "column_missing":
        upstream.answer = NO_ID
    if answer == "over_the_byte_cap":
        limits["max_result_bytes"] = 60
    live.cache = ledger_access.counted(live.cache, "refresh_viewer")
    before = _ledger_accesses()
    line, meta = _open_directly(live, pub)["big"]
    assert _delta(before, _ledger_accesses()) == {}
    assert not [key for key in cache._kv if key.startswith(certified_input_live.KEY_PREFIX)]
    assert [c["user"] for c in upstream.calls] == ["u2"]
    if answer == "over_the_byte_cap":
        assert line["error"]["code"] == "result_too_large" and "rows" not in line
        assert meta.verification == {"status": "unverified", "reason": "refused"}
        return

    refreshed = _refresh(live, pub)
    assert _delta(before, _ledger_accesses()).get(("certified_input", "write"), 0) > 0
    assert [key for key in cache._kv if key.startswith(certified_input_live.KEY_PREFIX)]
    shown = ("columns", "rows", "row_count", "truncated")
    assert {k: line[k] for k in shown} == {k: refreshed[k] for k in shown}
    assert runner.calls[0]["inputs"]["issues"].rows == runner.calls[1]["inputs"]["issues"].rows
    assert runner.calls[0]["sql"] == runner.calls[1]["sql"] and runner.calls[0]["user"] == VIEWER
    legacy = refreshed["verification"]
    assert meta.verification == {"status": legacy["status"], "reason": legacy["reason"]}
    assert meta.verification["status"] == ("verified" if answer == "complete" else "unverified")
    shown = line["verification"]
    assert list(shown) == list(legacy) and shown["result_id"] is None and "evidence" not in line
    unlike = ("checked_at", "result_id", "data_as_of", "expires_at")
    assert {k: v for k, v in shown.items() if k not in unlike} == {k: v for k, v in legacy.items() if k not in unlike}


@pytest.mark.parametrize(
    ("refusal", "status"),
    [
        ("needs_connection", 403),
        ("grant_denied", 403),
        ("upstream_failed", 502),
        ("definition_changed", 409),
        ("inputs_off", 503),
    ],
)
def test_a_refused_input_refuses_only_its_query_with_the_refresh_reason_and_runs_nothing_for_it(
    svc, repos, live, joined, upstream, runner, switch, review, direct_switch, refusal, status
):
    pub = _artifact(svc, repos, mode="viewer", queries=[dict(RAW), dict(ENTRY)])
    if refusal == "needs_connection":
        upstream.check = PassthroughOutcome(NEEDS_CONNECTION, "credential_missing", "connect", source_id="src-gh")
    if refusal == "grant_denied":
        upstream.check = PassthroughOutcome(FORBIDDEN, "grant_denied", "no grant", source_id="src-gh")
    if refusal == "upstream_failed":
        upstream.answer = BAD
    if refusal == "definition_changed":
        joined["change"](SQL + " AND s.amount > 0", inputs=[_input()])
    if refusal == "inputs_off":
        switch["on"] = False
    lines = _open_directly(live, pub, names=("raw", "big"))
    assert lines["raw"][0]["rows"] == [[1]]
    error = lines["big"][0]["error"]
    assert error["status"] == status and "rows" not in lines["big"][0]
    assert [c["sql"] for c in runner.calls] == [RAW["sql"]]
    assert len(upstream.calls) == (1 if refusal == "upstream_failed" else 0)
    assert lines["big"][1].verification["status"] in {"unverified", "lapsed"}
    if refusal == "needs_connection":
        assert error["connection"] == "github"
    if refusal == "definition_changed":
        assert error["code"] == "certified_query_lapsed"
    if refusal == "inputs_off":
        assert error["code"] == certified_entries.FEATURE_DISABLED
        return
    legacy = live.refresh_viewer(pub, viewer=VIEWER)["results"]["big"]
    assert error.get("reason", error["code"]) == legacy["reason"]
    if refusal == "needs_connection":
        stored = live.snapshot(pub, "big", viewer=VIEWER)["refusal"]
        assert error["refusal"] == stored and stored["source_id"] == "src-gh" and stored["connect_url"]


@pytest.mark.parametrize(
    ("change", "code", "status"),
    [
        ("certified_again", "certification_superseded", 409),
        ("grant_revoked", query_inputs.INPUT_FORBIDDEN, 403),
        ("credential_replaced", "binding_changed", 409),
    ],
)
def test_rows_computed_while_the_inputs_access_or_certification_moved_are_never_sent(
    live, pub, joined, upstream, runner, registry, review, direct_switch, change, code, status
):
    def moved() -> None:
        if change == "certified_again":
            joined["recertify"](SQL + " AND s.amount > 0", inputs=[_input()])
        if change == "grant_revoked":
            upstream.check = PassthroughOutcome(FORBIDDEN, "grant_denied", "no grant", source_id="src-gh")
        if change == "credential_replaced":
            registry.tokens.delete("src-gh", "u2")
            registry.tokens.upsert("src-gh", "u2", "access-new", refresh_token="refresh-new")

    upstream.on_call = moved
    line, meta = _open_directly(live, pub)["big"]
    assert len(runner.calls) == 1 and "rows" not in line
    assert (line["error"].get("reason", line["error"]["code"]), line["error"]["status"]) == (code, status)
    assert meta.verification["status"] != "verified"


def test_a_grant_revoked_while_the_label_is_evaluated_sends_no_rows(
    live, pub, upstream, runner, review, direct_switch, monkeypatch
):
    reads: list = []
    plain_read = live._read_versions

    def read_versions(dependencies):
        reads.append(dependencies)
        if len(reads) == 2:
            upstream.check = PassthroughOutcome(FORBIDDEN, "grant_denied", "no grant", source_id="src-gh")
        return plain_read(dependencies)

    monkeypatch.setattr(live, "_read_versions", read_versions)
    line, meta = _open_directly(live, pub)["big"]
    assert len(reads) == 2 and len(runner.calls) == 1
    assert "rows" not in line and "verification" not in line
    assert (line["error"]["code"], line["error"]["status"]) == (query_inputs.INPUT_FORBIDDEN, 403)
    assert meta.verification == {"status": "unverified", "reason": "refused"}


@pytest.mark.parametrize(("change", "code"), [("table_access", "access_changed"), ("share", "report_changed")])
def test_rows_whose_table_access_or_share_changed_during_the_run_are_never_sent(
    live, pub, repos, access, runner, review, direct_switch, monkeypatch, change, code
):
    plain_run = runner.run

    def run(sql, **kwargs):
        if change == "table_access":
            access.denied.add((VIEWER["id"], "subs_tbl"))
        else:
            repos["pub"].rotate_share_id(pub["id"])
        return plain_run(sql, **kwargs)

    monkeypatch.setattr(runner, "run", run)
    line, _meta = _open_directly(live, pub)["big"]
    assert len(runner.calls) == 1 and "rows" not in line
    assert (line["error"]["code"], line["error"]["status"]) == (code, 409)


def test_admin_reach_removed_during_the_run_is_read_fresh_before_the_rows_are_sent(
    live, pub, runner, review, direct_switch, monkeypatch
):
    from src import refresh_auth_cache

    admins = {VIEWER["id"]}
    primed: list = []

    def admin_reach(user, table_id):
        return refresh_auth_cache.refresh_cached(("admin_reach", user["id"]), lambda: user["id"] in admins)

    plain_run = runner.run

    def run(sql, **kwargs):
        primed.append((refresh_auth_cache._store.get() is not None, live._can_read(VIEWER, "subs_tbl")))
        admins.clear()
        return plain_run(sql, **kwargs)

    monkeypatch.setattr(refresh_auth_cache, "_principal", lambda viewer: str(viewer["id"]))
    monkeypatch.setattr(live, "_table_access", admin_reach)
    monkeypatch.setattr(runner, "run", run)
    line, _meta = _open_directly(live, pub)["big"]
    assert primed == [(True, True)] and "rows" not in line
    assert (line["error"]["code"], line["error"]["status"]) == ("access_changed", 409)


def test_a_reader_who_leaves_while_the_last_input_page_is_fetched_starts_no_sql(
    live, pub, upstream, runner, review, direct_switch
):
    import threading

    left = threading.Event()
    upstream.on_call = left.set
    lines = _open_directly(live, pub, cancel=left)
    assert len(upstream.calls) == 1 and left.is_set()
    assert runner.calls == [] and "rows" not in lines.get("big", ({}, None))[0]


def test_a_hand_made_request_cannot_open_certified_inputs_the_report_does_not_offer_directly(
    live, pub, upstream, runner, review, direct_switch, monkeypatch
):
    monkeypatch.setattr(live, "_reads_passthrough_bigquery", lambda _artifact: True)
    answer = _reader_host_answer(live, pub, {"queries": ["big"], "generation": 3})
    lines = [json.loads(text) for text in answer["body"].splitlines()]
    assert answer["status"] == 200 and lines[0]["name"] == "big"
    assert (lines[0]["error"]["code"], lines[0]["error"]["status"]) == ("direct_unsupported", 409)
    assert "rows" not in lines[0] and upstream.calls == [] and runner.calls == []


def test_inputs_are_fetched_once_per_open_for_every_query_that_reads_them_and_never_shared(
    svc, repos, live, joined, registry, runner, review, direct_switch, monkeypatch
):
    _second_query(joined, tool="search_issues")
    pub = _artifact(svc, repos, mode="viewer", queries=copy.deepcopy(BOTH))
    calls = _tool_calls(registry, monkeypatch)
    lines = _open_directly(live, pub, names=("big", "other"))
    assert lines["big"][0]["rows"] == lines["other"][0]["rows"] == [[1]]
    assert calls.sent == [("search_issues", VIEWER["id"])]
    assert [call["inputs"]["issues"].rows for call in runner.calls] == [((900001,),)] * 2

    _open_directly(live, pub, names=("big", "other"))
    _open_directly(live, pub, viewer=OTHER, names=("big", "other"))
    assert calls.sent == [("search_issues", VIEWER["id"])] * 2 + [("search_issues", OTHER["id"])]


def test_input_fetches_run_under_the_query_slot_the_reader_already_holds_and_one_open_charge(
    svc, repos, live, joined, upstream, runner, review, direct_switch, monkeypatch
):
    from src.artifacts import compute
    from src.artifacts.live_data import _VIEWER_QUERY_SLOTS
    from tests.artifacts.test_compute import _charges

    _second_query(joined)
    pub = _artifact(svc, repos, mode="viewer", queries=copy.deepcopy(BOTH))
    held: list = []

    def nested(_viewer):
        raise AssertionError("a direct open takes no second query slot")

    monkeypatch.setattr(compute, "_viewer_query_concurrency", lambda: (1, 32))
    monkeypatch.setattr(live, "viewer_query_slot", nested)
    upstream.on_call = lambda: held.append(
        (_VIEWER_QUERY_SLOTS._held.get(VIEWER["id"]), _VIEWER_QUERY_SLOTS.total_held())
    )
    lines = _open_directly(live, pub, names=("big", "other"))
    assert lines["big"][0]["rows"] == lines["other"][0]["rows"] == [[1]]
    assert held == [(1, 1), (1, 1)]
    assert _VIEWER_QUERY_SLOTS.total_held() == 0 and compute.admitted() == 0
    assert _charges(repos, pub) == (1, 0)


def test_certified_inputs_open_directly_while_fetches_passthrough_and_view_as_stay_out(
    svc, repos, live, pub, upstream, runner, review, direct_switch, monkeypatch
):
    from app.api.artifacts_reader import _direct_open_offered_for
    from src.artifacts import manifest_cache
    from src.source_access.refusals import SourceAccessRefusal

    assert _direct_open_offered_for(pub, live) is True
    assert live._has_fetches(pub) is True
    fetching = _artifact(svc, repos, mode="viewer", queries=copy.deepcopy(BUNDLE))
    assert _direct_open_offered_for(fetching, live) is False
    with monkeypatch.context() as passthrough:
        passthrough.setattr(live, "_reads_passthrough_bigquery", lambda _artifact: True)
        assert _direct_open_offered_for(pub, live) is False

    with monkeypatch.context() as view_as:
        view_as.setattr("src.source_access.principal.is_view_as", lambda _user: True)
        with pytest.raises(SourceAccessRefusal):
            _open_directly(live, pub)

    monkeypatch.setattr(manifest_cache, "enabled", lambda: False)
    assert _direct_open_offered_for(pub, live) is False
    with pytest.raises(ArtifactError) as off:
        _open_directly(live, pub)
    assert (off.value.code, off.value.status) == ("direct_unavailable", 404)
    assert upstream.calls == [] and runner.calls == []


def _behind_a_pending_head(svc, repos, pub, monkeypatch) -> tuple[dict, dict]:
    svc.submit_version(
        actor={"id": "u1"},
        artifact_id=pub["id"],
        content={"html": "<p>pending</p>"},
        note=None,
        base_version=pub["head_version"],
        title=None,
        design_system_ref=None,
        queries=[dict(ENTRY)],
    )
    head = repos["pub"].get(pub["id"])
    readers = {"see": pub["head_version"]}
    monkeypatch.setattr(
        "src.artifacts.code_review.reader_view",
        lambda artifact, repo=None: {**artifact, "head_version": readers["see"]},
    )
    return head, readers


def _read_as_agent(live, head) -> dict:
    from types import SimpleNamespace

    from src.artifacts import agent_access
    from src.artifacts.compute import HttpOrigin

    request = SimpleNamespace(state=SimpleNamespace(token_payload={}, chat_session_id=None))
    return agent_access.read_query(
        head,
        "big",
        level="read",
        viewer=VIEWER,
        policy=agent_access.FRESH_WHEN_ENABLED,
        origin=HttpOrigin(request),
        live=live,
    )


def _open_served(live, head, served_version) -> dict:
    from types import SimpleNamespace

    from app.artifacts.reader_auth import DataContext
    from src.artifacts import compute

    served = {**head, "head_version": served_version}
    verified = DataContext(
        artifact=served,
        user=VIEWER,
        level="read",
        claims={"ver": served_version, "bnd": {"sb": "cookie"}},
        current_version=head["head_version"],
    )
    request = SimpleNamespace(state=SimpleNamespace(token_payload={}, chat_session_id=None))
    context = compute.ComputeContext.for_reader(verified, request)
    return compute.ArtifactCompute(live).compute_one(context, "big", purpose="open").answer


def _ask_in_chat(live, head, served_version, monkeypatch) -> dict:
    from types import SimpleNamespace

    from src.artifacts import agent_access
    from src.artifacts.compute import SessionOrigin

    monkeypatch.setattr(
        "src.source_access.session_origin._get_session",
        lambda session_id: SimpleNamespace(origin="session", surface=SimpleNamespace(value="web"), agent_id=None),
    )
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, artifact: "read")
    computed = agent_access.chat_query(
        head,
        "big",
        level="read",
        viewer=VIEWER,
        reader=VIEWER,
        origin=SessionOrigin("chat-1"),
        live=live,
        hold_version=served_version,
    )
    assert computed is not None
    return computed[1].answer


def test_an_approved_version_behind_a_pending_head_delivers_its_certified_input_rows(
    live, pub, svc, repos, upstream, runner, review, direct_switch, monkeypatch
):
    head, _readers = _behind_a_pending_head(svc, repos, pub, monkeypatch)
    agent = _read_as_agent(live, head)
    assert agent["error"] is None and agent["rows"]
    line = _open_served(live, head, pub["head_version"])
    assert "error" not in line and line["rows"]
    chat = _ask_in_chat(live, head, pub["head_version"], monkeypatch)
    assert "error" not in chat and chat["rows"] == line["rows"]


def test_a_served_version_that_moves_while_a_certified_input_query_runs_is_refused(
    live, pub, svc, repos, upstream, runner, review, direct_switch, monkeypatch
):
    head, readers = _behind_a_pending_head(svc, repos, pub, monkeypatch)
    plain_run = runner.run

    def run(sql, **kwargs):
        readers["see"] = head["head_version"]
        return plain_run(sql, **kwargs)

    monkeypatch.setattr(runner, "run", run)
    agent = _read_as_agent(live, head)
    assert agent["rows"] == [] and agent["error"]
    readers["see"] = pub["head_version"]
    line = _open_served(live, head, pub["head_version"])
    assert line["error"]["code"] == "report_changed" and "rows" not in line
    readers["see"] = pub["head_version"]
    chat = _ask_in_chat(live, head, pub["head_version"], monkeypatch)
    assert chat["error"]["code"] == "report_changed" and "rows" not in chat
