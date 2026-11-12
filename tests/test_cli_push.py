"""Tests for `agnes push` — the scan-based SessionEnd uploader.

push reads the workspace root from config (`workspace_root`), scans that
workspace's Claude Code session folder for ``*.jsonl`` transcripts, and
uploads new/grown ones (dedup by session_id + byte size against the upload
ledger).
"""

import gzip
import json
from contextlib import contextmanager

import pytest

from cli.commands.push import push_app
from cli.lib.content_export import write_policy
from cli.lib.private_list import add_private
from cli.lib.upload_log import (
    failed_log_path,
    mark_failed_permanent,
    mark_uploaded,
    private_skipped_log_path,
    read_uploaded,
    uploaded_log_path,
)
from tests._cli import CliRunner
from tests._git_worktree import make_repo_with_worktrees


runner = CliRunner()


class _FakeResp:
    def __init__(self, status_code: int = 200, body: dict | None = None) -> None:
        self.status_code = status_code
        self._body = body or {"status": "ok"}

    def json(self) -> dict:
        return self._body


def _stub_config(monkeypatch, workspace) -> None:
    """Wire server/token + the workspace_root anchor to *workspace*.

    Also stubs the gzip-capability health probe (`api_get`, used by
    `_server_accepts_gzip()`) to a canned "no gzip" response. `push.py`
    imports `api_get` into its own module scope (`from cli.client import
    api_get, ...`), so patching `get_server_url` here does NOT sandbox
    that probe — without this, `_server_accepts_gzip()` makes a REAL
    network call to whatever `get_server_url()` resolves to on the
    machine running the suite. Tests exercising the gzip codepath itself
    override this via a later `monkeypatch.setattr("cli.commands.push.api_get", ...)`.
    """
    monkeypatch.setattr("cli.commands.push.get_server_url", lambda: "http://x")
    monkeypatch.setattr("cli.commands.push.get_token", lambda: "test-pat")
    monkeypatch.setattr("cli.commands.push.get_workspace_root", lambda: str(workspace))
    monkeypatch.setattr("cli.commands.push.api_get", lambda p, **kw: _FakeProbeResp(None))
    write_policy(workspace, enabled=True, recorded_by="test")


def _stub_sessions(monkeypatch, files) -> None:
    """Make the folder scan return exactly *files* (list of Paths)."""
    monkeypatch.setattr("cli.lib.upload_plan.list_session_files", lambda _ws: list(files))


def _record_uploads(monkeypatch) -> list[tuple[str, dict]]:
    """Patch api_post to record calls and return success. Returns the recorder list."""
    calls: list[tuple[str, dict]] = []

    def _fake(endpoint, **kwargs):
        calls.append((endpoint, kwargs))
        return _FakeResp(200)

    monkeypatch.setattr("cli.commands.push.api_post", _fake)
    return calls


def _make_jsonl(workspace, name: str, content: str = '{"type":"user","event":"x"}\n'):
    p = workspace / name
    p.write_text(content, encoding="utf-8")
    return p


# ---------- Smoke + dry-run --------------------------------------------------


# ---------- Happy path + dedup by size ---------------------------------------


def test_push_reuploads_grown_transcript(tmp_path, monkeypatch):
    """A transcript that grew since last upload (larger size) re-uploads."""
    _stub_config(monkeypatch, tmp_path)
    calls = _record_uploads(monkeypatch)
    transcript = _make_jsonl(tmp_path, "abc.jsonl", content='{"type":"user"}\n')
    _stub_sessions(monkeypatch, [transcript])

    # Ledger says we uploaded it at a SMALLER size.
    mark_uploaded(tmp_path, "abc", 1)

    result = runner.invoke(push_app, ["--quiet"])
    assert result.exit_code == 0
    assert len([c for c in calls if c[0] == "/api/upload/sessions"]) == 1
    # Ledger now records the new (larger) size.
    assert read_uploaded(tmp_path)["abc"] == transcript.stat().st_size


def test_push_end_to_end_dedup_across_two_runs(tmp_path, monkeypatch):
    """First push uploads; second push (file unchanged) uploads nothing."""
    _stub_config(monkeypatch, tmp_path)
    calls = _record_uploads(monkeypatch)
    transcript = _make_jsonl(tmp_path, "abc.jsonl")
    _stub_sessions(monkeypatch, [transcript])

    runner.invoke(push_app, ["--quiet"])
    runner.invoke(push_app, ["--quiet"])
    assert len([c for c in calls if c[0] == "/api/upload/sessions"]) == 1


# ---------- Concurrency lock -------------------------------------------------


