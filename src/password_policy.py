MIN_PASSWORD_LEN = 8

PASSWORD_TOO_SHORT_MESSAGE = (
    f"Password must be at least {MIN_PASSWORD_LEN} characters, not counting spaces at the start or end"
)


def password_too_short(password: str | None) -> bool:
    return len((password or "").strip()) < MIN_PASSWORD_LEN
