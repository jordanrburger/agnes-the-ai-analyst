"""Config resolvers for the Artifacts feature (spec
docs/superpowers/specs/2026-09-15-publications-design.md, §16-17):
``artifacts_config``,
``artifacts_object_store_config`` and ``artifacts_limits``. Same
env-overrides-yaml shape as every other resolver in
``app/instance_config.py`` (see ``distribution_object_store_config`` for
the pattern this mirrors)."""

import pytest

from app import instance_config as ic


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in (
        "AGNES_ARTIFACTS_ENABLED",
        "AGNES_ARTIFACTS_HOST",
        "AGNES_ARTIFACTS_EXTERNAL_ACCESS",
        "AGNES_ARTIFACTS_OBJECT_STORE_BUCKET",
        "AGNES_ARTIFACTS_CODE_REVIEW_ENABLED",
        "AGNES_ARTIFACTS_OBJECT_STORE_PREFIX",
        "AGNES_ARTIFACTS_OBJECT_STORE_ACCESS_KEY_ENV",
        "AGNES_ARTIFACTS_OBJECT_STORE_SECRET_KEY_ENV",
        "PUB_AK",
        "PUB_SK",
    ):
        monkeypatch.delenv(var, raising=False)


def test_artifacts_config_defaults(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    cfg = ic.artifacts_config()
    assert cfg == {
        "enabled": False,
        "host": "",
        "external_access": "allow",
        "default_visibility": "instance",
        "reader_menu_default": True,
        "upload_grace_seconds": 900,
        "summaries_llm_enabled": False,
        "summaries_suggest_per_minute": 10,
        "summaries_suggest_timeout_seconds": 60,
        "editor_assistant_model": None,
        "editor_assistant_daily_limit_usd": 2.0,
        "code_review_enabled": True,
        "code_review_model": None,
        "code_review_timeout_seconds": 120,
        "code_review_max_input_chars": 200_000,
        "code_review_chunk_chars": 60_000,
        "code_review_rerun_limit": 3,
        "code_review_rerun_window_seconds": 86_400,
        "code_review_error_cooldown_seconds": 600,
        "status_bars_expiry_warning_days": 14,
        "status_bars_draft_mode": "badge",
        "access_end_reminder_hours": 72,
        "expiry_reminders_default_days": 14,
        "expiry_reminders_enforce": False,
        "usage_telemetry": {
            "enabled": False,
            "endpoint": "",
            "scope": "all",
            "include_identity": False,
            "events": True,
        },
    }


def test_usage_telemetry_config_reads_yaml_and_refuses_bad_scope(monkeypatch):
    block = {
        "usage_telemetry": {
            "enabled": True,
            "endpoint": "https://collector.example.com/v1/logs",
            "scope": "live",
            "include_identity": True,
            "events": False,
        }
    }
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: block if k == ("artifacts",) else default)
    cfg = ic.artifacts_config()
    assert cfg["usage_telemetry"] == {
        "enabled": True,
        "endpoint": "https://collector.example.com/v1/logs",
        "scope": "live",
        "include_identity": True,
        "events": False,
    }


def test_usage_telemetry_config_bad_scope_falls_back_to_all(monkeypatch):
    block = {"usage_telemetry": {"scope": "nonsense"}}
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: block if k == ("artifacts",) else default)
    cfg = ic.artifacts_config()
    assert cfg["usage_telemetry"]["scope"] == "all"


def test_summary_suggest_limits_read_yaml_and_refuse_nonsense(monkeypatch):
    """The "Generate with AI" bounds: set values are honoured, a zero/negative
    or non-numeric one falls back to the default rather than disabling."""
    block = {"summaries": {"suggest_per_minute": 3, "suggest_timeout_seconds": "0"}}
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: block if k == ("artifacts",) else default)
    cfg = ic.artifacts_config()
    assert cfg["summaries_suggest_per_minute"] == 3
    assert cfg["summaries_suggest_timeout_seconds"] == 60


def test_summaries_llm_switch_reads_yaml_and_env(monkeypatch):
    """Wave 3: `artifacts.summaries.llm_enabled`, off by default, overridable
    by `AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED` in either direction."""
    monkeypatch.setattr(
        ic,
        "get_value",
        lambda *k, default=None: {"summaries": {"llm_enabled": True}} if k == ("artifacts",) else default,
    )
    monkeypatch.delenv("AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED", raising=False)
    monkeypatch.delenv("AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED", raising=False)
    assert ic.artifacts_config()["summaries_llm_enabled"] is True
    monkeypatch.setenv("AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED", "0")
    assert ic.artifacts_config()["summaries_llm_enabled"] is False


