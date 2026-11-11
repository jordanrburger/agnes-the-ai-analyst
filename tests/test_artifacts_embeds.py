from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.artifacts import embeds

VECTORS = json.loads((Path(__file__).parent / "fixtures" / "artifact_embed_vectors.json").read_text())
YT = "dQw4w9WgXcQ"
FIG = "AbCdEfGhIjKlMnOpQr"
LOOM = "0123456789abcdef0123456789abcdef"


@pytest.mark.parametrize("vector", VECTORS, ids=[v["name"] for v in VECTORS])
def test_parser_matches_the_shared_vectors(vector):
    ref = embeds.parse_embed_url(vector["input"])
    expected = vector["expect"]
    if expected is None:
        assert ref is None
        return
    assert ref is not None
    assert ref.provider == expected["provider"]
    assert ref.fields == expected["fields"]
    assert embeds.target_url(ref) == expected["url"]
    if "query" in expected:
        assert embeds.player_query(ref) == expected["query"]


def test_vectors_cover_every_provider_and_both_outcomes():
    providers = {v["expect"]["provider"] for v in VECTORS if v["expect"]}
    assert providers == set(embeds.PROVIDERS)
    assert any(v["expect"] is None for v in VECTORS)


def test_google_providers_are_never_external():
    assert set(embeds.GOOGLE_PROVIDERS).isdisjoint(embeds.EXTERNAL_PROVIDERS)
    assert embeds.PROVIDERS["google_sheets"].kind == embeds.INLINE
    assert embeds.PROVIDERS["youtube"].kind == embeds.EXTERNAL


def test_player_query_round_trips_for_every_external_vector():
    seen = 0
    for vector in VECTORS:
        expected = vector["expect"]
        if not expected or "query" not in expected:
            continue
        pairs = [tuple(part.split("=", 1)) for part in expected["query"].split("&")]
        ref = embeds.parse_player_query(pairs)
        assert ref is not None
        assert ref.provider == expected["provider"]
        assert ref.fields == expected["fields"]
        seen += 1
    assert seen > 10


@pytest.mark.parametrize(
    "pairs",
    [
        [("p", "google_sheets"), ("id", "1" * 44)],
        [("p", "google_docs"), ("id", "1" * 44)],
        [("p", "nope"), ("id", YT)],
        [("id", YT)],
        [("p", "youtube")],
        [("p", "youtube"), ("id", "short")],
        [("p", "youtube"), ("id", YT), ("id", YT)],
        [("p", "youtube"), ("p", "youtube"), ("id", YT)],
        [("p", "youtube"), ("id", YT), ("extra", "1")],
        [("p", "youtube"), ("id", YT), ("h", "8272103f6e")],
        [("p", "vimeo"), ("id", "1"), ("h", "ZZZZZZ")],
        [("p", "vimeo"), ("id", "1"), ("k", "design")],
        [("p", "loom"), ("id", LOOM.upper())],
        [("p", "figma"), ("id", FIG)],
        [("p", "figma"), ("id", FIG), ("k", "file")],
        [("p", "figma"), ("id", FIG), ("k", "design"), ("n", "1:2")],
        [("p", "youtube"), ("id", "a" * 500)],
    ],
)
def test_player_query_rejects_anything_outside_the_registry(pairs):
    assert embeds.parse_player_query(pairs) is None


def test_player_query_accepts_the_minimal_form_of_each_provider():
    assert embeds.parse_player_query([("p", "youtube"), ("id", YT)]).fields == {"id": YT}
    assert embeds.parse_player_query([("p", "figma"), ("id", FIG), ("k", "proto"), ("n", "1-2")]).fields == {
        "id": FIG,
        "k": "proto",
        "n": "1-2",
    }


def test_public_url_points_at_the_provider_page():
    ref = embeds.parse_embed_url(f"https://youtu.be/{YT}?si=x")
    assert embeds.public_url(ref) == f"https://www.youtube.com/watch?v={YT}"
    ref = embeds.parse_embed_url("https://player.vimeo.com/video/7?h=8272103f6e")
    assert embeds.public_url(ref) == "https://vimeo.com/7/8272103f6e"


