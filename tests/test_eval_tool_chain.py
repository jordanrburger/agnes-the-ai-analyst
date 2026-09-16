"""Tool-call capture and chain grading for the eval harness (#2525).

The harness recorded a transcript as free text (`records.Turn`), so it could
say WHAT an arm answered and never WHICH TOOLS it called to get there. That
blinded it to the failure this module exists to measure: an agent that calls
`fact_search`, stops, and answers from the first hit — the prescribed
`search -> traverse -> cite` chain entered at step 1 and abandoned.

Two halves, tested separately:

- `extract_tool_calls` turns a `GET /api/chat/sessions/{id}/messages` payload
  into an ordered `ToolCall` list. Ordering is the whole point, so the
  schema-v123 `parts` array wins over the positionless `tool_calls` list
  whenever both are present.
- `grade_chain` scores that list against a `ChainSpec`. It must not report a
  false miss on the inline-evidence shortcut: the prompt tells the agent
  `include_claims=1` is an acceptable substitute for a `fact_claims` call,
  so a grader that only looks at tool NAMES would mark a correct run
  incomplete.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx

from scripts.eval.arms import AgnesArm, ChatSurface
from scripts.eval.records import RunRecord, TokenCounts, Turn, read_record, write_record
from scripts.eval.tool_chain import (
    FACT_CHAIN,
    ChainSpec,
    ChainStep,
    ToolCall,
    chain_completion_rate,
    extract_tool_calls,
    grade_chain,
)

# ── extraction ────────────────────────────────────────────────────────────


def test_parts_give_ordered_calls_across_messages():
    messages = [
        {"role": "user", "parts": None, "tool_calls": None},
        {
            "role": "assistant",
            "parts": [
                {"type": "text", "text": "looking"},
                {"type": "tool", "tool": "fact_search", "input": {"q": "Acme"}},
                {"type": "tool", "tool": "fact_neighbors", "input": {"subject_id": "f_1"}},
            ],
        },
        {"role": "assistant", "parts": [{"type": "tool", "tool": "fact_claims", "input": {}}]},
    ]
    calls = extract_tool_calls(messages)
    assert [c.name for c in calls] == ["fact_search", "fact_neighbors", "fact_claims"]
    assert [c.ordinal for c in calls] == [0, 1, 2]
    assert calls[0].arguments == {"q": "Acme"}


def test_parts_win_over_the_positionless_tool_calls_list():
    """A row written after schema v123 carries both. `parts` is ordered and
    `tool_calls` is not, so trusting the latter would invent an order."""
    messages = [
        {
            "role": "assistant",
            "tool_calls": [{"name": "fact_claims"}, {"name": "fact_search"}],
            "parts": [
                {"type": "tool", "tool": "fact_search"},
                {"type": "tool", "tool": "fact_claims"},
            ],
        }
    ]
    assert [c.name for c in extract_tool_calls(messages)] == ["fact_search", "fact_claims"]


def test_falls_back_to_tool_calls_when_parts_is_null():
    """Pre-v123 rows have no `parts`. Recording them in list order is all
    the row can honestly support — better than dropping the calls entirely."""
    messages = [{"role": "assistant", "parts": None, "tool_calls": [{"name": "fact_search", "input": {"q": "x"}}]}]
    calls = extract_tool_calls(messages)
    assert [c.name for c in calls] == ["fact_search"]
    assert calls[0].arguments == {"q": "x"}


def test_non_tool_parts_and_empty_messages_are_ignored():
    assert extract_tool_calls([]) == []
    assert extract_tool_calls([{"role": "assistant", "parts": [{"type": "text", "text": "hi"}]}]) == []


def test_a_part_without_a_tool_name_is_skipped_not_recorded_as_blank():
    messages = [{"role": "assistant", "parts": [{"type": "tool", "input": {}}, {"type": "tool", "tool": "catalog"}]}]
    assert [c.name for c in extract_tool_calls(messages)] == ["catalog"]


# ── chain grading ─────────────────────────────────────────────────────────


def _calls(*names: str) -> list[ToolCall]:
    return [ToolCall(name=n, ordinal=i) for i, n in enumerate(names)]


def test_full_chain_completes():
    r = grade_chain(_calls("fact_search", "fact_neighbors", "fact_claims"), FACT_CHAIN)
    assert r.entered is True
    assert r.completed is True
    assert r.missing == ()


def test_search_only_enters_but_does_not_complete():
    """The exact live failure: entry fires, nothing else does."""
    r = grade_chain(_calls("fact_search"), FACT_CHAIN)
    assert r.entered is True
    assert r.completed is False
    assert r.missing == ("traverse", "cite")


def test_fact_edges_satisfies_traverse():
    r = grade_chain(_calls("fact_search", "fact_edges", "fact_claims"), FACT_CHAIN)
    assert r.completed is True


def test_include_claims_substitutes_for_a_fact_claims_call():
    """`fact_edges(include_claims=1)` returns the quotes inline — the prompt
    explicitly offers this instead of a per-result `fact_claims` call, so
    grading on tool names alone would fail a correct run."""
    calls = [
        ToolCall(name="fact_search", ordinal=0),
        ToolCall(name="fact_edges", ordinal=1, arguments={"include_claims": 1}),
    ]
    r = grade_chain(calls, FACT_CHAIN)
    assert r.completed is True
    assert "cite" not in r.missing


def test_include_claims_zero_does_not_satisfy_cite():
    calls = [
        ToolCall(name="fact_search", ordinal=0),
        ToolCall(name="fact_edges", ordinal=1, arguments={"include_claims": 0}),
    ]
    assert grade_chain(calls, FACT_CHAIN).missing == ("cite",)


def test_a_run_that_never_entered_is_not_a_failed_chain():
    """A pure SQL question should not count against fact-chain completion —
    `entered` False is 'not applicable', which is why the rate below is taken
    over entered runs only."""
    r = grade_chain(_calls("catalog", "query"), FACT_CHAIN)
    assert r.entered is False
    assert r.completed is False


def test_a_step_before_the_entry_call_does_not_count():
    """`fact_claims` cannot cite a search that had not happened yet."""
    r = grade_chain(_calls("fact_claims", "fact_search"), FACT_CHAIN)
    assert r.entered is True
    assert r.missing == ("traverse", "cite")


def test_result_records_the_observed_sequence_for_audit():
    r = grade_chain(_calls("fact_search", "fact_search", "fact_neighbors"), FACT_CHAIN)
    assert r.sequence == ("fact_search", "fact_search", "fact_neighbors")


def test_chain_spec_is_generic_not_hardwired_to_facts():
    """The grader is a mechanism; FACT_CHAIN is one instance of it."""
    spec = ChainSpec(
        name="doc_search",
        entry=frozenset({"collection_get"}),
        steps=(ChainStep(label="scope", tools=frozenset({"collections_search"})),),
    )
    assert grade_chain(_calls("collection_get", "collections_search"), spec).completed is True
    assert grade_chain(_calls("collection_get"), spec).missing == ("scope",)


def test_completion_rate_is_taken_over_entered_runs_only():
    results = [
        grade_chain(_calls("fact_search", "fact_neighbors", "fact_claims"), FACT_CHAIN),
        grade_chain(_calls("fact_search"), FACT_CHAIN),
        grade_chain(_calls("catalog"), FACT_CHAIN),  # never entered — excluded
    ]
    rate = chain_completion_rate(results)
    assert rate.entered == 2
    assert rate.completed == 1
    assert rate.rate == 0.5


def test_completion_rate_is_none_when_nothing_entered():
    """Zero entered runs is undefined, never 0.0 — a rate of 0 would read as
    'the chain always failed' when in fact it was never applicable."""
    rate = chain_completion_rate([grade_chain(_calls("catalog"), FACT_CHAIN)])
    assert rate.entered == 0
    assert rate.rate is None


# ── record round-trip ─────────────────────────────────────────────────────


def test_run_record_persists_tool_calls(tmp_path):
    rec = RunRecord(
        round="R1",
        arm="A4",
        prompt_id="P1",
        run_index=1,
        persona="principal",
        source="api",
        transcript=[Turn(role="user", content="q")],
        started_at="2026-09-16T00:00:00Z",
        completed_at="2026-09-16T00:00:10Z",
        tokens=TokenCounts(input_tokens=10, output_tokens=5),
        turns=1,
        tool_calls=[ToolCall(name="fact_search", ordinal=0, arguments={"q": "Acme"})],
    )
    path = write_record(tmp_path, rec)
    back = read_record(path)
    assert back.tool_calls == [ToolCall(name="fact_search", ordinal=0, arguments={"q": "Acme"})]


def test_run_record_without_tool_calls_still_loads(tmp_path):
    """Records written before this change have no `tool_calls` key — reading
    one must not explode, and must not claim zero calls were observed."""
    rec = RunRecord(
        round="R1",
        arm="A1",
        prompt_id="P1",
        run_index=1,
        persona=None,
        source="manual",
        transcript=[],
        started_at="2026-09-16T00:00:00Z",
        completed_at=None,
        tokens=TokenCounts(),
        turns=0,
    )
    path = write_record(tmp_path, rec)
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["tool_calls"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert read_record(path).tool_calls is None


# ── capture through the A4 surface ────────────────────────────────────────


def _messages_response() -> httpx.Response:
    return httpx.Response(
        200,
        json=[
            {"role": "user", "parts": None, "tool_calls": None},
            {
                "role": "assistant",
                "parts": [
                    {"type": "tool", "tool": "fact_search", "input": {"q": "Acme"}},
                    {"type": "tool", "tool": "fact_claims", "input": {}},
                ],
            },
        ],
    )


def test_chat_surface_captures_tool_calls_from_the_sync_payload():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/responses"):
            return httpx.Response(200, json={"answer": "a", "session_id": "chat-1"})
        assert request.url.path == "/api/chat/sessions/chat-1/messages"
        return _messages_response()

    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    result = surface.ask("hello", token="t", timeout_s=5)
    calls = surface.fetch_tool_calls(result, token="t", timeout_s=5)
    assert [c.name for c in calls] == ["fact_search", "fact_claims"]


def test_chat_surface_finds_the_session_id_inside_a_polled_job():
    """The 202 path returns the job envelope, so `session_id` sits one level
    down under `result` — a reader that only checks the top level captures
    nothing on every async run."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/responses"):
            return httpx.Response(202, json={"job_id": "job-1"})
        if request.url.path.startswith("/api/v1/jobs/"):
            return httpx.Response(200, json={"status": "completed", "result": {"answer": "a", "session_id": "chat-9"}})
        assert request.url.path == "/api/chat/sessions/chat-9/messages"
        return _messages_response()

    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    result = surface.ask("hello", token="t", timeout_s=5)
    assert [c.name for c in surface.fetch_tool_calls(result, token="t", timeout_s=5)] == [
        "fact_search",
        "fact_claims",
    ]


