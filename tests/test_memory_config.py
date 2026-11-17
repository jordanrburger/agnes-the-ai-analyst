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


MEMORY_DEFAULTS = {
    "check_daily_budget_usd": 5.0,
    "check_runs_per_arm": 3,
    "check_margin": 0.5,
    "check_parallel_attempts": 4,
    "recheck_interval_days": 14,
    "stale_after_days": 90,
}


def test_memory_is_on_when_enabled(monkeypatch):
    _patch_config(monkeypatch, {"enabled": True})
    assert get_memory_config() == {
        "enabled": True,
        "approval_policy": "review",
        "min_distinct_users": 2,
        "auto_audience_hints": ("org-wide",),
        "trust_upstream_approval": False,
        "settle_unproven": False,
        "check_fair_scoring": False,
        "keep_unchanged_capture": False,
        **MEMORY_DEFAULTS,
    }


def test_check_keys_are_read(monkeypatch):
    _patch_config(
        monkeypatch,
        {"enabled": True, "check_daily_budget_usd": 12.5, "check_runs_per_arm": 5, "check_margin": 0.34},
    )
    cfg = get_memory_config()
    assert (cfg["check_daily_budget_usd"], cfg["check_runs_per_arm"], cfg["check_margin"]) == (12.5, 5, 0.34)


@pytest.mark.parametrize(
    ("key", "raw", "expected"),
    [
        ("check_daily_budget_usd", -1, 0.0),
        ("check_daily_budget_usd", 5000, 1000.0),
        ("check_daily_budget_usd", float("inf"), 5.0),
        ("check_daily_budget_usd", "nonsense", 5.0),
        ("check_runs_per_arm", 0, 1),
        ("check_runs_per_arm", 99, 10),
        ("check_margin", 0, 0.1),
        ("check_margin", "x", 0.5),
        ("recheck_interval_days", -3, 0),
        ("recheck_interval_days", 999, 365),
        ("recheck_interval_days", "x", 14),
        ("stale_after_days", 0, 0),
        ("stale_after_days", 99999, 3650),
    ],
)
def test_out_of_range_or_unreadable_values_never_fail_open(monkeypatch, key, raw, expected):
    _patch_config(monkeypatch, {"enabled": True, key: raw})
    assert get_memory_config()[key] == expected


def test_a_truthy_string_counts_as_on(monkeypatch):
    _patch_config(monkeypatch, {"enabled": "true"})
    assert get_memory_config()["enabled"] is True


def test_auto_policy_is_read(monkeypatch):
    _patch_config(monkeypatch, {"enabled": True, "approval_policy": "auto", "min_distinct_users": 3})
    config = get_memory_config()
    assert config["approval_policy"] == "auto"
    assert config["min_distinct_users"] == 3


def test_an_unknown_policy_falls_back_to_review(monkeypatch):
    _patch_config(monkeypatch, {"enabled": True, "approval_policy": "publish_everything"})
    assert get_memory_config()["approval_policy"] == "review"


@pytest.mark.parametrize(("raw", "expected"), [(0, 1), (500, 50), ("x", 2), (None, 2)])
def test_min_distinct_users_is_clamped(monkeypatch, raw, expected):
    _patch_config(monkeypatch, {"enabled": True, "min_distinct_users": raw})
    assert get_memory_config()["min_distinct_users"] == expected


@pytest.mark.parametrize(("raw", "expected"), [(None, False), (True, True), ("true", True), ("false", False), ("", False)])
def test_trust_upstream_approval_is_an_opt_in(monkeypatch, raw, expected):
    values = {"enabled": True}
    if raw is not None:
        values["trust_upstream_approval"] = raw
    _patch_config(monkeypatch, values)
    assert get_memory_config()["trust_upstream_approval"] is expected


def test_the_policy_keys_are_editable_in_server_config():
    from app.api.admin import _KNOWN_FIELDS

    fields = _KNOWN_FIELDS["corporate_memory_v2"]
    assert fields["approval_policy"]["kind"] == "select"
    assert fields["approval_policy"]["options"] == ["review", "auto"]
    assert fields["approval_policy"]["default"] == "review"
    assert fields["min_distinct_users"]["kind"] == "int"
    assert fields["min_distinct_users"]["default"] == 2
    assert fields["trust_upstream_approval"]["kind"] == "bool"
    assert fields["trust_upstream_approval"]["default"] is False


def test_the_switch_is_live_and_has_no_environment_variable():
    from app.switches import get_switch

    switch = get_switch("corporate_memory_v2")
    assert switch.config_keys == ("corporate_memory_v2", "enabled")
    assert switch.env_var == ""
    assert switch.effect == "live"
    trust = get_switch("memory_trust_upstream_approval")
    assert trust.config_keys == ("corporate_memory_v2", "trust_upstream_approval")
    assert trust.env_var == ""
    assert trust.effect == "live"
    assert trust.default is False
    assert switch.default is False
    assert switch.editable is True
