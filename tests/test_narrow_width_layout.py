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
