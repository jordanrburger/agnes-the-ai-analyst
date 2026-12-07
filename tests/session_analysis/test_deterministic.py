from datetime import UTC, datetime

import pytest

from src.session_analysis.deterministic import compute_deterministic, failure_signatures, is_probe
from src.session_analysis.record import ConversationRecord, Message, ToolResult


def _record(**overrides):
    base = dict(
        source="chat",
        thread_id="t1",
        conversation_start=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        conversation_end=datetime(2026, 9, 1, 10, 5, tzinfo=UTC),
        transcript="user: hi\nassistant: hello",
        messages=(Message("user", "hi"), Message("assistant", "hello.")),
        turn_count=1,
        message_count=2,
        tool_call_count=0,
        tool_names=(),
        tool_error_count=0,
        last_run_status="ok",
        error_types=(),
        explicit_feedback_rating=None,
        total_tokens=100,
        total_cost=0.001,
        primary_model="test-model",
    )
    base.update(overrides)
    return ConversationRecord(**base)


def test_tool_counts_by_name():
    facets = compute_deterministic(_record(tool_names=("query", "query", "list"), tool_call_count=3))
    assert facets.tool_count_by_name == {"query": 2, "list": 1}
    assert set(facets.tools_used) == {"query", "list"}


def test_contains_code_detects_sql():
    facets = compute_deterministic(_record(transcript="try SELECT id FROM users WHERE x=1"))
    assert facets.contains_code is True


def test_contains_code_detects_python_def():
    facets = compute_deterministic(_record(transcript="def handler(x):\n    return x"))
    assert facets.contains_code is True


def test_contains_code_false_for_prose():
    facets = compute_deterministic(_record(transcript="Please summarise last quarter for me."))
    assert facets.contains_code is False


def test_last_message_role_and_flow_ok():
    facets = compute_deterministic(_record())
    assert facets.last_message_role == "assistant"
    assert facets.assistant_responded_after_last_tool is True
    assert facets.final_assistant_message_complete is True


def test_abrupt_end_after_tool():
    rec = _record(messages=(Message("user", "go"), Message("tool", "{...}")), tool_call_count=1)
    facets = compute_deterministic(rec)
    assert facets.last_message_role == "tool"
    assert facets.assistant_responded_after_last_tool is False


def test_incomplete_final_assistant_message():
    rec = _record(messages=(Message("user", "go"), Message("assistant", "Let me start by")))
    facets = compute_deterministic(rec)
    assert facets.final_assistant_message_complete is False


def test_very_short_conversation_scores_abandonment():
    facets = compute_deterministic(_record(turn_count=1, tool_call_count=0))
    assert facets.is_very_short_conversation is True
    assert facets.abandonment_risk_score == 0.7


def test_very_long_conversation_scores_abandonment():
    facets = compute_deterministic(_record(turn_count=25))
    assert facets.is_very_long_conversation is True
    assert facets.abandonment_risk_score == 0.5


def test_normal_conversation_has_zero_abandonment_risk():
    facets = compute_deterministic(_record(turn_count=6, tool_call_count=2))
    assert facets.is_very_short_conversation is False
    assert facets.is_very_long_conversation is False
    assert facets.abandonment_risk_score == 0.0


def test_language_falls_back_to_und_without_detector(monkeypatch):
    import src.session_analysis.deterministic as det

    monkeypatch.setattr(det, "_detect_language", lambda text: None)
    assert compute_deterministic(_record()).conversation_language == "und"


@pytest.mark.parametrize(
    "text,expected",
    [
        # A suffix test flagged these: "error" ends in "or", "breathe" in
        # "the". Both are finished sentences.
        ("That returned an error", True),
        ("Take a breathe", True),
        ("I will now", True),
        ("The value is four", True),
        # Genuinely dangling words.
        ("Let me start by", False),
        ("the config is for", False),
        ("I checked the logs and", False),
        # Punctuation still matches as a character, not a word.
        ("Checking,", False),
        ("Here is the plan:", False),
    ],
)
def test_completion_check_matches_whole_words_not_suffixes(text, expected):
    """`final_assistant_message_complete` must not call a finished reply
    truncated because its last word happens to END with a dangling one."""
    from src.session_analysis.deterministic import _final_message_complete

    assert _final_message_complete(text) is expected


def _single_turn(text, **overrides):
    return _record(messages=(Message("user", text), Message("assistant", "OK.")), **overrides)


@pytest.mark.parametrize(
    "text",
    [
        "hi",
        "Hello there!",
        "hey agnes",
        "Ahoj",
        "Are you there?",
        "hi, are you there?",
        "is this working",
        "testing 1 2 3",
        "ping",
        "Reply with exactly: OK",
        "Reply with exactly the word PONG.",
        '"hello"',
    ],
)
def test_is_probe_flags_greetings_echo_and_connectivity_checks(text):
    assert is_probe(_single_turn(text)) is True


