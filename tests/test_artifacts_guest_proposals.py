"""Guest proposals — wave 2 spec §4, routing half.

The reader host is a routing surface (see ``tests/artifacts/reader_fixtures.
py``'s docstring): this file exercises which credential may reach
``POST /p/{share_id}/versions`` and what the route does with the service's
answer, against the same faked service the other reader-host files use.
Real ``PublicationsService`` behaviour (the guest branch inside
``submit_version``, ``may_propose``, quotas, promotion) is proven against
Postgres in ``tests/db_pg/test_artifacts_guest_proposals_pg.py``.
"""

from __future__ import annotations

import pytest

from app.artifacts.reader_auth import GUEST_HEADER
from src.artifacts.errors import InsufficientLevel
from tests.artifacts import reader_fixtures as _fx

HOST = _fx.HOST
BASE_URL = _fx.BASE_URL
publication = _fx.publication
publications_on = _fx.publications_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client

SHARE = "sharE1"


def _guest_header(invitation_id: str = "pin_1", secret: str = "s3cret") -> dict:
    return {GUEST_HEADER: f"{invitation_id}.{secret}"}


@pytest.fixture
def invited(reader_state, publication):
    publication["visibility"] = "instance"
    publication["accept_versions_mode"] = "off"
    guest = {"id": "pin_1", "name": "Dana from Acme", "may_propose": True, "expires_at": "2026-12-01T00:00:00+00:00"}
    reader_state["service"].guests[("pin_1", "s3cret")] = guest
    reader_state["repo"].invitations = [{"id": "pin_1", "name": "Dana from Acme", "may_propose": True}]
    return guest


def _body(**over) -> dict:
    body = {"markdown": "# Hello\n\nguest edit\n", "base_version": 1}
    body.update(over)
    return body


def test_guest_with_valid_invitation_submits_a_proposal(reader_client, invited, reader_state):
    reader_state["service"].next_version_state = "proposed"
    response = reader_client.post(f"/p/{SHARE}/versions", json=_body(), headers=_guest_header())
    assert response.status_code == 201
    assert response.json()["state"] == "proposed"
    call = reader_state["service"].submit_version_calls[0]
    assert call["actor"] == {"guest_id": "pin_1"}
    assert call["base_version"] == 1


def test_a_guest_proposal_carries_its_queries_through(reader_client, invited, reader_state):
    """Body parity with the main API: a proposal may change queries.json too
    (inert until a manager promotes it -- spec section 4)."""
    reader_state["service"].next_version_state = "proposed"
    queries = [{"name": "revenue", "sql": "SELECT 1 AS n FROM orders"}]
    response = reader_client.post(f"/p/{SHARE}/versions", json=_body(queries=queries), headers=_guest_header())
    assert response.status_code == 201, response.text
    assert reader_state["service"].submit_version_calls[0]["queries"] == queries


def test_non_list_queries_are_refused(reader_client, invited):
    response = reader_client.post(f"/p/{SHARE}/versions", json=_body(queries="nope"), headers=_guest_header())
    assert response.status_code == 400


def test_missing_base_version_is_refused(reader_client, invited):
    response = reader_client.post(f"/p/{SHARE}/versions", json={"markdown": "# Hi"}, headers=_guest_header())
    assert response.status_code == 400


@pytest.mark.parametrize("bad", ["latest", {}, [], 1.5])
def test_non_integer_base_version_is_400_not_500(reader_client, invited, reader_state, bad):
    """The reader host parses an untyped JSON object; a malformed base is the
    caller's error (``invalid_body``), never an unhandled conversion 500."""
    response = reader_client.post(f"/p/{SHARE}/versions", json=_body(base_version=bad), headers=_guest_header())
    assert response.status_code == 400, response.text
    assert response.json()["error"] == "invalid_body"
    assert reader_state["service"].submit_version_calls == []


def test_over_long_note_is_refused_like_the_main_api(reader_client, invited, reader_state):
    response = reader_client.post(f"/p/{SHARE}/versions", json=_body(note="x" * 501), headers=_guest_header())
    assert response.status_code == 400
    assert reader_state["service"].submit_version_calls == []


def test_wrong_guest_secret_falls_back_to_the_handoff(reader_client, invited):
    response = reader_client.post(
        f"/p/{SHARE}/versions", json=_body(), headers=_guest_header(secret="wrong"), follow_redirects=False
    )
    # No valid credential at all on an instance-only publication: the same
    # handoff/401 the read routes give, not a 403 -- there is no identity to
    # refuse yet.
    assert response.status_code in (302, 401)


def test_service_refusal_becomes_403(reader_client, invited, reader_state):
    reader_state["service"].submit_version_error = InsufficientLevel("this guest invitation may not propose versions")
    response = reader_client.post(f"/p/{SHARE}/versions", json=_body(), headers=_guest_header())
    assert response.status_code == 403
    assert response.json()["error"] == "insufficient_level"


def test_context_documents_guest_proposals(reader_client, publications_on):
    response = reader_client.get("/context")
    assert response.status_code == 200
    body = response.json()
    assert "guest_proposals" in body
    assert body["guest_proposals"]["endpoint"] == "POST /p/{share_id}/versions"
    paths = {route["path"] for route in body["routes"]}
    assert "/p/{share_id}/versions" in paths


# ---------------------------------------------------------------------------
# A guest can read back what they proposed (PR #2744 review)
# ---------------------------------------------------------------------------


@pytest.fixture
def guest_proposal(invited, reader_state):
    version = _fx.make_version(2, state="proposed", author_user_id=None, author_guest_id="pin_1")
    reader_state["repo"].versions.append(version)
    return version


def test_guest_reads_their_own_proposal(reader_client, guest_proposal):
    response = reader_client.get(f"/p/{SHARE}/v/2", headers=_guest_header())
    assert response.status_code == 200, response.text


def test_guest_sees_their_own_proposal_in_the_version_list(reader_client, guest_proposal):
    response = reader_client.get(f"/p/{SHARE}/versions", headers=_guest_header())
    assert response.status_code == 200, response.text
    assert 2 in [row["number"] for row in response.json()["versions"]]


def test_another_guest_does_not_see_the_proposal(reader_client, guest_proposal, reader_state):
    reader_state["service"].guests[("pin_2", "other")] = {"id": "pin_2", "name": "Eve", "may_propose": True}
    response = reader_client.get(f"/p/{SHARE}/v/2", headers=_guest_header("pin_2", "other"))
    assert response.status_code == 404
    listed = reader_client.get(f"/p/{SHARE}/versions", headers=_guest_header("pin_2", "other"))
    assert 2 not in [row["number"] for row in listed.json()["versions"]]


def test_a_revoked_invitation_loses_the_proposal(reader_client, guest_proposal, reader_state):
    # Revocation = the invitation no longer resolves, so the request carries
    # no guest identity at all on an instance-only publication.
    reader_state["service"].guests.clear()
    response = reader_client.get(f"/p/{SHARE}/v/2", headers=_guest_header(), follow_redirects=False)
    assert response.status_code != 200
