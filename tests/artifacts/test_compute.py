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


def _request(session=None):
    from types import SimpleNamespace

    return SimpleNamespace(state=SimpleNamespace(token_payload={}, chat_session_id=session))


def _context(pub, *, user=VIEWER, claims=None, session=None, level="read"):
    from app.artifacts.reader_auth import DataContext
    from src.artifacts.compute import ComputeContext

    verified = DataContext(
        artifact=pub,
        user=user,
        level=level,
        claims=claims if claims is not None else {"ver": pub.get("head_version"), "bnd": {"sb": "cookie"}},
        current_version=pub.get("head_version"),
    )
    return ComputeContext.for_reader(verified, _request(session))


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
    assert {"admission_ms", "queue_ms", "buffer_ms", "slot_ms", "run_ms"} <= set(meta.timing)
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


def test_the_core_refuses_a_caller_that_does_not_say_who_and_where_it_is(
    svc, repos, live, runner, review, direct_switch
):
    from types import SimpleNamespace

    from src.artifacts import compute

    pub = _artifact(svc, repos, mode="viewer")
    core = compute.ArtifactCompute(live)
    for missing in (lambda: compute.HttpOrigin(None), lambda: compute.SessionOrigin(None)):
        with pytest.raises(ValueError):
            missing()
    with pytest.raises(ValueError):
        compute.SessionOrigin("")
    with pytest.raises(TypeError):
        compute.PersonOrigin(user_id="u2")
    forged = SimpleNamespace(artifact=pub, user=VIEWER, level="owner", claims={"ver": 1}, current_version=1)
    with pytest.raises(TypeError):
        compute.ComputeContext.for_reader(forged, _request())
    with pytest.raises(TypeError):
        compute.ComputeContext(
            artifact=pub,
            user=VIEWER,
            level="owner",
            claims={},
            current_version=1,
            origin=compute.SessionOrigin("s"),
        )
    with pytest.raises(ValueError):
        core.compute_one(_context(pub), "revenue", purpose="anything")
    with pytest.raises(ValueError):
        core.compute_one(_context(pub), "revenue", purpose="pin", lane="background")
    assert compute.admitted() == 0 and runner.calls == []


def test_an_in_process_caller_gets_its_access_checked_by_the_core(svc, repos, live, runner, review, direct_switch):
    from src.artifacts import compute

    pub = _artifact(svc, repos, mode="viewer")
    unreadable = {**pub, "import_state": "importing"}
    context = compute.ComputeContext.in_process(unreadable, VIEWER, origin=compute.PersonOrigin.for_user(VIEWER))
    assert context.level is None
    with pytest.raises(ArtifactError) as refused:
        compute.ArtifactCompute(live).compute_one(context, "revenue", purpose="agent")
    assert (refused.value.status, refused.value.code) == (404, "not_found")
    assert runner.calls == [] and compute.admitted() == 0


