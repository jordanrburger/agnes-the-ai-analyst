"""`src/schema_evaluation.py`: the one door a JSON Schema someone else wrote goes through.

Two callers reach it (a `response_format` schema in `app/chat/structured_output.py`, an
upstream tool's `outputSchema` in `connectors/mcp/bounded_session.py`) and each phrases the
verdict in its own words, so what is pinned here is the verdict itself: which of the four
kinds a pair ends in, that every way the evaluation can fail is one of them rather than an
exception, and that the bound and the isolation hold whatever the caller does with the
answer. The hostile inputs are the ones `tests/test_agent_structured_output.py` was written
against.
"""

from __future__ import annotations

import asyncio
import http.server
import signal
import threading
import time

import pytest

from src import schema_evaluation
from src._subprocess_runner import SubprocessJobError
from src.schema_evaluation import EvaluatorUnavailable, Verdict, evaluate, evaluate_async

#: What the hostile cases shrink the CPU bound to, and how long a bounded call may then take in
#: WALL time: a second of CPU is a second only on an idle host, so this allows for a runner that
#: gives the child a fraction of a core. Unbounded, each runs for minutes.
_TEST_BOUND_S = 1
_TEST_BUDGET_S = 40


@pytest.fixture
def short_bound(monkeypatch):
    monkeypatch.setattr(schema_evaluation, "EVALUATION_CPU_S", _TEST_BOUND_S)


def _fan_out(depth: int) -> dict:
    """`anyOf: [d(n-1), d(n-1)]` all the way down: 2**depth evaluations of a schema a
    kilobyte or two long, no regex anywhere."""
    defs: dict = {"d0": {"type": "integer"}}
    for i in range(1, depth):
        ref = {"$ref": f"#/$defs/d{i - 1}"}
        defs[f"d{i}"] = {"anyOf": [ref, ref]}
    return {"$defs": defs, "$ref": f"#/$defs/d{depth - 1}"}


def test_an_instance_that_satisfies_the_schema_is_ok():
    assert evaluate({"n": 1}, {"type": "object", "properties": {"n": {"type": "integer"}}}) == Verdict("ok", "")


def test_an_instance_that_violates_the_schema_is_a_mismatch_that_says_why():
    verdict = evaluate({"n": "one"}, {"type": "object", "properties": {"n": {"type": "integer"}}})
    assert verdict.kind == "mismatch"
    assert "'one' is not of type 'integer'" in verdict.message


def test_a_schema_that_is_not_json_schema_is_reported_as_the_schemas_fault():
    verdict = evaluate(1, {"type": 5})
    assert verdict.kind == "schema"
    assert verdict.message


def test_an_ordinary_pattern_is_applied_as_written():
    schema = {"type": "string", "pattern": r"^[A-Z]{3}-\d+$"}
    assert evaluate("ABC-123", schema).kind == "ok"
    assert evaluate("abc-123", schema).kind == "mismatch"


@pytest.mark.parametrize(
    "schema",
    [
        {"$defs": {"n": {"type": "integer"}}, "properties": {"x": {"$ref": "#/$defs/n"}}},
        {"$defs": {"n": {"$anchor": "num", "type": "integer"}}, "properties": {"x": {"$ref": "#num"}}},
        {
            "$id": "https://example.test/root",
            "$defs": {"n": {"$id": "n", "type": "integer"}},
            "properties": {"x": {"$ref": "n"}},
        },
        {
            "$schema": "http://json-schema.org/draft-07/schema#",
            "definitions": {"n": {"type": "integer"}},
            "properties": {"x": {"$ref": "#/definitions/n"}},
        },
    ],
    ids=["defs-pointer", "anchor", "embedded-id", "draft-07-definitions"],
)
def test_a_reference_inside_the_schema_still_resolves(schema):
    """Only a reference that points OUTSIDE the schema is refused (below); the ordinary ways a
    schema reuses its own definitions keep working, whichever dialect it declares."""
    assert evaluate({"x": 1}, schema).kind == "ok"
    assert evaluate({"x": "a"}, schema).kind == "mismatch"


def test_a_catastrophic_pattern_is_unevaluable_inside_the_bound_not_a_stall(short_bound):
    started = time.monotonic()
    verdict = evaluate("a" * 32 + "!", {"type": "string", "pattern": "^(a+)+$"})

    assert time.monotonic() - started < _TEST_BUDGET_S
    assert verdict.kind == "unevaluable"
    assert verdict.message == f"it did not finish within {_TEST_BOUND_S} seconds of CPU time"


