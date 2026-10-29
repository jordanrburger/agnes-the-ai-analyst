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


# ---------------------------------------------------------------------------
# cadence: `interval` (duration string) and the `interval_minutes` fallback
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "block,expected",
    [
        pytest.param({"interval": "1 day"}, 1440, id="1 day-1440"),
        pytest.param({"interval": "1 week"}, 10080, id="1 week-10080"),
        pytest.param({"interval": "12h"}, 720, id="12h-720"),
        pytest.param({"interval": "90m"}, 90, id="90m-90"),
        pytest.param({"interval": "every 6 hours"}, 360, id="every 6 hours-360"),
        pytest.param({}, 60, id="interval_minutes_default"),
        pytest.param({"interval_minutes": 90}, 90, id="interval_minutes_int_still_works"),
        pytest.param({"interval": "1 day", "interval_minutes": 15}, 1440, id="interval_wins_over_interval_minutes"),
        pytest.param({"interval": "2 weeks"}, 10080, id="interval_is_clamped_to_a_week"),
        pytest.param({"interval": "1m"}, 5, id="interval_is_clamped_to_the_floor"),
        pytest.param({"interval_minutes": 10080}, 10080, id="a_week_is_reachable_through_interval_minutes_too"),
        pytest.param({"interval": "1 fortnight"}, 60, id="unparsable_interval_falls_back_to_the_default"),
        pytest.param(
            {"interval": "soon", "interval_minutes": 120},
            120,
            id="unparsable_interval_does_not_shadow_interval_minutes",
        ),
        pytest.param({"interval": 10**5000}, 10080, id="an_absurdly_large_yaml_number_does_not_raise"),
        pytest.param(
            {"interval": "9" * 5000, "interval_minutes": 120},
            120,
            id="an_absurdly_long_interval_string_falls_back",
        ),
    ],
)
def test_interval_accepts_durations(monkeypatch, block, expected):
    _patch_config(monkeypatch, {"enabled": True, **block})
    assert get_session_analysis_config()["interval_minutes"] == expected


@pytest.mark.parametrize(
    ("block", "expected"),
    [
        ({"enabled": True, "quiet_window_enabled": True}, 5),
        ({"enabled": True, "quiet_window_enabled": True, "quiet_minutes": 30}, 30),
        ({"enabled": True, "quiet_window_enabled": True, "quiet_minutes": 1}, 5),
        ({"enabled": True, "quiet_window_enabled": True, "quiet_minutes": 99999}, 1440),
        ({"enabled": True, "quiet_window_enabled": True, "quiet_minutes": "soon"}, 5),
        ({"enabled": True, "quiet_minutes": 30}, 5),
    ],
)
def test_quiet_minutes_applies_only_with_its_switch_and_is_clamped(monkeypatch, block, expected):
    from app.instance_config import session_analysis_quiet_minutes

    _patch_config(monkeypatch, block)
    assert session_analysis_quiet_minutes() == expected
