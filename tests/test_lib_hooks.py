"""Tests for cli/lib/hooks.py:install_claude_hooks.

Current layout: SessionStart has TWO Agnes entries — the detached
``agnes update --quiet`` (the unified convergence: CLI self-upgrade +
workspace template + Agnes-owned hooks/statusLine/commands + marketplace +
data pull) and the synchronous ``agnes statusline --session-start``, which
hands problems from the last update report to the model. SessionEnd has one — the detached ``agnes push``. There is no
``agnes capture-session`` entry (push scans the session folder directly now);
the capture markers survive only so old capture entries get stripped on the
next install/refresh. Old SessionStart forms (the ``self-upgrade; pull``
chain, a standalone ``refresh-marketplace`` entry) are recognised by
``_OUR_COMMAND_MARKERS`` and migrated to the single update entry.
"""

import json
import os
from pathlib import Path

import pytest

from cli.lib.hooks import (
    SESSION_START_CONTEXT_HOOK_CMD,
    install_claude_hooks,
    maybe_refresh_claude_hooks,
    workspace_has_agnes_hooks,
    workspace_has_legacy_hooks,
)


@pytest.fixture(autouse=True)
def _no_developer_cli_config(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path_factory.mktemp("agnes-config")))


def _read_settings(workspace: Path) -> dict:
    return json.loads((workspace / ".claude" / "settings.json").read_text())


def _commands_for(cfg: dict, event: str) -> list[str]:
    return [
        entry["hooks"][0]["command"]
        for entry in cfg["hooks"].get(event, [])
        if entry.get("hooks")
    ]


def test_install_creates_settings_file(tmp_path):
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    starts = _commands_for(cfg, "SessionStart")
    # The detached unified `agnes update` convergence (self-upgrade +
    # workspace + Agnes-owned + marketplace + pull all happen inside it),
    # then the synchronous context hook.
    assert len(starts) == 2
    assert starts[1] == SESSION_START_CONTEXT_HOOK_CMD
    entry = starts[0]
    assert "agnes update --quiet" in entry
    assert entry.startswith("bash -c "), entry
    assert "nohup" in entry  # detached so it never blocks session start
    # No capture-session, no push, no standalone self-upgrade/pull/refresh.
    assert not any("capture-session" in c for c in starts), starts
    assert not any("agnes push" in c for c in starts), starts
    ends = _commands_for(cfg, "SessionEnd")
    assert len(ends) == 1
    assert "agnes push --quiet --client claude-code" in ends[0]
    assert "--workspace . " in ends[0] and "$" not in ends[0]


def test_session_end_has_no_capture_prefix(tmp_path):
    """SessionEnd is just the detached push — no `agnes capture-session`
    prefix, since push now scans the session folder directly."""
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    ends = _commands_for(cfg, "SessionEnd")
    assert len(ends) == 1
    cmd = ends[0]
    assert "capture-session" not in cmd, cmd
    assert "nohup agnes push" in cmd


def test_all_installed_hooks_are_bash_wrapped(tmp_path):
    """Every Agnes-managed SessionStart / SessionEnd entry must be wrapped in
    `bash -c "..."` — Claude Code on Windows runs hook commands directly (no
    shell), so unwrapped `;`/`||`/redirection syntax fails silently."""
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    for cmd in _commands_for(cfg, "SessionStart") + _commands_for(cfg, "SessionEnd"):
        assert cmd.startswith("bash -c "), cmd


def test_install_idempotent(tmp_path):
    install_claude_hooks(tmp_path)
    settings = tmp_path / ".claude" / "settings.json"
    os.utime(settings, ns=(1_000_000_000, 1_000_000_000))
    install_claude_hooks(tmp_path)
    assert settings.stat().st_mtime_ns == 1_000_000_000
    cfg = _read_settings(tmp_path)
    assert len(cfg["hooks"]["SessionStart"]) == 2
    assert len(cfg["hooks"]["SessionEnd"]) == 1


