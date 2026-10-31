import json

import pytest

from cli.commands.mark_private import mark_private_app
from cli.commands.push import push_app
from cli.lib.content_export import write_policy
from cli.lib.private_list import add_private
from cli.lib.upload_log import mark_uploaded, read_private_sent, read_retracted
from tests._cli import CliRunner

runner = CliRunner()


class _Resp:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self._body = body if body is not None else {"status": "ok", "failed": []}

    def json(self):
        return self._body


class _Calls(list):
    def __init__(self):
        super().__init__()
        self.outcome = {"resp": _Resp()}


@pytest.fixture
def deletes(monkeypatch):
    calls = _Calls()
    outcome = calls.outcome

    def fake_delete(path, **kwargs):
        calls.append(path)
        resp = outcome["resp"]
        if isinstance(resp, Exception):
            raise resp
        return resp

    monkeypatch.setattr("cli.client.api_delete", fake_delete)
    monkeypatch.setattr("cli.lib.session_retract.server_supports_retract", lambda: True)
    monkeypatch.setattr("cli.commands.push.server_supports_retract", lambda: True)
    monkeypatch.setattr("cli.lib.telemetry_private.server_supports_private", lambda: False)
    return calls


@pytest.fixture
def puts(monkeypatch):
    calls = _Calls()
    calls.outcome["resp"] = _Resp(200, {"status": "ok", "removed": {"sessions": 1, "events": 4, "batches": 2}})

    def fake_put(path, **kwargs):
        calls.append(path)
        resp = calls.outcome["resp"]
        if isinstance(resp, Exception):
            raise resp
        return resp

    monkeypatch.setattr("cli.client.api_put", fake_put)
    monkeypatch.setattr("cli.lib.telemetry_private.server_supports_private", lambda: True)
    return calls


def _anchor(monkeypatch, workspace):
    monkeypatch.setattr("cli.commands.mark_private.get_workspace_root", lambda: str(workspace))


def _push_env(monkeypatch, workspace, files=(), other=()):
    monkeypatch.setattr("cli.commands.push.get_server_url", lambda: "http://x")
    monkeypatch.setattr("cli.commands.push.get_token", lambda: "pat")
    monkeypatch.setattr("cli.commands.push.get_workspace_root", lambda: str(workspace))
    write_policy(workspace, enabled=True, recorded_by="test")
    monkeypatch.setattr("cli.lib.upload_plan.list_session_files", lambda _ws: list(files))
    monkeypatch.setattr("cli.lib.upload_plan.other_client_candidates", lambda *a, **k: (list(other), []))
    monkeypatch.setattr("cli.commands.push.api_get", lambda p, **kw: (_ for _ in ()).throw(RuntimeError("no probe")))
    monkeypatch.setattr("cli.commands.push.api_post", lambda *a, **k: _Resp())


def test_mark_private_removes_uploaded_claude_copy(tmp_path, monkeypatch, deletes):
    _anchor(monkeypatch, tmp_path)
    mark_uploaded(tmp_path, "abc-123", 10)
    result = runner.invoke(mark_private_app, ["--session", "abc-123"])
    assert result.exit_code == 0
    assert deletes == ["/api/upload/sessions/abc-123.jsonl"]
    assert "removed the copy already uploaded" in result.output.lower()
    assert read_retracted(tmp_path) == {"abc-123"}


def test_mark_private_removes_uploaded_codex_copy(tmp_path, monkeypatch, deletes):
    _anchor(monkeypatch, tmp_path)
    mark_uploaded(tmp_path, "codex-0199-aa", 10)
    result = runner.invoke(mark_private_app, ["--session", "0199-aa"])
    assert result.exit_code == 0
    assert deletes == ["/api/upload/sessions/codex-0199-aa.jsonl"]


def test_mark_private_without_uploaded_copy_asks_the_server_to_forget_it_once(tmp_path, monkeypatch, deletes):
    _anchor(monkeypatch, tmp_path)
    result = runner.invoke(mark_private_app, ["--session", "abc-123"])
    assert result.exit_code == 0
    assert deletes == ["/api/upload/sessions/abc-123.jsonl"]
    assert "removed" not in result.output.lower()


def test_mark_private_server_error_does_not_fail_marking(tmp_path, monkeypatch, deletes):
    _anchor(monkeypatch, tmp_path)
    mark_uploaded(tmp_path, "abc-123", 10)
    deletes.outcome["resp"] = RuntimeError("offline")
    result = runner.invoke(mark_private_app, ["--session", "abc-123"])
    assert result.exit_code == 0
    assert "could not remove the uploaded copy" in result.output.lower()
    assert "`agnes push` will retry" in result.output
    assert read_retracted(tmp_path) == set()


