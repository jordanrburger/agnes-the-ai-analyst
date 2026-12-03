# ruff: noqa: F811
from __future__ import annotations

import hashlib
import json
import threading

import pytest

from src.artifacts.errors import ArtifactError
from src.source_access.refusals import SourceAccessRefusal
from tests.artifacts.test_filtered_runs import direct_switch  # noqa: F401
from tests.artifacts.test_live_data import (  # noqa: F401
    VIEWER,
    _artifact,
    access,
    audience,
    cache,
    limits,
    live,
    repos,
    runner,
    store,
    svc,
)

HOLD = {"state": "pending", "error": "code_review_pending", "message": "after the check"}


@pytest.fixture
def review(monkeypatch) -> dict:
    from src.artifacts import code_review

    state: dict = {"hold": None, "versions": []}

    def hold(artifact, number, repo=None):
        state["versions"].append(number)
        return state["hold"]

    monkeypatch.setattr(code_review, "request_current_review", lambda artifact, version: None)
    monkeypatch.setattr(code_review, "viewer_hold", hold)
    return state


def _context(pub, *, user=VIEWER, claims=None, session=None, level="read"):
    from src.artifacts.compute import ComputeContext, SessionOrigin

    return ComputeContext(
        artifact=pub,
        user=user,
        level=level,
        claims=claims if claims is not None else {"ver": pub.get("head_version"), "bnd": {"sb": "cookie"}},
        current_version=pub.get("head_version"),
        origin=SessionOrigin(chat_session_id=session),
    )


def _charges(repos, pub) -> tuple[int, int]:
    from datetime import UTC, datetime

    day = datetime.now(UTC).strftime("%Y-%m-%d")
    read = repos["pub"].read_counter
    return read("direct_opens", f"{pub['id']}:u2", day), read("direct_variants", f"{pub['id']}:u2", day)


def _ledger_accesses() -> dict[tuple[str, str], float]:
    from app.observability.metrics import REGISTRY

    found: dict[tuple[str, str], float] = {}
    for metric in REGISTRY.collect():
        if metric.name != "agnes_artifact_viewer_ledger_accesses":
            continue
        for sample in metric.samples:
            if sample.name.endswith("_total"):
                key = (sample.labels["consumer"], sample.labels["op"])
                found[key] = found.get(key, 0.0) + sample.value
    return found


def _delta(before: dict, after: dict) -> dict:
    return {key: after[key] - before.get(key, 0.0) for key in after if after[key] - before.get(key, 0.0)}


def test_the_core_answers_one_query_with_the_wire_line_and_keeps_its_definition_apart(
    svc, repos, live, runner, review, direct_switch
):
    from src.artifacts import compute
    from src.artifacts.live_data import _VIEWER_QUERY_SLOTS

    pub = _artifact(svc, repos, mode="viewer")
    result = compute.ArtifactCompute(live).compute_one(_context(pub), "revenue", purpose="check")
    assert set(result.answer) == {
        "name",
        "generation",
        "columns",
        "row_count",
        "truncated",
        "refreshed_at",
        "ms",
        "rows",
    }
    assert (result.answer["name"], result.answer["rows"]) == ("revenue", [[1]])
    assert [call["user"] for call in runner.calls] == [VIEWER]
    meta = result.meta
    assert (meta.purpose, meta.lane, meta.computed_at) == ("check", "interactive", result.answer["refreshed_at"])
    assert meta.definition == {
        "artifact_id": pub["id"],
        "version": pub["head_version"],
        "query": "revenue",
        "variant": None,
        "sql_sha256": hashlib.sha256(runner.calls[0]["sql"].encode("utf-8")).hexdigest(),
        "certified": None,
    }
    assert meta.verification == {"status": "unverified", "reason": "not_certified"}
    assert {"slot_ms", "run_ms"} <= set(meta.timing)
    assert compute.admitted() == 0 and _VIEWER_QUERY_SLOTS.total_held() == 0
    assert _charges(repos, pub) == (1, 0)


@pytest.mark.parametrize(
    "case",
    ["held", "render_token", "switch_off", "no_reader", "no_access", "view_as", "agent_session", "over_budget", "busy"],
)
def test_every_gate_holds_when_the_core_is_called_directly(
    svc, repos, live, runner, limits, review, direct_switch, monkeypatch, case
):
    from app.artifacts.reader_auth import _marked_view_as
    from app.artifacts.viewer_refresh_runs import MAX_ACTIVE_PER_READER
    from src.artifacts import compute

    pub = _artifact(svc, repos, mode="viewer")
    context = _context(pub)
    expected = {
        "held": (409, "code_review_pending"),
        "render_token": (404, "direct_unavailable"),
        "switch_off": (404, "direct_unavailable"),
        "no_reader": (404, "direct_unavailable"),
        "no_access": (404, "not_found"),
        "view_as": (403, "principal_unresolvable"),
        "agent_session": (403, "principal_unresolvable"),
        "over_budget": (429, "direct_open_quota_exhausted"),
        "busy": (429, "direct_open_busy"),
    }[case]
    held: list[str] = []
    if case == "held":
        review["hold"] = HOLD
    if case == "render_token":
        context = _context(pub, claims={"ver": pub["head_version"], "bnd": {"sb": "render"}})
    if case == "switch_off":
        monkeypatch.setattr("src.artifacts.manifest_cache.enabled", lambda: False)
    if case == "no_reader":
        context = _context(pub, user=None)
    if case == "no_access":
        context = _context(pub, level="none")
    if case in ("view_as", "agent_session"):
        monkeypatch.setattr(live, "_has_fetches", lambda artifact: True)
    if case == "view_as":
        context = _context(pub, user=_marked_view_as(dict(VIEWER)))
    if case == "agent_session":
        monkeypatch.setattr("src.source_access.session_origin._get_session", lambda session_id: None)
        context = _context(pub, session="chat-session-1")
    if case == "over_budget":
        limits["max_refreshes_per_day"] = 1
        compute.ArtifactCompute(live).compute_one(context, "revenue", purpose="open")
        runner.calls.clear()
    if case == "busy":
        held = [compute.admit("u2") for _ in range(MAX_ACTIVE_PER_READER)]
    before = _charges(repos, pub)
    try:
        with pytest.raises((ArtifactError, SourceAccessRefusal)) as refused:
            compute.ArtifactCompute(live).compute_one(context, "revenue", purpose="agent")
    finally:
        for admission in held:
            compute.release(admission)
    exc = refused.value
    status, code = (exc.status, exc.code) if isinstance(exc, ArtifactError) else (exc.status_code, exc.reason)
    assert (status, code) == expected
    assert runner.calls == [] and _charges(repos, pub) == before and compute.admitted() == 0


