from __future__ import annotations

import pytest

from src.artifacts import page_links
from tests.artifacts import reader_fixtures as _fx

artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client

PAGE = "ap_" + "a" * 32
TRASHED = "ap_" + "b" * 32
FOREIGN = "ap_" + "c" * 32
DRAFT = "ap_" + "d" * 32
SHARE = "sharE1"

DOC = (
    "<html><body>"
    f'<p><a class="k" href="agnes-page:home">Home</a> <a href="agnes-page:{PAGE}">Live</a> '
    f'<a href="agnes-page:{TRASHED}">Gone <b>page</b></a> <a href="agnes-page:{FOREIGN}">Other</a> '
    f'<a href="agnes-page:{DRAFT}">Draft</a></p>'
    "<pre><code>[x](agnes-page:home)</code></pre>"
    "<script>var s = \"<a href='agnes-page:home'>\";</script>"
    "</body></html>"
)


class _Pages:
    def __init__(self) -> None:
        self.rows = {
            PAGE: {"id": PAGE, "artifact_id": "pub_1", "head_version": 1, "trashed_at": None},
            TRASHED: {"id": TRASHED, "artifact_id": "pub_1", "head_version": 1, "trashed_at": "2026-01-01"},
            FOREIGN: {"id": FOREIGN, "artifact_id": "other", "head_version": 1, "trashed_at": None},
            DRAFT: {"id": DRAFT, "artifact_id": "pub_1", "head_version": None, "trashed_at": None},
        }

    def get(self, artifact_id, page_id, **_):
        row = self.rows.get(page_id)
        return row if row and row["artifact_id"] == artifact_id else None

    def version(self, page_id, number):
        return {"number": number, "state": "live"}


@pytest.fixture
def linked(reader_state, monkeypatch):
    from app import switches

    real = switches.switch_value
    state = {"on": True}
    monkeypatch.setattr(
        switches, "switch_value", lambda name: state["on"] if name == "artifact_web_editor" else real(name)
    )
    monkeypatch.setattr("src.artifacts.collections.reader_enabled", lambda: True)
    monkeypatch.setattr("src.repositories.artifact_pages_repo", lambda: _Pages())
    reader_state["service"].html = DOC.encode()
    return state


@pytest.mark.parametrize(
    "href,expected",
    [
        ("agnes-page:home", "home"),
        (f"agnes-page:{PAGE}", PAGE),
        ("agnes-page:home?x=1", None),
        ("agnes-page:home#frag", None),
        ("agnes-page://other/home", None),
        ("agnes-page:ap_%61" + "a" * 31, None),
        ("agnes-page:AP_" + "a" * 32, None),
        ("agnes-page:ap_" + "a" * 31, None),
        ("agnes-page:ap_" + "a" * 33, None),
        ("AGNES-PAGE:home", None),
        (" agnes-page:home", None),
        ("agnes-page:", None),
        ("https://example.com", None),
    ],
)
def test_strict_target_parsing(href, expected):
    assert page_links.parse_target(href) == expected


def test_a_malformed_link_is_still_recognised_so_it_never_stays_clickable():
    out = page_links.rewrite('<a href=" AGNES-PAGE:home?x=1">t</a>', lambda target: "https://r")
    assert out == "t"


def test_only_anchors_are_rewritten_and_code_and_script_survive():
    out = page_links.rewrite(DOC, lambda t: "https://r/p/s" if t == "home" else None)
    assert 'href="https://r/p/s"' in out
    assert "[x](agnes-page:home)" in out
    assert "<a href='agnes-page:home'>" in out
    assert "Gone <b>page</b>" in out
    assert 'href="agnes-page:' not in out


def test_head_resolves_live_targets_and_degrades_the_rest_to_text(reader_client, linked):
    body = reader_client.get(f"/p/{SHARE}").text
    assert f'href="{_fx.BASE_URL}/p/{SHARE}"' in body
    assert f'href="{_fx.BASE_URL}/p/{SHARE}/pages/{PAGE}"' in body
    for hidden in (TRASHED, FOREIGN, DRAFT):
        assert hidden not in body
    assert "Gone <b>page</b>" in body and "Other" in body and "Draft" in body
    assert 'href="agnes-page:' not in body
    assert "[x](agnes-page:home)" in body


def test_version_and_review_frame_resolve_too(reader_client, linked):
    for path in (f"/p/{SHARE}/v/1", f"/p/{SHARE}/review/frame"):
        body = reader_client.get(path).text
        assert f'href="{_fx.BASE_URL}/p/{SHARE}/pages/{PAGE}"' in body


def test_share_rotation_keeps_links_working(reader_client, reader_state, linked):
    reader_state["artifact"]["share_id"] = "rotated2"
    body = reader_client.get("/p/rotated2").text
    assert f'href="{_fx.BASE_URL}/p/rotated2/pages/{PAGE}"' in body
    assert "sharE1" not in body


def test_raw_stays_verbatim(reader_client, linked):
    assert reader_client.get(f"/p/{SHARE}/raw").text == DOC
    assert reader_client.get(f"/p/{SHARE}/v/1?raw=1").text == DOC


def test_with_the_switch_off_delivery_is_unchanged(reader_client, linked):
    linked["on"] = False
    assert f'href="agnes-page:{PAGE}"' in reader_client.get(f"/p/{SHARE}").text
    assert reader_client.get(f"/p/{SHARE}/v/1?raw=1").text == DOC


def test_a_draft_only_target_is_plain_text_in_the_resolver(linked):
    resolver = page_links.PageLinkResolver(
        {"id": "pub_1", "share_id": SHARE, "head_version": 1}, base_url=f"{_fx.BASE_URL}/p/{SHARE}"
    )
    assert resolver(DRAFT) is None
    assert resolver(PAGE) == f"{_fx.BASE_URL}/p/{SHARE}/pages/{PAGE}"
    assert page_links.PageLinkResolver(None, base_url="https://r")("home") is None
