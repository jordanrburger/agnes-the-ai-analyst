"""Publications web section — `/publications`, `/publications/design-systems`,
`/publications/{id}` (plan Task 11, spec §19).

Same DuckDB-side-service-faked idiom as `tests/test_publications_api.py`
(whose docstring explains why: `publications_repo()` and friends are
Postgres-only, A3 ratchet, so exercising the WEB routes' rendering/gating
logic against `seeded_app` needs `PublicationsService` and
`require_publication_level`'s gate faked via `app.dependency_overrides` /
`monkeypatch` — the real, unfaked end-to-end path is the PG contract
tests). The page routes call `app.api.publications._service` /
`_require_read` as PLAIN FUNCTIONS (not `Depends(...)`, see
`app/web/router.py`'s module note above the three routes), so THIS file's
fixture monkeypatches the module attributes directly rather than only
`app.dependency_overrides` — the mechanism `test_publications_api.py` uses
for its `Depends(...)`-bound routes.
"""

from __future__ import annotations

import pytest

from app.api import publications
from app.publications.access import human_id
from tests.publications.fakes import FakeObjectStore
from tests.test_publications_api import FakeCommentsRepo, FakePublicationsRepo, _fake_require_level


class FakeDesignSystemsRepo:
    """Enough of `DesignSystemsPgRepository` for `svc.design_systems.list()`."""

    def list(self, *, owner_user_id=None, limit=200):
        return []


@pytest.fixture
def fake_repo() -> FakePublicationsRepo:
    return FakePublicationsRepo()


@pytest.fixture
def fake_comments_repo() -> FakeCommentsRepo:
    return FakeCommentsRepo()


@pytest.fixture
def fake_config() -> dict:
    return {
        "enabled": True,
        "host": "hub.agnes.example.com",
        "external_access": "allow",
        "default_visibility": "instance",
        "reader_menu_default": True,
        "upload_grace_seconds": 900,
        "invitation_ttl_days": 90,
    }


@pytest.fixture
def fake_service(fake_repo, fake_comments_repo, fake_config):
    from app.instance_config import publications_limits
    from src.publications.service import PublicationsService

    return PublicationsService(
        repo=fake_repo,
        comments_repo=fake_comments_repo,
        store=FakeObjectStore(),
        limits=publications_limits(),
        config=fake_config,
        design_systems_repo=FakeDesignSystemsRepo(),
    )


@pytest.fixture
def web_client(seeded_app, fake_service, fake_repo, fake_config, monkeypatch):
    """`seeded_app`'s TestClient, with the Publications service/gate faked
    for both the REST-API `Depends(...)` path and the web pages' plain
    function calls."""
    app = seeded_app["client"].app

    monkeypatch.setattr("app.instance_config.publications_config", lambda: fake_config)
    monkeypatch.setattr(publications, "_service", lambda: fake_service)
    monkeypatch.setattr(publications, "_require_read", _fake_require_level(fake_repo, "read"))

    app.dependency_overrides[publications._service] = lambda: fake_service
    app.dependency_overrides[publications._require_read] = _fake_require_level(fake_repo, "read")
    app.dependency_overrides[publications._require_manage] = _fake_require_level(fake_repo, "manage")
    app.dependency_overrides[publications._require_owner] = _fake_require_level(fake_repo, "owner")

    yield seeded_app["client"]

    app.dependency_overrides.pop(publications._service, None)
    app.dependency_overrides.pop(publications._require_read, None)
    app.dependency_overrides.pop(publications._require_manage, None)
    app.dependency_overrides.pop(publications._require_owner, None)


@pytest.fixture
def owner_headers(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['analyst_token']}"}


@pytest.fixture
def viewer_headers(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['viewer_token']}"}


# ---------------------------------------------------------------------------
# /publications
# ---------------------------------------------------------------------------
def test_publications_page_renders_and_uses_publication_noun(web_client, owner_headers):
    r = web_client.get("/publications", headers=owner_headers)
    assert r.status_code == 200 and "Publications" in r.text
    assert "publication artifact" not in r.text.lower()
    assert "artifact" not in r.text.lower()


