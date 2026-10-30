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
    text = web_client.get(f"/_legacy/artifacts/{pub['id']}", headers=owner_headers).text
    for section_id, key in (
        ("pd-access", "artifact-access"),
        ("pd-versions", "artifact-versions"),
        ("pd-comments-section", "artifact-comments"),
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
    for section_id in ("pd-settings", "pd-notifications", "pd-analytics"):
        head = _section_tag(text, section_id)
        assert "is-collapsed" in head and 'aria-expanded="false"' in head, section_id
    # The one-line status a collapsed row keeps.
    assert "1 · current version v1" in _section_tag(text, "pd-versions")
    assert "none open" in _section_tag(text, "pd-comments-section")
    assert "Draft" in _section_tag(text, "pd-settings") and "reader menu" not in _section_tag(text, "pd-settings")
    assert 'id="pd-invitations"' not in text
    assert "No live data" in _section_tag(text, "pd-data")


# -- paged lists -------------------------------------------------------------


def test_ten_versions_have_no_pager(web_client, owner_headers, fake_service, fake_repo):  # noqa: F811
    pub = _make_pub(fake_service, "Short history")
    _add_versions(fake_repo, pub["id"], range(2, 11))
    body = _section(web_client.get(f"/_legacy/artifacts/{pub['id']}", headers=owner_headers).text, "pd-versions")
    assert "data-pager-for" not in body and "data-paged-out" not in body


# -- whole-card choices --------------------------------------------------------


def test_choice_cards_are_clickable_as_a_whole(web_client, owner_headers, fake_service):  # noqa: F811
    pub = _make_pub(fake_service, "Cards doc")
    text = web_client.get(f"/_legacy/artifacts/{pub['id']}", headers=owner_headers).text
    for group in ("pd-data-mode", "pd-access-reach"):
        fieldset = text.split(f'id="{group}"', 1)[1].split("</fieldset>", 1)[0]
        assert fieldset.count("-card=") == 3, group  # data-mode-card / data-reach-card
        assert fieldset.count('type="radio"') == 3, group
    assert ".pd-mode { cursor: pointer; }" in text
    js = Path("app/web/static/js/artifacts.js").read_text(encoding="utf-8")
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


def test_non_admin_manager_sees_the_account_but_no_admin_links(web_client, owner_headers, fake_service, monkeypatch):  # noqa: F811
    _with_account(monkeypatch, unoffered=5)
    pub = _make_pub(fake_service, "Account doc")
    fake_service.repo.update_settings(pub["id"], data_mode="shared", data_identity_user_id="svc1")
    text = web_client.get(f"/_legacy/artifacts/{pub['id']}", headers=owner_headers).text
    body = _section(text, "pd-data")
    assert "svc-finance" in body and "Only accounts an admin enabled for artifacts" in body
    assert "pd-data-identity-open" not in body and "/admin/users" not in body
    assert "not enabled" not in body
    assert "data-reach-account" not in text