def test_install_replaces_old_da_sync_entries(tmp_path):
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({
        "hooks": {
            "SessionStart": [{"hooks": [{"type": "command", "command": "da sync --quiet"}]}],
            "SessionEnd": [{"hooks": [{"type": "command", "command": "da sync --upload-only --quiet"}]}],
        }
    }))
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    starts = _commands_for(cfg, "SessionStart")
    assert len(starts) == 2
    assert any("agnes update" in c for c in starts)
    assert not any("agnes push" in c for c in starts)
    assert not any("da sync" in c for c in starts)


def test_install_removes_legacy_capture_session_entries(tmp_path):
    """A workspace seeded by an older CLI (CLI-form `agnes capture-session`)
    or by the template (`bash .claude/hooks/capture-session/capture.sh`) must
    have BOTH capture entries stripped on the next install — not left shelling
    out to a deleted helper."""
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({
        "hooks": {
            "SessionStart": [
                {"hooks": [{"type": "command", "command": "bash .claude/hooks/capture-session/capture.sh"}]},
                {"hooks": [{"type": "command", "command": 'bash -c "agnes capture-session 2>/dev/null || true"'}]},
                {"hooks": [{"type": "command", "command": (
                    "agnes self-upgrade --quiet 2>/dev/null || true; "
                    "agnes pull --quiet 2>/dev/null || true"
                )}]},
            ],
            "SessionEnd": [
                {"hooks": [{"type": "command", "command": (
                    'bash -c "agnes capture-session 2>/dev/null || true ; '
                    '( nohup agnes push --quiet </dev/null >/dev/null 2>&1 & ) ; true"'
                )}]},
            ],
        }
    }))
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    starts = _commands_for(cfg, "SessionStart")
    ends = _commands_for(cfg, "SessionEnd")
    assert len(starts) == 2, starts
    assert not any("capture-session" in c for c in starts), starts
    assert any("agnes update" in c for c in starts), starts
    assert len(ends) == 1
    assert "capture-session" not in ends[0], ends
    assert "nohup agnes push" in ends[0]


def test_install_replaces_prior_single_pull_entry(tmp_path):
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({
        "hooks": {
            "SessionStart": [
                {"hooks": [{"type": "command", "command": "agnes pull --quiet 2>/dev/null || true"}]},
            ],
        }
    }))
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    starts = _commands_for(cfg, "SessionStart")
    assert len(starts) == 2
    assert any("agnes update" in c for c in starts)
    assert not any("agnes push" in c for c in starts)


def test_install_migrates_old_entries_to_single_update(tmp_path):
    """The old SessionStart layout (the `self-upgrade; pull` chain + a
    standalone `refresh-marketplace` entry) is collapsed into the single
    `agnes update` entry — marketplace refresh is folded into the
    convergence now, not a separate hook entry."""
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({
        "hooks": {
            "SessionStart": [
                {"hooks": [{"type": "command", "command": (
                    "agnes self-upgrade --quiet 2>/dev/null || true; "
                    "agnes pull --quiet 2>/dev/null || true"
                )}]},
                {"hooks": [{"type": "command", "command": (
                    'bash -c "agnes refresh-marketplace --check 2>/dev/null || true"'
                )}]},
            ],
        }
    }))
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    starts = _commands_for(cfg, "SessionStart")
    assert len(starts) == 2, starts
    assert "agnes update --quiet" in starts[0]
    # No standalone self-upgrade / pull / refresh-marketplace entries remain.
    assert not any(
        ("refresh-marketplace" in c or "agnes self-upgrade" in c) and "agnes update" not in c
        for c in starts
    ), starts


