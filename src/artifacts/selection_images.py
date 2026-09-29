"""Validation and re-encoding of the chart images a companion's frame posts
with a pick or a region (Ask Agnes in Artifacts phase 3, spec §5.6).

An image arrives as a ``data:image/png;base64,…`` string produced by
author-controlled code (``ask-helper.js`` runs inside the author's
document, whose own script can post the same message), so nothing about it
is evidence: not the prefix, not the size, not the header. This module is
the ONE gate every such string passes before the chat upload path or a
model sees a byte of it, and it checks cheapest-first:

1. the exact prefix — no charset, no case games, no other MIME;
2. the string length (``MAX_IMAGE_STRING_CHARS``) BEFORE any decode, so an
   oversized message costs a ``len()`` and nothing else;
3. a strict base64 decode and the decoded-size cap;
4. the PNG magic and the IHDR width/height (``MAX_IMAGE_SIDE`` per side,
   ``MAX_IMAGE_PIXELS`` in all) read from the header, BEFORE Pillow opens
   the file — a decompression bomb is refused by the numbers it has to
   declare, not by how far the decoder gets;
5. a full Pillow decode, with the decoded size checked against the header
   again and every decoder error (including Pillow's own bomb guard) turned
   into a typed refusal;
6. a RE-ENCODE from the decoded pixels into a fresh PNG. What rides on
   from here is that fresh file: ancillary chunks (``tEXt``, ``iTXt``,
   ``zTXt``, ``eXIf`` — the places a payload hides in a PNG) are gone, and
   so is any trailing data after ``IEND``. When the fresh file is larger
   than ``max_bytes`` (what one chat turn may carry to an engine sandbox,
   ``app.chat.sandbox_uploads.MAX_TURN_UPLOAD_BYTES``) it is halved until it
   fits, a bounded number of times; a chart is still legible at a quarter
   of its size, and an image that cannot be delivered is worse than a
   smaller one.

Nothing here reads a file, a URL or the network: the only input is the
string the frame posted. Refusals are :class:`ImageRejected` with a
``reason`` from :data:`IMAGE_REJECTION_REASONS`, which the WebSocket route
turns into a ``selection_invalid`` nack and the audit row counts, never
quotes.
"""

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

#: The one accepted data-URL prefix, byte for byte.
IMAGE_PREFIX = "data:image/png;base64,"
#: Cap on the whole data-URL string — the page drops a longer one, the
#: server refuses it (the frame's cap on the DECODED PNG, 1.5 MB, is ~2.0 MB
#: of base64 plus the prefix).
MAX_IMAGE_STRING_CHARS = 2_100_000
#: Cap on the decoded PNG bytes — mirrors ``MAX_IMAGE_BYTES`` in
#: ``ask-helper.js``.
MAX_IMAGE_DECODED_BYTES = int(1.5 * 1024 * 1024)
#: Longest side of a captured PNG, in pixels — mirrors ``MAX_SIDE`` in the
#: helper.
MAX_IMAGE_SIDE = 2048
#: Pixel bound for the decode — a 2048×2048 RGBA image is 16 MiB decoded,
#: the most this gate ever asks Pillow to allocate.
MAX_IMAGE_PIXELS = MAX_IMAGE_SIDE * MAX_IMAGE_SIDE

#: The re-encode's work bound: ONE re-encode after the first (two encode
#: attempts per image), then the image is dropped as too large. Together
#: with the per-selection image caps (one for a pick, three for a region —
#: ``MAX_REGION_IMAGES``) this bounds the CPU a frame message can cost the
#: server: at most six PNG encodes of ≤ 2048×2048 per submit.
MAX_ENCODE_ATTEMPTS = 2
_MAX_HALVINGS = MAX_ENCODE_ATTEMPTS - 1
#: The smallest side the re-encode will shrink to; below this a chart is
#: not a chart any more.
_MIN_SIDE = 64

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
#: Magic (8) + IHDR length (4) + "IHDR" (4) + width (4) + height (4) + bit
#: depth, colour type, compression, filter, interlace (5) + CRC (4).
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
    """The frame's image cannot be honoured. ``reason`` is one of
    :data:`IMAGE_REJECTION_REASONS`; the message never carries content."""

    def __init__(self, reason: str) -> None:
        assert reason in IMAGE_REJECTION_REASONS, reason
        self.reason = reason
        super().__init__(reason)


class ImageTooLargeForTurn(ImageRejected):
    """The image decoded fine and is within every protocol cap, but could
    not be shrunk under the caller's ``max_bytes`` — what one turn has left
    to carry. Same ``reason`` (``image_too_large``) as the decoded-size cap,
    a distinct type so a caller can DROP this one (and say so) where the
    cap violation is a forged message it refuses."""

    def __init__(self) -> None:
        super().__init__("image_too_large")


@dataclasses.dataclass(frozen=True)
class PreparedImage:
    """A validated, re-encoded PNG ready for the chat upload path."""

    png: bytes
    width: int
    height: int
    #: Bytes of the PNG the frame posted (decoded), for the audit row.
    source_bytes: int
    #: Whether the re-encode had to shrink it to fit ``max_bytes``.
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
    """Width and height as the IHDR declares them, refused when out of
    bounds — read from the bytes, before any decoder runs."""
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
        image.load()  # the full decode — every decoder error lands here
    except ImageRejected:
        raise
    except Exception as exc:
        raise ImageRejected("image_decode") from exc
    return image


def _encode(image: Image.Image) -> bytes:
    buf = io.BytesIO()
    # Nothing of the source file's metadata is carried over. Pillow's PNG
    # writer re-emits ``im.info["icc_profile"]`` as iCCP (and honours
    # ``dpi``/``transparency`` from ``info``) unless told otherwise, so the
    # saved image is a copy with an EMPTY ``info`` and every such keyword
    # explicitly off: no ``pnginfo`` (tEXt/zTXt/iTXt), no ``icc_profile``,
    # no ``exif``, no ``dpi``. ``optimize`` costs CPU on a request path for
    # a few percent of size; the halving loop is the size control.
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
    """Validate one frame-posted image and return it re-encoded, no larger
    than ``max_bytes``. Raises :class:`ImageRejected`.

    The caps default to the protocol constants; they are parameters so a
    test can exercise a bound without building a multi-megabyte file, never
    so a caller can loosen them at runtime.
    """
    raw = _decode_data_url(value, max_string=max_string, max_decoded=max_decoded)
    declared = _header_dimensions(raw, max_side=max_side, max_pixels=max_pixels)
    image = _decode(raw, declared)
    if image.mode not in ("RGB", "RGBA"):
        # Palette, greyscale, 16-bit: normalise so the fresh file is one of
        # two plain encodings the model-side readers all handle.
        image = image.convert("RGBA" if "A" in image.mode or image.mode == "P" else "RGB")
    png = _encode(image)
    downscaled = False
    halvings = 0
    while len(png) > max_bytes:
        width, height = image.size
        if halvings >= _MAX_HALVINGS or min(width, height) // 2 < _MIN_SIDE:
            raise ImageTooLargeForTurn()
        image = image.resize((max(1, width // 2), max(1, height // 2)), Image.Resampling.LANCZOS)
        png = _encode(image)
        downscaled = True
        halvings += 1
    return PreparedImage(
        png=png, width=image.size[0], height=image.size[1], source_bytes=len(raw), downscaled=downscaled
    )