def test_mark_private_partial_purge_failure_is_not_recorded(tmp_path, monkeypatch, deletes):
    _anchor(monkeypatch, tmp_path)
    mark_uploaded(tmp_path, "abc-123", 10)
    deletes.outcome["resp"] = _Resp(200, {"status": "ok", "failed": ["session_facets"]})
    result = runner.invoke(mark_private_app, ["--session", "abc-123"])
    assert result.exit_code == 0
    assert read_retracted(tmp_path) == set()


def test_mark_private_old_server_says_so_and_sends_nothing(tmp_path, monkeypatch, deletes):
    _anchor(monkeypatch, tmp_path)
    monkeypatch.setattr("cli.lib.session_retract.server_supports_retract", lambda: False)
    mark_uploaded(tmp_path, "abc-123", 10)
    result = runner.invoke(mark_private_app, ["--session", "abc-123"])
    assert result.exit_code == 0
    assert "cannot remove" in result.output
    assert deletes == []


def test_mark_private_already_marked_still_retracts(tmp_path, monkeypatch, deletes):
    _anchor(monkeypatch, tmp_path)
    add_private(tmp_path, "abc-123")
    mark_uploaded(tmp_path, "abc-123", 10)
    result = runner.invoke(mark_private_app, ["--session", "abc-123"])
    assert "already marked" in result.output.lower()
    assert deletes == ["/api/upload/sessions/abc-123.jsonl"]


def test_push_retries_retraction_for_private_uploaded_session(tmp_path, monkeypatch, deletes):
    transcript = tmp_path / "sid-1.jsonl"
    transcript.write_text("{}\n")
    _push_env(monkeypatch, tmp_path, files=[transcript])
    mark_uploaded(tmp_path, "sid-1", 3)
    add_private(tmp_path, "sid-1")
    result = runner.invoke(push_app, ["--json"])
    assert result.exit_code == 0
    data = json.loads(result.output)
    assert data["retracted"] == 1
    assert data["retract_failed"] == 0
    assert deletes == ["/api/upload/sessions/sid-1.jsonl"]
    assert read_retracted(tmp_path) == {"sid-1"}

    again = json.loads(runner.invoke(push_app, ["--json"]).output)
    assert again["retracted"] == 0
    assert deletes == ["/api/upload/sessions/sid-1.jsonl"]


def test_push_retracts_a_copy_whose_mark_only_the_default_workspace_holds(tmp_path, monkeypatch, deletes):
    default, pushed = tmp_path / "default", tmp_path / "pushed"
    for folder in (default, pushed):
        (folder / ".claude").mkdir(parents=True)
    (default / ".claude" / "agnes-sessions-private.txt").write_text("sid-old\n", encoding="utf-8")
    transcript = pushed / "sid-old.jsonl"
    transcript.write_text("{}\n")
    _push_env(monkeypatch, pushed, files=[transcript])
    monkeypatch.setattr("cli.config.get_workspace_root", lambda: str(default))
    mark_uploaded(pushed, "sid-old", 3)

    data = json.loads(runner.invoke(push_app, ["--json"]).output)

    assert data["retracted"] == 1
    assert deletes == ["/api/upload/sessions/sid-old.jsonl"]


def test_push_retracts_codex_private_session(tmp_path, monkeypatch, deletes):
    rollout = tmp_path / "rollout.jsonl"
    rollout.write_text("{}\n")
    _push_env(monkeypatch, tmp_path, other=[("codex-0199-aa", "0199-aa", rollout)])
    mark_uploaded(tmp_path, "codex-0199-aa", 3)
    add_private(tmp_path, "0199-aa")
    data = json.loads(runner.invoke(push_app, ["--json", "--client", "codex"]).output)
    assert data["retracted"] == 1
    assert deletes == ["/api/upload/sessions/codex-0199-aa.jsonl"]


def test_push_failed_retraction_is_counted_and_retried_next_run(tmp_path, monkeypatch, deletes):
    transcript = tmp_path / "sid-1.jsonl"
    transcript.write_text("{}\n")
    _push_env(monkeypatch, tmp_path, files=[transcript])
    mark_uploaded(tmp_path, "sid-1", 3)
    add_private(tmp_path, "sid-1")
    deletes.outcome["resp"] = _Resp(500, {})
    data = json.loads(runner.invoke(push_app, ["--json"]).output)
    assert data["retracted"] == 0
    assert data["retract_failed"] == 1
    deletes.outcome["resp"] = _Resp()
    data = json.loads(runner.invoke(push_app, ["--json"]).output)
    assert data["retracted"] == 1


