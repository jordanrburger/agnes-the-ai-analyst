from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.artifacts.headers import GOOGLE_FRAME_SRC, main_origin
from tests.artifacts import reader_fixtures as _fx

HOST = _fx.HOST
artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client
main_client = _fx.main_client

SHARE = "sharE1"
YT = "dQw4w9WgXcQ"
READER_ORIGIN = f"https://{HOST}"
MAIN_ORIGIN = _fx.MAIN_URL
HELPER_SRC = 'src="/_static/embeds.js"'


def _switch(monkeypatch, on: bool) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: on if name == "artifact_embeds" else real(name))


def _frame_src(csp: str) -> str:
    for directive in csp.split(";"):
        directive = directive.strip()
        if directive.startswith("frame-src"):
            return directive
    raise AssertionError("no frame-src in " + csp)


def _tag(body: str) -> str:
    start = body.index(HELPER_SRC)
    return body[body.rindex("<script", 0, start) : body.index("</script>", start)]


MATRIX = [
    ("/p/{s}", "top", ""),
    ("/p/{s}/v/1", "top", ""),
    ("/p/{s}/v/1/embed", "framed", MAIN_ORIGIN),
    ("/p/{s}/review/frame", "framed", READER_ORIGIN),
]


@pytest.mark.parametrize("path", [row[0] for row in MATRIX])
def test_switch_off_leaves_every_route_as_it_was(reader_client, monkeypatch, path):
    _switch(monkeypatch, False)
    response = reader_client.get(path.format(s=SHARE))
    assert response.status_code == 200
    assert _frame_src(response.headers["content-security-policy"]) == "frame-src 'none'"
    assert HELPER_SRC not in response.text
    assert "embeds.js" not in response.text


@pytest.mark.parametrize(("path", "mode", "parent"), MATRIX)
def test_switch_on_static_page_opens_only_the_two_google_paths_and_tags_the_helper(
    reader_client, monkeypatch, path, mode, parent
):
    _switch(monkeypatch, True)
    response = reader_client.get(path.format(s=SHARE))
    assert response.status_code == 200
    csp = response.headers["content-security-policy"]
    assert _frame_src(csp) == GOOGLE_FRAME_SRC
    assert GOOGLE_FRAME_SRC == "frame-src https://docs.google.com/spreadsheets/ https://docs.google.com/document/"
    assert csp.startswith("sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-downloads;")
    assert "allow-same-origin" not in csp and "allow-forms" not in csp
    assert "form-action 'none'" in csp
    assert "frame-src 'none'" not in csp
    tag = _tag(response.text)
    assert f'data-mode="{mode}"' in tag
    assert 'data-google="on"' in tag
    assert f'data-parent-origin="{parent}"' in tag
    assert f'data-player="{READER_ORIGIN}/_embed/play"' in tag


def test_the_embed_route_names_the_main_origin_as_parent_and_stays_frameable_only_by_it(reader_client, monkeypatch):
    _switch(monkeypatch, True)
    response = reader_client.get(f"/p/{SHARE}/v/1/embed")
    csp = response.headers["content-security-policy"]
    assert f"frame-ancestors {main_origin()}" in csp
    assert "connect-src 'none'" in csp
    assert "x-frame-options" not in response.headers


def test_review_frame_keeps_same_origin_framing(reader_client, monkeypatch):
    _switch(monkeypatch, True)
    response = reader_client.get(f"/p/{SHARE}/review/frame")
    assert "frame-ancestors 'self'" in response.headers["content-security-policy"]
    assert response.headers["x-frame-options"] == "SAMEORIGIN"


@pytest.mark.parametrize(("path", "mode", "parent"), MATRIX)
@pytest.mark.parametrize("setting", [{"data_mode": "viewer"}, {"data_mode": "shared"}, {"form_responses": True}])
def test_pages_with_live_data_or_form_responses_never_get_frames(
    reader_client, reader_state, monkeypatch, path, mode, parent, setting
):
    _switch(monkeypatch, True)
    reader_state["artifact"].update(setting)
    response = reader_client.get(path.format(s=SHARE))
    assert response.status_code == 200
    assert _frame_src(response.headers["content-security-policy"]) == "frame-src 'none'"
    tag = _tag(response.text)
    assert 'data-google="off"' in tag
    assert 'data-google="on"' not in tag
    assert 'data-google-off="live-data"' in tag
    assert f'data-mode="{mode}"' in tag


