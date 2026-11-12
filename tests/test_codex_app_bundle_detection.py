import os
import stat

import pytest

from cli.clients import codex


@pytest.fixture
def no_codex_on_path(monkeypatch):
    monkeypatch.setattr(codex, "resolve_client", lambda name: None)


def _executable(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\necho codex-cli 9.9.9\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def test_the_chatgpt_app_codex_is_found_when_none_is_on_path(no_codex_on_path, tmp_path, monkeypatch):
    bundled = _executable(tmp_path / "ChatGPT.app" / "Contents" / "Resources" / "codex")
    monkeypatch.setattr(codex, "_app_bundled_codex", lambda: [tmp_path / "missing" / "codex", bundled])
    assert codex._codex_cmd() == [str(bundled)]
    found = codex.Codex().detect()
    assert found is not None and found.binary == str(bundled) and found.version == "9.9.9"


def test_codex_on_path_wins_over_the_app(tmp_path, monkeypatch):
    bundled = _executable(tmp_path / "app" / "codex")
    monkeypatch.setattr(codex, "resolve_client", lambda name: "/usr/local/bin/codex")
    monkeypatch.setattr(codex, "_app_bundled_codex", lambda: [bundled])
    assert codex._codex_cmd() == ["/usr/local/bin/codex"]


def test_a_non_executable_bundle_file_is_ignored(no_codex_on_path, tmp_path, monkeypatch):
    bundled = tmp_path / "codex"
    bundled.write_text("")
    os.chmod(bundled, 0o644)
    monkeypatch.setattr(codex, "_app_bundled_codex", lambda: [bundled])
    assert codex._codex_cmd() is None


def test_the_app_locations_are_macos_only(monkeypatch, tmp_path):
    monkeypatch.setattr(codex.sys, "platform", "linux")
    assert codex._app_bundled_codex() == []
    monkeypatch.setattr(codex.sys, "platform", "darwin")
    monkeypatch.setattr(codex.Path, "home", lambda: tmp_path)
    assert codex._app_bundled_codex() == [
        codex.Path("/Applications/ChatGPT.app/Contents/Resources/codex"),
        tmp_path / "Applications" / "ChatGPT.app" / "Contents" / "Resources" / "codex",
    ]
