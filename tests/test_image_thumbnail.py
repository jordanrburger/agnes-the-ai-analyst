from __future__ import annotations

from io import BytesIO

import pytest
from PIL import Image

from src.images import thumbnail
from src.images.thumbnail import AnimatedImage, ImageTooLarge, UndecodableImage, make_thumbnail


def _encode(im: Image.Image, fmt: str, **kw) -> bytes:
    buf = BytesIO()
    im.save(buf, format=fmt, **kw)
    return buf.getvalue()


def _open(data: bytes) -> Image.Image:
    im = Image.open(BytesIO(data))
    im.load()
    return im


def test_large_jpeg_fits_the_box_and_is_webp() -> None:
    out = make_thumbnail(_encode(Image.new("RGB", (2400, 1200), "red"), "JPEG"))
    im = _open(out)
    assert im.format == "WEBP"
    assert im.size == (480, 240)


def test_tall_image_is_bounded_by_height() -> None:
    out = make_thumbnail(_encode(Image.new("RGB", (300, 1500), "blue"), "PNG"))
    assert _open(out).size == (96, 480)


def test_small_image_is_not_upscaled() -> None:
    out = make_thumbnail(_encode(Image.new("RGB", (100, 60), "green"), "PNG"))
    assert _open(out).size == (100, 60)


def test_exif_orientation_is_applied() -> None:
    src = Image.new("RGB", (200, 100), "red")
    exif = Image.Exif()
    exif[0x0112] = 6
    out = make_thumbnail(_encode(src, "JPEG", exif=exif))
    assert _open(out).size == (100, 200)


def test_png_alpha_is_kept() -> None:
    src = Image.new("RGBA", (50, 50), (255, 0, 0, 0))
    out = _open(make_thumbnail(_encode(src, "PNG")))
    assert out.mode == "RGBA"
    assert out.getpixel((10, 10))[3] == 0


def test_animated_gif_is_rejected() -> None:
    frames = [Image.new("RGB", (20, 20), c) for c in ("red", "blue")]
    data = _encode(frames[0], "GIF", save_all=True, append_images=frames[1:], duration=50, loop=0)
    with pytest.raises(AnimatedImage):
        make_thumbnail(data)


def test_animated_webp_is_rejected() -> None:
    frames = [Image.new("RGB", (20, 20), c) for c in ("red", "blue")]
    data = _encode(frames[0], "WEBP", save_all=True, append_images=frames[1:], duration=50)
    with pytest.raises(AnimatedImage):
        make_thumbnail(data)


def test_still_gif_is_accepted() -> None:
    out = make_thumbnail(_encode(Image.new("P", (20, 20), 0), "GIF"))
    assert _open(out).format == "WEBP"


def test_non_image_bytes_are_undecodable() -> None:
    with pytest.raises(UndecodableImage):
        make_thumbnail(b"not an image at all")


def test_unlisted_format_is_undecodable() -> None:
    with pytest.raises(UndecodableImage):
        make_thumbnail(_encode(Image.new("RGB", (10, 10)), "BMP"))


def test_pixel_cap_is_checked_on_the_header(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(thumbnail, "MAX_SOURCE_PIXELS", 100)
    with pytest.raises(ImageTooLarge):
        make_thumbnail(_encode(Image.new("RGB", (20, 20)), "PNG"))
