import re

from src.session_telemetry.codex import events_from_logs, is_codex
from src.session_telemetry.otlp import decode_logs
from tests.session_telemetry_fixtures import batches, fixture_dir


def _events():
    return events_from_logs([r for s, b in batches("codex_basic") if s == "logs" for r in decode_logs(b)])


def test_service_name_detection():
    assert is_codex("codex_exec") and is_codex("codex-cli") and not is_codex("claude-code")


def test_tokens_equal_the_total_the_client_printed():
    out = (fixture_dir("codex_basic") / "client.out").read_text()
    printed = int(re.sub(r"\D", "", re.search(r"tokens used\s*\n\s*([^\n]+)", out).group(1)))
    usage = [e for e in _events() if e.kind == "usage"]
    assert sum(e.input_tokens + e.output_tokens for e in usage) == printed


def test_transcript_has_prompt_tool_call_result_and_answer():
    kinds = {e.kind for e in _events()}
    assert {"prompt", "tool_call", "tool_result", "response"} <= kinds
    answers = [e.content for e in _events() if e.kind == "response"]
    assert answers[-1].strip() == "The colour of the door is teal."


def test_session_id_is_the_conversation_id():
    out = (fixture_dir("codex_basic") / "client.out").read_text()
    sid = re.search(r"session id: ([0-9a-f-]+)", out).group(1)
    assert {e.client_session_id for e in _events()} == {sid}
