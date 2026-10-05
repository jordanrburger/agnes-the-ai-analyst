from pathlib import Path

import pytest

from cli.lib import workspace_manifest as WM


def test_ensure_add_remove_roundtrip(tmp_path):
    m = WM.ensure_manifest(tmp_path, server="https://a.example", clients=["claude-code"], version="1.0")
    assert (tmp_path / ".agnes/workspace.json").exists() and m.schema_version == 1 and len(m.workspace_id) >= 32
    assert WM.add_client(tmp_path, "codex").clients == ["claude-code", "codex"]
    assert WM.add_client(tmp_path, "codex").clients == ["claude-code", "codex"]
    assert WM.remove_client(tmp_path, "codex").clients == ["claude-code"]
    assert WM.ensure_manifest(tmp_path, server="x", clients=["codex"], version="2").clients == ["claude-code"]


def test_manifest_never_written_to_home(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    with pytest.raises(ValueError):
        WM.write_manifest(tmp_path, WM.Manifest(1, "id", "s", ["codex"], "v"))


def test_absent_is_none_and_garbage_is_value_error(tmp_path):
    assert WM.read_manifest(tmp_path) is None
    (tmp_path / ".agnes").mkdir()
    (tmp_path / ".agnes/workspace.json").write_text("{not json")
    with pytest.raises(ValueError):
        WM.read_manifest(tmp_path)


def test_manifest_is_a_workspace_marker(tmp_path):
    from cli.lib.workspace_resolve import is_workspace_shaped

    assert not is_workspace_shaped(tmp_path)
    WM.ensure_manifest(tmp_path, server="s", clients=["codex"], version="v")
    assert is_workspace_shaped(tmp_path)


def test_delete_manifest_removes_the_empty_directory(tmp_path):
    WM.ensure_manifest(tmp_path, server="s", clients=["claude-code", "codex"], version="1")
    WM.delete_manifest(tmp_path)
    assert not (tmp_path / ".agnes").exists()


def test_delete_manifest_keeps_a_directory_with_other_files(tmp_path):
    WM.ensure_manifest(tmp_path, server="s", clients=["claude-code", "codex"], version="1")
    (tmp_path / ".agnes/other").write_text("x")
    WM.delete_manifest(tmp_path)
    assert WM.read_manifest(tmp_path) is None
    assert (tmp_path / ".agnes/other").exists()
