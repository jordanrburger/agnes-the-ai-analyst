from decimal import Decimal, InvalidOperation

DECIMALS = 6
_SCALE = 10**DECIMALS


def usd_to_atomic(value: str | Decimal) -> int:
    if isinstance(value, bool) or not isinstance(value, (str, Decimal)):
        raise ValueError("amount must be a decimal string")
    try:
        amount = Decimal(value.strip() if isinstance(value, str) else value)
    except InvalidOperation:
        raise ValueError("amount is not a decimal number") from None
    if not amount.is_finite():
        raise ValueError("amount must be finite")
    if amount <= 0:
        raise ValueError("amount must be positive")
    scaled = amount * _SCALE
    if scaled != scaled.to_integral_value():
        raise ValueError("amount has more than 6 decimal places")
    return int(scaled)


def atomic_to_usd(value: int) -> str:
    whole, frac = divmod(int(value), _SCALE)
    if not frac:
        return str(whole)
    return f"{whole}.{frac:0{DECIMALS}d}".rstrip("0")
