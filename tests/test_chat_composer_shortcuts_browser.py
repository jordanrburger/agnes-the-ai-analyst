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
SKILLS = {"skills": [{"name": "agnes", "description": "Ask Agnes"}], "commands": []}
URL_TEXT = "use https://agnes.example.com/x"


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
def chat(browser, seeded_app):
    from app.chat.config import ChatConfig

    client = seeded_app["client"]
    state = client.app.state
    state.chat_config = ChatConfig(enabled=True)
    token = seeded_app["admin_token"]
    created: list[str] = []
    context = browser.new_context(viewport={"width": 1440, "height": 900})

    def serve(route):
        request = route.request
        parts = urlsplit(request.url)
        if f"{parts.scheme}://{parts.netloc}" != ORIGIN:
            route.abort()
            return
        if parts.path == "/api/chat/skills":
            route.fulfill(status=200, content_type="application/json", body=json.dumps(SKILLS))
            return
        if request.method == "GET" and parts.path.rstrip("/") == "/api/chat/sessions" and not parts.query:
            route.fulfill(status=200, content_type="application/json", body="[]")
            return
        if request.method == "POST" and parts.path.rstrip("/") == "/api/chat/sessions":
            created.append(parts.path)
            route.fulfill(status=503, content_type="application/json", body='{"detail":"test"}')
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
    page = context.new_page()
    page.goto(ORIGIN + "/chat")
    page.wait_for_selector("#chat-input")
    page.wait_for_load_state("networkidle")
    yield page, created
    context.close()


def _value(page) -> str:
    return page.evaluate("document.getElementById('chat-input').value")


def _active(page) -> str:
    return page.evaluate("document.activeElement.id || document.activeElement.tagName")


def _menu_open(page) -> bool:
    return page.evaluate("!document.getElementById('chat-slash-menu').hidden")


def test_typing_on_the_page_background_fires_no_shortcut(chat):
    page, created = chat
    page.evaluate("document.activeElement.blur()")
    page.keyboard.type("open " + URL_TEXT)
    page.keyboard.type("no thanks /agnes")
    assert _value(page) == ""
    assert _active(page) == "BODY"
    assert _menu_open(page) is False
    assert created == []


def test_focused_url_typing_is_kept_whole(chat):
    page, created = chat
    page.focus("#chat-input")
    page.keyboard.type(URL_TEXT)
    assert _value(page) == URL_TEXT
    assert _menu_open(page) is False
    assert created == []


def test_escape_then_slash_focuses_the_composer(chat):
    page, _ = chat
    page.focus("#chat-input")
    page.keyboard.press("Escape")
    assert _active(page) == "BODY"
    page.keyboard.press("/")
    assert _active(page) == "chat-input"
    assert _value(page) == ""
    page.keyboard.type("hello")
    assert _value(page) == "hello"


def test_escape_then_n_starts_one_new_chat(chat):
    page, created = chat
    page.focus("#chat-input")
    page.keyboard.press("Escape")
    page.keyboard.press("n")
    page.keyboard.press("n")
    page.wait_for_timeout(300)
    assert len(created) == 1


@pytest.mark.parametrize("between", ["ArrowDown", "Escape"])
def test_a_key_between_escape_and_n_disarms(chat, between):
    page, created = chat
    page.focus("#chat-input")
    page.keyboard.press("Escape")
    page.keyboard.press(between)
    page.keyboard.press("n")
    page.wait_for_timeout(300)
    assert created == []


def test_escape_from_a_draft_does_not_arm(chat):
    page, created = chat
    page.focus("#chat-input")
    page.keyboard.type("draft")
    page.keyboard.press("Escape")
    page.keyboard.press("n")
    page.keyboard.press("/")
    page.wait_for_timeout(300)
    assert created == []
    assert _value(page) == "draft"
    assert _active(page) == "BODY"


def test_deliberate_slash_completion_still_completes(chat):
    page, _ = chat
    page.focus("#chat-input")
    page.keyboard.type("/ag")
    page.wait_for_selector("#chat-slash-menu-results li[role='option']")
    page.keyboard.press("Enter")
    assert _value(page) == "/agnes "


def test_click_on_a_completion_still_completes(chat):
    page, _ = chat
    page.focus("#chat-input")
    page.keyboard.type("/ag")
    page.click("#chat-slash-menu-results li[role='option']")
    assert _value(page) == "/agnes "
    assert _active(page) == "chat-input"


def test_native_insertion_without_keydown_opens_no_completion(chat):
    page, _ = chat
    page.focus("#chat-input")
    page.keyboard.insert_text("/agnes")
    page.wait_for_timeout(200)
    assert _value(page) == "/agnes"
    assert _menu_open(page) is False


def test_ime_composition_is_not_completed_or_submitted(chat):
    page, created = chat
    page.focus("#chat-input")
    cdp = page.context.new_cdp_session(page)
    cdp.send("Input.imeSetComposition", {"text": "/", "selectionStart": 1, "selectionEnd": 1})
    page.wait_for_timeout(200)
    assert _menu_open(page) is False
    cdp.send("Input.insertText", {"text": "/"})
    page.wait_for_timeout(200)
    assert _value(page) == "/"
    assert _menu_open(page) is False
    assert created == []
