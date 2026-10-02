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


def test_atomic_to_usd_formats_negative_values():
    assert atomic_to_usd(-1) == "-0.000001"
    assert atomic_to_usd(-1500000) == "-1.5"
    assert atomic_to_usd(-2000000) == "-2"
    assert atomic_to_usd(-250000) == "-0.25"


@pytest.mark.parametrize(
    "inexact",
    ["1.0000000000000000000000000001", "0.0000010000000000000000000000001", "1e-7", "1e-999999999"],
)
def test_usd_to_atomic_refuses_inexact_scaling(inexact):
    with pytest.raises(ValueError):
        usd_to_atomic(inexact)


def test_usd_to_atomic_keeps_exact_large_and_trailing_zero_values():
    assert usd_to_atomic("0.250000000") == 250000
    assert usd_to_atomic("1234567890123456789012345678.5") == 1234567890123456789012345678500000
    assert usd_to_atomic("1E+2") == 100000000
    with pytest.raises(ValueError):
        usd_to_atomic("1e999999999")