@pytest.mark.parametrize(
    "text",
    [
        "hi, can you show me revenue by month",
        "hello how many orders do we have",
        "test the snapshot for orders",
        "Respond with only yes or no: is churn up?",
        "reply with exactly: the quick brown fox jumps over",
        "what is our MRR?",
        "hi " + "x" * 120,
    ],
)
def test_is_probe_leaves_real_requests_alone(text):
    assert is_probe(_single_turn(text)) is False


def test_is_probe_requires_a_single_turn_with_no_tools_feedback_or_error():
    assert is_probe(_single_turn("hi", tool_call_count=1, tool_names=("query",))) is False
    assert is_probe(_single_turn("hi", explicit_feedback_rating=-1)) is False
    assert is_probe(_single_turn("hi", last_run_status="error")) is False
    two_turns = _record(messages=(Message("user", "hi"), Message("assistant", "Hello."), Message("user", "hi")))
    assert is_probe(two_turns) is False


def test_failure_signatures_name_the_code_and_the_tool_that_returned_it():
    record = _record(
        tool_results=(
            ToolResult(
                "unauthorized_tool",
                "Denied by preToolUse hook: The tool call cannot be uniquely paired with its registered execution",
            ),
            ToolResult(
                "mcp__agnes__slack_search",
                'Connection to MCP source "Slack" failed: your sign-in for this source was rejected (HTTP 401). Reconnect it',
            ),
            ToolResult(
                "Bash", "Outbound network to 'example.org' is not in the Agnes egress allowlist. Allowed: 127.0.0.1"
            ),
        ),
        messages=(Message("user", "open it"), Message("assistant", "Open http://app:8000/chat/abc to see it.")),
        public_host="agnes.example.com",
    )
    assert failure_signatures(record) == {
        "unpaired_tool_call": ("unauthorized_tool",),
        "source_401": ("mcp__agnes__slack_search",),
        "foreign_link_host": (),
        "egress_denied": ("Bash",),
    }


def test_links_on_the_public_host_or_the_internet_are_not_foreign_and_analyst_runs_are_not_checked():
    messages = (
        Message("user", "where"),
        Message("assistant", "See https://agnes.example.com/chat/1, https://docs.python.org and http://<your-host>/x."),
    )
    assert failure_signatures(_record(messages=messages, public_host="agnes.example.com")) == {}
    local = (Message("user", "where"), Message("assistant", "It runs on http://localhost:3000"))
    assert failure_signatures(_record(source="analyst", messages=local)) == {}
    callbacks = (
        Message("user", "how do I log in"),
        Message(
            "assistant",
            "The CLI opens **http://localhost:1717/OauthRedirect** and http://127.0.0.1:8085/callback?code=x, "
            "then http://localhost:8085/oauth2/callback.",
        ),
    )
    assert failure_signatures(_record(messages=callbacks, public_host="agnes.example.com")) == {}
    relay = (Message("user", "settings?"), Message("assistant", "Open http://127.0.0.1:41234/agnes-api/callback"))
    assert failure_signatures(_record(messages=relay, public_host="agnes.example.com")) == {"foreign_link_host": ()}


def test_a_no_tool_claim_counts_only_in_a_turn_that_neither_searched_nor_hit_another_code():
    claim = Message("assistant", "None of my available tools can change that.", turn_id="t1")
    assert failure_signatures(_record(messages=(Message("user", "do it", turn_id="t1"), claim))) == {
        "claimed_no_tool": ()
    }
    searched = _record(messages=(claim,), tool_results=(ToolResult("ToolSearch", "[]", turn_id="t1"),))
    assert failure_signatures(searched) == {}
    blocked = _record(
        messages=(Message("assistant", "I can't open that link from here.", turn_id="t2"),),
        tool_results=(ToolResult("Bash", "egress denied: example.org", turn_id="t2"),),
    )
    assert failure_signatures(blocked) == {"egress_denied": ("Bash",)}
    searched_elsewhere = _record(messages=(claim,), tool_results=(ToolResult("ToolSearch", "[]", turn_id="t0"),))
    assert failure_signatures(searched_elsewhere) == {"claimed_no_tool": ()}
    needless = Message("assistant", "None of my tools are needed; here is the answer.", turn_id="t3")
    assert failure_signatures(_record(messages=(needless,))) == {}
    unavailable = Message("assistant", "None of my tools are available for this.", turn_id="t4")
    assert failure_signatures(_record(messages=(unavailable,))) == {"claimed_no_tool": ()}


def test_a_missing_upload_read_counts_only_when_the_path_is_under_uploads():
    missing = "File does not exist. Note: your current working directory is /work."
    record = _record(
        tool_results=(
            ToolResult("Read", missing, input='{"file_path": "/work/uploads/report.xlsx"}'),
            ToolResult("Glob", missing, input='{"file_path": "/work/notes.md"}'),
        )
    )
    assert failure_signatures(record) == {"upload_missing": ("Read",)}
