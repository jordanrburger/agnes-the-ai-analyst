"""Tests for `agnes pull` Typer wrapper."""

import json
from unittest.mock import patch

import pytest

from tests._cli import CliRunner

# CI-safety: Typer/rich emits ANSI escapes in --help output. Strip before asserts.
_ANSI_RE = __import__("re").compile(r"\x1b\[[0-9;]*m")


def _clean(s: str) -> str:
    return _ANSI_RE.sub("", s)


from cli.commands.pull import pull_app  # noqa: E402

runner = CliRunner()


class _FakePullResult:
    """Minimal duck-typed PullResult so the legacy-hook nudge tests don't
    depend on a live server / real manifest."""

    tables_updated = 0
    parquets_total = 0
    rules_count = 0
    duration_s = 0.0
    errors: list = []
    stack_sync = None
    # Added in #594 (data-package prune): the human-readable pull summary
    # reads `result.tables_removed`, so the fake must carry the field too.
    tables_removed = 0


def _write_legacy_settings(workspace):
    sp = workspace / ".claude" / "settings.json"
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(
        json.dumps(
            {
                "hooks": {
                    "SessionEnd": [
                        {"hooks": [{"type": "command", "command": "python server/scripts/collect_session.py"}]},
                    ],
                }
            }
        ),
        encoding="utf-8",
    )


_NUDGE = "outdated hook layout"


def _run_pull_in(workspace, monkeypatch, args):
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(workspace))
    monkeypatch.setenv("AGNES_SERVER", "http://server.test:8000")
    monkeypatch.setenv("AGNES_TOKEN", "tok")
    with patch("cli.commands.pull.run_pull", return_value=_FakePullResult()):
        return runner.invoke(pull_app, args)


def test_pull_nudges_on_legacy_hooks(tmp_path, monkeypatch):
    """A legacy-hook workspace gets exactly one stderr nudge pointing at
    `agnes init`."""
    _write_legacy_settings(tmp_path)
    result = _run_pull_in(tmp_path, monkeypatch, [])
    assert result.exit_code == 0
    err = _clean(result.stderr or "")
    assert _NUDGE in err
    assert "agnes init" in err
    # Emitted exactly once.
    assert err.count(_NUDGE) == 1


def test_pull_no_nudge_on_modern_workspace(tmp_path, monkeypatch):
    """A modern `agnes init` workspace gets no nudge (no double-nudge)."""
    from cli.lib.hooks import install_claude_hooks

    install_claude_hooks(tmp_path)
    result = _run_pull_in(tmp_path, monkeypatch, [])
    assert result.exit_code == 0
    assert _NUDGE not in _clean(result.stderr or "")


def test_pull_nudge_suppressed_under_quiet(tmp_path, monkeypatch):
    """`--quiet` (the SessionStart hook path) stays silent — no nudge."""
    _write_legacy_settings(tmp_path)
    result = _run_pull_in(tmp_path, monkeypatch, ["--quiet"])
    assert result.exit_code == 0
    assert _NUDGE not in _clean(result.stderr or "")


def test_pull_help():
    result = runner.invoke(pull_app, ["--help"])
    assert result.exit_code == 0
    assert "--quiet" in _clean(result.output)
    assert "--json" in _clean(result.output)
    assert "--dry-run" in _clean(result.output)


class _FailingPullResult:
    """Duck-typed PullResult with one per-table failure recorded — mirrors a
    real `run_pull` outcome where a table failed hash verification on every
    attempt (#596). Drives the exit-code assertions below."""

    tables_updated = 0
    tables_removed = 0
    parquets_total = 1
    rules_count = 0
    duration_s = 0.1
    errors = [{"table": "kbc_project", "error": "hash mismatch: expected aaa, got bbb"}]
    stack_sync = None


def _run_failing_pull_in(workspace, monkeypatch, args):
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(workspace))
    monkeypatch.setenv("AGNES_SERVER", "http://server.test:8000")
    monkeypatch.setenv("AGNES_TOKEN", "tok")
    with patch("cli.commands.pull.run_pull", return_value=_FailingPullResult()):
        return runner.invoke(pull_app, args)


