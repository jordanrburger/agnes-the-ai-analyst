from __future__ import annotations

from io import BytesIO
from typing import Final

from PIL import Image, ImageOps

THUMBNAIL_BOX: Final = 480
WEBP_QUALITY: Final = 80
WEBP_METHOD: Final = 4
MAX_SOURCE_PIXELS: Final = 50_000_000
SOURCE_FORMATS: Final = ["JPEG", "PNG", "WEBP", "GIF"]


class ThumbnailError(Exception):
    pass


class UndecodableImage(ThumbnailError):
    pass


class AnimatedImage(ThumbnailError):
    pass


class ImageTooLarge(ThumbnailError):
    pass


def make_thumbnail(data: bytes) -> bytes:
    try:
        with Image.open(BytesIO(data), formats=SOURCE_FORMATS) as im:
            width, height = im.size
            if width * height > MAX_SOURCE_PIXELS:
                raise ImageTooLarge(f"{width}x{height} exceeds {MAX_SOURCE_PIXELS} pixels")
            if getattr(im, "is_animated", False):
                raise AnimatedImage("animated image")
            im.thumbnail((THUMBNAIL_BOX, THUMBNAIL_BOX))
            im.load()
            oriented = ImageOps.exif_transpose(im)
            has_alpha = oriented.mode in ("RGBA", "LA", "PA") or "transparency" in oriented.info
            oriented = oriented.convert("RGBA" if has_alpha else "RGB")
            out = BytesIO()
            oriented.save(out, format="WEBP", quality=WEBP_QUALITY, method=WEBP_METHOD)
            return out.getvalue()
    except ThumbnailError:
        raise
    except Image.DecompressionBombError as exc:
        raise ImageTooLarge(str(exc)) from exc
    except Exception as exc:
        raise UndecodableImage(f"cannot decode image: {type(exc).__name__}") from exc