def test_no_principal_reads_as_a_person_whatever_origin_it_states(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from app.auth.session_principal import AgentPrincipal
    from src.artifacts import compute

    pub = _artifact(svc, repos, mode="viewer")
    agent = AgentPrincipal(
        session_id="sess-agent", agent_id="ag", owner_user_id="u2", owner_email="b@example.com", intersection={}
    )
    consulted: list = []

    def session(session_id):
        consulted.append(session_id)

    monkeypatch.setattr(live, "_has_fetches", lambda artifact: True)
    monkeypatch.setattr("src.source_access.session_origin._get_session", session)
    core = compute.ArtifactCompute(live)
    with pytest.raises(TypeError):
        compute.PersonOrigin.for_user(agent)
    with pytest.raises(TypeError):
        compute.PersonOrigin.for_user((VIEWER, "co-session"))
    with pytest.raises(SourceAccessRefusal) as over_http:
        core.compute_one(_context(pub, user=agent), "revenue", purpose="agent")
    assert over_http.value.reason == "principal_unresolvable"
    in_session = compute.ComputeContext.in_process(pub, agent, origin=compute.SessionOrigin("a-person-session"))
    with pytest.raises(SourceAccessRefusal):
        core._compute_session_rule(in_session)
    other = compute.ComputeContext.in_process(
        pub, VIEWER, origin=compute.PersonOrigin.for_user({"id": "someone-else", "email": "s@example.com"})
    )
    with pytest.raises(SourceAccessRefusal):
        core._compute_session_rule(other)
    assert consulted == ["sess-agent", "sess-agent"]
    assert runner.calls == [] and compute.admitted() == 0


def test_a_request_admitted_before_the_switch_turns_off_still_runs(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from src.artifacts import compute

    pub = _artifact(svc, repos, mode="viewer")
    core = compute.ArtifactCompute(live)
    context = _context(pub)
    available = core.refuse_unavailable(context)
    monkeypatch.setattr("src.artifacts.manifest_cache.enabled", lambda: False)
    lines: list = []

    def collect(item) -> None:
        run.taken(item)
        if item is compute.END:
            run.close("done")
        else:
            lines.append(json.loads(item.wire))

    run = core.compute(context, ["revenue"], generation=1, purpose="open", emit=collect, available=available)
    run.start()
    run.producer.join(30)
    assert [line["rows"] for line in lines] == [[[1]]]
    with pytest.raises(ArtifactError) as refused:
        core.compute(context, ["revenue"], generation=1, purpose="open", emit=collect)
    assert refused.value.code == "direct_unavailable" and compute.admitted() == 0


def test_an_availability_decision_is_spent_once_and_never_spares_an_in_process_access_check(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from src.artifacts import compute

    pub = _artifact(svc, repos, mode="viewer")
    core = compute.ArtifactCompute(live)

    def run_once(context, available):
        run = core.compute(context, ["revenue"], generation=1, purpose="open", emit=collect, available=available)
        runs.append(run)
        run.start()
        run.producer.join(30)

    def collect(item) -> None:
        run = runs[-1]
        run.taken(item)
        if item is compute.END:
            run.close("done")

    runs: list = []
    owner = {"id": pub["owner_user_id"], "email": "a@example.com"}
    in_process = compute.ComputeContext.in_process(dict(pub), owner, origin=compute.PersonOrigin.for_user(owner))
    spared = core.refuse_unavailable(in_process)
    in_process.artifact["import_state"] = "importing"
    with pytest.raises(ArtifactError) as unreadable:
        run_once(in_process, spared)
    assert (unreadable.value.status, unreadable.value.code) == (404, "not_found")

    http = _context(pub)
    available = core.refuse_unavailable(http)
    monkeypatch.setattr("src.artifacts.manifest_cache.enabled", lambda: False)
    with pytest.raises(ArtifactError) as foreign:
        run_once(_context(pub), available)
    assert foreign.value.code == "direct_unavailable"
    run_once(http, available)
    with pytest.raises(ArtifactError) as spent:
        run_once(http, available)
    assert spent.value.code == "direct_unavailable"
    assert len(runner.calls) == 1 and compute.admitted() == 0


def test_a_definition_that_cannot_be_kept_still_answers_and_frees_its_slot(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from src.artifacts import compute
    from src.artifacts.live_data import _VIEWER_QUERY_SLOTS

    def broken(*args, **kwargs):
        raise RuntimeError("no definition")

    monkeypatch.setattr(compute, "_meta", broken)
    pub = _artifact(svc, repos, mode="viewer")
    result = compute.ArtifactCompute(live).compute_one(_context(pub), "revenue", purpose="open")
    assert result.answer["rows"] == [[1]]
    assert result.meta.verification == {"status": "unverified", "reason": "no_definition"}
    assert compute.admitted() == 0 and _VIEWER_QUERY_SLOTS.total_held() == 0


@pytest.mark.parametrize("consumer", ["chat_grounding", "render_trace"])
def test_a_number_trace_and_its_filtered_runs_count_under_the_callers_consumer(monkeypatch, consumer):
    from types import SimpleNamespace

    from src.artifacts import ledger_access, number_trace
    from src.artifacts.filtered_runs import filtered_runs

    built: list = []

    def service():
        built.append(SimpleNamespace(cache=ledger_access.counted(SimpleNamespace())))
        return built[-1]

    monkeypatch.setattr("src.artifacts.live_data.live_data_service", service)
    assert number_trace.resolve({"id": "a1", "data_mode": "viewer"}, [], VIEWER, consumer=consumer) == []
    assert filtered_runs(consumer).live.cache.consumer == consumer
    assert [live.cache.consumer for live in built] == [consumer, consumer]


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