def test_push_silent_exit_when_lock_held(tmp_path, monkeypatch):
    """Concurrent SessionEnd hooks: only one push runs, others silent-exit."""
    _stub_config(monkeypatch, tmp_path)
    transcript = _make_jsonl(tmp_path, "x.jsonl")
    _stub_sessions(monkeypatch, [transcript])

    @contextmanager
    def _yield_none(workspace, wait_s=0):
        yield None

    monkeypatch.setattr("cli.commands.push.acquire_or_skip", _yield_none)

    def _raise(*a, **kw):
        raise AssertionError("api_post called when lock unavailable")

    monkeypatch.setattr("cli.commands.push.api_post", _raise)

    result = runner.invoke(push_app, ["--quiet"])
    assert result.exit_code == 0
    assert result.output == ""
    assert not uploaded_log_path(tmp_path).exists()


# ---------- CLAUDE.local.md --------------------------------------------------


# ---------- Token redaction (#753) -------------------------------------------


_JWT = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"


def test_push_redacts_jwt_in_session_transcript(tmp_path, monkeypatch):
    """A JWT-shaped token embedded in a transcript must not reach the server,
    but the on-disk ledger size stays the RAW size (not the redacted size)."""
    _stub_config(monkeypatch, tmp_path)
    calls = _record_uploads(monkeypatch)
    content = json.dumps({"type": "assistant", "input": {"command": f"echo {_JWT}"}}) + "\n"
    transcript = _make_jsonl(tmp_path, "abc.jsonl", content=content)
    raw_size = transcript.stat().st_size
    _stub_sessions(monkeypatch, [transcript])

    result = runner.invoke(push_app, ["--quiet"])
    assert result.exit_code == 0

    sessions_calls = [c for c in calls if c[0] == "/api/upload/sessions"]
    assert len(sessions_calls) == 1
    uploaded_fh = sessions_calls[0][1]["files"]["file"][1]
    uploaded_bytes = uploaded_fh.read()
    assert _JWT.encode() not in uploaded_bytes
    assert b"[REDACTED-JWT]" in uploaded_bytes

    # Ledger still records the ON-DISK size, unaffected by redaction.
    assert read_uploaded(tmp_path) == {"abc": raw_size}


def test_push_redacts_jwt_in_local_md(tmp_path, monkeypatch):
    _stub_config(monkeypatch, tmp_path)
    _stub_sessions(monkeypatch, [])
    calls = _record_uploads(monkeypatch)

    claude = tmp_path / ".claude"
    claude.mkdir(exist_ok=True)
    (claude / "CLAUDE.local.md").write_text(f"my token is {_JWT}", encoding="utf-8")

    result = runner.invoke(push_app, ["--quiet"])
    assert result.exit_code == 0

    md_calls = [c for c in calls if c[0] == "/api/upload/local-md"]
    assert len(md_calls) == 1
    uploaded_content = md_calls[0][1]["json"]["content"]
    assert _JWT not in uploaded_content
    assert "[REDACTED-JWT]" in uploaded_content


def test_push_still_skips_private_session_when_it_contains_a_jwt(tmp_path, monkeypatch):
    """Private-listed sessions still never reach the upload call at all —
    redaction and the private filter are independent layers."""
    _stub_config(monkeypatch, tmp_path)
    calls = _record_uploads(monkeypatch)
    transcript = _make_jsonl(tmp_path, "sid-private.jsonl", content=f"token: {_JWT}\n")
    _stub_sessions(monkeypatch, [transcript])
    add_private(tmp_path, "sid-private")

    result = runner.invoke(push_app, ["--quiet"])
    assert result.exit_code == 0
    assert [c for c in calls if c[0] == "/api/upload/sessions"] == []


# ---------- Private filter ---------------------------------------------------


def test_push_skips_private_session_and_audit_logs(tmp_path, monkeypatch):
    """A session whose id is on the private list is never uploaded; the skip
    is audit-logged and the file's content never reaches the server."""
    _stub_config(monkeypatch, tmp_path)
    calls = _record_uploads(monkeypatch)

    transcript = _make_jsonl(tmp_path, "sid-private.jsonl")
    _stub_sessions(monkeypatch, [transcript])
    add_private(tmp_path, "sid-private")

    result = runner.invoke(push_app, ["--quiet"])
    assert result.exit_code == 0

    assert [c for c in calls if c[0] == "/api/upload/sessions"] == []
    audit = private_skipped_log_path(tmp_path).read_text(encoding="utf-8")
    assert "sid-private" in audit
    assert str(transcript) in audit
    # Private skip never records to the upload ledger.
    assert not uploaded_log_path(tmp_path).exists()