@pytest.mark.parametrize("path", ["/p/{s}/v/1/embed?inert=1", "/p/{s}/v/1/embed?c=&inert=1"])
def test_inert_previews_keep_frames_shut_and_say_so(reader_client, monkeypatch, path):
    _switch(monkeypatch, True)
    response = reader_client.get(path.format(s=SHARE))
    assert response.status_code == 200
    assert _frame_src(response.headers["content-security-policy"]) == "frame-src 'none'"
    tag = _tag(response.text)
    assert 'data-mode="inert"' in tag
    assert 'data-google="off"' in tag
    assert 'data-google-off="preview"' in tag


def test_inert_with_the_switch_off_adds_nothing(reader_client, monkeypatch):
    _switch(monkeypatch, False)
    response = reader_client.get(f"/p/{SHARE}/v/1/embed?inert=1")
    assert HELPER_SRC not in response.text
    assert _frame_src(response.headers["content-security-policy"]) == "frame-src 'none'"


def test_only_inert_one_changes_the_response_and_only_toward_less(reader_client, monkeypatch):
    _switch(monkeypatch, True)
    for value in ("0", "", "true", "yes"):
        response = reader_client.get(f"/p/{SHARE}/v/1/embed?inert={value}")
        assert 'data-mode="framed"' in _tag(response.text), value
        assert _frame_src(response.headers["content-security-policy"]) == GOOGLE_FRAME_SRC


def test_a_switch_toggled_between_two_requests_changes_the_next_response(reader_client, monkeypatch):
    from app import switches

    state = {"on": False}
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: state["on"] if name == "artifact_embeds" else real(name))
    first = reader_client.get(f"/p/{SHARE}")
    assert HELPER_SRC not in first.text
    assert _frame_src(first.headers["content-security-policy"]) == "frame-src 'none'"
    state["on"] = True
    second = reader_client.get(f"/p/{SHARE}")
    assert HELPER_SRC in second.text
    assert _frame_src(second.headers["content-security-policy"]) == GOOGLE_FRAME_SRC
    assert reader_client.get(f"/_embed/play?p=youtube&id={YT}").status_code == 200
    state["on"] = False
    third = reader_client.get(f"/p/{SHARE}")
    assert HELPER_SRC not in third.text
    assert _frame_src(third.headers["content-security-policy"]) == "frame-src 'none'"
    assert reader_client.get(f"/_embed/play?p=youtube&id={YT}").status_code == 404


def test_raw_downloads_never_carry_the_helper_or_frames(reader_client, monkeypatch):
    _switch(monkeypatch, True)
    raw = reader_client.get(f"/p/{SHARE}/raw")
    assert HELPER_SRC not in raw.text
    assert _frame_src(raw.headers["content-security-policy"]) == "frame-src 'none'"
    version_raw = reader_client.get(f"/p/{SHARE}/v/1?raw=1")
    assert HELPER_SRC not in version_raw.text
    assert _frame_src(version_raw.headers["content-security-policy"]) == "frame-src 'none'"


def test_the_helper_does_not_depend_on_the_reader_menu(reader_client, reader_state, monkeypatch):
    _switch(monkeypatch, True)
    reader_state["artifact"]["reader_menu"] = False
    response = reader_client.get(f"/p/{SHARE}")
    assert HELPER_SRC in response.text
    assert "reader-menu.js" not in response.text


@pytest.mark.parametrize("name", ["embeds.js", "review-embed.js"])
def test_the_helper_scripts_are_served_from_the_static_allowlist(reader_client, name):
    response = reader_client.get(f"/_static/{name}")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/javascript")