def test_pull_exits_nonzero_on_table_failure_normal_path(tmp_path, monkeypatch):
    """#596: a forced per-table failure must exit 1 (was 0) on the normal
    human-readable path, with the warning still rendered to stderr."""
    from cli.lib.hooks import install_claude_hooks

    install_claude_hooks(tmp_path)  # modern workspace, no legacy nudge
    result = _run_failing_pull_in(tmp_path, monkeypatch, [])
    assert result.exit_code == 1, "partial pull must exit non-zero"
    assert "hash mismatch" in _clean(result.stderr or "")


def test_pull_exits_nonzero_on_table_failure_quiet_path(tmp_path, monkeypatch):
    """#596: the silent SessionStart-hook path (`--quiet`) must also exit 1 on
    a table failure — the canonical hook's `|| true` is what swallows it, not
    a hidden exit 0."""
    result = _run_failing_pull_in(tmp_path, monkeypatch, ["--quiet"])
    assert result.exit_code == 1
    assert "warn" in _clean(result.stderr or "")


def test_pull_exits_nonzero_on_table_failure_json_path(tmp_path, monkeypatch):
    """#596: the `--json` path must emit the summary dict (so consumers can
    read `errors`) AND exit 1."""
    result = _run_failing_pull_in(tmp_path, monkeypatch, ["--json"])
    assert result.exit_code == 1, "json path must exit non-zero on errors"
    # The JSON object is still emitted before the non-zero exit.
    payload = json.loads(_clean(result.stdout).strip())
    assert payload["errors"], "json output must carry the error list"
    assert payload["errors"][0]["table"] == "kbc_project"


def test_pull_exits_zero_when_no_errors(tmp_path, monkeypatch):
    """Counterpart: a clean pull (no errors) still exits 0 on every path —
    the non-zero exit must be gated strictly on `result.errors`."""
    from cli.lib.hooks import install_claude_hooks

    install_claude_hooks(tmp_path)
    assert _run_pull_in(tmp_path, monkeypatch, []).exit_code == 0
    assert _run_pull_in(tmp_path, monkeypatch, ["--quiet"]).exit_code == 0
    assert _run_pull_in(tmp_path, monkeypatch, ["--json"]).exit_code == 0


def test_pull_empty_manifest_explains_zero_tables(tmp_path, monkeypatch):
    """#754: an empty manifest with no transport/server errors (real
    `run_pull` reaches this branch only when the manifest fetch itself
    succeeded — see `cli/lib/pull.py:run_pull` step 1) must print an
    explanatory line distinguishing "nothing granted/registered" from a
    transport failure, instead of the bare pre-fix
    "Updated 0 tables (0 total)." with zero context."""
    from cli.lib.hooks import install_claude_hooks

    install_claude_hooks(tmp_path)
    result = _run_pull_in(tmp_path, monkeypatch, [])
    assert result.exit_code == 0
    out = _clean(result.stdout)
    assert "no tables" in out.lower() or "nothing" in out.lower()
    # Post-#356 the actionable hint is the data-package/stack flow, not
    # per-table grants — the message must point at `agnes stack browse`.
    assert "stack browse" in out.lower()
    assert "data package" in out.lower() or "data_package" in out.lower()


def test_pull_empty_manifest_silent_under_quiet(tmp_path, monkeypatch):
    """The explanatory line is a non-error UX nicety — must NOT print under
    `--quiet` (the SessionStart hook path stays silent on success)."""
    result = _run_pull_in(tmp_path, monkeypatch, ["--quiet"])
    assert result.exit_code == 0
    assert result.stdout.strip() == ""


def test_pull_empty_manifest_silent_under_json(tmp_path, monkeypatch):
    """`--json` output stays machine-readable — no extra prose line mixed
    into the JSON payload."""
    result = _run_pull_in(tmp_path, monkeypatch, ["--json"])
    assert result.exit_code == 0
    json.loads(_clean(result.stdout).strip())  # must still parse cleanly


