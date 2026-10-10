from __future__ import annotations

import base64
from io import BytesIO

import pytest
from PIL import Image

from src.artifacts import covers


def _data_url(image: Image.Image, fmt: str = "PNG", mime: str | None = None) -> str:
    buffer = BytesIO()
    image.save(buffer, format=fmt)
    media = mime or f"image/{fmt.lower()}"
    return f"data:{media};base64,{base64.b64encode(buffer.getvalue()).decode()}"


def _solid(size: tuple[int, int], color=(200, 40, 40), mode: str = "RGB") -> Image.Image:
    return Image.new(mode, size, color)


def _reason(url) -> str:
    with pytest.raises(covers.CoverImageInvalid) as caught:
        covers.normalize_image(url)
    return caught.value.reason


class TestNormalize:
    def test_output_is_exactly_the_social_rendition(self):
        out = covers.normalize_image(_data_url(_solid((800, 300))))
        decoded = Image.open(BytesIO(out.data))
        assert decoded.size == (covers.COVER_WIDTH, covers.COVER_HEIGHT)
        assert decoded.format == "JPEG"
        assert out.ext == "jpg"
        assert out.content_type == "image/jpeg"
        assert out.source_size == (800, 300)

    def test_transparency_keeps_png(self):
        image = Image.new("RGBA", (400, 400), (255, 0, 0, 0))
        out = covers.normalize_image(_data_url(image))
        assert out.ext == "png"
        assert Image.open(BytesIO(out.data)).size == (covers.COVER_WIDTH, covers.COVER_HEIGHT)

    def test_opaque_rgba_becomes_jpeg(self):
        out = covers.normalize_image(_data_url(Image.new("RGBA", (400, 400), (255, 0, 0, 255))))
        assert out.ext == "jpg"

    def test_metadata_is_stripped(self):
        image = _solid((600, 300))
        exif = Image.Exif()
        exif[0x010E] = "secret description"
        buffer = BytesIO()
        image.save(buffer, format="JPEG", exif=exif)
        url = "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()
        out = covers.normalize_image(url)
        assert b"secret description" not in out.data
        assert not Image.open(BytesIO(out.data)).getexif()

    def test_svg_is_refused(self):
        svg = base64.b64encode(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>").decode()
        assert _reason(f"data:image/svg+xml;base64,{svg}") == "svg_refused"

    def test_svg_disguised_as_png_is_undecodable(self):
        svg = base64.b64encode(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>").decode()
        assert _reason(f"data:image/png;base64,{svg}") == "undecodable"

    @pytest.mark.parametrize("value", ["", "hello", "http://example.com/a.png", 5, None])
    def test_not_a_data_url(self, value):
        assert _reason(value) == "not_a_data_url"

    def test_non_image_media_type(self):
        assert _reason("data:text/html;base64,AAAA") == "unsupported_format"

    def test_requires_base64_encoding(self):
        assert _reason("data:image/png,rawbytes") == "not_base64"

    def test_unsupported_format_is_refused(self):
        assert _reason(_data_url(_solid((300, 300)), "BMP", "image/png")) == "unsupported_format"

    def test_base64_over_the_cap_is_too_large_before_decoding(self, monkeypatch):
        calls = []
        monkeypatch.setattr(covers.base64, "b64decode", lambda *a, **k: calls.append(a))
        with pytest.raises(covers.CoverImageTooLarge) as caught:
            covers.normalize_image("data:image/png;base64," + "A" * (covers.MAX_BASE64_CHARS + 1))
        assert caught.value.status == 413
        assert caught.value.code == "cover_image_too_large"
        assert calls == []

    def test_side_over_the_limit_is_refused_before_pixels_load(self):
        image = Image.new("L", (covers.MAX_SIDE_PX + 1, 10))
        assert _reason(_data_url(image)) == "dimensions_too_large"

    def test_megapixels_over_the_limit_are_refused(self):
        image = Image.new("1", (6000, 5000))
        assert _reason(_data_url(image)) == "dimensions_too_large"

    def test_decompression_bomb_is_an_error(self):
        image = Image.new("1", (10000, 10000))
        assert _reason(_data_url(image)) == "decompression_bomb"


class TestExtract:
    def _big(self, color=(10, 120, 200)) -> str:
        return _data_url(_solid((800, 400), color))

    def test_og_image_data_uri_wins_over_img(self):
        og = self._big((255, 0, 0))
        img = self._big((0, 0, 255))
        html = f'<html><head><meta property="og:image" content="{og}"></head><body><img src="{img}"></body></html>'
        found = covers.extract_cover(html)
        assert found is not None
        assert found.sha256 == covers.normalize_image(og).sha256

    def test_first_large_img_is_used(self):
        small = _data_url(_solid((100, 50)))
        big = self._big()
        html = f'<body><img src="{small}"><img alt="x" src=\'{big}\'></body>'
        found = covers.extract_cover(html)
        assert found is not None
        assert found.sha256 == covers.normalize_image(big).sha256

    def test_small_images_are_ignored(self):
        assert covers.extract_cover(f'<img src="{_data_url(_solid((399, 300)))}">') is None
        assert covers.extract_cover(f'<img src="{_data_url(_solid((500, 199)))}">') is None

    def test_http_images_are_never_fetched(self):
        html = '<meta property="og:image" content="https://example.com/a.png"><img src="https://example.com/b.png">'
        assert covers.extract_cover(html) is None

    def test_case_insensitive_tags_and_attributes(self):
        url = self._big()
        assert covers.extract_cover(f'<IMG SRC="{url}">') is not None
        assert covers.extract_cover(f'<META PROPERTY="OG:IMAGE" CONTENT="{url}">') is not None

    def test_stops_after_eight_candidates(self):
        bad = "data:image/png;base64,AAAA"
        good = self._big()
        html = "".join(f'<img src="{bad}">' for _ in range(covers.MAX_EXTRACT_CANDIDATES)) + f'<img src="{good}">'
        assert covers.extract_cover(html) is None
        within = "".join(f'<img src="{bad}">' for _ in range(covers.MAX_EXTRACT_CANDIDATES - 1)) + f'<img src="{good}">'
        assert covers.extract_cover(within) is not None

    def test_svg_data_uri_is_skipped(self):
        svg = "data:image/svg+xml;base64," + base64.b64encode(b"<svg/>").decode()
        assert covers.extract_cover(f'<img src="{svg}"><img src="{self._big()}">') is not None

    def test_unclosed_tags_do_not_hang(self):
        assert covers.extract_cover("<img " * 50_000) is None
        assert covers.extract_cover("<meta " + "a" * 200_000) is None

    def test_extraction_never_raises_on_garbage(self):
        assert covers.extract_cover("\x00<img src='data:image/png;base64,!!!'>") is None


class TestCard:
    def test_every_input_changes_the_picture(self):
        base = covers.render_card("Title", "Summary", "Owner", "Instance")
        assert covers.render_card("Title2", "Summary", "Owner", "Instance") != base
        assert covers.render_card("Title", "Summary2", "Owner", "Instance") != base
        assert covers.render_card("Title", "Summary", "Owner2", "Instance") != base
        assert covers.render_card("Title", "Summary", "Owner", "Instance2") != base

    def test_pathological_inputs_render_quickly(self):
        import time

        started = time.monotonic()
        png = covers.render_card("W" * 500, "S" * 2000, "O" * 500, "I" * 500)
        assert time.monotonic() - started < 2
        assert Image.open(BytesIO(png)).size == (covers.COVER_WIDTH, covers.COVER_HEIGHT)

    def test_card_hash_covers_every_input(self):
        base = covers.card_hash("T", "S", "O", "I")
        assert covers.card_hash("T", "S", "O", "I") == base
        assert len({base, covers.card_hash("T2", "S", "O", "I"), covers.card_hash("T", "S2", "O", "I")}) == 3
        assert covers.card_hash("T", "S", "O2", "I") != base
        assert covers.card_hash("T", "S", "O", "I2") != base


class TestDecodedCap:
    @staticmethod
    def _url(raw: bytes) -> str:
        return "data:image/png;base64," + base64.b64encode(raw).decode()

    def test_exactly_the_cap_is_accepted_by_the_decoder(self):
        raw = b"\x00" * covers.MAX_DECODED_BYTES
        assert len(covers._decode_data_url(self._url(raw))) == covers.MAX_DECODED_BYTES

    def test_one_byte_over_the_cap_is_refused(self):
        raw = b"\x00" * (covers.MAX_DECODED_BYTES + 1)
        with pytest.raises(covers.CoverImageTooLarge):
            covers._decode_data_url(self._url(raw))

    def test_base64_char_cap_matches_the_decoded_cap(self):
        assert covers.MAX_BASE64_CHARS == len(base64.b64encode(b"\x00" * covers.MAX_DECODED_BYTES))
