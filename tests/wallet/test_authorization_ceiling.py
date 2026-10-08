import pytest

from src.wallet import settings as wallet_settings

UNSET = object()


def _configured(monkeypatch, value):
    def fake(*keys, default=None):
        if keys == ("wallet", "authorization_validity_seconds") and value is not UNSET:
            return value
        return default

    monkeypatch.setattr(wallet_settings, "get_value", fake)


@pytest.mark.parametrize("value", [UNSET, None])
def test_ceiling_is_900_seconds_when_unset(monkeypatch, value):
    _configured(monkeypatch, value)
    assert wallet_settings.authorization_ceiling_seconds() == 900


@pytest.mark.parametrize("value", [120, 1, 900, 5000, 86_400])
def test_positive_ceiling_is_kept_as_configured(monkeypatch, value):
    _configured(monkeypatch, value)
    assert wallet_settings.authorization_ceiling_seconds() == value


@pytest.mark.parametrize("value", [0, -1, "abc", "900", True, False, 9.5, [900]])
def test_invalid_ceiling_is_refused_not_replaced(monkeypatch, value):
    _configured(monkeypatch, value)
    with pytest.raises(wallet_settings.AuthorizationCeilingInvalid):
        wallet_settings.authorization_ceiling_seconds()


def test_view_carries_the_configured_ceiling(monkeypatch):
    _configured(monkeypatch, 120)
    assert wallet_settings.authorization_ceiling_view() == {
        "authorization_ceiling_seconds": 120,
        "authorization_ceiling_error": None,
    }


def test_view_names_an_invalid_ceiling_instead_of_a_number(monkeypatch):
    _configured(monkeypatch, 0)
    view = wallet_settings.authorization_ceiling_view()
    assert view["authorization_ceiling_seconds"] is None
    assert "wallet.authorization_validity_seconds" in view["authorization_ceiling_error"]


def test_ceiling_is_read_on_every_call(monkeypatch):
    _configured(monkeypatch, 120)
    assert wallet_settings.authorization_ceiling_seconds() == 120
    _configured(monkeypatch, 300)
    assert wallet_settings.authorization_ceiling_seconds() == 300