def test_review_page_loads_the_player_overlay_only_with_the_switch_on(reader_client, monkeypatch):
    _switch(monkeypatch, False)
    assert "review-embed.js" not in reader_client.get(f"/p/{SHARE}/review").text
    _switch(monkeypatch, True)
    response = reader_client.get(f"/p/{SHARE}/review")
    assert '<script src="/_static/review-embed.js"></script>' in response.text
    assert "frame-src" not in response.headers["content-security-policy"]


@pytest.fixture
def preview(reader_client, reader_state, monkeypatch):
    from app.api import artifacts_reader

    row = {"id": "wc_1", "title": "Draft", "artifact_id": None, "page_id": None, "markdown": "# Hi"}
    monkeypatch.setattr(artifacts_reader, "_preview_ticket", lambda code, wc: ({}, {}))
    monkeypatch.setattr(artifacts_reader, "_preview_code_row", lambda redeemed, wc: row)
    monkeypatch.setattr(
        "src.artifacts.page_design.render_page",
        lambda *args, **kwargs: SimpleNamespace(html="<html><body>draft</body></html>"),
    )
    monkeypatch.setattr("src.artifacts.page_links.resolver_for", lambda *args, **kwargs: None)
    monkeypatch.setattr("src.artifacts.page_links.rewrite_text", lambda text, resolver: text)
    service = reader_state["service"]
    monkeypatch.setattr(service, "design_systems", None, raising=False)
    monkeypatch.setattr(service, "check_built_sizes", lambda *args, **kwargs: None, raising=False)
    return row


def test_working_copy_preview_is_part_of_the_matrix(reader_client, preview, monkeypatch):
    _switch(monkeypatch, False)
    off = reader_client.get("/w/wc_1/preview?c=x")
    assert off.status_code == 200
    assert HELPER_SRC not in off.text
    assert _frame_src(off.headers["content-security-policy"]) == "frame-src 'none'"
    _switch(monkeypatch, True)
    on = reader_client.get("/w/wc_1/preview?c=x")
    assert _frame_src(on.headers["content-security-policy"]) == GOOGLE_FRAME_SRC
    tag = _tag(on.text)
    assert 'data-mode="framed"' in tag
    assert f'data-parent-origin="{MAIN_ORIGIN}"' in tag
    assert 'data-google="on"' in tag
    assert f"frame-ancestors {main_origin()}" in on.headers["content-security-policy"]


def test_working_copy_preview_of_a_live_data_artifact_gets_no_frames(reader_client, reader_state, preview, monkeypatch):
    _switch(monkeypatch, True)
    reader_state["artifact"]["data_mode"] = "viewer"
    preview["artifact_id"] = "pub_1"
    response = reader_client.get("/w/wc_1/preview?c=x")
    assert response.status_code == 200
    assert _frame_src(response.headers["content-security-policy"]) == "frame-src 'none'"
    assert 'data-google="off"' in _tag(response.text)


PLAYER_PATH = f"/_embed/play?p=youtube&id={YT}"


def test_player_page_is_a_hardened_wrapper_around_one_provider_frame(reader_client, monkeypatch):
    _switch(monkeypatch, True)
    response = reader_client.get(PLAYER_PATH)
    assert response.status_code == 200
    csp = response.headers["content-security-policy"]
    assert "default-src 'none'" in csp
    assert "frame-src https://www.youtube-nocookie.com;" in csp + ";"
    assert "script-src 'none'" in csp
    assert "form-action 'none'" in csp
    assert "base-uri 'none'" in csp
    assert f"frame-ancestors 'self' {main_origin()}" in csp
    assert "sandbox" not in csp
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-robots-tag"].startswith("noindex")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "x-frame-options" not in response.headers
    policy = response.headers["permissions-policy"]
    assert 'fullscreen=(self "https://www.youtube-nocookie.com")' in policy
    assert 'autoplay=(self "https://www.youtube-nocookie.com")' in policy
    assert "camera=()" in policy and "clipboard-write" not in policy
    body = response.text
    assert f'src="https://www.youtube-nocookie.com/embed/{YT}"' in body
    assert 'allow="autoplay; encrypted-media; picture-in-picture; fullscreen"' in body
    assert "allowfullscreen" in body
    assert 'referrerpolicy="strict-origin-when-cross-origin"' in body
    assert f'href="https://www.youtube.com/watch?v={YT}"' in body
    assert "Open on YouTube" in body
    assert "<script" not in body


