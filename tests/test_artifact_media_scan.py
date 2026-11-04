from __future__ import annotations

import base64

import pytest

from src.artifacts.media_scan import (
    NotConvertible,
    Refused,
    TooManyMedia,
    inspect,
    scan_html,
    scan_markdown,
    splice,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40
URI = "data:image/png;base64," + base64.b64encode(PNG).decode()
MARK = "agnes-asset:" + "a" * 64


def _converted(text: str, spans) -> str:
    return splice(text, [(span.start, span.end, MARK) for span in spans])


def test_only_media_positions_are_selected_and_every_other_byte_is_kept():
    html = (
        f'<p>keep</p><img alt="a" src="{URI}">\n<!-- <img src="{URI}"> -->'
        f"<script>var s = \"<img src='{URI}'>\";</script><style>.a{{background:url({URI})}}</style>"
        f'<textarea><img src="{URI}"></textarea><a href="{URI}">x</a>'
        f"<video poster='{URI}' src=\"{URI}\"></video><source src={URI}>"
    )

    scan = scan_html(html)

    assert [span.position for span in scan.spans] == ["img/src", "video/poster", "video/src", "source/src"]
    assert dict(scan.skipped) == {"link_target": 1, "comment": 1, "raw_text": 3}
    out = _converted(html, scan.spans)
    assert out.count(MARK) == 4 and out.count(URI) == 5
    assert out == html.replace(f'<img alt="a" src="{URI}">', f'<img alt="a" src="{MARK}">', 1).replace(
        f"poster='{URI}' src=\"{URI}\"", f"poster='{MARK}' src=\"{MARK}\"", 1
    ).replace(f"<source src={URI}>", f"<source src={MARK}>", 1)


def test_duplicate_attributes_are_skipped_and_uncertain_markup_makes_the_page_not_convertible():
    duplicate = scan_html(f'<img src="{URI}" src="{URI}">')
    assert duplicate.spans == [] and dict(duplicate.skipped) == {"duplicate_attribute": 2}

    uncertain = [
        f'<img src="{URI}"><img "oops"><img src="{URI}">',
        f'<img alt="x"src="{URI}">',
        f'<img bad=a"b src="{URI}">',
        f'<img src="{URI}',
        f'<script><!--<script></script><img src="{URI}">--></script>',
        f'<plaintext><img src="{URI}">',
        f'<noscript><img src="{URI}"></noscript>',
        f'<svg><p><img src="{URI}"></p></svg>',
        f'<!--<img src="{URI}">',
        f'<![CDATA[<img src="{URI}">]]>',
        f'<?php echo 1 ?><img src="{URI}">',
    ]
    quoted = scan_html(f'</div title="><img src=\'{URI}\'>"><img src="{URI}">')
    assert len(quoted.spans) == 1
    for page in uncertain:
        with pytest.raises(NotConvertible):
            scan_html(page)


def test_comments_close_on_either_ending_and_svg_content_is_tracked():
    bang = scan_html(f'<!-- <img src="{URI}"> --!><img src="{URI}">')
    foreign = scan_html(f'<svg><path d="M0"/><g><![CDATA[<img src="{URI}">]]></g></svg><img src="{URI}">')

    assert len(bang.spans) == 1 and dict(bang.skipped) == {"comment": 1}
    assert len(foreign.spans) == 1 and dict(foreign.skipped) == {"raw_text": 1}


def test_markdown_inline_html_is_scanned_and_raw_text_elements_hide_images():
    inline = f'hello <img src="{URI}"> world\n'
    hidden = f"x <script>![a]({URI})</script> and ![b]({URI})\n"
    open_ended = f"x <style>text ![a]({URI})\n"

    found = scan_markdown(inline)
    assert [span.position for span in found.spans] == ["img/src"]
    assert _converted(inline, found.spans) == f'hello <img src="{MARK}"> world\n'
    shadowed = scan_markdown(hidden)
    assert shadowed.spans == [] and shadowed.skipped["raw_text"] == 2
    with pytest.raises(NotConvertible):
        scan_markdown(open_ended)


def test_raw_text_media_tags_link_destinations_and_raw_text_are_excluded_and_counted():
    for tag in ("script", "textarea"):
        found = scan_markdown(f'hello <{tag}><img src="{URI}"></{tag}>\n')
        assert found.spans == [] and found.skipped["raw_text"] == 1
    link = scan_markdown(f"[link]({URI})\n")
    assert link.spans == [] and link.skipped["link_target"] == 1
    anchor = scan_markdown(f'hello <script><a href="{URI}"></a></script>\n')
    assert anchor.spans == [] and anchor.skipped["raw_text"] == 1
    comment = scan_markdown(f"hello <script><!-- {URI} --></script>\n")
    assert comment.spans == [] and comment.skipped["raw_text"] == 1
    quoted = scan_markdown(f'hello <script>"{URI}"</script>\n')
    assert quoted.spans == [] and quoted.skipped["raw_text"] == 1


def test_unclosed_image_starts_do_not_blow_up_and_the_media_cap_is_checked_while_scanning():
    flood = "![a " * 40000 + f"![x]({URI})"
    assert len(scan_markdown(flood).spans) <= 1
    with pytest.raises(TooManyMedia):
        scan_html(f'<img src="{URI}">' * 5, limit=3)
    with pytest.raises(TooManyMedia):
        scan_markdown(f"![a]({URI})\n\n" * 5, limit=3)


def test_markdown_images_are_selected_but_code_links_and_shared_definitions_are_not():
    text = (
        f"![a]({URI})\n\n"
        f'![b](<{URI}> "title")\n\n'
        f"```\n![fenced]({URI}-x)\n```\n\n"
        f"`![span]({URI}-y)`\n\n"
        f"[link]({URI})\n\n"
        f"[shared]: {URI}\n\n"
        f'<div><img src="{URI}"></div>\n'
    )

    scan = scan_markdown(text)

    assert [span.position for span in scan.spans] == ["markdown/image", "markdown/image", "img/src"]
    assert dict(scan.skipped) == {"reference_definition": 1, "code": 2, "link_target": 1}
    out = _converted(text, scan.spans)
    assert out.count(MARK) == 3
    assert f"![fenced]({URI}-x)" in out and f"`![span]({URI}-y)`" in out and f"[link]({URI})" in out


def test_only_the_closed_allowlist_of_decoded_types_is_accepted():
    svg = scan_html('<img src="data:image/svg+xml;base64,' + base64.b64encode(b"<svg/>").decode() + '">').spans[0]
    video_in_img = base64.b64encode(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 40).decode()
    mismatch = scan_html(f'<img src="data:video/mp4;base64,{video_in_img}">').spans[0]
    plain = scan_html('<img src="data:image/png,not-base64">').spans[0]
    broken = scan_html('<img src="data:image/png;base64,@@@@">').spans[0]
    good = scan_html(f'<img src="{URI}">').spans[0]

    assert inspect(svg, 10**6) == Refused("unsupported_type")
    assert inspect(mismatch, 10**6) == Refused("type_mismatch")
    assert inspect(plain, 10**6) == Refused("not_base64")
    assert inspect(broken, 10**6) == Refused("invalid_base64")
    assert inspect(good, 10) == Refused("too_large")
    assert inspect(good, 10**6).media_type == "image/png"