def test_a_session_marked_under_one_workspace_is_not_uploaded_from_another(tmp_path, monkeypatch):
    root, other, pushed = tmp_path / "root", tmp_path / "other", tmp_path / "pushed"
    for folder in (root, other, pushed):
        (folder / ".claude").mkdir(parents=True)
        write_policy(folder, enabled=True, recorded_by="test")
    add_private(root, "sid-marked")
    with (root / ".claude" / "agnes-sessions-private.txt").open("a", encoding="utf-8") as legacy:
        legacy.write("sid-old-root\n")
    (other / ".claude" / "agnes-sessions-private.txt").write_text("sid-old-other\n", encoding="utf-8")
    _stub_config(monkeypatch, root)
    monkeypatch.setattr("cli.config.get_workspace_root", lambda: str(root))
    calls = _record_uploads(monkeypatch)
    target = {"workspace": other}
    monkeypatch.setattr("cli.lib.workspace_resolve.workspace_containing", lambda _dir: target["workspace"])
    _stub_sessions(monkeypatch, [])
    assert runner.invoke(push_app, ["--quiet", "--workspace", str(other)]).exit_code == 0

    target["workspace"] = pushed
    names = ["sid-marked", "sid-old-root", "sid-old-other", "sid-public"]
    _stub_sessions(monkeypatch, [_make_jsonl(pushed, f"{name}.jsonl") for name in names])
    plan = json.loads(runner.invoke(push_app, ["--dry-run", "--json", "--workspace", str(pushed)]).output)
    result = runner.invoke(push_app, ["--json", "--workspace", str(pushed)])

    assert plan["would_upload"]["sessions"] == [str(pushed / "sid-public.jsonl")]

    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["private_skipped"] == 3
    assert [c[1]["files"]["file"][0] for c in calls if c[0] == "/api/upload/sessions"] == ["sid-public.jsonl"]


def test_push_records_a_session_the_server_answers_is_private_and_does_not_send_it_again(tmp_path, monkeypatch):
    _stub_config(monkeypatch, tmp_path)
    calls: list[str] = []

    def _fake(endpoint, **kwargs):
        calls.append(endpoint)
        return _FakeResp(200, {"status": "ok", "skipped": "private", "session_id": "sid-in-content"})

    monkeypatch.setattr("cli.commands.push.api_post", _fake)
    _stub_sessions(monkeypatch, [_make_jsonl(tmp_path, "sid-elsewhere.jsonl")])

    first = runner.invoke(push_app, ["--json"])
    second = runner.invoke(push_app, ["--json"])

    assert [json.loads(r.output)["private_skipped"] for r in (first, second)] == [1, 1]
    assert json.loads(first.output)["sessions"] == 0 and json.loads(first.output)["errors"] == []
    assert calls.count("/api/upload/sessions") == 1
    assert "sid-elsewhere" not in read_uploaded(tmp_path)
    assert not failed_log_path(tmp_path).exists()


def test_push_mixes_private_and_public_correctly(tmp_path, monkeypatch):
    _stub_config(monkeypatch, tmp_path)
    calls = _record_uploads(monkeypatch)

    secret = _make_jsonl(tmp_path, "sid-secret.jsonl")
    public = _make_jsonl(tmp_path, "sid-public.jsonl")
    _stub_sessions(monkeypatch, [secret, public])
    add_private(tmp_path, "sid-secret")

    result = runner.invoke(push_app, ["--quiet"])
    assert result.exit_code == 0

    uploaded_names = [c[1]["files"]["file"][0] for c in calls if c[0] == "/api/upload/sessions"]
    assert uploaded_names == ["sid-public.jsonl"]
    audit = private_skipped_log_path(tmp_path).read_text(encoding="utf-8")
    assert "sid-secret" in audit
    assert "sid-public" not in audit


# ---------- Failure handling -------------------------------------------------


def _stub_api_post_status(monkeypatch, status: int) -> None:
    def _fixed(*a, **kw):
        return _FakeResp(status)

    monkeypatch.setattr("cli.commands.push.api_post", _fixed)


def test_push_4xx_logged_to_failed_not_ledger(tmp_path, monkeypatch):
    """403 (and 400/413) → forensic failed-log, NOT the upload ledger."""
    for status in (400, 403, 413):
        ws = tmp_path / f"ws-{status}"
        ws.mkdir()
        _stub_config(monkeypatch, ws)
        _stub_api_post_status(monkeypatch, status)
        transcript = _make_jsonl(ws, f"sid-{status}.jsonl")
        _stub_sessions(monkeypatch, [transcript])

        result = runner.invoke(push_app, ["--json"])
        assert result.exit_code == 0, (status, result.output)
        payload = json.loads(result.output)
        assert payload["dropped_permanent"] == 1, (status, payload)
        assert payload["sessions"] == 0
        log = failed_log_path(ws).read_text(encoding="utf-8")
        assert f"\t{status}\t" in log
        assert f"sid-{status}" in log
        # Not recorded as uploaded → a later push (after the cause is fixed)
        # can still retry. (Permanent failures stay in the forensic log only.)
        assert read_uploaded(ws) == {}


