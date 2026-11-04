from __future__ import annotations

import base64

from src.artifacts.media_scan import Refused, inspect, scan_html, scan_markdown, splice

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
    assert dict(scan.skipped) == {"link_target": 1}
    out = _converted(html, scan.spans)
    assert out.count(MARK) == 4 and out.count(URI) == 5
    assert out == html.replace(f'<img alt="a" src="{URI}">', f'<img alt="a" src="{MARK}">', 1).replace(
        f"poster='{URI}' src=\"{URI}\"", f"poster='{MARK}' src=\"{MARK}\"", 1
    ).replace(f"<source src={URI}>", f"<source src={MARK}>", 1)


def test_duplicate_attributes_and_broken_markup_are_skipped_not_guessed():
    duplicate = scan_html(f'<img src="{URI}" src="{URI}">')
    broken = scan_html(f'<img src="{URI}" "oops"><img src="{URI}">')

    assert duplicate.spans == [] and dict(duplicate.skipped) == {"duplicate_attribute": 2}
    assert broken.spans == [] and dict(broken.skipped) == {"malformed_markup": 1}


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
    assert dict(scan.skipped) == {"reference_definition": 1}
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
