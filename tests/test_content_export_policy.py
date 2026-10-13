import json

import pytest

from cli.commands.push import push_app
from cli.lib import content_export
from cli.lib.upload_log import read_uploaded, uploaded_log_path
from tests._cli import CliRunner

runner = CliRunner()


class _Resp:
    status_code = 200
    headers: dict = {}

    def json(self):
        return {}


def _workspace(tmp_path, *, initialised=True):
    workspace = tmp_path / "ws"
    (workspace / ".claude").mkdir(parents=True)
    if initialised:
        (workspace / ".claude" / "init-complete").write_text("x\n", encoding="utf-8")
    (workspace / ".claude" / "CLAUDE.local.md").write_text("notes\n", encoding="utf-8")
    return workspace


def _push_env(monkeypatch, workspace, sessions=("s1",)):
    files = []
    for name in sessions:
        path = workspace / f"{name}.jsonl"
        path.write_text('{"type":"user","event":"x"}\n', encoding="utf-8")
        files.append(path)
    monkeypatch.setattr("cli.commands.push.get_server_url", lambda: "http://x")
    monkeypatch.setattr("cli.commands.push.get_token", lambda: "pat")
    monkeypatch.setattr("cli.commands.push.get_workspace_root", lambda: str(workspace))
    monkeypatch.setattr("cli.commands.push.list_session_files", lambda _ws: list(files))
    monkeypatch.setattr("cli.commands.push._other_client_candidates", lambda *a, **k: ([], []))
    monkeypatch.setattr("cli.commands.push.api_get", lambda p, **kw: _Resp())
    posts: list[str] = []

    def fake_post(path, **kwargs):
        posts.append(path)
        return _Resp()

    monkeypatch.setattr("cli.commands.push.api_post", fake_post)
    return posts


def test_a_missing_policy_in_a_workspace_that_predates_it_reads_as_on(tmp_path):
    workspace = _workspace(tmp_path)
    policy = content_export.read_policy(workspace)
    assert policy.enabled is True and policy.source == content_export.PREDATES_POLICY


def test_a_missing_policy_outside_a_workspace_reads_as_off(tmp_path):
    workspace = _workspace(tmp_path, initialised=False)
    policy = content_export.read_policy(workspace)
    assert policy.enabled is False and policy.source == content_export.NOT_A_WORKSPACE


def test_policy_round_trips(tmp_path):
    workspace = _workspace(tmp_path)
    content_export.write_policy(workspace, enabled=False, recorded_by="test")
    policy = content_export.read_policy(workspace)
    assert policy == content_export.ExportPolicy(enabled=False, source=content_export.RECORDED)
    body = json.loads(content_export.policy_path(workspace).read_text(encoding="utf-8"))
    assert body["schema_version"] == 1 and body["recorded_by"] == "test" and body["recorded_at"].endswith("Z")


@pytest.mark.parametrize("raw", ["{broken", "[]", '{"session_content_export": "yes"}', "{}"])
def test_an_unreadable_policy_keeps_export_off(tmp_path, raw):
    workspace = _workspace(tmp_path)
    content_export.policy_path(workspace).parent.mkdir(parents=True)
    content_export.policy_path(workspace).write_text(raw, encoding="utf-8")
    policy = content_export.read_policy(workspace)
    assert policy.enabled is False and policy.source == content_export.UNREADABLE


def test_ensure_policy_never_overwrites(tmp_path):
    workspace = _workspace(tmp_path)
    content_export.write_policy(workspace, enabled=False, recorded_by="test")
    assert content_export.ensure_policy(workspace, recorded_by="agnes update") is False
    assert content_export.read_policy(workspace).enabled is False


def test_push_with_the_policy_on_uploads_sessions_and_local_notes(tmp_path, monkeypatch):
    workspace = _workspace(tmp_path)
    content_export.write_policy(workspace, enabled=True, recorded_by="test")
    posts = _push_env(monkeypatch, workspace)

    result = runner.invoke(push_app, ["--json"])

    assert result.exit_code == 0, result.output
    summary = json.loads(result.output)
    assert summary["sessions"] == 1 and summary["local_md"] is True
    assert summary["content_export"] == {"enabled": True, "source": "recorded"}
    assert "/api/upload/sessions" in posts and "/api/upload/local-md" in posts


