"""Artifact detail page polish (PO feedback, 2026-09-23).

Collapsible panels with a one-line status, paged long lists ("Show 10 more ·
Show all (N)"), version-row actions folded into a row menu, choice cards
clickable as a whole, and the backing account's own page for an admin.
Same faked-service fixtures as `tests/test_artifacts_web.py`.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_artifacts_web import (  # noqa: F401 — pytest fixtures
    _make_pub,
    fake_comments_repo,
    fake_config,
    fake_repo,
    fake_service,
    owner_headers,
    viewer_headers,
    web_client,
)


def _section(text: str, section_id: str) -> str:
    return text.split(f'id="{section_id}"', 1)[1].split("</section>", 1)[0]


def _section_tag(text: str, section_id: str) -> str:
    """The opening `<section …>` tag plus its title row."""
    before, after = text.split(f'id="{section_id}"', 1)
    return before.rsplit("<section", 1)[1] + after.split("</h2>", 1)[0]


def _add_versions(fake_repo, pub_id: str, numbers) -> None:  # noqa: F811
    base = dict(fake_repo._versions[(pub_id, 1)])
    for n in numbers:
        fake_repo._versions[(pub_id, n)] = dict(base, number=n, state="live", note=f"note {n}")


# -- collapsible panels ------------------------------------------------------


def test_every_panel_header_is_a_collapse_toggle_with_a_status(web_client, owner_headers, fake_service):  # noqa: F811
    pub = _make_pub(fake_service, "Collapsible doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    for section_id, key in (
        ("pd-access", "artifact-access"),
        ("pd-versions", "artifact-versions"),
        ("pd-feedback-section", "artifact-feedback"),
        ("pd-invitations", "artifact-invitations"),
        ("pd-settings", "artifact-settings"),
        ("pd-data", "artifact-data"),
        ("pd-analytics", "artifact-analytics"),
        ("pd-notifications", "artifact-notifications"),
    ):
        head = _section_tag(text, section_id)
        assert f'data-collapse-key="{key}"' in head, section_id
        assert '<button type="button" class="detail-section__toggle" aria-expanded=' in head, section_id
        assert "data-section-status" in head, section_id
    assert "js/detail_sections.js" in text
    # Open by default: what a visitor came for.
    for section_id in ("pd-access", "pd-versions"):
        head = _section_tag(text, section_id)
        assert 'aria-expanded="true"' in head and "is-collapsed" not in head, section_id
    # Collapsed by default while there is nothing to show.
    for section_id in ("pd-settings", "pd-notifications", "pd-analytics", "pd-invitations"):
        head = _section_tag(text, section_id)
        assert "is-collapsed" in head and 'aria-expanded="false"' in head, section_id
    # The one-line status a collapsed row keeps.
    assert "1 · head v1" in _section_tag(text, "pd-versions")
    assert "none active" in _section_tag(text, "pd-invitations")
    assert "No live data" in _section_tag(text, "pd-data")


def test_transfer_ownership_is_collapsed_for_an_admin(web_client, fake_service, seeded_app):  # noqa: F811
    pub = _make_pub(fake_service, "Admin doc", actor_id="admin1")
    admin = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
    head = _section_tag(web_client.get(f"/artifacts/{pub['id']}", headers=admin).text, "pd-transfer")
    assert "is-collapsed" in head and 'data-collapse-key="artifact-transfer"' in head


def test_collapse_state_is_remembered_per_panel_not_per_artifact():
    js = Path("app/web/static/js/detail_sections.js").read_text(encoding="utf-8")
    assert '"agnes.section."' in js and "localStorage" in js
    assert "try {" in js  # storage failures fall back to the default


# -- paged lists -------------------------------------------------------------


def test_versions_show_head_plus_nine_newest_then_a_pager(web_client, owner_headers, fake_service, fake_repo):  # noqa: F811
    pub = _make_pub(fake_service, "Long history")
    _add_versions(fake_repo, pub["id"], range(2, 15))  # the head stays v1
    body = _section(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text, "pd-versions")
    rows = body.split('<tr data-version="')[1:]
    shown = sorted(int(r.split('"', 1)[0]) for r in rows if "data-paged-out" not in r.split(">", 1)[0])
    hidden = sorted(int(r.split('"', 1)[0]) for r in rows if "data-paged-out" in r.split(">", 1)[0])
    # The head (v1, the oldest here) plus the nine newest.
    assert shown == [1, 6, 7, 8, 9, 10, 11, 12, 13, 14]
    assert hidden == [2, 3, 4, 5]
    assert 'data-pager-for="pd-versions-tbody"' in body
    assert "Showing 10 of 14" in body and "Show 4 more" in body and "Show all (14)" in body
    assert "14 · head v1" in body


def test_ten_versions_have_no_pager(web_client, owner_headers, fake_service, fake_repo):  # noqa: F811
    pub = _make_pub(fake_service, "Short history")
    _add_versions(fake_repo, pub["id"], range(2, 11))
    body = _section(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text, "pd-versions")
    assert "data-pager-for" not in body and "data-paged-out" not in body


def test_version_row_keeps_compare_visible_and_the_rest_in_a_row_menu(
    web_client,
    owner_headers,
    fake_service,
    fake_repo,  # noqa: F811
):
    pub = _make_pub(fake_service, "Menu doc")
    _add_versions(fake_repo, pub["id"], [2])
    body = _section(web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text, "pd-versions")
    row = body.split('<tr data-version="2"', 1)[1].split("</tr>", 1)[0]
    visible, rest = row.split('<details class="pd-rowmenu">', 1)
    menu = rest.split("</details>", 1)[0]
    assert 'data-pub-action="compare"' in visible
    assert 'aria-label="More actions for v2"' in menu
    assert 'data-pub-action="pin"' in menu and 'data-pub-action="delete-version"' in menu
    assert 'data-pub-action="pin"' not in visible and 'data-pub-action="delete-version"' not in visible


def test_a_reader_gets_no_row_menu(web_client, viewer_headers, fake_service, fake_repo):  # noqa: F811
    pub = _make_pub(fake_service, "Reader doc")
    _add_versions(fake_repo, pub["id"], [2])
    body = _section(web_client.get(f"/artifacts/{pub['id']}", headers=viewer_headers).text, "pd-versions")
    assert "pd-rowmenu" not in body and 'data-pub-action="compare"' in body


def test_guest_invitations_page_after_ten(web_client, owner_headers, fake_service):  # noqa: F811
    pub = _make_pub(fake_service, "Guests doc")
    for i in range(12):
        fake_service.create_invitation(actor={"id": "analyst1"}, publication_id=pub["id"], name=f"Guest {i}")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    body = _section(text, "pd-invitations")
    assert body.count("data-paged-out") == 2
    assert 'data-pager-for="pd-invitations-tbody"' in body and "Show all (12)" in body
    head = _section_tag(text, "pd-invitations")
    assert "12 active" in head and "is-collapsed" not in head


def test_script_filled_lists_page_through_the_shared_helper():
    pubs = Path("app/web/static/js/publications.js").read_text(encoding="utf-8")
    watch = Path("app/web/static/js/artifact_watch.js").read_text(encoding="utf-8")
    shared = Path("app/web/static/js/detail_sections.js").read_text(encoding="utf-8")
    assert "window.AgnesDetailSections = {" in shared
    # Data queries and readers (tbody), feedback (list); the Webhooks table
    # and a reader's watch list live in artifact_watch.js.
    assert pubs.count("paginate(tbody)") >= 2 and pubs.count("paginate(list)") >= 2
    assert "paginate(tbody)" in watch and "AgnesDetailSections.paginate(list)" in watch
    # That script also owns the section's header status ("2 webhooks" / "Watching").
    assert 'setStatus("pd-notifications"' in watch
    assert "innerHTML" not in shared


# -- whole-card choices --------------------------------------------------------


def test_choice_cards_are_clickable_as_a_whole(web_client, owner_headers, fake_service):  # noqa: F811
    pub = _make_pub(fake_service, "Cards doc")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    for group in ("pd-data-mode", "pd-access-reach"):
        fieldset = text.split(f'id="{group}"', 1)[1].split("</fieldset>", 1)[0]
        assert fieldset.count("-card=") == 3, group  # data-mode-card / data-reach-card
        assert fieldset.count('type="radio"') == 3, group
    assert ".pd-mode { cursor: pointer; }" in text
    js = Path("app/web/static/js/publications.js").read_text(encoding="utf-8")
    assert 'page.querySelectorAll(".pd-mode")' in js and "radio.click()" in js


# -- the backing account's own page, for an admin ------------------------------


def _with_account(monkeypatch, *, unoffered: int):
    from app.web import router as web_router

    monkeypatch.setattr(
        web_router,
        "_artifact_backing_accounts",
        lambda: [{"id": "svc1", "name": "svc-finance", "email": "svc@example.com", "audience_names": ["Finance"]}],
    )
    monkeypatch.setattr(web_router, "_artifact_unoffered_service_accounts", lambda offered: unoffered)


def test_admin_gets_the_account_page_and_the_not_enabled_count(web_client, seeded_app, fake_service, monkeypatch):  # noqa: F811
    _with_account(monkeypatch, unoffered=2)
    pub = _make_pub(fake_service, "Account doc", actor_id="admin1")
    fake_service.repo.update_settings(pub["id"], data_mode="shared", data_identity_user_id="svc1")
    admin = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
    body = _section(web_client.get(f"/artifacts/{pub['id']}", headers=admin).text, "pd-data")
    assert 'id="pd-data-identity-open"' in body
    assert 'href="/admin/users/svc1" target="_blank" rel="noopener"' in body
    assert "Only accounts an admin enabled for artifacts" in body
    assert "2 other service accounts are not enabled" in body
    assert 'href="/admin/users#sa-table"' in body


def test_non_admin_manager_sees_the_account_but_no_admin_links(web_client, owner_headers, fake_service, monkeypatch):  # noqa: F811
    _with_account(monkeypatch, unoffered=5)
    pub = _make_pub(fake_service, "Account doc")
    fake_service.repo.update_settings(pub["id"], data_mode="shared", data_identity_user_id="svc1")
    text = web_client.get(f"/artifacts/{pub['id']}", headers=owner_headers).text
    body = _section(text, "pd-data")
    assert "svc-finance" in body and "Only accounts an admin enabled for artifacts" in body
    assert "pd-data-identity-open" not in body and "/admin/users" not in body
    assert "not enabled" not in body
    assert "data-reach-account" not in text


def test_empty_account_list_still_points_an_admin_to_service_accounts(
    web_client,
    seeded_app,
    fake_service,
    monkeypatch,  # noqa: F811
):
    from app.web import router as web_router

    monkeypatch.setattr(web_router, "_artifact_backing_accounts", list)
    monkeypatch.setattr(web_router, "_artifact_unoffered_service_accounts", lambda offered: 3)
    pub = _make_pub(fake_service, "No account", actor_id="admin1")
    admin = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
    body = _section(web_client.get(f"/artifacts/{pub['id']}", headers=admin).text, "pd-data")
    assert "Ask an admin to allow a technical account for artifacts" in body
    assert "3 other service accounts are not enabled" in body and 'href="/admin/users#sa-table"' in body


def test_reach_card_links_the_account_name_for_an_admin_only(web_client, seeded_app, fake_service, monkeypatch):  # noqa: F811
    from app.artifacts import reach_summary

    _with_account(monkeypatch, unoffered=0)
    monkeypatch.setenv("AGNES_INSTANCE_THEME", "paper")
    real = reach_summary.reach_summary_for

    def _with_named_account(pub, **kw):
        out = real(pub, **kw)
        out["data"] = {
            "text": "Same numbers for everyone, fetched as the technical account svc-finance.",
            "account_name": "svc-finance",
            "account_id": "svc1",
        }
        return out

    monkeypatch.setattr(reach_summary, "reach_summary_for", _with_named_account)
    pub = _make_pub(fake_service, "Account doc", actor_id="admin1")
    admin = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
    card = web_client.get(f"/artifacts/{pub['id']}", headers=admin).text.split('id="pd-reach-data"', 1)[1]
    card = card.split("</span>", 1)[0]
    assert '<a href="/admin/users/svc1" target="_blank" rel="noopener" data-reach-account>svc-finance</a>' in card
    assert card.endswith("svc-finance</a>.")