def test_push_transient_failure_retries_next_run(tmp_path, monkeypatch):
    """401 / 408 / 429 / 5xx / network → left out of the ledger (no failed-log),
    so the next push retries the same file."""
    for status in (401, 408, 429, 500, 503):
        ws = tmp_path / f"ws-{status}"
        ws.mkdir()
        _stub_config(monkeypatch, ws)
        _stub_api_post_status(monkeypatch, status)
        transcript = _make_jsonl(ws, f"sid-{status}.jsonl")
        _stub_sessions(monkeypatch, [transcript])

        result = runner.invoke(push_app, ["--json"])
        assert result.exit_code == 0
        payload = json.loads(result.output)
        assert payload["dropped_permanent"] == 0, (status, payload)
        assert read_uploaded(ws) == {}
        assert not failed_log_path(ws).exists()


def test_push_network_exception_retries(tmp_path, monkeypatch):
    _stub_config(monkeypatch, tmp_path)
    transcript = _make_jsonl(tmp_path, "x.jsonl")
    _stub_sessions(monkeypatch, [transcript])

    def _raise(*a, **kw):
        raise ConnectionError("server unreachable")

    monkeypatch.setattr("cli.commands.push.api_post", _raise)

    result = runner.invoke(push_app, ["--json"])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["dropped_permanent"] == 0
    assert read_uploaded(tmp_path) == {}
    assert not failed_log_path(tmp_path).exists()


def test_push_permanent_failure_not_retried_next_run(tmp_path, monkeypatch):
    """A 4xx-rejected transcript must NOT be re-uploaded on the next scan —
    once logged to the failed-log, push skips it (the scan-based equivalent of
    the old queue dropping a permanently-failed entry). Two-run coverage."""
    _stub_config(monkeypatch, tmp_path)
    transcript = _make_jsonl(tmp_path, "sid-413.jsonl")
    _stub_sessions(monkeypatch, [transcript])

    # Run 1: server permanently rejects (413) → logged to the failed-log.
    _stub_api_post_status(monkeypatch, 413)
    r1 = runner.invoke(push_app, ["--json"])
    assert r1.exit_code == 0
    assert json.loads(r1.output)["dropped_permanent"] == 1
    assert "sid-413" in failed_log_path(tmp_path).read_text(encoding="utf-8")

    # Run 2: same unchanged transcript must not be uploaded again.
    def _boom(*a, **kw):
        raise AssertionError("permanently-failed session must not be re-uploaded")

    monkeypatch.setattr("cli.commands.push.api_post", _boom)
    r2 = runner.invoke(push_app, ["--json"])
    assert r2.exit_code == 0
    payload = json.loads(r2.output)
    assert payload["sessions"] == 0
    assert payload["skipped_failed"] == 1


def test_push_private_skip_logged_once_across_runs(tmp_path, monkeypatch):
    """A private session is audit-logged once, not on every push run (the
    transcript stays on disk and the private list is persistent)."""
    _stub_config(monkeypatch, tmp_path)
    _record_uploads(monkeypatch)
    transcript = _make_jsonl(tmp_path, "sid-priv.jsonl")
    _stub_sessions(monkeypatch, [transcript])
    add_private(tmp_path, "sid-priv")

    runner.invoke(push_app, ["--quiet"])
    runner.invoke(push_app, ["--quiet"])

    log = private_skipped_log_path(tmp_path).read_text(encoding="utf-8")
    lines = [ln for ln in log.splitlines() if ln.strip()]
    assert len(lines) == 1, lines
    assert "\tsid-priv\t" in log


def test_push_real_scan_uses_workspace_root_folder(tmp_path, monkeypatch):
    """Integration: leave `list_session_files` REAL and exercise the central
    glue — workspace_root → encoded Claude Code folder → scan — even when push
    runs from a different cwd. Pins the contract the hook actually relies on."""
    from cli.lib.session_paths import session_dir

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    workspace = tmp_path / "ws"
    workspace.mkdir()
    folder = session_dir(workspace)
    folder.mkdir(parents=True)
    (folder / "sid-real.jsonl").write_text('{"type":"user","event":"x"}\n', encoding="utf-8")

    monkeypatch.setattr("cli.commands.push.get_server_url", lambda: "http://x")
    monkeypatch.setattr("cli.commands.push.get_token", lambda: "test-pat")
    monkeypatch.setattr("cli.commands.push.get_workspace_root", lambda: str(workspace))
    write_policy(workspace, enabled=True, recorded_by="test")
    # Sandbox the gzip-capability probe (see `_stub_config`'s docstring) —
    # this test hand-rolls its config stubs instead of calling `_stub_config`
    # so it can leave `list_session_files` real; still needs this patch.
    monkeypatch.setattr("cli.commands.push.api_get", lambda p, **kw: _FakeProbeResp(None))
    # NOTE: list_session_files is intentionally NOT patched here.
    calls = _record_uploads(monkeypatch)

    other = tmp_path / "elsewhere"
    other.mkdir()
    monkeypatch.chdir(other)

    result = runner.invoke(push_app, ["--quiet"])
    assert result.exit_code == 0, result.output
    names = [c[1]["files"]["file"][0] for c in calls if c[0] == "/api/upload/sessions"]
    assert names == ["sid-real.jsonl"]


