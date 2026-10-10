import hashlib
import re
import unicodedata

_MAX_NAME_LENGTH = 200
_MAX_EXTENSION_LENGTH = 16
_HASH_LENGTH = 6
_SERVER_NAME_RULE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,199}$")


def _accepted_by_server(name: str) -> bool:
    return ".." not in name and _SERVER_NAME_RULE.fullmatch(name) is not None


def _cleaned_parts(raw_name: str) -> tuple[str, str]:
    name = unicodedata.normalize("NFKD", raw_name)
    name = "".join(ch for ch in name if not unicodedata.combining(ch))
    dot = name.rfind(".")
    stem, ext = (name[:dot], name[dot + 1 :]) if dot > 0 else (name, "")
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem)
    stem = re.sub(r"_+", "_", stem)
    stem = re.sub(r"\.{2,}", ".", stem)
    stem = re.sub(r"^[^A-Za-z0-9]+", "", stem).rstrip(".")
    ext = re.sub(r"[^A-Za-z0-9]+", "", ext)[:_MAX_EXTENSION_LENGTH]
    return stem, f".{ext}" if ext else ""


def safe_upload_name(raw_name: str) -> str:
    spaced = re.sub(r"\s+", "_", raw_name.strip())
    if _accepted_by_server(spaced):
        return spaced
    stem, ext = _cleaned_parts(raw_name)
    digest = hashlib.sha1(raw_name.encode("utf-8", "surrogatepass")).hexdigest()[:_HASH_LENGTH]
    stem = stem or "upload"
    room = _MAX_NAME_LENGTH - len(ext) - _HASH_LENGTH - 1
    name = re.sub(r"\.{2,}", ".", f"{stem[:room].rstrip('.')}-{digest}{ext}")
    return name
