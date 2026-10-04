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


def test_wallet_resource_type_registered():
    from app.resource_types import RESOURCE_TYPES, ResourceFamily, ResourceType

    assert ResourceType.WALLET == "wallet"
    spec = RESOURCE_TYPES[ResourceType.WALLET]
    assert spec.family == ResourceFamily.SURFACE
    blocks = spec.list_blocks()
    assert [i["resource_id"] for b in blocks for i in b["items"]] == ["default", "finance-read"]
