"""Tool-call capture and chain grading for the eval harness (#2525).

The harness recorded a transcript as free text (`records.Turn`), so it could
say WHAT an arm answered and never WHICH TOOLS it called to get there. That
blinded it to the failure this module exists to measure: an agent that calls
`graph_search`, stops, and answers from the first hit — the prescribed
`search -> traverse -> cite` chain entered at step 1 and abandoned.

Two halves, tested separately:

- `extract_tool_calls` turns a `GET /api/chat/sessions/{id}/messages` payload
  into an ordered `ToolCall` list. Ordering is the whole point, so the
  schema-v123 `parts` array wins over the positionless `tool_calls` list
  whenever both are present.
- `grade_chain` scores that list against a `ChainSpec`. It must not report a
  false miss on the inline-evidence shortcut: the prompt tells the agent
  `include_claims=1` is an acceptable substitute for a `graph_claims` call,
  so a grader that only looks at tool NAMES would mark a correct run
  incomplete.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from scripts.eval.arms import AgnesArm, ChatSurface
from scripts.eval.records import RunRecord, TokenCounts, Turn, read_record, write_record
from scripts.eval.tool_chain import (
    FACT_CHAIN,
    ChainSpec,
    ChainStep,
    MalformedTranscript,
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
                {"type": "tool", "tool": "graph_search", "args": {"q": "Acme"}},
                {"type": "tool", "tool": "graph_neighbors", "args": {"subject_id": "f_1"}},
            ],
        },
        {"role": "assistant", "parts": [{"type": "tool", "tool": "graph_claims", "args": {}}]},
    ]
    calls = extract_tool_calls(messages)
    assert [c.name for c in calls] == ["graph_search", "graph_neighbors", "graph_claims"]
    assert [c.ordinal for c in calls] == [0, 1, 2]
    assert calls[0].arguments == {"q": "Acme"}


def test_parts_win_over_the_positionless_tool_calls_list():
    """A row written after schema v123 carries both. `parts` is ordered and
    `tool_calls` is not, so trusting the latter would invent an order."""
    messages = [
        {
            "role": "assistant",
            "tool_calls": [{"name": "graph_claims"}, {"name": "graph_search"}],
            "parts": [
                {"type": "tool", "tool": "graph_search"},
                {"type": "tool", "tool": "graph_claims"},
            ],
        }
    ]
    assert [c.name for c in extract_tool_calls(messages)] == ["graph_search", "graph_claims"]


def test_falls_back_to_tool_calls_when_parts_is_null():
    """Pre-v123 rows have no `parts`. Recording them in list order is all
    the row can honestly support — better than dropping the calls entirely."""
    messages = [{"role": "assistant", "parts": None, "tool_calls": [{"name": "graph_search", "args": {"q": "x"}}]}]
    calls = extract_tool_calls(messages)
    assert [c.name for c in calls] == ["graph_search"]
    assert calls[0].arguments == {"q": "x"}


def test_arguments_come_from_the_shape_agnes_actually_serves():
    """Pinned against the PRODUCER, not a hand-written fixture.

    The original extractor read `input`; Agnes writes `args`
    (`build_message_parts`), so every live argument arrived as `None` and the
    inline-evidence shortcut below could never fire — a correctly-cited run
    graded as a missing citation. The fixtures missed it because they were
    written from the same wrong assumption, so this test builds its payload
    with the real function instead.
    """
    from app.chat.message_parts import build_message_parts, parts_to_tool_calls

    parts = build_message_parts(
        [
            {"type": "tool_call", "tool": "graph_search", "tool_use_id": "t1", "args": {"q": "Acme"}},
            {"type": "tool_call", "tool": "graph_edges", "tool_use_id": "t2", "args": {"include_claims": 1}},
        ]
    )
    calls = extract_tool_calls([{"role": "assistant", "parts": parts}])
    assert [c.name for c in calls] == ["graph_search", "graph_edges"]
    assert calls[0].arguments == {"q": "Acme"}
    assert grade_chain(calls, FACT_CHAIN).reached == ("traverse", "cite")

    # The legacy projection the pre-`parts` fallback reads uses the same key.
    legacy = [{"role": "assistant", "parts": None, "tool_calls": parts_to_tool_calls(parts)}]
    assert extract_tool_calls(legacy)[1].arguments == {"include_claims": 1}


def test_input_is_still_accepted_as_a_fallback():
    """A transcript exported in the Anthropic tool-use shape keeps working."""
    messages = [{"role": "assistant", "parts": [{"type": "tool", "tool": "graph_search", "input": {"q": "x"}}]}]
    assert extract_tool_calls(messages)[0].arguments == {"q": "x"}


def test_a_non_dict_argument_value_is_dropped_not_carried_into_grading():
    messages = [{"role": "assistant", "parts": [{"type": "tool", "tool": "graph_search", "args": "oops"}]}]
    calls = extract_tool_calls(messages)
    assert calls[0].arguments is None
    assert grade_chain(calls, FACT_CHAIN).entered is True


def test_an_unreadable_container_is_unobserved_not_an_empty_call_list():
    """One rule for the whole module: a structurally broken CONTAINER means we
    do not know what the run called, which is `None` at the capture boundary —
    never `[]`, which asserts the agent called nothing and grades as an
    abandoned chain. Returning a silently short list here while
    `fetch_tool_calls` was careful to say "unobserved" was two answers to one
    question (#2531 review)."""
    for payload in (
        ["not-an-object", 42],
        [{"role": "assistant", "parts": 1}],
        [{"role": "assistant", "tool_calls": 1}],
    ):
        with pytest.raises(MalformedTranscript):
            extract_tool_calls(payload)

    # A readable row that simply holds no call is NOT malformed.
    assert extract_tool_calls([{"role": "user", "parts": None, "tool_calls": None}]) == []


def test_an_unusable_entry_inside_a_readable_list_is_still_skipped():
    """The line sits at the container. A text part, a non-object entry or a
    nameless call inside a well-formed list is a readable payload that holds
    no call there — skipping it is not a guess about what ran."""
    messages = [
        {
            "role": "assistant",
            "parts": [
                {"type": "text", "text": "thinking"},
                "not-a-part",
                {"type": "tool", "args": {}},
                {"type": "tool", "tool": "catalog"},
            ],
        }
    ]
    assert [c.name for c in extract_tool_calls(messages)] == ["catalog"]


def test_grading_survives_a_rehydrated_call_with_junk_arguments():
    """`records.read_record` builds a ToolCall straight from the file, where
    nothing vouches for `arguments`."""
    calls = [ToolCall(name="graph_search", ordinal=0), ToolCall(name="graph_edges", ordinal=1, arguments="nope")]
    assert grade_chain(calls, FACT_CHAIN).missing == ("cite",)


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
    r = grade_chain(_calls("graph_search", "graph_neighbors", "graph_claims"), FACT_CHAIN)
    assert r.entered is True
    assert r.completed is True
    assert r.missing == ()


def test_search_only_enters_but_does_not_complete():
    """The exact live failure: entry fires, nothing else does."""
    r = grade_chain(_calls("graph_search"), FACT_CHAIN)
    assert r.entered is True
    assert r.completed is False
    assert r.missing == ("traverse", "cite")


def test_fact_edges_satisfies_traverse():
    r = grade_chain(_calls("graph_search", "graph_edges", "graph_claims"), FACT_CHAIN)
    assert r.completed is True


def test_include_claims_substitutes_for_a_fact_claims_call():
    """`graph_edges(include_claims=1)` returns the quotes inline — the prompt
    explicitly offers this instead of a per-result `graph_claims` call, so
    grading on tool names alone would fail a correct run."""
    calls = [
        ToolCall(name="graph_search", ordinal=0),
        ToolCall(name="graph_edges", ordinal=1, arguments={"include_claims": 1}),
    ]
    r = grade_chain(calls, FACT_CHAIN)
    assert r.completed is True
    assert "cite" not in r.missing


def test_include_claims_zero_does_not_satisfy_cite():
    calls = [
        ToolCall(name="graph_search", ordinal=0),
        ToolCall(name="graph_edges", ordinal=1, arguments={"include_claims": 0}),
    ]
    assert grade_chain(calls, FACT_CHAIN).missing == ("cite",)


def test_the_steps_must_happen_in_the_prescribed_order():
    """`search -> traverse -> cite` is a SEQUENCE. Grading each step against
    the whole post-entry suffix — as this did until #2531's review — proved
    only that every name occurred at some point, so a citation taken BEFORE
    the traversal completed the chain. It cannot have been citing a traversal
    that had not happened."""
    r = grade_chain(_calls("graph_search", "graph_claims", "graph_neighbors"), FACT_CHAIN)
    assert r.entered is True
    assert r.completed is False
    assert r.missing == ("cite",)
    assert r.reached == ("traverse",)


def test_one_call_may_satisfy_a_step_and_then_the_inline_shortcut():
    """The ordering rule must not break the shortcut it shares a grader with:
    `graph_edges(include_claims=1)` IS the traversal and the citation, in one
    call. A cursor that advanced past it for every step would fail the exact
    run the shortcut exists to bless."""
    calls = [
        ToolCall(name="graph_search", ordinal=0),
        ToolCall(name="graph_edges", ordinal=1, arguments={"include_claims": 1}),
    ]
    r = grade_chain(calls, FACT_CHAIN)
    assert r.completed is True
    assert r.reached == ("traverse", "cite")


def test_a_later_repeat_can_still_complete_a_chain_after_an_out_of_order_start():
    """Order is enforced, not "first occurrence wins": an agent that cites
    early, traverses, then cites again HAS completed the prescribed chain."""
    r = grade_chain(_calls("graph_search", "graph_claims", "graph_neighbors", "graph_claims"), FACT_CHAIN)
    assert r.completed is True


def test_inline_evidence_from_an_unrelated_call_does_not_cite_the_traversal():
    """`include_claims` on a SECOND search returns quotes for that search, not
    for the traversal before it. Accepting the argument on any later call let
    unrelated evidence complete the chain (#2531 review)."""
    calls = [
        ToolCall(name="graph_search", ordinal=0),
        ToolCall(name="graph_neighbors", ordinal=1),
        ToolCall(name="graph_search", ordinal=2, arguments={"include_claims": 1}),
    ]
    r = grade_chain(calls, FACT_CHAIN)
    assert r.completed is False
    assert r.missing == ("cite",)


def test_inline_evidence_on_a_later_traversal_call_still_cites():
    """Scoping must not become "only the call that matched": a second
    traversal carrying the quotes inline is a real citation of a real
    traversal."""
    calls = [
        ToolCall(name="graph_search", ordinal=0),
        ToolCall(name="graph_neighbors", ordinal=1),
        ToolCall(name="graph_edges", ordinal=2, arguments={"include_claims": 1}),
    ]
    assert grade_chain(calls, FACT_CHAIN).completed is True


def test_an_inline_shortcut_must_name_the_tools_it_is_meaningful_on():
    """A spec cannot declare a bare argument shortcut: without naming the
    tools, the grader has no way to tell citing evidence from an unrelated
    call's, which is the defect above in spec form."""
    with pytest.raises(ValueError, match="inline_tools"):
        ChainStep(label="cite", tools=frozenset({"x"}), inline_arguments=frozenset({"include_claims"}))


def test_a_run_that_never_entered_is_not_a_failed_chain():
    """A pure SQL question should not count against fact-chain completion —
    `entered` False is 'not applicable', which is why the rate below is taken
    over entered runs only."""
    r = grade_chain(_calls("catalog", "query"), FACT_CHAIN)
    assert r.entered is False
    assert r.completed is False


def test_a_step_before_the_entry_call_does_not_count():
    """`graph_claims` cannot cite a search that had not happened yet."""
    r = grade_chain(_calls("graph_claims", "graph_search"), FACT_CHAIN)
    assert r.entered is True
    assert r.missing == ("traverse", "cite")


def test_result_records_the_observed_sequence_for_audit():
    r = grade_chain(_calls("graph_search", "graph_search", "graph_neighbors"), FACT_CHAIN)
    assert r.sequence == ("graph_search", "graph_search", "graph_neighbors")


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
        grade_chain(_calls("graph_search", "graph_neighbors", "graph_claims"), FACT_CHAIN),
        grade_chain(_calls("graph_search"), FACT_CHAIN),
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
        tool_calls=[ToolCall(name="graph_search", ordinal=0, arguments={"q": "Acme"})],
    )
    path = write_record(tmp_path, rec)
    back = read_record(path)
    assert back.tool_calls == [ToolCall(name="graph_search", ordinal=0, arguments={"q": "Acme"})]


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
        json={
            "messages": [
                {"role": "user", "parts": None, "tool_calls": None},
                {
                    "role": "assistant",
                    "parts": [
                        {"type": "tool", "tool": "graph_search", "args": {"q": "Acme"}},
                        {"type": "tool", "tool": "graph_claims", "args": {}},
                    ],
                },
            ],
            "next_cursor": None,
        },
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
    assert [c.name for c in calls] == ["graph_search", "graph_claims"]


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
        "graph_search",
        "graph_claims",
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
    assert [c.name for c in rec.tool_calls] == ["graph_search", "graph_claims"]
    assert grade_chain(rec.tool_calls, FACT_CHAIN).missing == ("traverse",)


