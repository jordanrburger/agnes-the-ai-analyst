from __future__ import annotations

import json

from tests.test_chat_upstream_rate_limit_copy import _run_js


def _copy(kind: str, message: str = "", opts: dict | None = None) -> str:
    return _run_js(
        f"process.stdout.write(JSON.stringify(M.chatErrorCopy({json.dumps(message)}, {json.dumps(kind)}, {json.dumps(opts)})));"
    )


def _tone(kind: str, message: str = "") -> str:
    return _run_js(f"process.stdout.write(JSON.stringify(M.chatErrorTone({json.dumps(message)}, {json.dumps(kind)})));")


def test_a_rate_limited_frame_names_the_wait():
    text = _copy("rate_limited", "", {"retryAfterSeconds": 18})
    assert "18 seconds" in text
    assert "few minutes" not in text


def test_a_rate_limited_frame_without_a_number_shows_the_servers_sentence():
    sentence = "You are sending messages too quickly. Wait 20 seconds and try again."
    assert _copy("rate_limited", sentence) == sentence


def test_a_rate_limited_frame_with_nothing_still_reads_as_a_wait():
    text = _copy("rate_limited")
    assert "too quickly" in text
    assert "try again" in text.lower()


def test_one_second_is_singular():
    assert "1 second " in _copy("rate_limited", "", {"retryAfterSeconds": 1}) + " "


def test_a_rate_limited_frame_is_a_wait_not_a_fault():
    assert _tone("rate_limited", "Wait 18 seconds") == "warn"


def test_the_senders_hourly_throttle_keeps_its_own_copy():
    assert "faster than this workspace allows" in _copy("rate_limit")


def test_a_run_budget_refusal_is_not_the_monthly_budget():
    text = _copy("run_budget_exhausted", "")
    assert "run budget" in text
    assert "month" not in text


def test_a_run_budget_refusal_is_a_wait_not_a_fault():
    assert _tone("run_budget_exhausted", "") == "warn"


def test_the_monthly_budget_still_says_month():
    assert "month" in _copy("budget_exhausted", "")


def test_a_busy_job_session_shows_the_servers_sentence():
    sentence = "This conversation is running a background agent job. Wait for it to finish, then send your message."
    assert _copy("job_session_busy", sentence) == sentence


def test_a_busy_job_session_is_a_wait_not_a_fault():
    assert _tone("job_session_busy", "Wait for it to finish") == "warn"
