from __future__ import annotations

import json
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
TRIGGER = "#chat-agent-select-btn"
AGENTS = {
    "data": [
        {"id": "d0", "slug": "agnes", "name": "Agnes", "is_default": True, "mine": True, "status": "ready"},
        {"id": "a1", "slug": "pipeline", "name": "Pipeline digest", "mine": True, "status": "ready"},
        {"id": "a2", "slug": "churn", "name": "Churn watch", "mine": True, "status": "ready"},
        {"id": "a3", "slug": "close", "name": "Close checker", "mine": True, "status": "ready"},
    ]
}
DEFAULT = AGENTS["data"][0]["name"]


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
def page(browser, seeded_app):
    from app.chat.config import ChatConfig

    client = seeded_app["client"]
    client.app.state.chat_config = ChatConfig(enabled=True)
    token = seeded_app["admin_token"]
    client.post(
        "/api/admin/register-table",
        json={"name": "orders", "source_type": "keboola"},
        headers={"Authorization": f"Bearer {token}"},
    )
    context = browser.new_context(viewport={"width": 1440, "height": 900})

    def serve(route):
        request = route.request
        parts = urlsplit(request.url)
        if f"{parts.scheme}://{parts.netloc}" != ORIGIN:
            route.abort()
            return
        if parts.path.rstrip("/") == "/api/v1/agents":
            route.fulfill(status=200, content_type="application/json", body=json.dumps(AGENTS))
            return
        if request.method == "GET" and parts.path.rstrip("/") == "/api/chat/sessions" and not parts.query:
            route.fulfill(status=200, content_type="application/json", body="[]")
            return
        target = parts.path + (f"?{parts.query}" if parts.query else "")
        response = client.request(
            request.method,
            target,
            headers={"Accept": request.headers.get("accept", "*/*"), "Authorization": f"Bearer {token}"},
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
    tab = context.new_page()
    tab.goto(ORIGIN + "/chat")
    tab.wait_for_selector(f"{TRIGGER}:not([disabled])")
    tab.wait_for_load_state("networkidle")
    yield tab
    context.close()


def _focused(page) -> str:
    return page.evaluate(
        "(() => { const el = document.activeElement;"
        " const name = el.querySelector('.cloud-chat-agent-select-item-name');"
        " return name ? name.textContent : el.id; })()"
    )


def _last_option(page) -> str:
    return page.evaluate(
        "Array.from(document.querySelectorAll('[role=option]')).pop()"
        ".querySelector('.cloud-chat-agent-select-item-name').textContent"
    )


def _open(page) -> bool:
    return page.evaluate("!document.getElementById('chat-agent-select-menu').hidden")


def test_arrow_keys_walk_the_agent_list_and_enter_picks(page):
    page.focus(TRIGGER)
    page.keyboard.press("ArrowDown")
    assert _open(page) is True
    assert _focused(page) == DEFAULT
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    assert _focused(page) == page.evaluate(
        "document.querySelectorAll('#chat-agent-select-list [role=option]')[2]"
        ".querySelector('.cloud-chat-agent-select-item-name').textContent"
    )
    page.keyboard.press("End")
    assert _focused(page) == _last_option(page)
    page.keyboard.press("Home")
    assert _focused(page) == DEFAULT
    page.keyboard.press("Enter")
    assert _open(page) is False
    assert page.text_content("#chat-agent-select-label") == DEFAULT
    assert _focused(page) == TRIGGER[1:]


def test_enter_on_a_named_agent_opens_its_conversation(page):
    page.focus(TRIGGER)
    page.keyboard.press("ArrowDown")
    page.keyboard.press("End")
    picked = next(a for a in AGENTS["data"] if a["name"] == _focused(page))
    with page.expect_navigation():
        page.keyboard.press("Enter")
    parts = urlsplit(page.url)
    assert (parts.path, parts.query) == ("/agents", f"open={picked['slug']}")


def test_escape_closes_and_returns_focus_to_the_trigger(page):
    page.focus(TRIGGER)
    page.keyboard.press("ArrowUp")
    assert _focused(page) == _last_option(page)
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Escape")
    assert _open(page) is False
    assert _focused(page) == TRIGGER[1:]


def test_typing_a_letter_jumps_to_the_matching_agent(page):
    page.focus(TRIGGER)
    page.keyboard.press("ArrowDown")
    starting_with_c = {a["name"] for a in AGENTS["data"] if a["name"].lower().startswith("c")}
    page.keyboard.press("c")
    first = _focused(page)
    page.keyboard.press("c")
    assert {first, _focused(page)} == starting_with_c


def test_4912_opening_an_own_draft_in_the_agents_pane_starts_no_chat(browser, seeded_app):
    from app.chat.config import ChatConfig

    client = seeded_app["client"]
    client.app.state.chat_config = ChatConfig(enabled=True)
    token = seeded_app["admin_token"]
    auth = {"Authorization": f"Bearer {token}"}
    draft = client.post("/api/v1/agents", json={"name": "Board pack", "status": "draft"}, headers=auth).json()
    created = []
    context = browser.new_context(viewport={"width": 1440, "height": 900})

    def serve(route):
        request = route.request
        parts = urlsplit(request.url)
        if f"{parts.scheme}://{parts.netloc}" != ORIGIN:
            route.abort()
            return
        if parts.path == "/pane-host":
            frame = f"/chat?agent={draft['id']}&embedded=1"
            route.fulfill(status=200, content_type="text/html", body=f'<iframe src="{frame}"></iframe>')
            return
        path = parts.path.rstrip("/")
        if path == "/api/chat/sessions":
            if request.method == "POST":
                created.append(request.url)
            route.fulfill(status=200, content_type="application/json", body="[]")
            return
        if path in {f"/api/chat/agents/{ref}/conversation" for ref in (draft["id"], draft["slug"])}:
            body = json.dumps({"detail": {"code": "conversation_not_found"}})
            route.fulfill(status=404, content_type="application/json", body=body)
            return
        target = parts.path + (f"?{parts.query}" if parts.query else "")
        try:
            response = client.request(
                request.method,
                target,
                headers={"Accept": request.headers.get("accept", "*/*"), **auth},
                content=request.post_data_buffer,
                follow_redirects=False,
            )
        except AttributeError:
            route.fulfill(status=503, content_type="application/json", body="{}")
            return
        skipped = {"content-length", "content-encoding", "transfer-encoding"}
        route.fulfill(
            status=response.status_code,
            headers={k: v for k, v in response.headers.items() if k.lower() not in skipped},
            body=response.content,
        )

    context.route("**/*", serve)
    tab = context.new_page()
    try:
        tab.goto(f"{ORIGIN}/pane-host")
        pane = tab.wait_for_selector("iframe").content_frame()
        pane.wait_for_function("() => !!window.__agnesAgentConversation", timeout=15000)
        tab.wait_for_load_state("networkidle")
        assert pane.evaluate("window.__agnesAgentConversation.agentId") == draft["id"]
        assert created == []
    finally:
        context.close()


def test_5019_link_to_an_empty_agent_session_opens_it_as_the_agent_conversation(browser, seeded_app):
    from app.chat.config import ChatConfig

    client = seeded_app["client"]
    client.app.state.chat_config = ChatConfig(enabled=True)
    token = seeded_app["admin_token"]
    auth = {"Authorization": f"Bearer {token}"}
    agent = client.post("/api/v1/agents", json={"name": "Board pack"}, headers=auth).json()
    session = {
        "id": "s-empty-5019",
        "surface": "web",
        "title": None,
        "agent_id": agent["id"],
        "agent_thread": None,
        "message_count": 0,
        "archived": False,
        "started_at": "2026-10-20T08:00:00+00:00",
        "last_message_at": None,
        "pinned": False,
        "paused": False,
        "status": None,
        "subject": None,
        "memory_off": False,
    }
    context = browser.new_context(viewport={"width": 1440, "height": 900})

    def serve(route):
        request = route.request
        parts = urlsplit(request.url)
        if f"{parts.scheme}://{parts.netloc}" != ORIGIN:
            route.abort()
            return
        if request.method == "GET" and parts.path.rstrip("/") == "/api/chat/sessions":
            body = {"sessions": [session], "next_cursor": None} if parts.query else [session]
            route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
            return
        target = parts.path + (f"?{parts.query}" if parts.query else "")
        try:
            response = client.request(
                request.method,
                target,
                headers={"Accept": request.headers.get("accept", "*/*"), **auth},
                content=request.post_data_buffer,
                follow_redirects=False,
            )
        except AttributeError:
            route.fulfill(status=503, content_type="application/json", body="{}")
            return
        skipped = {"content-length", "content-encoding", "transfer-encoding"}
        route.fulfill(
            status=response.status_code,
            headers={k: v for k, v in response.headers.items() if k.lower() not in skipped},
            body=response.content,
        )

    context.route("**/*", serve)
    tab = context.new_page()
    try:
        tab.goto(f"{ORIGIN}/chat?session={session['id']}")
        tab.wait_for_function("() => !!window.__agnesAgentConversation", timeout=15000)
        published = tab.evaluate("window.__agnesAgentConversation")
        assert (published["agentId"], published["sessionId"], published["readOnly"]) == (
            agent["id"],
            session["id"],
            False,
        )
    finally:
        context.close()
