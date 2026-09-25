"""Tests for cli/upgrade_status.py — silent self-upgrade failure surfacing (#478).

Covers the persistence primitive (counter increments on failure, resets on
success), the `should_warn` threshold (>=3), and the banner emission via the
root callback warning ONCE on the next NON-quiet command while staying silent
under --quiet."""

import json

import pytest
from typer.testing import CliRunner

from cli import upgrade_status as us
from cli.main import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _tmp_config(tmp_path, monkeypatch):
    """Redirect `_config_dir()` to a tmp dir so the on-disk status file is
    isolated per test. Also silence the version probe so the only stderr
    line under test is the upgrade-failure warning."""
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
    monkeypatch.delenv("AGNES_SELF_UPGRADE_IN_PROGRESS", raising=False)
    yield tmp_path


def _status(tmp_path) -> dict:
    p = tmp_path / "upgrade_status.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


# --- persistence primitive --------------------------------------------------


def test_failure_increments_counter(_tmp_config):
    us.record_outcome(success=False)
    assert us.consecutive_failures() == 1
    us.record_outcome(success=False)
    assert us.consecutive_failures() == 2
    s = _status(_tmp_config)
    assert s["last_outcome"] == "failure"
    assert isinstance(s["last_attempt_ts"], (int, float))


def test_success_resets_counter(_tmp_config):
    us.record_outcome(success=False)
    us.record_outcome(success=False)
    us.record_outcome(success=False)
    assert us.consecutive_failures() == 3
    us.record_outcome(success=True)
    assert us.consecutive_failures() == 0
    assert _status(_tmp_config)["last_outcome"] == "success"


def test_should_warn_threshold_is_three(_tmp_config):
    for _ in range(2):
        us.record_outcome(success=False)
    assert us.should_warn() is False  # 2 failures — below threshold
    us.record_outcome(success=False)
    assert us.should_warn() is True  # 3 failures — at threshold


def test_read_status_tolerates_missing_and_malformed(_tmp_config):
    assert us.read_status() == {}
    (_tmp_config / "upgrade_status.json").write_text("not json {", encoding="utf-8")
    assert us.read_status() == {}
    assert us.consecutive_failures() == 0


def test_format_failure_notice_includes_count(_tmp_config):
    for _ in range(3):
        us.record_outcome(success=False)
    msg = us.format_failure_notice()
    assert "3 times" in msg
    assert "agnes self-upgrade" in msg


# --- banner emission via the root callback ----------------------------------


def test_banner_warns_on_next_non_quiet_command(_tmp_config, monkeypatch):
    """After >=3 silent failures, the next NON-quiet command warns once.

    `_command_is_quiet()` inspects ``sys.argv`` — exactly what the real CLI
    sees (``agnes catalog`` → ``sys.argv == ['agnes', 'catalog']``). The
    CliRunner does not populate ``sys.argv``, so we set it explicitly to
    model the real invocation. `agnes catalog --help` exercises the root
    callback (which fires before --help short-circuits the subcommand)."""
    for _ in range(3):
        us.record_outcome(success=False)
    monkeypatch.setattr("sys.argv", ["agnes", "catalog", "--help"])
    result = runner.invoke(app, ["catalog", "--help"])
    assert "self-upgrade has failed 3 times" in result.stderr


def test_banner_silent_under_quiet(_tmp_config, monkeypatch):
    """--quiet (the SessionStart hook path) must NOT emit the warning."""
    for _ in range(3):
        us.record_outcome(success=False)
    monkeypatch.setattr("sys.argv", ["agnes", "pull", "--quiet"])
    result = runner.invoke(app, ["pull", "--quiet"])
    assert "self-upgrade has failed" not in (result.stderr or "")


def test_banner_silent_below_threshold(_tmp_config, monkeypatch):
    """Two failures is below the N=3 threshold — no warning."""
    us.record_outcome(success=False)
    us.record_outcome(success=False)
    monkeypatch.setattr("sys.argv", ["agnes", "catalog", "--help"])
    result = runner.invoke(app, ["catalog", "--help"])
    assert "self-upgrade has failed" not in (result.stderr or "")


def test_banner_silent_during_self_upgrade_subprocess(_tmp_config, monkeypatch):
    """The smoke-test `agnes --version` runs with the recursion sentinel set;
    it must not emit the failure warning (would pollute the smoke output)."""
    for _ in range(3):
        us.record_outcome(success=False)
    monkeypatch.setattr("sys.argv", ["agnes", "--version"])
    monkeypatch.setenv("AGNES_SELF_UPGRADE_IN_PROGRESS", "1")
    result = runner.invoke(app, ["catalog", "--help"])
    assert "self-upgrade has failed" not in (result.stderr or "")