def test_a_malformed_transcript_never_costs_the_run():
    """The capture promise is 'after the answer, never instead of it'. A
    transcript whose rows are not objects must yield `None` — unobserved, and
    not an exception that loses an already-completed run."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/responses"):
            return httpx.Response(200, json={"answer": "a", "session_id": "chat-1"})
        return httpx.Response(200, json=["not-an-object", 42])

    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    result = surface.ask("hello", token="t", timeout_s=5)
    assert surface.fetch_tool_calls(result, token="t", timeout_s=5) is None


# ── MCP namespacing ───────────────────────────────────────────────────────


def test_mcp_namespaced_names_still_match_a_spec():
    """Live transcripts carry `mcp__<server>__<tool>`, not the bare name the
    tool is defined under. Matching on the raw string reported `entered=False`
    on a real run that called `mcp__host__graph_search` — a fabricated
    regression, and the failure mode this module exists to avoid. Observed
    against a live instance, not a fixture."""
    calls = [
        ToolCall(name="mcp__host__graph_search", ordinal=0),
        ToolCall(name="mcp__host__graph_neighbors", ordinal=1),
        ToolCall(name="mcp__host__graph_claims", ordinal=2),
    ]
    r = grade_chain(calls, FACT_CHAIN)
    assert r.entered is True
    assert r.completed is True


def test_the_sequence_keeps_the_name_as_observed():
    """Normalization is for MATCHING only. The audit trail must still say what
    the transcript said, or a reader cannot tell which server served a tool."""
    calls = [ToolCall(name="mcp__host__graph_search", ordinal=0)]
    assert grade_chain(calls, FACT_CHAIN).sequence == ("mcp__host__graph_search",)


def test_namespaced_inline_argument_still_satisfies_a_step():
    calls = [
        ToolCall(name="mcp__host__graph_search", ordinal=0),
        ToolCall(name="mcp__host__graph_edges", ordinal=1, arguments={"include_claims": 1}),
    ]
    assert grade_chain(calls, FACT_CHAIN).completed is True


def test_a_bare_name_is_unaffected_by_normalization():
    assert grade_chain(_calls("graph_search", "graph_edges", "graph_claims"), FACT_CHAIN).completed is True


def test_normalization_does_not_collapse_a_distinct_suffix():
    """`mcp__other__catalog` must not match a spec naming `graph_search`."""
    assert grade_chain([ToolCall(name="mcp__other__catalog", ordinal=0)], FACT_CHAIN).entered is False


# ── the round reports the chain, not just a file count ────────────────────


def _record(arm: str, tool_calls: list[ToolCall] | None) -> RunRecord:
    return RunRecord(
        round="R1",
        arm=arm,
        prompt_id="P1",
        run_index=1,
        persona=None,
        source="api",
        transcript=[],
        started_at="2026-09-16T00:00:00Z",
        completed_at=None,
        tokens=TokenCounts(),
        turns=1,
        tool_calls=tool_calls,
    )


def test_a_round_reports_chain_completion():
    """`grade_chain` had no caller outside these tests: a round recorded the
    calls and printed a file count, so nothing told an operator the graph was
    entered and abandoned — the whole point of the grader."""
    from scripts.eval.run_eval import chain_summary

    line = chain_summary(
        [
            _record("A4", _calls("graph_search", "graph_neighbors", "graph_claims")),
            _record("A4", _calls("graph_search")),
            _record("A4", _calls("catalog")),  # never entered — excluded
        ]
    )
    assert "fact_graph" in line
    assert "1/2" in line
    assert "50%" in line


def test_an_unobserved_run_is_reported_as_such_not_counted_as_zero_calls():
    """`tool_calls is None` means the transcript could not be read. Folding it
    in as 'called nothing' would manufacture the chain regression that
    `fetch_tool_calls` goes out of its way not to report."""
    from scripts.eval.run_eval import chain_summary

    line = chain_summary([_record("A4", _calls("graph_search", "graph_neighbors", "graph_claims")), _record("A4", None)])
    assert "1/1" in line
    assert "1 unobserved" in line


def test_a_round_that_never_entered_the_chain_says_so_rather_than_printing_zero():
    from scripts.eval.run_eval import chain_summary

    assert "no run entered the chain" in chain_summary([_record("A0", _calls("catalog"))])


def test_capture_returns_none_when_extraction_itself_explodes(monkeypatch):
    """The last line of defence: whatever `extract_tool_calls` does with an
    unforeseen payload, the completed answer must survive it."""
    import scripts.eval.arms as arms_mod

    def boom(_messages):
        raise RuntimeError("unforeseen payload")

    monkeypatch.setattr(arms_mod, "extract_tool_calls", boom)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/responses"):
            return httpx.Response(200, json={"answer": "a", "session_id": "chat-1"})
        return _messages_response()

    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    result = surface.ask("hello", token="t", timeout_s=5)
    assert surface.fetch_tool_calls(result, token="t", timeout_s=5) is None


# ── the credential the A4 arm actually runs on ────────────────────────────


def test_capture_falls_back_to_the_endpoint_an_agent_pat_can_read():
    """An agent PAT is only allowed under `/api/v1/agents/`, `/api/v1/sessions/`
    and `/api/v1/jobs/` (`app/auth/pat_resolver.py`), so the legacy chat
    transcript 401s and every completed run was recorded as unobserved — the
    metric silently absent on the credential the arm is meant to use."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path.endswith("/responses"):
            return httpx.Response(200, json={"answer": "a", "session_id": "chat-1"})
        if request.url.path.startswith("/api/chat/"):
            return httpx.Response(401, json={"detail": "agent_pat_wrong_surface"})
        assert request.url.path == "/api/v1/sessions/chat-1"
        return httpx.Response(
            200,
            json={
                "session_id": "chat-1",
                "messages": [
                    {"role": "user", "tool_calls": None},
                    {
                        "role": "assistant",
                        "tool_calls": [
                            {"tool": "graph_search", "args": {"q": "Acme"}},
                            {"tool": "graph_edges", "args": {"include_claims": 1}},
                        ],
                    },
                ],
            },
        )

    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    result = surface.ask("hello", token="t", timeout_s=5)
    calls = surface.fetch_tool_calls(result, token="t", timeout_s=5)

    assert [c.name for c in calls] == ["graph_search", "graph_edges"]
    assert grade_chain(calls, FACT_CHAIN).completed is True
    # The richer endpoint is still tried first — it is the only one with `parts`.
    assert seen[1] == "/api/chat/sessions/chat-1/messages"


