from __future__ import annotations

import pytest

from app.artifacts.asset_delivery import choose_range, disposition, inline_type
from src.artifacts import asset_refs
from src.artifacts.builder import make_markdown
from src.artifacts.errors import UnknownAsset

A, B, C, D, E, F = ("a" * 64, "b" * 64, "c" * 64, "d" * 64, "e" * 64, "f" * 64)


def _compiled(markdown: str) -> str:
    return make_markdown(math=True).render(markdown)


def test_every_supported_position_and_spelling_is_found_in_order():
    markdown = (
        f"![chart](agnes-asset:{A})\n\n"
        f'[data](agnes-asset:{B} "title")\n\n'
        f"<agnes-asset:{C}>\n\n"
        f"<img src='agnes-asset:{D}'>\n\n"
        f'<video poster=agnes-asset:{E} controls><source src="agnes-asset&#58;{F}"></video>\n'
    )
    assert asset_refs.extract(_compiled(markdown)) == [A, B, C, D, E, F]


def test_examples_comments_scripts_and_other_attributes_are_text():
    markdown = (
        f'```html\n<img src="agnes-asset:{A}">\n```\n\n'
        f'`<img src="agnes-asset:{B}">`\n\n'
        f"<!-- <img src='agnes-asset:{C}'> -->\n\n"
        f"<script>var s = \"<img src='agnes-asset:{D}'>\";</script>\n\n"
        f'<img data-src="agnes-asset:{E}" srcset="agnes-asset:{E} 2x" alt="agnes-asset:{E}">\n\n'
        f"<p title='agnes-asset:{F}'>agnes-asset:{F}</p>\n"
    )
    assert asset_refs.extract(_compiled(markdown)) == []


@pytest.mark.parametrize(
    "value",
    [
        "agnes-asset:",
        "agnes-asset:" + "A" * 64,
        "agnes-asset:" + "a" * 63,
        "agnes-asset:" + "a" * 65,
        "AGNES-ASSET:" + "a" * 64,
        "agnes-asset:" + "a" * 64 + "/x",
    ],
)
def test_a_value_with_the_scheme_that_is_not_a_hash_is_refused(value):
    with pytest.raises(UnknownAsset):
        asset_refs.extract(f'<img src="{value}">')
    assert asset_refs.extract(f'<img src="{value}">', strict=False) == []


def test_rewriting_changes_only_the_tags_it_knows_and_keeps_every_other_byte():
    html = (
        f'<p>a &amp; b</p>\n<img alt="x" src="agnes-asset:{A}" /><IMG src=\'agnes-asset:{B}\'>\n'
        f'<a href="agnes-asset:{A}">go</a> <script>"<img src=agnes-asset:{A}>"</script>\n<!-- <img src="agnes-asset:{A}"> -->'
    )
    known = {A: f"/p/s/assets/{A}?t=1&u=2"}
    out = asset_refs.rewrite(html, known.get)
    assert out.count(f"/p/s/assets/{A}?t=1&amp;u=2") == 2
    assert f"agnes-asset:{B}" in out
    assert out.startswith("<p>a &amp; b</p>\n<img")
    assert out.endswith(f'</script>\n<!-- <img src="agnes-asset:{A}"> -->')
    assert f'<script>"<img src=agnes-asset:{A}>"</script>' in out
    assert asset_refs.rewrite("<p>no markers</p>", known.get) == "<p>no markers</p>"


def test_the_marker_scan_for_agents_finds_only_exact_markers():
    text = f"see agnes-asset:{A} and agnes-asset:{A} and agnes-asset:{'A' * 64} and agnes-asset:{B}x"
    assert asset_refs.markers_in(text) == [A, B]


@pytest.mark.parametrize(
    ("header", "if_range", "size", "expected"),
    [
        (None, None, 1000, ("full", 0, 999)),
        ("bytes=0-0", None, 1000, ("partial", 0, 0)),
        ("bytes=100-", None, 1000, ("partial", 100, 999)),
        ("bytes=-50", None, 1000, ("partial", 950, 999)),
        ("bytes=-5000", None, 1000, ("partial", 0, 999)),
        ("bytes=900-5000", None, 1000, ("partial", 900, 999)),
        ("bytes=1000-", None, 1000, ("unsatisfiable", 0, 0)),
        ("bytes=-0", None, 1000, ("unsatisfiable", 0, 0)),
        ("bytes=0-1,5-9", None, 1000, ("full", 0, 999)),
        ("bytes=9-5", None, 1000, ("full", 0, 999)),
        ("items=0-5", None, 1000, ("full", 0, 999)),
        ("bytes=-", None, 1000, ("full", 0, 999)),
        ("bytes=0-9", f'"{A}"', 1000, ("partial", 0, 9)),
        ("bytes=0-9", f'"{B}"', 1000, ("full", 0, 999)),
        ("bytes=0-9", "Wed, 21 Oct 2026 07:28:00 GMT", 1000, ("full", 0, 999)),
        ("bytes=0-9", f'W/"{A}"', 1000, ("full", 0, 999)),
    ],
)
def test_ranges_follow_rfc_9110(header, if_range, size, expected):
    assert choose_range(header, if_range, size, A) == expected


def test_only_allowlisted_types_are_inline_and_a_filename_cannot_break_the_header():
    assert inline_type({"media_class": "image", "media_type": "image/png"}) == "image/png"
    assert inline_type({"media_class": "file", "media_type": "application/octet-stream"}) is None
    assert inline_type({"media_class": "image", "media_type": "image/svg+xml"}) is None
    assert inline_type({"media_class": "video", "media_type": "image/png"}) is None
    header = disposition('x".png\r\nSet-Cookie: a=b; é')
    assert header.startswith("attachment; filename=")
    assert "\r" not in header and "\n" not in header and 'x".' not in header
    assert "filename*=UTF-8''" in header and "%C3%A9" in header


def test_the_signed_address_is_dropped_from_access_log_lines():
    from app.logging_config import redact_secret_path

    line = f"/p/share1/assets/{A}?t=eyJhbGciOi.payload.signature"
    redacted = redact_secret_path(line)
    assert redacted == f"/p/share1/assets/{A}?t={{token}}"
    assert redact_secret_path("/p/share1/pages/ap_1?x=1") == "/p/share1/pages/ap_1?x=1"


def test_a_cancelled_stream_closes_the_object_and_gives_the_slot_back():
    import asyncio

    from app.artifacts.asset_delivery import _Slot, _SlotStream

    closed = []

    def chunks():
        try:
            yield b"one"
            yield b"two"
        finally:
            closed.append(True)

    async def scenario() -> int:
        semaphore = asyncio.Semaphore(1)
        await semaphore.acquire()
        iterator = chunks()
        first = next(iterator)
        stream = _SlotStream(iterator, first, _Slot(semaphore))
        assert await stream.__anext__() == b"one"
        assert await stream.__anext__() == b"two"
        await stream.aclose()
        await stream.aclose()
        return semaphore._value

    assert asyncio.run(scenario()) == 1
    assert closed == [True]
