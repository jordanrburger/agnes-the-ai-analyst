# ruff: noqa: F811  (fixtures re-exported from tests/test_artifacts_web.py)
"""The "Ask Agnes" companion page — `GET /artifacts/{ref}/ask` (Ask Agnes
in Artifacts, phase 2, spec §5.7).

Same service-faked idiom as `tests/test_artifacts_web.py` (whose fixtures
this file imports), but the READ GATE runs for real: the page resolves
``ref`` with ``resolve_agent_artifact`` + ``agent_read_level`` — the same
rule "Discuss in Agnes" uses, under which a grantless signed-in reader opens
a public artifact by its CURRENT share id only — so that rule, not a fake of
it, is what the matrix below exercises (``effective_level`` alone is reduced
to the owner / instance-everyone rule, the grant tables being out of reach
on DuckDB, exactly as `tests/test_artifacts_agent_routes.py` does).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.test_artifacts_web import (  # noqa: F401 — pytest fixtures
    FakeDesignSystemsRepo,
    _make_pub,
    chat_on,
    fake_comments_repo,
    fake_config,
    fake_repo,
    fake_service,
    owner_headers,
    viewer_headers,
    web_client,
)

PAGE_JS = Path("app/web/static/js/artifact_ask.js")
PANEL_JS = Path("app/web/static/js/artifact_selection_panel.js")
PREVIEW_JS = Path("app/web/static/js/components/builder_preview.js")
RAIL = Path("app/web/templates/_app_rail.html")

#: What the page must send instead of the middleware's default: the three
#: clauses the middleware would have set, restated, plus the two this page
#: adds — no remote image may load into the transcript, and the only frame
#: the page may open is the reader host's.
EXPECTED_CSP = (
    "frame-ancestors 'none'; object-src 'none'; base-uri 'self'; "
    "img-src 'self' data:; frame-src https://hub.agnes.example.com"
)


@pytest.fixture(autouse=True)
def _real_read_rule(monkeypatch, fake_repo):
    from app.artifacts.access import PRINCIPAL_TYPES
    from app.artifacts.access import human_id as _hid

    def _fake_effective_level(user, pub):
        if isinstance(user, PRINCIPAL_TYPES):
            return None
        if pub["owner_user_id"] == _hid(user):
            return "owner"
        if pub["visibility"] == "instance" and pub["instance_audience"] == "everyone":
            return "read"
        return None

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: fake_repo)
    monkeypatch.setattr("app.artifacts.access.effective_level", _fake_effective_level)


def _ask_pub(fake_service, title="Ask doc", *, visibility="instance", audience="everyone"):
    pub = fake_service.create(
        actor={"id": "analyst1"},
        title=title,
        content={"markdown": "# Hi"},
        visibility=visibility,
        instance_audience=audience,
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    fake_service.repo.update_settings(pub["id"], chat_enabled=True)
    # The fake mints `share_id == id`; a rotation tells the two apart, which
    # the by-id / by-share-id matrix below depends on.
    fake_service.repo.rotate_share_id(pub["id"])
    return fake_service.repo.get(pub["id"])


def _publish(fake_service, pub, markdown="# v2"):
    return fake_service.submit_version(
        actor={"id": "analyst1"},
        artifact_id=pub["id"],
        content={"markdown": markdown},
        note=None,
        base_version=int(pub.get("head_version") or 1),
        title=None,
        design_system_ref=None,
    )


def _code(path: Path) -> str:
    text = path.read_text()
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return re.sub(r"^\s*//.*$", "", text, flags=re.MULTILINE)


# ---------------------------------------------------------------------------
# Access matrix
# ---------------------------------------------------------------------------
def test_anonymous_is_sent_to_login(web_client, fake_service, chat_on):
    pub = _ask_pub(fake_service)
    r = web_client.get(f"/artifacts/{pub['share_id']}/ask", follow_redirects=False)
    assert r.status_code in (302, 303, 307)
    assert "/login" in r.headers["location"]


def test_a_non_reader_gets_the_normal_404(web_client, viewer_headers, fake_service, chat_on):
    """Existence non-leak: the same 404 page an unknown ref gets."""
    pub = _ask_pub(fake_service, visibility="instance", audience="shared")
    r = web_client.get(f"/artifacts/{pub['id']}/ask", headers=viewer_headers)
    assert r.status_code == 404
    unknown = web_client.get("/artifacts/no-such-artifact/ask", headers=viewer_headers)
    assert unknown.status_code == 404
    assert "ask-frame" not in r.text


def test_a_public_link_opens_by_the_current_share_id_only(web_client, viewer_headers, fake_service, chat_on):
    """The discuss rule: a grantless signed-in reader reaches a public
    artifact by its share id — never by the internal id, which outlives a
    link rotation."""
    pub = _ask_pub(fake_service, visibility="public")
    by_share = web_client.get(f"/artifacts/{pub['share_id']}/ask", headers=viewer_headers)
    assert by_share.status_code == 200, by_share.text
    assert 'id="ask-frame"' in by_share.text
    by_id = web_client.get(f"/artifacts/{pub['id']}/ask", headers=viewer_headers)
    assert by_id.status_code == 404


@pytest.mark.parametrize("v", ["9", "0", "abc"])
def test_a_version_the_reader_cannot_read_is_a_404(web_client, owner_headers, fake_service, chat_on, v):
    pub = _ask_pub(fake_service)
    r = web_client.get(f"/artifacts/{pub['share_id']}/ask?v={v}", headers=owner_headers)
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# Refusal state — readable, but no chat here
# ---------------------------------------------------------------------------
def _assert_refusal(text: str, pub: dict):
    assert "is not enabled for this artifact" in text
    assert 'id="ask-frame"' not in text and 'id="ask-chat"' not in text
    assert "artifact_ask.js" not in text
    assert f'href="/artifacts/{pub["id"]}"' in text


def test_switch_off_renders_the_refusal_with_a_discuss_link(web_client, owner_headers, fake_service, monkeypatch):
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: False)
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: True)
    pub = _ask_pub(fake_service)
    r = web_client.get(f"/artifacts/{pub['share_id']}/ask", headers=owner_headers)
    assert r.status_code == 200
    _assert_refusal(r.text, pub)
    # The reader could still discuss it in a full chat: offer that door.
    assert f'href="/chat?artifact={pub["share_id"]}"' in r.text
    assert "Discuss in" in r.text


def test_chat_off_on_the_artifact_renders_the_refusal(web_client, owner_headers, fake_service, chat_on):
    pub = _ask_pub(fake_service)
    fake_service.repo.update_settings(pub["id"], chat_enabled=False)
    r = web_client.get(f"/artifacts/{pub['share_id']}/ask", headers=owner_headers)
    assert r.status_code == 200
    _assert_refusal(r.text, pub)


def test_a_reader_who_may_not_chat_gets_the_refusal_without_a_discuss_link(
    web_client, owner_headers, fake_service, chat_on, monkeypatch
):
    """Restricted principals and users without the chat grant: the same
    predicate the reader menu uses says no, and no "Discuss" door either."""
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: False)
    pub = _ask_pub(fake_service)
    r = web_client.get(f"/artifacts/{pub['share_id']}/ask", headers=owner_headers)
    assert r.status_code == 200
    _assert_refusal(r.text, pub)
    assert "/chat?artifact=" not in r.text


def test_the_refusal_never_leaks_the_chat_panel_scripts(web_client, owner_headers, fake_service, chat_on):
    pub = _ask_pub(fake_service)
    fake_service.repo.update_settings(pub["id"], chat_enabled=False)
    text = web_client.get(f"/artifacts/{pub['share_id']}/ask", headers=owner_headers).text
    assert "builder_preview.js" not in text


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------
def test_the_page_renders_the_frame_the_chat_panel_and_its_data(web_client, owner_headers, fake_service, chat_on):
    pub = _ask_pub(fake_service, "Framed doc")
    r = web_client.get(f"/artifacts/{pub['share_id']}/ask", headers=owner_headers)
    assert r.status_code == 200, r.text
    text = r.text
    root = re.search(r"<div[^>]*id=\"ask-page\"[^>]*>", text)
    assert root, "the page root with its data attributes is missing"
    tag = root.group(0)
    # The mint needs the internal id (`_require_read` resolves that one);
    # the session is opened on the ref AS GIVEN (share id here), like
    # "Discuss in Agnes", so a rotated link cuts the companion off.
    assert f'data-artifact-id="{pub["id"]}"' in tag
    assert f'data-ref="{pub["share_id"]}"' in tag
    assert 'data-version="1"' in tag and 'data-head-version="1"' in tag
    assert f'data-reader-url="https://hub.agnes.example.com/p/{pub["share_id"]}"' in tag
    assert 'data-reader-origin="https://hub.agnes.example.com"' in tag
    frames = re.findall(r"<iframe[^>]*id=\"ask-frame\"[^>]*>", text)
    assert len(frames) == 1
    frame = frames[0]
    assert 'sandbox="allow-scripts"' in frame and "allow-same-origin" not in frame
    assert 'referrerpolicy="no-referrer"' in frame
    assert " src=" not in frame, "the page JS mints a code and sets the src; no code is baked into the HTML"
    assert 'id="ask-chat"' in text and 'id="ask-composer"' in text and 'id="ask-send"' in text
    assert 'id="ask-selection"' in text
    # Select mode: Text (default) / Off / Pick / Region — phase 3.
    assert 'name="ask-mode" value="off"' in text and 'name="ask-mode" value="text" checked' in text
    assert 'value="off" checked' not in text
    assert 'name="ask-mode" value="pick"' in text and 'name="ask-mode" value="region"' in text
    assert 'id="ask-selection-label"' in text
    # The shared panel module loads before the page script.
    assert text.index("js/artifact_selection_panel.js") < text.index("js/artifact_ask.js")
    # Version chip on head: no "switch to latest".
    assert ">v1<" in text
    assert "Switch to latest" not in text
    # Back to the artifact, and the slot for "Open in full chat" (next step).
    assert f'href="/artifacts/{pub["id"]}"' in text
    assert 'id="ask-open-full"' in text
    for script in ("js/components/builder_preview.js", "js/issue_markdown.js", "js/artifact_ask.js"):
        assert script in text, script


def test_the_page_carries_its_own_csp(web_client, owner_headers, fake_service, chat_on):
    pub = _ask_pub(fake_service)
    r = web_client.get(f"/artifacts/{pub['share_id']}/ask", headers=owner_headers)
    assert r.headers["content-security-policy"] == EXPECTED_CSP
    # The middleware's other headers are untouched.
    assert r.headers["x-frame-options"] == "DENY"


def test_the_refusal_state_carries_the_same_csp(web_client, owner_headers, fake_service, chat_on):
    pub = _ask_pub(fake_service)
    fake_service.repo.update_settings(pub["id"], chat_enabled=False)
    r = web_client.get(f"/artifacts/{pub['share_id']}/ask", headers=owner_headers)
    assert r.headers["content-security-policy"] == EXPECTED_CSP


def test_an_older_version_offers_switch_to_latest(web_client, owner_headers, fake_service, chat_on):
    pub = _ask_pub(fake_service)
    _publish(fake_service, pub)
    r = web_client.get(f"/artifacts/{pub['share_id']}/ask?v=1", headers=owner_headers)
    assert r.status_code == 200, r.text
    tag = re.search(r"<div[^>]*id=\"ask-page\"[^>]*>", r.text).group(0)
    assert 'data-version="1"' in tag and 'data-head-version="2"' in tag
    assert ">v1<" in r.text
    assert f'href="/artifacts/{pub["share_id"]}/ask?v=2"' in r.text and "Switch to latest" in r.text
    head = web_client.get(f"/artifacts/{pub['share_id']}/ask", headers=owner_headers)
    assert 'data-version="2"' in head.text and "Switch to latest" not in head.text


def test_the_rail_avatar_degrades_to_initials_under_the_image_policy(web_client, owner_headers, fake_service, chat_on):
    """`img-src 'self' data:` would leave the rail's OAuth avatar as a broken
    image; the rail renders initials on this page instead of the page
    widening the policy for it."""
    rail = RAIL.read_text()
    assert "session.user.picture and not avatar_initials_only" in rail
    pub = _ask_pub(fake_service)
    text = web_client.get(f"/artifacts/{pub['share_id']}/ask", headers=owner_headers).text
    assert "app-avatar-img" not in text


def test_the_page_is_declared_in_read_posture_and_smoke_inventory():
    from src.audit_posture import READ_POSTURE

    assert READ_POSTURE.get("GET /artifacts/{artifact_id}/ask") == "exempt:ui_support"
    smoke = Path("tests/db_pg/test_endpoints_smoke.py").read_text()
    assert '"GET /artifacts/{artifact_id}/ask"' in smoke


# ---------------------------------------------------------------------------
# The page script — trust boundary with the frame (source assertions, the
# repo's idiom for browser-side code the test client cannot run)
# ---------------------------------------------------------------------------
def test_page_js_accepts_frame_messages_by_source_and_origin_only():
    js = _code(PAGE_JS)
    assert "event.source !== frame.contentWindow" in js
    # The sandboxed frame (no allow-same-origin) reports the literal origin
    # "null"; a same-site deployment without the sandbox would report the
    # reader host. Nothing else is heard.
    assert 'event.origin !== "null" && event.origin !== readerOrigin' in js


def test_page_js_hands_every_frame_message_to_the_shared_panel():
    """The caps, the shape checks and the mode gate live in the shared panel
    module and are pinned as BEHAVIOUR (tests/test_artifact_selection_panel_js.py,
    tests/test_artifact_ask_page_behaviour.py); the page only wires it."""
    js = _code(PAGE_JS)
    assert "window.ArtifactSelectionPanel.create({" in js
    assert "if (panel.accept(data)) renderChip();" in js


def test_page_js_renders_the_selection_chip_as_text_only():
    js = _code(PAGE_JS)
    assert "innerHTML" not in js
    assert "insertAdjacentHTML" not in js
    assert "chipText.textContent = " in js


def test_page_js_stages_a_selection_and_sends_it_only_with_the_readers_message():
    js = _code(PAGE_JS)
    # A frame message only stages; the WS frame carries it on Send, in the
    # panel's payload shape (a text selection as {exact, prefix, suffix}, a
    # pick/region with its kind and its in-memory image).
    assert "panel.stage(selection);" in js
    assert "var payload = panel.payload();" in js
    assert "preview.send(text, payload ? { selection: payload } : undefined)" in js


def test_page_js_talks_to_the_frame_with_a_wildcard_target_and_mints_ask_codes():
    js = _code(PAGE_JS)
    # The sandboxed frame's origin is null: "*" is the only target that reaches it.
    assert 'postMessage({ type: "ask-mode", mode: panel.mode() }, "*")' in js
    assert '"/embed-codes"' in js and 'purpose: "ask"' in js
    # Minted by the REF the page was opened with (a public link's share id
    # opens the mint as it opened the page), never the internal id.
    assert 'encodeURIComponent(ref) + "/embed-codes"' in js
    assert 'encodeURIComponent(artifactId) + "/embed-codes"' not in js
    assert '"/embed?c="' in js and '"&ask=1"' in js
    assert "artifact_chat_disabled" in js or "409" in js


def test_page_js_opens_a_companion_session_and_renders_markdown_safely():
    js = _code(PAGE_JS)
    assert 'profile: "artifact-companion"' in js
    assert "profile_context: { artifact_id: ref, version: version }" in js
    assert "AgnesIssueMarkdown.render(" in js
    assert "marked.parse" not in js
    # Reuse the reader's own conversation on reload, when the API can find it.
    assert "/api/chat/sessions?profile=artifact-companion&subject=" in js


def test_page_js_opens_the_full_chat_in_the_same_tab_and_restores_grounded_rows():
    js = _code(PAGE_JS)
    assert '"/open-in-full-chat"' in js
    # Same tab (a new tab would inherit the frame's sandbox story); the
    # server's URL, never one the page builds from the id itself.
    assert "window.location.assign(body.url)" in js
    assert "window.open(" not in js and 'target="_blank"' not in js
    # A restored user row that carries the server's grounded block shows the
    # quote as the chip it was sent with; the parse keys on the fence nonce.
    # ... through the parser both transcripts share (grounded_selection.js),
    # keyed on the fence nonce.
    assert "var splitGrounded = window.GroundedSelection.split;" in js
    assert 'FENCE_END + nonce + ">>>"' in _code(PAGE_JS.parent / "grounded_selection.js")
    assert "if (grounded) row.selection = { exact: grounded.quote };" in js
    # ...and the attached-artifacts block is split off first (chips, never
    # the block), through the same shared parser.
    assert "var splitAttached = window.GroundedSelection.splitAttached;" in js
    assert "if (attached) row.artifacts = attached.artifacts;" in js


def test_the_toolbar_carries_the_open_in_full_chat_button(web_client, owner_headers, fake_service, chat_on):
    pub = _ask_pub(fake_service, "Framed doc")
    text = web_client.get(f"/artifacts/{pub['share_id']}/ask", headers=owner_headers).text
    assert 'id="ask-open-full-btn"' in text
    assert "Open in full chat" in text
    # "New conversation" sits beside it: disabled until a conversation is
    # adopted or started (the page script enables it).
    assert 'id="ask-new-conversation"' in text and "New conversation" in text
    assert text.index('id="ask-new-conversation"') > text.index('id="ask-open-full-btn"')
    # Hidden until the page has a conversation to carry over.
    assert 'id="ask-open-full" class="ask-toolbar__slot" hidden' in text


def test_builder_preview_keeps_the_plain_send_frame_and_accepts_extras():
    js = PREVIEW_JS.read_text()
    assert "function send(text, extra)" in js
    # The extras ride beside `text`; the per-submit id the server names its
    # refusal with is added last (tests/test_builder_preview_frames.py).
    assert "Object.assign({ type: 'user_msg', text: text }, extra || {}, { client_msg_id: submitId })" in js
    assert "companion_access" in js


# ---------------------------------------------------------------------------
# Review round: manager-only fields never reach a reader's page; a
# public-link reader's way back is the reader host
# ---------------------------------------------------------------------------


@pytest.fixture
def captured_contexts(monkeypatch):
    """Every Jinja context the web router renders during the test — the
    template's INPUT, so a value the markup happens not to print is still
    caught (RBAC review: `_decorated(pub)` reached the template undropped)."""
    from app.web import router as web_router

    seen: list[dict] = []
    original = web_router.templates.TemplateResponse

    def _capture(request, name, context, *args, **kwargs):
        seen.append({"template": name, **context})
        return original(request, name, context, *args, **kwargs)

    monkeypatch.setattr(web_router.templates, "TemplateResponse", _capture)
    return seen


def _pinned_pub(fake_service, *, visibility="instance", audience="everyone"):
    pub = _ask_pub(fake_service, "Pinned doc", visibility=visibility, audience=audience)
    # Another editor's agent is pinned: its name is resolved server-side
    # for managers, and is exactly what a plain reader must never see.
    fake_service.repo.update_settings(pub["id"], chat_agent_id="agt_theirs")
    return fake_service.repo.get(pub["id"])


@pytest.mark.parametrize("path", ["/artifacts/{ref}/ask", "/artifacts/{ref}"])
def test_a_readers_page_context_and_markup_carry_no_manager_only_field(
    web_client, viewer_headers, owner_headers, fake_service, chat_on, captured_contexts, path
):
    pub = _pinned_pub(fake_service)
    from app.api.artifacts import _MANAGER_ONLY_FIELDS

    r = web_client.get(path.format(ref=pub["id"]), headers=viewer_headers)
    assert r.status_code == 200, r.text
    assert "agt_theirs" not in r.text and "Their Companion" not in r.text
    ctx = captured_contexts[-1]
    assert ctx["template"] in ("artifact_ask.html", "artifact_detail.html")
    for key in _MANAGER_ONLY_FIELDS:
        assert key not in ctx["pub"], key
    # What every reader keeps: the opt-in flags the reader-side surfaces read.
    assert ctx["pub"]["chat_enabled"] is True and "chat_available" in ctx["pub"]

    # The owner (a manager) still gets the pin, by id and name.
    r = web_client.get(path.format(ref=pub["id"]), headers=owner_headers)
    assert r.status_code == 200
    ctx = captured_contexts[-1]
    assert ctx["pub"]["chat_agent_id"] == "agt_theirs" and ctx["pub"]["chat_agent_name"] == "Their Companion"


def test_a_public_link_readers_way_back_is_the_reader_host(
    web_client, viewer_headers, owner_headers, fake_service, chat_on
):
    """`/artifacts/{id}` answers a grantless public-link reader 404, so every
    back link on their page — the header, the refusal state, the script's
    own `refused()` — points at the reader-host URL instead."""
    pub = _ask_pub(fake_service, visibility="public")
    r = web_client.get(f"/artifacts/{pub['share_id']}/ask", headers=viewer_headers)
    assert r.status_code == 200, r.text
    reader_url = fake_service._decorated(pub)["url"]
    assert reader_url.startswith("https://") and f'href="{reader_url}"' in r.text
    assert f'href="/artifacts/{pub["id"]}"' not in r.text
    assert f'data-back-url="{reader_url}"' in r.text
    # The refusal state (chat off) links the same way for that reader.
    fake_service.repo.update_settings(pub["id"], chat_enabled=False)
    r = web_client.get(f"/artifacts/{pub['share_id']}/ask", headers=viewer_headers)
    assert r.status_code == 200 and 'id="ask-frame"' not in r.text
    assert f'href="{reader_url}"' in r.text and f'href="/artifacts/{pub["id"]}"' not in r.text
    # A reader with access of their own keeps the main-origin detail page.
    fake_service.repo.update_settings(pub["id"], chat_enabled=True)
    r = web_client.get(f"/artifacts/{pub['share_id']}/ask", headers=owner_headers)
    assert f'href="/artifacts/{pub["id"]}"' in r.text
    assert f'data-back-url="/artifacts/{pub["id"]}"' in r.text


def test_page_js_goes_back_to_the_pages_own_back_url():
    js = _code(PAGE_JS)
    assert "page.dataset.backUrl" in js
    assert 'back.href = "/artifacts/" + encodeURIComponent(artifactId)' not in js


# ---------------------------------------------------------------------------
# Suggested questions (issue #2983): the page carries the Editor's list as
# JSON for js/artifact_ask.js, plus the chips container and the component
# ---------------------------------------------------------------------------


def test_the_ask_page_carries_the_suggested_questions_as_json(web_client, viewer_headers, fake_service, chat_on):
    pub = _ask_pub(fake_service, "Questions doc")
    fake_service.repo.update_settings(pub["id"], chat_suggested_questions=["Why <b>this</b>?", "How much?"])
    r = web_client.get(f"/artifacts/{pub['id']}/ask", headers=viewer_headers)
    assert r.status_code == 200, r.text
    from bs4 import BeautifulSoup

    page = BeautifulSoup(r.text, "html.parser").select_one("#ask-page")
    assert json.loads(page["data-suggested-questions"]) == ["Why <b>this</b>?", "How much?"]
    assert page.find("b", string="this") is None  # data, not markup (the empty-state note has its own <b>)
    assert 'id="ask-suggested"' in r.text and "sq-chips" in r.text
    assert "js/suggested_questions.js" in r.text and "css/suggested_questions.css" in r.text


def test_the_ask_page_carries_an_empty_list_without_questions(web_client, viewer_headers, fake_service, chat_on):
    pub = _ask_pub(fake_service, "Plain doc")
    r = web_client.get(f"/artifacts/{pub['id']}/ask", headers=viewer_headers)
    from bs4 import BeautifulSoup

    page = BeautifulSoup(r.text, "html.parser").select_one("#ask-page")
    assert page["data-suggested-questions"] == "[]"
    # Attributes stay separated — a whitespace-stripping Jinja comment once
    # glued this one onto `data-brand`.
    assert 'data-brand="Agnes"\n' in r.text or 'data-brand="Agnes" ' in r.text


HOSTILE_QUESTIONS = [
    'He said "hi" onmouseover=alert(document.domain) x',
    'x" onmouseover="alert(1)',
    "</script><b>bold</b><img src=x onerror=alert(1)>",
    "it's 'quoted' & <escaped>",
    "'/><script>alert(1)</script>",
]


def test_hostile_questions_stay_data_and_never_become_markup(web_client, viewer_headers, fake_service, chat_on):
    """Review round (XSS): the questions are author text carried in an
    attribute. Parsed with an HTML parser — not substring checks — the
    attribute must give back the EXACT list, and no element on the page may
    carry an event handler or any attribute the markup did not write."""
    from bs4 import BeautifulSoup

    pub = _ask_pub(fake_service, "Hostile doc")
    fake_service.repo.update_settings(pub["id"], chat_suggested_questions=list(HOSTILE_QUESTIONS))
    r = web_client.get(f"/artifacts/{pub['id']}/ask", headers=viewer_headers)
    assert r.status_code == 200, r.text
    soup = BeautifulSoup(r.text, "html.parser")

    pages = soup.select("#ask-page")
    assert len(pages) == 1
    page = pages[0]
    assert json.loads(page["data-suggested-questions"]) == HOSTILE_QUESTIONS
    # The attribute did not terminate early: every other data-* the markup
    # writes is still there, and nothing else was added.
    assert set(page.attrs) == {
        "id",
        "class",
        "data-artifact-id",
        "data-ref",
        "data-share-id",
        "data-back-url",
        "data-version",
        "data-head-version",
        "data-reader-url",
        "data-reader-origin",
        "data-brand",
        "data-suggested-questions",
    }
    handlers = [(el.name, a) for el in soup.find_all(True) for a in el.attrs if a.lower().startswith("on")]
    assert handlers == []
    # No script or image the questions could have smuggled in.
    assert not [el for el in soup.find_all("script") if "alert" in (el.string or "")]
    assert soup.find("img", src="x") is None
    assert soup.find("b", string="bold") is None
