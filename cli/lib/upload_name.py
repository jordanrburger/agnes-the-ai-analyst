import re
import unicodedata

_MAX_NAME_LENGTH = 200


def safe_upload_name(raw_name: str) -> str:
    name = unicodedata.normalize("NFKD", raw_name)
    name = "".join(ch for ch in name if not unicodedata.combining(ch))
    dot = name.rfind(".")
    stem, ext = (name[:dot], name[dot:]) if dot > 0 else (name, "")
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem)
    stem = re.sub(r"_+", "_", stem)
    stem = re.sub(r"^[^A-Za-z0-9]+", "", stem)
    ext = re.sub(r"[^A-Za-z0-9]+", "", ext)
    ext = f".{ext}" if ext else ""
    stem = re.sub(r"\.{2,}", ".", stem)
    if not stem:
        stem = "upload"
    return (stem[: _MAX_NAME_LENGTH - len(ext)] + ext)[:_MAX_NAME_LENGTH]
