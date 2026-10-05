from typing import Literal, get_args

PaymentState = Literal["reserved", "signed", "settled", "released", "refused"]
DeliveryOutcome = Literal["response_received", "merchant_error", "no_response", "not_sent"]
PaymentEffect = Literal["held", "paid", "reservation_returned", "not_reserved"]

PAYMENT_STATES: tuple[str, ...] = get_args(PaymentState)
DELIVERY_OUTCOMES: tuple[str, ...] = get_args(DeliveryOutcome)

_EFFECTS: dict[str, PaymentEffect] = {
    "reserved": "held",
    "signed": "held",
    "settled": "paid",
    "released": "reservation_returned",
    "refused": "not_reserved",
}


def delivery_outcome(send_attempts: int, response_status: int | None) -> DeliveryOutcome:
    if response_status is not None:
        return "response_received" if 200 <= response_status < 300 else "merchant_error"
    if send_attempts > 0:
        return "no_response"
    return "not_sent"


def payment_effect(state: str) -> PaymentEffect:
    try:
        return _EFFECTS[state]
    except KeyError:
        raise ValueError(f"unknown payment state {state!r}") from None


def is_pending(state: str) -> bool:
    return payment_effect(state) == "held"
