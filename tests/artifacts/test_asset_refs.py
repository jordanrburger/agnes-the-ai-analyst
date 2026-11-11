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
        f'<video poster=agnes-asset:{E} controls><source src="agnes-asset:{F}"></video>\n'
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


async def _until(condition, seconds=5.0):
    import asyncio
    import time

    give_up = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < give_up, "the condition was not met before the deadline"
        await asyncio.sleep(0.005)


def test_a_read_in_flight_when_the_client_leaves_keeps_the_slot_until_it_finishes():
    import asyncio
    import threading

    from app.artifacts.asset_delivery import _Slot, _SlotStream

    started, release, closed = threading.Event(), threading.Event(), []

    def chunks():
        try:
            yield b"one"
            started.set()
            release.wait(10)
            yield b"two"
        finally:
            closed.append(True)

    async def scenario():
        semaphore = asyncio.Semaphore(1)
        await semaphore.acquire()
        iterator = chunks()
        stream = _SlotStream(iterator, next(iterator), _Slot(semaphore))
        assert await stream.__anext__() == b"one"
        reading = asyncio.ensure_future(stream.__anext__())
        await _until(started.is_set)
        reading.cancel()
        await asyncio.gather(reading, return_exceptions=True)
        await stream.aclose()
        during = (semaphore._value, list(closed))
        release.set()
        await _until(lambda: semaphore._value == 1 and closed == [True])
        return during[0], during[1], semaphore._value, list(closed)

    held, closed_during, freed, closed_after = asyncio.run(scenario())
    assert held == 0 and closed_during == []
    assert freed == 1 and closed_after == [True]


def test_a_draft_with_more_markers_than_a_publish_allows_keeps_every_reference(monkeypatch):
    monkeypatch.setattr(asset_refs, "switch_on", lambda: True)
    hashes = [f"{n:064x}" for n in range(201)]
    body = "\n\n".join(f"![x](agnes-asset:{h})" for h in hashes)
    assert asset_refs.draft_hashes(body) == hashes
    assert asset_refs.draft_hashes("\n\n".join(body.split("\n\n")[:200])) == hashes[:200]
    with pytest.raises(UnknownAsset):
        asset_refs.extract("".join(f'<img src="agnes-asset:{h}">' for h in hashes))


def _stream(pieces, known):
    return b"".join(asset_refs.rewrite_stream(iter(pieces), known.get))


def test_delivery_substitutes_only_known_literal_markers_and_every_other_byte_passes_through():
    url = {A: "/p/s/assets/A?t=1"}
    document = (
        f'<p>\u00e9</p><IMG ALT=&#65; src=agnes-asset:{A}><script/>agnes-asset:{B}</script>'
        f"<a href='agnes-asset:{A}'>x</a> agnes-asset:{'A' * 64} agnes-asset:{A[:-1]}"
    ).encode()
    expected = document.replace(f"agnes-asset:{A}".encode(), b"/p/s/assets/A?t=1")
    assert _stream([document], url) == expected
    assert _stream([document], {}) == document
    for size in (1, 2, 5, 13, 75, 76, 77):
        pieces = [document[n : n + size] for n in range(0, len(document), size)]
        assert _stream(pieces, url) == expected, size


def test_a_marker_split_at_every_chunk_boundary_is_still_substituted():
    url = {A: "/u"}
    document = b"head " + f"agnes-asset:{A}".encode() + b" tail"
    for cut in range(1, len(document)):
        assert _stream([document[:cut], document[cut:]], url) == b"head /u tail", cut


def test_an_unclosed_comment_or_attribute_never_makes_delivery_buffer_the_document():
    url = {A: "/u"}
    chunk = b"x" * 65536
    produced = [0]

    def source():
        yield b"<!-- <img alt='"
        for _ in range(481):
            produced[0] += len(chunk)
            yield chunk
        yield f"agnes-asset:{A}".encode()

    delivered = 0
    peak = 0
    for piece in asset_refs.rewrite_stream(source(), url.get):
        delivered += len(piece)
        peak = max(peak, produced[0] - delivered)
    assert produced[0] > 30 * 1024 * 1024
    assert peak <= len(chunk) + 76


