"""An upstream MCP server's `outputSchema` is the UPSTREAM's code, and it never runs in the API process.

The MCP client SDK checks a tool's result against the tool's `outputSchema` (cached from the
upstream's own `tools/list`) with `jsonschema.validate`, in-process, on the event loop, against
jsonschema's default registry. So a hostile or compromised upstream could stall the API with a
catastrophic `pattern` (`re` holds the GIL for the whole match, so no thread helps), burn CPU and
memory with a `$ref`/`anyOf` fan-out that needs no regex, and make the API issue an HTTP GET to an
address of its choosing, or read a local JSON file and apply it as the schema (jsonschema resolves
a `$ref` that is a URL or a `file:` path). `connectors/mcp/bounded_session.py` moves that one check
into `src/schema_evaluation.py`'s child process, and every session Agnes opens is built from it.

Each hostile case here runs the REAL client (`connectors.mcp.client.call_tool_async`, the call
`app/api/mcp_passthrough.py` makes) against a stub upstream over stdio
(`tests/fixtures/hostile_mcp_server.py`), with a heartbeat on the same event loop: its longest
silence is how long the loop could not serve anybody else. The ordinary cases pin what must NOT
change: a satisfied schema passes and a violated one fails in the SDK's own words.
"""

from __future__ import annotations

import ast
import asyncio
import http.server
import inspect
import json
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from connectors.mcp import client as mcp_client
from src import schema_evaluation

STUB = Path(__file__).parent / "fixtures" / "hostile_mcp_server.py"
REPO = Path(__file__).resolve().parent.parent

#: What the hostile cases shrink the evaluation's CPU bound to, how long a bounded call may then
#: take in WALL time (a second of CPU is a second only on an idle host, so this allows for a runner
#: that gives the child a fraction of a core), and the longest the event loop may then stay silent.
#: In-process, each hostile case below blocks the loop for 10 to 26 seconds (Python 3.12, an
#: M-series laptop), so the limit is generous on purpose: what it tells apart is "the loop kept
#: turning" from "the loop waited for the whole evaluation".
_TEST_BOUND_S = 1
_TEST_BUDGET_S = 40
_LONGEST_SILENCE_S = 2.0

_ORDINARY = {
    "output_schema": {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]},
    "structured_content": {"n": 1},
}


@pytest.fixture(autouse=True, scope="module")
def _the_sdk_still_calls_the_hook_we_override():
    """`BoundedClientSession` is dead code the day the SDK stops calling `validate_tool_result` from
    `call_tool` (or renames what it caches), and the hostile tests below would then evaluate their
    schemas in THIS process, for minutes. Say so before any of them runs."""
    from mcp import ClientSession

    wired = "self.validate_tool_result(" in inspect.getsource(ClientSession.call_tool)
    caches = "_tool_output_schemas" in inspect.getsource(ClientSession.__init__)
    if not (wired and caches):
        pytest.fail(
            "the MCP SDK no longer routes `call_tool` through `validate_tool_result` / no longer caches "
            "`_tool_output_schemas`: `connectors/mcp/bounded_session.py` overrides names that are not "
            "used any more, so an upstream's outputSchema is evaluated in-process again. Re-read the "
            "SDK's `ClientSession.call_tool` and move the override before anything else.",
            pytrace=False,
        )


@pytest.fixture(autouse=True)
def _a_process_per_call(monkeypatch):
    """The warm-session pool has its own tests (and its own case below): everywhere else, each
    call gets a stub process of its own."""
    monkeypatch.setenv("AGNES_MCP_SESSION_POOL", "0")


@pytest.fixture
def short_bound(monkeypatch):
    monkeypatch.setattr(schema_evaluation, "EVALUATION_CPU_S", _TEST_BOUND_S)


def _source(spec: dict) -> dict:
    return {
        "transport": "stdio",
        "command": sys.executable,
        "args": [str(STUB), json.dumps(spec)],
        "name": "stub-upstream",
    }