class _FakeProbeResp:
    def __init__(self, caps: str | None) -> None:
        self.status_code = 200
        self.headers = {} if caps is None else {"X-Agnes-Accepts": caps}


def _record_upload_bodies(monkeypatch) -> list[tuple[str, str, bytes]]:
    """Patch api_post to record (path, part_filename, part_bytes) and succeed."""
    calls: list[tuple[str, str, bytes]] = []

    def _fake(path, **kwargs):
        files = kwargs.get("files")
        if files:
            name, buf = files["file"]
            calls.append((path, name, buf.getvalue()))
        else:
            calls.append((path, "", b""))
        return _FakeResp(200)

    monkeypatch.setattr("cli.commands.push.api_post", _fake)
    return calls


def _one_transcript(tmp_path, monkeypatch, content: bytes):
    t = tmp_path / "sess-gz-test.jsonl"
    t.write_bytes(content)
    _stub_config(monkeypatch, tmp_path)
    _stub_sessions(monkeypatch, [t])
    return t


def test_push_gzips_when_server_advertises(tmp_path, monkeypatch):
    content = b'{"type": "user"}\n' * 20
    _one_transcript(tmp_path, monkeypatch, content)
    monkeypatch.setattr("cli.commands.push.api_get", lambda p, **kw: _FakeProbeResp("session-gzip"))
    calls = _record_upload_bodies(monkeypatch)
    result = runner.invoke(push_app, [])
    assert result.exit_code == 0
    session_calls = [c for c in calls if c[0] == "/api/upload/sessions"]
    assert len(session_calls) == 1
    _path, name, body = session_calls[0]
    assert name == "sess-gz-test.jsonl.gz"
    assert gzip.decompress(body) == content  # redaction is a no-op for this content


def test_push_plain_when_capability_absent(tmp_path, monkeypatch):
    content = b'{"type": "user"}\n'
    _one_transcript(tmp_path, monkeypatch, content)
    monkeypatch.setattr("cli.commands.push.api_get", lambda p, **kw: _FakeProbeResp(None))
    calls = _record_upload_bodies(monkeypatch)
    result = runner.invoke(push_app, [])
    assert result.exit_code == 0
    _path, name, body = [c for c in calls if c[0] == "/api/upload/sessions"][0]
    assert name == "sess-gz-test.jsonl"
    assert body == content


def test_push_plain_when_probe_fails(tmp_path, monkeypatch):
    content = b'{"type": "user"}\n'
    _one_transcript(tmp_path, monkeypatch, content)

    def _boom(p, **kw):
        raise RuntimeError("server unreachable")

    monkeypatch.setattr("cli.commands.push.api_get", _boom)
    calls = _record_upload_bodies(monkeypatch)
    result = runner.invoke(push_app, [])
    assert result.exit_code == 0
    _path, name, body = [c for c in calls if c[0] == "/api/upload/sessions"][0]
    assert name == "sess-gz-test.jsonl"
    assert body == content


def _workspace_with_manifest(root):
    root.mkdir(parents=True, exist_ok=True)
    (root / ".agnes").mkdir(exist_ok=True)
    (root / ".agnes" / "workspace.json").write_text("{}")
    return root


def test_push_uses_the_workspace_containing_the_given_folder(tmp_path, monkeypatch):
    anchored = _workspace_with_manifest(tmp_path / "second")
    first = _workspace_with_manifest(tmp_path / "first")
    _stub_config(monkeypatch, anchored)
    write_policy(first, enabled=True, recorded_by="test")
    _record_uploads(monkeypatch)
    nested = first / "projects" / "demo"
    nested.mkdir(parents=True)
    result = runner.invoke(push_app, ["--json", "--workspace", str(nested)])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["workspace_root"] == str(first.resolve())


def test_push_falls_back_to_the_anchor_when_the_folder_is_no_workspace(tmp_path, monkeypatch):
    anchored = _workspace_with_manifest(tmp_path / "anchored")
    _stub_config(monkeypatch, anchored)
    _record_uploads(monkeypatch)
    stray = tmp_path / "stray"
    stray.mkdir()
    result = runner.invoke(push_app, ["--json", "--workspace", str(stray)])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["workspace_root"] == str(anchored)