def test_install_preserves_third_party_hooks(tmp_path):
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({
        "hooks": {
            "SessionStart": [{"hooks": [{"type": "command", "command": "echo hi from another tool"}]}],
            "PreToolUse": [{"hooks": [{"type": "command", "command": "echo pre"}]}],
        }
    }))
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    starts = _commands_for(cfg, "SessionStart")
    # Third-party entry stays + the agnes update and context entries are added.
    assert len(starts) == 3
    assert any("echo hi from another tool" in c for c in starts)
    assert any("agnes update" in c for c in starts)
    assert not any("agnes push" in c for c in starts)
    assert cfg["hooks"]["PreToolUse"][0]["hooks"][0]["command"] == "echo pre"


def test_install_handles_invalid_json(tmp_path, capsys):
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text("not valid json {")
    install_claude_hooks(tmp_path)
    captured = capsys.readouterr()
    assert "not valid JSON" in captured.err or "warning" in captured.err.lower()


def test_install_session_start_is_single_detached_update(tmp_path):
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    starts = _commands_for(cfg, "SessionStart")
    updates = [c for c in starts if "agnes update" in c]
    assert len(updates) == 1, starts
    entry = updates[0]
    assert "agnes update --quiet" in entry
    assert entry.startswith("bash -c "), entry
    # Detached + non-blocking, mirroring the SessionEnd push pattern.
    assert "nohup" in entry and "&" in entry
    assert "</dev/null" in entry and ">/dev/null 2>&1" in entry


def test_session_start_context_hook_is_synchronous_and_keeps_stdout(tmp_path):
    """The context hook's stdout IS its output — Claude Code reads the hook
    JSON from it — and its stdin carries the SessionStart payload. Detaching
    it or redirecting either (the pattern every other entry uses) would make
    it silently useless."""
    install_claude_hooks(tmp_path)
    starts = _commands_for(_read_settings(tmp_path), "SessionStart")
    assert starts.count(SESSION_START_CONTEXT_HOOK_CMD) == 1, starts
    cmd = SESSION_START_CONTEXT_HOOK_CMD
    assert cmd.startswith("bash -c "), cmd
    assert "agnes statusline --session-start" in cmd
    assert "nohup" not in cmd and "&" not in cmd
    assert "</dev/null" not in cmd
    assert ">/dev/null" not in cmd.replace("2>/dev/null", ""), "stdout must reach Claude Code"


def test_session_start_context_hook_replaced_not_duplicated(tmp_path):
    """An older spelling of the context entry is ours (the `agnes statusline`
    marker) and is replaced on the next install rather than piling up."""
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({
        "hooks": {
            "SessionStart": [
                {"hooks": [{"type": "command", "command": "agnes statusline --session-start"}]},
            ],
        }
    }))
    install_claude_hooks(tmp_path)
    starts = _commands_for(_read_settings(tmp_path), "SessionStart")
    assert starts == [starts[0], SESSION_START_CONTEXT_HOOK_CMD], starts
    assert "agnes update --quiet" in starts[0]


def test_session_end_push_is_detached(tmp_path):
    """Regression test for the headless-mode SIGTERM bug — the SessionEnd
    push must run detached so the upload child survives the hook subprocess
    being torn down ~1s after launch in `-p` mode."""
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    ends = _commands_for(cfg, "SessionEnd")
    assert len(ends) == 1
    cmd = ends[0]
    assert "agnes push" in cmd
    assert "nohup" in cmd
    assert "&" in cmd
    assert "</dev/null" in cmd
    assert ">/dev/null 2>&1" in cmd
    assert cmd.startswith("bash -c "), cmd


def test_install_writes_statusline_when_absent(tmp_path):
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    assert "statusLine" in cfg
    assert cfg["statusLine"]["type"] == "command"
    assert "agnes statusline" in cfg["statusLine"]["command"]


def test_install_preserves_existing_user_statusline(tmp_path, capsys):
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    user_statusline = {"type": "command", "command": "my-custom-status"}
    settings_path.write_text(json.dumps({"statusLine": user_statusline}))

    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    assert cfg["statusLine"] == user_statusline
    captured = capsys.readouterr()
    assert "statusLine" in captured.err