def test_marker_scan_finds_only_marked_supported_links():
    html = (
        f'<a href="https://www.youtube.com/watch?v={YT}" data-agnes-embed>video</a>'
        f'<a href="https://www.youtube.com/watch?v={YT}">plain link</a>'
        f'<a href="https://docs.google.com/spreadsheets/d/{"1" * 44}/edit" DATA-AGNES-EMBED="">sheet</a>'
        '<a href="https://example.com/x" data-agnes-embed>other</a>'
        f'<div data-agnes-embed href="https://www.youtube.com/watch?v={YT}"></div>'
    )
    providers = [ref.provider for ref in embeds.embed_refs(html)]
    assert providers == ["youtube", "google_sheets"]
    assert embeds.has_google_embed(html) is True
    assert embeds.has_google_embed(f'<a href="https://youtu.be/{YT}" data-agnes-embed>v</a>') is False
    assert embeds.has_google_embed("<p>nothing</p>") is False


def test_marker_scan_is_bounded():
    html = "".join(f'<a href="https://youtu.be/{YT}" data-agnes-embed>v</a>' for _ in range(embeds.MAX_MARKERS + 30))
    assert len(embeds.embed_refs(html)) == embeds.MAX_MARKERS
    late = "".join('<a href="https://example.com" data-agnes-embed>x</a>' for _ in range(embeds.MAX_MARKERS))
    sheet = f'<a href="https://docs.google.com/document/d/{"1" * 44}" data-agnes-embed>d</a>'
    assert embeds.has_google_embed(late + sheet) is False


def test_marker_scan_ignores_the_case_of_tag_and_attribute_names():
    html = f'<A HREF="https://docs.google.com/spreadsheets/d/{"1" * 44}/edit" DATA-AGNES-EMBED>x</A>'
    assert [ref.provider for ref in embeds.embed_refs(html)] == ["google_sheets"]
    assert embeds.has_google_embed(html) is True


def test_marker_scan_reads_the_first_href_like_a_browser():
    sheet = f"https://docs.google.com/spreadsheets/d/{'1' * 44}/edit"
    video = f"https://youtu.be/{YT}"
    video_first = f'<a href="{video}" href="{sheet}" data-agnes-embed>x</a>'
    sheet_first = f'<a href="{sheet}" href="{video}" data-agnes-embed>x</a>'
    assert [ref.provider for ref in embeds.embed_refs(video_first)] == ["youtube"]
    assert [ref.provider for ref in embeds.embed_refs(sheet_first)] == ["google_sheets"]


def test_a_query_key_written_with_percent_escapes_still_counts_as_a_duplicate():
    assert embeds.parse_embed_url(f"https://www.youtube.com/watch?v={YT}&%76=aaaaaaaaaaa") is None
    assert embeds.parse_embed_url(f"https://www.youtube.com/watch?%76={YT}").fields == {"id": YT}


def test_figma_player_frames_both_figma_hosts():
    provider = embeds.PROVIDERS["figma"]
    assert provider.frame_origins == ("https://embed.figma.com", "https://www.figma.com")
    assert embeds.PROVIDERS["youtube"].frame_origins == ("https://www.youtube-nocookie.com",)


def test_a_malformed_document_never_breaks_the_scanner():
    sheet = f'<a href="https://docs.google.com/spreadsheets/d/{"1" * 44}/edit" data-agnes-embed>x</a>'
    html = "<![bogus]>" + sheet
    found = [ref.provider for ref in embeds.embed_refs(html)]
    assert found in ([], ["google_sheets"])
    assert embeds.has_google_embed(html) is bool(found)
    assert isinstance(embeds.publish_notices(html, {"data_mode": "viewer"}), list)


def test_a_malformed_tail_keeps_the_embeds_found_before_it():
    sheet = f'<a href="https://docs.google.com/spreadsheets/d/{"1" * 44}/edit" data-agnes-embed>x</a>'
    refs = embeds.embed_refs(sheet + "<![bogus]>")
    assert [ref.provider for ref in refs] == ["google_sheets"]
    assert embeds.has_google_embed(sheet + "<![bogus]>") is True
