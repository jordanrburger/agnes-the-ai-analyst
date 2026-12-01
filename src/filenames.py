import json
import re
from pathlib import Path

NAME_MAX_BYTES = 255
SUFFIX_MAX_BYTES = 63
_STORED_FILE_NAME = json.loads(Path(__file__).with_name("stored_file_name.json").read_text(encoding="utf-8"))
_STORED_NAME_RE = re.compile(_STORED_FILE_NAME["pattern"], re.ASCII | re.IGNORECASE)


def stored_file_search_name(name: str, kind: str) -> str:
    if _STORED_NAME_RE.fullmatch(name.strip(_STORED_FILE_NAME["trim"])):
        return f"{kind} {_STORED_FILE_NAME['uploaded']}"
    return ""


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
