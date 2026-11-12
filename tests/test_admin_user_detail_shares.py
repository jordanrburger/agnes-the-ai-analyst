"""/admin/users/{id} says what this person owns and shares, and with whom.

Audit U7. /admin/access shows a shared row from the GROUP's side ("Finance has
Ada's agent") and its owner link landed on a People page that said nothing
about sharing. This is the other side of the same fact, rendered server-side
from the same repositories — no new endpoint. Agents and collections only, for
now: the two owner-shared kinds whose records carry an owner.
"""

from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_a_non_admin_cannot_read_anyones_shares(seeded_app):
    from src.repositories import users_repo

    owner = users_repo().get_by_email("analyst@test.com")
    r = seeded_app["client"].get(f"/admin/users/{owner['id']}", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code in (401, 403)