def test_push_old_server_sends_no_delete_and_reports_unsupported(tmp_path, monkeypatch, deletes):
    transcript = tmp_path / "sid-1.jsonl"
    transcript.write_text("{}\n")
    _push_env(monkeypatch, tmp_path, files=[transcript])
    monkeypatch.setattr("cli.commands.push.server_supports_retract", lambda: False)
    mark_uploaded(tmp_path, "sid-1", 3)
    add_private(tmp_path, "sid-1")
    data = json.loads(runner.invoke(push_app, ["--json"]).output)
    assert data["retract_unsupported"] == 1
    assert data["retracted"] == 0
    assert deletes == []


def test_push_404_from_delete_counts_as_unsupported(tmp_path, monkeypatch, deletes):
    transcript = tmp_path / "sid-1.jsonl"
    transcript.write_text("{}\n")
    _push_env(monkeypatch, tmp_path, files=[transcript])
    mark_uploaded(tmp_path, "sid-1", 3)
    add_private(tmp_path, "sid-1")
    deletes.outcome["resp"] = _Resp(405, {})
    data = json.loads(runner.invoke(push_app, ["--json"]).output)
    assert data["retract_unsupported"] == 1
    assert read_retracted(tmp_path) == set()


def test_push_private_never_uploaded_makes_no_delete(tmp_path, monkeypatch, deletes):
    transcript = tmp_path / "sid-1.jsonl"
    transcript.write_text("{}\n")
    _push_env(monkeypatch, tmp_path, files=[transcript])
    add_private(tmp_path, "sid-1")
    data = json.loads(runner.invoke(push_app, ["--json"]).output)
    assert data["private_skipped"] == 1
    assert deletes == []


def test_a_session_uploaded_again_in_the_same_second_as_its_removal_is_removed_again(tmp_path):
    from datetime import UTC, datetime

    from cli.lib.session_retract import pending_keys_for
    from cli.lib.upload_log import mark_retracted

    same_second = datetime(2026, 10, 5, 12, 0, tzinfo=UTC)
    mark_uploaded(tmp_path, "codex-sid-9", 100, when=same_second)
    mark_retracted(tmp_path, "codex-sid-9", 1, when=same_second)
    assert pending_keys_for(tmp_path, "sid-9") == []
    mark_uploaded(tmp_path, "codex-sid-9", 200, when=same_second)
    assert pending_keys_for(tmp_path, "sid-9") == ["codex-sid-9"]


def test_an_upload_landing_during_the_removal_request_keeps_the_session_pending(tmp_path, monkeypatch):
    from cli.lib import session_retract

    mark_uploaded(tmp_path, "sid-8", 10)

    def delete_while_a_push_uploads(path, **kwargs):
        mark_uploaded(tmp_path, "sid-8", 20)
        return _Resp()

    monkeypatch.setattr("cli.client.api_delete", delete_while_a_push_uploads)
    assert session_retract.retract_uploaded(tmp_path, "sid-8").kind == session_retract.RETRACTED
    assert session_retract.pending_keys_for(tmp_path, "sid-8") == ["sid-8"]


def test_push_retries_removal_when_the_local_transcript_is_gone(tmp_path, monkeypatch, deletes):
    _push_env(monkeypatch, tmp_path, files=[])
    mark_uploaded(tmp_path, "sid-6", 3)
    add_private(tmp_path, "sid-6")
    data = json.loads(runner.invoke(push_app, ["--json"]).output)
    assert data["retracted"] == 1
    assert deletes == ["/api/upload/sessions/sid-6.jsonl"]


def test_a_retraction_the_old_server_refused_runs_once_the_server_supports_it(tmp_path, monkeypatch, deletes):
    transcript = tmp_path / "sid-7.jsonl"
    transcript.write_text("{}\n")
    _push_env(monkeypatch, tmp_path, files=[transcript])
    mark_uploaded(tmp_path, "sid-7", 3)
    add_private(tmp_path, "sid-7")
    monkeypatch.setattr("cli.commands.push.server_supports_retract", lambda: False)
    first = json.loads(runner.invoke(push_app, ["--json"]).output)
    assert first["retract_unsupported"] == 1 and deletes == []
    monkeypatch.setattr("cli.commands.push.server_supports_retract", lambda: True)
    second = json.loads(runner.invoke(push_app, ["--json"]).output)
    assert second["retracted"] == 1
    assert deletes == ["/api/upload/sessions/sid-7.jsonl"]


