"""cli/lib/user_scope.py — marker splice + user-level hook writers (spec §6.4).

Recovery philosophy under test: on anything unexpected, warn and leave the
user's file untouched. Never rebuild a user-owned file.
"""

import json

from cli.lib.user_scope import (
    RAILS_BEGIN,
    RAILS_END,
    rails_block_state,
    remove_rails_block,
    upsert_rails_block,
)

RAILS = "line one\nline two\n"


def test_upsert_creates_file_and_block(tmp_path):
    md = tmp_path / "CLAUDE.md"
    assert upsert_rails_block(md, RAILS) == "created"
    text = md.read_text(encoding="utf-8")
    assert text.count(RAILS_BEGIN) == 1 and text.count(RAILS_END) == 1
    assert "line one" in text
    assert rails_block_state(md, RAILS) == "ok"


def test_upsert_appends_to_existing_content_untouched(tmp_path):
    md = tmp_path / "CLAUDE.md"
    md.write_text("# my own rules\ndo not touch\n", encoding="utf-8")
    assert upsert_rails_block(md, RAILS) == "created"
    text = md.read_text(encoding="utf-8")
    assert text.startswith("# my own rules\ndo not touch\n")


def test_upsert_replaces_only_inside_markers(tmp_path):
    md = tmp_path / "CLAUDE.md"
    md.write_text(
        f"before\n{RAILS_BEGIN}\nOLD CONTENT\n{RAILS_END}\nafter\n",
        encoding="utf-8",
    )
    assert upsert_rails_block(md, RAILS) == "updated"
    text = md.read_text(encoding="utf-8")
    assert "OLD CONTENT" not in text
    assert text.startswith("before\n") and text.rstrip().endswith("after")
    assert rails_block_state(md, RAILS) == "ok"


def test_upsert_idempotent(tmp_path):
    md = tmp_path / "CLAUDE.md"
    upsert_rails_block(md, RAILS)
    before = md.read_text(encoding="utf-8")
    assert upsert_rails_block(md, RAILS) == "unchanged"
    assert md.read_text(encoding="utf-8") == before


def test_duplicated_markers_leave_file_untouched(tmp_path):
    md = tmp_path / "CLAUDE.md"
    broken = f"{RAILS_BEGIN}\na\n{RAILS_END}\n{RAILS_BEGIN}\nb\n{RAILS_END}\n"
    md.write_text(broken, encoding="utf-8")
    assert upsert_rails_block(md, RAILS) == "skipped_malformed"
    assert md.read_text(encoding="utf-8") == broken
    assert rails_block_state(md, RAILS) == "malformed"


def test_unmatched_marker_leaves_file_untouched(tmp_path):
    md = tmp_path / "CLAUDE.md"
    broken = f"{RAILS_BEGIN}\nno end marker\n"
    md.write_text(broken, encoding="utf-8")
    assert upsert_rails_block(md, RAILS) == "skipped_malformed"
    assert md.read_text(encoding="utf-8") == broken


def test_remove_strips_block_exactly(tmp_path):
    md = tmp_path / "CLAUDE.md"
    md.write_text("mine\n", encoding="utf-8")
    upsert_rails_block(md, RAILS)
    assert remove_rails_block(md) == "removed"
    assert md.read_text(encoding="utf-8") == "mine\n"


def test_remove_absent_and_state_missing(tmp_path):
    md = tmp_path / "CLAUDE.md"
    md.write_text("mine\n", encoding="utf-8")
    assert remove_rails_block(md) == "absent"
    assert rails_block_state(md, RAILS) == "missing"


def test_remove_deletes_file_when_block_was_everything(tmp_path):
    md = tmp_path / "CLAUDE.md"
    upsert_rails_block(md, RAILS)
    assert remove_rails_block(md) == "removed"
    assert not md.exists()


def test_state_drifted_on_stale_content(tmp_path):
    md = tmp_path / "CLAUDE.md"
    upsert_rails_block(md, "old rails\n")
    assert rails_block_state(md, RAILS) == "drifted"


