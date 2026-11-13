from __future__ import annotations

from app.auth.directory_sync.resync import _empty_tally, _message


def _tally(**over):
    return {**_empty_tally("okta", skipped=False), "missing_scope": "okta.users.read", **over}


def test_a_stalled_run_names_the_permission_and_never_says_run_it_again():
    message = _message(_tally(failed=1, blocked=1, remaining=1))
    assert "okta.users.read" in message
    assert "Grant okta.users.read in the provider first" in message
    assert "Run it again" not in message


def test_blocked_people_alone_are_not_remaining_work():
    message = _message(_tally(failed=1, blocked=1))
    assert "not counted as remaining" in message
    assert "Grant" not in message


def test_progress_with_blocked_people_does_not_claim_a_stall():
    assert "Grant" not in _message(_tally(updated=2, blocked=1, remaining=1))