async def _call(spec: dict):
    return await mcp_client.call_tool_async(_source(spec), spec.get("tool", "probe"), {})


def _failure_of(spec: dict) -> str:
    """The one line the passthrough puts in its 502, for a call that must fail."""
    with pytest.raises(Exception) as failure:
        asyncio.run(_call(spec))
    return mcp_client.exc_summary(failure.value)


async def _watched(spec: dict):
    """One call, with a heartbeat on the SAME loop: ``(result or exception, longest silence)``."""
    # A cold first call pays for lazy imports on the loop; do that before the heartbeat starts, so
    # the silence measured is the validation's alone.
    await _call(_ORDINARY)
    gaps: list[float] = []

    async def _beat():
        last = time.monotonic()
        while True:
            await asyncio.sleep(0.02)
            now = time.monotonic()
            gaps.append(now - last)
            last = now

    beat = asyncio.create_task(_beat())
    try:
        try:
            outcome = await _call(spec)
        except Exception as exc:  # noqa: BLE001 — the caller inspects it
            outcome = exc
    finally:
        beat.cancel()
    return outcome, max(gaps)


def _unevaluable(reason: str, tool: str = "probe") -> str:
    return f"RuntimeError: Could not check the structured content returned by tool {tool} against its output schema: {reason}"


def _fan_out_schema(depth: int) -> dict:
    """`anyOf: [d(n-1), d(n-1)]` all the way down: 2**depth evaluations of a schema a kilobyte or
    two long, with no regex anywhere. Depth 18 took 5 s and grew the process by 840 MB (Python 3.12,
    jsonschema 4.26); each level doubles both."""
    defs: dict = {"d0": {"type": "integer"}}
    for i in range(1, depth):
        ref = {"$ref": f"#/$defs/d{i - 1}"}
        defs[f"d{i}"] = {"anyOf": [ref, ref]}
    return {"type": "object", "$defs": defs, "properties": {"x": {"$ref": f"#/$defs/d{depth - 1}"}}}


#: `^(a+)+$` against N 'a's and a '!' doubles per extra character: 6 s at N=28, ~25 s at 30.
_CATASTROPHIC = {
    "output_schema": {"type": "object", "properties": {"x": {"type": "string", "pattern": "^(a+)+$"}}},
    "structured_content": {"x": "a" * 30 + "!"},
}
_FAN_OUT = {"output_schema": _fan_out_schema(19), "structured_content": {"x": "not-an-integer"}}


# ---------------------------------------------------------------------------
# What must not change: an ordinary upstream, and the SDK's own words
# ---------------------------------------------------------------------------


def test_a_result_that_satisfies_its_output_schema_comes_back_untouched():
    result = asyncio.run(_call(_ORDINARY))
    assert result.data == {"n": 1}
    assert result.is_error is False


def test_a_result_that_violates_its_output_schema_fails_in_the_sdks_words():
    summary = _failure_of({**_ORDINARY, "structured_content": {"n": "one"}})
    assert summary.startswith("RuntimeError: Invalid structured content returned by tool probe: ")
    assert "'one' is not of type 'integer'" in summary


def test_a_violation_that_quotes_a_huge_value_is_cut_short():
    """jsonschema's reason quotes the offending value, which the upstream chose, and the error goes on
    to the logs and to the caller's 502. The SDK appended it (and the whole schema) uncut."""
    summary = _failure_of({**_ORDINARY, "structured_content": {"n": "x" * 100_000}})
    assert summary.startswith("RuntimeError: Invalid structured content returned by tool probe: ")
    assert len(summary) < 800


def test_a_schema_that_is_not_json_schema_fails_as_an_invalid_schema():
    summary = _failure_of({**_ORDINARY, "output_schema": {"type": "object", "properties": {"n": {"type": 5}}}})
    assert summary.startswith("RuntimeError: Invalid schema for tool probe: ")


