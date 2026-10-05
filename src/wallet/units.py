from decimal import Decimal, InvalidOperation

DECIMALS = 6
MAX_USD_EXPONENT = 70
_SCALE = 10**DECIMALS


class InvalidAmount(ValueError):
    pass


def usd_to_atomic(value: str | Decimal) -> int:
    if isinstance(value, bool) or not isinstance(value, str | Decimal):
        raise InvalidAmount("amount must be a decimal string")
    try:
        amount = Decimal(value.strip() if isinstance(value, str) else value)
    except InvalidOperation:
        raise ValueError("amount is not a decimal number") from None
    if not amount.is_finite():
        raise ValueError("amount must be finite")
    if amount <= 0:
        raise ValueError("amount must be positive")
    if amount.adjusted() > MAX_USD_EXPONENT:
        raise ValueError("amount is out of range")
    _sign, digits, exponent = amount.as_tuple()
    coefficient = int("".join(map(str, digits)))
    shift = int(exponent) + DECIMALS
    if shift >= 0:
        return coefficient * 10**shift
    if -shift > len(digits) or coefficient % 10**-shift:
        raise ValueError("amount has more than 6 decimal places")
    return coefficient // 10**-shift


def atomic_to_usd(value: int) -> str:
    sign = "-" if value < 0 else ""
    whole, frac = divmod(abs(int(value)), _SCALE)
    if not frac:
        return f"{sign}{whole}"
    return f"{sign}{whole}.{frac:0{DECIMALS}d}".rstrip("0")
