import pytest
from fastapi import HTTPException

from app.switches import get_switch

WALLET_KEYS = (
    "authorization_validity_seconds",
    "reserved_lease_seconds",
    "duplicate_window_seconds",
    "max_purchase_usd",
    "request_timeout_seconds",
    "low_balance_usd",
    "unresolved_alert_minutes",
    "intent_check_timeout_seconds",
    "manifest_refetch_seconds",
)


def _set_wallet(monkeypatch, **values):
    from app import instance_config

    real = instance_config.get_value

    def fake(*keys, default=None):
        if keys[0] == "wallet" and len(keys) == 2 and keys[1] in values:
            return values[keys[1]]
        return real(*keys, default=default)

    monkeypatch.setattr(instance_config, "get_value", fake)


def test_spending_dependency_404_when_switch_off(monkeypatch):
    from app.auth.access import require_wallet_spending_enabled

    _set_wallet(monkeypatch, enabled=False)
    with pytest.raises(HTTPException) as exc:
        require_wallet_spending_enabled()
    assert exc.value.status_code == 404
    assert exc.value.detail == {"kind": "wallet_disabled"}


def test_spending_dependency_passes_when_switch_on(monkeypatch):
    from app.auth.access import require_wallet_spending_enabled

    _set_wallet(monkeypatch, enabled=True)
    assert require_wallet_spending_enabled() is None


def test_wallet_switches_declared():
    wallet = get_switch("wallet")
    assert wallet.default is False
    assert wallet.editable is True
    assert wallet.effect == "live"
    assert wallet.env_var == ""
    intent = get_switch("wallet_intent_check")
    assert intent.default is True
    assert intent.editable is True
    assert intent.effect == "live"
    assert intent.env_var == ""


def test_wallet_intent_check_enabled_follows_switch(monkeypatch):
    from app.auth.access import wallet_intent_check_enabled

    _set_wallet(monkeypatch, intent_check_enabled=False)
    assert wallet_intent_check_enabled() is False
    _set_wallet(monkeypatch, intent_check_enabled=True)
    assert wallet_intent_check_enabled() is True


def test_wallet_section_editable():
    from app.api.admin import _KNOWN_FIELDS, _SECTION_BASELINE_EFFECT, _STATIC_EDITABLE_SECTIONS

    assert "wallet" in _STATIC_EDITABLE_SECTIONS
    assert _SECTION_BASELINE_EFFECT["wallet"] == "live"
    for key in WALLET_KEYS:
        assert key in _KNOWN_FIELDS["wallet"]


def test_authorization_ceiling_defaults_to_900_seconds_everywhere(monkeypatch):
    from pathlib import Path

    from app.api.admin import _KNOWN_FIELDS
    from src.wallet import settings as wallet_settings

    monkeypatch.setattr(wallet_settings, "get_value", lambda *keys, default=None: default)
    example = (Path(__file__).resolve().parents[1] / "config" / "instance.yaml.example").read_text()
    assert _KNOWN_FIELDS["wallet"]["authorization_validity_seconds"]["default"] == 900
    assert wallet_settings.authorization_ceiling_seconds() == 900
    assert "#   authorization_validity_seconds: 900" in example


def test_wallet_resource_type_registered():
    from app.resource_types import RESOURCE_TYPES, ResourceFamily, ResourceType

    assert ResourceType.WALLET == "wallet"
    spec = RESOURCE_TYPES[ResourceType.WALLET]
    assert spec.family == ResourceFamily.SURFACE
    blocks = spec.list_blocks()
    assert [i["resource_id"] for b in blocks for i in b["items"]] == ["default", "finance-read", "finance-investigate"]


ACCESS_SETTINGS = {
    "access_call_timeout_seconds": ("int", 60),
    "access_provision_timeout_seconds": ("int", 30),
    "access_max_result_bytes": ("int", 1048576),
    "access_max_receive_bytes": ("int", 4194304),
    "access_rate_limit_per_minute": ("int", 30),
    "access_expiry_notice_hours": ("int", 48),
    "access_low_balance_usd": ("string", "0.5"),
    "access_balance_poll_minutes": ("int", 60),
    "access_recovery_retention_days": ("int", 15),
    "access_usage_unknown_after_seconds": ("int", 300),
    "access_operation_lease_seconds": ("int", 120),
}


def test_wallet_access_settings_declared(monkeypatch):
    from pathlib import Path

    from app.api.admin import _KNOWN_FIELDS
    from src.wallet import access_adapters

    monkeypatch.setattr(access_adapters, "get_value", lambda *keys, default=None: default)
    example = (Path(__file__).resolve().parents[1] / "config" / "instance.yaml.example").read_text()
    assert set(access_adapters.ACCESS_SETTING_DEFAULTS) == set(ACCESS_SETTINGS)
    for key, (kind, default) in ACCESS_SETTINGS.items():
        field = _KNOWN_FIELDS["wallet"][key]
        assert field["kind"] == kind
        assert field["default"] == default
        assert field["hint"]
        assert f"#   {key}: " in example
        assert access_adapters.access_setting(key) == default


def test_rate_limit_hint_names_the_per_person_key():
    from app.api.admin import _KNOWN_FIELDS

    hint = _KNOWN_FIELDS["wallet"]["access_rate_limit_per_minute"]["hint"]
    assert "one person" in hint and "one Purchased Access" in hint


def test_wallet_access_settings_read_per_call(monkeypatch):
    from src.wallet import access_adapters

    current = {"value": "7"}
    monkeypatch.setattr(
        access_adapters,
        "get_value",
        lambda *keys, default=None: current["value"] if keys == ("wallet", "access_call_timeout_seconds") else default,
    )
    assert access_adapters.access_setting("access_call_timeout_seconds") == 7
    current["value"] = 9
    assert access_adapters.access_setting("access_call_timeout_seconds") == 9
    for bad in (0, -5, "nope", None):
        current["value"] = bad
        assert access_adapters.access_setting("access_call_timeout_seconds") == 60
    assert access_adapters.access_setting("access_low_balance_usd") == "0.5"
    with pytest.raises(KeyError):
        access_adapters.access_setting("not_a_setting")


def test_wallet_export_settings_declared_and_read_per_call(monkeypatch):
    from pathlib import Path

    from app.api import wallet_export
    from app.api.admin import _KNOWN_FIELDS

    example = (Path(__file__).resolve().parents[1] / "config" / "instance.yaml.example").read_text()
    for key, default in (("export_max_concurrent", 4), ("export_timeout_seconds", 120)):
        field = _KNOWN_FIELDS["wallet"][key]
        assert (field["kind"], field["default"]) == ("int", default)
        assert field["hint"]
        assert f"#   {key}: {default}" in example
    values = {"export_timeout_seconds": 9}
    monkeypatch.setattr(wallet_export, "get_value", lambda s, k, default=None: values.get(k, default))
    assert wallet_export.export_timeout_ms() == 9000
    values["export_timeout_seconds"] = 0
    assert wallet_export.export_timeout_ms() == 120_000