def test_load_global_rails_compact_and_marker_free():
    from cli.lib.user_scope import load_global_rails

    text = load_global_rails()
    assert 5 < len(text.splitlines()) <= 25, "rails block must stay compact (spec §13.3)"
    assert RAILS_BEGIN not in text, "template carries content only, markers are added by the splice"
    assert "agnes catalog" in text and "agnes skills show agnes-data-querying" in text


# ---------------------------------------------------------------------------
# User-level SessionStart hook writers (spec §7.3)
# ---------------------------------------------------------------------------


def _fake_user_settings(tmp_path, monkeypatch, initial):
    settings = tmp_path / "user-claude" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(initial, dict):
        settings.write_text(json.dumps(initial), encoding="utf-8")
    elif isinstance(initial, str):
        settings.write_text(initial, encoding="utf-8")
    monkeypatch.setattr("cli.lib.user_scope.user_settings_path", lambda: settings)
    return settings


def test_install_user_hook_creates_entry_and_is_idempotent(tmp_path, monkeypatch):
    from cli.lib.user_scope import (
        GLOBAL_CONTEXT_HOOK_CMD,
        GLOBAL_UPDATE_HOOK_CMD,
        install_user_session_hook,
        user_session_hook_state,
    )

    settings = _fake_user_settings(tmp_path, monkeypatch, {"env": {"FOO": "1"}})
    assert install_user_session_hook() == "installed"
    cfg = json.loads(settings.read_text(encoding="utf-8"))
    assert cfg["env"] == {"FOO": "1"}, "foreign keys preserved"
    # One entry per command, like the workspace installer: a failing context
    # hook must never suppress the update.
    assert [[h["command"] for h in entry["hooks"]] for entry in cfg["hooks"]["SessionStart"]] == [
        [GLOBAL_UPDATE_HOOK_CMD],
        [GLOBAL_CONTEXT_HOOK_CMD],
    ]
    assert install_user_session_hook() == "unchanged"
    assert user_session_hook_state() == "ok"
    assert user_session_hook_state(GLOBAL_CONTEXT_HOOK_CMD) == "ok"


def test_install_upgrades_a_layer_from_an_older_cli(tmp_path, monkeypatch):
    """A layer an older `agnes global enable` wrote carries only the update
    hook: status reports the context hook missing, and the next convergence
    adds it without duplicating the update entry."""
    from cli.lib.user_scope import (
        GLOBAL_CONTEXT_HOOK_CMD,
        GLOBAL_UPDATE_HOOK_CMD,
        install_user_session_hook,
        user_session_hook_state,
    )

    old = {"hooks": [{"type": "command", "command": GLOBAL_UPDATE_HOOK_CMD}]}
    settings = _fake_user_settings(tmp_path, monkeypatch, {"hooks": {"SessionStart": [old]}})
    assert user_session_hook_state() == "ok"
    assert user_session_hook_state(GLOBAL_CONTEXT_HOOK_CMD) == "missing"

    assert install_user_session_hook() == "installed"
    cfg = json.loads(settings.read_text(encoding="utf-8"))
    cmds = [h["command"] for entry in cfg["hooks"]["SessionStart"] for h in entry["hooks"]]
    assert cmds == [GLOBAL_UPDATE_HOOK_CMD, GLOBAL_CONTEXT_HOOK_CMD]


def test_user_context_hook_differs_from_the_workspace_literal():
    """The dedupe rests on the user-level copy being distinguishable: it
    carries `--user-scope`, the workspace copy does not."""
    from cli.lib.hooks import SESSION_START_CONTEXT_HOOK_CMD
    from cli.lib.user_scope import GLOBAL_CONTEXT_HOOK_CMD

    assert GLOBAL_CONTEXT_HOOK_CMD == SESSION_START_CONTEXT_HOOK_CMD.replace(
        "--session-start", "--session-start --user-scope"
    )