def test_mark_private_drops_live_telemetry_on_the_server(tmp_path, monkeypatch, deletes, puts):
    _anchor(monkeypatch, tmp_path)
    result = runner.invoke(mark_private_app, ["--session", "abc-123"])
    assert result.exit_code == 0
    assert puts == ["/api/upload/private-sessions/abc-123"]
    assert read_private_sent(tmp_path) == {"abc-123"}


def test_mark_private_outside_any_workspace_tells_the_server_and_writes_no_files(tmp_path, monkeypatch, deletes, puts):
    project = tmp_path / "some-project"
    project.mkdir()
    monkeypatch.chdir(project)
    monkeypatch.delenv("AGNES_LOCAL_DIR", raising=False)
    monkeypatch.setattr("cli.commands.mark_private.get_workspace_root", lambda: None)
    monkeypatch.setattr("cli.lib.workspace_resolve.get_workspace_root", lambda: None)

    result = runner.invoke(mark_private_app, ["--session", "abc-123"])

    assert result.exit_code == 0, result.output
    assert puts == ["/api/upload/private-sessions/abc-123"]
    assert list(project.iterdir()) == []


def test_push_retries_a_telemetry_mark_the_server_did_not_receive(tmp_path, monkeypatch, deletes, puts):
    _anchor(monkeypatch, tmp_path)
    puts.outcome["resp"] = RuntimeError("offline")
    runner.invoke(mark_private_app, ["--session", "sid-1"])
    assert read_private_sent(tmp_path) == set()

    _push_env(monkeypatch, tmp_path)
    puts.outcome["resp"] = _Resp(200, {"status": "ok", "removed": {"sessions": 1, "events": 4, "batches": 2}})
    data = json.loads(runner.invoke(push_app, ["--json"]).output)
    again = json.loads(runner.invoke(push_app, ["--json"]).output)

    assert data["retracted"] == 1 and again["retracted"] == 0
    assert puts == ["/api/upload/private-sessions/sid-1"] * 2
    assert read_private_sent(tmp_path) == {"sid-1"}


def test_update_names_each_unremoved_private_session_once_with_its_cause_teag_502(tmp_path, monkeypatch, deletes):
    import httpx

    import cli.commands.update as upd
    from cli.client import AgnesTransportError

    def fake_put(path, **kwargs):
        sid = path.rsplit("/", 1)[1]
        if sid == "sid-slow":
            raise AgnesTransportError("timed out") from httpx.ReadTimeout("read timed out")
        if sid == "sid-refused":
            return _Resp(503, {})
        return _Resp(200, {"status": "ok", "removed": {"sessions": 1}})

    monkeypatch.setattr("cli.client.api_put", fake_put)
    monkeypatch.setattr("cli.lib.telemetry_private.server_supports_private", lambda: True)
    for sid in ("sid-gone", "sid-refused", "sid-slow"):
        add_private(tmp_path, sid)
    mark_uploaded(tmp_path, "sid-refused", 3)
    deletes.outcome["resp"] = _Resp(503, {})

    report: list[dict] = []
    upd._step_private_removal(tmp_path, report=report)

    ok, stuck, unconfirmed = report
    assert [row["status"] for row in report] == ["ok", "error", "warning"]
    assert ok["detail"].startswith("1 ") and stuck["detail"].startswith("1 ")
    assert "sid-refused (HTTP 503)" in stuck["detail"] and "sid-slow" not in stuck["detail"]
    assert unconfirmed["detail"].startswith("1 ") and "sid-slow" in unconfirmed["detail"]
    assert read_private_sent(tmp_path) == {"sid-gone"}


def test_push_backs_off_a_telemetry_mark_the_server_reported_failed_teag_604(tmp_path, monkeypatch, deletes, puts):
    from datetime import UTC, datetime, timedelta

    from cli.lib.upload_log import mark_private_failed

    add_private(tmp_path, "sid-new")
    add_private(tmp_path, "sid-old")
    mark_private_failed(tmp_path, "sid-old", datetime.now(UTC) - timedelta(minutes=2))
    _push_env(monkeypatch, tmp_path)
    puts.outcome["resp"] = _Resp(200, {"status": "ok", "removed": {"sessions": 1}, "failed": ["telemetry_batches"]})

    first = json.loads(runner.invoke(push_app, ["--json"]).output)
    second = json.loads(runner.invoke(push_app, ["--json"]).output)

    assert sorted(puts) == ["/api/upload/private-sessions/sid-new", "/api/upload/private-sessions/sid-old"]
    assert first["retract_failed"] == 2 and second["retract_failed"] == 2
    assert read_private_sent(tmp_path) == set()
