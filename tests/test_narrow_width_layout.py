from __future__ import annotations

import os
from urllib.parse import urlsplit

import pytest

try:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PlaywrightError = Exception
    sync_playwright = None
    PLAYWRIGHT_AVAILABLE = False

ORIGIN = "http://testserver"
TABLET = {"width": 768, "height": 1024}


def _no_browser(reason: str) -> None:
    if os.environ.get("AGNES_REQUIRE_BROWSER"):
        pytest.fail(f"{reason} (AGNES_REQUIRE_BROWSER is set)")
    pytest.skip(reason)


@pytest.fixture(scope="module")
def browser():
    if not PLAYWRIGHT_AVAILABLE:
        _no_browser("playwright not installed")
    pw = sync_playwright().start()
    try:
        launched = pw.chromium.launch(
            executable_path=os.environ.get("AGNES_E2E_UI_CHROMIUM") or None,
            args=["--no-sandbox"],
        )
    except PlaywrightError as exc:
        pw.stop()
        _no_browser(f"chromium not available: {exc}")
    yield launched
    launched.close()
    pw.stop()


@pytest.fixture
def open_page(browser, seeded_app):
    client = seeded_app["client"]
    contexts = []

    def open_at(path: str, viewport: dict, token: str | None, **context_options):
        context = browser.new_context(viewport=viewport, **context_options)
        contexts.append(context)

        def serve(route):
            request = route.request
            parts = urlsplit(request.url)
            if f"{parts.scheme}://{parts.netloc}" != ORIGIN:
                route.abort()
                return
            headers = {"Accept": request.headers.get("accept", "*/*")}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            target = parts.path + (f"?{parts.query}" if parts.query else "")
            response = client.request(
                request.method,
                target,
                headers=headers,
                content=request.post_data_buffer,
                follow_redirects=False,
            )
            skipped = {"content-length", "content-encoding", "transfer-encoding"}
            route.fulfill(
                status=response.status_code,
                headers={k: v for k, v in response.headers.items() if k.lower() not in skipped},
                body=response.content,
            )

        context.route("**/*", serve)
        page = context.new_page()
        page.goto(ORIGIN + path)
        return page

    yield open_at
    for context in contexts:
        context.close()


_STICKY_PROBE = """(selector) => {
    const bar = document.querySelector('nav.rail').getBoundingClientRect();
    const pinned = document.querySelector(selector).getBoundingClientRect();
    return {
        barBottom: bar.bottom,
        pinnedTop: pinned.top,
        offset: parseFloat(getComputedStyle(document.body).getPropertyValue('--app-header-height')),
    };
}"""


def test_how_it_works_contents_bar_pins_below_the_tablet_top_bar(open_page, seeded_app):
    page = open_page("/how-it-works", TABLET, seeded_app["analyst_token"])
    page.wait_for_selector(".hiw-toc")
    page.evaluate("window.scrollTo(0, 1500)")
    page.wait_for_function("window.scrollY > 0")

    probe = page.evaluate(_STICKY_PROBE, ".hiw-toc")
    assert probe["barBottom"] > 40
    assert probe["offset"] == pytest.approx(probe["barBottom"], abs=0.5)
    assert probe["pinnedTop"] == pytest.approx(probe["barBottom"], abs=0.5)


def test_top_bar_offset_survives_the_tablet_menu_and_clears_on_desktop(open_page, seeded_app):
    page = open_page("/how-it-works", TABLET, seeded_app["analyst_token"])
    page.wait_for_selector(".hiw-toc")
    closed = page.evaluate(_STICKY_PROBE, ".hiw-toc")["offset"]

    page.click("#rail-collapse-toggle")
    page.wait_for_selector("nav.rail.is-nav-open")
    assert page.evaluate(_STICKY_PROBE, ".hiw-toc")["offset"] == pytest.approx(closed, abs=0.5)

    page.keyboard.press("Escape")
    page.wait_for_selector("nav.rail:not(.is-nav-open)")
    assert page.evaluate(_STICKY_PROBE, ".hiw-toc")["offset"] == pytest.approx(closed, abs=0.5)

    page.set_viewport_size({"width": 1440, "height": 900})
    page.wait_for_function("getComputedStyle(document.querySelector('nav.rail')).position === 'fixed'")
    page.wait_for_function("!document.documentElement.style.getPropertyValue('--rail-bar-h')")
    assert page.evaluate(_STICKY_PROBE, ".hiw-toc")["offset"] == 0


def test_view_as_banner_is_cleared_too(open_page, seeded_app):
    client = seeded_app["client"]
    client.cookies.set("access_token", seeded_app["admin_token"])
    try:
        assert client.get("/admin/access").status_code == 200
        entered = client.post(
            "/admin/view-as",
            data={"user_id": "analyst1", "csrf_token": client.cookies.get("web_csrf"), "next": "/how-it-works"},
            follow_redirects=False,
        )
        assert entered.status_code in (302, 303), entered.text

        page = open_page("/how-it-works", TABLET, None)
        page.wait_for_selector(".view-as-banner")
        page.wait_for_selector(".hiw-toc")
        page.evaluate("window.scrollTo(0, 1500)")
        page.wait_for_function("window.scrollY > 0")

        probe = page.evaluate(_STICKY_PROBE, ".hiw-toc")
        assert probe["barBottom"] > 45 + 40
        assert probe["offset"] == pytest.approx(probe["barBottom"], abs=0.5)
        assert probe["pinnedTop"] == pytest.approx(probe["barBottom"], abs=0.5)
    finally:
        client.post("/admin/view-as/exit", data={"csrf_token": client.cookies.get("web_csrf") or ""})
        client.cookies.clear()
