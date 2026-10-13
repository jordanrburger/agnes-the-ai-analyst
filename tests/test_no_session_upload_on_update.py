import json
import re
import shlex

import pytest

from cli.lib import content_export
from cli.lib.hooks import install_claude_hooks
from cli.main import app
from tests._cli import CliRunner
from tests._marketplace_clone import use_clone
from tests._upload_recorder import install_recorder

runner = CliRunner()


def _ledger_snapshot(workspace):
    path = workspace / ".claude" / "agnes-sessions-uploaded.txt"
    return path.read_bytes() if path.exists() else None


@pytest.fixture
def analyst(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    workspace = tmp_path / "ws"
    (workspace / ".claude").mkdir(parents=True)
    (workspace / ".claude" / "init-complete").write_text("x\n", encoding="utf-8")
    (workspace / ".claude" / "CLAUDE.local.md").write_text("local notes\n", encoding="utf-8")
    (cfg / "token.json").write_text(json.dumps({"access_token": "pat", "email": "t@example.com"}), encoding="utf-8")
    (cfg / "config.yaml").write_text(f"server: http://agnes.test\nworkspace_root: {workspace}\n", encoding="utf-8")
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(workspace))
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-cfg"))
    monkeypatch.chdir(workspace)

    from cli.lib.session_paths import session_dir

    folder = session_dir(workspace)
    folder.mkdir(parents=True)
    for name in ("on-disk-1", "on-disk-2", "on-disk-3"):
        (folder / f"{name}.jsonl").write_text('{"type":"user","event":"x"}\n', encoding="utf-8")
    content_export.write_policy(workspace, enabled=True, recorded_by="test")

    monkeypatch.setattr("cli.lib.server_features.fetch_server_features", lambda: None)
    import cli.commands.refresh_marketplace as rm
    import cli.commands.self_upgrade as su
    from cli.lib import pull

    monkeypatch.setattr(su, "_resolve_info", lambda force=False: None)
    use_clone(monkeypatch, tmp_path / "no-clone" / "marketplace")
    monkeypatch.setattr(rm, "refresh_marketplace", lambda *, check, bootstrap: None)

    class _Pull:
        errors: list = []
        tables_updated = 0
        parquets_total = 0

    monkeypatch.setattr(pull, "run_pull", lambda *a, **k: _Pull())
    recorder = install_recorder(monkeypatch)
    return {"workspace": workspace, "recorder": recorder, "tmp": tmp_path}


def _assert_nothing_uploaded(analyst, ledger_before):
    recorder = analyst["recorder"]
    assert recorder.requests, "the recording adapter saw no traffic, so this check would prove nothing"
    assert recorder.content_uploads() == []
    assert _ledger_snapshot(analyst["workspace"]) == ledger_before


def test_the_control_push_through_the_same_adapter_does_upload(analyst):
    result = runner.invoke(app, ["push", "--quiet"])
    assert result.exit_code == 0, result.output
    methods = {(m, p) for m, p in analyst["recorder"].content_uploads()}
    assert ("POST", "/api/upload/sessions") in methods and ("POST", "/api/upload/local-md") in methods
    assert _ledger_snapshot(analyst["workspace"]) is not None


def test_agnes_update_uploads_no_session_content(analyst):
    before = _ledger_snapshot(analyst["workspace"])

    result = runner.invoke(app, ["update", "--json"])

    assert result.exit_code == 0, result.output
    stages = {step["stage"] for step in json.loads(result.stdout.strip())["steps"]}
    assert {"workspace", "agnes-owned", "marketplace", "content-export", "pull"} <= stages
    assert "push" not in stages
    _assert_nothing_uploaded(analyst, before)


def test_agnes_update_with_nothing_recorded_still_uploads_nothing_and_records_the_policy(analyst):
    content_export.policy_path(analyst["workspace"]).unlink()
    before = _ledger_snapshot(analyst["workspace"])

    result = runner.invoke(app, ["update", "--json"])

    assert result.exit_code == 0, result.output
    steps = {s["stage"]: s for s in json.loads(result.stdout.strip())["steps"]}
    assert steps["content-export"]["status"] == "recorded"
    assert content_export.read_policy(analyst["workspace"]).source == content_export.RECORDED
    _assert_nothing_uploaded(analyst, before)