@pytest.mark.parametrize("schema", [{"type": 5}, {"$ref": "#/does/not/exist"}], ids=["type-not-object", "bare-ref"])
def test_an_output_schema_the_protocol_forbids_is_refused_before_anything_evaluates_it(monkeypatch, schema):
    monkeypatch.setattr(
        schema_evaluation,
        "run_subprocess_job",
        lambda *args, **kwargs: pytest.fail("a tools/list the protocol rejects must not reach the evaluator"),
    )
    summary = _failure_of({"output_schema": schema, "structured_content": {"x": 1}})
    assert summary.startswith("ValidationError: 1 validation error for ListToolsResult")


def test_a_tool_that_declares_a_schema_but_returns_no_structured_content_is_refused():
    summary = _failure_of({"output_schema": _ORDINARY["output_schema"]})
    assert summary == "RuntimeError: Tool probe has an output schema but did not return structured content"


def test_a_result_flagged_as_an_error_is_returned_unchecked(monkeypatch):
    """The SDK skips validation for an `isError` result (an error rarely fits the success shape)."""
    monkeypatch.setattr(
        schema_evaluation,
        "run_subprocess_job",
        lambda *args, **kwargs: pytest.fail("an error result must not reach the evaluator"),
    )
    result = asyncio.run(_call({**_ORDINARY, "structured_content": {"n": "one"}, "is_error": True}))
    assert result.is_error is True


def test_a_tool_without_an_output_schema_costs_no_evaluation(monkeypatch):
    monkeypatch.setattr(
        schema_evaluation,
        "run_subprocess_job",
        lambda *args, **kwargs: pytest.fail("no schema, so nothing to evaluate"),
    )
    result = asyncio.run(_call({"structured_content": {"anything": ["goes"]}}))
    assert result.data == {"anything": ["goes"]}


def test_a_tool_the_server_does_not_list_is_passed_through_as_before():
    """The SDK warns and returns the result: it has no schema to check it against."""
    result = asyncio.run(_call({**_ORDINARY, "listed": False, "structured_content": {"n": "one"}}))
    assert result.data == {"n": "one"}


# ---------------------------------------------------------------------------
# The schema is the upstream's: evaluating it must not be able to hurt the API
# ---------------------------------------------------------------------------


def test_the_api_process_never_runs_jsonschema_on_an_upstream_schema(monkeypatch):
    """The direct guard: whatever the SDK is in the middle of, `jsonschema.validate` (what it calls
    on the cached `outputSchema`) is not called in this process. The child has its own interpreter."""
    import jsonschema

    def _never(*args, **kwargs):
        raise AssertionError("an upstream's outputSchema was evaluated in the API process")

    monkeypatch.setattr(jsonschema, "validate", _never)
    assert asyncio.run(_call(_ORDINARY)).data == {"n": 1}


def test_the_check_runs_on_the_evaluation_pool_never_on_the_loop_or_the_default_executor(monkeypatch):
    """Which thread evaluates, not how long the loop was silent: the timing tests below cannot tell a wait
    on the loop from one off it when the bound is shorter than their silence limit, and this can. The
    check must not run on the event loop's thread, and not on the loop's default executor either (shared
    with `/api/health` and the LLM broker): only on the pool `src/schema_evaluation.py` keeps for it."""
    seen: list[tuple[str, bool]] = []
    real_evaluate = schema_evaluation.evaluate

    def _spy(instance, schema):
        try:
            asyncio.get_running_loop()
            on_a_loop = True
        except RuntimeError:
            on_a_loop = False
        seen.append((threading.current_thread().name, on_a_loop))
        return real_evaluate(instance, schema)

    monkeypatch.setattr(schema_evaluation, "evaluate", _spy)
    assert asyncio.run(_call(_ORDINARY)).data == {"n": 1}

    assert len(seen) == 1, "an ordinary result is checked exactly once"
    thread_name, on_a_loop = seen[0]
    assert on_a_loop is False, f"the check ran on the event loop's own thread ({thread_name!r})"
    assert thread_name.startswith("schema-eval"), f"the check ran on {thread_name!r}, not on the evaluation pool"