def test_install_idempotent_when_statusline_already_ours(tmp_path):
    install_claude_hooks(tmp_path)
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    assert "agnes statusline" in cfg["statusLine"]["command"]


def test_install_treats_explicit_null_statusline_as_unconfigured(tmp_path, capsys):
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"statusLine": None}))
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    assert isinstance(cfg["statusLine"], dict)
    assert "agnes statusline" in cfg["statusLine"]["command"]
    captured = capsys.readouterr()
    assert "preserved" not in captured.err


def test_install_treats_empty_statusline_as_unconfigured(tmp_path, capsys):
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"statusLine": ""}))
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    assert isinstance(cfg["statusLine"], dict)
    assert "agnes statusline" in cfg["statusLine"]["command"]
    captured = capsys.readouterr()
    assert "preserved" not in captured.err


def test_install_replaces_old_synchronous_session_end_push(tmp_path):
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({
        "hooks": {
            "SessionEnd": [
                {"hooks": [{"type": "command", "command": "agnes push --quiet 2>/dev/null || true"}]},
            ],
        }
    }))
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    ends = _commands_for(cfg, "SessionEnd")
    assert len(ends) == 1, ends
    assert "nohup" in ends[0], ends


# ---------------------------------------------------------------------------
# permissions.allow — Agnes CLI pre-approval
# ---------------------------------------------------------------------------


def test_install_writes_agnes_permission_allow_rules(tmp_path):
    """`agnes init` seeds `permissions.allow` with both spellings of the
    Agnes CLI rule so Claude Code's auto-mode classifier never pauses on
    `agnes …` commands — explicit allow-rules resolve before the classifier
    runs, and settings live-reload mid-session, so the rules cover the
    remainder of the very session that ran `agnes init`."""
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    allow = cfg["permissions"]["allow"]
    assert "Bash(agnes:*)" in allow
    assert "Bash(agnes *)" in allow


def test_install_permission_rules_idempotent(tmp_path):
    install_claude_hooks(tmp_path)
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    allow = cfg["permissions"]["allow"]
    assert allow.count("Bash(agnes:*)") == 1
    assert allow.count("Bash(agnes *)") == 1


def test_install_preserves_existing_permission_entries(tmp_path):
    """Analyst- or admin-authored permission entries survive the merge —
    the Agnes rules are appended, never a wholesale replace."""
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({
        "permissions": {
            "allow": ["Bash(git status:*)"],
            "deny": ["Read(**/.env)"],
        }
    }), encoding="utf-8")
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    assert "Bash(git status:*)" in cfg["permissions"]["allow"]
    assert "Bash(agnes:*)" in cfg["permissions"]["allow"]
    assert "Bash(agnes *)" in cfg["permissions"]["allow"]
    assert cfg["permissions"]["deny"] == ["Read(**/.env)"]


def test_install_leaves_malformed_permissions_untouched(tmp_path):
    """A `permissions` value we don't understand is preserved verbatim —
    same politeness contract as the statusLine writer."""
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(json.dumps({"permissions": "weird"}), encoding="utf-8")
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    assert cfg["permissions"] == "weird"


def test_install_leaves_malformed_allow_list_untouched(tmp_path):
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text(
        json.dumps({"permissions": {"allow": "not-a-list"}}), encoding="utf-8"
    )
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    assert cfg["permissions"]["allow"] == "not-a-list"


# ---------------------------------------------------------------------------
# workspace_has_agnes_hooks / maybe_refresh_claude_hooks
# ---------------------------------------------------------------------------


def test_workspace_has_agnes_hooks_false_for_missing_settings(tmp_path):
    assert workspace_has_agnes_hooks(tmp_path) is False


def test_workspace_has_agnes_hooks_false_for_empty_settings(tmp_path):
    sp = tmp_path / ".claude" / "settings.json"
    sp.parent.mkdir(parents=True)
    sp.write_text(json.dumps({}), encoding="utf-8")
    assert workspace_has_agnes_hooks(tmp_path) is False