class TestPullErrorRendering:
    """`PullResult.errors` entries are dicts built at the failure site; the
    CLI used to print them with an f-string, so an analyst whose download
    403'd got a Python repr:

        warn: {'table': 'orders', 'error': "Client error '403 Forbidden' ..."}
    """

    def test_table_error_renders_as_prose(self):
        from cli.commands.pull import format_pull_error

        line = format_pull_error({"table": "orders", "error": "Client error '403 Forbidden' for url '...'"})
        assert not line.startswith("{")
        assert "'table'" not in line
        assert line == "orders: Client error '403 Forbidden' for url '...'"

    def test_stage_and_package_shapes_render(self):
        from cli.commands.pull import format_pull_error

        assert format_pull_error({"stage": "manifest", "error": "boom"}) == "manifest: boom"
        assert format_pull_error({"package": "sales", "name": "orders", "error": "nope"}) == "orders sales: nope"

    def test_unknown_shape_falls_back_to_str(self):
        from cli.commands.pull import format_pull_error

        assert format_pull_error("plain string") == "plain string"
        assert format_pull_error({"weird": 1}) == str({"weird": 1})

    @pytest.mark.parametrize("args", [pytest.param(["--quiet"], id="quiet"), pytest.param([], id="interactive")])
    def test_both_warn_sites_render_the_error_as_prose(self, tmp_path, monkeypatch, args):
        class _ForbiddenPullResult(_FailingPullResult):
            errors = [{"table": "orders", "error": "Client error '403 Forbidden'"}]

        monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path))
        monkeypatch.setenv("AGNES_SERVER", "http://server.test:8000")
        monkeypatch.setenv("AGNES_TOKEN", "tok")
        with patch("cli.commands.pull.run_pull", return_value=_ForbiddenPullResult()):
            result = runner.invoke(pull_app, args)
        err = _clean(result.stderr or "")
        assert "warn: orders: Client error '403 Forbidden'" in err
        assert "{'table'" not in err


class TestPullRevealsWorkspace:
    """Issue #1312 (cheap proposal 1): `agnes pull` never echoed which
    workspace it targeted — neither on the human path nor in `--json`."""

    def test_json_payload_carries_workspace(self, tmp_path, monkeypatch):
        from pathlib import Path as _P

        result = _run_pull_in(tmp_path, monkeypatch, ["--json"])
        assert result.exit_code == 0, result.output
        payload = json.loads(_clean(result.stdout).strip())
        assert payload["workspace"] == str(_P(tmp_path).resolve())

    def test_human_output_shows_resolved_workspace(self, tmp_path, monkeypatch):
        from cli.lib.hooks import install_claude_hooks

        install_claude_hooks(tmp_path)  # modern workspace, no legacy nudge noise
        result = _run_pull_in(tmp_path, monkeypatch, [])
        assert result.exit_code == 0, result.output
        out = _clean(result.stdout)
        assert f"Workspace: {tmp_path.resolve()}" in out

    def test_workspace_line_suppressed_under_quiet(self, tmp_path, monkeypatch):
        result = _run_pull_in(tmp_path, monkeypatch, ["--quiet"])
        assert result.exit_code == 0
        assert "Workspace:" not in _clean(result.stdout)


def _shape(p):
    (p / ".claude").mkdir(parents=True, exist_ok=True)
    (p / ".claude" / "init-complete").write_text("x", encoding="utf-8")
    return p


def _run_pull_from_cwd(cwd, monkeypatch, args, config_dir=None):
    """Like `_run_pull_in` but resolves the workspace the way an analyst
    typing `agnes pull` from an arbitrary shell actually does — via
    AGNES_CONFIG_DIR + workspace_root + cwd — instead of forcing
    AGNES_LOCAL_DIR (which always wins and would mask anchor divergence)."""
    monkeypatch.delenv("AGNES_LOCAL_DIR", raising=False)
    monkeypatch.setenv("AGNES_SERVER", "http://server.test:8000")
    monkeypatch.setenv("AGNES_TOKEN", "tok")
    if config_dir is not None:
        monkeypatch.setenv("AGNES_CONFIG_DIR", str(config_dir))
    monkeypatch.chdir(cwd)
    with patch("cli.commands.pull.run_pull", return_value=_FakePullResult()):
        return runner.invoke(pull_app, args)


