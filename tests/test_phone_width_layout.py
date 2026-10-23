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

LONG_URL_NAME = "https://example.com/" + "a" * 180

_SCROLL_OVERFLOW = "document.documentElement.scrollWidth - window.innerWidth"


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


def _create_agent(client, token: str, name: str) -> str:
    response = client.post(
        "/api/v1/agents",
        json={"name": name, "role": "R" * 200, "description": "D" * 200},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_agent_builder_header_and_section_summary_fit_the_phone(open_page, seeded_app):
    client = seeded_app["client"]
    token = seeded_app["analyst_token"]
    agent_id = _create_agent(client, token, LONG_URL_NAME)

    page = open_page(f"/agents/build?open={agent_id}", PHONE, token)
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


DESKTOP = {"width": 1440, "height": 900}

_CHAT_TABLE_ANSWER = """Documents that cover sponsor diligence:

| Document | What it covers | Status | Owner | Last reviewed |
|---|---|---|---|---|
| Sponsor diligence checklist 2026 | Every question we ask a sponsor before an LOI, grouped by workstream | Approved by the IC | Deal team | 2026-03-14 |
| Technology due diligence template | The scoring rubric for tech DD, with weights per area and the red flags | Draft, under review | Tech DD lead | 2026-04-02 |
"""

_CHAT_GEOMETRY = """() => {
    const head = document.querySelector('.cloud-chat-thread-header').getBoundingClientRect();
    const msgs = document.querySelector('.cloud-chat-messages');
    const wrap = document.querySelector('.cloud-chat-table-wrap');
    return {
        headerHeight: head.height,
        headerBottomInMessages: head.bottom - msgs.getBoundingClientRect().top,
        messagesPadTop: parseFloat(getComputedStyle(msgs).paddingTop),
        tableCut: wrap.scrollWidth > wrap.clientWidth + 1,
        tableCue: wrap.classList.contains('is-cue-right'),
        inputFont: getComputedStyle(document.getElementById('chat-input')).fontSize,
    };
}"""


def _enable_chat(seeded_app):
    from app.chat.config import ChatConfig
    from app.chat.persistence import ChatRepository
    from src.repositories import chat_session_repo, use_pg

    state = seeded_app["client"].app.state
    state.chat_config = ChatConfig(enabled=True)
    state.chat_repo = ChatRepository(None) if use_pg() else chat_session_repo()


def _open_chat_thread(open_page, seeded_app, viewport, **context_options):
    from app.chat.types import Surface
    from src.repositories import chat_message_repo, chat_session_repo

    _enable_chat(seeded_app)
    session = chat_session_repo().create_session(
        user_email="admin@test.com",
        surface=Surface.WEB,
        title="Sample statement of work for the sponsor diligence engagement",
    )
    messages = chat_message_repo()
    messages.append_message(session_id=session.id, role="user", content="which documents cover sponsor diligence?")
    messages.append_message(session_id=session.id, role="assistant", content=_CHAT_TABLE_ANSWER)

    page = open_page(f"/chat?session={session.id}", viewport, seeded_app["admin_token"], **context_options)
    page.wait_for_selector(".cloud-chat-table-wrap[data-cue-bound='1']")
    page.wait_for_selector("#chat-thread-agent:not([hidden])")
    return page




_LONG_NAMES = """() => {
    document.getElementById('chat-thread-title').textContent =
        'Quarterly revenue reconciliation for every region of the whole world';
    document.querySelector('#chat-thread-agent .cloud-chat-thread-agent-name').textContent =
        'Financial Planning and Analysis Assistant';
}"""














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
