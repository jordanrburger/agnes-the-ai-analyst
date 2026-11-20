from __future__ import annotations

from app.auth.directory_sync.resync import _empty_tally, _message


def _tally(**over):
    return {**_empty_tally("okta", skipped=False), "missing_scope": "okta.users.read", **over}


def test_blocked_people_name_the_permission_and_are_never_work_to_run_again():
    stalled = _message(_tally(failed=1, blocked=1, remaining=1))
    assert "Grant okta.users.read in the provider first" in stalled
    assert "Run it again" not in stalled
    assert "first:" not in _message(_tally(failed=1, blocked=1))
    assert "first:" not in _message(_tally(updated=2, blocked=1, remaining=1))