class TestPullWarnsOnAnchorDivergence:
    """Issue #1312 (remaining scope, item 1): pull resolved a workspace and
    said so, but never flagged when that workspace differs from the
    anchored `workspace_root` — the one `agnes update` / SessionStart hooks
    target. A pull that silently lands in the "wrong" (cwd) workspace looked
    identical to a correct one."""

    def test_note_when_cwd_differs_from_configured_anchor(self, tmp_path, monkeypatch):
        from cli.config import set_workspace_root

        config_dir = tmp_path / "config"
        anchor = _shape(tmp_path / "anchor")
        cwd = _shape(tmp_path / "cwd-ws")
        monkeypatch.setenv("AGNES_CONFIG_DIR", str(config_dir))
        set_workspace_root(str(anchor))

        result = _run_pull_from_cwd(cwd, monkeypatch, [])
        assert result.exit_code == 0, result.output
        err = _clean(result.stderr or "")
        assert str(anchor.resolve()) in err
        assert "differs" in err.lower() or "anchor" in err.lower()

    def test_no_note_when_cwd_matches_anchor(self, tmp_path, monkeypatch):
        from cli.config import set_workspace_root

        config_dir = tmp_path / "config"
        anchor = _shape(tmp_path / "anchor")
        monkeypatch.setenv("AGNES_CONFIG_DIR", str(config_dir))
        set_workspace_root(str(anchor))

        result = _run_pull_from_cwd(anchor, monkeypatch, [])
        assert result.exit_code == 0, result.output
        assert "anchor" not in _clean(result.stderr or "").lower()

    def test_no_note_when_no_anchor_configured(self, tmp_path, monkeypatch):
        config_dir = tmp_path / "config"
        cwd = _shape(tmp_path / "cwd-ws")
        result = _run_pull_from_cwd(cwd, monkeypatch, [], config_dir=config_dir)
        assert result.exit_code == 0, result.output
        assert "anchor" not in _clean(result.stderr or "").lower()

    def test_no_note_with_explicit_workspace_flag(self, tmp_path, monkeypatch):
        """An explicit `--workspace` is an intentional override — not the
        silent divergence #1312 is about."""
        from cli.config import set_workspace_root

        config_dir = tmp_path / "config"
        anchor = _shape(tmp_path / "anchor")
        cwd = _shape(tmp_path / "cwd-ws")
        monkeypatch.setenv("AGNES_CONFIG_DIR", str(config_dir))
        set_workspace_root(str(anchor))

        result = _run_pull_from_cwd(cwd, monkeypatch, ["--workspace", str(cwd)])
        assert result.exit_code == 0, result.output
        assert "anchor" not in _clean(result.stderr or "").lower()

    def test_note_suppressed_under_quiet_and_json(self, tmp_path, monkeypatch):
        from cli.config import set_workspace_root

        config_dir = tmp_path / "config"
        anchor = _shape(tmp_path / "anchor")
        cwd = _shape(tmp_path / "cwd-ws")
        monkeypatch.setenv("AGNES_CONFIG_DIR", str(config_dir))
        set_workspace_root(str(anchor))

        quiet_result = _run_pull_from_cwd(cwd, monkeypatch, ["--quiet"])
        assert "anchor" not in _clean(quiet_result.stderr or "").lower()

        json_result = _run_pull_from_cwd(cwd, monkeypatch, ["--json"])
        assert json_result.exit_code == 0, json_result.output

    def test_json_payload_carries_workspace_root(self, tmp_path, monkeypatch):
        from cli.config import set_workspace_root

        config_dir = tmp_path / "config"
        anchor = _shape(tmp_path / "anchor")
        cwd = _shape(tmp_path / "cwd-ws")
        monkeypatch.setenv("AGNES_CONFIG_DIR", str(config_dir))
        set_workspace_root(str(anchor))

        result = _run_pull_from_cwd(cwd, monkeypatch, ["--json"])
        assert result.exit_code == 0, result.output
        payload = json.loads(_clean(result.stdout).strip())
        assert payload["workspace"] == str(cwd.resolve())
        assert payload["workspace_root"] == str(anchor.resolve())

    def test_json_payload_workspace_root_null_when_unconfigured(self, tmp_path, monkeypatch):
        config_dir = tmp_path / "config"
        cwd = _shape(tmp_path / "cwd-ws")
        result = _run_pull_from_cwd(cwd, monkeypatch, ["--json"], config_dir=config_dir)
        assert result.exit_code == 0, result.output
        payload = json.loads(_clean(result.stdout).strip())
        assert payload["workspace_root"] is None


class _FakePullResultServerOnlyRemoved(_FakePullResult):
    """Duck-typed PullResult carrying a `server_only_removed` name, mirroring
    `_FakePullResult`'s pattern for the pre-existing `snapshot_views_blocked`
    field."""

    server_only_removed = ["orders"]


