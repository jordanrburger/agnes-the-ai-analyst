from __future__ import annotations

import os
from pathlib import Path

import pytest

from cli import profile


@pytest.fixture
def iso(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg))
    for name in ("AGNES_PROFILE", "AGNES_SESSION_ID", "AGNES_SERVER", "AGNES_TOKEN", "AGNES_LOCAL_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("cli.profile.agnes_home", lambda: home / ".agnes")
    monkeypatch.chdir(tmp_path)
    profile.set_explicit_profile(None)
    (cfg / "profiles" / "acme").mkdir(parents=True)
    yield {"home": home, "cfg": cfg, "acme": cfg / "profiles" / "acme", "tmp": tmp_path}
    profile.set_explicit_profile(None)


def test_config_dir_follows_profile(iso):
    from cli.config import _config_dir

    assert _config_dir() == iso["cfg"]
    with profile.activated("acme"):
        assert _config_dir() == iso["acme"]


def test_config_dir_creates_named_profile_dir(iso):
    import shutil

    from cli.config import _config_dir

    shutil.rmtree(iso["acme"])
    with profile.activated("acme"):
        assert _config_dir().is_dir()


def test_state_files_land_in_profile_dir(iso):
    from cli.config import get_sync_state, load_config, save_config, save_sync_state, save_token
    from cli.token_status import _marker_path
    from cli.update_check import _cache_path
    from cli.upgrade_status import _status_path

    acme = iso["acme"]
    with profile.activated("acme"):
        save_config({"server": "https://agnes.acme.example.com"})
        save_token("tok", "a@example.com")
        save_sync_state({"tables": {"t": 1}})
        assert load_config()["server"] == "https://agnes.acme.example.com"
        assert get_sync_state() == {"tables": {"t": 1}}
        assert _cache_path() == acme / "update_check.json"
        assert _status_path() == acme / "upgrade_status.json"
        assert _marker_path().parent == acme
    assert (acme / "config.yaml").is_file()
    assert (acme / "token.json").is_file()
    assert (acme / "sync_state.json").is_file()
    assert not (iso["cfg"] / "token.json").exists()
    assert not (iso["cfg"] / "config.yaml").exists()


def test_invalidate_update_cache_targets_profile(iso):
    from cli.commands.self_upgrade import _invalidate_update_cache

    (iso["acme"] / "update_check.json").write_text("{}", encoding="utf-8")
    (iso["cfg"] / "update_check.json").write_text("{}", encoding="utf-8")
    with profile.activated("acme"):
        _invalidate_update_cache()
    assert not (iso["acme"] / "update_check.json").exists()
    assert (iso["cfg"] / "update_check.json").exists()


def test_workspace_baseline_in_profile_dir(iso):
    from cli.lib.initial_workspace import _baseline_path

    with profile.activated("acme"):
        assert _baseline_path(iso["tmp"]).parent == iso["acme"] / "workspace-baselines"


def test_error_log_resolved_at_call_time(iso):
    from cli.client import _log_traceback

    def _log():
        try:
            raise RuntimeError("boom")
        except RuntimeError as exc:
            return Path(_log_traceback(exc, context="t"))

    assert _log() == iso["cfg"] / "last-error.log"
    with profile.activated("acme"):
        assert _log() == iso["acme"] / "last-error.log"
    assert (iso["acme"] / "last-error.log").is_file()


def test_server_moved_path_matches_and_creates_nothing(iso):
    import shutil

    from cli.server_moved import config_file_path

    shutil.rmtree(iso["acme"])
    with profile.activated("acme"):
        assert Path(config_file_path()) == iso["acme"] / "config.yaml"
    assert not iso["acme"].exists()


def test_deferred_update_sentinel_is_shared(iso, monkeypatch):
    from cli.commands import statusline

    monkeypatch.setattr(statusline, "_IS_WINDOWS", True)
    (iso["cfg"] / "deferred-update.active").write_text("", encoding="utf-8")
    with profile.activated("acme"):
        assert statusline._deferred_update_in_progress() is True
    os.unlink(iso["cfg"] / "deferred-update.active")
    (iso["acme"] / "deferred-update.active").write_text("", encoding="utf-8")
    with profile.activated("acme"):
        assert statusline._deferred_update_in_progress() is False


def test_rollback_artifacts_are_shared(iso):
    from cli.commands.self_upgrade import _last_known_good_path, _wheel_cache_dir

    with profile.activated("acme"):
        assert _last_known_good_path() == iso["cfg"] / "last_known_good.json"
        assert _wheel_cache_dir() == iso["cfg"] / "wheels"


def test_bootstrap_token_paths(iso):
    from cli.commands.onboard import _bootstrap_token_path

    assert _bootstrap_token_path() == iso["home"] / ".agnes" / "token"
    with profile.activated("acme"):
        assert _bootstrap_token_path() == iso["home"] / ".agnes" / "profiles" / "acme" / "token"


def test_update_bootstrap_cleanup_removes_profile_token(iso):
    from cli.commands.update import _step_bootstrap_token_cleanup

    default_token = iso["home"] / ".agnes" / "token"
    acme_token = iso["home"] / ".agnes" / "profiles" / "acme" / "token"
    for p in (default_token, acme_token):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("pat", encoding="utf-8")
    report = [{"stage": "pull", "status": "ok"}]
    with profile.activated("acme"):
        _step_bootstrap_token_cleanup(report)
    assert not acme_token.exists()
    assert default_token.exists()


def test_init_bootstrap_cleanup_uses_profile_path(iso):
    from cli.commands.init import _remove_bootstrap_token

    acme_token = iso["home"] / ".agnes" / "profiles" / "acme" / "token"
    acme_token.parent.mkdir(parents=True)
    acme_token.write_text("pat", encoding="utf-8")
    with profile.activated("acme"):
        _remove_bootstrap_token()
    assert not acme_token.exists()