@pytest.mark.parametrize(
    ("query", "frame", "allow"),
    [
        (
            "p=vimeo&id=76979871&h=8272103f6e",
            "https://player.vimeo.com/video/76979871?h=8272103f6e",
            "autoplay; fullscreen; picture-in-picture",
        ),
        ("p=loom&id=" + "0123456789abcdef" * 2, "https://www.loom.com/embed/" + "0123456789abcdef" * 2, "fullscreen"),
        (
            "p=figma&id=AbCdEfGhIjKlMnOpQr&k=design&n=1-2",
            "https://embed.figma.com/design/AbCdEfGhIjKlMnOpQr?embed-host=agnes&amp;node-id=1-2",
            "fullscreen",
        ),
    ],
)
def test_player_page_for_each_external_provider(reader_client, monkeypatch, query, frame, allow):
    _switch(monkeypatch, True)
    response = reader_client.get("/_embed/play?" + query)
    assert response.status_code == 200
    assert f'src="{frame}"' in response.text
    assert f'allow="{allow}"' in response.text
    origin = frame.split("/", 3)[0] + "//" + frame.split("/", 3)[2]
    origins = [origin, "https://www.figma.com"] if origin == "https://embed.figma.com" else [origin]
    csp = response.headers["content-security-policy"]
    assert f"frame-src {' '.join(origins)};" in csp + ";"
    allowlist = " ".join(f'"{item}"' for item in origins)
    assert f"fullscreen=(self {allowlist})" in response.headers["permissions-policy"]


@pytest.mark.parametrize(
    "query",
    [
        "p=google_sheets&id=" + "1" * 44,
        "p=google_docs&id=" + "1" * 44,
        "p=nope&id=" + YT,
        "id=" + YT,
        "p=youtube",
        "p=youtube&id=short",
        f"p=youtube&id={YT}&id={YT}",
        f"p=youtube&p=youtube&id={YT}",
        f"p=youtube&id={YT}&extra=1",
        f"p=youtube&id={YT}&src=https://evil.example",
        f"p=youtube&id={YT}%00",
        "p=youtube&id=" + "a" * 600,
        "p=vimeo&id=1&h=ZZZZZZ",
        "p=figma&id=AbCdEfGhIjKlMnOpQr&k=file",
        "",
    ],
)
def test_player_page_rejects_everything_outside_the_registry(reader_client, monkeypatch, query):
    _switch(monkeypatch, True)
    response = reader_client.get("/_embed/play?" + query if query else "/_embed/play")
    assert response.status_code == 404
    assert "iframe" not in response.text


def test_player_page_is_not_found_with_the_switch_off(reader_client, monkeypatch):
    _switch(monkeypatch, False)
    assert reader_client.get(PLAYER_PATH).status_code == 404


def test_player_page_does_not_exist_on_the_main_origin(main_client, monkeypatch):
    _switch(monkeypatch, True)
    assert main_client.get("/_pub/_embed/play?p=youtube&id=" + YT).status_code == 404


def test_player_page_needs_no_credentials_and_sets_no_cookie(reader_client, monkeypatch):
    _switch(monkeypatch, True)
    response = reader_client.get(PLAYER_PATH)
    assert response.status_code == 200
    assert "set-cookie" not in response.headers


def test_player_page_does_not_echo_unknown_input(reader_client, monkeypatch):
    _switch(monkeypatch, True)
    response = reader_client.get(f"/_embed/play?p=youtube&id={YT}&t=%3Cscript%3Ealert(1)%3C/script%3E")
    assert response.status_code == 404
    assert "alert" not in response.text


def test_llms_txt_names_the_embed_markup_only_with_the_switch_on(reader_client, monkeypatch):
    _switch(monkeypatch, False)
    assert "data-agnes-embed" not in reader_client.get("/llms.txt").text
    _switch(monkeypatch, True)
    text = reader_client.get("/llms.txt").text
    assert '<a href="PROVIDER URL" data-agnes-embed>Title</a>' in text
    assert "without form responses" in text
