import pytest

from app.instance_config import get_session_analysis_clustering_config


def test_returns_none_when_session_analysis_is_off(monkeypatch):
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "false")
    assert get_session_analysis_clustering_config() is None


def test_returns_none_when_clustering_is_off_even_if_facets_are_on(monkeypatch):
    """Clustering needs a different image variant, so an operator running
    facets on the default image must be able to leave it off without that
    reading as a misconfiguration."""
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "true")
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED", "false")
    assert get_session_analysis_clustering_config() is None


def test_defaults_when_enabled(monkeypatch):
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "true")
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED", "true")

    cfg = get_session_analysis_clustering_config()

    assert cfg == {
        "target_topic_size": 200,
        "min_topic_size": 5,
        "min_conversations": 100,
        "max_topics": 500,
        "refit_interval_days": 7,
        "refit_drift_threshold": 0.20,
        "random_seed": 42,
        "max_embed_per_run": 2000,
    }


@pytest.mark.parametrize(
    "key,raw,expected",
    [
        ("target_topic_size", 5, 20),  # below floor -> clamped up
        ("target_topic_size", 99999, 5000),  # above ceiling -> clamped down
        ("min_topic_size", 1, 2),
        ("max_topics", 1, 2),
        ("refit_interval_days", 0, 1),
        ("max_embed_per_run", 0, 1),
        ("target_topic_size", "not a number", 200),  # garbage -> default
    ],
)
def test_values_are_clamped_or_defaulted_never_raised(monkeypatch, key, raw, expected):
    """Read on a scheduler tick: a typo must degrade the feature, not take
    the tick down.

    `get_value` is called with a nested keypath — `("session_analysis",
    "clustering", <leaf key>)` for a clustering knob, and shorter paths for
    `session_analysis`-level values (`model`, `corpora`, the facet bounds)
    consulted along the way by `get_session_analysis_config()`. The fake
    below matches on the LAST positional argument (the leaf key) regardless
    of path length, so it overrides only the one knob under test and lets
    every other lookup fall through to its own default — same isolation the
    brief's two-positional-arg fake intended, adapted for the extra
    `"clustering"` path segment real calls now carry.
    """
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "true")
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED", "true")
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *path, default=None: raw if path[-1] == key else default,
    )

    assert get_session_analysis_clustering_config()[key] == expected


def test_drift_threshold_is_clamped_as_a_fraction(monkeypatch):
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "true")
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED", "true")
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *path, default=None: 5.0 if path[-1] == "refit_drift_threshold" else default,
    )
    assert get_session_analysis_clustering_config()["refit_drift_threshold"] == 1.0


@pytest.mark.parametrize("raw", [".nan", ".inf", "-.inf"])
def test_a_non_finite_drift_threshold_takes_the_default_not_a_clamp(monkeypatch, raw):
    """Clamping a NaN is worse than rejecting it, and silently so.

    YAML parses `.nan` as a real float, so `float()` never raises and the
    malformed-value fallback never fires. Every comparison against NaN is
    False, which makes `min(HI, nan)` return HI — so the threshold resolves
    to 1.0, and since a drift RATIO cannot exceed 1.0 and `_refit_reason`
    compares with `>`, drift-triggered refits become unreachable with
    nothing logged. `-.inf` fails the opposite way, clamping to 0.0 and
    refitting on every tick. Neither is a threshold anyone typed on purpose
    (Devin review PR #2746).
    """
    import yaml

    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "true")
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED", "true")
    value = yaml.safe_load(raw)  # exactly what a YAML config would hand the resolver
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *path, default=None: value if path[-1] == "refit_drift_threshold" else default,
    )

    assert get_session_analysis_clustering_config()["refit_drift_threshold"] == 0.20


@pytest.mark.parametrize("raw", [".inf", "-.inf"])
def test_a_non_finite_int_knob_defaults_instead_of_raising(monkeypatch, raw):
    """`int(float("inf"))` raises OverflowError, not ValueError.

    So it escaped `_clamped_int`'s `(TypeError, ValueError)` and left the
    whole resolver raising — a 500 on every page that reads the config and a
    crash on the scheduler tick, for one malformed knob that is documented to
    fall back to its default.
    """
    import yaml

    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_ENABLED", "true")
    monkeypatch.setenv("AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED", "true")
    value = yaml.safe_load(raw)
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *path, default=None: value if path[-1] == "target_topic_size" else default,
    )

    assert get_session_analysis_clustering_config()["target_topic_size"] == 200


def test_yaml_path_enables_without_any_env_var(monkeypatch):
    """Pins the nested-key traversal. A dotted key path would make this fail
    while every env-var-driven test above still passed."""
    import app.instance_config as ic

    monkeypatch.delenv("AGNES_SESSION_ANALYSIS_ENABLED", raising=False)
    monkeypatch.delenv("AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED", raising=False)
    monkeypatch.setattr(
        ic,
        "load_instance_config",
        lambda: {
            "session_analysis": {
                "enabled": True,
                "clustering": {"enabled": True, "target_topic_size": 999},
            }
        },
    )

    cfg = ic.get_session_analysis_clustering_config()

    assert cfg is not None, "clustering.enabled: true in YAML must enable the feature"
    assert cfg["target_topic_size"] == 999, "nested YAML values must be read, not defaulted"
