from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import contextvars
import io
import json
import logging
import math
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from PIL import Image

from connectors.mcp.client import (
    IMAGE_MAX_COUNT,
    IMAGE_MAX_ENCODED_BYTES,
    IMAGE_MAX_TOTAL_ENCODED_BYTES,
    RawImage,
    ToolCallResult,
)

logger = logging.getLogger(__name__)


class _BelowInfoDropped(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno >= logging.INFO


_PILLOW_LOG_FILTER = _BelowInfoDropped()


def _quiet_pillow_loggers() -> None:
    registered = tuple(logging.Logger.manager.loggerDict)
    for name in ("PIL", *(name for name in registered if name.startswith("PIL."))):
        pillow_logger = logging.getLogger(name)
        if _PILLOW_LOG_FILTER not in pillow_logger.filters:
            pillow_logger.addFilter(_PILLOW_LOG_FILTER)


_quiet_pillow_loggers()
Image.init()
_quiet_pillow_loggers()

SWITCH = "mcp_passthrough_images"

ALLOWED_TYPES = {"image/png": "PNG", "image/jpeg": "JPEG", "image/gif": "GIF", "image/webp": "WEBP"}

DEFAULT_MAX_BYTES = 3_500_000
DEFAULT_MAX_CALL_BYTES = 7_000_000
DEFAULT_MAX_COUNT = 4
DEFAULT_MAX_SIDE = 8000
DEFAULT_MAX_PIXELS = 20_000_000

CEILING_MAX_BYTES = IMAGE_MAX_ENCODED_BYTES * 3 // 4
CEILING_MAX_CALL_BYTES = IMAGE_MAX_TOTAL_ENCODED_BYTES * 3 // 4
CEILING_MAX_COUNT = IMAGE_MAX_COUNT
CEILING_MAX_SIDE = 16_000
CEILING_MAX_PIXELS = 100_000_000

SETTINGS = {
    "passthrough_image_max_bytes": (DEFAULT_MAX_BYTES, CEILING_MAX_BYTES),
    "passthrough_image_max_call_bytes": (DEFAULT_MAX_CALL_BYTES, CEILING_MAX_CALL_BYTES),
    "passthrough_image_max_count": (DEFAULT_MAX_COUNT, CEILING_MAX_COUNT),
    "passthrough_image_max_side": (DEFAULT_MAX_SIDE, CEILING_MAX_SIDE),
    "passthrough_image_max_pixels": (DEFAULT_MAX_PIXELS, CEILING_MAX_PIXELS),
}

REASON_TEXT = {
    "switch_off": "image results are off",
    "pii_masked_tool": "this tool masks personal fields, and an image cannot be masked",
    "error_result": "the tool reported an error",
    "too_large": "too large",
    "too_many": "too many images in one result",
    "call_total_exceeded": "the images in one result are too large together",
    "bad_base64": "not valid base64 image data",
    "unsupported_type": "unsupported type",
    "type_mismatch": "the content does not match its declared type",
    "bad_dimensions": "too many pixels",
    "animated": "animated images are not supported",
    "undecodable": "not a readable image",
}


@dataclass(frozen=True)
class ImagePolicy:
    enabled: bool
    max_bytes: int = DEFAULT_MAX_BYTES
    max_call_bytes: int = DEFAULT_MAX_CALL_BYTES
    max_count: int = DEFAULT_MAX_COUNT
    max_side: int = DEFAULT_MAX_SIDE
    max_pixels: int = DEFAULT_MAX_PIXELS


@dataclass(frozen=True)
class DeliveredImage:
    mime_type: str
    data: str = field(repr=False)
    size: int = 0


@dataclass(frozen=True)
class WithheldImage:
    reason: str
    size: int = 0


@dataclass(frozen=True)
class ImageOutcome:
    delivered: tuple[DeliveredImage, ...] = ()
    withheld: tuple[WithheldImage, ...] = ()
    received: int = 0
    policy: ImagePolicy | None = None

    def wire(self) -> list[dict[str, str]]:
        return [{"mime_type": image.mime_type, "data": image.data} for image in self.delivered]

    def audit_params(self) -> dict[str, Any]:
        if not self.received:
            return {}
        return {
            "images_received": self.received,
            "images_delivered": len(self.delivered),
            "images_withheld": len(self.withheld),
            "image_bytes_delivered": sum(image.size for image in self.delivered),
            "image_withheld_reasons": sorted({image.reason for image in self.withheld}),
        }


NO_IMAGES = ImageOutcome()


_ASCII_WHITESPACE = str.maketrans("", "", " \t\r\n\f\v")


def _setting(name: str, default: int, ceiling: int) -> int:
    from app.instance_config import get_value

    raw = get_value("mcp", name, default=default)
    if isinstance(raw, float) and not math.isfinite(raw):
        return default
    try:
        configured = int(raw)
    except (TypeError, ValueError, OverflowError):
        return default
    if configured < 1:
        return default
    return min(configured, ceiling)


def image_policy() -> ImagePolicy:
    from app.switches import switch_value

    if not switch_value(SWITCH):
        return ImagePolicy(enabled=False)
    values = {name: _setting(name, default, ceiling) for name, (default, ceiling) in SETTINGS.items()}
    return ImagePolicy(
        enabled=True,
        max_bytes=values["passthrough_image_max_bytes"],
        max_call_bytes=values["passthrough_image_max_call_bytes"],
        max_count=values["passthrough_image_max_count"],
        max_side=values["passthrough_image_max_side"],
        max_pixels=values["passthrough_image_max_pixels"],
    )


def _media_type(declared: str) -> str:
    return declared.split(";", 1)[0].strip().lower()


def _inspect(image: RawImage, policy: ImagePolicy) -> tuple[str | None, int, str]:
    expected = ALLOWED_TYPES.get(_media_type(image.mime_type))
    data = image.data.translate(_ASCII_WHITESPACE)
    estimate = len(data) * 3 // 4
    if expected is None:
        return "unsupported_type", estimate, data
    if len(data) > 4 * math.ceil(policy.max_bytes / 3) + 4:
        return "too_large", estimate, data
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        return "bad_base64", estimate, data
    if not raw:
        return "bad_base64", 0, data
    if len(raw) > policy.max_bytes:
        return "too_large", len(raw), data
    try:
        with Image.open(io.BytesIO(raw)) as opened:
            if opened.format != expected:
                return "type_mismatch", len(raw), data
            width, height = opened.size
            if width < 1 or height < 1 or max(width, height) > policy.max_side or width * height > policy.max_pixels:
                return "bad_dimensions", len(raw), data
            if getattr(opened, "is_animated", False):
                return "animated", len(raw), data
            opened.load()
    except Exception as exc:
        logger.info("an MCP image result could not be read (%s)", type(exc).__name__)
        return "undecodable", len(raw), data
    return None, len(raw), data


def _all_withheld(result: ToolCallResult, reason: str, policy: ImagePolicy) -> ImageOutcome:
    withheld = tuple(WithheldImage(reason, len(image.data) * 3 // 4) for image in result.images)
    withheld += tuple(WithheldImage(reason, omission.encoded_bytes * 3 // 4) for omission in result.image_omissions)
    return ImageOutcome(withheld=withheld, received=len(withheld), policy=policy)


def _decoded_length(data: str) -> int:
    compact = data.translate(_ASCII_WHITESPACE)
    return max(0, len(compact) * 3 // 4 - (len(compact) - len(compact.rstrip("="))))


def _screen(
    images: tuple[RawImage, ...], omissions: tuple[Any, ...], policy: ImagePolicy
) -> tuple[list[DeliveredImage], list[WithheldImage]]:
    delivered: list[DeliveredImage] = []
    withheld = [WithheldImage(omission.reason, omission.encoded_bytes * 3 // 4) for omission in omissions]
    total = 0
    for image in images:
        if len(delivered) >= policy.max_count:
            withheld.append(WithheldImage("too_many", _decoded_length(image.data)))
            continue
        if total + _decoded_length(image.data) > policy.max_call_bytes:
            withheld.append(WithheldImage("call_total_exceeded", _decoded_length(image.data)))
            continue
        try:
            reason, size, data = _inspect(image, policy)
        except Exception as exc:
            logger.info("an MCP image result could not be checked (%s)", type(exc).__name__)
            reason, size, data = "undecodable", 0, ""
        if reason is None and total + size > policy.max_call_bytes:
            reason = "call_total_exceeded"
        if reason is not None:
            withheld.append(WithheldImage(reason, size))
            continue
        delivered.append(DeliveredImage(_media_type(image.mime_type), data, size))
        total += size
    return delivered, withheld


def select_images(
    result: ToolCallResult, *, pii_fields: list[str] | None, is_error: bool, policy: ImagePolicy
) -> ImageOutcome:
    images = getattr(result, "images", ()) or ()
    omissions = getattr(result, "image_omissions", ()) or ()
    if not images and not omissions:
        return NO_IMAGES
    if not policy.enabled:
        return _all_withheld(result, "switch_off", policy)
    if pii_fields:
        return _all_withheld(result, "pii_masked_tool", policy)
    if is_error:
        return _all_withheld(result, "error_result", policy)
    try:
        delivered, withheld = _screen(tuple(images), tuple(omissions), policy)
    except Exception as exc:
        logger.info("MCP image results could not be screened (%s)", type(exc).__name__)
        return _all_withheld(result, "undecodable", policy)
    return ImageOutcome(
        delivered=tuple(delivered), withheld=tuple(withheld), received=len(images) + len(omissions), policy=policy
    )


def effective_is_error(result: ToolCallResult) -> bool:
    from src.mcp_tooling import passthrough_payload_is_error

    return bool(result.is_error) or passthrough_payload_is_error(result.text or "", result.data)


async def screen_images(
    result: ToolCallResult, *, pii_fields: list[str] | None, is_error: bool, policy: ImagePolicy
) -> ImageOutcome:
    if not getattr(result, "images", ()) and not getattr(result, "image_omissions", ()):
        return NO_IMAGES
    return await asyncio.to_thread(select_images, result, pii_fields=pii_fields, is_error=is_error, policy=policy)


def _size_text(size: int) -> str:
    if size >= 1_000_000:
        return f"{size / 1_000_000:.1f} MB"
    return f"{max(1, round(size / 1000))} KB"


def _count(n: int) -> str:
    return f"{n} image" if n == 1 else f"{n} images"


def _reason_text(reason: str, policy: ImagePolicy) -> str:
    text = REASON_TEXT.get(reason, "not delivered")
    if reason == "too_large":
        return f"{text} (limit {_size_text(policy.max_bytes)} each)"
    if reason == "too_many":
        return f"{text} (limit {policy.max_count})"
    if reason == "call_total_exceeded":
        return f"{text} (limit {_size_text(policy.max_call_bytes)})"
    if reason == "bad_dimensions":
        return f"{text} (limit {policy.max_side} px a side, {policy.max_pixels:,} px in all)"
    return text


def image_summary(outcome: ImageOutcome) -> str:
    policy = outcome.policy
    if policy is None or not policy.enabled or not outcome.received:
        return ""
    if not outcome.delivered and all(image.reason == "error_result" for image in outcome.withheld):
        return ""
    parts: list[str] = []
    if outcome.delivered:
        shown = ", ".join(f"{image.mime_type}, {_size_text(image.size)}" for image in outcome.delivered)
        parts.append(f"The tool returned {_count(len(outcome.delivered))} ({shown}).")
    reasons = Counter(image.reason for image in outcome.withheld)
    for reason, n in sorted(reasons.items()):
        parts.append(f"{_count(n)} withheld: {_reason_text(reason, policy)}.")
    if not outcome.delivered:
        parts.insert(0, "No image was delivered; the tool call itself succeeded.")
    return " ".join(parts)


def with_image_summary(text: str, outcome: ImageOutcome, *, tool_name: str = "") -> str:
    from src import mcp_tooling

    line = image_summary(outcome)
    if not line:
        return text
    if not text:
        return line
    summary = f"\n\n[{line}]"
    cap = mcp_tooling.passthrough_max_chars()
    if cap <= 0 or len(text) + len(summary) <= cap:
        return text + summary
    room = max(0, cap - len(summary))
    note = (
        f"\n\n[{tool_name[:80]}: result shortened from {len(text):,} to {room:,} characters before reaching "
        "the model. Narrow the request (a smaller page, a section, specific ids) to see the rest.]"
    )
    return (text[: max(0, room - len(note))] + note + summary)[:cap]


def without_image_data_in_text(text: str) -> str:
    if not text.lstrip().startswith(("{", "[")):
        return text
    try:
        parsed = json.loads(text)
        if not isinstance(parsed, (dict, list)):
            return text
        stripped = without_image_data(parsed)
        if stripped == parsed:
            return text
        return json.dumps(stripped, ensure_ascii=False)
    except RecursionError:
        return UNCHECKABLE_OUTPUT if '"data"' in text else text
    except ValueError:
        return text


UNCHECKABLE_OUTPUT = "[tool output omitted: too deeply nested to check for image data]"


def scrub_tool_output(output: Any) -> Any:
    if isinstance(output, str):
        return without_image_data_in_text(output)
    try:
        return without_image_data(output)
    except RecursionError:
        return UNCHECKABLE_OUTPUT


def _is_image_block(value: Mapping[str, Any]) -> bool:
    kind = value.get("type")
    if not isinstance(kind, str) or not isinstance(value.get("data"), str):
        return False
    if kind == "image":
        return True
    declared = value.get("mime_type") or value.get("mimeType") or value.get("mediaType")
    return isinstance(declared, str) and declared.strip().lower().startswith("image/")


def without_image_data(value: Any) -> Any:
    if isinstance(value, list):
        return [without_image_data(item) for item in value]
    if isinstance(value, Mapping):
        if _is_image_block(value):
            return {**{key: without_image_data(item) for key, item in value.items() if key != "data"}, "omitted": True}
        return {key: without_image_data(item) for key, item in value.items()}
    return value


_CALL_IMAGE_AUDIT: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "mcp_call_image_audit", default=None
)


def begin_call_image_audit() -> tuple[dict[str, Any], contextvars.Token[dict[str, Any] | None]]:
    recorded: dict[str, Any] = {}
    return recorded, _CALL_IMAGE_AUDIT.set(recorded)


def end_call_image_audit(token: contextvars.Token[dict[str, Any] | None]) -> None:
    _CALL_IMAGE_AUDIT.reset(token)


@contextlib.contextmanager
def call_image_audit() -> Iterator[dict[str, Any]]:
    recorded, token = begin_call_image_audit()
    try:
        yield recorded
    finally:
        end_call_image_audit(token)


def record_call_images(outcome: ImageOutcome) -> None:
    recorded = _CALL_IMAGE_AUDIT.get()
    if recorded is not None:
        recorded.update(outcome.audit_params())