def test_workspace_has_agnes_hooks_false_for_invalid_json(tmp_path):
    sp = tmp_path / ".claude" / "settings.json"
    sp.parent.mkdir(parents=True)
    sp.write_text("not json", encoding="utf-8")
    assert workspace_has_agnes_hooks(tmp_path) is False


def test_workspace_has_agnes_hooks_false_for_third_party_only_hook(tmp_path):
    sp = tmp_path / ".claude" / "settings.json"
    sp.parent.mkdir(parents=True)
    sp.write_text(json.dumps({
        "hooks": {
            "SessionStart": [
                {"hooks": [{"type": "command", "command": "echo hello"}]},
            ],
        }
    }), encoding="utf-8")
    assert workspace_has_agnes_hooks(tmp_path) is False


def test_workspace_has_agnes_hooks_true_for_agnes_hook(tmp_path):
    install_claude_hooks(tmp_path)
    assert workspace_has_agnes_hooks(tmp_path) is True


def test_workspace_has_agnes_hooks_true_for_just_statusline(tmp_path):
    sp = tmp_path / ".claude" / "settings.json"
    sp.parent.mkdir(parents=True)
    sp.write_text(json.dumps({
        "statusLine": {"type": "command", "command": "agnes statusline"},
    }), encoding="utf-8")
    assert workspace_has_agnes_hooks(tmp_path) is True


def test_maybe_refresh_noop_in_non_agnes_directory(tmp_path):
    """Critical safety: `agnes self-upgrade` invoked from a non-Agnes dir
    (e.g. ~/) must NOT create `.claude/settings.json` there."""
    refreshed = maybe_refresh_claude_hooks(tmp_path)
    assert refreshed is False
    assert not (tmp_path / ".claude").exists()


def test_maybe_refresh_migrates_capture_session_workspace(tmp_path):
    """Simulate a workspace seeded with the old capture-session layout
    (CLI-form capture in SessionStart, capture-prefixed SessionEnd, old
    refresh --quiet, no statusLine) and assert maybe_refresh brings it to the
    current scan-based layout: capture entries gone, refresh on --check,
    detached push, statusLine installed."""
    sp = tmp_path / ".claude" / "settings.json"
    sp.parent.mkdir(parents=True)
    sp.write_text(json.dumps({
        "hooks": {
            "SessionStart": [
                {"hooks": [{"type": "command", "command": 'bash -c "agnes capture-session 2>/dev/null || true"'}]},
                {"hooks": [{"type": "command",
                            "command": "agnes self-upgrade --quiet 2>/dev/null || true; "
                                       "agnes pull --quiet 2>/dev/null || true"}]},
                {"hooks": [{"type": "command",
                            "command": 'bash -c "agnes refresh-marketplace --quiet 2>/dev/null || true"'}]},
            ],
            "SessionEnd": [
                {"hooks": [{"type": "command",
                            "command": 'bash -c "agnes capture-session 2>/dev/null || true ; '
                                       '( nohup agnes push --quiet </dev/null >/dev/null 2>&1 & ) ; true"'}]},
            ],
        }
    }), encoding="utf-8")

    refreshed = maybe_refresh_claude_hooks(tmp_path)
    assert refreshed is True

    cfg = _read_settings(tmp_path)
    starts = _commands_for(cfg, "SessionStart")
    assert not any("capture-session" in c for c in starts), starts
    # Old self-upgrade/pull/refresh entries migrate to the single update entry.
    assert any("agnes update --quiet" in c for c in starts), starts
    assert not any("refresh-marketplace" in c for c in starts), starts
    ends = _commands_for(cfg, "SessionEnd")
    assert all("capture-session" not in c for c in ends), ends
    assert any("nohup" in c for c in ends), ends
    assert cfg.get("statusLine", {}).get("command", "").startswith("agnes statusline")