def test_capture_failure_yields_none_not_an_empty_list_and_never_raises():
    """A transcript read that 404s must not fail the run, and must not report
    'no tools were called' — that would be a fabricated regression."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/responses"):
            return httpx.Response(200, json={"answer": "a", "session_id": "chat-1"})
        return httpx.Response(404, text="gone")

    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    result = surface.ask("hello", token="t", timeout_s=5)
    assert surface.fetch_tool_calls(result, token="t", timeout_s=5) is None


def test_no_session_id_means_unobserved():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"answer": "a"})

    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    result = surface.ask("hello", token="t", timeout_s=5)
    assert surface.fetch_tool_calls(result, token="t", timeout_s=5) is None


def test_agnes_arm_attaches_captured_calls_to_the_record(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/responses"):
            return httpx.Response(200, json={"answer": "a", "session_id": "chat-1"})
        return _messages_response()

    monkeypatch.setenv("TOK_PRINCIPAL", "t")
    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    arm = AgnesArm(surface, persona_tokens={"principal": "TOK_PRINCIPAL"})
    rec = arm.run(
        SimpleNamespace(id="P1", text="who owns Acme?"),
        persona="principal",
        run_index=1,
        round_id="R1",
    )
    assert rec.tool_calls is not None
    assert [c.name for c in rec.tool_calls] == ["fact_search", "fact_claims"]
    assert grade_chain(rec.tool_calls, FACT_CHAIN).missing == ("traverse",)


def test_a_malformed_transcript_never_costs_the_run():
    """The capture promise is 'after the answer, never instead of it'. A
    transcript whose rows are not objects must yield `None`, not an
    exception that loses an already-completed run."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/responses"):
            return httpx.Response(200, json={"answer": "a", "session_id": "chat-1"})
        return httpx.Response(200, json=["not-an-object", 42])

    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    result = surface.ask("hello", token="t", timeout_s=5)
    assert surface.fetch_tool_calls(result, token="t", timeout_s=5) == []