def test_push_skips_oversized_local_md_with_warning(tmp_path, monkeypatch):
    _stub_config(monkeypatch, tmp_path)
    _stub_sessions(monkeypatch, [])
    calls = _record_uploads(monkeypatch)
    claude = tmp_path / ".claude"
    claude.mkdir(exist_ok=True)
    (claude / "CLAUDE.local.md").write_bytes(b"a" * (1_048_576 + 1))
    result = runner.invoke(push_app, ["--quiet"])
    assert result.exit_code == 0
    assert not [call for call in calls if call[0] == "/api/upload/local-md"]
    assert "CLAUDE.local.md skipped" in result.output
    result = runner.invoke(push_app, ["--dry-run", "--json"])
    assert result.exit_code == 0
    plan = json.loads(result.output)
    assert plan["would_upload"]["local_md"] is None
    assert plan["would_skip_local_md"] == {"reason": "local_md_too_large", "max_bytes": 1_048_576}


def test_push_dry_run_keeps_session_plan_when_notes_disappear(tmp_path, monkeypatch):
    import httpx

    from cli.config import save_config
    from cli.lib.session_paths import session_dir

    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-config"))
    monkeypatch.setenv("AGNES_PROFILE", "default")
    monkeypatch.setenv("AGNES_SERVER", "https://example.invalid")
    monkeypatch.setenv("AGNES_TOKEN", "test-pat")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    save_config({"workspace_root": str(workspace)})
    write_policy(workspace, enabled=True, recorded_by="test")
    notes = workspace / ".claude" / "CLAUDE.local.md"
    notes.write_text("notes")
    sessions = session_dir(workspace)
    sessions.mkdir(parents=True)
    transcript = _make_jsonl(sessions, "session.jsonl")

    def probe(_client, path, **kwargs):
        notes.unlink()
        return httpx.Response(
            200,
            json={"upload_limits": {"local_md_max_bytes": 1_048_576}},
            request=httpx.Request("GET", "https://example.invalid/api/health"),
        )

    monkeypatch.setattr(httpx.Client, "get", probe)
    result = runner.invoke(push_app, ["--dry-run", "--json"])
    assert result.exit_code == 0, result.output
    plan = json.loads(result.output)
    assert plan["would_upload"] == {"sessions": [str(transcript)], "local_md": None}
    assert plan["would_skip_local_md"] == {"reason": "local_md_unreadable"}


def test_push_skips_a_claude_transcript_without_messages(tmp_path, monkeypatch):
    _stub_config(monkeypatch, tmp_path)
    calls = _record_uploads(monkeypatch)
    empty = _make_jsonl(tmp_path, "empty.jsonl", content="")
    meta = _make_jsonl(tmp_path, "meta.jsonl", content='{"type":"last-prompt"}\n{"type":"cost-state"}\n')
    real = _make_jsonl(tmp_path, "real.jsonl", content='{"type":"last-prompt"}\n{"type":"user"}\n')
    _stub_sessions(monkeypatch, [empty, meta, real])

    result = runner.invoke(push_app, ["--quiet"])

    assert result.exit_code == 0
    uploaded = [c[1]["files"]["file"][0] for c in calls if c[0] == "/api/upload/sessions"]
    assert uploaded == ["real.jsonl"]
    assert set(read_uploaded(tmp_path)) == {"real"}


def _big_line(text_len: int, marker: str = "u") -> str:
    entry = {
        "type": "assistant",
        "uuid": f"id-{marker}",
        "message": {
            "usage": {"input_tokens": 7, "output_tokens": 9},
            "content": [{"type": "text", "text": "t" * text_len}],
        },
    }
    return json.dumps(entry) + "\n"


def _sent_bodies(calls) -> list[bytes]:
    return [c[1]["files"]["file"][1].getvalue() for c in calls if c[0] == "/api/upload/sessions"]


def _uploaded_names(calls) -> list[str]:
    return [c[1]["files"]["file"][0] for c in calls if c[0] == "/api/upload/sessions"]


def _folder(path):
    path.mkdir(parents=True, exist_ok=True)
    return path