def test_a_reference_fan_out_is_unevaluable_inside_the_bound_not_a_stall(short_bound):
    started = time.monotonic()
    verdict = evaluate("not-an-integer", _fan_out(30))

    assert time.monotonic() - started < _TEST_BUDGET_S
    assert verdict == Verdict("unevaluable", f"it did not finish within {_TEST_BOUND_S} seconds of CPU time")


def test_a_reference_to_a_url_is_never_fetched():
    hits: list[str] = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            body = b'{"type": "integer"}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/schema.json"
        verdict = evaluate(1, {"$ref": url})
    finally:
        server.shutdown()
        server.server_close()

    assert hits == []
    assert verdict.kind == "unevaluable"


def test_a_reference_to_a_local_file_is_never_read(tmp_path):
    """jsonschema reads a `file:` reference and applies the file as the schema."""
    target = tmp_path / "schema.json"
    target.write_text('{"type": "string"}')
    verdict = evaluate(1, {"$ref": target.as_uri()})
    assert verdict.kind == "unevaluable"
    assert "is not of type" not in verdict.message


@pytest.fixture
def no_retry_pause(monkeypatch):
    monkeypatch.setattr(schema_evaluation, "_EVALUATION_RETRY_PAUSE_S", 0)


@pytest.mark.parametrize(
    ("failure", "attempts", "reason"),
    [
        (SubprocessJobError("subprocess exited -9", exit_code=-9), 1, "the evaluator was killed"),
        (SubprocessJobError("subprocess exited 1", exit_code=1), 3, "the evaluator failed to answer"),
        (OSError(11, "Resource temporarily unavailable"), 3, "the evaluator could not be started"),
    ],
    ids=["killed by a signal: not retried", "exited abnormally: retried", "could not start: retried"],
)
def test_a_child_that_fails_is_an_unavailable_evaluator_not_a_verdict(
    monkeypatch, no_retry_pause, failure, attempts, reason
):
    """It says nothing about the schema, so it is never phrased as if it did. A fork that fails once
    usually works a moment later, so that is retried; a child killed for memory or CPU would do it
    again, so that is not."""
    calls = []

    def _fail(*args, **kwargs):
        calls.append(1)
        raise failure

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _fail)
    with pytest.raises(EvaluatorUnavailable) as raised:
        evaluate({}, {})

    assert str(raised.value) == reason
    assert len(calls) == attempts
    # The OS's own words can carry a server path: they stay in the log.
    assert "Resource temporarily unavailable" not in str(raised.value)


def test_a_fork_that_fails_once_is_retried_and_the_evaluation_goes_through(monkeypatch, no_retry_pause):
    calls = []

    def _flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise OSError(11, "Resource temporarily unavailable")
        return {"verdict": "ok", "message": ""}

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _flaky)
    assert evaluate({}, {}) == Verdict("ok", "")
    assert len(calls) == 2


def test_a_timeout_is_a_verdict_and_is_not_retried(monkeypatch, no_retry_pause):
    calls = []

    def _slow(*args, **kwargs):
        calls.append(1)
        raise SubprocessJobError("subprocess timed out", exit_code=None)

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _slow)
    verdict = evaluate({}, {})

    assert verdict.kind == "unevaluable"
    assert len(calls) == 1, "the schema ran too long; running it again would only take as long again"


@pytest.mark.parametrize("reply", [{"verdict": "shrug"}, {}, "ok", None, ["ok"]])
def test_an_answer_nobody_wrote_is_not_a_verdict_and_never_lets_a_value_through(monkeypatch, reply):
    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", lambda *args, **kwargs: reply)
    with pytest.raises(EvaluatorUnavailable):
        evaluate({}, {})


def test_the_pool_refusing_work_is_an_unavailable_evaluator(monkeypatch):
    """Once the interpreter is shutting down the pool refuses new work."""

    class _Closed:
        def submit(self, *args, **kwargs):
            raise RuntimeError("cannot schedule new futures after interpreter shutdown")

    monkeypatch.setattr(schema_evaluation, "_evaluation_pool", _Closed())
    with pytest.raises(EvaluatorUnavailable):
        schema_evaluation.submit(lambda: None)


