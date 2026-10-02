import pytest


def test_enabled_clients_default_and_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    from cli import clients

    assert clients.enabled_clients() == ["claude-code"]
    clients.set_enabled_clients(["codex", "claude-code"])
    assert clients.enabled_clients() == ["codex", "claude-code"]
    with pytest.raises(ValueError):
        clients.set_enabled_clients(["cursor"])
    with pytest.raises(ValueError):
        clients.set_enabled_clients([])
    assert clients.enabled_clients() == ["codex", "claude-code"]
    clients.reset_enabled_clients()
    assert clients.enabled_clients() == ["claude-code"]


def test_workspace_clients_legacy_and_manifest(tmp_path):
    from cli import clients

    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "init-complete").write_text("")
    assert clients.workspace_clients(tmp_path) == ["claude-code"]
    (tmp_path / ".agnes").mkdir()
    (tmp_path / ".agnes" / "workspace.json").write_text(
        '{"schema_version": 1, "workspace_id": "x", "server": "https://a.example", '
        '"clients": ["claude-code", "codex"], "created_by": "1.0"}'
    )
    assert clients.workspace_clients(tmp_path) == ["claude-code", "codex"]


def test_workspace_clients_empty_without_any_marker(tmp_path):
    from cli import clients

    assert clients.workspace_clients(tmp_path) == []


def test_registry_lookup_and_placeholder():
    from cli import clients

    assert [c.definition.id for c in clients.all_clients()] == ["claude-code", "codex"]
    assert clients.get("codex").definition.label == "Codex"
    with pytest.raises(KeyError):
        clients.get("cursor")