def test_an_evaluator_that_is_down_refuses_the_result_it_could_not_check(monkeypatch):
    """Nothing was checked, so nothing is handed on: the call fails as every other refusal of a tool
    result does, in words that say the CHECK failed and are never the OS's own (which can carry a
    server path)."""
    monkeypatch.setattr(schema_evaluation, "_EVALUATION_RETRY_PAUSE_S", 0)

    def _cannot_fork(*args, **kwargs):
        raise OSError(11, "Resource temporarily unavailable: /srv/agnes/secret-path")

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", _cannot_fork)
    summary = _failure_of(_ORDINARY)

    assert summary == _unevaluable("the evaluator could not be started")
    assert "secret-path" not in summary


def test_the_shared_pool_being_full_refuses_the_result_it_could_not_check(monkeypatch):
    """The admission limit is shared with `response_format` checks (`src/schema_evaluation.py`):
    filling it — from ANY caller, not just other MCP calls — refuses a tool result the same clean
    way an evaluator that is down does, instead of queueing the call without bound (a hostile or
    merely busy upstream could otherwise exhaust memory with queued results the two workers have
    not reached yet)."""
    monkeypatch.setattr(schema_evaluation, "_EVALUATION_ADMISSION_LIMIT", 0)
    summary = _failure_of(_ORDINARY)

    assert summary == _unevaluable("too many evaluations are waiting")


def test_a_catastrophic_pattern_fails_the_call_inside_the_bound_and_the_loop_keeps_turning(short_bound):
    started = time.monotonic()
    outcome, longest_silence = asyncio.run(_watched(_CATASTROPHIC))

    assert longest_silence < _LONGEST_SILENCE_S, f"the event loop was silent for {longest_silence:.1f} s"
    assert time.monotonic() - started < _TEST_BUDGET_S
    assert isinstance(outcome, Exception), "the call must fail, not return the unchecked result"
    assert mcp_client.exc_summary(outcome) == _unevaluable(
        f"it did not finish within {_TEST_BOUND_S} seconds of CPU time"
    )


def test_a_reference_fan_out_fails_the_call_inside_the_bound_and_the_loop_keeps_turning(short_bound):
    started = time.monotonic()
    outcome, longest_silence = asyncio.run(_watched(_FAN_OUT))

    assert longest_silence < _LONGEST_SILENCE_S, f"the event loop was silent for {longest_silence:.1f} s"
    assert time.monotonic() - started < _TEST_BUDGET_S
    assert isinstance(outcome, Exception), "the call must fail, not return the unchecked result"
    assert mcp_client.exc_summary(outcome) == _unevaluable(
        f"it did not finish within {_TEST_BOUND_S} seconds of CPU time"
    )


def test_a_hostile_schema_on_a_warm_pooled_session_fails_the_same_way(short_bound, monkeypatch):
    """stdio sources are pooled by default (`connectors/mcp/session_pool.py` builds its own session),
    so this is the shape most upstreams are reached in."""
    from connectors.mcp import session_pool

    monkeypatch.setenv("AGNES_MCP_SESSION_POOL", "1")

    async def _drive():
        try:
            return await _watched(_CATASTROPHIC)
        finally:
            await session_pool.close_all()

    outcome, longest_silence = asyncio.run(_drive())

    assert longest_silence < _LONGEST_SILENCE_S, f"the event loop was silent for {longest_silence:.1f} s"
    assert isinstance(outcome, Exception)
    assert mcp_client.exc_summary(outcome) == _unevaluable(
        f"it did not finish within {_TEST_BOUND_S} seconds of CPU time"
    )


