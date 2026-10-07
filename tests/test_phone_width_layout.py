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
PHONE = {"width": 375, "height": 812}
TABLET = {"width": 768, "height": 1024}

LONG_WORDS_NAME = "Quarterly Revenue Reconciliation And Forecasting Assistant For Every Region Of The Whole World"
LONG_TOKEN_NAME = "Supercalifragilisticexpialidocious_Reconciliation_Assistant_With_An_Unbreakable_Name_0123456789"
LONG_URL_NAME = "https://example.com/" + "a" * 180

_SCROLL_OVERFLOW = "document.documentElement.scrollWidth - window.innerWidth"


@pytest.fixture(scope="module")
def browser():
    if not PLAYWRIGHT_AVAILABLE:
        pytest.skip("playwright not installed")
    pw = sync_playwright().start()
    try:
        launched = pw.chromium.launch(
            executable_path=os.environ.get("AGNES_E2E_UI_CHROMIUM") or None,
            args=["--no-sandbox"],
        )
    except PlaywrightError as exc:
        pw.stop()
        pytest.skip(f"chromium not available: {exc}")
    yield launched
    launched.close()
    pw.stop()


@pytest.fixture
def open_page(browser, seeded_app):
    client = seeded_app["client"]
    contexts = []

    def open_at(path: str, viewport: dict, token: str | None):
        context = browser.new_context(viewport=viewport)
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


