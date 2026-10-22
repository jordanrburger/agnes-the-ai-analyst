from __future__ import annotations

import uuid

import pytest

from tests import test_phone_width_layout as _phone

PHONE = _phone.PHONE
TABLET = _phone.TABLET
browser = _phone.browser
open_page = _phone.open_page

DESKTOP = {"width": 1440, "height": 900}
LONG_COLLECTION = "Sponsor diligence and carve-out readiness working papers for the 2026 portfolio review"
LONG_DESCRIPTION = (
    "Every memo, checklist and template the deal team uses before an LOI, grouped by workstream, "
    "with the superseded versions kept for audit."
)
UNBROKEN_COLLECTION = "Technology_due_diligence_scoring_rubric_with_weights_and_red_flags_FINAL_v7"

_SCROLL_OVERFLOW = "document.documentElement.scrollWidth - window.innerWidth"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _collection(client, token: str, name: str, description: str | None = None) -> dict:
    created = client.post("/api/collections", json={"name": name, "description": description}, headers=_auth(token))
    assert created.status_code == 201, created.text
    return created.json()






@pytest.fixture
def chat_enabled(seeded_app):
    from app.chat.config import ChatConfig
    from app.chat.persistence import ChatRepository
    from src.db import get_system_db
    from src.repositories import resource_grants_repo, use_pg, user_group_members_repo, user_groups_repo

    state = seeded_app["client"].app.state
    previous = (getattr(state, "chat_config", None), getattr(state, "chat_repo", None))
    state.chat_config = ChatConfig(enabled=True)
    state.chat_repo = ChatRepository(None if use_pg() else get_system_db())
    group = user_groups_repo().create(name="phone-width-chat", created_by="test")
    user_group_members_repo().add_member("analyst1", group["id"], source="admin")
    resource_grants_repo().create(group_id=group["id"], resource_type="chat", resource_id="chat")
    yield seeded_app
    state.chat_config, state.chat_repo = previous


def _file_page(client, token: str, filename: str) -> str:
    col = _collection(client, token, LONG_COLLECTION, LONG_DESCRIPTION)
    uploaded = client.post(
        f"/api/collections/{col['id']}/files",
        files=[("files", (filename, b"# Rubric\n\nWeights and red flags.\n", "text/markdown"))],
        headers=_auth(token),
    )
    assert uploaded.status_code == 201, uploaded.text
    body = uploaded.json()
    rows = body if isinstance(body, list) else body.get("files", body.get("items", []))
    return f"/library/{col['slug']}/f/{rows[0]['file_id']}"


def _open_detail(open_page, path: str, viewport: dict, token: str):
    page = open_page(path, viewport, token)
    page.wait_for_selector(".detail-hero__actions .detail-ask")
    page.wait_for_load_state("networkidle")
    return page


_HERO = """() => {
    const h1 = document.querySelector('.detail-hero__title-row h1').getBoundingClientRect();
    const actions = document.querySelector('.detail-hero__actions').getBoundingClientRect();
    const icon = document.querySelector('.detail-hero__icon').getBoundingClientRect();
    const body = document.querySelector('.detail-hero__body').getBoundingClientRect();
    return {iconTop: icon.top, bodyTop: body.top, h1Top: h1.top, h1Bottom: h1.bottom, h1Right: h1.right, h1Width: h1.width,
            actionsTop: actions.top, actionsLeft: actions.left, vw: window.innerWidth};
}"""


@pytest.mark.parametrize("name", [LONG_COLLECTION, UNBROKEN_COLLECTION], ids=["words", "unbroken"])
def test_detail_header_puts_actions_under_the_title_on_a_phone(open_page, chat_enabled, name):
    col = _collection(chat_enabled["client"], chat_enabled["analyst_token"], name, LONG_DESCRIPTION)
    page = _open_detail(open_page, f"/library/{col['slug']}", PHONE, chat_enabled["analyst_token"])

    hero = page.evaluate(_HERO)
    assert page.evaluate(_SCROLL_OVERFLOW) <= 0
    assert hero["actionsTop"] >= hero["h1Bottom"]
    assert hero["h1Right"] <= hero["vw"]
    assert hero["h1Width"] >= hero["vw"] * 0.6
    assert abs(hero["bodyTop"] - hero["iconTop"]) <= 1


