from __future__ import annotations

import base64
import binascii
import dataclasses
import io
import struct

from PIL import Image

__all__ = [
    "IMAGE_PREFIX",
    "IMAGE_REJECTION_REASONS",
    "MAX_ENCODE_ATTEMPTS",
    "MAX_IMAGE_DECODED_BYTES",
    "MAX_IMAGE_PIXELS",
    "MAX_IMAGE_SIDE",
    "MAX_IMAGE_STRING_CHARS",
    "ImageRejected",
    "ImageTooLargeForTurn",
    "PreparedImage",
    "prepare_selection_image",
]

IMAGE_PREFIX = "data:image/png;base64,"
MAX_IMAGE_STRING_CHARS = 2_100_000
MAX_IMAGE_DECODED_BYTES = int(1.5 * 1024 * 1024)
MAX_IMAGE_SIDE = 2048
MAX_IMAGE_PIXELS = MAX_IMAGE_SIDE * MAX_IMAGE_SIDE
MAX_ENCODE_ATTEMPTS = 2
_MIN_SIDE = 64
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_IHDR_END = 33

IMAGE_REJECTION_REASONS = frozenset(
    {
        "image_not_text",
        "image_prefix",
        "image_string_too_long",
        "image_base64",
        "image_too_large",
        "image_not_png",
        "image_dimensions",
        "image_decode",
    }
)


class ImageRejected(ValueError):
    def __init__(self, reason: str) -> None:
        if reason not in IMAGE_REJECTION_REASONS:
            raise ValueError(f"unknown image rejection reason: {reason}")
        self.reason = reason
        super().__init__(reason)


class ImageTooLargeForTurn(ImageRejected):
    def __init__(self) -> None:
        super().__init__("image_too_large")


@dataclasses.dataclass(frozen=True)
class PreparedImage:
    png: bytes
    width: int
    height: int
    source_bytes: int
    downscaled: bool


def _decode_data_url(value: object, *, max_string: int, max_decoded: int) -> bytes:
    if not isinstance(value, str):
        raise ImageRejected("image_not_text")
    if not value.startswith(IMAGE_PREFIX):
        raise ImageRejected("image_prefix")
    if len(value) > max_string:
        raise ImageRejected("image_string_too_long")
    payload = value[len(IMAGE_PREFIX) :]
    if not payload:
        raise ImageRejected("image_base64")
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ImageRejected("image_base64") from exc
    if not raw:
        raise ImageRejected("image_base64")
    if len(raw) > max_decoded:
        raise ImageRejected("image_too_large")
    return raw


def _header_dimensions(raw: bytes, *, max_side: int, max_pixels: int) -> tuple[int, int]:
    if len(raw) < _IHDR_END or raw[:8] != _PNG_MAGIC or raw[12:16] != b"IHDR":
        raise ImageRejected("image_not_png")
    width, height = struct.unpack(">II", raw[16:24])
    if width < 1 or height < 1 or width > max_side or height > max_side or width * height > max_pixels:
        raise ImageRejected("image_dimensions")
    return width, height


def _decode(raw: bytes, declared: tuple[int, int]) -> Image.Image:
    try:
        image = Image.open(io.BytesIO(raw))
        if image.format != "PNG":
            raise ImageRejected("image_not_png")
        if tuple(image.size) != declared:
            raise ImageRejected("image_dimensions")
        image.load()
    except ImageRejected:
        raise
    except Exception as exc:
        raise ImageRejected("image_decode") from exc
    return image


def _encode(image: Image.Image) -> bytes:
    buf = io.BytesIO()
    clean = image.copy()
    clean.info = {}
    clean.save(buf, format="PNG", icc_profile=None, exif=b"", pnginfo=None)
    return buf.getvalue()


def prepare_selection_image(
    value: object,
    *,
    max_bytes: int,
    max_string: int = MAX_IMAGE_STRING_CHARS,
    max_decoded: int = MAX_IMAGE_DECODED_BYTES,
    max_side: int = MAX_IMAGE_SIDE,
    max_pixels: int = MAX_IMAGE_PIXELS,
) -> PreparedImage:
    raw = _decode_data_url(value, max_string=max_string, max_decoded=max_decoded)
    declared = _header_dimensions(raw, max_side=max_side, max_pixels=max_pixels)
    image = _decode(raw, declared)
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGBA" if "A" in image.mode or image.mode == "P" else "RGB")
    png = _encode(image)
    downscaled = False
    attempts = 1
    while len(png) > max_bytes:
        width, height = image.size
        if attempts >= MAX_ENCODE_ATTEMPTS or min(width, height) // 2 < _MIN_SIDE:
            raise ImageTooLargeForTurn()
        image = image.resize((max(1, width // 2), max(1, height // 2)), Image.Resampling.LANCZOS)
        png = _encode(image)
        downscaled = True
        attempts += 1
    return PreparedImage(
        png=png, width=image.size[0], height=image.size[1], source_bytes=len(raw), downscaled=downscaled
    )
