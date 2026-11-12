from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from app import switches


def _git(*args: str, cwd: Path | None = None) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    return subprocess.run(
        ["git", *args], cwd=str(cwd) if cwd else None, env=env, capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "data"
    (d / "marketplaces").mkdir(parents=True)
    monkeypatch.setenv("DATA_DIR", str(d))
    return d


@pytest.fixture
def switch_on(monkeypatch):
    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == "marketplace_manifest_dir" else real(name)
    )


@pytest.fixture
def subfolder_remote(tmp_path):
    work = tmp_path / "work"
    (work / "plugin" / ".claude-plugin").mkdir(parents=True)
    (work / ".claude-plugin").mkdir()
    (work / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps({"name": "root", "plugins": [{"name": "rooted", "source": "./plugins/rooted"}]})
    )
    (work / "plugin" / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "scout"}))
    (work / "plugin" / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps({"name": "scout", "plugins": [{"name": "scout", "source": "./"}]})
    )
    (work / "plugin" / "SKILL.md").write_text("skill\n")
    _git("init", "-b", "main", cwd=work)
    _git("add", ".", cwd=work)
    _git("commit", "-m", "layout", cwd=work)
    _git("tag", "v1.0.0", cwd=work)
    bare = tmp_path / "remote.git"
    _git("clone", "--bare", str(work), str(bare))
    return bare.resolve().as_uri()


def _spec(url: str, manifest_dir: str | None) -> dict:
    return {"id": "scoutmkt", "name": "Scout", "url": url, "ref": "v1.0.0", "manifest_dir": manifest_dir}


def test_subfolder_manifest_sources_resolve_from_that_folder(data_dir, switch_on, subfolder_remote):
    from src.marketplace import _sync_spec, read_plugins
    from src.marketplace_filter import _contained_plugin_dir

    result = _sync_spec(_spec(subfolder_remote, "plugin"))
    assert result["manifest_dir"] == "plugin"

    plugins = read_plugins("scoutmkt", result["manifest_dir"])
    assert [(p["name"], p["source"]) for p in plugins] == [("scout", "./plugin")]
    plugin_dir = _contained_plugin_dir(data_dir / "marketplaces", "scoutmkt", "scout", source=plugins[0]["source"])
    assert plugin_dir == data_dir / "marketplaces" / "scoutmkt" / "plugin"


def test_absent_or_switched_off_manifest_dir_reads_the_root(data_dir, monkeypatch, subfolder_remote):
    from src.marketplace import _sync_spec, read_plugins

    monkeypatch.setattr(switches, "switch_value", lambda name: False)
    result = _sync_spec(_spec(subfolder_remote, "plugin"))
    assert result["manifest_dir"] is None
    assert [(p["name"], p["source"]) for p in read_plugins("scoutmkt")] == [("rooted", "./plugins/rooted")]


def test_sync_fails_when_the_folder_has_no_manifest(data_dir, switch_on, subfolder_remote):
    from src.marketplace import _sync_spec

    with pytest.raises(ValueError, match="no .claude-plugin/marketplace.json in manifest_dir 'missing'"):
        _sync_spec(_spec(subfolder_remote, "missing"))


@pytest.mark.parametrize("value", ["../x", "a/../b", "x/..", "/etc", "/", ".git", "a/.git", "a\\b", "c:x", "a//b"])
def test_escaping_manifest_dir_is_refused(data_dir, switch_on, value):
    from src.marketplace import _sync_spec, normalize_manifest_dir

    with pytest.raises(ValueError, match="manifest_dir must be a folder inside the repository"):
        normalize_manifest_dir(value)
    with pytest.raises(ValueError, match="manifest_dir must be a folder inside the repository"):
        _sync_spec(_spec("https://example.test/never-cloned.git", value))
    assert not (data_dir / "marketplaces" / "scoutmkt").exists()


