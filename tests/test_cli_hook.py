import json

from cli.main import app
from tests._cli import CliRunner


def test_session_start_codex_emits_context_json_and_spawns_update(monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("cli.commands.hook._problem_context", lambda workspace: "token expired — run agnes auth login")
    spawned = []
    monkeypatch.setattr("cli.commands.hook._spawn_detached", lambda argv: spawned.append(argv))
    r = CliRunner().invoke(
        app, ["hook", "session-start", "--client", "codex"], input=json.dumps({"session_id": "s", "cwd": str(tmp_path)})
    )
    assert r.exit_code == 0, r.output
    out = json.loads(r.output)
    assert out["hookSpecificOutput"]["additionalContext"].startswith("token expired")
    assert spawned and spawned[0][:3] == ["agnes", "update", "--quiet"]


def test_session_start_claude_code_prints_plain_text(monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("cli.commands.hook._problem_context", lambda workspace: "sync is failing")
    monkeypatch.setattr("cli.commands.hook._spawn_detached", lambda argv: None)
    r = CliRunner().invoke(app, ["hook", "session-start", "--client", "claude-code"], input="{}")
    assert r.exit_code == 0
    assert r.output.strip() == "sync is failing"


def test_session_start_prints_nothing_when_no_problem(monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("cli.commands.hook._problem_context", lambda workspace: None)
    monkeypatch.setattr("cli.commands.hook._spawn_detached", lambda argv: None)
    r = CliRunner().invoke(app, ["hook", "session-start", "--client", "codex"], input="{}")
    assert r.exit_code == 0 and r.output == ""


def test_session_start_survives_a_failing_context_probe(monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))

    def boom(workspace):
        raise RuntimeError("x")

    monkeypatch.setattr("cli.commands.hook._problem_context", boom)
    spawned = []
    monkeypatch.setattr("cli.commands.hook._spawn_detached", lambda argv: spawned.append(argv))
    r = CliRunner().invoke(app, ["hook", "session-start", "--client", "codex"], input="{}")
    assert r.exit_code == 0 and spawned


def test_session_end_spawns_push_with_transcript(monkeypatch, tmp_path):
    spawned = []
    monkeypatch.setattr("cli.commands.hook._spawn_detached", lambda argv: spawned.append(argv))
    r = CliRunner().invoke(
        app, ["hook", "session-end", "--client", "codex"], input=json.dumps({"transcript_path": "/x/rollout.jsonl"})
    )
    assert r.exit_code == 0
    assert spawned[0] == ["agnes", "push", "--quiet", "--client", "codex", "--transcript", "/x/rollout.jsonl"]


def test_session_end_for_codex_names_the_session_folder(monkeypatch, tmp_path):
    spawned = []
    monkeypatch.setattr("cli.commands.hook._spawn_detached", lambda argv: spawned.append(argv))
    payload = {"transcript_path": "/x/rollout.jsonl", "cwd": str(tmp_path)}
    r = CliRunner().invoke(app, ["hook", "session-end", "--client", "codex"], input=json.dumps(payload))
    assert r.exit_code == 0
    assert spawned[0][-2:] == ["--workspace", str(tmp_path)]


def test_session_end_for_claude_code_runs_the_plain_push(monkeypatch, tmp_path):
    spawned = []
    monkeypatch.setattr("cli.commands.hook._spawn_detached", lambda argv: spawned.append(argv))
    r = CliRunner().invoke(
        app, ["hook", "session-end", "--client", "claude-code"], input=json.dumps({"transcript_path": "/x/s.jsonl"})
    )
    assert r.exit_code == 0
    assert spawned == [["agnes", "push", "--quiet"]]


def test_hook_commands_skip_the_version_probe(monkeypatch):
    from cli.main import _maybe_warn_outdated

    probed = []
    monkeypatch.delenv("AGNES_NO_UPDATE_CHECK", raising=False)
    monkeypatch.setattr("cli.config.get_server_url", lambda: "http://server.test")
    monkeypatch.setattr("cli.update_check.check", lambda url: probed.append(url))

    monkeypatch.setattr("sys.argv", ["agnes", "hook", "session-start", "--client", "claude-code"])
    _maybe_warn_outdated()
    assert probed == []

    monkeypatch.setattr("sys.argv", ["agnes", "catalog"])
    _maybe_warn_outdated()
    assert probed == ["http://server.test"]


def test_unknown_client_is_rejected():
    r = CliRunner().invoke(app, ["hook", "session-end", "--client", "cursor"], input="{}")
    assert r.exit_code != 0


def test_spawn_detached_without_a_launcher_does_not_raise(monkeypatch, capsys):
    from cli.commands import hook

    spawned = []
    monkeypatch.setattr(hook, "_agnes_launcher", lambda: None)
    monkeypatch.setattr(hook.subprocess, "Popen", lambda *a, **kw: spawned.append(a))
    hook._spawn_detached(["agnes", "update", "--quiet"])
    assert spawned == []
    assert "agnes launcher not found" in capsys.readouterr().err


def test_hook_group_is_hidden_from_top_level_help():
    r = CliRunner().invoke(app, ["--help"])
    assert " hook " not in r.output


def test_spawn_detached_passes_the_active_profile(monkeypatch, tmp_path):
    from unittest.mock import patch

    from cli import profile
    from cli.commands import hook

    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_PROFILE", raising=False)
    monkeypatch.delenv("AGNES_SESSION_ID", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(hook, "_agnes_launcher", lambda: "/bin/agnes")
    with patch("subprocess.Popen") as popen:
        hook._spawn_detached(["agnes", "update", "--quiet"])
        with profile.activated("acme"):
            hook._spawn_detached(["agnes", "push", "--quiet"])
    assert popen.call_args_list[0].args[0] == ["/bin/agnes", "--profile", "default", "update", "--quiet"]
    assert popen.call_args_list[1].args[0] == ["/bin/agnes", "--profile", "acme", "push", "--quiet"]


def _workspace(tmp_path, monkeypatch, *, advertised=True, policy='{"session_content_export": false}'):
    from cli.lib.server_features import TELEMETRY_HONOURS_CONTENT_EXPORT, store_server_features

    config = tmp_path / "agnes"
    config.mkdir()
    (config / "config.yaml").write_text("server: http://localhost:9\n", encoding="utf-8")
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(config))
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    store_server_features({"session-gzip", *([TELEMETRY_HONOURS_CONTENT_EXPORT] if advertised else [])})
    workspace = tmp_path / "workspace"
    (workspace / ".claude" / "agnes").mkdir(parents=True)
    (workspace / ".claude" / "init-complete").write_text("", encoding="utf-8")
    if policy is not None:
        (workspace / ".claude" / "agnes" / "content-export.json").write_text(policy, encoding="utf-8")
    spawned = []
    monkeypatch.setattr("cli.commands.hook._spawn_detached", lambda argv: spawned.append(argv))
    monkeypatch.setattr("cli.commands.hook._problem_context", lambda workspace: None)
    return workspace, spawned


def _content_policy(folder, session_id="sess-1"):
    payload = {"session_id": session_id, "cwd": str(folder)}
    return CliRunner().invoke(app, ["hook", "content-policy"], input=json.dumps(payload))


def test_a_session_started_in_a_workspace_with_export_off_is_marked_private(monkeypatch, tmp_path):
    workspace, spawned = _workspace(tmp_path, monkeypatch)
    result = _content_policy(workspace)
    assert result.exit_code == 0 and result.output == ""
    assert spawned == [["agnes", "mark-private", "--session", "sess-1"]]


def test_an_unreadable_policy_counts_as_off(monkeypatch, tmp_path):
    workspace, spawned = _workspace(tmp_path, monkeypatch, policy="{not json")
    assert _content_policy(workspace).exit_code == 0
    assert spawned == [["agnes", "mark-private", "--session", "sess-1"]]


def test_the_session_id_falls_back_to_the_client_environment(monkeypatch, tmp_path):
    workspace, spawned = _workspace(tmp_path, monkeypatch)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "from-env")
    monkeypatch.chdir(workspace)
    assert CliRunner().invoke(app, ["hook", "content-policy"], input="").exit_code == 0
    assert spawned == [["agnes", "mark-private", "--session", "from-env"]]


def test_nothing_is_marked_with_export_on_on_an_older_server_or_in_another_folder(monkeypatch, tmp_path):
    workspace, spawned = _workspace(tmp_path, monkeypatch, policy='{"session_content_export": true}')
    assert _content_policy(workspace).exit_code == 0
    other = tmp_path / "elsewhere"
    other.mkdir()
    assert _content_policy(other).exit_code == 0
    assert spawned == []

    from cli.lib.server_features import store_server_features

    (workspace / ".claude" / "agnes" / "content-export.json").write_text(
        '{"session_content_export": false}', encoding="utf-8"
    )
    store_server_features({"session-gzip"})
    assert _content_policy(workspace).exit_code == 0
    assert spawned == []


def test_a_codex_session_in_a_subfolder_is_marked_and_still_starts_the_update(monkeypatch, tmp_path):
    workspace, spawned = _workspace(tmp_path, monkeypatch)
    subfolder = workspace / "sub"
    subfolder.mkdir()
    payload = {"session_id": "thread-1", "cwd": str(subfolder)}
    result = CliRunner().invoke(app, ["hook", "session-start", "--client", "codex"], input=json.dumps(payload))
    assert result.exit_code == 0
    assert spawned[0] == ["agnes", "mark-private", "--session", "thread-1"]
    assert spawned[1][:3] == ["agnes", "update", "--quiet"]


def test_a_failure_applying_the_policy_never_fails_the_hook(monkeypatch, tmp_path):
    workspace, spawned = _workspace(tmp_path, monkeypatch)

    def boom(_folder):
        raise OSError("disk gone")

    monkeypatch.setattr("cli.lib.content_export.governing_workspace", boom)
    assert _content_policy(workspace).exit_code == 0
    assert spawned == []