def test_push_with_the_policy_off_uploads_no_content_even_when_run_by_hand(tmp_path, monkeypatch):
    workspace = _workspace(tmp_path)
    content_export.write_policy(workspace, enabled=False, recorded_by="test")
    posts = _push_env(monkeypatch, workspace)

    result = runner.invoke(push_app, ["--json"])

    assert result.exit_code == 0, result.output
    summary = json.loads(result.output)
    assert summary["sessions"] == 0 and summary["local_md"] is False
    assert summary["content_export"] == {"enabled": False, "source": "recorded"}
    assert "/api/upload/sessions" not in posts and "/api/upload/local-md" not in posts
    assert read_uploaded(workspace) == {}
    assert not uploaded_log_path(workspace).exists() or not uploaded_log_path(workspace).read_text().strip()


def test_push_with_the_policy_off_says_so_in_text_output(tmp_path, monkeypatch):
    workspace = _workspace(tmp_path)
    content_export.write_policy(workspace, enabled=False, recorded_by="test")
    _push_env(monkeypatch, workspace)

    result = runner.invoke(push_app, [])

    assert result.exit_code == 0, result.output
    assert "session content export: OFF" in result.output
    assert "no session content or CLAUDE.local.md was uploaded" in result.output
    assert "Uploaded 0 sessions" not in result.output


def test_push_dry_run_with_the_policy_off_plans_nothing(tmp_path, monkeypatch):
    workspace = _workspace(tmp_path)
    content_export.write_policy(workspace, enabled=False, recorded_by="test")
    _push_env(monkeypatch, workspace)

    result = runner.invoke(push_app, ["--dry-run", "--json"])

    plan = json.loads(result.output)
    assert plan["would_upload"] == {"sessions": [], "local_md": None}
    assert plan["content_export"]["enabled"] is False


def test_push_with_the_policy_off_still_removes_server_copies_of_private_sessions(tmp_path, monkeypatch):
    from cli.lib.private_list import add_private
    from cli.lib.upload_log import mark_uploaded

    workspace = _workspace(tmp_path)
    content_export.write_policy(workspace, enabled=False, recorded_by="test")
    _push_env(monkeypatch, workspace)
    mark_uploaded(workspace, "secret", 10)
    add_private(workspace, "secret")
    deletes: list[str] = []

    class _Deleted(_Resp):
        def json(self):
            return {"failed": []}

    monkeypatch.setattr("cli.commands.push.server_supports_retract", lambda: True)
    monkeypatch.setattr("cli.client.api_delete", lambda path, **kw: deletes.append(path) or _Deleted())

    result = runner.invoke(push_app, ["--json"])

    assert json.loads(result.output)["retracted"] == 1
    assert deletes == ["/api/upload/sessions/secret.jsonl"]


def test_a_session_missed_by_one_session_end_is_uploaded_by_the_next_push(tmp_path, monkeypatch):
    workspace = _workspace(tmp_path)
    content_export.write_policy(workspace, enabled=True, recorded_by="test")
    posts = _push_env(monkeypatch, workspace, sessions=("closed-window", "later"))

    result = runner.invoke(push_app, ["--json"])

    assert json.loads(result.output)["sessions"] == 2
    assert posts.count("/api/upload/sessions") == 2
    assert set(read_uploaded(workspace)) == {"closed-window", "later"}


def test_retract_pending_private_makes_no_upload_and_no_request_without_work(tmp_path, monkeypatch):
    from cli.commands.push import retract_pending_private

    workspace = _workspace(tmp_path)

    def no_network(*a, **k):
        raise AssertionError("no request expected")

    monkeypatch.setattr("cli.client.api_get", no_network)
    monkeypatch.setattr("cli.client.api_post", no_network)
    monkeypatch.setattr("cli.client.api_delete", no_network)

    assert retract_pending_private(workspace) == {"retracted": 0, "retract_failed": 0, "retract_unsupported": 0}