def test_a_marker_spelled_with_character_references_is_refused_at_publish():
    for spelling in (f"agnes-&#97;sset:{A}", f"agnes-asset&#58;{A}", f"agnes-asset:{A[:-1]}&#97;"):
        with pytest.raises(UnknownAsset):
            asset_refs.extract(f'<img src="{spelling}">')
    assert asset_refs.extract(f'<img alt="&#65;" src="agnes-asset:{A}">') == [A]
    with pytest.raises(UnknownAsset):
        asset_refs.extract(f'<img alt="agnes-asset:{A}" src="agnes-&#97;sset:{A}">')
    with pytest.raises(UnknownAsset):
        asset_refs.extract(f"<img alt='x src=\"agnes-asset:{A}\"' src=agnes-&#97;sset:{A}>")
    assert asset_refs.extract(f"<img alt=x src = 'agnes-asset:{A}'>") == [A]


@pytest.mark.parametrize(
    "header", ["bytes=" + "9" * 5000 + "-", "bytes=0-" + "9" * 5000, "bytes=\u0661-\u0662", "bytes=" + "9" * 19 + "-"]
)
def test_an_absurd_or_non_ascii_range_is_ignored_not_an_error(header):
    assert choose_range(header, None, 1000, A) == ("full", 0, 999)


def test_an_empty_file_is_never_a_negative_range():
    assert choose_range("bytes=0-", None, 0, A) == ("full", 0, 0)
    assert choose_range(None, None, 0, A) == ("full", 0, 0)


def test_markdown_rewrite_changes_real_destinations_and_leaves_code_and_text_alone():
    sha = "ab" * 32
    text = (
        f"![real](agnes-asset:{sha})\n\n[see][doc]\n\n[doc]: agnes-asset:{sha}\n\nUse `agnes-asset:{sha}` or agnes-asset:{sha} "
        f"in text.\n\n```\n![x](agnes-asset:{sha})\n```\n"
    )
    out = asset_refs.rewrite_markdown(text, lambda found: f"assets/{found}.png")
    assert out.splitlines()[0] == f"![real](assets/{sha}.png)"
    assert f"[doc]: assets/{sha}.png" in out
    assert f"`agnes-asset:{sha}`" in out
    assert f"or agnes-asset:{sha} in text" in out
    assert f"```\n![x](agnes-asset:{sha})\n```" in out


def test_markdown_rewrite_replaces_inside_angle_brackets_but_not_an_autolink():
    sha = "cd" * 32
    out = asset_refs.rewrite_markdown(
        f"![photo](<agnes-asset:{sha}>)\n\n<agnes-asset:{sha}>\n", lambda found: f"assets/{found}.png"
    )
    assert out.splitlines()[0] == f"![photo](<assets/{sha}.png>)"
    assert out.splitlines()[2] == f"<agnes-asset:{sha}>"


def test_markdown_rewrite_reaches_raw_html_attributes_of_the_contract_only():
    sha = "ef" * 32
    text = (
        f'<video src="agnes-asset:{sha}" poster="agnes-asset:{sha}" title="agnes-asset:{sha}"></video>\n\n'
        f'inline <img src="agnes-asset:{sha}"> here <span data-x="agnes-asset:{sha}">x</span>\n'
    )
    out = asset_refs.rewrite_markdown(text, lambda found: f"assets/{found}.png")
    new = f"assets/{sha}.png"
    assert f'<video src="{new}" poster="{new}" title="agnes-asset:{sha}">' in out
    assert f'<img src="{new}">' in out
    assert f'data-x="agnes-asset:{sha}"' in out