def test_the_passthrough_route_answers_a_502_while_the_api_loop_keeps_turning(seeded_app, short_bound):
    """The route the symptom was reported on: `POST /api/mcp/passthrough/tools/{id}/call`, with an
    upstream whose schema is hostile. The caller gets the 502 every failed forward gets, and a
    heartbeat on the API's own loop shows nobody else waited for it."""
    import httpx

    from src.db import get_system_db
    from src.repositories.mcp_sources import MCPSourceRepository
    from src.repositories.tool_registry import PASSTHROUGH, ToolRegistryRepository

    conn = get_system_db()
    try:
        sources, tools = MCPSourceRepository(conn), ToolRegistryRepository(conn)
        for source_id, tool_name, spec in (
            ("src_hostile", "lookup", {**_CATASTROPHIC, "tool": "lookup"}),
            ("src_ordinary", "warmup", {**_ORDINARY, "tool": "warmup"}),
        ):
            sources.upsert(
                id=source_id,
                name=f"{source_id}-upstream",
                transport="stdio",
                command=sys.executable,
                args=[str(STUB), json.dumps(spec)],
            )
            tools.upsert(
                tool_id=f"{source_id}-upstream.{tool_name}",
                source_id=source_id,
                original_name=tool_name,
                exposed_name=tool_name,
                mode=PASSTHROUGH,
                description="stub",
            )
    finally:
        conn.close()

    headers = {"Authorization": f"Bearer {seeded_app['admin_token']}"}

    async def _drive():
        gaps: list[float] = []

        async def _beat():
            last = time.monotonic()
            while True:
                await asyncio.sleep(0.02)
                now = time.monotonic()
                gaps.append(now - last)
                last = now

        transport = httpx.ASGITransport(app=seeded_app["client"].app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # A first request through a cold route pays for lazy imports on the loop: do that
            # before the heartbeat starts, so the silence measured is the validation's alone.
            warm = await client.post(
                "/api/mcp/passthrough/tools/src_ordinary-upstream.warmup/call", json={"arguments": {}}, headers=headers
            )
            assert warm.status_code == 200, warm.text
            beat = asyncio.create_task(_beat())
            try:
                response = await client.post(
                    "/api/mcp/passthrough/tools/src_hostile-upstream.lookup/call",
                    json={"arguments": {}},
                    headers=headers,
                )
            finally:
                beat.cancel()
        return response, max(gaps)

    response, longest_silence = asyncio.run(_drive())

    assert longest_silence < _LONGEST_SILENCE_S, f"the API's event loop was silent for {longest_silence:.1f} s"
    assert response.status_code == 502, response.text
    assert response.json()["detail"] == "upstream call failed: " + _unevaluable(
        f"it did not finish within {_TEST_BOUND_S} seconds of CPU time", tool="lookup"
    )


def test_a_reference_to_a_url_is_never_fetched():
    """jsonschema answers a `$ref` that is a URL with a blocking GET (no timeout), so an upstream
    could make the API request any address it can reach, and hold the loop behind a server that
    never answers."""
    hits: list[str] = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            body = b'{"type": "string"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/schema.json"
        summary = _failure_of(
            {"output_schema": {"type": "object", "properties": {"x": {"$ref": url}}}, "structured_content": {"x": 1}}
        )
    finally:
        server.shutdown()
        server.server_close()

    assert hits == []
    assert summary.startswith(_unevaluable(""))


def test_a_reference_to_a_local_file_is_never_read(tmp_path):
    """jsonschema reads a `file:` reference and applies the file as the schema."""
    target = tmp_path / "schema.json"
    target.write_text('{"type": "string"}')
    summary = _failure_of(
        {
            "output_schema": {"type": "object", "properties": {"x": {"$ref": target.as_uri()}}},
            "structured_content": {"x": 1},
        }
    )
    assert summary.startswith(_unevaluable(""))
    assert "is not of type" not in summary, "the file was read and applied as the schema"


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "object", "$ref": "#/does/not/exist"},
        {"type": "object", "properties": {"x": {"$ref": "#/$defs/missing"}}},
    ],
    ids=["pointer-to-nowhere", "missing-definition"],
)
def test_a_schema_that_cannot_be_evaluated_fails_as_the_same_kind_of_error(schema):
    """The SDK lets whatever jsonschema raised for these escape as it is; the call now fails the
    way every other refusal of a tool result does."""
    summary = _failure_of({"output_schema": schema, "structured_content": {"x": 1}})
    assert summary.startswith(_unevaluable(""))