def test_submit_turns_a_burst_away_across_every_caller_not_just_one(monkeypatch):
    """`_evaluation_pool` is a `ThreadPoolExecutor`, whose own work queue has no limit: without an
    aggregate gate inside `submit` itself, a caller that only ever reaches it through
    `evaluate_async`/`run_in_pool` — the shape `connectors/mcp/bounded_session.py` uses, never
    `app/chat/structured_output.py`'s own accounting — could queue without bound. This drives the
    admission purely through `evaluate_async` to prove the limit is `submit`'s own, not something
    only a caller who remembers to check it gets."""
    monkeypatch.setattr(schema_evaluation, "_EVALUATION_ADMISSION_LIMIT", 3)
    release = threading.Event()

    def _slow(*args, **kwargs):
        release.wait(10)
        return {"verdict": "ok", "message": ""}

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _slow)

    async def _drive():
        held = [asyncio.ensure_future(evaluate_async({}, {})) for _ in range(3)]
        try:
            await asyncio.sleep(0.2)  # two running, one waiting: the budget of 3 is full
            with pytest.raises(EvaluatorUnavailable):
                await evaluate_async({}, {})
        finally:
            release.set()
        return await asyncio.gather(*held)

    results = asyncio.run(_drive())
    assert all(v.kind == "ok" for v in results)
    assert schema_evaluation._evaluations_held == 0


def test_submit_and_evaluate_async_share_one_admission_budget(monkeypatch):
    """A `response_format` check calls `submit` directly (`app/chat/structured_output.py`); an MCP
    tool-result check reaches it through `evaluate_async`. Filling the budget from ONE shape must
    turn away a request from the OTHER — proof there is one shared counter, not one the
    response-format path enforces on itself while the MCP path bypasses it entirely (the bug this
    test is named for: MCP traffic used to queue past any limit response-format checks were held
    to)."""
    monkeypatch.setattr(schema_evaluation, "_EVALUATION_ADMISSION_LIMIT", 2)
    release = threading.Event()

    def _slow(*args, **kwargs):
        release.wait(10)
        return {"verdict": "ok", "message": ""}

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _slow)

    def _direct(*_args):  # the shape `submit(validate, ...)` uses: a plain callable, not `evaluate`
        release.wait(10)
        return "held"

    async def _drive():
        via_submit = asyncio.ensure_future(asyncio.wrap_future(schema_evaluation.submit(_direct)))
        via_evaluate_async = asyncio.ensure_future(evaluate_async({}, {}))
        try:
            await asyncio.sleep(0.2)  # both admitted: the budget of 2 is full, split across shapes
            with pytest.raises(EvaluatorUnavailable):
                await evaluate_async({}, {})  # a third, over budget
        finally:
            release.set()
        return await asyncio.gather(via_submit, via_evaluate_async)

    submitted, evaluated = asyncio.run(_drive())
    assert submitted == "held"
    assert evaluated.kind == "ok"
    assert schema_evaluation._evaluations_held == 0


def test_a_pair_that_cannot_be_sent_to_the_child_is_a_verdict():
    nested: dict = {}
    for _ in range(3000):
        nested = {"items": nested}
    assert evaluate([], nested).kind == "unevaluable"


# ---------------------------------------------------------------------------
# The bound that decides is CPU time; the wall clock is only a backstop
# ---------------------------------------------------------------------------


def test_the_worker_is_asked_for_cpu_seconds_and_the_runner_is_given_a_wider_wall_clock_backstop(monkeypatch):
    seen = {}

    def _runner(module, args, *, timeout_sec, **kwargs):
        seen["args"], seen["timeout_sec"] = args, timeout_sec
        return {"verdict": "ok", "message": ""}

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _runner)
    assert evaluate({"a": 1}, {"type": "object"}).kind == "ok"

    from src import _schema_eval_worker

    assert seen["args"] == {
        "instance": {"a": 1},
        "schema": {"type": "object"},
        "cpu_seconds": schema_evaluation.EVALUATION_CPU_S,
    }
    assert seen["timeout_sec"] == schema_evaluation.EVALUATION_WALL_CLOCK_S
    assert 1 <= schema_evaluation.EVALUATION_CPU_S <= 10
    # A starved child is slow, not busy: the backstop has to leave room for a host several times too
    # busy to give it a core (measured: 6x slower beside one busy process per CPU — 4.1s against an
    # idle 0.7s, the same two numbers `src/schema_evaluation.py` cites for `EVALUATION_CPU_S`).
    assert schema_evaluation.EVALUATION_WALL_CLOCK_S >= 6 * schema_evaluation.EVALUATION_CPU_S
    # The worker holds itself to what it is asked for, up to a ceiling: what is asked must fit under it.
    assert schema_evaluation.EVALUATION_CPU_S <= _schema_eval_worker._CPU_LIMIT_SECONDS


