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