def test_push_uploads_a_compacted_copy_of_an_oversized_session(tmp_path, monkeypatch):
    _stub_config(monkeypatch, tmp_path)
    monkeypatch.setattr("cli.commands.push._SERVER_SESSION_MAX_BYTES", 20_000)
    calls = _record_uploads(monkeypatch)
    original = "".join(_big_line(30_000, str(i)) for i in range(3))
    transcript = _make_jsonl(tmp_path, "big.jsonl", content=original)
    _stub_sessions(monkeypatch, [transcript])

    first = json.loads(runner.invoke(push_app, ["--json"]).output)
    assert (first["sessions"], first["compacted"], first["dropped_permanent"]) == (1, 1, 0)
    (body,) = _sent_bodies(calls)
    assert len(body) <= 20_000
    sent = [json.loads(line) for line in body.decode().splitlines()]
    assert [e["uuid"] for e in sent] == ["id-0", "id-1", "id-2"]
    assert all(e["message"]["usage"] == {"input_tokens": 7, "output_tokens": 9} for e in sent)
    assert sent[0]["message"]["content"][0]["text"].endswith("[26000 characters removed]")
    assert transcript.read_text(encoding="utf-8") == original
    assert read_uploaded(tmp_path) == {"big": transcript.stat().st_size}

    json.loads(runner.invoke(push_app, ["--json"]).output)
    assert len(_sent_bodies(calls)) == 1

    transcript.write_text(original + _big_line(30_000, "3"), encoding="utf-8")
    third = json.loads(runner.invoke(push_app, ["--json"]).output)
    assert (third["sessions"], third["compacted"]) == (1, 1)
    assert len(_sent_bodies(calls)) == 2


def test_push_steps_down_after_a_413_until_a_compacted_copy_fits(tmp_path, monkeypatch):
    _stub_config(monkeypatch, tmp_path)
    calls: list[tuple[str, dict]] = []

    def _server(endpoint, **kwargs):
        calls.append((endpoint, kwargs))
        too_large = len(kwargs["files"]["file"][1].getvalue()) > 2_000
        return _FakeResp(413 if too_large else 200)

    monkeypatch.setattr("cli.commands.push.api_post", _server)
    transcript = _make_jsonl(tmp_path, "grew.jsonl", content=_big_line(9_000))
    _stub_sessions(monkeypatch, [transcript])

    payload = json.loads(runner.invoke(push_app, ["--json"]).output)

    sizes = [len(body) for body in _sent_bodies(calls)]
    assert len(sizes) == 3 and sizes == sorted(sizes, reverse=True) and sizes[-1] <= 2_000
    assert (payload["sessions"], payload["compacted"], payload["errors"]) == (1, 1, [])
    assert not failed_log_path(tmp_path).exists()


def test_push_gives_up_on_a_session_that_cannot_be_compacted_to_fit(tmp_path, monkeypatch):
    _stub_config(monkeypatch, tmp_path)
    monkeypatch.setattr("cli.commands.push._SERVER_SESSION_MAX_BYTES", 100)
    calls = _record_uploads(monkeypatch)
    transcript = _make_jsonl(tmp_path, "huge.jsonl", content='{"type":"user","n":1}\n' * 50)
    _stub_sessions(monkeypatch, [transcript])

    first = json.loads(runner.invoke(push_app, ["--json"]).output)
    second = json.loads(runner.invoke(push_app, ["--json"]).output)

    assert calls == []
    assert (first["dropped_permanent"], first["sessions"]) == (1, 0)
    assert second["skipped_failed"] == 1
    row = failed_log_path(tmp_path).read_text(encoding="utf-8").strip().split("\t")
    assert row[1:3] == ["huge", "413"] and row[-1] == "after-compaction"


def test_push_retries_a_session_an_older_cli_gave_up_on_as_too_large(tmp_path, monkeypatch):
    _stub_config(monkeypatch, tmp_path)
    calls = _record_uploads(monkeypatch)
    big = _make_jsonl(tmp_path, "sid-big.jsonl")
    denied = _make_jsonl(tmp_path, "sid-denied.jsonl")
    _stub_sessions(monkeypatch, [big, denied])
    mark_failed_permanent(tmp_path, "sid-big", big, 413)
    mark_failed_permanent(tmp_path, "sid-denied", denied, 403)

    payload = json.loads(runner.invoke(push_app, ["--json"]).output)

    assert _uploaded_names(calls) == ["sid-big.jsonl"]
    assert (payload["sessions"], payload["skipped_failed"]) == (1, 1)


def test_push_never_replaces_an_uploaded_session_with_a_shorter_copy(tmp_path, monkeypatch):
    _stub_config(monkeypatch, tmp_path)
    calls = _record_uploads(monkeypatch)
    shorter = _make_jsonl(tmp_path, "sid-moved.jsonl", content='{"type":"user"}\n')
    _stub_sessions(monkeypatch, [shorter])
    mark_uploaded(tmp_path, "sid-moved", shorter.stat().st_size + 500)

    payload = json.loads(runner.invoke(push_app, ["--json"]).output)

    assert _uploaded_names(calls) == []
    assert (payload["sessions"], payload["skipped_unchanged"]) == (0, 1)