# ---------------------------------------------------------------------------
# Every session Agnes opens is a bounded one
# ---------------------------------------------------------------------------


def _sdk_session_uses(source: str) -> tuple[list[int], list[int]]:
    """Where ``source`` builds the SDK's own ``ClientSession`` or derives from it: ``(construction lines,
    subclass lines)``. Any spelling of the import counts: ``ClientSession(...)``, ``mcp.ClientSession(...)``,
    ``session.ClientSession(...)`` and an ``import ... as`` alias. A guard against an accident, not against
    someone set on dodging it."""
    tree = ast.parse(source)
    names = {"ClientSession"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "mcp":
            names.update(alias.asname for alias in node.names if alias.name == "ClientSession" and alias.asname)

    def _name(expr: ast.expr) -> str | None:
        return getattr(expr, "id", None) or getattr(expr, "attr", None)

    constructions = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call) and _name(n.func) in names]
    subclasses = [
        n.lineno for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and any(_name(b) in names for b in n.bases)
    ]
    return constructions, subclasses


@pytest.mark.parametrize(
    ("source", "constructions", "subclasses"),
    [
        ("from mcp import ClientSession\nClientSession(r, w)\n", [2], []),
        ("from mcp import ClientSession as S\nS(r, w)\n", [2], []),
        ("import mcp\nmcp.ClientSession(r, w)\n", [2], []),
        ("from mcp.client import session\nsession.ClientSession(r, w)\n", [2], []),
        (
            "from mcp import ClientSession\nasync def f():\n    async with ClientSession(r, w) as s:\n        pass\n",
            [3],
            [],
        ),
        ("from mcp import ClientSession\nclass Mine(ClientSession):\n    pass\n", [], [2]),
        ("from mcp import ClientSession\ndef f(s: ClientSession) -> ClientSession:\n    return s\n", [], []),
        ("from connectors.mcp.bounded_session import BoundedClientSession\nBoundedClientSession(r, w)\n", [], []),
    ],
    ids=["plain", "aliased", "attribute", "module-attribute", "async-with", "subclass", "annotation-only", "bounded"],
)
def test_the_guard_below_sees_every_spelling_of_building_the_sdks_session(source, constructions, subclasses):
    """A guard that cannot fail is worth nothing: pin what it catches, and what it must leave alone."""
    assert _sdk_session_uses(source) == (constructions, subclasses)


def test_no_module_builds_or_extends_the_sdks_own_client_session():
    """The check lives in `BoundedClientSession`, so a new transport that constructs the SDK's
    `ClientSession` directly, or a second subclass that does not derive from the bounded one, would
    quietly bring the in-process evaluation back."""
    allowed_subclass = REPO / "connectors" / "mcp" / "bounded_session.py"
    offenders = []
    for top in ("app", "src", "connectors", "cli", "services"):
        for path in sorted((REPO / top).rglob("*.py")):
            if "tests" in path.relative_to(REPO).parts:
                continue
            constructions, subclasses = _sdk_session_uses(path.read_text(encoding="utf-8"))
            offenders += [f"{path.relative_to(REPO)}:{line} builds it" for line in constructions]
            if path != allowed_subclass:
                offenders += [f"{path.relative_to(REPO)}:{line} subclasses it" for line in subclasses]
    assert not offenders, (
        "use `connectors.mcp.bounded_session.BoundedClientSession` instead of the SDK's ClientSession "
        f"(it evaluates an upstream's outputSchema in-process): {offenders}"
    )