def test_extract_skips_non_dict_messages():
    assert extract_tool_calls(["nope", 7, {"parts": [{"type": "tool", "tool": "catalog"}]}]) == [
        ToolCall(name="catalog", ordinal=0)
    ]


# ── MCP namespacing ───────────────────────────────────────────────────────


def test_mcp_namespaced_names_still_match_a_spec():
    """Live transcripts carry `mcp__<server>__<tool>`, not the bare name the
    tool is defined under. Matching on the raw string reported `entered=False`
    on a real run that called `mcp__host__fact_search` — a fabricated
    regression, and the failure mode this module exists to avoid. Observed
    against a live instance, not a fixture."""
    calls = [
        ToolCall(name="mcp__host__fact_search", ordinal=0),
        ToolCall(name="mcp__host__fact_neighbors", ordinal=1),
        ToolCall(name="mcp__host__fact_claims", ordinal=2),
    ]
    r = grade_chain(calls, FACT_CHAIN)
    assert r.entered is True
    assert r.completed is True


def test_the_sequence_keeps_the_name_as_observed():
    """Normalization is for MATCHING only. The audit trail must still say what
    the transcript said, or a reader cannot tell which server served a tool."""
    calls = [ToolCall(name="mcp__host__fact_search", ordinal=0)]
    assert grade_chain(calls, FACT_CHAIN).sequence == ("mcp__host__fact_search",)


def test_namespaced_inline_argument_still_satisfies_a_step():
    calls = [
        ToolCall(name="mcp__host__fact_search", ordinal=0),
        ToolCall(name="mcp__host__fact_edges", ordinal=1, arguments={"include_claims": 1}),
    ]
    assert grade_chain(calls, FACT_CHAIN).completed is True


def test_a_bare_name_is_unaffected_by_normalization():
    assert grade_chain(_calls("fact_search", "fact_edges", "fact_claims"), FACT_CHAIN).completed is True


def test_normalization_does_not_collapse_a_distinct_suffix():
    """`mcp__other__catalog` must not match a spec naming `fact_search`."""
    assert grade_chain([ToolCall(name="mcp__other__catalog", ordinal=0)], FACT_CHAIN).entered is False