@pytest.fixture
def run_detached_in_process(monkeypatch):
    ran: list[list[str]] = []

    def run(argv: list[str]) -> None:
        ran.append(list(argv))
        result = runner.invoke(app, argv[1:])
        assert result.exit_code == 0, (argv, result.output)

    monkeypatch.setattr("cli.commands.hook._spawn_detached", run)
    return ran


@pytest.mark.parametrize("client", ["codex", "claude-code"])
def test_the_session_start_hook_entry_uploads_no_session_content(analyst, run_detached_in_process, client):
    before = _ledger_snapshot(analyst["workspace"])

    result = runner.invoke(app, ["hook", "session-start", "--client", client], input="{}")

    assert result.exit_code == 0, result.output
    assert run_detached_in_process == [["agnes", "update", "--quiet"]]
    _assert_nothing_uploaded(analyst, before)


def test_every_command_of_the_claude_session_start_hook_uploads_no_session_content(analyst):
    workspace = analyst["workspace"]
    install_claude_hooks(workspace)
    settings = json.loads((workspace / ".claude" / "settings.json").read_text(encoding="utf-8"))
    commands = [h["command"] for entry in settings["hooks"]["SessionStart"] for h in entry["hooks"]]
    agnes_calls = [
        m.group(0) for c in commands for m in re.finditer(r"\bagnes (?:update|statusline|push)(?: --[a-z-]+)*", c)
    ]
    assert agnes_calls, commands
    assert not [c for c in agnes_calls if " push" in c]
    before = _ledger_snapshot(workspace)

    for call in agnes_calls:
        result = runner.invoke(app, shlex.split(call)[1:], input="{}")
        assert result.exit_code == 0, (call, result.output)

    _assert_nothing_uploaded(analyst, before)


def test_the_claude_session_end_hook_is_the_only_hook_that_runs_push(analyst):
    workspace = analyst["workspace"]
    install_claude_hooks(workspace)
    settings = json.loads((workspace / ".claude" / "settings.json").read_text(encoding="utf-8"))
    by_event = {
        event: [h["command"] for entry in entries for h in entry["hooks"]]
        for event, entries in settings["hooks"].items()
    }
    assert any("agnes push" in c for c in by_event["SessionEnd"])
    assert not [c for event, cmds in by_event.items() if event != "SessionEnd" for c in cmds if "agnes push" in c]


def test_session_end_through_the_hook_entry_uploads_when_the_policy_is_on(analyst, run_detached_in_process):
    result = runner.invoke(app, ["hook", "session-end", "--client", "claude-code"], input="{}")

    assert result.exit_code == 0, result.output
    assert run_detached_in_process == [["agnes", "push", "--quiet"]]
    assert ("POST", "/api/upload/sessions") in analyst["recorder"].content_uploads()


def test_session_end_uploads_nothing_when_the_policy_is_off(analyst, run_detached_in_process):
    content_export.write_policy(analyst["workspace"], enabled=False, recorded_by="test")
    before = _ledger_snapshot(analyst["workspace"])

    result = runner.invoke(app, ["hook", "session-end", "--client", "claude-code"], input="{}")

    assert result.exit_code == 0, result.output
    assert analyst["recorder"].content_uploads() == []
    assert _ledger_snapshot(analyst["workspace"]) == before


def test_a_manual_push_uploads_nothing_when_the_policy_is_off(analyst):
    content_export.write_policy(analyst["workspace"], enabled=False, recorded_by="test")

    result = runner.invoke(app, ["push", "--json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout.strip())["content_export"]["enabled"] is False
    assert analyst["recorder"].content_uploads() == []


def test_an_unreadable_policy_file_reads_as_off_not_an_error(tmp_path):
    from cli.lib.content_export import UNREADABLE, policy_path, read_policy

    target = policy_path(tmp_path)
    target.parent.mkdir(parents=True)
    target.write_bytes(b"\xff\xfe\x00not utf-8")
    policy = read_policy(tmp_path)
    assert policy.enabled is False and policy.source == UNREADABLE