class TestPullServerOnlyHint:
    """`agnes pull` nudges toward `agnes snapshot create` for a table that
    just flipped to `server_only` (PullResult.server_only_removed)."""

    def test_hint_printed_on_normal_path(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path))
        monkeypatch.setenv("AGNES_SERVER", "http://server.test:8000")
        monkeypatch.setenv("AGNES_TOKEN", "tok")
        with patch("cli.commands.pull.run_pull", return_value=_FakePullResultServerOnlyRemoved()):
            result = runner.invoke(pull_app, [])
        assert result.exit_code == 0, result.output
        out = _clean(result.output)
        assert "switched to server_only" in out
        assert "orders" in out
        assert "agnes snapshot create orders" in out

    def test_hint_absent_when_nothing_flipped(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path))
        monkeypatch.setenv("AGNES_SERVER", "http://server.test:8000")
        monkeypatch.setenv("AGNES_TOKEN", "tok")
        with patch("cli.commands.pull.run_pull", return_value=_FakePullResult()):
            result = runner.invoke(pull_app, [])
        assert result.exit_code == 0, result.output
        assert "server_only" not in _clean(result.output)

    def test_json_payload_carries_server_only_removed(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path))
        monkeypatch.setenv("AGNES_SERVER", "http://server.test:8000")
        monkeypatch.setenv("AGNES_TOKEN", "tok")
        with patch("cli.commands.pull.run_pull", return_value=_FakePullResultServerOnlyRemoved()):
            result = runner.invoke(pull_app, ["--json"])
        assert result.exit_code == 0, result.output
        payload = json.loads(_clean(result.stdout).strip())
        assert payload["server_only_removed"] == ["orders"]

    def test_json_payload_empty_when_nothing_flipped(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path))
        monkeypatch.setenv("AGNES_SERVER", "http://server.test:8000")
        monkeypatch.setenv("AGNES_TOKEN", "tok")
        with patch("cli.commands.pull.run_pull", return_value=_FakePullResult()):
            result = runner.invoke(pull_app, ["--json"])
        assert result.exit_code == 0, result.output
        payload = json.loads(_clean(result.stdout).strip())
        assert payload["server_only_removed"] == []


class _FakePullResultPassthroughRemoved(_FakePullResult):
    passthrough_removed = ["cz_recent", "mat"]
    passthrough_unattributed = ()


class _FakePullResultUnattributedRemoved(_FakePullResult):
    passthrough_removed = ("adhoc", "cz_recent", "dbx_slice", "mat")
    passthrough_unattributed = ("adhoc", "dbx_slice")
    passthrough_quarantine = "user/snapshots/.passthrough-quarantine/20261005T120000Z"


class TestPullPassthroughNotice:
    def _env(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path))
        monkeypatch.setenv("AGNES_SERVER", "http://server.test:8000")
        monkeypatch.setenv("AGNES_TOKEN", "tok")

    @pytest.mark.parametrize("args", [[], ["--quiet"]], ids=["normal", "quiet"])
    def test_one_line_notice_names_the_removed_copies(self, tmp_path, monkeypatch, args):
        self._env(tmp_path, monkeypatch)
        with patch("cli.commands.pull.run_pull", return_value=_FakePullResultPassthroughRemoved()):
            result = runner.invoke(pull_app, args)
        assert result.exit_code == 0, result.output
        lines = [line for line in _clean(result.output).splitlines() if "BigQuery" in line]
        assert lines == [
            "Removed 2 local copies of BigQuery data (BigQuery now reads as you): cz_recent, mat. "
            "Read them live with `agnes query`."
        ]

    def test_notice_lists_untraceable_snapshots_separately(self, tmp_path, monkeypatch):
        self._env(tmp_path, monkeypatch)
        with patch("cli.commands.pull.run_pull", return_value=_FakePullResultUnattributedRemoved()):
            result = runner.invoke(pull_app, [])
        assert result.exit_code == 0, result.output
        lines = [line for line in _clean(result.output).splitlines() if "BigQuery" in line]
        assert lines == [
            (
                "Removed 2 local copies of BigQuery data (BigQuery now reads as you): cz_recent, mat. "
                "Read them live with `agnes query`. "
                "Also moved 2 snapshots whose source could not be told apart from BigQuery to "
                "user/snapshots/.passthrough-quarantine/20261005T120000Z: adhoc, dbx_slice. "
                "Move them back into user/snapshots/ if they came from another source."
            )
        ]

    def test_notice_when_only_untraceable_snapshots_were_removed(self):
        from cli.query_hints import passthrough_copies_removed_notice

        assert passthrough_copies_removed_notice(
            ["adhoc"], ["adhoc"], "user/snapshots/.passthrough-quarantine/20261005T120000Z"
        ) == (
            "Moved 1 snapshot whose source could not be told apart from BigQuery (BigQuery now reads as you) to "
            "user/snapshots/.passthrough-quarantine/20261005T120000Z: adhoc. Move it back into user/snapshots/ if it came from another source."
        )

    def test_json_payload_carries_passthrough_unattributed(self, tmp_path, monkeypatch):
        self._env(tmp_path, monkeypatch)
        with patch("cli.commands.pull.run_pull", return_value=_FakePullResultUnattributedRemoved()):
            result = runner.invoke(pull_app, ["--json"])
        payload = json.loads(_clean(result.stdout).strip())
        assert payload["passthrough_unattributed"] == ["adhoc", "dbx_slice"]
        assert payload["passthrough_quarantine"] == "user/snapshots/.passthrough-quarantine/20261005T120000Z"

    def test_no_notice_when_nothing_was_removed(self, tmp_path, monkeypatch):
        self._env(tmp_path, monkeypatch)
        with patch("cli.commands.pull.run_pull", return_value=_FakePullResult()):
            result = runner.invoke(pull_app, [])
        assert "BigQuery" not in _clean(result.output)

    def test_json_payload_carries_passthrough_removed(self, tmp_path, monkeypatch):
        self._env(tmp_path, monkeypatch)
        with patch("cli.commands.pull.run_pull", return_value=_FakePullResultPassthroughRemoved()):
            result = runner.invoke(pull_app, ["--json"])
        payload = json.loads(_clean(result.stdout).strip())
        assert payload["passthrough_removed"] == ["cz_recent", "mat"]