def _create_agent(client, token: str, name: str) -> str:
    response = client.post(
        "/api/v1/agents",
        json={"name": name, "role": "R" * 200, "description": "D" * 200},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.mark.parametrize("viewport", [PHONE, TABLET], ids=["375", "768"])
def test_library_table_scrolls_inside_its_wrapper(open_page, seeded_app, viewport):
    client = seeded_app["client"]
    token = seeded_app["analyst_token"]
    created = client.post(
        "/api/collections", json={"name": "Phone width"}, headers={"Authorization": f"Bearer {token}"}
    )
    assert created.status_code == 201, created.text

    page = open_page("/library", viewport, token)
    page.wait_for_selector(".lib-table")
    page.wait_for_load_state("networkidle")

    assert page.evaluate(_SCROLL_OVERFLOW) <= 0
    wrapper = page.evaluate(
        """() => {
            const wrap = document.querySelector('.lib-tablewrap');
            return {scrolls: wrap.scrollWidth > wrap.clientWidth, overflowX: getComputedStyle(wrap).overflowX};
        }"""
    )
    assert wrapper == {"scrolls": True, "overflowX": "auto"}


def test_admin_activity_kpi_cards_wrap_inside_the_viewport(open_page, seeded_app):
    page = open_page("/admin/activity", PHONE, seeded_app["admin_token"])
    page.wait_for_function("document.getElementById('kpi-events').textContent.trim() !== '—'")

    assert page.evaluate(_SCROLL_OVERFLOW) <= 0
    rects = page.evaluate(
        """() => [...document.querySelectorAll('.obs-kpi')].map(card => {
            const box = card.getBoundingClientRect();
            return {left: box.left, right: box.right, top: box.top};
        })"""
    )
    assert len(rects) == 4
    assert all(r["right"] <= PHONE["width"] for r in rects)
    assert len({round(r["top"]) for r in rects}) >= 2


@pytest.mark.parametrize("dismiss_tour", [False, True], ids=["tour-open", "tour-dismissed"])
def test_agents_long_names_stay_inside_their_cards(open_page, seeded_app, dismiss_tour):
    client = seeded_app["client"]
    token = seeded_app["analyst_token"]
    for name in (LONG_WORDS_NAME, LONG_TOKEN_NAME, LONG_URL_NAME):
        _create_agent(client, token, name)

    page = open_page("/agents", PHONE, token)
    page.wait_for_selector(".ag-card h3")
    if dismiss_tour:
        page.get_by_text("Got it").click()
        page.wait_for_selector(".tour-popover", state="detached")

    assert page.evaluate(_SCROLL_OVERFLOW) <= 0
    spill = page.evaluate(
        """() => [...document.querySelectorAll('.ag-card')]
            .filter(card => card.querySelector('h3').getBoundingClientRect().right > card.getBoundingClientRect().right)
            .length"""
    )
    assert spill == 0


def test_agent_builder_header_and_section_summary_fit_the_phone(open_page, seeded_app):
    client = seeded_app["client"]
    token = seeded_app["analyst_token"]
    agent_id = _create_agent(client, token, LONG_URL_NAME)

    page = open_page(f"/agents?open={agent_id}", PHONE, token)
    page.wait_for_function(
        "(document.querySelector('[data-sec=\"identity\"] .ag-sec-sum') || {textContent: ''}).textContent.length > 40"
    )

    assert page.evaluate(_SCROLL_OVERFLOW) <= 0
    overflowing = page.evaluate(
        """() => {
            const out = [];
            const head = document.querySelector('.ag-build-head');
            const headStyle = getComputedStyle(head);
            const headEdge = head.getBoundingClientRect().right - parseFloat(headStyle.paddingRight);
            const actions = document.querySelector('.ag-build-actions').getBoundingClientRect();
            if (actions.right > headEdge + 0.5) out.push('ag-build-actions');
            document.querySelectorAll('.ag-sec-head').forEach(sectionHead => {
                const edge = sectionHead.getBoundingClientRect().right;
                sectionHead.querySelectorAll(':scope > *').forEach(child => {
                    if (child.getBoundingClientRect().right > edge + 0.5) out.push(child.className);
                });
            });
            return out;
        }"""
    )
    assert overflowing == []


def test_login_form_comes_first_and_footer_does_not_cover_it(open_page):
    page = open_page("/login", PHONE, None)
    page.wait_for_selector(".login-card h2")

    assert page.evaluate(_SCROLL_OVERFLOW) <= 0
    layout = page.evaluate(
        """() => {
            const top = selector => document.querySelector(selector).getBoundingClientRect().top;
            return {
                headingTop: top('.login-card h2'),
                cardsTop: top('.feature-cards'),
                badgePosition: getComputedStyle(document.querySelector('.version-badge')).position,
                privacyPosition: getComputedStyle(document.querySelector('.pre-auth-privacy-link')).position,
            };
        }"""
    )
    assert layout["headingTop"] < layout["cardsTop"]
    assert layout["headingTop"] < PHONE["height"] / 2
    assert layout["badgePosition"] == "static"
    assert layout["privacyPosition"] == "static"


def test_login_keeps_the_fixed_footer_on_a_desktop_viewport(open_page):
    page = open_page("/login", {"width": 1440, "height": 900}, None)
    page.wait_for_selector(".login-card h2")

    assert page.evaluate(_SCROLL_OVERFLOW) <= 0
    positions = page.evaluate(
        """() => [
            getComputedStyle(document.querySelector('.version-badge')).position,
            getComputedStyle(document.querySelector('.pre-auth-privacy-link')).position,
        ]"""
    )
    assert positions == ["fixed", "fixed"]


_STICKY_PROBE = """(selector) => {
    const bar = document.querySelector('nav.rail').getBoundingClientRect();
    const pinned = document.querySelector(selector).getBoundingClientRect();
    return {
        barBottom: bar.bottom,
        pinnedTop: pinned.top,
        offset: parseFloat(getComputedStyle(document.body).getPropertyValue('--app-header-height')),
    };
}"""


@pytest.mark.parametrize("viewport", [PHONE, TABLET], ids=["375", "768"])
def test_how_it_works_contents_bar_pins_below_the_top_bar(open_page, seeded_app, viewport):
    page = open_page("/how-it-works", viewport, seeded_app["analyst_token"])
    page.wait_for_selector(".hiw-toc")
    page.evaluate("window.scrollTo(0, 1500)")
    page.wait_for_function("window.scrollY > 0")

    probe = page.evaluate(_STICKY_PROBE, ".hiw-toc")
    assert probe["barBottom"] > 40
    assert probe["offset"] == pytest.approx(probe["barBottom"], abs=0.5)
    assert probe["pinnedTop"] == pytest.approx(probe["barBottom"], abs=0.5)


def test_library_group_band_pins_below_the_phone_top_bar(open_page, seeded_app):
    client = seeded_app["client"]
    token = seeded_app["analyst_token"]
    for n in range(14):
        created = client.post(
            "/api/collections", json={"name": f"Pinned band {n}"}, headers={"Authorization": f"Bearer {token}"}
        )
        assert created.status_code == 201, created.text

    page = open_page("/library", {"width": 375, "height": 500}, token)
    page.wait_for_selector(".lib-band")
    page.wait_for_load_state("networkidle")
    band_top = page.evaluate("document.querySelector('.lib-band').getBoundingClientRect().top + window.scrollY")
    page.evaluate(f"window.scrollTo(0, {band_top} + 200)")
    page.wait_for_function("window.scrollY > 0")

    probe = page.evaluate(_STICKY_PROBE, ".lib-band")
    assert probe["pinnedTop"] == pytest.approx(probe["barBottom"], abs=0.5)
    hints = page.evaluate(
        "[...document.querySelectorAll('.lib-band .fbar-group__hint')].map(h => getComputedStyle(h).display)"
    )
    assert hints and set(hints) == {"none"}


def test_top_bar_offset_survives_the_phone_menu_and_clears_on_desktop(open_page, seeded_app):
    page = open_page("/how-it-works", PHONE, seeded_app["analyst_token"])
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


def test_table_header_stays_at_the_top_of_its_table_under_the_phone_bar(open_page, seeded_app):
    page = open_page("/admin/telemetry", PHONE, seeded_app["admin_token"])
    page.wait_for_selector(".obs-table thead th")
    page.wait_for_load_state("networkidle")

    gap = page.evaluate(
        """() => {
            const table = document.querySelector('.obs-table');
            return table.querySelector('thead th').getBoundingClientRect().top - table.getBoundingClientRect().top;
        }"""
    )
    assert gap <= 1.5