def test_summaries_llm_switch_tolerates_a_malformed_block(monkeypatch):
    monkeypatch.setattr(
        ic, "get_value", lambda *k, default=None: {"summaries": "yes"} if k == ("artifacts",) else default
    )
    monkeypatch.delenv("AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED", raising=False)
    monkeypatch.delenv("AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED", raising=False)
    assert ic.artifacts_config()["summaries_llm_enabled"] is False


def test_artifacts_config_env_overrides_yaml(monkeypatch):
    monkeypatch.setattr(
        ic,
        "get_value",
        lambda *k, default=None: {"enabled": False, "host": "yaml.example.com"} if k == ("artifacts",) else default,
    )
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    cfg = ic.artifacts_config()
    assert cfg["enabled"] is True and cfg["host"] == "hub.agnes.example.com"


def test_object_store_config_none_without_bucket(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    assert ic.artifacts_object_store_config() is None


def test_object_store_config_resolves_indirected_keys(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    monkeypatch.setenv("AGNES_ARTIFACTS_OBJECT_STORE_BUCKET", "pubs")
    monkeypatch.setenv("AGNES_ARTIFACTS_OBJECT_STORE_ACCESS_KEY_ENV", "PUB_AK")
    monkeypatch.setenv("AGNES_ARTIFACTS_OBJECT_STORE_SECRET_KEY_ENV", "PUB_SK")
    monkeypatch.setenv("PUB_AK", "ak")
    monkeypatch.setenv("PUB_SK", "sk")
    monkeypatch.setattr(ic, "_artifacts_store_vault_pair", lambda: (None, None))
    cfg = ic.artifacts_object_store_config()
    assert cfg == {
        "backend": "s3",
        "bucket": "pubs",
        "endpoint_url": None,
        "prefix": "agnes/artifacts",
        "region": None,
    }
    creds = ic.artifacts_object_store_credentials()
    assert (creds.source, creds.access_key, creds.secret_key) == ("legacy_env", "ak", "sk")


def test_limits_defaults(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    lim = ic.artifacts_limits()
    assert lim["max_html_bytes"] == 31457280 and lim["max_versions_per_day"] == 200
    assert lim["max_comments_per_hour"] == 100 and lim["design_systems"]["max_components"] == 100


# ── env var names ─────────────────────────────────────────────────────────


def test_artifacts_env_var_is_read_as_primary_name(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.example.com")
    cfg = ic.artifacts_config()
    assert cfg["enabled"] is True
    assert cfg["host"] == "hub.example.com"


def test_code_review_block_reads_yaml_env_and_refuses_nonsense(monkeypatch):
    """``artifacts.code_review``: the viewer-data security review. On by
    default; the env var wins; a zero/non-numeric bound falls back to the
    default rather than disabling the check or its budget."""
    block = {
        "code_review": {
            "enabled": False,
            "model": " claude-sonnet-4-5 ",
            "timeout_seconds": "0",
            "max_input_chars": 50_000,
            "chunk_chars": "abc",
        }
    }
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: block if k == ("artifacts",) else default)
    cfg = ic.artifacts_config()
    assert cfg["code_review_enabled"] is False
    assert cfg["code_review_model"] == "claude-sonnet-4-5"
    assert cfg["code_review_timeout_seconds"] == 120
    assert cfg["code_review_max_input_chars"] == 50_000
    assert cfg["code_review_chunk_chars"] == 60_000
    monkeypatch.setenv("AGNES_ARTIFACTS_CODE_REVIEW_ENABLED", "true")
    assert ic.artifacts_config()["code_review_enabled"] is True


def test_expiry_reminders_block_reads_yaml_and_refuses_nonsense(monkeypatch):
    """``artifacts.expiry_reminders`` (migration 0168, spec §1 Settings): an
    out-of-range or non-numeric ``default_days`` falls back to 14 rather than
    disabling reminders; ``enforce`` reads as a plain switch."""
    block = {"expiry_reminders": {"default_days": 30, "enforce": True}}
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: block if k == ("artifacts",) else default)
    cfg = ic.artifacts_config()
    assert cfg["expiry_reminders_default_days"] == 30
    assert cfg["expiry_reminders_enforce"] is True

    for bad in (0, 366, "abc", None):
        block = {"expiry_reminders": {"default_days": bad}}
        monkeypatch.setattr(
            ic, "get_value", lambda *k, default=None, block=block: block if k == ("artifacts",) else default
        )
        assert ic.artifacts_config()["expiry_reminders_default_days"] == 14


def test_artifact_chat_enabled_reads_the_nested_switch_per_call(monkeypatch):
    """``artifacts.chat.enabled`` (spec §5.2): off by default, a plain flag
    read on every call — a save in /admin/server-config applies to the next
    call without a restart — and NOT a key of ``artifacts_config()``, whose
    exact shape is pinned above."""
    calls: list[tuple] = []

    def _get_value(*k, default=None):
        calls.append(k)
        return default

    monkeypatch.setattr(ic, "get_value", _get_value)
    assert ic.artifact_chat_enabled() is False
    assert ("artifacts", "chat", "enabled") in calls
    assert "chat_enabled" not in ic.artifacts_config() and "chat" not in ic.artifacts_config()

    # The house truthiness rule (coerce_flag_value): an unrecognised string is
    # ON, so a typo never silently disables what an operator meant to enable.
    for raw, expected in ((True, True), ("true", True), ("1", True), (False, False), ("no", False), ("junk", True)):
        monkeypatch.setattr(
            ic, "get_value", lambda *k, default=None, raw=raw: raw if k == ("artifacts", "chat", "enabled") else default
        )
        assert ic.artifact_chat_enabled() is expected, raw
    # A non-dict ``chat`` value (a stray scalar in instance.yaml) reads as
    # "off" through the real get_value path rather than raising.
    monkeypatch.undo()
    monkeypatch.setattr(ic, "load_instance_config", lambda **kw: {"artifacts": {"chat": "yes"}})
    assert ic.artifact_chat_enabled() is False
    monkeypatch.setattr(ic, "load_instance_config", lambda **kw: {"artifacts": {"chat": {"enabled": True}}})
    assert ic.artifact_chat_enabled() is True


def _yaml_block(monkeypatch, block):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: block if k == ("artifacts",) else default)


def test_deny_forces_the_default_visibility_to_instance(monkeypatch):
    _yaml_block(monkeypatch, {"external_access": "deny", "default_visibility": "public"})
    cfg = ic.artifacts_config()
    assert cfg["external_access"] == "deny"
    assert cfg["default_visibility"] == "instance"


def test_allow_keeps_a_public_default_visibility(monkeypatch):
    _yaml_block(monkeypatch, {"external_access": "allow", "default_visibility": "public"})
    assert ic.artifacts_config()["default_visibility"] == "public"


def test_the_env_pin_to_deny_also_forces_the_default_visibility(monkeypatch):
    _yaml_block(monkeypatch, {"external_access": "allow", "default_visibility": "public"})
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "deny")
    cfg = ic.artifacts_config()
    assert cfg["external_access"] == "deny"
    assert cfg["default_visibility"] == "instance"


