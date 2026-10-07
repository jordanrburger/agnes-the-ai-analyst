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


DESKTOP = {"width": 1440, "height": 900}

_CHAT_TABLE_ANSWER = """Documents that cover sponsor diligence:

| Document | What it covers | Status |
|---|---|---|
| Sponsor diligence checklist 2026 | Every question we ask a sponsor before an LOI, grouped by workstream | Approved by the IC |
| Technology due diligence template | The scoring rubric for tech DD, with weights per area and the red flags | Draft, under review |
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
    """What the lifespan's CHAT-INIT block wires (a bare TestClient never runs
    lifespan); the fixture's teardown restores app.state."""
    from app.chat.config import ChatConfig
    from app.chat.persistence import ChatRepository
    from src.db import get_system_db
    from src.repositories import use_pg

    state = seeded_app["client"].app.state
    state.chat_config = ChatConfig(enabled=True)
    state.chat_repo = ChatRepository(None if use_pg() else get_system_db())
    return state.chat_repo


def _open_chat_thread(open_page, seeded_app, viewport):
    """A live thread with a three-column answer table, as the admin (who holds
    the chat grant without a seeded resource_grants row)."""
    from app.chat.types import Surface

    repo = _enable_chat(seeded_app)
    session = repo.create_session(
        user_email="admin@test.com",
        surface=Surface.WEB,
        title="Sample statement of work for the sponsor diligence engagement",
    )
    repo.append_message(session_id=session.id, role="user", content="which documents cover sponsor diligence?")
    repo.append_message(session_id=session.id, role="assistant", content=_CHAT_TABLE_ANSWER)

    page = open_page(f"/chat?session={session.id}", viewport, seeded_app["admin_token"])
    page.wait_for_selector(".cloud-chat-table-wrap[data-cue-bound='1']")
    page.wait_for_selector("#chat-thread-agent:not([hidden])")
    return page


@pytest.mark.parametrize("viewport", [PHONE, TABLET], ids=["375", "768"])
def test_chat_thread_header_fits_the_room_the_layout_reserves(open_page, seeded_app, viewport):
    """TEAG-367: the legacy bare `header` rule stacked the thread header into a
    ~150px see-through column (and wrapped its actions on a tablet) that floated
    over the scrolling answer and took its taps. The layout reserves room for a
    68px header (the messages' top padding); the header must fit in it."""
    page = _open_chat_thread(open_page, seeded_app, viewport)
    geometry = page.evaluate(_CHAT_GEOMETRY)

    assert page.evaluate(_SCROLL_OVERFLOW) <= 0
    assert geometry["headerHeight"] <= 72, geometry
    assert geometry["headerBottomInMessages"] <= geometry["messagesPadTop"], geometry

    # The Files drawer and the artifact dock heads are <header>s too; the same
    # legacy rule stacked them into a centred column on a phone.
    directions = page.evaluate(
        """() => ['.cloud-chat-files-drawer-head', '.cloud-chat-artifact-dock-head']
            .map(sel => getComputedStyle(document.querySelector(sel)).flexDirection)"""
    )
    assert directions == ["row", "row"], directions


_LONG_NAMES = """() => {
    document.getElementById('chat-thread-title').textContent =
        'Quarterly revenue reconciliation for every region of the whole world';
    document.querySelector('#chat-thread-agent .cloud-chat-thread-agent-name').textContent =
        'Financial Planning and Analysis Assistant';
}"""


def test_chat_tablet_header_keeps_one_labelled_row(open_page, seeded_app):
    """On a tablet the labelled actions stay in the header's one row, inside its
    box even with a long title and agent name, and the strip's empty stretch
    passes taps through to the answer under it."""
    page = _open_chat_thread(open_page, seeded_app, TABLET)
    page.evaluate(_LONG_NAMES)
    state = page.evaluate(
        """() => {
            const head = document.querySelector('.cloud-chat-thread-header');
            const right = head.getBoundingClientRect().right - parseFloat(getComputedStyle(head).paddingRight);
            const title = document.getElementById('chat-thread-title').getBoundingClientRect();
            const chip = document.getElementById('chat-thread-agent').getBoundingClientRect();
            const el = document.elementFromPoint((title.right + chip.left) / 2, head.getBoundingClientRect().bottom - 4);
            return {
                overflow: [...head.querySelectorAll('.cloud-chat-thread-action')].map(a => a.getBoundingClientRect().right - right),
                moreShown: getComputedStyle(document.querySelector('.cloud-chat-thread-more')).display !== 'none',
                gapTakesTap: !!(el && el.closest('.cloud-chat-thread-header')),
            };
        }"""
    )
    assert state["overflow"] and all(over <= 0.5 for over in state["overflow"]), state
    assert not state["moreShown"], state
    assert not state["gapTakesTap"], state


