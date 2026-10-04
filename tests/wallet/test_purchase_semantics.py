import pytest

from src.wallet.purchase_semantics import (
    DELIVERY_OUTCOMES,
    PAYMENT_STATES,
    delivery_outcome,
    is_pending,
    payment_effect,
)


@pytest.mark.parametrize(
    ("attempts", "status", "expected"),
    [
        (1, 204, "response_received"),
        (1, 200, "response_received"),
        (2, 299, "response_received"),
        (1, 500, "merchant_error"),
        (1, 402, "merchant_error"),
        (1, 301, "merchant_error"),
        (1, None, "no_response"),
        (3, None, "no_response"),
        (0, None, "not_sent"),
    ],
)
def test_delivery_outcome_table(attempts, status, expected):
    assert delivery_outcome(attempts, status) == expected


def test_delivery_outcome_never_success():
    assert "success" not in DELIVERY_OUTCOMES
    assert set(DELIVERY_OUTCOMES) == {"response_received", "merchant_error", "no_response", "not_sent"}


def test_released_is_not_a_refund():
    assert payment_effect("released") == "reservation_returned"
    assert payment_effect("settled") == "paid"
    assert payment_effect("reserved") == "held"
    assert payment_effect("signed") == "held"
    assert payment_effect("refused") == "not_reserved"
    assert not any("refund" in value for value in map(payment_effect, PAYMENT_STATES))
    assert not any("refund" in state for state in PAYMENT_STATES)


def test_pending_states():
    assert [s for s in PAYMENT_STATES if is_pending(s)] == ["reserved", "signed"]


def test_unknown_state_rejected():
    with pytest.raises(ValueError):
        payment_effect("refunded")


def test_settled_payment_with_merchant_error_keeps_both():
    assert payment_effect("settled") == "paid"
    assert delivery_outcome(1, 500) == "merchant_error"
