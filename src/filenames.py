from pathlib import Path

NAME_MAX_BYTES = 255
SUFFIX_MAX_BYTES = 63


def truncate_utf8(text: str, max_bytes: int) -> str:
    return text.encode("utf-8")[: max(max_bytes, 0)].decode("utf-8", "ignore")


def bounded_suffix(name: str) -> str:
    suffix = Path(name).suffix
    return suffix if len(suffix.encode("utf-8")) <= SUFFIX_MAX_BYTES else ""


def fit_filename(name: str, max_bytes: int = NAME_MAX_BYTES) -> str:
    if len(name.encode("utf-8")) <= max_bytes:
        return name
    suffix = bounded_suffix(name)
    stem = name[: len(name) - len(suffix)]
    return truncate_utf8(stem, max_bytes - len(suffix.encode("utf-8"))) + suffix


def has_control_chars(name: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in name)