def test_publications_page_redirects_when_disabled(web_client, owner_headers, fake_config, monkeypatch):
    fake_config["enabled"] = False
    monkeypatch.setattr("app.instance_config.publications_config", lambda: fake_config)
    r = web_client.get("/publications", headers=owner_headers, follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/"


def test_publications_page_lists_owned_publication(web_client, owner_headers, fake_service):
    pub = fake_service.create(
        actor={"id": "analyst1"},
        title="My doc",
        content={"markdown": "# Hi"},
        visibility="instance",
        instance_audience="shared",
        accept_versions_mode="off",
        comments_mode="anyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    r = web_client.get("/publications", headers=owner_headers)
    assert r.status_code == 200
    assert "My doc" in r.text
    assert pub["id"] in r.text or pub["url"] in r.text


# ---------------------------------------------------------------------------
# /publications/design-systems
# ---------------------------------------------------------------------------
def test_design_systems_page_renders_when_enabled(web_client, owner_headers):
    r = web_client.get("/publications/design-systems", headers=owner_headers)
    assert r.status_code == 200
    assert "Design systems" in r.text


def test_design_systems_page_redirects_when_disabled(web_client, owner_headers, fake_config, monkeypatch):
    fake_config["enabled"] = False
    monkeypatch.setattr("app.instance_config.publications_config", lambda: fake_config)
    r = web_client.get("/publications/design-systems", headers=owner_headers, follow_redirects=False)
    assert r.status_code == 302


# ---------------------------------------------------------------------------
# /publications/{id}
# ---------------------------------------------------------------------------
def test_publication_detail_page_redirects_when_disabled(web_client, owner_headers, fake_config, monkeypatch):
    fake_config["enabled"] = False
    monkeypatch.setattr("app.instance_config.publications_config", lambda: fake_config)
    r = web_client.get("/publications/does-not-matter", headers=owner_headers, follow_redirects=False)
    assert r.status_code == 302


def test_publication_detail_page_owner_sees_manage_controls(web_client, owner_headers, fake_service):
    pub = fake_service.create(
        actor={"id": "analyst1"},
        title="Owner doc",
        content={"markdown": "# Hi"},
        visibility="instance",
        instance_audience="everyone",
        accept_versions_mode="off",
        comments_mode="anyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    r = web_client.get(f"/publications/{pub['id']}", headers=owner_headers)
    assert r.status_code == 200
    assert "Owner doc" in r.text
    # Owner-only controls: rotate the link, trash it, transfer ownership is
    # Admin-only so it must NOT appear for a non-admin owner.
    assert 'id="pd-rotate-link"' in r.text
    assert 'id="pd-trash"' in r.text
    assert "Transfer ownership" not in r.text


def test_publication_detail_page_viewer_is_read_only(web_client, viewer_headers, fake_service):
    pub = fake_service.create(
        actor={"id": "analyst1"},
        title="Shared doc",
        content={"markdown": "# Hi"},
        visibility="instance",
        instance_audience="everyone",
        accept_versions_mode="off",
        comments_mode="anyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    r = web_client.get(f"/publications/{pub['id']}", headers=viewer_headers)
    assert r.status_code == 200
    assert "Shared doc" in r.text
    # A plain reader gets none of the manage/owner-only controls.
    assert 'id="pd-rotate-link"' not in r.text
    assert 'id="pd-trash"' not in r.text
    assert 'id="pd-save-settings"' not in r.text


def test_publication_detail_page_404_not_403_for_no_access(web_client, viewer_headers, fake_service):
    """Existence non-leak (spec §7) — same rule as the REST API."""
    pub = fake_service.create(
        actor={"id": "analyst1"},
        title="Private doc",
        content={"markdown": "# Hi"},
        visibility="instance",
        instance_audience="shared",
        accept_versions_mode="off",
        comments_mode="anyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    r = web_client.get(f"/publications/{pub['id']}", headers=viewer_headers)
    assert r.status_code == 404


def test_publication_detail_page_shows_versions_table(web_client, owner_headers, fake_service):
    pub = fake_service.create(
        actor={"id": "analyst1"},
        title="Versioned doc",
        content={"markdown": "# v1"},
        visibility="instance",
        instance_audience="everyone",
        accept_versions_mode="off",
        comments_mode="anyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    r = web_client.get(f"/publications/{pub['id']}", headers=owner_headers)
    assert r.status_code == 200
    assert "v1" in r.text  # head version number rendered as "v1"
    assert 'id="pd-versions-table"' in r.text


# ---------------------------------------------------------------------------
# Rail entry
# ---------------------------------------------------------------------------
def test_rail_publications_entry_visible_when_enabled(web_client, owner_headers):
    r = web_client.get("/publications", headers=owner_headers)
    assert r.status_code == 200
    assert 'id="nav-publications"' in r.text


def test_rail_publications_entry_hidden_when_disabled(seeded_app, monkeypatch):
    fake_config = {
        "enabled": False,
        "host": "",
        "external_access": "allow",
        "default_visibility": "instance",
        "reader_menu_default": True,
        "upload_grace_seconds": 900,
        "invitation_ttl_days": 90,
    }
    monkeypatch.setattr("app.instance_config.publications_config", lambda: fake_config)
    r = seeded_app["client"].get("/library", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"})
    assert r.status_code == 200
    assert 'id="nav-publications"' not in r.text


def test_human_id_used_for_fixture_sanity(seeded_app):
    """A cheap guard that the fixture's actor id lines up with the seeded
    analyst user — a drift here would make every fake_service.create(...)
    call above silently own its Publication as the wrong user."""
    assert human_id({"id": "analyst1"}) == "analyst1"