@pytest.mark.parametrize(
    "value, pinned", [("allow", "allow"), ("deny", "deny"), ("Deny", None), ("", None), ("x", None)]
)
def test_the_env_pin_is_in_force_only_for_exactly_allow_or_deny(monkeypatch, value, pinned):
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", value)
    assert ic.artifacts_external_access_pin() == pinned


def test_an_invalid_env_value_does_not_override_the_yaml(monkeypatch):
    _yaml_block(monkeypatch, {"external_access": "deny"})
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "maybe")
    assert ic.artifacts_config()["external_access"] == "deny"


@pytest.mark.parametrize(
    ("host", "public_url", "expected"),
    [
        ("hub.agnes.example.com", "http://127.0.0.1:9100", "https://hub.agnes.example.com"),
        ("artifacts.localhost.example.com", "http://127.0.0.1:9100", "https://artifacts.localhost.example.com"),
        ("evillocalhost", "http://127.0.0.1:9100", "https://evillocalhost"),
        ("localhost", "http://127.0.0.1:9100", "http://localhost:9100"),
        ("localhost", "http://localhost:9100", "https://localhost"),
        ("artifacts.localhost", "http://artifacts.localhost:9100", "https://artifacts.localhost"),
        ("artifacts.localhost", "http://127.0.0.1:9100", "http://artifacts.localhost:9100"),
        ("", "http://127.0.0.1:9100", ""),
    ],
)
def test_artifacts_origin_keeps_https_except_for_a_loopback_only_host(monkeypatch, host, public_url, expected):
    monkeypatch.setattr(ic, "get_public_url", lambda: public_url)
    assert ic.artifacts_origin(host) == expected
