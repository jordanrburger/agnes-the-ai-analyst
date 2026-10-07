import json
import os
from pathlib import Path

import pytest

from cli.clients import _codex_sessions as S
from cli.commands.push import push_app
from cli.lib.private_list import add_private
from cli.lib.upload_log import private_skipped_log_path, read_uploaded
from tests._cli import CliRunner
from tests.test_cli_push import _record_uploads, _stub_config, _stub_sessions


def _write(path: Path, cwd: str, turn_cwds: list[str], sid="01a0"):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        {
            "ordinal": 0,
            "timestamp": "t",
            "type": "session_meta",
            "payload": {"id": sid, "cwd": cwd, "originator": "codex_cli", "cli_version": "0.159.2"},
        }
    ]
    for c in turn_cwds:
        lines.append(
            {"ordinal": len(lines), "timestamp": "t", "type": "turn_context", "payload": {"cwd": c, "model": "m"}}
        )
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")


runner = CliRunner()


def test_locator_picks_root_sessions_including_archived_and_realpaths(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    link = tmp_path / "link"
    os.symlink(ws, link)
    home = tmp_path / ".codex"
    _write(home / "sessions/2026/09/30/rollout-a.jsonl", str(ws), [str(ws)], "a")
    _write(home / "archived_sessions/rollout-b.jsonl", str(link), [str(link)], "b")
    _write(home / "sessions/2026/09/30/rollout-c.jsonl", str(ws / "projects/p"), [str(ws / "projects/p")], "c")
    _write(home / "sessions/2026/09/30/rollout-d.jsonl", str(tmp_path / "other"), [str(tmp_path / "other")], "d")
    assert sorted(p.name for p in S.session_files(ws, home)) == ["rollout-a.jsonl", "rollout-b.jsonl"]


def test_resumed_elsewhere_is_skipped_with_reason(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    home = tmp_path / ".codex"
    f = home / "sessions/2026/09/30/rollout-e.jsonl"
    _write(f, str(ws), [str(ws), str(tmp_path / "elsewhere")], "e")
    assert S.session_files(ws, home) == []
    assert S.skipped(ws, home) == [(f, "resumed_elsewhere")]


def test_non_rollout_and_missing_home_are_ignored(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    home = tmp_path / ".codex"
    assert S.session_files(ws, home) == []
    bad = home / "sessions/rollout-x.jsonl"
    bad.parent.mkdir(parents=True)
    bad.write_text('{"type": "other"}\n')
    assert S.read_rollout_meta(bad) is None
    assert S.session_files(ws, home) == []


@pytest.fixture
def push_env(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    (ws / ".claude").mkdir(parents=True)
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    _stub_config(monkeypatch, ws)
    _stub_sessions(monkeypatch, [])
    return ws, _record_uploads(monkeypatch)


def _names(uploads):
    return [kw["files"]["file"][0] for _ep, kw in uploads if "files" in kw]


def test_push_uploads_codex_rollout_under_client_prefixed_name(push_env, tmp_path):
    ws, uploads = push_env
    _write(tmp_path / ".codex/sessions/2026/09/30/rollout-f.jsonl", str(ws), [str(ws)], "f")
    (ws / ".agnes").mkdir()
    (ws / ".agnes/workspace.json").write_text(
        json.dumps({"schema_version": 1, "workspace_id": "x" * 32, "server": "s", "clients": ["codex"], "version": "1"})
    )
    r = runner.invoke(push_app, ["--quiet"])
    assert r.exit_code == 0, r.output
    assert _names(uploads) == ["codex-f.jsonl"]
    assert "codex-f" in read_uploaded(ws)
    runner.invoke(push_app, ["--quiet"])
    assert _names(uploads) == ["codex-f.jsonl"]


def test_push_transcript_flag_uploads_that_file_only(push_env, tmp_path):
    ws, uploads = push_env
    f = tmp_path / ".codex/sessions/2026/09/30/rollout-g.jsonl"
    _write(f, str(ws), [str(ws)], "g")
    _write(tmp_path / ".codex/sessions/2026/09/30/rollout-h.jsonl", str(ws), [str(ws)], "h")
    r = runner.invoke(push_app, ["--quiet", "--client", "codex", "--transcript", str(f)])
    assert r.exit_code == 0, r.output
    assert _names(uploads) == ["codex-g.jsonl"]


def test_push_transcript_from_another_workspace_is_not_uploaded(push_env, tmp_path):
    _ws, uploads = push_env
    f = tmp_path / ".codex/sessions/2026/09/30/rollout-i.jsonl"
    _write(f, str(tmp_path / "other"), [str(tmp_path / "other")], "i")
    r = runner.invoke(push_app, ["--quiet", "--client", "codex", "--transcript", str(f)])
    assert r.exit_code == 0
    assert _names(uploads) == []


def test_push_resumed_elsewhere_logged_once_never_uploaded(push_env, tmp_path):
    ws, uploads = push_env
    _write(tmp_path / ".codex/sessions/2026/09/30/rollout-j.jsonl", str(ws), [str(ws), str(tmp_path)], "j")
    for _ in range(2):
        r = runner.invoke(push_app, ["--quiet", "--client", "codex"])
        assert r.exit_code == 0, r.output
    assert _names(uploads) == []
    lines = private_skipped_log_path(ws).read_text().splitlines()
    assert len(lines) == 1 and lines[0].endswith("reason=resumed_elsewhere") and "\tj\t" in lines[0]


def test_push_codex_private_session_is_skipped(push_env, tmp_path):
    ws, uploads = push_env
    _write(tmp_path / ".codex/sessions/2026/09/30/rollout-k.jsonl", str(ws), [str(ws)], "k")
    add_private(ws, "k")
    r = runner.invoke(push_app, ["--quiet", "--client", "codex"])
    assert r.exit_code == 0, r.output
    assert _names(uploads) == []


def test_push_codex_rollout_is_redacted(push_env, tmp_path):
    ws, uploads = push_env
    f = tmp_path / ".codex/sessions/2026/09/30/rollout-l.jsonl"
    _write(f, str(ws), [str(ws)], "l")
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnopqrstuvwxyz0123"
    with open(f, "a") as fh:
        fh.write(json.dumps({"type": "x", "t": jwt}) + "\n")
    runner.invoke(push_app, ["--quiet", "--client", "codex"])
    sent = uploads[0][1]["files"]["file"][1].getvalue().decode()
    assert jwt not in sent


def test_push_unknown_client_is_rejected(push_env):
    r = runner.invoke(push_app, ["--client", "cursor"])
    assert r.exit_code == 2


def test_claude_transcript_flag_only_uploads_a_file_of_the_workspace_session_folder(push_env, tmp_path):
    ws, uploads = push_env
    stray = tmp_path / "elsewhere.jsonl"
    stray.write_text('{"type": "user", "message": {"role": "user", "content": "secret"}}\n')
    from cli.main import app
    from tests._cli import CliRunner

    r = CliRunner().invoke(app, ["push", "--quiet", "--client", "claude-code", "--transcript", str(stray)])
    assert r.exit_code == 0, r.output
    assert _names(uploads) == []


def test_a_transcript_outside_the_codex_session_folders_is_not_uploaded(push_env, tmp_path):
    ws, uploads = push_env
    stray = tmp_path / "elsewhere" / "rollout-s.jsonl"
    _write(stray, str(ws), [str(ws)], "s")
    link = tmp_path / ".codex/sessions/2026/09/30/rollout-link.jsonl"
    link.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(stray, link)
    for path in (stray, link):
        r = runner.invoke(push_app, ["--quiet", "--client", "codex", "--transcript", str(path)])
        assert r.exit_code == 0, r.output
    assert _names(uploads) == []


def test_a_session_id_that_is_not_an_id_never_reaches_the_ledgers(push_env, tmp_path):
    ws, uploads = push_env
    bad = "x\ty\nz"
    _write(tmp_path / ".codex/sessions/2026/09/30/rollout-bad.jsonl", str(ws), [str(ws), str(tmp_path)], bad)
    r = runner.invoke(push_app, ["--quiet", "--client", "codex"])
    assert r.exit_code == 0, r.output
    assert _names(uploads) == []
    log = private_skipped_log_path(ws)
    assert not log.exists() or log.read_text() == ""


def test_a_push_reads_each_rollout_once(push_env, tmp_path, monkeypatch):
    ws, uploads = push_env
    _write(tmp_path / ".codex/sessions/2026/09/30/rollout-o.jsonl", str(ws), [str(ws)], "o")
    _write(tmp_path / ".codex/sessions/2026/09/30/rollout-p.jsonl", str(ws), [str(ws), str(tmp_path)], "p")
    scans: list[int] = []
    real = S._classify

    def counting(workspace, codex_home):
        scans.append(1)
        return real(workspace, codex_home)

    monkeypatch.setattr(S, "_classify", counting)
    r = runner.invoke(push_app, ["--quiet", "--client", "codex"])
    assert r.exit_code == 0, r.output
    assert _names(uploads) == ["codex-o.jsonl"]
    assert len(scans) == 1
    assert private_skipped_log_path(ws).read_text().count("reason=resumed_elsewhere") == 1
