import pytest

from src.voice import config as voice_config_module
from src.voice.config import VoiceNotConfigured, require_voice_ready, voice_config, voice_credentials


class _Vault:
    def __init__(self, rows):
        self.rows = rows

    def get(self, name):
        return self.rows.get(name)


def _setup(monkeypatch, *, voice=None, rows=None):
    section = {"enabled": True, **(voice or {})}

    def fake_get_value(*keys, default=None):
        if keys and keys[0] == "voice" and len(keys) == 2:
            return section.get(keys[1], default)
        return default

    monkeypatch.setattr(voice_config_module, "get_value", fake_get_value)
    monkeypatch.setattr(voice_config_module, "system_secrets_repo", lambda: _Vault(rows or {}))


def test_defaults_without_section(monkeypatch):
    monkeypatch.setattr(voice_config_module, "get_value", lambda *k, default=None: default)
    cfg = voice_config()
    assert cfg.enabled is False
    assert cfg.provider == "gemini"
    assert cfg.model == "gemini-3.1-flash-live-preview"
    assert cfg.api_version == "v1alpha"
    assert cfg.agent_max_concurrent_calls == 10
    assert cfg.max_call_minutes == 20


def test_voice_not_configured_without_key(monkeypatch):
    _setup(monkeypatch, rows={})
    assert voice_credentials() is None
    with pytest.raises(VoiceNotConfigured):
        require_voice_ready()


def test_voice_not_configured_when_switch_off(monkeypatch):
    _setup(monkeypatch, voice={"enabled": False}, rows={"voice/gemini_api_key": "k"})
    with pytest.raises(VoiceNotConfigured):
        require_voice_ready()


def test_voice_not_configured_for_unknown_provider(monkeypatch):
    _setup(monkeypatch, voice={"provider": "other"}, rows={"voice/gemini_api_key": "k"})
    with pytest.raises(VoiceNotConfigured):
        require_voice_ready()


def test_phone_needs_twilio_rows(monkeypatch):
    _setup(monkeypatch, rows={"voice/gemini_api_key": "k", "voice/twilio_account_sid": "AC1"})
    cfg, creds = require_voice_ready()
    assert cfg.enabled and creds.gemini_api_key == "k"
    with pytest.raises(VoiceNotConfigured):
        require_voice_ready(phone=True)
    _setup(
        monkeypatch,
        rows={"voice/gemini_api_key": "k", "voice/twilio_account_sid": "AC1", "voice/twilio_auth_token": "t"},
    )
    _, creds = require_voice_ready(phone=True)
    assert creds.twilio_account_sid == "AC1" and creds.twilio_auth_token == "t"
