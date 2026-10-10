import pytest


def test_wallet_resource_type_registered():
    from app.resource_types import RESOURCE_TYPES, ResourceFamily, ResourceType

    assert ResourceType.WALLET == "wallet"
    spec = RESOURCE_TYPES[ResourceType.WALLET]
    assert spec.family == ResourceFamily.SURFACE
    blocks = spec.list_blocks()
    assert [i["resource_id"] for b in blocks for i in b["items"]] == ["default", "finance-read", "finance-investigate"]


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