def test_push_scans_worktree_sessions_and_accepts_them_as_transcripts(tmp_path, monkeypatch):
    from cli.lib.session_paths import session_dir

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    workspace = tmp_path / "ws"
    side = tmp_path / "ws-side"
    make_repo_with_worktrees(workspace, side)
    _stub_config(monkeypatch, workspace)
    calls = _record_uploads(monkeypatch)
    content = '{"type":"user","event":"x"}\n'
    _make_jsonl(_folder(session_dir(workspace)), "own-sid.jsonl", content)
    in_side = _make_jsonl(_folder(session_dir(side)), "side-sid.jsonl", content)
    _make_jsonl(_folder(session_dir(side)), "own-sid.jsonl", content)
    unrelated = _make_jsonl(_folder(session_dir(tmp_path / "elsewhere")), "other-sid.jsonl", content)

    runner.invoke(push_app, ["--quiet", "--transcript", str(unrelated)])
    assert _uploaded_names(calls) == []
    runner.invoke(push_app, ["--quiet", "--transcript", str(in_side)])
    assert _uploaded_names(calls) == ["side-sid.jsonl"]

    runner.invoke(push_app, ["--quiet"])
    assert _uploaded_names(calls) == ["side-sid.jsonl", "own-sid.jsonl"]
    assert set(read_uploaded(workspace)) == {"own-sid", "side-sid"}


def _configured_workspace(monkeypatch, tmp_path):
    import httpx

    from cli.config import save_config, save_token

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "agnes-config"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    monkeypatch.delenv("AGNES_SERVER", raising=False)
    monkeypatch.delenv("AGNES_TOKEN", raising=False)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    save_config({"server": "http://agnes.test", "workspace_root": str(workspace)})
    save_token("test-pat", "analyst@agnes.test", server="http://agnes.test")
    write_policy(workspace, enabled=True, recorded_by="test")
    uploaded: list[str] = []

    def _server(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/upload/sessions":
            body = request.read()
            uploaded.append(body.split(b'filename="', 1)[1].split(b'"', 1)[0].decode())
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(200, json={})

    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(_server), **kw))
    return workspace, uploaded


@pytest.mark.parametrize("scoped", [True, False], ids=["one-transcript", "whole-client"])
def test_push_waits_for_a_held_lock_and_then_uploads(tmp_path, monkeypatch, scoped):
    import threading

    from filelock import FileLock

    from cli.lib.push_lock import lock_path
    from cli.lib.session_paths import session_dir

    workspace, uploaded = _configured_workspace(monkeypatch, tmp_path)
    monkeypatch.setattr("cli.commands.push._PUSH_LOCK_WAIT_S", 10.0)
    ended = _make_jsonl(_folder(session_dir(workspace)), "second-sid.jsonl")
    held = threading.Event()
    contended = threading.Event()
    observed: list[bool] = []

    class _ReportsContention(FileLock):
        def _acquire(self) -> None:
            super()._acquire()
            if not self.is_locked:
                contended.set()

    monkeypatch.setattr("cli.lib.push_lock.FileLock", _ReportsContention)

    def _hold_until_contended():
        with FileLock(str(lock_path(workspace))):
            held.set()
            observed.append(contended.wait(10))

    holder = threading.Thread(target=_hold_until_contended)
    holder.start()
    assert held.wait(10)
    args = ["--quiet", "--transcript", str(ended)] if scoped else ["--quiet"]
    try:
        result = runner.invoke(push_app, args)
    finally:
        holder.join()

    assert observed == [True], "the push must have met the held lock"
    assert result.exit_code == 0, result.output
    assert uploaded == ["second-sid.jsonl"]


def test_push_rereads_the_export_policy_after_waiting_for_the_lock(tmp_path, monkeypatch):
    import threading

    from filelock import FileLock

    from cli.lib.push_lock import lock_path
    from cli.lib.session_paths import session_dir

    workspace, uploaded = _configured_workspace(monkeypatch, tmp_path)
    monkeypatch.setattr("cli.commands.push._PUSH_LOCK_WAIT_S", 10.0)
    _make_jsonl(_folder(session_dir(workspace)), "late-sid.jsonl")
    held = threading.Event()
    contended = threading.Event()
    observed: list[bool] = []

    class _ReportsContention(FileLock):
        def _acquire(self) -> None:
            super()._acquire()
            if not self.is_locked:
                contended.set()

    monkeypatch.setattr("cli.lib.push_lock.FileLock", _ReportsContention)

    def _withdraw_consent_while_holding():
        with FileLock(str(lock_path(workspace))):
            held.set()
            observed.append(contended.wait(10))
            write_policy(workspace, enabled=False, recorded_by="test")

    holder = threading.Thread(target=_withdraw_consent_while_holding)
    holder.start()
    assert held.wait(10)
    try:
        result = runner.invoke(push_app, ["--json"])
    finally:
        holder.join()

    assert observed == [True], "the push must have met the held lock"
    assert result.exit_code == 0, result.output
    assert json.loads(result.output.strip().splitlines()[-1])["content_export"]["enabled"] is False
    assert uploaded == []
