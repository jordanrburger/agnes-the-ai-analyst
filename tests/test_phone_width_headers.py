from __future__ import annotations

from tests import test_phone_width_layout as _phone

PHONE = _phone.PHONE
browser = _phone.browser
open_page = _phone.open_page

LONG_NAME = "Sponsor diligence and carve-out readiness working papers for the 2026 portfolio review"
UNBROKEN_NAME = "Technology_due_diligence_scoring_rubric_with_weights_and_red_flags_FINAL_v7"

_HEADER_LAYOUT = """(sel) => {
    const vw = window.innerWidth;
    const box = (el) => { const r = el.getBoundingClientRect(); return {l: r.left, r: r.right, t: r.top, b: r.bottom}; };
    const visible = (el) => el.offsetParent !== null && el.getBoundingClientRect().width > 0;
    const heads = [...document.querySelectorAll(sel.head)].filter(visible);
    return {
        overflow: document.documentElement.scrollWidth - vw,
        vw,
        heads: heads.map((head) => {
            const title = [...head.querySelectorAll(sel.title)].find(visible);
            const actions = [...head.querySelectorAll(sel.actions)].filter(visible).filter((a) => !title.contains(a));
            return {title: box(title), actions: actions.map(box), text: title.textContent.trim().slice(0, 40)};
        }),
    };
}"""


def _overlaps(a: dict, b: dict) -> bool:
    return a["l"] < b["r"] - 1 and b["l"] < a["r"] - 1 and a["t"] < b["b"] - 1 and b["t"] < a["b"] - 1


def _assert_headers_fit(layout: dict, expect_actions: bool) -> None:
    assert layout["overflow"] <= 0, layout
    assert layout["heads"], layout
    for head in layout["heads"]:
        assert head["title"]["r"] <= layout["vw"] + 1, head
        assert not [a for a in head["actions"] if _overlaps(head["title"], a)], head
        assert all(a["r"] <= layout["vw"] + 1 for a in head["actions"]), head
    if expect_actions:
        assert any(head["actions"] for head in layout["heads"]), layout


def _collection(client, token: str, name: str) -> dict:
    created = client.post(
        "/api/collections", json={"name": name, "description": "Memos"}, headers={"Authorization": f"Bearer {token}"}
    )
    assert created.status_code == 201, created.text
    return created.json()


def test_detail_hero_title_fits_a_phone(open_page, seeded_app):
    token = seeded_app["analyst_token"]
    col = _collection(seeded_app["client"], token, LONG_NAME)

    page = open_page(f"/library/{col['slug']}", PHONE, token)
    page.wait_for_selector(".detail-hero h1")
    page.wait_for_load_state("networkidle")

    layout = page.evaluate(
        _HEADER_LAYOUT,
        {"head": ".detail-hero", "title": "h1", "actions": ".detail-hero__actions a, .detail-hero__actions button"},
    )
    _assert_headers_fit(layout, expect_actions=False)


def test_index_page_head_fits_a_phone(open_page, seeded_app):
    token = seeded_app["analyst_token"]
    _collection(seeded_app["client"], token, LONG_NAME)

    page = open_page("/_legacy/library", PHONE, token)
    page.wait_for_selector(".lib-table")
    page.wait_for_load_state("networkidle")

    layout = page.evaluate(_HEADER_LAYOUT, {"head": ".idx-head", "title": "h1", "actions": "a.btn, button"})
    _assert_headers_fit(layout, expect_actions=False)


def test_admin_card_headers_stay_left_aligned_rows_on_a_phone(open_page, seeded_app):
    page = open_page("/_legacy/admin/prompts?tab=repo", PHONE, seeded_app["admin_token"])
    page.wait_for_selector(".iw-card header")
    page.wait_for_load_state("networkidle")

    layout = page.evaluate(_HEADER_LAYOUT, {"head": ".iw-card header", "title": "h3", "actions": "a, button"})
    _assert_headers_fit(layout, expect_actions=False)
    styles = page.evaluate(
        """() => [...document.querySelectorAll('.iw-card header')].map((h) => {
            const cs = getComputedStyle(h);
            return [cs.flexDirection, cs.textAlign];
        })"""
    )
    assert styles and all(s == ["row", "start"] for s in styles), styles


def test_react_page_header_breaks_an_unbroken_title_on_a_phone(open_page, seeded_app):
    page = open_page("/_legacy/library", PHONE, seeded_app["analyst_token"])
    page.wait_for_load_state("networkidle")
    page.evaluate(
        """(title) => {
            const host = document.createElement('div');
            host.id = 'agnes-spa';
            host.innerHTML = `
              <section class="page-header page-header--plain page-header--with-actions">
                <div class="page-header__main">
                  <a class="page-header__back" href="#"><span aria-hidden="true">←</span> All packages</a>
                  <h1 class="page-header__title"></h1>
                  <p class="page-header__subtitle">Bundles of tables granted to groups as one unit.</p>
                </div>
                <div class="page-header__actions"><button type="button" class="btn">New package</button></div>
              </section>`;
            host.querySelector('h1').textContent = title;
            document.querySelector('main').prepend(host);
        }""",
        UNBROKEN_NAME,
    )

    layout = page.evaluate(
        _HEADER_LAYOUT,
        {"head": "#agnes-spa .page-header", "title": ".page-header__title", "actions": ".page-header__actions button"},
    )
    _assert_headers_fit(layout, expect_actions=True)
