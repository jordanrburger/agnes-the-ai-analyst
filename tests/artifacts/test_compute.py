# ruff: noqa: F811
from __future__ import annotations

import hashlib
import json
import threading

import pytest

from src.artifacts.errors import ArtifactError
from src.source_access.refusals import SourceAccessRefusal
from tests.artifacts.test_filtered_runs import _forbid_ledger, direct_switch  # noqa: F401
from tests.artifacts.test_live_data import (  # noqa: F401
    QUERIES,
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

    def hold(artifact, number, repo=None, schedule=True):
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
    assert meta.verification == {"status": "unverified", "reason": "sql_entry"}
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


def _leave_after_admission(monkeypatch) -> threading.Event:
    from src.artifacts import compute

    cancel = threading.Event()
    charge = compute.ArtifactCompute._compute_charge
    left = {"once": False}

    def charged_then_left(self, *args, **kwargs):
        charge(self, *args, **kwargs)
        if not left["once"]:
            left["once"] = True
            cancel.set()

    monkeypatch.setattr(compute.ArtifactCompute, "_compute_charge", charged_then_left)
    return cancel


def _agent_read(live, pub, name="revenue", *, user=VIEWER, level="read", request=None, cancel=None):
    from src.artifacts import agent_access
    from src.artifacts.compute import HttpOrigin

    request = request if request is not None else _request()
    return agent_access.read_query(
        pub,
        name,
        level=level,
        viewer=user,
        policy=agent_access.FRESH_WHEN_ENABLED,
        origin=HttpOrigin(request),
        http_request=request,
        live=live,
        cancel=cancel,
    )


def test_an_agent_read_computes_fresh_for_the_caller_and_answers_the_query_result_shape(
    svc, repos, live, runner, review, direct_switch
):
    from app.api.artifacts_models import ArtifactQueryResult
    from src.artifacts import compute

    pub = _artifact(svc, repos, mode="viewer")
    result = _agent_read(live, pub)
    ArtifactQueryResult.model_validate(result)
    assert (result["rows"], result["columns"], result["row_count"], result["truncated"]) == ([[1]], ["n"], 1, False)
    assert result["mode"] == "viewer" and result["error"] is None and result["description"] == "money"
    assert result["refreshed_at"] and result["as_of"] == result["refreshed_at"]
    assert (result["verification"]["status"], result["verification"]["reason"]) == ("unverified", "sql_entry")
    assert result["last_attempt_status"] == "succeeded" and result["result_duration_ms"] is not None
    assert not {"stale_seconds", "due", "stale", "attempt", "verification_detail"} & result.keys()
    assert [call["user"] for call in runner.calls] == [VIEWER]
    assert _charges(repos, pub) == (1, 0) and compute.admitted() == 0


@pytest.mark.parametrize("kind", ["AgentPrincipal", "ChannelAnswerPrincipal", "DataAppViewerPrincipal"])
def test_r2_a_restricted_principal_on_a_viewer_artifact_is_refused_before_anything_runs(
    svc, repos, live, runner, review, direct_switch, kind
):
    from app.auth import session_principal
    from src.artifacts import compute

    cls = getattr(session_principal, kind)
    principal = cls.__new__(cls)
    pub = _artifact(svc, repos, mode="viewer")
    with pytest.raises(ArtifactError) as refused:
        _agent_read(live, pub, user=principal)
    assert (refused.value.status, refused.value.code) == (403, "principal_not_supported")
    assert runner.calls == [] and _charges(repos, pub) == (0, 0) and compute.admitted() == 0


def test_r2_a_personal_token_reads_as_its_person_while_the_factory_refuses_a_principal(
    svc, repos, live, runner, review, direct_switch
):
    from app.auth.session_principal import AgentPrincipal
    from src.artifacts import compute

    pub = _artifact(svc, repos, mode="viewer")
    request = _request()
    request.state.token_payload = {"typ": "pat", "sub": "u2"}
    assert _agent_read(live, pub, request=request)["rows"] == [[1]]
    with pytest.raises(ArtifactError) as refused:
        compute.ComputeContext.for_agent(pub, AgentPrincipal.__new__(AgentPrincipal), level="read", request=request)
    assert refused.value.code == "principal_not_supported"
    with pytest.raises(TypeError):
        compute.ComputeContext.for_agent(pub, VIEWER, level=None, request=request)
    assert _charges(repos, pub) == (1, 0)


def test_a_view_as_agent_read_meets_the_cores_person_session_rule_before_any_charge(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from app.artifacts.reader_auth import _marked_view_as
    from src.artifacts import compute

    pub = _artifact(svc, repos, mode="viewer")
    monkeypatch.setattr(live, "_has_fetches", lambda artifact: True)
    with pytest.raises(SourceAccessRefusal) as refused:
        _agent_read(live, pub, user=_marked_view_as(dict(VIEWER)))
    assert refused.value.reason == "principal_unresolvable"
    assert runner.calls == [] and _charges(repos, pub) == (0, 0) and compute.admitted() == 0


def test_r3_an_agent_read_runs_the_served_versions_definition_and_a_hold_refuses_before_any_charge(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from src.artifacts import compute

    pub = _artifact(svc, repos, mode="viewer")
    svc.submit_version(
        actor={"id": "u1"},
        artifact_id=pub["id"],
        content={"html": "<p>b</p>"},
        note=None,
        base_version=1,
        title=None,
        design_system_ref=None,
        queries=[{"name": "revenue", "sql": "SELECT 9 AS n FROM orders"}],
    )
    pub = repos["pub"].get(pub["id"])
    assert pub["head_version"] == 2
    monkeypatch.setattr(
        "src.artifacts.code_review.reader_view", lambda artifact, repo=None: {**artifact, "head_version": 1}
    )
    _agent_read(live, pub)
    assert [call["sql"] for call in runner.calls] == ["SELECT 1 AS n FROM orders"]
    assert review["versions"] == [1]
    review["hold"] = HOLD
    runner.calls.clear()
    with pytest.raises(ArtifactError) as held:
        _agent_read(live, pub)
    assert (held.value.status, held.value.code) == (409, "code_review_pending")
    assert runner.calls == [] and _charges(repos, pub) == (1, 0) and compute.admitted() == 0


def test_r5_a_fresh_read_needs_a_stated_origin_and_a_chat_session_keeps_the_person_session_rule(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from src.artifacts import agent_access, compute

    pub = _artifact(svc, repos, mode="viewer")
    for origin in (None, {"id": "u2"}, "u2"):
        with pytest.raises(TypeError):
            agent_access.read_query(
                pub, "revenue", level="read", viewer=VIEWER, policy=agent_access.FRESH_WHEN_ENABLED, origin=origin
            )
    with pytest.raises(ValueError):
        agent_access.read_query(pub, "revenue", level="read", viewer=VIEWER, policy="compute")
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repos["pub"])
    monkeypatch.setattr(live, "_has_fetches", lambda artifact: True)
    monkeypatch.setattr("src.source_access.session_origin._get_session", lambda session_id: None)
    with pytest.raises(SourceAccessRefusal) as over_http:
        _agent_read(live, pub, request=_request(session="chat-session-1"))
    with pytest.raises(SourceAccessRefusal) as in_session:
        agent_access.read_query(
            pub,
            "revenue",
            level="read",
            viewer=VIEWER,
            policy=agent_access.FRESH_WHEN_ENABLED,
            origin=compute.SessionOrigin("chat-session-1"),
            live=live,
        )
    assert over_http.value.reason == in_session.value.reason == "principal_unresolvable"
    assert runner.calls == [] and _charges(repos, pub) == (0, 0) and compute.admitted() == 0


def test_r6_home_pins_and_chat_grounding_keep_the_kept_result_and_a_pin_never_computes(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from types import SimpleNamespace

    from app.api import home_pins
    from app.chat import artifact_selection_rich as rich

    pub = _artifact(svc, repos, mode="viewer")
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: live)
    monkeypatch.setattr("app.api.home_pins.artifacts_repo", lambda: repos["pub"])
    monkeypatch.setattr("app.artifacts.access.agent_read_level", lambda user, artifact, ref: "read")
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, artifact: "read")
    pin = SimpleNamespace(kind="artifact", artifact_id=pub["id"], query_name="revenue")
    assert home_pins._last_value(dict(VIEWER), pin, _request()) is None
    assert runner.calls == [] and _charges(repos, pub) == (0, 0)
    live.refresh_viewer(pub, viewer=VIEWER)
    runs = len(runner.calls)
    shown = home_pins._last_value(dict(VIEWER), pin, _request())
    assert shown is not None and shown.rows == [[1]]
    selection = rich.parse_rich_selection({"kind": "pick", "text": "n", "query": "revenue"})
    target = SimpleNamespace(artifact_id=pub["id"], version=1)
    resolved, dropped = rich._resolve_queries(dict(VIEWER), pub, target, selection)
    assert [d.name for d in resolved] == ["revenue"] and dropped == []
    assert len(runner.calls) == runs and _charges(repos, pub) == (0, 0)


@pytest.mark.parametrize(
    "case",
    ["busy", "quota", "cancelled", "slots", "held", "principal", "failed", "row_cap", "byte_cap", "unknown"],
)
def test_r8_each_failure_of_a_fresh_agent_read_answers_its_own_way(
    svc, repos, live, runner, limits, review, direct_switch, monkeypatch, case
):
    from app.artifacts.viewer_refresh_runs import MAX_ACTIVE_PER_READER
    from src.artifacts import compute, row_cap
    from src.artifacts.live_data import _ViewerQueryBusy
    from tests.artifacts.test_live_data import FakeResult

    pub = _artifact(svc, repos, mode="viewer")
    held: list[str] = []
    user = VIEWER
    name = "revenue"
    cancel = None
    if case == "busy":
        held = [compute.admit("u2") for _ in range(MAX_ACTIVE_PER_READER)]
    if case == "quota":
        limits["max_refreshes_per_day"] = 1
        _agent_read(live, pub)
    if case == "cancelled":
        cancel = _leave_after_admission(monkeypatch)
    if case == "slots":

        def busy(*args, **kwargs):
            raise _ViewerQueryBusy(4, 60)

        monkeypatch.setattr(compute._VIEWER_QUERY_SLOTS, "hold", busy)
    if case == "held":
        review["hold"] = HOLD
    if case == "principal":
        from app.auth.session_principal import AgentPrincipal

        user = AgentPrincipal.__new__(AgentPrincipal)
    if case == "failed":
        runner.results["SELECT 1 AS n FROM orders"] = RuntimeError("warehouse down")
    if case == "row_cap":
        runner.results["SELECT 1 AS n FROM orders"] = row_cap.exceeded("revenue", 10)
    if case == "byte_cap":
        runner.default = FakeResult(rows=[["x" * 400]] * 10)
        limits["max_result_bytes"] = 100
    if case == "unknown":
        name = "nope"
    try:
        if case == "failed":
            answered = _agent_read(live, pub)
            assert answered["error"] and answered["rows"] == [] and answered["refreshed_at"] is None
            assert answered["last_attempt_status"] == "failed" and answered["result_duration_ms"] is None
            assert answered["verification"]["status"] == "unverified" and "as_of" not in answered
            return
        with pytest.raises((ArtifactError, SourceAccessRefusal)) as refused:
            _agent_read(live, pub, name, user=user, cancel=cancel)
    finally:
        for admission in held:
            compute.release(admission)
    exc = refused.value
    status, code = (exc.status, exc.code) if isinstance(exc, ArtifactError) else (exc.status_code, exc.reason)
    assert (status, code) == {
        "busy": (429, "direct_open_busy"),
        "quota": (429, "direct_open_quota_exhausted"),
        "cancelled": (409, "compute_cancelled"),
        "slots": (503, "query_slots_busy"),
        "held": (409, "code_review_pending"),
        "principal": (403, "principal_not_supported"),
        "row_cap": (422, "row_cap_exceeded"),
        "byte_cap": (413, "result_too_large"),
        "unknown": (404, "no_such_query"),
    }[case]
    if case == "quota":
        assert "tomorrow" in (exc.hint or "")
    assert compute.admitted() == 0 and compute._VIEWER_QUERY_SLOTS.total_held() == 0


def test_r9_fifty_agent_reads_spend_fifty_opens_then_the_quota_answers_apart_from_busy(
    svc, repos, live, runner, limits, review, direct_switch
):
    from app.artifacts.viewer_refresh_runs import MAX_ACTIVE_PER_READER
    from src.artifacts import compute

    limits["max_refreshes_per_day"] = 50
    pub = _artifact(svc, repos, mode="viewer")
    for _ in range(50):
        assert _agent_read(live, pub)["rows"] == [[1]]
    assert _charges(repos, pub) == (50, 0) and len(runner.calls) == 50
    with pytest.raises(ArtifactError) as quota:
        _agent_read(live, pub)
    held = [compute.admit("u2") for _ in range(MAX_ACTIVE_PER_READER)]
    try:
        with pytest.raises(ArtifactError) as busy:
            _agent_read(live, pub)
    finally:
        for admission in held:
            compute.release(admission)
    assert (quota.value.status, quota.value.code) == (429, "direct_open_quota_exhausted")
    assert quota.value.hint and "tomorrow" in quota.value.hint
    assert (busy.value.status, busy.value.code) == (429, "direct_open_busy")
    assert len(runner.calls) == 50 and compute.admitted() == 0


def test_r9_concurrent_agent_reads_of_one_reader_share_its_admissions_and_slots(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from app.artifacts.viewer_refresh_runs import MAX_ACTIVE_PER_READER
    from src.artifacts import compute
    from src.artifacts.live_data import _VIEWER_QUERY_SLOTS

    pub = _artifact(svc, repos, mode="viewer")
    gate = threading.Event()
    running = threading.Semaphore(0)
    plain_run = runner.run

    def run(sql, **kwargs):
        running.release()
        gate.wait(30)
        return plain_run(sql, **kwargs)

    monkeypatch.setattr(runner, "run", run)
    outcomes: list = []

    def read() -> None:
        try:
            outcomes.append(_agent_read(live, pub)["rows"])
        except ArtifactError as exc:
            outcomes.append(exc.code)

    threads = [threading.Thread(target=read) for _ in range(MAX_ACTIVE_PER_READER + 2)]
    for thread in threads[:MAX_ACTIVE_PER_READER]:
        thread.start()
    for _ in range(MAX_ACTIVE_PER_READER):
        assert running.acquire(timeout=30)
    for thread in threads[MAX_ACTIVE_PER_READER:]:
        thread.start()
        thread.join(30)
    assert compute.admitted() == MAX_ACTIVE_PER_READER
    gate.set()
    for thread in threads:
        thread.join(30)
    assert sorted(map(str, outcomes)) == sorted(["direct_open_busy"] * 2 + [str([[1]])] * MAX_ACTIVE_PER_READER)
    assert compute.admitted() == 0 and _VIEWER_QUERY_SLOTS.total_held() == 0
    assert _charges(repos, pub) == (MAX_ACTIVE_PER_READER, 0)


def test_r11_a_report_the_core_cannot_compute_keeps_the_kept_path_counted_apart(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from src.artifacts import agent_access, compute, ledger_access

    pub = _artifact(svc, repos, mode="viewer")
    monkeypatch.setattr("src.artifacts.certified_input_live.direct_eligible", lambda live, artifact, manifest: False)

    def no_core(*args, **kwargs):
        raise AssertionError("a report the core cannot compute keeps the kept-result path")

    monkeypatch.setattr(compute.ArtifactCompute, "compute_one", no_core)
    live.cache = ledger_access.counted(live.cache, "agent_access")
    before = _ledger_accesses()
    assert _agent_read(live, pub)["rows"] == [[1]]
    counted = _delta(before, _ledger_accesses())
    assert counted.get(("agent_unsupported", "read"), 0) > 0 and counted.get(("agent_unsupported", "write"), 0) > 0
    assert not any(consumer == "agent_access" for consumer, _op in counted)
    assert _charges(repos, pub) == (0, 0) and agent_access.computes_on_read(live, pub) is False
    manifest = _data_manifest(live, pub, monkeypatch)
    assert "computed_on_read" not in manifest and manifest["can_refresh"] is True


def test_r13_a_fresh_agent_read_touches_no_ledger_and_no_filtered_run_store(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from src.artifacts import ledger_access

    pub = _artifact(svc, repos, mode="viewer")
    live.cache = ledger_access.counted(live.cache, "agent_access")
    guard = _forbid_ledger(live, monkeypatch)
    before = _ledger_accesses()
    assert _agent_read(live, pub)["rows"] == [[1]]
    assert guard.touched == [] and _delta(before, _ledger_accesses()) == {}


def test_r14_an_abandoned_read_frees_its_admission_and_slot_and_a_retry_is_charged_again(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from src.artifacts import compute
    from src.artifacts.live_data import _VIEWER_QUERY_SLOTS

    pub = _artifact(svc, repos, mode="viewer")
    cancel = _leave_after_admission(monkeypatch)
    with pytest.raises(ArtifactError) as abandoned:
        _agent_read(live, pub, cancel=cancel)
    assert abandoned.value.code == "compute_cancelled" and runner.calls == []
    assert compute.admitted() == 0 and _VIEWER_QUERY_SLOTS.total_held() == 0
    assert _agent_read(live, pub)["rows"] == [[1]]
    assert _charges(repos, pub) == (2, 0)


def test_r16_a_read_admitted_before_the_switch_turns_off_runs_and_the_next_read_takes_the_kept_path(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from src.artifacts import compute

    pub = _artifact(svc, repos, mode="viewer")
    admit_for_real = compute.ArtifactCompute.refuse_unavailable

    def admitted_then_switched_off(self, context):
        available = admit_for_real(self, context)
        monkeypatch.setattr("src.artifacts.manifest_cache.enabled", lambda: False)
        return available

    monkeypatch.setattr(compute.ArtifactCompute, "refuse_unavailable", admitted_then_switched_off)
    assert _agent_read(live, pub)["rows"] == [[1]]
    assert _charges(repos, pub) == (1, 0)
    refreshed: list = []
    plain_refresh = live.refresh_viewer
    monkeypatch.setattr(live, "refresh_viewer", lambda *a, **k: refreshed.append(1) or plain_refresh(*a, **k))
    after = _agent_read(live, pub)
    assert after["rows"] == [[1]] and refreshed == [1] and _charges(repos, pub) == (1, 0)


def test_r16_a_switch_turned_off_before_admission_takes_the_kept_path_without_a_charge(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from src.artifacts import manifest_cache

    pub = _artifact(svc, repos, mode="viewer")
    decided = manifest_cache.enabled
    calls = {"n": 0}

    def flips() -> bool:
        calls["n"] += 1
        return calls["n"] == 1 and decided()

    monkeypatch.setattr("src.artifacts.manifest_cache.enabled", flips)
    assert _agent_read(live, pub)["rows"] == [[1]]
    assert _charges(repos, pub) == (0, 0) and calls["n"] >= 2


def test_r1_with_the_switch_off_an_agent_read_is_the_kept_result_read_byte_for_byte(
    svc, repos, live, runner, review, monkeypatch
):
    from datetime import UTC, datetime

    from src.artifacts import agent_access, compute

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 3, 12, 0, 0, tzinfo=UTC)

    monkeypatch.setattr("src.artifacts.live_data.datetime", Frozen)

    def no_core(*args, **kwargs):
        raise AssertionError("the switch is off; nothing may reach the compute core")

    monkeypatch.setattr(compute.ArtifactCompute, "__init__", no_core)
    pub = _artifact(svc, repos, mode="viewer")
    legacy = dict(level="read", viewer=VIEWER, policy=agent_access.LEGACY_SNAPSHOT, live=live, http_request=_request())
    agent_access.read_query(pub, "revenue", **legacy)
    fresh_policy = _agent_read(live, pub)
    kept = agent_access.read_query(pub, "revenue", **legacy)
    assert json.dumps(fresh_policy, sort_keys=True).encode() == json.dumps(kept, sort_keys=True).encode()
    assert _charges(repos, pub) == (0, 0)


def _data_manifest(live, pub, monkeypatch, user=VIEWER, level="read"):
    from app.api.artifacts import get_data

    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: live)
    return get_data(request=None, ctx=(user, pub, level), svc=None, rows=False)


def _own_status(live, pub, monkeypatch):
    from src.artifacts import reader_data_status

    caller = reader_data_status.Caller(reader_data_status.READER_SELF, dict(VIEWER), "read")
    return reader_data_status.agent_status_for(live, pub, int(pub["head_version"]), caller, reader=VIEWER)


def test_r12_the_manifest_and_the_agent_status_only_describe_a_report_that_computes_on_read(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from src.artifacts import ledger_access

    pub = _artifact(svc, repos, mode="viewer")
    live.cache = ledger_access.counted(live.cache, "agent_access")
    guard = _forbid_ledger(live, monkeypatch)
    before = _ledger_accesses()
    manifest = _data_manifest(live, pub, monkeypatch, level="manage")
    assert manifest["computed_on_read"] is True
    assert (manifest["can_refresh"], manifest["next_allowed_at"], manifest["snapshots"]) == (False, None, {})
    by_name = {entry["name"]: entry for entry in manifest["queries"]}
    assert set(by_name) == {"revenue", "regions"}
    assert by_name["revenue"]["sql"] == "SELECT 1 AS n FROM orders" and by_name["revenue"]["description"] == "money"
    kept_result_fields = {
        "refreshed_at",
        "stale_seconds",
        "row_count",
        "truncated",
        "last_error",
        "last_attempt_at",
        "result_duration_ms",
        "last_attempt_duration_ms",
        "last_attempt_status",
        "auto_refresh_due",
        "withheld",
    }
    assert all(not kept_result_fields & entry.keys() for entry in manifest["queries"])
    status = _own_status(live, pub, monkeypatch)
    assert (status["scope"], status["reason"], status["can_refresh"]) == ("personal", "computed_on_read", False)
    assert {q["name"]: q["state"] for q in status["queries"]} == {
        "revenue": "computed_on_read",
        "regions": "computed_on_read",
    }
    assert all(set(q) == {"name", "state"} for q in status["queries"])
    assert not {"refresh_min_interval_s", "refresh", "next_allowed_at", "refreshed_at", "not_computed"} & status.keys()
    assert guard.touched == [] and _delta(before, _ledger_accesses()) == {} and runner.calls == []


def test_r1_with_the_switch_off_the_manifest_and_the_agent_status_keep_their_kept_result_answers(
    svc, repos, live, runner, review, monkeypatch
):
    from src.artifacts import ledger_access

    pub = _artifact(svc, repos, mode="viewer")
    live.cache = ledger_access.counted(live.cache, "reader_snapshot")
    manifest = _data_manifest(live, pub, monkeypatch)
    assert "computed_on_read" not in manifest and manifest["can_refresh"] is True
    live.refresh_viewer(pub, viewer=VIEWER)
    ledger_access.attribute(live, "reader_snapshot")
    before = _ledger_accesses()
    status = _own_status(live, pub, monkeypatch)
    assert (status["scope"], status["reason"]) == ("personal", None)
    assert {q["name"]: q["state"] for q in status["queries"]} == {"revenue": "ready", "regions": "ready"}
    assert _delta(before, _ledger_accesses()).get(("reader_snapshot", "read"), 0) > 0


def test_access_revoked_while_a_base_query_runs_sends_no_rows_to_the_agent_or_the_direct_open(
    svc, repos, live, runner, access, review, direct_switch, monkeypatch
):
    from src.artifacts import compute

    pub = _artifact(svc, repos, mode="viewer")
    plain_run = runner.run

    def run(sql, **kwargs):
        access.denied.add(("u2", "orders"))
        return plain_run(sql, **kwargs)

    monkeypatch.setattr(runner, "run", run)
    agent = _agent_read(live, pub)
    assert (agent["rows"], agent["refreshed_at"], agent["last_attempt_status"]) == ([], None, "failed")
    access.denied.clear()
    line = compute.ArtifactCompute(live).compute_one(_context(pub), "revenue", purpose="open")
    assert line.answer["error"]["code"] == "access_denied" and "rows" not in line.answer
    assert len(runner.calls) == 2


def test_the_agent_read_forwards_the_cores_label_and_run_date_unchanged(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from datetime import UTC, datetime

    from src.artifacts import compute

    pub = _artifact(svc, repos, mode="viewer")
    seen: list = []
    computed = compute.ArtifactCompute.compute_one

    def kept(self, *args, **kwargs):
        seen.append(computed(self, *args, **kwargs))
        return seen[-1]

    monkeypatch.setattr(compute.ArtifactCompute, "compute_one", kept)
    served = _agent_read(live, pub)
    meta = seen[-1].meta
    assert served["verification"] == meta.projection and meta.projection["reason"] == "sql_entry"
    assert served["run_date"] == meta.run_date == datetime.now(UTC).date().isoformat()
    runner.results["SELECT 1 AS n FROM orders"] = RuntimeError("warehouse down")
    failed = _agent_read(live, pub)
    meta = seen[-1].meta
    assert failed["verification"] == meta.projection
    assert (meta.projection["status"], meta.projection["reason"]) == (meta.verification["status"], "refused")
    assert "run_date" not in failed


def test_a_caller_who_leaves_before_the_sql_starts_never_runs_it(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from src.artifacts import compute

    pub = _artifact(svc, repos, mode="viewer")
    cancel = threading.Event()
    resolve = live._dependencies

    def resolved_then_left(sql, viewer):
        found = resolve(sql, viewer)
        cancel.set()
        return found

    monkeypatch.setattr(live, "_dependencies", resolved_then_left)
    with pytest.raises(compute.ComputeCancelled) as left:
        _agent_read(live, pub, cancel=cancel)
    assert runner.calls == [] and left.value.executed is False and compute.admitted() == 0


def test_a_caller_who_leaves_during_the_catalog_checks_never_runs_the_sql(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from src.artifacts import compute

    pub = _artifact(svc, repos, mode="viewer")
    cancel = threading.Event()
    check = live.assert_remote_at_run

    def checked_then_left(*args, **kwargs):
        check(*args, **kwargs)
        cancel.set()

    monkeypatch.setattr(live, "assert_remote_at_run", checked_then_left)
    with pytest.raises(compute.ComputeCancelled) as left:
        _agent_read(live, pub, cancel=cancel)
    assert runner.calls == [] and left.value.executed is False and compute.admitted() == 0


def test_home_pins_read_their_values_without_computing_on_read(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from types import SimpleNamespace

    from app.api import home_pins
    from src.artifacts import compute

    from tests.artifacts.test_live_data import FakeResult

    runner.results["SELECT 2 AS n FROM orders"] = FakeResult(rows=[[2]])
    pub = _artifact(svc, repos, mode="viewer")
    pins = [
        {"id": f"pin-{i}", "kind": "artifact", "artifact_id": pub["id"], "query_name": name, "position": i}
        for i, name in enumerate(["revenue", "regions", "revenue", "regions", "revenue"])
    ]

    def no_core(*args, **kwargs):
        raise AssertionError("a Home pin must not compute on read")

    monkeypatch.setattr(compute.ArtifactCompute, "compute_one", no_core)
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: live)
    monkeypatch.setattr(home_pins, "artifacts_repo", lambda: repos["pub"])
    monkeypatch.setattr(home_pins, "_repo", lambda: SimpleNamespace(list_for_user=lambda uid: pins))
    monkeypatch.setattr("app.artifacts.access.agent_read_level", lambda user, artifact, ref: "read")
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, artifact: "read")
    values = [home_pins.pin_value(pin["id"], _request(), dict(VIEWER)) for pin in pins]
    assert [value["rows"] for value in values] == [[[1]], [[2]], [[1]], [[2]], [[1]]]
    assert _charges(repos, pub) == (0, 0) and compute.admitted() == 0
    with pytest.raises(Exception) as missing:
        home_pins.pin_value("pin-unknown", _request(), dict(VIEWER))
    assert getattr(missing.value, "status_code", None) == 404


def test_a_stored_only_agent_read_never_computes_on_read(svc, repos, live, runner, review, direct_switch, monkeypatch):
    import threading

    from fastapi import HTTPException

    from app.api import artifacts
    from src.artifacts import compute

    pub = _artifact(svc, repos, mode="viewer")

    def no_core(*args, **kwargs):
        raise AssertionError("compute=false must not compute on read")

    monkeypatch.setattr(compute.ArtifactCompute, "compute_one", no_core)
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: live)
    monkeypatch.setattr(artifacts, "_require_reader_data_parity", lambda user, pub: None)
    ctx = (dict(VIEWER), pub, "read")
    with pytest.raises(HTTPException) as missing:
        artifacts._data_query_answer("revenue", _request(), ctx, threading.Event(), False)
    assert missing.value.status_code == 404 and runner.calls == [] and _charges(repos, pub) == (0, 0)
    live.refresh_viewer(pub, viewer=VIEWER)
    kept = artifacts._data_query_answer("revenue", _request(), ctx, threading.Event(), False)
    assert kept["rows"] == [[1]] and _charges(repos, pub) == (0, 0)


def test_gallery_previews_of_one_report_read_their_values_without_computing_on_read(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from app.api import home_pins
    from src.artifacts import compute
    from tests.artifacts.test_live_data import FakeResult

    runner.results["SELECT 2 AS n FROM orders"] = FakeResult(rows=[[2]])
    pub = _artifact(svc, repos, mode="viewer")

    def no_core(*args, **kwargs):
        raise AssertionError("a gallery preview must not compute on read")

    monkeypatch.setattr(compute.ArtifactCompute, "compute_one", no_core)
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: live)
    monkeypatch.setattr(home_pins, "artifacts_repo", lambda: repos["pub"])
    monkeypatch.setattr("app.artifacts.access.agent_read_level", lambda user, artifact, ref: "read")
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, artifact: "read")
    shown = [
        home_pins.candidate_value(pub["id"], name, _request(), dict(VIEWER))["rows"]
        for name in ("revenue", "regions", "revenue")
    ]
    assert shown == [[[1]], [[2]], [[1]]]
    assert _charges(repos, pub) == (0, 0) and compute.admitted() == 0
    with pytest.raises(Exception) as missing:
        home_pins.candidate_value("no-such-artifact", "revenue", _request(), dict(VIEWER))
    assert getattr(missing.value, "status_code", None) == 404


def _ask_about(live, pub, monkeypatch, text, cell=None, session="chat-1", readers=("u2",), version=None):
    from app.chat import artifact_selection_rich as rich
    from app.chat.artifact_selection import SelectionTarget

    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: live)
    monkeypatch.setattr("app.artifacts.access.agent_read_level", lambda user, artifact, ref: "read")
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, artifact: "read")
    monkeypatch.setattr(rich, "bound_version_text", lambda artifact, target: "")
    monkeypatch.setattr("src.artifacts.audience.session_readers", lambda session_id: frozenset(readers))
    name = (cell or {}).get("query", "revenue")
    binding = {"query": name, "field": "n", "text": text, "format": "number", **(cell or {})}
    pick = rich.parse_rich_selection({"kind": "pick", "text": text, "query": name, "binding": binding})
    target = SelectionTarget(artifact=pub, ref=pub["id"], version=version or pub["head_version"])
    grounded = rich.ground_rich(dict(VIEWER), target, pick, session_id=session)
    return grounded, rich.render_rich(grounded, "why?")


def test_w25_r1_a_number_picked_on_a_direct_report_is_checked_by_a_fresh_computation_without_the_ledger(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    pub = _artifact(svc, repos, mode="viewer")
    guard = _forbid_ledger(live, monkeypatch)
    grounded, text = _ask_about(live, pub, monkeypatch, "1")
    assert (grounded.cell["state"], grounded.cell["verdict"], grounded.cell["value"]) == ("resolved", "verified", 1)
    assert [(d.name, d.rows) for d in grounded.data] == [("revenue", [[1]])] and grounded.dropped == []
    assert [call["user"] for call in runner.calls] == [VIEWER] and guard.touched == []
    assert grounded.computed_at == grounded.data[0].refreshed_at and grounded.computed_at in text


@pytest.mark.parametrize(("shown", "verdict"), [("2", "verified"), ("1", "mismatch")])
def test_w25_r2_r3_an_older_kept_result_is_never_used_and_moved_data_reads_as_current_data(
    svc, repos, live, runner, review, direct_switch, monkeypatch, shown, verdict
):
    from tests.artifacts.test_live_data import FakeResult

    pub = _artifact(svc, repos, mode="viewer")
    live.refresh_viewer(pub, viewer=VIEWER)
    runner.default = FakeResult(rows=[[2]])
    grounded, _text = _ask_about(live, pub, monkeypatch, shown)
    assert (grounded.cell["verdict"], grounded.cell["value"]) == (verdict, 2)
    assert grounded.data[0].rows == [[2]] and grounded.data[0].computed and grounded.computed_at


def _variant_report(svc, repos, runner):
    entry = {
        "name": "by_day",
        "sql": "SELECT n FROM orders WHERE day >= $since",
        "parameters": [{"name": "since", "type": "date", "default": "2026-01-01", "min": "2020-01-01"}],
    }
    return _artifact(svc, repos, mode="viewer", queries=[entry]), {"query": "by_day"}, "1"


def _two_rows_report(svc, repos, runner):
    from tests.artifacts.test_live_data import FakeResult

    runner.default = FakeResult(rows=[[5], [7]])
    return _artifact(svc, repos, mode="viewer"), {"row": 1}, "7"


def _later_row_report(svc, repos, runner):
    from tests.artifacts.test_live_data import FakeResult

    runner.default = FakeResult(rows=[[7]])
    return _artifact(svc, repos, mode="viewer"), {"row": 3}, "7"


def _keyed_report(svc, repos, runner):
    from tests.artifacts.test_live_data import FakeResult

    runner.default = FakeResult(columns=["k", "n"], rows=[["a", 5], ["b", 7], ["b", 7]])
    return _artifact(svc, repos, mode="viewer"), {"key_field": "k", "key": "b"}, "7"


@pytest.mark.parametrize("report", [_variant_report, _two_rows_report, _later_row_report, _keyed_report])
def test_w25_r4_a_number_the_fresh_rows_cannot_place_uniquely_stays_unverified(
    svc, repos, live, runner, review, direct_switch, monkeypatch, report
):
    pub, cell, shown = report(svc, repos, runner)
    kept = live.refresh_viewer(pub, viewer=VIEWER)["results"]
    if "row" in cell:
        cell = {**cell, "result": kept["revenue"]["result_id"]}
    grounded, _text = _ask_about(live, pub, monkeypatch, shown, cell)
    assert (grounded.cell["state"], grounded.cell["verdict"]) == ("ambiguous", "unverified")
    assert grounded.data and grounded.data[0].row_count >= 1


@pytest.mark.parametrize("case", ["held", "other_reader"])
def test_w25_r5_a_refused_reader_or_held_version_is_refused_before_anything_is_computed(
    svc, repos, live, runner, review, direct_switch, monkeypatch, case
):
    pub = _artifact(svc, repos, mode="viewer")
    readers = ("u2",)
    if case == "held":
        review["hold"] = HOLD
        code = "code_review_pending"
    else:
        readers = ("u2", "u9")
        code = "audience_exceeded"
    grounded, _text = _ask_about(live, pub, monkeypatch, "1", readers=readers)
    assert grounded.data == [] and grounded.dropped == [{"name": "revenue", "reason": code}]
    assert (grounded.cell["state"], grounded.cell["reason"], grounded.cell["verdict"]) == (
        "refused",
        code,
        "unverified",
    )
    assert runner.calls == [] and _charges(repos, pub) == (0, 0)


@pytest.mark.parametrize(("case", "reason"), [("timeout", "query_failed"), ("eligibility", "unavailable")])
def test_w25_r6_a_fresh_computation_that_fails_is_unavailable_and_never_falls_back_to_a_kept_result(
    svc, repos, live, runner, review, direct_switch, monkeypatch, case, reason
):
    pub = _artifact(svc, repos, mode="viewer")
    kept = live.refresh_viewer(pub, viewer=VIEWER)["results"]["revenue"]["result_id"]
    if case == "timeout":
        runner.default = TimeoutError("statement timeout")
    else:

        def broken(*args, **kwargs):
            raise RuntimeError("catalog unreachable")

        monkeypatch.setattr("src.artifacts.certified_input_live.direct_eligible", broken)
    grounded, _text = _ask_about(live, pub, monkeypatch, "1", {"result": kept})
    assert grounded.data == [] and grounded.dropped == [{"name": "revenue", "reason": reason}]
    assert (grounded.cell["state"], grounded.cell["verdict"]) == ("refused", "unverified")
    assert "value" not in grounded.cell


def test_w25_r4_a_number_picked_on_an_older_version_page_stays_unverified(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    pub = _artifact(svc, repos, mode="viewer")
    svc.submit_version(
        actor={"id": "u1"},
        artifact_id=pub["id"],
        content={"html": "<p>b</p>"},
        note=None,
        base_version=pub["head_version"],
        title=None,
        design_system_ref=None,
        queries=QUERIES,
    )
    pub = repos["pub"].get(pub["id"])
    grounded, _text = _ask_about(live, pub, monkeypatch, "1", version=pub["head_version"] - 1)
    assert grounded.data[0].rows == [[1]] and grounded.data[0].computed
    assert (grounded.cell["state"], grounded.cell["verdict"]) == ("ambiguous", "unverified")


def test_w25_r7_asking_about_a_number_never_requests_a_security_review(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from src.artifacts import code_review

    asked: dict = {"holds": [], "reviews": 0}

    def hold(artifact, number, repo=None, schedule=True):
        asked["holds"].append(schedule)
        return None

    def requested(*args, **kwargs):
        asked["reviews"] += 1

    monkeypatch.setattr(code_review, "viewer_hold", hold)
    monkeypatch.setattr(code_review, "request_current_review", requested)
    pub = _artifact(svc, repos, mode="viewer")
    grounded, _text = _ask_about(live, pub, monkeypatch, "1")
    assert grounded.cell["verdict"] == "verified" and len(runner.calls) == 1
    assert asked["holds"] and set(asked["holds"]) == {False} and asked["reviews"] == 0


def test_w25_r8_the_inspection_page_of_a_direct_report_explains_instead_of_showing_kept_numbers(
    svc, repos, live, runner, review, direct_switch, monkeypatch
):
    from types import SimpleNamespace

    from app.api import artifacts_reader

    pub = _artifact(svc, repos, mode="viewer")
    live.refresh_viewer(pub, viewer=VIEWER)
    guard = _forbid_ledger(live, monkeypatch)
    items = artifacts_reader._viewer_numbers(live, None, SimpleNamespace(artifact=pub, user=VIEWER), None, None)
    assert [item["name"] for item in items] == ["revenue", "regions"]
    assert {item["error"] for item in items} == {artifacts_reader.DIRECT_NUMBERS_UNAVAILABLE}
    assert all(item["rows"] == [] for item in items) and guard.touched == []


def test_w25_r9_with_the_switch_off_a_picked_number_is_checked_against_the_kept_result_as_before(
    svc, repos, live, runner, review, monkeypatch
):
    from tests.artifacts.test_live_data import FakeResult

    pub = _artifact(svc, repos, mode="viewer")
    live.refresh_viewer(pub, viewer=VIEWER)
    runs = len(runner.calls)
    runner.default = FakeResult(rows=[[2]])
    grounded, _text = _ask_about(live, pub, monkeypatch, "1")
    assert (grounded.cell["verdict"], grounded.cell["value"], grounded.data[0].rows) == ("verified", 1, [[1]])
    assert len(runner.calls) == runs and grounded.computed_at is None and not grounded.data[0].computed
