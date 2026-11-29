from __future__ import annotations

import pytest

from app.chat import agent_run_cards, run_context
from app.chat.agent_run_close import run_close_terms
from app.chat.sources import extract_run_report, strip_run_report_block
from app.chat.structured_output import validate
from src.agent_runs import HEADLINE_MAX_CHARS, report_for, run_report

FENCE = '```run_report\n{"kind": "findings", "headline": "Revenue is up 4% on last week"}\n```'


@pytest.mark.parametrize(
    ("status", "summary", "reported", "expected"),
    [
        ("failed", None, {"kind": "none", "headline": "x"}, ("problem", "x")),
        ("needs_input", "It asked.", None, ("question", "It asked.")),
        ("needs_attention", "Done.", {"kind": "findings"}, ("question", "Done.")),
        ("cancelled", None, None, ("none", None)),
        ("succeeded", "Two tables changed.", None, ("findings", "Two tables changed.")),
        ("succeeded", None, None, ("none", None)),
        ("succeeded", "Long.", {"kind": "none", "headline": "Nothing new"}, ("none", "Nothing new")),
        ("succeeded", "Long.", {"kind": "bogus"}, ("findings", "Long.")),
        ("running", "x", None, (None, None)),
    ],
)
def test_report_for_maps_status_and_the_runs_own_words(status, summary, reported, expected):
    assert report_for(status, summary, reported) == expected


def test_a_headline_is_one_line_within_the_limit():
    kind, headline = report_for("succeeded", "ok", {"kind": "findings", "headline": "word " * 100})
    assert kind == "findings"
    assert "\n" not in headline and len(headline) <= HEADLINE_MAX_CHARS


def test_a_clipped_headline_leaves_no_markup_open():
    _, headline = report_for("failed", None, {"headline": "Export failed—**43 invoices" + " missing ids" * 20 + "**"})
    assert headline.startswith("Export failed—43 invoices") and "*" not in headline
    assert headline.endswith("…") and len(headline) <= HEADLINE_MAX_CHARS
    assert report_for("failed", None, {"headline": "**Short** one"}) == ("problem", "**Short** one")


def test_run_report_prefers_the_stored_values_then_derives():
    assert run_report({"report_kind": "none", "headline": None, "status": "succeeded", "summary": "x"}) == (
        "none",
        None,
    )
    assert run_report({"status": "failed", "summary": None}) == ("problem", None)


def test_a_success_closed_before_reports_were_recorded_is_not_called_a_finding():
    kind, headline = run_report({"status": "succeeded", "summary": "No account crossed the churn threshold yesterday."})
    assert kind is None
    assert headline == "No account crossed the churn threshold yesterday."
    assert run_report({"status": "succeeded", "summary": None}) == ("none", None)


def test_the_fence_is_read_and_stripped():
    answer = f"Revenue grew.\n\n{FENCE}"
    assert extract_run_report(answer) == {"kind": "findings", "headline": "Revenue is up 4% on last week"}
    assert strip_run_report_block(answer) == "Revenue grew."
    assert extract_run_report("no fence") is None
    assert extract_run_report("```run_report\nnot json\n```") is None


def test_the_fence_does_not_break_a_schedules_own_schema():
    schema = {"type": "json_schema", "schema": {"type": "object", "properties": {"n": {"type": "integer"}}}}
    answer = f'Prose.\n\n{FENCE}\n\n```json\n{{"n": 3}}\n```'
    ok, parsed, error = validate(answer, schema)
    assert (ok, parsed, error) == (True, {"n": 3}, None)


def _terms(status="completed", answer="Revenue grew.\n\n" + FENCE, **extra):
    job = {"id": "j1", "kind": "agent_response", "payload_json": {}}
    result = {"answer": answer, "session_id": None, "usage": {}, **extra}
    return run_close_terms(job, status, result=result)


def test_closing_a_run_records_what_the_run_reported():
    status, fields = _terms()
    assert status == "succeeded"
    assert fields["report_kind"] == "findings"
    assert fields["headline"] == "Revenue is up 4% on last week"
    assert fields["summary"] == "Revenue grew."


def test_closing_without_a_report_falls_back_on_the_summary():
    _status, fields = _terms(answer="Two tables changed. More below.")
    assert (fields["report_kind"], fields["headline"]) == ("findings", "Two tables changed.")


def test_a_quiet_report_stays_quiet():
    quiet = '```run_report\n{"kind": "none", "headline": "Nothing new"}\n```'
    _status, fields = _terms(answer=f"All as before.\n\n{quiet}")
    assert fields["report_kind"] == "none"