def test_banner_warns_once_then_stays_silent(_tmp_config, monkeypatch):
    """The warning fires on the NEXT non-quiet command, then stays silent on
    subsequent commands at the same failure level (no spam)."""
    for _ in range(3):
        us.record_outcome(success=False)
    monkeypatch.setattr("sys.argv", ["agnes", "catalog", "--help"])
    first = runner.invoke(app, ["catalog", "--help"])
    assert "self-upgrade has failed 3 times" in first.stderr
    # Second non-quiet command at the same level — no warning.
    second = runner.invoke(app, ["catalog", "--help"])
    assert "self-upgrade has failed" not in (second.stderr or "")


def test_banner_rearms_on_higher_failure_count(_tmp_config, monkeypatch):
    """A fresh failure (count climbs to 4) re-arms the warning so the
    analyst sees the situation is getting worse, not better."""
    for _ in range(3):
        us.record_outcome(success=False)
    monkeypatch.setattr("sys.argv", ["agnes", "catalog", "--help"])
    runner.invoke(app, ["catalog", "--help"])  # warns at 3, marks warned
    assert us.should_warn() is False  # silenced at 3
    us.record_outcome(success=False)  # now 4 failures
    assert us.should_warn() is True
    again = runner.invoke(app, ["catalog", "--help"])
    assert "self-upgrade has failed 4 times" in again.stderr


# --- pending changelog hint (#478 companion: "what's new" after an upgrade) -


def test_successful_upgrade_records_pending_hint(_tmp_config):
    us.record_outcome(success=True, from_version="1.2.0", to_version="1.3.0")
    assert us.pending_changelog_hint() == ("1.2.0", "1.3.0")


def test_no_hint_when_no_upgrade_recorded(_tmp_config):
    assert us.pending_changelog_hint() is None


def test_no_hint_when_version_unchanged(_tmp_config):
    """A no-op success (CLI already current) names the same version on both
    sides — nothing changed, so there is nothing to announce."""
    us.record_outcome(success=True, from_version="1.3.0", to_version="1.3.0")
    assert us.pending_changelog_hint() is None


def test_hint_cleared_after_shown(_tmp_config):
    us.record_outcome(success=True, from_version="1.2.0", to_version="1.3.0")
    us.mark_changelog_hint_shown("1.2.0", "1.3.0")
    assert us.pending_changelog_hint() is None


def test_later_noop_success_does_not_erase_unshown_hint(_tmp_config):
    """A later `record_outcome(success=True)` with no version info (e.g. a
    subsequent 'CLI already current' check) must not silently drop a hint
    nobody has seen yet."""
    us.record_outcome(success=True, from_version="1.2.0", to_version="1.3.0")
    us.record_outcome(success=True)  # e.g. `agnes update`'s own re-check
    assert us.pending_changelog_hint() == ("1.2.0", "1.3.0")


def test_later_failure_does_not_erase_unshown_hint(_tmp_config):
    us.record_outcome(success=True, from_version="1.2.0", to_version="1.3.0")
    us.record_outcome(success=False, reason="network blip")
    assert us.pending_changelog_hint() == ("1.2.0", "1.3.0")


def test_fresh_upgrade_keeps_original_from_while_hint_unshown(_tmp_config):
    """Two self-upgrades land before the analyst's next interactive command
    sees either — the hint keeps announcing the version they're actually
    still running (1.1.0), not the intermediate hop, and only moves the
    destination forward to the latest install."""
    us.record_outcome(success=True, from_version="1.1.0", to_version="1.2.0")
    us.record_outcome(success=True, from_version="1.2.0", to_version="1.3.0")
    assert us.pending_changelog_hint() == ("1.1.0", "1.3.0")


def test_fresh_upgrade_after_shown_hint_starts_a_new_pair(_tmp_config):
    us.record_outcome(success=True, from_version="1.1.0", to_version="1.2.0")
    us.mark_changelog_hint_shown("1.1.0", "1.2.0")
    us.record_outcome(success=True, from_version="1.2.0", to_version="1.3.0")
    assert us.pending_changelog_hint() == ("1.2.0", "1.3.0")


def test_mark_shown_is_a_noop_when_the_pair_moved_on(_tmp_config):
    """Compare-and-set: marking shown for a STALE pair (a second upgrade
    landed between the read and this write) must not touch the newer,
    still-unshown hint."""
    us.record_outcome(success=True, from_version="1.1.0", to_version="1.2.0")
    us.record_outcome(success=True, from_version="1.2.0", to_version="1.3.0")
    # A caller that read the hint before the second upgrade landed tries to
    # mark the now-stale (1.1.0, 1.2.0) pair shown.
    us.mark_changelog_hint_shown("1.1.0", "1.2.0")
    assert us.pending_changelog_hint() == ("1.1.0", "1.3.0")