def test_chat_phone_header_reads_as_title_agent_and_a_labelled_menu(open_page, seeded_app):
    """TEAG-367 follow-up: on a phone a one-row header left "Sample state…",
    "Sponso…" and two bare icons with no tooltip to explain them. The title now
    has the first line, the agent (and "N files" when there are any) the second,
    and Copy transcript sits in a labelled "⋮" menu that shows the full title."""
    page = _open_chat_thread(open_page, seeded_app, PHONE)
    page.evaluate(_LONG_NAMES)
    layout = page.evaluate(
        """() => {
            const head = document.querySelector('.cloud-chat-thread-header');
            const box = head.getBoundingClientRect();
            const title = document.getElementById('chat-thread-title').getBoundingClientRect();
            const agent = document.getElementById('chat-thread-agent').getBoundingClientRect();
            const shown = sel => getComputedStyle(document.querySelector(sel)).display !== 'none';
            return {
                titleShare: title.width / box.width,
                agentBelowTitle: agent.top >= title.bottom - 1,
                copyShown: shown('#chat-copy-transcript'),
                filesShown: shown('#chat-session-files'),
                moreShown: shown('.cloud-chat-thread-more'),
            };
        }"""
    )
    assert layout["titleShare"] >= 0.7, layout
    assert layout["agentBelowTitle"], layout
    assert not layout["copyShown"], layout
    assert not layout["filesShown"], "no files yet, so no files link"
    assert layout["moreShown"], layout

    page.locator(".cloud-chat-thread-more").click()
    menu = page.evaluate(
        """() => {
            const m = document.querySelector('.chat-rowmenu:not([hidden])');
            return m && {
                title: m.querySelector('.chat-rowmenu__title').textContent,
                sub: m.querySelector('.chat-rowmenu__sub').textContent,
                items: [...m.querySelectorAll('[role=menuitem]')].map(i => i.textContent.trim()),
            };
        }"""
    )
    assert menu == {
        "title": "Quarterly revenue reconciliation for every region of the whole world",
        "sub": "with Financial Planning and Analysis Assistant",
        "items": ["Session files", "Copy transcript"],
    }, menu

    # Session files from the menu opens the drawer and moves focus into it,
    # not back onto the "⋮" behind it.
    page.locator(".chat-rowmenu__item[data-action=files]").click()
    assert page.evaluate("() => document.activeElement.id") == "chat-files-title"
    page.locator("#chat-files-close").click()

    # With files, the second line offers them by name and count.
    page.evaluate(
        """() => {
            const b = document.getElementById('chat-files-count');
            b.textContent = '3'; b.hidden = false;
            document.getElementById('chat-session-files').dataset.filesLabel = '3 files';
        }"""
    )
    files = page.evaluate(
        """() => { const f = document.getElementById('chat-session-files');
            return [getComputedStyle(f).display !== 'none', getComputedStyle(f, '::before').content]; }"""
    )
    assert files == [True, '"· 3 files"'], files


def test_chat_answer_table_shows_it_scrolls_and_the_composer_does_not_zoom_on_a_phone(open_page, seeded_app):
    """TEAG-367: a cut answer table carries the app's edge-fade cue, and the
    composer is 16px so iOS Safari does not zoom the page on focus."""
    page = _open_chat_thread(open_page, seeded_app, PHONE)
    page.wait_for_selector(".cloud-chat-table-wrap.is-cue-right")
    geometry = page.evaluate(_CHAT_GEOMETRY)

    assert geometry["tableCut"], "fixture table should be wider than a 375px phone"
    assert geometry["tableCue"], geometry
    assert geometry["inputFont"] == "16px"


def test_chat_desktop_keeps_its_type_size_and_draws_no_cue_on_a_table_that_fits(open_page, seeded_app):
    page = _open_chat_thread(open_page, seeded_app, DESKTOP)
    geometry = page.evaluate(_CHAT_GEOMETRY)

    assert geometry["headerHeight"] <= 72, geometry
    assert not geometry["tableCut"]
    assert not geometry["tableCue"]
    assert geometry["inputFont"] == "14px"


@pytest.mark.parametrize(
    ("path", "token_key", "selector"),
    [
        ("/library", "analyst_token", "#lib-search"),
        ("/semantic-layer", "analyst_token", "#sl-search"),
        ("/documentation", "analyst_token", ".search-input"),
    ],
    ids=["toolbar-search", "semantic-layer-search", "search-input"],
)
def test_text_fields_are_16px_on_a_phone_so_ios_does_not_zoom(open_page, seeded_app, path, token_key, selector):
    """The toolbar search (13px) and the canonical .search-input (12px) are set
    by class selectors in sheets that load after style-custom.css; the phone
    floor has to win over both."""
    page = open_page(path, PHONE, seeded_app[token_key])
    page.wait_for_selector(selector, state="attached")
    sizes = page.evaluate(
        "(sel) => [...document.querySelectorAll(sel)].map(e => getComputedStyle(e).fontSize)", selector
    )
    assert sizes and all(size == "16px" for size in sizes), sizes
