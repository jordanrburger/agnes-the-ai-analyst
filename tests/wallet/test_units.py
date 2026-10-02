from decimal import Decimal

import pytest

from src.wallet.units import atomic_to_usd, usd_to_atomic


def test_usd_conversion_rejects_seven_decimals_and_non_positive():
    assert usd_to_atomic("0.25") == 250000
    assert usd_to_atomic(Decimal("1")) == 1000000
    assert usd_to_atomic("0.000001") == 1
    for bad in ("0.0000001", "0", "-1", "abc", "", "NaN", "Infinity"):
        with pytest.raises(ValueError):
            usd_to_atomic(bad)
    with pytest.raises(ValueError):
        usd_to_atomic(0.5)


def test_atomic_to_usd_formats_decimal_strings():
    assert atomic_to_usd(250000) == "0.25"
    assert atomic_to_usd(1) == "0.000001"
    assert atomic_to_usd(2000000) == "2"
    assert atomic_to_usd(0) == "0"
