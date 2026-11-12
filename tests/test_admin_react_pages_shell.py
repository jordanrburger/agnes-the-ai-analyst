from __future__ import annotations

import uuid

import pytest

from tests._page_refusal import refused_with


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _package() -> str:
    from src.repositories import data_packages_repo

    package_id = data_packages_repo().create(
        slug=f"pkg-{uuid.uuid4().hex[:8]}",
        name="Shell package",
        description="d",
        icon=None,
        color=None,
        created_by="test",
    )
    return f"/admin/data-packages/{package_id}/edit"


def _submission() -> str:
    from src.repositories import store_submissions_repo

    submission_id = store_submissions_repo().create(
        submitter_id="analyst1",
        submitter_email="analyst@test.com",
        type="skill",
        name=f"shell-{uuid.uuid4().hex[:8]}",
        version="v1",
        status="pending_inline",
    )
    return f"/admin/store/submissions/{submission_id}"


def _user() -> str:
    from src.repositories import users_repo

    return f"/admin/users/{users_repo().get_by_email('analyst@test.com')['id']}"


LIST_PAGES = [
    "/admin/semantic-layer",
    "/admin/session-analysis",
    "/admin/sessions",
    "/admin/store/submissions",
    "/admin/tables",
    "/admin/telemetry",
    "/admin/users",
    "/admin/data-packages/new",
]

ENTITY_PAGES = [
    (_package, "/admin/data-packages/missing/edit"),
    (_submission, "/admin/store/submissions/missing"),
    (_user, "/admin/users/missing"),
]


@pytest.mark.parametrize("path", LIST_PAGES)
def test_a_list_page_serves_the_shell_to_an_admin_only(seeded_app, path):
    client = seeded_app["client"]
    resp = client.get(path, headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 200
    assert 'id="agnes-spa"' in resp.text
    assert client.get(path, headers=_auth(seeded_app["analyst_token"]), follow_redirects=False).status_code != 200


@pytest.mark.parametrize(("existing", "missing"), ENTITY_PAGES)
def test_a_record_page_serves_the_shell_and_a_missing_record_is_not_found(seeded_app, existing, missing):
    client = seeded_app["client"]
    admin = _auth(seeded_app["admin_token"])
    path = existing()
    resp = client.get(path, headers=admin)
    assert resp.status_code == 200
    assert 'id="agnes-spa"' in resp.text
    assert client.get(path, headers=_auth(seeded_app["analyst_token"]), follow_redirects=False).status_code != 200
    assert refused_with(client, missing, headers=admin) == 404


def test_a_missing_session_transcript_is_not_found(seeded_app):
    client, admin = seeded_app["client"], _auth(seeded_app["admin_token"])
    assert refused_with(client, "/admin/sessions/nobody/missing.jsonl", headers=admin) == 404