def test_file_header_fits_its_full_action_set_on_a_phone(open_page, chat_enabled):
    path = _file_page(chat_enabled["client"], chat_enabled["analyst_token"], UNBROKEN_COLLECTION + ".md")
    page = _open_detail(open_page, path, PHONE, chat_enabled["analyst_token"])

    hero = page.evaluate(_HERO)
    controls = page.evaluate(
        """() => [...document.querySelectorAll('.detail-hero__actions > *')].filter(e => e.offsetParent).map(e => {
            const r = e.getBoundingClientRect(); return {left: r.left, right: r.right}; })"""
    )
    assert len(controls) >= 3
    assert page.evaluate(_SCROLL_OVERFLOW) <= 0
    assert hero["actionsTop"] >= hero["h1Bottom"]
    assert hero["h1Right"] <= hero["vw"]
    assert all(c["left"] >= 0 and c["right"] <= hero["vw"] for c in controls)


def test_collection_file_search_is_16px_on_a_phone_so_ios_does_not_zoom(open_page, chat_enabled):
    col = _collection(chat_enabled["client"], chat_enabled["analyst_token"], LONG_COLLECTION)
    page = open_page(f"/library/{col['slug']}", PHONE, chat_enabled["analyst_token"])
    page.wait_for_selector(".files-search__row .search-input", state="attached")

    sizes = page.evaluate(
        "() => [...document.querySelectorAll('.files-search__row .search-input')].map(e => getComputedStyle(e).fontSize)"
    )
    assert len(sizes) == 2 and all(size == "16px" for size in sizes), sizes


@pytest.mark.parametrize("viewport", [TABLET, DESKTOP], ids=["768", "1440"])
def test_file_header_keeps_unbroken_names_inside_wider_screens(open_page, chat_enabled, viewport):
    path = _file_page(chat_enabled["client"], chat_enabled["analyst_token"], UNBROKEN_COLLECTION + ".md")
    page = _open_detail(open_page, path, viewport, chat_enabled["analyst_token"])

    hero = page.evaluate(_HERO)
    assert page.evaluate(_SCROLL_OVERFLOW) <= 0
    assert hero["h1Right"] <= hero["actionsLeft"] + 1 or hero["actionsTop"] >= hero["h1Bottom"]


@pytest.mark.parametrize("viewport", [TABLET, DESKTOP], ids=["768", "1440"])
@pytest.mark.parametrize("name", ["Board packs", UNBROKEN_COLLECTION], ids=["short", "unbroken"])
def test_collection_header_keeps_actions_beside_the_title_on_wider_screens(open_page, chat_enabled, viewport, name):
    col = _collection(chat_enabled["client"], chat_enabled["analyst_token"], name)
    page = _open_detail(open_page, f"/library/{col['slug']}", viewport, chat_enabled["analyst_token"])

    hero = page.evaluate(_HERO)
    assert page.evaluate(_SCROLL_OVERFLOW) <= 0
    assert hero["actionsTop"] < hero["h1Bottom"]
    assert hero["actionsLeft"] >= hero["h1Right"] - 1




def test_how_it_works_contents_bar_is_one_row_on_a_phone(open_page, seeded_app):
    page = open_page("/how-it-works", PHONE, seeded_app["analyst_token"])
    page.wait_for_selector("#hiw-toc")
    page.wait_for_load_state("networkidle")

    bar = page.evaluate(
        """() => {
            const toc = document.getElementById('hiw-toc');
            const ol = toc.querySelector('ol');
            const tops = new Set([...ol.querySelectorAll('a')].map(a => Math.round(a.getBoundingClientRect().top)));
            return {height: toc.getBoundingClientRect().height, rows: tops.size, scrolls: ol.scrollWidth > ol.clientWidth,
                    position: getComputedStyle(toc).position};
        }"""
    )
    assert page.evaluate(_SCROLL_OVERFLOW) <= 0
    assert bar["rows"] == 1
    assert bar["height"] <= 60
    assert bar["scrolls"] is True
    assert bar["position"] != "sticky"


def test_legacy_header_rule_no_longer_centres_page_headers_on_a_phone(open_page, seeded_app):
    page = open_page("/_legacy/admin/users/analyst1", PHONE, seeded_app["admin_token"])
    page.wait_for_selector(".ud-head")
    page.wait_for_load_state("networkidle")

    head = page.evaluate(
        """() => { const h = document.querySelector('.ud-head'); const cs = getComputedStyle(h);
            return {dir: cs.flexDirection, align: cs.textAlign}; }"""
    )
    assert head["dir"] != "column" or head["align"] != "center"


@pytest.fixture
def chat_list(chat_enabled):
    from app.chat.types import Surface
    from src.repositories import chat_message_repo, chat_session_repo

    for title in (
        "Quarterly revenue reconciliation for the EMEA region and every other region",
        "Why did churn spike in September?",
    ):
        session = chat_session_repo().create_session(user_email="admin@test.com", surface=Surface.WEB, title=title)
        chat_message_repo().append_message(session_id=session.id, role="user", content=title)
    return chat_enabled