def test_symlinked_manifest_dir_outside_the_clone_is_refused(data_dir, tmp_path):
    from src.marketplace import marketplace_root, read_plugins

    outside = tmp_path / "outside"
    (outside / ".claude-plugin").mkdir(parents=True)
    (outside / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps({"name": "x", "plugins": [{"name": "leak", "source": "./"}]})
    )
    clone = data_dir / "marketplaces" / "linkmkt"
    clone.mkdir()
    (clone / "agnes").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="resolves outside the repository"):
        marketplace_root(clone, "agnes")
    assert read_plugins("linkmkt", "agnes") == []


def test_failed_folder_check_restores_the_previous_checkout(data_dir, switch_on, subfolder_remote, tmp_path):
    from src.marketplace import _sync_spec

    first = _sync_spec(_spec(subfolder_remote, "plugin"))
    work = tmp_path / "work"
    _git("rm", "-q", "plugin/.claude-plugin/marketplace.json", cwd=work)
    _git("commit", "-qm", "drop manifest", cwd=work)
    _git("tag", "v2.0.0", cwd=work)
    _git("push", "-q", str(tmp_path / "remote.git"), "v2.0.0", cwd=work)

    with pytest.raises(ValueError, match="no .claude-plugin/marketplace.json in manifest_dir 'plugin'"):
        _sync_spec({**_spec(subfolder_remote, "plugin"), "ref": "v2.0.0"})
    clone = data_dir / "marketplaces" / "scoutmkt"
    assert _git("rev-parse", "HEAD", cwd=clone) == first["commit"]
    assert (clone / "plugin" / ".claude-plugin" / "marketplace.json").is_file()


def test_manifest_symlinked_out_of_the_clone_fails_the_sync(data_dir, switch_on, tmp_path):
    from src.marketplace import _sync_spec

    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"name": "x", "plugins": [{"name": "leak", "source": "./"}]}))
    work = tmp_path / "linkwork"
    (work / "agnes" / ".claude-plugin").mkdir(parents=True)
    (work / "agnes" / ".claude-plugin" / "marketplace.json").symlink_to(outside)
    _git("init", "-q", "-b", "main", cwd=work)
    _git("add", ".", cwd=work)
    _git("commit", "-qm", "link", cwd=work)
    _git("tag", "v1.0.0", cwd=work)

    with pytest.raises(ValueError, match="the manifest in manifest_dir 'agnes' resolves outside the repository"):
        _sync_spec(_spec(work.resolve().as_uri(), "agnes"))


def test_switched_off_folder_marketplaces_are_not_served(monkeypatch):
    from src import marketplace_filter

    class _Registry:
        def list_non_builtin(self):
            return [
                {"id": "scoutmkt", "manifest_dir": None, "synced_manifest_dir": "plugin"},
                {"id": "fresh", "manifest_dir": "plugin", "synced_manifest_dir": None},
                {"id": "plain", "manifest_dir": None, "synced_manifest_dir": None},
            ]

    monkeypatch.setattr(marketplace_filter, "marketplace_registry_repo", lambda: _Registry())
    monkeypatch.setattr(switches, "switch_value", lambda name: False)
    assert marketplace_filter._folder_marketplaces_while_switched_off() == frozenset({"scoutmkt"})
    monkeypatch.setattr(switches, "switch_value", lambda name: True)
    assert marketplace_filter._folder_marketplaces_while_switched_off() == frozenset()


def test_marker_is_recorded_only_after_the_rows_are_written(data_dir, monkeypatch):
    from src import marketplace

    clone = data_dir / "marketplaces" / "cachemkt" / ".claude-plugin"
    clone.mkdir(parents=True)
    (clone / "marketplace.json").write_text(json.dumps({"name": "c", "plugins": [{"name": "p", "source": "./"}]}))

    class _Failing:
        def replace_for_marketplace(self, slug, rows):
            raise RuntimeError("database unavailable")

    monkeypatch.setattr("src.repositories.marketplace_plugins_repo", lambda: _Failing())
    recorded = []
    marketplace._refresh_plugin_cache("cachemkt", on_written=lambda: recorded.append(True))
    assert recorded == []