def test_mark_shown_matching_pair_clears_it(_tmp_config):
    us.record_outcome(success=True, from_version="1.1.0", to_version="1.2.0")
    us.record_outcome(success=True, from_version="1.2.0", to_version="1.3.0")
    us.mark_changelog_hint_shown("1.1.0", "1.3.0")
    assert us.pending_changelog_hint() is None


def test_stage_pending_hint_records_pair_without_touching_outcome(_tmp_config):
    """`stage_pending_hint` (used before spawning the Windows deferred-update
    helper) records only the hint fields -- it must not fabricate a
    last_outcome/consecutive_failures the install hasn't earned yet."""
    us.record_outcome(success=False)  # counter = 1
    us.stage_pending_hint("1.2.0", "1.3.0")
    assert us.pending_changelog_hint() == ("1.2.0", "1.3.0")
    assert us.consecutive_failures() == 1  # untouched


def test_stage_pending_hint_noop_for_same_version(_tmp_config):
    us.stage_pending_hint("1.3.0", "1.3.0")
    assert us.pending_changelog_hint() is None


def test_windows_helper_write_status_preserves_staged_hint(_tmp_config):
    """The detached Windows helper's own success write must not blow away
    the hint `stage_pending_hint` recorded before it was spawned -- the
    concrete bug this pairing of fixes closes."""
    import importlib

    win_helper = importlib.import_module("cli.commands._win_deferred_update")

    us.stage_pending_hint("1.2.0", "1.3.0")
    win_helper._write_status(str(_tmp_config), success=True)

    assert us.pending_changelog_hint() == ("1.2.0", "1.3.0")
    assert us.read_status()["last_outcome"] == "success"


def test_windows_helper_write_status_preserves_hint_on_failure_too(_tmp_config):
    import importlib

    win_helper = importlib.import_module("cli.commands._win_deferred_update")

    us.stage_pending_hint("1.2.0", "1.3.0")
    win_helper._write_status(str(_tmp_config), success=False, reason="verify failed")

    assert us.pending_changelog_hint() == ("1.2.0", "1.3.0")
    s = us.read_status()
    assert s["last_outcome"] == "failure"
    assert s["last_failure_reason"] == "verify failed"


def test_format_changelog_hint_names_both_versions_and_the_command():
    line = us.format_changelog_hint("1.2.0", "1.3.0")
    assert "1.2.0" in line
    assert "1.3.0" in line
    assert "agnes changelog --since 1.2.0" in line
    assert "\n" not in line


# --- format_changelog_hint_compact (statusline's width-capped form) --------


def test_format_changelog_hint_compact_fits_default_budget():
    line = us.format_changelog_hint_compact("1.2.0", "1.3.0")
    assert len(line) <= 80
    assert "1.2.0 -> 1.3.0" in line
    assert "run `agnes changelog --since 1.2.0`" in line


def test_format_changelog_hint_compact_strips_build_stamp():
    line = us.format_changelog_hint_compact("1.2.0+2026.09.100", "1.3.0+2026.09.123")
    assert "+2026.09" not in line
    assert "1.2.0 -> 1.3.0" in line
    assert "--since 1.2.0`" in line


def test_format_changelog_hint_compact_drops_prefix_before_truncating_command():
    """A budget too small for any prefix still returns the intact command --
    never a truncated one."""
    line = us.format_changelog_hint_compact("1.2.0", "1.3.0", max_len=10)
    assert line == "run `agnes changelog --since 1.2.0`"


def test_format_changelog_hint_compact_picks_longest_prefix_that_fits():
    # "Agnes CLI updated 1.2.0 -> 1.3.0: run `agnes changelog --since 1.2.0`"
    # is 71 chars -- fits the default 80 budget, so the full prefix wins.
    line = us.format_changelog_hint_compact("1.2.0", "1.3.0", max_len=80)
    assert line.startswith("Agnes CLI updated 1.2.0 -> 1.3.0: ")


def test_format_changelog_hint_compact_shrinks_prefix_for_long_versions():
    line = us.format_changelog_hint_compact("12.345.6789-rc1", "12.345.6790-rc1", max_len=80)
    assert len(line) <= 80
    assert line == "run `agnes changelog --since 12.345.6789-rc1`"


def test_locked_write_survives_an_unusable_lock_file(tmp_path, monkeypatch):
    """An unwritable config dir makes FileLock raise OSError; the cycle must
    stay best-effort (no exception) instead of breaking the caller."""
    import cli.upgrade_status as us

    monkeypatch.setattr(us, "_config_dir", lambda: tmp_path)

    class _BrokenLock:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            raise PermissionError("read-only")

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(us, "FileLock", _BrokenLock)
    us._locked_read_modify_write(lambda prior: {**prior, "k": 1})
    assert us.read_status() == {"k": 1}
