import pytest

from app.instance_config import get_memory_config


@pytest.fixture(autouse=True)
def _clear_config_cache():
    import app.instance_config as ic

    getattr(ic.load_instance_config, "cache_clear", lambda: None)()
    yield
    getattr(ic.load_instance_config, "cache_clear", lambda: None)()


def _patch_config(monkeypatch, block):
    import app.instance_config as ic

    def _get_value(*path, default=None):
        node = {"corporate_memory_v2": block}
        for key in path:
            if not isinstance(node, dict) or key not in node:
                return default
            node = node[key]
        return node

    monkeypatch.setattr(ic, "get_value", _get_value)


def test_memory_is_off_without_configuration(monkeypatch):
    _patch_config(monkeypatch, {})
    assert get_memory_config() is None


def test_memory_is_off_when_disabled(monkeypatch):
    _patch_config(monkeypatch, {"enabled": False})
    assert get_memory_config() is None


def test_memory_is_on_when_enabled(monkeypatch):
    _patch_config(monkeypatch, {"enabled": True})
    assert get_memory_config() == {"enabled": True}


def test_a_truthy_string_counts_as_on(monkeypatch):
    _patch_config(monkeypatch, {"enabled": "true"})
    assert get_memory_config() == {"enabled": True}


def test_the_switch_is_live_and_has_no_environment_variable():
    from app.switches import get_switch

    switch = get_switch("corporate_memory_v2")
    assert switch.config_keys == ("corporate_memory_v2", "enabled")
    assert switch.env_var == ""
    assert switch.effect == "live"
    assert switch.default is False
    assert switch.editable is True