def test_a_failed_close_is_a_problem_whatever_it_said():
    status, fields = run_close_terms(
        {"id": "j1", "kind": "agent_response", "payload_json": {}}, "failed", result={}, error="boom"
    )
    assert status == "failed"
    assert fields["report_kind"] == "problem"


def test_conversation_windows_hand_each_moment_to_one_conversation():
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    t0 = datetime(2026, 10, 1, tzinfo=UTC)
    old = SimpleNamespace(id="a", started_at=t0)
    mid = SimpleNamespace(id="b", started_at=t0 + timedelta(days=2))
    newest = SimpleNamespace(id="c", started_at=t0 + timedelta(days=5))
    windows = agent_run_cards.conversation_windows([newest, old, mid])
    first = t0 - agent_run_cards.FIRST_WINDOW_LOOKBACK
    assert windows == {
        "a": (first, mid.started_at),
        "b": (mid.started_at, newest.started_at),
        "c": (newest.started_at, None),
    }
    assert agent_run_cards.window_containing(windows, t0 - timedelta(days=9)) == "a"
    assert agent_run_cards.window_containing(windows, first - timedelta(days=1)) is None
    assert agent_run_cards.window_containing(windows, mid.started_at) == "b"
    assert agent_run_cards.window_containing(windows, t0 + timedelta(days=30)) == "c"


def test_run_context_roundtrips_and_names_the_run():
    run = {
        "id": "run_1",
        "status": "succeeded",
        "summary": "Revenue grew.",
        "headline": "Up 4%",
        "report_kind": "findings",
        "outcome_json": {"revenue": 4},
    }
    text = run_context.compose(run, ["report.xlsx"], "Why?")
    payload, question = run_context.split(text)
    assert question == "Why?"
    assert payload["run_id"] == "run_1" and payload["headline"] == "Up 4%" and payload["files"] == ["report.xlsx"]
    assert "revenue" in payload["outcome"]
    assert run_context.split("plain question") is None


def test_files_skip_helper_scripts_and_link_to_the_session():
    entries = [{"name": "report.xlsx", "path": "outputs/report.xlsx"}, {"name": "build.py", "path": "outputs/build.py"}]
    files = agent_run_cards.run_files("sess_1", entries)
    assert [f["name"] for f in files] == ["report.xlsx"]
    assert files[0]["url"] == "/api/chat/sessions/sess_1/files/download?path=outputs%2Freport.xlsx"
    assert files[0]["kind"] == "table"


def test_errors_are_put_in_plain_words_the_way_the_web_does():
    plain = agent_run_cards.plain_error
    assert plain("notion: 401 Unauthorized. No sign-in for this user.")["text"] == "No sign-in for you."
    ai = plain("engine turn failed: 503: kai_integration_not_configured")
    assert (ai["text"], ai["cause"]) == ("The AI service isn't set up on this workspace.", "ai_setup")
    assert plain("engine: 500 Internal Server Error")["cause"] == "unavailable"
    assert plain("could not reach host: ENOTFOUND")["cause"] == "connection"
    assert plain("") is None


def test_a_private_run_without_a_report_still_counts_as_findings():
    from unittest.mock import patch

    with patch("src.source_access.session_audience.is_private", return_value=True):
        status, fields = _terms(answer="Two tables changed. More below.", session_id="s1")
    assert fields["summary"] is None and fields["report_kind"] == "findings"


def test_a_failure_card_carries_the_real_fix():
    failed = {"status": "failed", "error_code": None, "error_message": "notion: 401 Unauthorized. Sign in again."}
    issue = {"kind": "expired", "name": "Notion", "href": "/me/connections?source=notion"}
    error = agent_run_cards.run_error(failed, "problem", lambda: issue)
    assert error["text"] == "Sign in again."
    assert error["fix"] == {"label": "Reconnect Notion", "href": "/me/connections?source=notion"}
    ai = {"status": "failed", "error_message": "engine turn failed: 503: kai_integration_not_configured"}
    error = agent_run_cards.run_error(ai, "problem", lambda: issue)
    assert error["fix"] == {"label": agent_run_cards.AI_SETUP_FIX, "href": None}


def test_a_question_card_keeps_the_agents_own_words():
    asked = "Two entities posted for the first time this month: NL02 and PL01. Include them?"
    error = agent_run_cards.run_error({"status": "needs_input", "attention_reason": asked}, "question")
    assert error is not None and error["text"] == asked
