from __future__ import annotations

import re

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

NONCE = "0123456789abcdef"
HEAD = f'<head><meta name="agnes-page-links" content="{NONCE}"></head>'


def _m(target, label, title=None):
    return page_links.start_marker(target, NONCE, title) + label + page_links.end_marker(NONCE)


DOC = (
    f"<html>{HEAD}<body>"
    f"<p>{_m('home', 'Home')} {_m(PAGE, 'Live')} {_m(TRASHED, 'Gone <b>page</b>')} "
    f"{_m(FOREIGN, 'Other')} {_m(DRAFT, 'Draft')}</p>"
    "<pre><code>[x](agnes-page:home)</code></pre>"
    '<p><a href="agnes-page:home">authored</a></p>'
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

    def alias_target(self, artifact_id, alias):
        return None


@pytest.fixture
def linked(reader_state, monkeypatch):
    state = {"on": True}
    monkeypatch.setattr("src.artifacts.spaces.reader_enabled", lambda: state["on"])
    monkeypatch.setattr("src.repositories.artifact_pages_repo", lambda: _Pages())
    reader_state["service"].html = DOC.encode()
    return state


def _run(data: bytes, resolve, size: int = 7) -> bytes:
    chunks = [data[i : i + size] for i in range(0, len(data), size)]
    return b"".join(page_links.rewrite_stream(iter(chunks), resolve))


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


def test_builder_marks_only_valid_targets_and_only_when_asked():
    from src.artifacts.builder import build_from_markdown

    md = f"[a](agnes-page:home) [b](agnes-page:{PAGE}) [c](agnes-page:home?x=1) [d](https://e.com)"
    on = build_from_markdown(md, "T", page_links=True).html
    nonce = re.search(r'<meta name="agnes-page-links" content="([0-9a-f]{16})">', on).group(1)
    assert on.index("agnes-page-links") < on.index("<title>")
    assert page_links.start_marker("home", nonce) + "a" + page_links.end_marker(nonce) in on
    assert page_links.start_marker(PAGE, nonce) + "b" + page_links.end_marker(nonce) in on
    assert on.count("data-agnes-page") == 2
    assert 'href="https://e.com"' in on
    assert "<span>c</span>" in on and "home?x=1" not in on
    off = build_from_markdown(md, "T").html
    assert "data-agnes-page" not in off and "agnes-page-links" not in off
    assert "agnes-page-links" not in build_from_markdown("plain", "T", page_links=True).html


def test_builder_leaves_authored_html_alone():
    from src.artifacts.builder import build_from_html, build_from_markdown

    raw = '<a href="agnes-page:home">x</a>'
    assert raw in build_from_markdown(raw, "T", page_links=True).html
    assert raw in build_from_html(f"<html><body>{raw}</body></html>", "T").html


def test_stream_resolves_degrades_and_survives_any_chunking():
    resolve = {"home": "https://r/p/s", PAGE: "https://r/p/s/pages/" + PAGE}.get
    out = _run(DOC.encode(), resolve, size=1).decode()
    assert '<a href="https://r/p/s">Home</a>' in out
    assert f'<a href="https://r/p/s/pages/{PAGE}">Live</a>' in out
    assert "<span>Gone <b>page</b></span>" in out
    assert "data-agnes-page" not in out and "<!--/agnes-page" not in out
    assert "[x](agnes-page:home)" in out
    assert '<a href="agnes-page:home">authored</a>' in out
    assert _run(DOC.encode(), resolve, size=1000) == _run(DOC.encode(), resolve, size=3)


def test_a_document_without_markers_is_identical_and_streamed():
    data = b"<p>" + b"x &amp; <b>y</b> " * 200_000 + b"</p>"
    chunks = [data[i : i + 65536] for i in range(0, len(data), 65536)]
    pulled = []

    def source():
        for chunk in chunks:
            pulled.append(1)
            yield chunk

    stream = page_links.rewrite_stream(source(), lambda t: None)
    first = next(stream)
    assert len(pulled) <= 2 and first
    assert first + b"".join(stream) == data


def test_a_stray_end_marker_is_left_alone():
    data = f"{HEAD}a{page_links.end_marker(NONCE)}b".encode()
    assert _run(data, lambda t: None) == data


def test_authored_marker_look_alikes_are_never_rewritten():
    forged = '<a href="agnes-page:home" data-agnes-page="home" data-agnes-n="ffffffffffffffff">x</a><!--/agnes-page:ffffffffffffffff-->'
    script = f"<script>var s = '{forged}';</script>"
    data = f"{HEAD}<body>{script}{_m('home', 'H')}</body>".encode()
    out = _run(data, {"home": "https://r"}.get).decode()
    assert script in out
    assert '<a href="https://r">H</a>' in out


def test_a_document_without_the_head_meta_is_never_touched():
    html_artifact = f"<html><body>{page_links.start_marker('home', NONCE)}x{page_links.end_marker(NONCE)}</body></html>"
    assert _run(html_artifact.encode(), {"home": "https://r"}.get) == html_artifact.encode()


def test_a_marker_like_string_inside_an_attribute_does_not_break_pairing():
    label = '<img alt="</a><!--/agnes-page-->" src="x">label'
    data = f"{HEAD}<p>{_m('home', label)}</p>".encode()
    out = _run(data, lambda t: None).decode()
    assert out.endswith("<span>" + label + "</span></p>")


def test_the_link_title_survives_escaped():
    title = 'a "q" <b>'
    data = f"{HEAD}{_m('home', 'H', title)}{_m(PAGE, 'P', 'tip')}".encode()
    out = _run(data, {"home": "https://r"}.get).decode()
    assert '<a href="https://r" title="a &quot;q&quot; &lt;b&gt;">H</a>' in out
    assert '<span title="tip">P</span>' in out


def test_head_resolves_live_targets_and_degrades_the_rest_to_text(reader_client, linked):
    body = reader_client.get(f"/p/{SHARE}").text
    assert f'href="{_fx.BASE_URL}/p/{SHARE}"' in body
    assert f'href="{_fx.BASE_URL}/p/{SHARE}/pages/{PAGE}"' in body
    for hidden in (TRASHED, FOREIGN, DRAFT):
        assert hidden not in body
    assert "Gone <b>page</b>" in body and "Other" in body and "Draft" in body
    assert "data-agnes-page" not in body and "<!--/agnes-page-->" not in body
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


def test_page_reader_off_turns_page_links_to_text_but_home_resolves(reader_client, linked):
    linked["on"] = False
    body = reader_client.get(f"/p/{SHARE}").text
    assert f'href="{_fx.BASE_URL}/p/{SHARE}"' in body
    assert "/pages/" not in body
    assert "<span>Live</span>" in body


def test_raw_stays_verbatim(reader_client, linked):
    assert reader_client.get(f"/p/{SHARE}/raw").text == DOC
    assert reader_client.get(f"/p/{SHARE}/v/1?raw=1").text == DOC


def test_old_stored_html_without_markers_is_delivered_unchanged(reader_client, reader_state, linked):
    old = '<a href="agnes-page:home">x</a><p>plain</p>'
    reader_state["service"].html = f"<html><body>{old}</body></html>".encode()
    assert old in reader_client.get(f"/p/{SHARE}").text


def test_a_draft_only_target_is_plain_text_in_the_resolver(linked):
    resolver = page_links.PageLinkResolver(
        {"id": "pub_1", "share_id": SHARE, "head_version": 1}, base_url=f"{_fx.BASE_URL}/p/{SHARE}"
    )
    assert resolver(DRAFT) is None
    assert resolver(PAGE) == f"{_fx.BASE_URL}/p/{SHARE}/pages/{PAGE}"
    assert page_links.PageLinkResolver(None, base_url="https://r")("home") is None


def test_an_html_artifact_with_its_own_meta_and_marker_resolves_its_links(reader_client, reader_state, linked):
    from src.artifacts.builder import build_from_html

    authored = build_from_html(f"<html>{HEAD}<body>{_m('home', 'H')} {_m(TRASHED, 'Gone')}</body></html>", "T").html
    reader_state["service"].html = authored.encode()
    reader_state["repo"].versions[0]["source_type"] = "html"
    for path in (f"/p/{SHARE}", f"/p/{SHARE}/v/1"):
        body = reader_client.get(path).text
        assert f'href="{_fx.BASE_URL}/p/{SHARE}"' in body
        assert "<span>Gone</span>" in body and TRASHED not in body
        assert "data-agnes-n" not in body
    assert reader_client.get(f"/p/{SHARE}/raw").text == authored


def test_an_html_artifact_without_the_meta_is_served_as_published(reader_client, reader_state, linked):
    link = f'<a href="agnes-page:home" data-agnes-page="home" data-agnes-n="{NONCE}">H</a><!--/agnes-page:{NONCE}-->'
    reader_state["service"].html = f"<html><body>{link}</body></html>".encode()
    reader_state["repo"].versions[0]["source_type"] = "html"
    assert link in reader_client.get(f"/p/{SHARE}").text


def test_a_long_title_is_shortened_not_dropped():
    marker = page_links.start_marker("home", NONCE, "x" * 500)
    assert 'title="' + "x" * 199 + "\u2026" + '"' in marker


def test_multibyte_titles_across_a_chunk_boundary_still_resolve():
    title = "\U0001f600" * 400
    block = _m("home", "H", title).encode()
    boundary = 256 * 1024
    for shift in (1, 50, len(block) // 2, len(block) - 1):
        lead = HEAD.encode() + b"a" * (boundary - len(HEAD) - shift)
        data = lead + block + b"tail"
        chunks = [data[i : i + boundary] for i in range(0, len(data), boundary)]
        out = b"".join(page_links.rewrite_stream(iter(chunks), {"home": "https://r"}.get))
        assert b'<a href="https://r" title="' in out and b"</a>tail" in out
        assert b"data-agnes" not in out


def test_buffering_stops_once_the_head_meta_is_seen():
    pulled = []

    def source():
        for chunk in (f"<html>{HEAD}<body>".encode() + b"x" * 5000, b"x", b"y"):
            pulled.append(chunk)
            yield chunk

    stream = page_links.rewrite_stream(source(), lambda t: None)
    next(stream)
    assert len(pulled) == 1


def test_extraction_follows_the_builder_parser_not_the_text():
    md = (
        f"[a](agnes-page:{PAGE}) [h](agnes-page:home) [again](agnes-page:{PAGE})\n\n"
        f"[ref][r] and [bad](agnes-page:homex) and [q](agnes-page:home?x=1) and `[c](agnes-page:{TRASHED})`\n\n"
        f"```\n[f](agnes-page:{FOREIGN})\n```\n\n"
        f"agnes-page:{DRAFT} plain\n\n[r]: agnes-page:{TRASHED}\n\n[unused]: agnes-page:{DRAFT}\n"
    )
    assert page_links.extract_targets(md) == [PAGE, "home", TRASHED]
    assert page_links.extract_targets("") == []


def test_extraction_follows_the_math_mode_of_the_builder():
    md = "$[x](agnes-page:home)$ and [y](agnes-page:" + PAGE + ")"
    assert page_links.extract_targets(md, math=True) == [PAGE]
    assert page_links.extract_targets(md, math=False) == ["home", PAGE]


@pytest.mark.parametrize("on", [True, False])
def test_extraction_uses_the_editor_switch_when_math_is_not_given(monkeypatch, on):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name, **kw: on if name == "artifact_web_editor" else real(name, **kw)
    )
    md = "$[x](agnes-page:home)$ and [y](agnes-page:" + PAGE + ")"
    assert page_links.extract_targets(md) == ([PAGE] if on else ["home", PAGE])


def _dest(mapping):
    return lambda target: mapping.get(target)


def test_rewrite_markdown_touches_only_real_destinations():
    source = (
        "[a](agnes-page:home) [b][r] [c](agnes-page:%s \"T\")\n\n"
        "`[x](agnes-page:home)` and agnes-page:home in text\n\n"
        "    [y](agnes-page:home)\n\n"
        "```\n[z](agnes-page:home)\n```\n\n"
        "[r]: agnes-page:%s\n"
    ) % (PAGE, PAGE)
    out = page_links.rewrite_markdown(source, _dest({"home": "Home.md", PAGE: "My%20Page.md"}), math=False)
    assert "[a](Home.md) [b][r] [c](My%20Page.md \"T\")" in out.text
    assert "`[x](agnes-page:home)` and agnes-page:home in text" in out.text
    assert "    [y](agnes-page:home)" in out.text and "```\n[z](agnes-page:home)\n```" in out.text
    assert "[r]: My%20Page.md\n" in out.text and out.rewritten == sorted(["home", PAGE]) and out.left == []


def test_rewrite_markdown_leaves_math_and_unresolved_targets_alone():
    source = f"$[m](agnes-page:home)$ and [k](agnes-page:{PAGE}) and [u](agnes-page:{TRASHED})\n"
    out = page_links.rewrite_markdown(source, _dest({PAGE: "k.md"}), math=True)
    assert out.text == f"$[m](agnes-page:home)$ and [k](k.md) and [u](agnes-page:{TRASHED})\n"
    assert out.rewritten == [PAGE] and out.left == [TRASHED]
    same = page_links.rewrite_markdown(source, _dest({}), math=True)
    assert same.text == source and same.left == sorted([PAGE, TRASHED])


def test_rewrite_markdown_rewrites_canonical_forms_and_lists_the_rest():
    source = (
        "<agnes-page:home> [x](agnes-page\\:home) [y](agnes-page&#58;home) [z](agnes-page:home)\n\n"
        "[w][r] [v][s]\n\n[r]: <agnes-page:home>\n[s]: agnes-page:home\n"
    )
    out = page_links.rewrite_markdown(source, _dest({"home": "Home.md"}), math=False)
    assert out.text == (
        "[Home.md](Home.md) [x](agnes-page\\:home) [y](agnes-page&#58;home) [z](Home.md)\n\n"
        "[w][r] [v][s]\n\n[r]: <Home.md>\n[s]: Home.md\n"
    )
    assert out.rewritten == ["home"] and out.left == ["home"]


def test_rewrite_markdown_strips_unresolved_canonical_links_on_request():
    source = (
        f"see [gone *page*](agnes-page:{TRASHED} \"t\") and <agnes-page:home> and [ok](agnes-page:{PAGE}) "
        "and [x][r]\n\n[r]: agnes-page:home\n"
    )
    out = page_links.rewrite_markdown(source, _dest({PAGE: "ok.md"}), math=False, strip_unresolved=True)
    assert out.text == (
        "see gone *page* and agnes-page:home and [ok](ok.md) and [x][r]\n\n[r]: agnes-page:home\n"
    )
    assert sorted(out.left) == sorted([TRASHED, "home"])


def test_user_text_that_looks_like_a_marker_cannot_break_the_rewrite():
    source = "[x](agnes-page:home) [evil](agnes-page:m9) [evil0](agnes-page:rw-0-0)\n"
    out = page_links.rewrite_markdown(source, _dest({"home": "Home.md"}), math=False)
    assert out.text == "[x](Home.md) [evil](agnes-page:m9) [evil0](agnes-page:rw-0-0)\n"


def test_rewrite_markdown_has_no_link_count_cutoff():
    source = "padding words " * 7000 + "\n\n" + "[x](agnes-page:home)\n" * 500 + "\n\n`[x](agnes-page:home)`"
    out = page_links.rewrite_markdown(source, _dest({"home": "Home.md"}), math=False)
    assert out.text.count("[x](Home.md)") == 500 and out.text.endswith("`[x](agnes-page:home)`")


def test_a_long_backslash_run_is_rewritten_without_error():
    source = "[" + "\\" * 10000 + "](agnes-page:home)\n"
    assert page_links.rewrite_markdown(source, _dest({}), math=False, strip_unresolved=True).text


def test_an_autolink_inside_parentheses_is_rewritten_and_stripped():
    source = "See (<agnes-page:home>) and [x](<agnes-page:home>).\n"
    out = page_links.rewrite_markdown(source, _dest({"home": "Home.md"}), math=False)
    assert out.text == "See ([Home.md](Home.md)) and [x](<agnes-page:home>).\n" and out.left == ["home"]
    plain = page_links.rewrite_markdown("See (<agnes-page:home>).\n", _dest({}), math=False, strip_unresolved=True)
    assert plain.text == "See (agnes-page:home).\n"



def test_reader_rewriting_stops_exactly_over_the_size_limit(monkeypatch):
    import app.instance_config as config

    text = "[x](agnes-page:home)\n"
    real = config.artifacts_limits
    monkeypatch.setattr(config, "artifacts_limits", lambda: {**real(), "max_link_rewrite_bytes": len(text.encode())})
    monkeypatch.setattr("app.artifacts.knowledge.enabled", lambda: True)

    class Service:
        def reader_urls(self, artifact):
            return {"url": "https://r.example/p/s"}

    artifact = {"id": "pub_1", "share_id": "s", "head_version": 1}
    assert page_links.rewrite_for_reader(text, artifact, Service()) == "[x](https://r.example/p/s)\n"
    assert page_links.rewrite_for_reader(text + " ", artifact, Service()) == text + " "


def test_url_resolution_uses_the_supplied_page_repository(monkeypatch):
    monkeypatch.setattr("src.artifacts.spaces.reader_enabled", lambda: True)

    def boom():
        raise AssertionError("the global page repository must not be used")

    monkeypatch.setattr("src.repositories.artifact_pages_repo", boom)
    resolver = page_links.PageLinkResolver(
        {"id": "pub_1", "share_id": "s", "head_version": 1}, base_url="https://r.example/p/s", repo=_Pages()
    )
    assert resolver(PAGE) == f"https://r.example/p/s/pages/{PAGE}"
    assert resolver(TRASHED) is None


def test_decisions_tied_on_every_visible_field_render_the_same_in_any_input_order():
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from src.artifacts.transfer_projection import render_decisions

    def decision(identifier, revision):
        return SimpleNamespace(
            id=identifier,
            title="Same",
            statement="Same",
            rationale="",
            outcome="accepted",
            decided_by_name="CEO",
            decided_at=datetime(2026, 11, 3, tzinfo=UTC),
            target=SimpleNamespace(page_id="home", revision=revision),
            supersedes=None,
            source_thread_ids=[],
        )

    first, second = decision("ad_a", 1), decision("ad_b", 2)
    render = lambda rows: render_decisions(pages={"home": "Home"}, decisions=rows, comments=[], link=None)
    assert render([first, second]) == render([second, first])


def test_a_report_over_the_file_limit_is_left_out_and_named_in_the_readme():
    from types import SimpleNamespace

    from src.artifacts.transfer_export import _Projector

    writer = SimpleNamespace(max_file_bytes=4, add_bytes=None)
    projector = _Projector(SimpleNamespace(writer=writer), rewrite=False)
    projector._report("Comments.md", "comments", b"12345", "lists comments")
    assert projector.entries == []
    assert projector.extras[0][0] == "Comments.md" and "too large" in projector.extras[0][1]


def test_an_unpublished_page_counts_as_known():
    from types import SimpleNamespace

    from src.artifacts.transfer_export import _Projector

    projector = _Projector(SimpleNamespace(writer=None), rewrite=True)
    projector.plan("ap_draft", "Draft", None, trashed=False, targets=["ap_draft"])
    assert projector.unpublished == {"ap_draft"}


def test_page_markdown_over_the_rewrite_limit_is_not_read_ahead_or_rewritten():
    from app.api.artifacts_reader import _rewrite_within

    read: list[bytes] = []

    def chunks():
        for chunk in (b"aa", b"bb", b"cc", b"dd"):
            read.append(chunk)
            yield chunk

    stream = _rewrite_within(chunks(), 3, lambda text: "rewritten")
    assert read == [b"aa", b"bb"]
    assert b"".join(stream) == b"aabbccdd"


def test_page_markdown_under_the_rewrite_limit_is_rewritten_and_invalid_utf8_passes_through():
    from app.api.artifacts_reader import _rewrite_within

    assert b"".join(_rewrite_within(iter([b"aa"]), 3, lambda text: "rewritten")) == b"rewritten"
    assert b"".join(_rewrite_within(iter([b"\xff"]), 3, lambda text: "rewritten")) == b"\xff"


def test_a_download_cancelled_while_queued_closes_its_store_iterator(monkeypatch):
    import asyncio

    from app.api import artifacts_reader as reader

    closed: list[bool] = []

    class Store:
        def __iter__(self):
            return self

        def __next__(self):
            raise StopIteration

        def close(self):
            closed.append(True)

    async def scenario():
        semaphore = asyncio.Semaphore(1)
        await semaphore.acquire()
        monkeypatch.setattr(reader, "_stream_semaphore", lambda: semaphore)
        task = asyncio.ensure_future(reader._bounded(Store()).__anext__())
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        semaphore.release()
        assert semaphore.locked() is False

    asyncio.run(scenario())
    assert closed == [True]
