from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import re
import string
import warnings
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

from src.artifacts.errors import ArtifactError

COVER_WIDTH = 1200
COVER_HEIGHT = 630
SCREENSHOT_WIDTH = 1200
SCREENSHOT_HEIGHT = 900
THUMBNAIL_WIDTH = 480
MAX_DECODED_BYTES = 2 * 1024 * 1024
MAX_BASE64_CHARS = -(-MAX_DECODED_BYTES // 3) * 4
MAX_SIDE_PX = 6000
MAX_PIXELS = 25_000_000
MAX_OUTPUT_BYTES = 1_000_000
ALLOWED_FORMATS = frozenset({"PNG", "JPEG", "WEBP", "GIF"})
MAX_EXTRACT_CANDIDATES = 8
CARD_RENDERER_VERSION = 1
CARD_SUMMARY_CHARS = 200
log = logging.getLogger(__name__)
SOURCES = ("author", "extracted", "rendered", "generated")

_FONT_DIR = Path(__file__).resolve().parent / "fonts"
_DATA_URL = re.compile(r"^data:([^;,]*)((?:;[^;,]*)*),", re.IGNORECASE)
_ATTRIBUTE = re.compile(
    r"""([a-zA-Z_:][-a-zA-Z0-9_:.]{0,63})\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""",
)
_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
_MEDIA_TYPES = {"jpg": "image/jpeg", "png": "image/png"}


class CoverImageInvalid(ArtifactError):
    def __init__(self, reason: str, message: str) -> None:
        super().__init__(
            "cover_image_invalid",
            400,
            message,
            hint="send a PNG, JPEG, WebP or GIF as a base64 data URL, at most 2 MB and 6000 px per side",
            extra={"reason": reason},
        )
        self.reason = reason


class CoverImageTooLarge(ArtifactError):
    def __init__(self, message: str) -> None:
        super().__init__(
            "cover_image_too_large",
            413,
            message,
            hint="shrink the image; it is stored at 1200x630 anyway",
        )


@dataclass(frozen=True)
class NormalizedCover:
    data: bytes
    ext: str
    sha256: str
    source_size: tuple[int, int]

    @property
    def content_type(self) -> str:
        return _MEDIA_TYPES[self.ext]


def content_type_for_key(key: str) -> str:
    return _MEDIA_TYPES.get(key.rsplit(".", 1)[-1].lower(), "application/octet-stream")


def _decode_data_url(data_url: Any) -> bytes:
    if not isinstance(data_url, str):
        raise CoverImageInvalid("not_a_data_url", "the cover image must be a data URL string")
    head = data_url[:200]
    match = _DATA_URL.match(head)
    if match is None:
        raise CoverImageInvalid("not_a_data_url", "the cover image must be a base64 data URL")
    media_type = match.group(1).strip().lower()
    parameters = [p.strip().lower() for p in match.group(2).split(";") if p.strip()]
    if "svg" in media_type:
        raise CoverImageInvalid("svg_refused", "SVG cover images are not accepted")
    if not media_type.startswith("image/"):
        raise CoverImageInvalid("unsupported_format", "the data URL is not an image")
    if "base64" not in parameters:
        raise CoverImageInvalid("not_base64", "the data URL must be base64-encoded")
    payload = data_url[match.end() :]
    if len(payload) > MAX_BASE64_CHARS:
        raise CoverImageTooLarge("the cover image is larger than 2 MB")
    try:
        decoded = base64.b64decode(payload, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise CoverImageInvalid("not_base64", "the cover image is not valid base64") from exc
    if len(decoded) > MAX_DECODED_BYTES:
        raise CoverImageTooLarge("the cover image is larger than 2 MB")
    return decoded


def _open_checked(raw: bytes) -> Image.Image:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(BytesIO(raw))
            image_format = image.format
            width, height = image.size
    except Image.DecompressionBombError as exc:
        raise CoverImageInvalid("decompression_bomb", "the image is too large to decode safely") from exc
    except Image.DecompressionBombWarning as exc:
        raise CoverImageInvalid("decompression_bomb", "the image is too large to decode safely") from exc
    except Exception as exc:
        raise CoverImageInvalid("undecodable", "the image could not be decoded") from exc
    if image_format not in ALLOWED_FORMATS:
        raise CoverImageInvalid("unsupported_format", "only PNG, JPEG, WebP and GIF images are accepted")
    if width <= 0 or height <= 0 or width > MAX_SIDE_PX or height > MAX_SIDE_PX or width * height > MAX_PIXELS:
        raise CoverImageInvalid("dimensions_too_large", "the image is over 6000 px per side or 25 megapixels")
    return image


def _load_first_frame(image: Image.Image) -> Image.Image:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image.seek(0)
            image.load()
            image = ImageOps.exif_transpose(image)
    except Image.DecompressionBombError as exc:
        raise CoverImageInvalid("decompression_bomb", "the image is too large to decode safely") from exc
    except Exception as exc:
        raise CoverImageInvalid("undecodable", "the image could not be decoded") from exc
    has_alpha = image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info)
    return image.convert("RGBA" if has_alpha else "RGB")


def _has_transparency(image: Image.Image) -> bool:
    if image.mode != "RGBA":
        return False
    low, _high = image.getchannel("A").getextrema()
    return low < 255


def _edge_color(image: Image.Image) -> tuple[int, int, int]:
    rgb = image.convert("RGB")
    width, height = rgb.size
    strips = (
        rgb.crop((0, 0, width, 1)),
        rgb.crop((0, height - 1, width, height)),
        rgb.crop((0, 0, 1, height)),
        rgb.crop((width - 1, 0, width, height)),
    )
    samples = [strip.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0)) for strip in strips]
    return tuple(sum(channel) // len(samples) for channel in zip(*samples))  # type: ignore[return-value]


def _fit(image: Image.Image, background: Any) -> Image.Image:
    width, height = image.size
    scale = min(COVER_WIDTH / width, COVER_HEIGHT / height)
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    scaled = image.resize(size, Image.Resampling.LANCZOS)
    canvas = Image.new(image.mode, (COVER_WIDTH, COVER_HEIGHT), background)
    canvas.paste(scaled, ((COVER_WIDTH - size[0]) // 2, (COVER_HEIGHT - size[1]) // 2))
    return canvas


def _encode_jpeg(image: Image.Image) -> bytes:
    for quality in (88, 80, 70, 60, 50):
        buffer = BytesIO()
        image.save(buffer, format="JPEG", quality=quality, optimize=True)
        if buffer.tell() <= MAX_OUTPUT_BYTES:
            return buffer.getvalue()
    raise CoverImageTooLarge("the cover image cannot be compressed under 1 MB")


def _encode(image: Image.Image) -> tuple[bytes, str]:
    if _has_transparency(image):
        canvas = _fit(image, (0, 0, 0, 0))
        buffer = BytesIO()
        canvas.save(buffer, format="PNG", optimize=True)
        if buffer.tell() <= MAX_OUTPUT_BYTES:
            return buffer.getvalue(), "png"
        flattened = Image.new("RGB", image.size, (255, 255, 255))
        flattened.paste(image, mask=image.getchannel("A"))
        image = flattened
    rgb = image.convert("RGB")
    return _encode_jpeg(_fit(rgb, _edge_color(rgb))), "jpg"


def thumbnail(data: bytes) -> bytes:
    with Image.open(BytesIO(data)) as image:
        image.load()
        height = round(image.height * THUMBNAIL_WIDTH / image.width)
        small = image.resize((THUMBNAIL_WIDTH, height), Image.Resampling.LANCZOS)
        out = BytesIO()
        if image.format == "JPEG":
            small.convert("RGB").save(out, format="JPEG", quality=82, optimize=True)
        else:
            small.save(out, format="PNG", optimize=True)
        return out.getvalue()


def normalize_image(data_url: Any) -> NormalizedCover:
    raw = _decode_data_url(data_url)
    image = _open_checked(raw)
    source_size = image.size
    loaded = _load_first_frame(image)
    data, ext = _encode(loaded)
    return NormalizedCover(data=data, ext=ext, sha256=hashlib.sha256(data).hexdigest(), source_size=source_size)


def normalize_snapshot(value: Any) -> tuple[NormalizedCover | None, str | None]:
    if value is None:
        return None, None
    try:
        return normalize_image(value), None
    except CoverImageInvalid as exc:
        return None, exc.reason
    except CoverImageTooLarge:
        return None, "too_large"
    except Exception:
        log.warning("artifacts: snapshot cover could not be decoded", exc_info=True)
        return None, "error"


def _tags(html: str, lowered: str, name: str) -> Iterator[str]:
    needle = f"<{name}"
    position = lowered.find(needle)
    while position != -1:
        after = position + len(needle)
        if after < len(lowered) and not (lowered[after].isspace() or lowered[after] in "/>"):
            position = lowered.find(needle, after)
            continue
        end = lowered.find(">", after)
        if end == -1:
            return
        yield html[position : end + 1]
        position = lowered.find(needle, end + 1)


def _attributes(tag: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for match in _ATTRIBUTE.finditer(tag):
        value = match.group(2) if match.group(2) is not None else match.group(3)
        if value is None:
            value = match.group(4) or ""
        out.setdefault(match.group(1).lower(), value)
    return out


def _og_image_candidates(html: str) -> Iterator[str]:
    lowered = html.translate(_ASCII_LOWER)
    for tag in _tags(html, lowered, "meta"):
        attributes = _attributes(tag)
        label = (attributes.get("property") or attributes.get("name") or "").strip().lower()
        content = (attributes.get("content") or "").strip()
        if label == "og:image" and content.lower().startswith("data:image/"):
            yield content


def extract_cover(html: str) -> NormalizedCover | None:
    examined = 0
    for data_url in _og_image_candidates(html):
        if examined >= MAX_EXTRACT_CANDIDATES:
            return None
        examined += 1
        try:
            return normalize_image(data_url)
        except ArtifactError:
            continue
    return None


@lru_cache(maxsize=8)
def _font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    name = "Inter-Bold.ttf" if weight == "bold" else "Inter-Regular.ttf"
    return ImageFont.truetype(str(_FONT_DIR / name), size)


def _clean(value: Any, limit: int) -> str:
    text = " ".join(str(value or "")[: limit * 4].split())
    return text[:limit]


def card_hash(title: Any, summary: Any, owner_name: Any, instance_name: Any) -> str:
    payload = json.dumps(
        [
            CARD_RENDERER_VERSION,
            _clean(title, 500),
            _clean(summary, CARD_SUMMARY_CHARS),
            _clean(owner_name, 200),
            _clean(instance_name, 200),
        ],
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _longest_prefix(word: str, font: ImageFont.FreeTypeFont, max_width: int) -> int:
    low, high = 1, len(word)
    while low < high:
        mid = (low + high + 1) // 2
        if font.getlength(word[:mid]) <= max_width:
            low = mid
        else:
            high = mid - 1
    return low


def _wrap(text: str, font: ImageFont.FreeTypeFont, max_width: int, max_lines: int) -> list[str]:
    limit = max_lines + 1
    lines: list[str] = []
    current = ""
    for word in text.split(" "):
        while len(word) > 1 and font.getlength(word) > max_width:
            cut = _longest_prefix(word, font, max_width)
            if current:
                lines.append(current)
                current = ""
                if len(lines) >= limit:
                    return lines
            lines.append(word[:cut])
            if len(lines) >= limit:
                return lines
            word = word[cut:]
        candidate = f"{current} {word}".strip()
        if current and font.getlength(candidate) > max_width:
            lines.append(current)
            if len(lines) >= limit:
                return lines
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


def _fit_lines(text: str, font: ImageFont.FreeTypeFont, max_width: int, max_lines: int) -> list[str]:
    lines = _wrap(text, font, max_width, max_lines)
    if len(lines) <= max_lines:
        return lines
    kept = lines[:max_lines]
    last = kept[-1]
    while last and font.getlength(f"{last}…") > max_width:
        last = last[:-1].rstrip()
    kept[-1] = f"{last}…"
    return kept


def render_card(title: Any, summary: Any, owner_name: Any, instance_name: Any) -> bytes:
    background = (18, 35, 59)
    accent = (76, 141, 246)
    image = Image.new("RGB", (COVER_WIDTH, COVER_HEIGHT), background)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 16, COVER_HEIGHT), fill=accent)
    left = 72
    width = COVER_WIDTH - left - 72

    instance_font = _font("bold", 26)
    draw.text((left, 56), _clean(instance_name, 80).upper(), font=instance_font, fill=accent)

    title_text = _clean(title, 500) or "Untitled"
    title_size, title_lines = 68, []
    while title_size >= 40:
        title_font = _font("bold", title_size)
        title_lines = _wrap(title_text, title_font, width, 3)
        if len(title_lines) <= 3:
            break
        title_size -= 4
    title_font = _font("bold", title_size)
    title_lines = _fit_lines(title_text, title_font, width, 3)
    y = 130
    for line in title_lines:
        draw.text((left, y), line, font=title_font, fill=(255, 255, 255))
        y += round(title_size * 1.2)

    summary_text = _clean(summary, CARD_SUMMARY_CHARS)
    if summary_text:
        summary_font = _font("regular", 30)
        y += 18
        for line in _fit_lines(summary_text, summary_font, width, 3):
            draw.text((left, y), line, font=summary_font, fill=(190, 203, 222))
            y += 42

    owner_text = _clean(owner_name, 80)
    if owner_text:
        draw.text((left, COVER_HEIGHT - 84), owner_text, font=_font("regular", 28), fill=(190, 203, 222))

    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def card_key(artifact_id: str, digest: str) -> str:
    return f"artifacts/{artifact_id}/card/{digest}.png"


def rendered_key(artifact_id: str, number: int, token: str) -> str:
    return f"artifacts/{artifact_id}/v{int(number)}/rendered-{token}.jpg"


def normalize_screenshot(png: bytes) -> NormalizedCover:
    image = _open_checked(png)
    source_size = image.size
    rgb = _load_first_frame(image).convert("RGB")
    data = _encode_jpeg(_fit_width(rgb, _edge_color(rgb)))
    return NormalizedCover(data=data, ext="jpg", sha256=hashlib.sha256(data).hexdigest(), source_size=source_size)


def _fit_width(image: Image.Image, background: Any) -> Image.Image:
    width, height = image.size
    scaled = image.resize(
        (SCREENSHOT_WIDTH, max(1, round(height * SCREENSHOT_WIDTH / width))), Image.Resampling.LANCZOS
    )
    canvas = Image.new(image.mode, (SCREENSHOT_WIDTH, SCREENSHOT_HEIGHT), background)
    canvas.paste(scaled.crop((0, 0, SCREENSHOT_WIDTH, min(scaled.height, SCREENSHOT_HEIGHT))), (0, 0))
    return canvas


def cover_size(row: Mapping[str, Any]) -> tuple[int, int]:
    if cover_source_of(row) == "rendered":
        return SCREENSHOT_WIDTH, SCREENSHOT_HEIGHT
    return COVER_WIDTH, COVER_HEIGHT


def is_blank(png: bytes, *, spread: int = 6) -> bool:
    with Image.open(BytesIO(png)) as image:
        image.load()
        small = image.convert("L").resize((256, 160), Image.Resampling.BOX)
    low, high = small.getextrema()
    return int(high) - int(low) <= spread


def card_prefix(artifact_id: str) -> str:
    return f"artifacts/{artifact_id}/card/"


def cover_prefix(artifact_id: str) -> str:
    return f"artifacts/{artifact_id}/cover/"


def _instance_name() -> str:
    from app.instance_config import get_instance_name

    return get_instance_name()


def card_hash_for_row(row: Mapping[str, Any]) -> str:
    return card_hash(row.get("title"), row.get("head_summary"), row.get("owner_name"), _instance_name())


def cover_source_of(row: Mapping[str, Any]) -> str:
    if row.get("cover_key"):
        return "author"
    if row.get("head_cover_key"):
        return "extracted"
    if row.get("rendered_cover_key"):
        return "rendered"
    return "generated"


def cover_hash(row: Mapping[str, Any]) -> str:
    source = cover_source_of(row)
    if source == "author":
        digest = row.get("cover_sha256")
    elif source == "extracted":
        digest = row.get("head_cover_sha256")
    elif source == "rendered":
        digest = row.get("rendered_cover_sha256")
    else:
        digest = card_hash_for_row(row)
    return str(digest or "0")[:16]


def cover_extension(row: Mapping[str, Any]) -> str:
    key = row.get("cover_key") or row.get("head_cover_key") or row.get("rendered_cover_key")
    return str(key).rsplit(".", 1)[-1].lower() if key else "png"


def cover_fields(row: Mapping[str, Any]) -> dict[str, str]:
    return {
        "cover_source": cover_source_of(row),
        "cover_url": f"/api/artifacts/{row['id']}/cover?h={cover_hash(row)}",
    }
