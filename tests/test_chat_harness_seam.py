import pytest

from app.chat.config import ChatConfig
from app.chat.harness import APPROVED_HARNESSES, DEFAULT_HARNESS
from app.chat.runner import _real_agent_loop, _select_harness
from app.main import _chat_harness_ok


def test_default_harness_is_approved():
    assert DEFAULT_HARNESS in APPROVED_HARNESSES


def test_registry_resolves_claude_code_and_default():
    assert _select_harness("claude-code") is _real_agent_loop
    assert _select_harness(None) is _real_agent_loop
    assert _select_harness("") is _real_agent_loop


def test_unknown_inherited_id_degrades_to_default(capsys):
    assert _select_harness("space-modulator-9000") is _real_agent_loop
    assert "space-modulator-9000" in capsys.readouterr().err


def test_boot_gate_accepts_approved_and_disabled(monkeypatch):
    from app import instance_config

    assert _chat_harness_ok(ChatConfig(enabled=True, harness="claude-code")) is True
    assert _chat_harness_ok(ChatConfig(enabled=False, harness="whatever")) is True
    config = {"features": {"copilot_harness": False}}
    monkeypatch.setattr(instance_config, "_instance_config", config)
    assert _chat_harness_ok(ChatConfig(enabled=True, harness="copilot", provider="docker")) is False
    config["features"]["copilot_harness"] = True
    assert _chat_harness_ok(ChatConfig(enabled=True, harness="copilot", provider="docker")) is False
    assert _chat_harness_ok(ChatConfig(enabled=True, harness="copilot", provider="kai-agent")) is False


def test_boot_gate_refuses_unknown_explicit_harness():
    assert _chat_harness_ok(ChatConfig(enabled=True, harness="not-a-harness")) is False


def test_config_parses_harness_key(tmp_path):
    from app.chat.config import load_chat_config

    cfg_file = tmp_path / "instance.yaml"
    cfg_file.write_text("chat:\n  enabled: true\n  harness: claude-code\n")
    cfg = load_chat_config(cfg_file)
    assert cfg.harness == "claude-code"
    cfg_file.write_text("chat:\n  enabled: true\n")
    assert load_chat_config(cfg_file).harness == "claude-code"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("src.repositories.use_pg", lambda: True)
        assert load_chat_config(cfg_file).harness == "copilot"
        cfg_file.write_text("chat:\n  enabled: true\n  harness: claude-code\n")
        assert load_chat_config(cfg_file).harness == "claude-code"


def test_copilot_selection_uses_the_running_manager_until_restart(tmp_path, monkeypatch):
    from app import instance_config
    from app.chat.copilot_policy import copilot_enabled, current_model_policy, current_routing_policy, selected_copilot
    from app.chat.manager import ChatManager, get_current_chat_manager, set_current_chat_manager

    monkeypatch.setenv("STATE_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_CHAT_PROVIDER", raising=False)
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    settings = {
        "features": {
            "copilot_harness": False,
            "copilot_conversations": True,
            "agent_job_durable_runs": True,
            "agent_run_cancel": True,
        }
    }
    monkeypatch.setattr(instance_config, "_instance_config", settings)
    target = tmp_path / "instance.yaml"
    target.write_text("chat:\n  enabled: true\n  provider: docker\n  harness: copilot\n")
    prior = get_current_chat_manager()
    manager = ChatManager.__new__(ChatManager)
    manager._config = ChatConfig(enabled=True, provider="kai-agent", harness="claude-code")
    set_current_chat_manager(manager)
    try:
        assert not selected_copilot()
        assert current_routing_policy() is None
        manager._config = ChatConfig(enabled=True, provider="docker", harness="copilot")
        target.write_text("chat:\n  enabled: true\n  provider: kai-agent\n  harness: claude-code\n")
        assert selected_copilot()
        assert copilot_enabled()
        assert current_model_policy(purpose="work").model == "claude-opus-5-5"
        assert current_routing_policy().tiers["light"].model == "claude-opus-5-5"
        settings["features"]["copilot_conversations"] = False
        assert selected_copilot()
        assert not copilot_enabled()
        assert current_routing_policy() is None
        with pytest.raises(ValueError, match="requires its rollout"):
            current_model_policy(purpose="work")
        settings["features"]["copilot_conversations"] = True
        assert not selected_copilot(ChatConfig(enabled=True, provider="docker", harness="claude-code"))
        set_current_chat_manager(None)
        assert not selected_copilot()
        target.write_text("chat:\n  enabled: true\n  provider: docker\n  harness: copilot\n")
        assert selected_copilot()
        monkeypatch.setenv("AGNES_CHAT_PROVIDER", "kai-agent")
        assert not selected_copilot()
        monkeypatch.delenv("AGNES_CHAT_PROVIDER")
        for invalid in (b"chat: [", b"- docker", b"chat: [docker]", b"\xff"):
            target.write_bytes(invalid)
            assert selected_copilot(manager.config)
            set_current_chat_manager(manager)
            assert selected_copilot()
            set_current_chat_manager(None)
            assert not selected_copilot()
            assert current_routing_policy() is None
        target.unlink()
        target.mkdir()
        assert not selected_copilot()
    finally:
        set_current_chat_manager(prior)