def test_maybe_refresh_preserves_third_party_hooks(tmp_path):
    sp = tmp_path / ".claude" / "settings.json"
    sp.parent.mkdir(parents=True)
    sp.write_text(json.dumps({
        "hooks": {
            "SessionStart": [
                {"hooks": [{"type": "command", "command": "agnes self-upgrade --quiet || true"}]},
                {"hooks": [{"type": "command", "command": "echo hi from another tool"}]},
            ],
        }
    }), encoding="utf-8")
    refreshed = maybe_refresh_claude_hooks(tmp_path)
    assert refreshed is True
    cfg = _read_settings(tmp_path)
    starts = _commands_for(cfg, "SessionStart")
    assert "echo hi from another tool" in starts, starts


# ---------------------------------------------------------------------------
# workspace_has_legacy_hooks — old server-flow detection (#478)
# ---------------------------------------------------------------------------


def _write_legacy_collect_session_settings(workspace: Path) -> None:
    sp = workspace / ".claude" / "settings.json"
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps({
        "hooks": {
            "SessionEnd": [
                {"hooks": [{"type": "command",
                            "command": "python server/scripts/collect_session.py"}]},
            ],
        }
    }), encoding="utf-8")


def test_legacy_hooks_true_for_collect_session_workspace(tmp_path):
    _write_legacy_collect_session_settings(tmp_path)
    assert workspace_has_legacy_hooks(tmp_path) is True
    assert workspace_has_agnes_hooks(tmp_path) is False


def test_legacy_hooks_true_for_server_scripts_session_start(tmp_path):
    sp = tmp_path / ".claude" / "settings.json"
    sp.parent.mkdir(parents=True)
    sp.write_text(json.dumps({
        "hooks": {
            "SessionStart": [
                {"hooks": [{"type": "command",
                            "command": "bash server/scripts/sync_session.sh"}]},
            ],
        }
    }), encoding="utf-8")
    assert workspace_has_legacy_hooks(tmp_path) is True
    assert workspace_has_agnes_hooks(tmp_path) is False


def test_legacy_hooks_false_for_modern_workspace(tmp_path):
    install_claude_hooks(tmp_path)
    assert workspace_has_agnes_hooks(tmp_path) is True
    assert workspace_has_legacy_hooks(tmp_path) is False


def test_legacy_hooks_false_for_mixed_workspace_with_agnes_hooks(tmp_path):
    install_claude_hooks(tmp_path)
    cfg = _read_settings(tmp_path)
    cfg["hooks"].setdefault("SessionEnd", []).append(
        {"hooks": [{"type": "command",
                    "command": "python server/scripts/collect_session.py"}]}
    )
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps(cfg), encoding="utf-8"
    )
    assert workspace_has_agnes_hooks(tmp_path) is True
    assert workspace_has_legacy_hooks(tmp_path) is False


def test_legacy_hooks_false_for_missing_settings(tmp_path):
    assert workspace_has_legacy_hooks(tmp_path) is False


def test_legacy_hooks_false_for_invalid_json(tmp_path):
    sp = tmp_path / ".claude" / "settings.json"
    sp.parent.mkdir(parents=True)
    sp.write_text("not json {", encoding="utf-8")
    assert workspace_has_legacy_hooks(tmp_path) is False


def test_legacy_hooks_false_for_third_party_only(tmp_path):
    sp = tmp_path / ".claude" / "settings.json"
    sp.parent.mkdir(parents=True)
    sp.write_text(json.dumps({
        "hooks": {
            "SessionStart": [
                {"hooks": [{"type": "command", "command": "echo hello"}]},
            ],
        }
    }), encoding="utf-8")
    assert workspace_has_legacy_hooks(tmp_path) is False