def test_the_core_refuses_a_caller_that_does_not_say_who_and_where_it_is(svc, repos, live, review, direct_switch):
    from src.artifacts import compute

    pub = _artifact(svc, repos, mode="viewer")
    core = compute.ArtifactCompute(live)
    no_request = compute.ComputeContext(
        artifact=pub,
        user=VIEWER,
        level="read",
        claims={"ver": pub["head_version"]},
        current_version=pub["head_version"],
        origin=compute.HttpOrigin(None),
    )
    with pytest.raises(ValueError):
        core.compute_one(no_request, "revenue", purpose="open")
    with pytest.raises(ValueError):
        core.compute_one(_context(pub), "revenue", purpose="anything")
    with pytest.raises(ValueError):
        core.compute_one(_context(pub), "revenue", purpose="pin", lane="background")
    assert compute.admitted() == 0


def test_a_consumer_whose_hand_over_fails_cancels_the_run_and_frees_everything(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from src.artifacts import compute
    from src.artifacts.live_data import _VIEWER_QUERY_SLOTS
    from tests.artifacts.test_live_data import _viewer_query_limits

    _viewer_query_limits(monkeypatch, viewer_query_concurrency_per_reader=1)
    queries = [{"name": f"q{i}", "sql": f"SELECT {i} AS n FROM orders"} for i in range(4)]
    pub = _artifact(svc, repos, mode="viewer", queries=queries)
    handed: list = []

    def broken(item) -> None:
        handed.append(item)
        raise RuntimeError("the consumer went away")

    run = compute.ArtifactCompute(live).compute(
        _context(pub), [q["name"] for q in queries], generation=1, purpose="open", emit=broken
    )
    run.start()
    run.producer.join(30)
    assert not run.producer.is_alive() and run.cancelled.is_set()
    assert len(runner.calls) < len(queries)
    assert compute.admitted() == 0 and _VIEWER_QUERY_SLOTS.total_held() == 0


def test_a_direct_open_reads_and_writes_no_per_reader_key_while_a_refresh_does(
    svc, repos, live, runner, review, direct_switch
):
    from src.artifacts import compute, ledger_access

    live.cache = ledger_access.counted(live.cache, "refresh_viewer")
    pub = _artifact(svc, repos, mode="viewer")
    before = _ledger_accesses()
    live.refresh_viewer(pub, viewer=VIEWER)
    refreshed = _delta(before, _ledger_accesses())
    assert refreshed.get(("refresh_viewer", "read"), 0) > 0 and refreshed.get(("refresh_viewer", "write"), 0) > 0
    assert set(refreshed) <= {("refresh_viewer", "read"), ("refresh_viewer", "write")}

    ledger_access.attribute(live, "reader_snapshot")
    before = _ledger_accesses()
    lines: list = []
    core = compute.ArtifactCompute(live)

    def collect(item) -> None:
        run.taken(item)
        if item is compute.END:
            run.close("done")
        else:
            lines.append(json.loads(item.wire))

    run = core.compute(_context(pub), ["revenue", "regions"], generation=2, purpose="open", emit=collect)
    run.start()
    run.producer.join(30)
    assert sorted(line["name"] for line in lines) == ["regions", "revenue"]
    assert _delta(before, _ledger_accesses()) == {}


def test_ledger_accesses_count_every_attempt_by_the_innermost_consumer_across_threads():
    from app.coordination.memory import MemoryCoordinationBackend
    from src.artifacts import ledger_access

    class Failing(MemoryCoordinationBackend):
        def kv_set(self, key, value, *, ttl_s):
            raise RuntimeError("store down")

    counted = ledger_access.counted(Failing(), "home_pins")
    before = _ledger_accesses()
    assert counted.kv_get("artvr-ledger:a:u") is None
    with pytest.raises(RuntimeError):
        counted.kv_set("artdata:a:u:g0", "{}", ttl_s=10)
    counted.kv_get("artfr:not-per-reader")
    with ledger_access.attributed("certified_input"):
        counted.kv_get_many(["artcert:a:u:x", "artcert:a:u:y"])
    worker = threading.Thread(target=lambda: counted.kv_delete("artfetch:a:u:g0"))
    worker.start()
    worker.join(10)
    assert _delta(before, _ledger_accesses()) == {
        ("home_pins", "read"): 1.0,
        ("home_pins", "write"): 2.0,
        ("certified_input", "read"): 2.0,
    }
