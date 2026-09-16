import pytest

from app.instance_config import get_session_analysis_config


@pytest.fixture(autouse=True)
def _clear_config_cache():
    import app.instance_config as ic

    if hasattr(ic, "load_instance_config"):
        getattr(ic.load_instance_config, "cache_clear", lambda: None)()
    yield
    if hasattr(ic, "load_instance_config"):
        getattr(ic.load_instance_config, "cache_clear", lambda: None)()


def _patch_config(monkeypatch, block):
    import app.instance_config as ic

    monkeypatch.setattr(ic, "get_value", lambda *path, default=None: _walk(block, path, default))


def _walk(block, path, default):
    node = {"session_analysis": block}
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return default
        node = node[key]
    return node


def test_disabled_by_default(monkeypatch):
    _patch_config(monkeypatch, {})
    assert get_session_analysis_config() is None


def test_explicitly_disabled(monkeypatch):
    _patch_config(monkeypatch, {"enabled": False, "model": "m"})
    assert get_session_analysis_config() is None


def test_enabled_returns_defaults(monkeypatch):
    _patch_config(monkeypatch, {"enabled": True})
    cfg = get_session_analysis_config()
    assert cfg is not None
    assert cfg["corpora"] == ("chat", "analyst")
    assert cfg["max_conversations_per_run"] == 500
    assert cfg["max_concurrent"] == 8
    assert cfg["model"] == ""


def test_corpora_allowlist_is_validated(monkeypatch):
    _patch_config(monkeypatch, {"enabled": True, "corpora": ["chat", "bogus"]})
    assert get_session_analysis_config()["corpora"] == ("chat",)


def test_empty_corpora_means_both(monkeypatch):
    _patch_config(monkeypatch, {"enabled": True, "corpora": []})
    assert get_session_analysis_config()["corpora"] == ("chat", "analyst")


def test_numeric_bounds_are_clamped(monkeypatch):
    _patch_config(monkeypatch, {"enabled": True, "max_conversations_per_run": 0, "max_concurrent": 99})
    cfg = get_session_analysis_config()
    assert cfg["max_conversations_per_run"] >= 1
    assert cfg["max_concurrent"] <= 32


def test_garbage_numbers_fall_back_to_defaults(monkeypatch):
    _patch_config(monkeypatch, {"enabled": True, "max_concurrent": "lots"})
    assert get_session_analysis_config()["max_concurrent"] == 8


@pytest.mark.parametrize("falsy_string", ["false", "no", "off", "0", ""])
def test_string_enabled_falsy_values_stay_disabled(monkeypatch, falsy_string):
    # An `${ENV_VAR}` substitution in instance.yaml always yields a string,
    # never a real bool. Raw `bool(...)` truthiness would turn every one of
    # these non-empty strings ON (`bool("false") is True`) — the exact
    # regression this test guards against.
    _patch_config(monkeypatch, {"enabled": falsy_string, "model": "m"})
    assert get_session_analysis_config() is None


@pytest.mark.parametrize("truthy_string", ["true", "yes"])
def test_string_enabled_truthy_values_still_enable(monkeypatch, truthy_string):
    _patch_config(monkeypatch, {"enabled": truthy_string})
    cfg = get_session_analysis_config()
    assert cfg is not None
    assert cfg["corpora"] == ("chat", "analyst")
