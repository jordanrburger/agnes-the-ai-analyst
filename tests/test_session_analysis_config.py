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


def test_interval_minutes_default(monkeypatch):
    _patch_config(monkeypatch, {"enabled": True})
    assert get_session_analysis_config()["interval_minutes"] == 60


def test_interval_minutes_int_still_works(monkeypatch):
    # The pre-existing key. Every instance already running carries it, so it
    # keeps resolving exactly as it did before `interval` existed.
    _patch_config(monkeypatch, {"enabled": True, "interval_minutes": 90})
    assert get_session_analysis_config()["interval_minutes"] == 90


@pytest.mark.parametrize(
    "interval,expected",
    [("1 day", 1440), ("1 week", 10080), ("12h", 720), ("90m", 90), ("every 6 hours", 360)],
)
def test_interval_accepts_durations(monkeypatch, interval, expected):
    _patch_config(monkeypatch, {"enabled": True, "interval": interval})
    assert get_session_analysis_config()["interval_minutes"] == expected


def test_interval_wins_over_interval_minutes(monkeypatch):
    _patch_config(monkeypatch, {"enabled": True, "interval": "1 day", "interval_minutes": 15})
    assert get_session_analysis_config()["interval_minutes"] == 1440


def test_interval_is_clamped_to_a_week(monkeypatch):
    # A week is the documented ceiling: past it, the per-tick conversation cap
    # means a busy instance accumulates a backlog it can never drain.
    _patch_config(monkeypatch, {"enabled": True, "interval": "2 weeks"})
    assert get_session_analysis_config()["interval_minutes"] == 10080


def test_interval_is_clamped_to_the_floor(monkeypatch):
    _patch_config(monkeypatch, {"enabled": True, "interval": "1m"})
    assert get_session_analysis_config()["interval_minutes"] == 5


def test_a_week_is_reachable_through_interval_minutes_too(monkeypatch):
    # The old ceiling was 1440, which silently capped any attempt to sweep
    # less often than daily. Raising it has to apply to both spellings.
    _patch_config(monkeypatch, {"enabled": True, "interval_minutes": 10080})
    assert get_session_analysis_config()["interval_minutes"] == 10080


def test_unparsable_interval_falls_back_to_the_default(monkeypatch):
    # Read on a scheduler tick: a typo degrades the cadence, never raises.
    _patch_config(monkeypatch, {"enabled": True, "interval": "1 fortnight"})
    assert get_session_analysis_config()["interval_minutes"] == 60


def test_unparsable_interval_does_not_shadow_interval_minutes(monkeypatch):
    # A typo in the new key must not throw away a valid value in the old one.
    _patch_config(monkeypatch, {"enabled": True, "interval": "soon", "interval_minutes": 120})
    assert get_session_analysis_config()["interval_minutes"] == 120


def test_an_absurdly_large_yaml_number_does_not_raise(monkeypatch):
    """A YAML scalar that huge arrives as a Python int, and ``str()`` on one
    hits the same 4300-digit ceiling as ``int()`` — so stringifying it to test
    for emptiness would raise before the parser was ever reached. It has to
    clamp like any other oversized cadence.
    """
    _patch_config(monkeypatch, {"enabled": True, "interval": 10**5000})
    assert get_session_analysis_config()["interval_minutes"] == 10080


def test_an_absurdly_long_interval_string_falls_back(monkeypatch):
    _patch_config(monkeypatch, {"enabled": True, "interval": "9" * 5000, "interval_minutes": 120})
    assert get_session_analysis_config()["interval_minutes"] == 120