def test_a_child_stopped_by_its_cpu_limit_is_a_verdict_and_is_not_retried(monkeypatch, no_retry_pause):
    """SIGXCPU is the kernel saying the evaluation used its CPU seconds: that is the schema's doing
    (or the value's size), not a fault of the evaluator, and a retry would burn the same seconds again."""
    calls = []

    def _stopped(*args, **kwargs):
        calls.append(1)
        raise SubprocessJobError("subprocess exited -24", exit_code=-signal.SIGXCPU)

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _stopped)
    verdict = evaluate({}, {})

    assert verdict == Verdict(
        "unevaluable", f"it did not finish within {schema_evaluation.EVALUATION_CPU_S} seconds of CPU time"
    )
    assert len(calls) == 1


def test_a_child_that_outlasts_the_wall_clock_backstop_is_a_verdict_that_names_it(monkeypatch, no_retry_pause):
    def _starved(*args, **kwargs):
        raise SubprocessJobError("subprocess timed out", exit_code=None)

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _starved)
    verdict = evaluate({}, {})

    assert verdict == Verdict(
        "unevaluable", f"it did not finish within {schema_evaluation.EVALUATION_WALL_CLOCK_S} seconds"
    )


@pytest.fixture
def sleepy_child(monkeypatch):
    """A worker that WAITS instead of computing (`tests/fixtures/sleepy_eval_worker.py`): wall time
    passes and no CPU is used, which is what a starved child looks like from outside."""
    monkeypatch.setattr(schema_evaluation, "_EVALUATOR_MODULE", "tests.fixtures.sleepy_eval_worker")
    monkeypatch.setattr(schema_evaluation, "EVALUATION_CPU_S", 1)


def test_a_child_that_only_waits_is_not_stopped_by_a_bound_on_cpu_time(sleepy_child):
    """It waits 2.5 s against a CPU bound of 1 s. A wall-clock bound of the same size would have refused
    it: that is the whole difference, and the reason a busy host no longer shrinks what can be checked."""
    started = time.monotonic()
    verdict = evaluate({}, {})

    assert verdict == Verdict("ok", "")
    assert time.monotonic() - started >= 2.4, "the fixture did wait, so the bound really was outlasted"


def test_a_child_that_only_waits_is_stopped_by_the_wall_clock_backstop_and_says_so(sleepy_child, monkeypatch):
    monkeypatch.setattr(schema_evaluation, "EVALUATION_WALL_CLOCK_S", 1)
    verdict = evaluate({}, {})

    assert verdict == Verdict("unevaluable", "it did not finish within 1 seconds")


def test_evaluate_async_gives_the_same_verdict_without_using_the_loops_default_executor():
    """`/api/health` and the LLM broker share the loop's default executor, and an evaluation
    parks a thread for as long as its child runs: a flood of them must not be able to fill it."""
    from concurrent.futures import ThreadPoolExecutor

    class _Forbidden(ThreadPoolExecutor):
        def submit(self, *args, **kwargs):
            raise AssertionError("schema evaluation must not run on the shared default executor")

    async def _drive():
        asyncio.get_running_loop().set_default_executor(_Forbidden(max_workers=1))
        return await asyncio.gather(evaluate_async(1, {"type": "integer"}), evaluate_async("x", {"type": "integer"}))

    ok, mismatch = asyncio.run(_drive())
    assert ok == Verdict("ok", "")
    assert mismatch.kind == "mismatch"


def test_evaluate_async_never_runs_more_children_than_the_pool_allows(monkeypatch):
    """The pool is what caps how many children (and memory allowances) the API process runs at
    once, whoever is asking. Counted, not timed."""
    lock = threading.Lock()
    running = peak = 0

    def _child(*args, **kwargs):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.2)
        with lock:
            running -= 1
        return {"verdict": "ok", "message": ""}

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _child)

    async def _drive():
        return await asyncio.gather(*(evaluate_async({}, {}) for _ in range(6)))

    assert all(v.kind == "ok" for v in asyncio.run(_drive()))
    # Two by design. The bounds let it be tuned without letting the pool go serial or unbounded.
    assert 2 <= peak <= 4


def test_the_callers_context_variables_travel_into_the_pool():
    """`asyncio.to_thread` copies them (the request id in the logs among them);
    `run_in_executor` does not, so the pool helper does it itself."""
    import contextvars

    marker = contextvars.ContextVar("marker", default="unset")

    async def _drive():
        marker.set("from-the-request")
        return await schema_evaluation.run_in_pool(marker.get)

    assert asyncio.run(_drive()) == "from-the-request"