def test_command_ownership_learns_the_profile_prefix():
    from cli.lib.hooks import command_is_ours, command_profile
    from cli.lib.user_scope import GLOBAL_UPDATE_HOOK_CMD

    named = 'bash -c "( nohup agnes --profile acme update --quiet </dev/null >/dev/null 2>&1 & ) ; true"'
    assert command_is_ours(named)
    assert command_profile(named) == "acme"
    assert command_is_ours('bash -c "agnes --profile=acme-2 statusline --session-start"')
    assert command_profile('bash -c "agnes --profile=acme-2 statusline --session-start"') == "acme-2"
    assert command_profile(GLOBAL_UPDATE_HOOK_CMD) == "default"
    assert command_is_ours(GLOBAL_UPDATE_HOOK_CMD)
    assert not command_is_ours('bash -c "agnes --profile Evil_Name update --quiet"')
    assert not command_is_ours("echo hi from another tool")


def test_workspace_installer_replaces_profile_prefixed_entries(tmp_path):
    import json

    from cli.lib.hooks import install_claude_hooks

    ws = tmp_path / "ws"
    (ws / ".claude").mkdir(parents=True)
    stale = {
        "hooks": {
            "SessionStart": [
                {"hooks": [{"type": "command", "command": 'bash -c "agnes --profile acme update --quiet"'}]},
                {"hooks": [{"type": "command", "command": "echo third-party"}]},
            ]
        }
    }
    (ws / ".claude" / "settings.json").write_text(json.dumps(stale), encoding="utf-8")
    install_claude_hooks(ws)
    cfg = json.loads((ws / ".claude" / "settings.json").read_text(encoding="utf-8"))
    cmds = [h["command"] for e in cfg["hooks"]["SessionStart"] for h in e["hooks"]]
    assert "echo third-party" in cmds
    assert not any("--profile" in c for c in cmds)


def test_an_older_session_end_push_is_replaced_by_the_workspace_aware_one(tmp_path):
    from cli.lib.hooks import SESSION_END_PUSH_HOOK_CMD

    old = 'bash -c "( nohup agnes push --quiet --client claude-code </dev/null >/dev/null 2>&1 & ) ; true"'
    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"hooks": {"SessionEnd": [{"hooks": [{"type": "command", "command": old}]}]}}))
    install_claude_hooks(tmp_path)
    assert _commands_for(json.loads(settings.read_text()), "SessionEnd") == [SESSION_END_PUSH_HOOK_CMD]


def _advertise(tmp_path, monkeypatch, features):
    from cli.lib.server_features import store_server_features

    config = tmp_path / "agnes"
    config.mkdir(exist_ok=True)
    (config / "config.yaml").write_text("server: http://localhost:9\n", encoding="utf-8")
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(config))
    store_server_features(features)


def test_the_content_policy_hook_follows_the_server_capability(tmp_path, monkeypatch):
    from cli.lib.hooks import CONTENT_POLICY_HOOK_CMD, workspace_has_content_policy_hook
    from cli.lib.server_features import TELEMETRY_HONOURS_CONTENT_EXPORT

    workspace = tmp_path / "workspace"
    _advertise(tmp_path, monkeypatch, {"session-gzip"})
    install_claude_hooks(workspace)
    off = (workspace / ".claude" / "settings.json").read_text()
    assert CONTENT_POLICY_HOOK_CMD not in off
    assert not workspace_has_content_policy_hook(workspace)

    _advertise(tmp_path, monkeypatch, {"session-gzip", TELEMETRY_HONOURS_CONTENT_EXPORT})
    assert maybe_refresh_claude_hooks(workspace)
    assert _commands_for(_read_settings(workspace), "SessionStart")[2] == CONTENT_POLICY_HOOK_CMD
    assert workspace_has_content_policy_hook(workspace)

    _advertise(tmp_path, monkeypatch, {"session-gzip"})
    assert maybe_refresh_claude_hooks(workspace)
    assert (workspace / ".claude" / "settings.json").read_text() == off
