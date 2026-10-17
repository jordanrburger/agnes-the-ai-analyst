from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

MAX_PATH_CHARS = 255
MAX_SEGMENT_CHARS = 100
MAX_SEGMENTS = 16
FILES_URL_SEGMENT = "_files"
MCP_UPLOAD_MAX_BYTES = 2 * 1024 * 1024

_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]*$")
_SNIFF_HEAD_BYTES = 4096

DEFAULT_MAX_FILE_BYTES = 10 * 1024 * 1024
DEFAULT_MAX_FILES_PER_APP = 1000
DEFAULT_MAX_TOTAL_BYTES_PER_APP = 1024 * 1024 * 1024


class FileError(Exception):
    def __init__(self, code: str, **detail: Any) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class FileLimits:
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES
    max_files_per_app: int = DEFAULT_MAX_FILES_PER_APP
    max_total_bytes_per_app: int = DEFAULT_MAX_TOTAL_BYTES_PER_APP

    @classmethod
    def from_config(cls, cfg: Mapping[str, Any]) -> FileLimits:
        def _positive(key: str, default: int) -> int:
            raw = cfg.get(key, default)
            if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
                return default
            return raw

        return cls(
            max_file_bytes=_positive("files_max_file_bytes", DEFAULT_MAX_FILE_BYTES),
            max_files_per_app=_positive("files_max_files_per_app", DEFAULT_MAX_FILES_PER_APP),
            max_total_bytes_per_app=_positive("files_max_total_bytes_per_app", DEFAULT_MAX_TOTAL_BYTES_PER_APP),
        )


@dataclass(frozen=True)
class ContentTypeRule:
    media_type: str
    extensions: tuple[str, ...]
    inline: bool


_RULES: tuple[ContentTypeRule, ...] = (
    ContentTypeRule("image/png", (".png",), True),
    ContentTypeRule("image/jpeg", (".jpg", ".jpeg"), True),
    ContentTypeRule("image/gif", (".gif",), True),
    ContentTypeRule("image/webp", (".webp",), True),
    ContentTypeRule("image/avif", (".avif",), True),
    ContentTypeRule("image/x-icon", (".ico",), True),
    ContentTypeRule("image/svg+xml", (".svg",), False),
    ContentTypeRule("application/pdf", (".pdf",), False),
    ContentTypeRule("text/plain", (".txt",), False),
    ContentTypeRule("text/csv", (".csv",), False),
    ContentTypeRule("text/markdown", (".md",), False),
    ContentTypeRule("application/json", (".json",), False),
)

RULES_BY_TYPE: dict[str, ContentTypeRule] = {rule.media_type: rule for rule in _RULES}
ALLOWED_CONTENT_TYPES: tuple[str, ...] = tuple(RULES_BY_TYPE)
_GENERIC_TYPES = frozenset({"", "application/octet-stream", "binary/octet-stream"})


def normalize_path(raw: object) -> str:
    if not isinstance(raw, str) or not raw:
        raise FileError("invalid_path", reason="empty")
    if len(raw) > MAX_PATH_CHARS:
        raise FileError("invalid_path", reason="too_long", max_chars=MAX_PATH_CHARS)
    segments = raw.split("/")
    if len(segments) > MAX_SEGMENTS:
        raise FileError("invalid_path", reason="too_deep", max_segments=MAX_SEGMENTS)
    for segment in segments:
        if not segment or segment in (".", ".."):
            raise FileError("invalid_path", reason="empty_or_dot_segment")
        if len(segment) > MAX_SEGMENT_CHARS:
            raise FileError("invalid_path", reason="segment_too_long", max_chars=MAX_SEGMENT_CHARS)
        if not _SEGMENT_RE.match(segment):
            raise FileError("invalid_path", reason="unsupported_characters")
    return "/".join(segments)


def normalize_prefix(raw: object) -> str:
    if raw is None or raw == "":
        return ""
    if not isinstance(raw, str):
        raise FileError("invalid_path", reason="prefix")
    return normalize_path(raw.rstrip("/"))


def _extension(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    dot = name.rfind(".")
    return name[dot:].lower() if dot > 0 else ""


def resolve_content_type(declared: str | None, path: str) -> str:
    extension = _extension(path)
    media_type = (declared or "").split(";", 1)[0].strip().lower()
    if media_type in _GENERIC_TYPES:
        inferred = next((r.media_type for r in _RULES if extension in r.extensions), None)
        if inferred is None:
            raise FileError("content_type_not_allowed", content_type=None, allowed=list(ALLOWED_CONTENT_TYPES))
        return inferred
    rule = RULES_BY_TYPE.get(media_type)
    if rule is None:
        raise FileError("content_type_not_allowed", content_type=media_type[:100], allowed=list(ALLOWED_CONTENT_TYPES))
    if extension not in rule.extensions:
        raise FileError("content_type_mismatch", reason="extension", content_type=media_type)
    return media_type


def _decode_text(data: bytes) -> str | None:
    if b"\x00" in data:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


def _looks_like_svg(data: bytes) -> bool:
    text = _decode_text(data)
    if text is None:
        return False
    head = text[:_SNIFF_HEAD_BYTES].lstrip().lower()
    return head.startswith(("<svg", "<?xml", "<!doctype svg", "<!--")) and "<svg" in head


def _is_json(data: bytes) -> bool:
    text = _decode_text(data)
    if text is None:
        return False
    try:
        json.loads(text)
    except ValueError:
        return False
    return True


def _sniff(media_type: str, data: bytes) -> bool:
    if media_type == "image/png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if media_type == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    if media_type == "image/gif":
        return data.startswith((b"GIF87a", b"GIF89a"))
    if media_type == "image/webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if media_type == "image/avif":
        return data[4:8] == b"ftyp" and data[8:12] in (b"avif", b"avis")
    if media_type == "image/x-icon":
        return data.startswith(b"\x00\x00\x01\x00")
    if media_type == "application/pdf":
        return data.startswith(b"%PDF-")
    if media_type == "image/svg+xml":
        return _looks_like_svg(data)
    if media_type == "application/json":
        return _is_json(data)
    return _decode_text(data) is not None


def verify_content(media_type: str, data: bytes) -> None:
    if not data:
        raise FileError("empty_file")
    if not _sniff(media_type, data):
        raise FileError("content_type_mismatch", reason="content", content_type=media_type)


def serving_headers(media_type: str, path: str, sha256: str, cache_ttl_s: int | None = None) -> dict[str, str]:
    rule = RULES_BY_TYPE.get(media_type)
    inline = bool(rule and rule.inline)
    cache_control = "private, no-cache" if not cache_ttl_s else f"private, max-age={cache_ttl_s}, must-revalidate"
    headers = {
        "Content-Type": media_type if rule else "application/octet-stream",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox",
        "Cache-Control": cache_control,
        "ETag": etag_for(sha256),
    }
    if not inline:
        filename = path.rsplit("/", 1)[-1]
        headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return headers


def etag_for(sha256: str) -> str:
    return f'"{sha256}"'


def etag_matches(if_none_match: str | None, sha256: str) -> bool:
    if not if_none_match:
        return False
    candidates = [part.strip() for part in if_none_match.split(",")]
    if "*" in candidates:
        return True
    expected = etag_for(sha256)
    return any(c == expected or c == f"W/{expected}" for c in candidates)


def object_key(app_id: str, path: str) -> str:
    return f"data-apps/{app_id}/files/{path}"


def app_object_prefix(app_id: str) -> str:
    return f"data-apps/{app_id}/files/"