def test_install_preserves_third_party_hooks(tmp_path, monkeypatch):
    from cli.lib.user_scope import install_user_session_hook, remove_user_session_hook

    third_party = {"hooks": [{"type": "command", "command": "echo hello-from-elsewhere"}]}
    settings = _fake_user_settings(tmp_path, monkeypatch, {"hooks": {"SessionStart": [third_party]}})
    install_user_session_hook()
    cfg = json.loads(settings.read_text(encoding="utf-8"))
    assert len(cfg["hooks"]["SessionStart"]) == 3, "third-party + update + context"
    assert remove_user_session_hook() == "removed"
    cfg = json.loads(settings.read_text(encoding="utf-8"))
    cmds = [h["command"] for entry in cfg["hooks"]["SessionStart"] for h in entry["hooks"]]
    assert cmds == ["echo hello-from-elsewhere"]


def test_corrupt_user_settings_left_untouched(tmp_path, monkeypatch):
    from cli.lib.user_scope import install_user_session_hook, remove_user_session_hook, user_session_hook_state

    settings = _fake_user_settings(tmp_path, monkeypatch, "{not json")
    assert install_user_session_hook() == "skipped_malformed"
    assert settings.read_text(encoding="utf-8") == "{not json"
    assert remove_user_session_hook() == "skipped_malformed"
    assert user_session_hook_state() == "malformed"


def test_remove_hook_absent(tmp_path, monkeypatch):
    from cli.lib.user_scope import remove_user_session_hook, user_session_hook_state

    _fake_user_settings(tmp_path, monkeypatch, None)
    assert remove_user_session_hook() == "absent"
    assert user_session_hook_state() == "missing"


def test_user_claude_md_follows_claude_config_dir(tmp_path, monkeypatch):
    """Review finding: the rails path must ride CLAUDE_CONFIG_DIR like the
    settings/hook writers do, or the block lands in a file Claude never reads."""
    import importlib

    import cli.lib.user_scope as us

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "relocated"))
    importlib.reload(us)
    try:
        assert us.user_claude_md_path() == tmp_path / "relocated" / "CLAUDE.md"
    finally:
        monkeypatch.delenv("CLAUDE_CONFIG_DIR")
        importlib.reload(us)


def test_remove_round_trip_preserves_trailing_blank_lines(tmp_path):
    """Review finding: enable→disable must be byte-exact for newline-terminated
    files, including trailing blank lines."""
    md = tmp_path / "CLAUDE.md"
    original = "mine\n\n\n"
    md.write_text(original, encoding="utf-8")
    upsert_rails_block(md, RAILS)
    assert remove_rails_block(md) == "removed"
    assert md.read_text(encoding="utf-8") == original


def test_profile_hook_pairs_coexist(tmp_path, monkeypatch):
    from cli.lib.user_scope import (
        GLOBAL_SESSION_START_CMDS,
        global_context_hook_cmd,
        global_update_hook_cmd,
        install_user_session_hook,
        remove_user_session_hook,
        user_session_hook_state,
    )

    third = {"hooks": [{"type": "command", "command": "echo third-party"}]}
    settings = _fake_user_settings(tmp_path, monkeypatch, {"hooks": {"SessionStart": [third]}})
    assert install_user_session_hook("default") == "installed"
    default_snapshot = settings.read_text(encoding="utf-8")
    for _ in range(3):
        install_user_session_hook("acme")
    cfg = json.loads(settings.read_text(encoding="utf-8"))
    cmds = [h["command"] for e in cfg["hooks"]["SessionStart"] for h in e["hooks"]]
    assert cmds == [
        "echo third-party",
        *GLOBAL_SESSION_START_CMDS,
        global_update_hook_cmd("acme"),
        global_context_hook_cmd("acme"),
    ]
    assert global_update_hook_cmd("acme") == (
        'bash -c "( nohup agnes --profile acme update --quiet </dev/null >/dev/null 2>&1 & ) ; true"'
    )
    assert global_context_hook_cmd("acme") == (
        'bash -c "agnes --profile acme statusline --session-start --user-scope 2>/dev/null ; true"'
    )
    assert global_update_hook_cmd("default") == GLOBAL_SESSION_START_CMDS[0]
    assert user_session_hook_state(global_update_hook_cmd("acme"), "acme") == "ok"
    assert install_user_session_hook("default") == "unchanged"
    assert remove_user_session_hook("acme") == "removed"
    assert settings.read_text(encoding="utf-8") == default_snapshot
    assert user_session_hook_state(global_update_hook_cmd("acme"), "acme") == "missing"
