from __future__ import annotations

from io import BytesIO
from typing import Final

from PIL import Image, ImageOps

from src.images.thumbnail import MAX_SOURCE_PIXELS, SOURCE_FORMATS

PNG_MAGIC: Final = b"\x89PNG\r\n\x1a\n"


class NotAnImage(Exception):
    pass


def as_png(data: bytes) -> bytes:
    if data.startswith(PNG_MAGIC):
        return data
    try:
        with Image.open(BytesIO(data), formats=SOURCE_FORMATS) as im:
            width, height = im.size
            if width * height > MAX_SOURCE_PIXELS:
                raise NotAnImage(f"{width}x{height} exceeds {MAX_SOURCE_PIXELS} pixels")
            oriented = ImageOps.exif_transpose(im)
            has_alpha = oriented.mode in ("RGBA", "LA", "PA") or "transparency" in oriented.info
            out = BytesIO()
            oriented.convert("RGBA" if has_alpha else "RGB").save(out, format="PNG", optimize=True)
            return out.getvalue()
    except NotAnImage:
        raise
    except Exception as exc:
        raise NotAnImage(f"cannot decode image: {type(exc).__name__}") from exc