@pytest.mark.parametrize("command", ["pull", "push", "init"])
def test_data_commands_say_they_are_not_used_in_a_chat_sandbox(command, monkeypatch):
    from cli.main import app

    monkeypatch.setenv("AGNES_SESSION_ID", "chat-1")
    monkeypatch.delenv("AGNES_TOKEN", raising=False)
    result = runner.invoke(app, [command])
    assert result.exit_code == 0
    out = _clean(result.output)
    assert "not used in a chat sandbox" in out and "agnes query" in out
    assert "import-token" not in out


@pytest.mark.parametrize(
    "argv",
    [
        ["refresh-marketplace"],
        ["refresh-marketplace", "--bootstrap"],
        ["refresh-marketplace", "--check"],
        ["update"],
        ["onboard"],
        ["global", "enable"],
        ["auth", "import-token", "--token", "x.y.z"],
    ],
)
def test_setup_commands_stop_in_a_chat_sandbox_before_any_network_or_subprocess(argv, monkeypatch):
    import subprocess

    import httpx

    from cli.main import app

    def refuse(*_a, **_k):
        raise AssertionError("no network or subprocess call in a chat sandbox")

    monkeypatch.setenv("AGNES_SESSION_ID", "chat-1")
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(httpx.Client, "send", refuse)
    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)
    result = runner.invoke(app, argv)
    assert result.exit_code == 0, result.output
    out = _clean(result.output)
    assert "not used in a chat sandbox" in out
    if argv[0] == "auth":
        assert "no token is needed" in out
    else:
        assert "new conversation" in out and "nothing to run" in out.lower()
    assert "/update-agnes-plugins" not in out and "--bootstrap" not in out


@pytest.mark.parametrize("sandbox", [True, False])
@pytest.mark.parametrize(("command", "verb"), [("add", "activate"), ("remove", "apply")])
def test_marketplace_add_and_remove_say_what_applies_the_change(command, verb, sandbox, monkeypatch):
    from cli.commands.marketplace import marketplace_app

    if sandbox:
        monkeypatch.setenv("AGNES_SESSION_ID", "chat-1")
    else:
        monkeypatch.delenv("AGNES_SESSION_ID", raising=False)
    with (
        patch("cli.commands.marketplace.api_post_json", return_value={}),
        patch("cli.commands.marketplace.api_delete", return_value=None),
    ):
        result = runner.invoke(marketplace_app, [command, "eng/reviewer"])
    assert result.exit_code == 0, result.output
    out = _clean(result.output)
    if sandbox:
        assert "next new conversation" in out and "/update-agnes-plugins" not in out
    else:
        assert f"Run /update-agnes-plugins in Claude Code to {verb}." in out