def test_the_richer_transcript_endpoint_wins_when_the_token_can_read_it():
    """A user PAT must not be downgraded to the positionless projection."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path.endswith("/responses"):
            return httpx.Response(200, json={"answer": "a", "session_id": "chat-1"})
        return _messages_response()

    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    result = surface.ask("hello", token="t", timeout_s=5)
    assert [c.name for c in surface.fetch_tool_calls(result, token="t", timeout_s=5)] == [
        "graph_search",
        "graph_claims",
    ]
    assert "/api/v1/sessions/chat-1" not in seen


def test_both_transcript_endpoints_refusing_is_unobserved():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/responses"):
            return httpx.Response(200, json={"answer": "a", "session_id": "chat-1"})
        return httpx.Response(403, text="nope")

    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    result = surface.ask("hello", token="t", timeout_s=5)
    assert surface.fetch_tool_calls(result, token="t", timeout_s=5) is None


# ── one file per run, including per persona ───────────────────────────────


def test_a_second_persona_does_not_overwrite_the_first_ones_record(tmp_path):
    """A round loops personas INSIDE (prompt, run_index), so a filename
    carrying neither meant `associate` silently overwrote `principal` — half
    the round's results gone, and the printed chain rate describing runs the
    directory no longer held (#2531 review)."""
    from scripts.eval.records import iter_records

    for persona in ("principal", "associate"):
        rec = _record("A4", _calls("graph_search"))
        write_record(tmp_path, RunRecord(**{**rec.__dict__, "persona": persona}))

    assert len(list(iter_records(tmp_path, "R1", arm="A4"))) == 2
    assert {p.name for p in (tmp_path / "R1" / "A4").glob("*.json")} == {
        "P1_principal_1.json",
        "P1_associate_1.json",
    }


def test_a_run_without_a_persona_keeps_the_original_filename(tmp_path):
    """Existing artifact trees must not churn for the common single-persona
    case."""
    assert write_record(tmp_path, _record("A0", None)).name == "P1_1.json"


def test_a_persona_with_path_characters_cannot_escape_the_run_directory(tmp_path):
    rec = _record("A4", None)
    path = write_record(tmp_path, RunRecord(**{**rec.__dict__, "persona": "../../etc/passwd"}))
    assert path.parent == tmp_path / "R1" / "A4"
    assert "/" not in path.name


def test_two_personas_that_sanitise_alike_still_get_their_own_file(tmp_path):
    """Sanitising is many-to-one: `sales/eu` and `sales eu` both reduce to
    `sales-eu`, so the second run overwrote the first — the very collision the
    persona component exists to stop, reintroduced one level down."""
    from scripts.eval.records import iter_records

    for persona in ("sales/eu", "sales eu"):
        rec = _record("A4", _calls("graph_search"))
        write_record(tmp_path, RunRecord(**{**rec.__dict__, "persona": persona}))

    assert len(list(iter_records(tmp_path, "R1", arm="A4"))) == 2


def test_a_persona_named_like_a_generated_slug_does_not_steal_its_path(tmp_path):
    """The two forms must not share a namespace. `sales/eu` encodes to
    `sales-eu-8a1a4e26`, and a persona literally NAMED that is safe — so
    without the guard it passed through verbatim onto the same file and one
    of the two runs vanished."""
    from scripts.eval.records import iter_records, persona_slug

    collider = persona_slug("sales/eu")
    assert persona_slug(collider) != collider

    for persona in ("sales/eu", collider):
        rec = _record("A4", _calls("graph_search"))
        write_record(tmp_path, RunRecord(**{**rec.__dict__, "persona": persona}))

    assert len(list(iter_records(tmp_path, "R1", arm="A4"))) == 2


def test_the_slug_is_injective_over_awkward_persona_names():
    """One assertion for the property itself, rather than one example of it."""
    from scripts.eval.records import persona_slug

    personas = [
        "principal",
        "sales-eu",
        "sales/eu",
        "sales eu",
        "sales_eu",
        "sales-eu-8a1a4e26",
        "a" * 50,
        "a" * 51,
        "",
        "///",
    ]
    slugs = [persona_slug(p) for p in personas]
    assert len(set(slugs)) == len(personas), dict(zip(personas, slugs, strict=True))


def test_a_plain_persona_name_is_not_decorated(tmp_path):
    """The digest is for names that needed changing; the common case stays
    readable for whoever is reading the run directory."""
    from scripts.eval.records import persona_slug

    assert persona_slug("principal") == "principal"
    assert persona_slug("sales-eu") == "sales-eu"


def test_a_persona_rerun_retires_the_pre_persona_record(tmp_path):
    """A runs directory written before personas were in the name holds
    `X1_1.json` for the same slot. The qualified write no longer replaces it,
    so without cleanup `iter_records` counted three records for two runs and
    inflated every rate taken over the directory."""
    from scripts.eval.records import iter_records

    legacy = write_record(tmp_path, _record("A4", _calls("graph_search")))
    assert legacy.name == "P1_1.json"

    for persona in ("principal", "associate"):
        rec = _record("A4", _calls("graph_search"))
        write_record(tmp_path, RunRecord(**{**rec.__dict__, "persona": persona}))

    assert not legacy.exists()
    assert len(list(iter_records(tmp_path, "R1", arm="A4"))) == 2


def test_retiring_the_legacy_record_touches_only_its_own_run_slot(tmp_path):
    """Scoped to one exact path, never a glob — another run index, prompt or
    arm is a different attempt and must survive."""
    other_run = write_record(tmp_path, RunRecord(**{**_record("A4", None).__dict__, "run_index": 2}))
    other_prompt = write_record(tmp_path, RunRecord(**{**_record("A4", None).__dict__, "prompt_id": "P2"}))
    other_arm = write_record(tmp_path, _record("A0", None))

    rec = _record("A4", None)
    write_record(tmp_path, RunRecord(**{**rec.__dict__, "persona": "principal"}))

    assert other_run.exists()
    assert other_prompt.exists()
    assert other_arm.exists()


# ── historical traces keep the name the agent actually invoked ─────────────


def test_a_legacy_trace_still_enters_and_completes_the_chain():
    """Review finding: the `fact_*` names stay callable over MCP for a
    release, and stored traces from before the rename keep theirs forever. A
    spec matching only the current spelling marks a historical run "never
    entered", dropping real graph activity out of the completion rate — a
    metric that silently narrows its own denominator is worse than one that
    is absent.
    """
    from scripts.eval.tool_chain import FACT_CHAIN, ToolCall, grade_chain

    calls = [
        ToolCall(name="mcp__host__fact_search", ordinal=0),
        ToolCall(name="mcp__host__fact_neighbors", ordinal=1),
        ToolCall(name="mcp__host__fact_claims", ordinal=2),
    ]
    result = grade_chain(calls, FACT_CHAIN)
    assert result.entered is True, "a pre-rename trace was excluded from the metric"
    assert result.completed is True


def test_a_legacy_inline_citation_still_satisfies_the_cite_step():
    from scripts.eval.tool_chain import FACT_CHAIN, ToolCall, grade_chain

    calls = [
        ToolCall(name="mcp__host__fact_search", ordinal=0),
        ToolCall(name="mcp__host__fact_edges", ordinal=1, arguments={"include_claims": 1}),
    ]
    assert grade_chain(calls, FACT_CHAIN).completed is True


def test_a_mixed_trace_across_the_rename_boundary_still_grades():
    """A sandbox that learned `fact_search` but got `graph_claims` from a
    refreshed tool list — the shape an in-flight upgrade actually produces."""
    from scripts.eval.tool_chain import FACT_CHAIN, ToolCall, grade_chain

    calls = [
        ToolCall(name="mcp__host__fact_search", ordinal=0),
        ToolCall(name="mcp__host__graph_neighbors", ordinal=1),
        ToolCall(name="mcp__host__graph_claims", ordinal=2),
    ]
    assert grade_chain(calls, FACT_CHAIN).completed is True


def test_tool_results_follow_the_cursor_across_every_page(monkeypatch):
    pages = {
        None: {
            "messages": [
                {
                    "role": "assistant",
                    "parts": [
                        {"type": "tool", "tool": "graph_search", "state": "output-available", "result": {"hits": 1}}
                    ],
                }
            ],
            "next_cursor": "c1",
        },
        "c1": {
            "messages": [
                {
                    "role": "assistant",
                    "parts": [
                        {"type": "tool", "tool": "collection_search", "state": "output-available", "result": "B"},
                        {"type": "tool", "tool": "graph_claims", "state": "output-error", "result": "timeout"},
                        {"type": "tool", "tool": "graph_edges", "state": "input-available"},
                    ],
                }
            ],
            "next_cursor": None,
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/responses"):
            return httpx.Response(200, json={"answer": "a", "session_id": "chat-1"})
        assert request.url.params["limit"]
        return httpx.Response(200, json=pages[request.url.params.get("cursor")])

    monkeypatch.setenv("TOK_PRINCIPAL", "t")
    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    rec = AgnesArm(surface, persona_tokens={"principal": "TOK_PRINCIPAL"}).run(
        SimpleNamespace(id="H01", text="q"), persona="principal", run_index=1, round_id="R1"
    )
    assert rec.errors == []
    assert rec.raw["session_id"] == "chat-1"
    assert rec.raw["tool_results"] == [
        {"tool": "graph_search", "content": '{"hits": 1}', "is_error": False},
        {"tool": "collection_search", "content": "B", "is_error": False},
        {"tool": "graph_claims", "content": "timeout", "is_error": True},
    ]


def test_a_refused_transcript_fails_the_run_instead_of_recording_no_results(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/responses"):
            return httpx.Response(200, json={"answer": "a", "session_id": "chat-1"})
        return httpx.Response(401, json={"detail": "agent_pat_wrong_surface"})

    monkeypatch.setenv("TOK_PRINCIPAL", "t")
    surface = ChatSurface("https://agnes.example.com", "eval-agent", transport=httpx.MockTransport(handler))
    rec = AgnesArm(surface, persona_tokens={"principal": "TOK_PRINCIPAL"}).run(
        SimpleNamespace(id="H01", text="q"), persona="principal", run_index=1, round_id="R1"
    )
    assert rec.raw["tool_results"] is None
    assert "not an agent PAT" in rec.errors[0]
