"""Granted things the Access page does not offer still read by name.

Artifacts are shared from their own page, so `/api/admin/access-overview`
leaves their type out of `resources` — and a group's Access list rendered
an artifact grant as its raw id. `grant_names` now names every granted thing
whose type is left out, through the same `_resource_display_index` the
effective-access surfaces use. Types that are listed name themselves through
`resources` and are not projected a second time.
"""

from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _overview(seeded_app):
    r = seeded_app["client"].get("/api/admin/access-overview", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200
    return r.json()


def test_an_unlisted_grant_is_named(seeded_app, monkeypatch):
    from app.api import access as access_api
    from src.repositories import resource_grants_repo

    asked: list[set] = []

    def fake_index(types_needed, scope=None):
        asked.append(set(types_needed))
        return {
            ("artifact", "art_named"): {"name": "Q3 revenue review", "href": None},
            ("artifact", "art_private"): {"name": "Nobody was granted this", "href": None},
        }

    ov = _overview(seeded_app)
    admin_gid = next(g["id"] for g in ov["groups"] if g["name"] == "Admin")
    resource_grants_repo().create(group_id=admin_gid, resource_type="artifact", resource_id="art_named")
    monkeypatch.setattr(access_api, "_resource_display_index", fake_index)

    ov = _overview(seeded_app)
    # Only granted things are named; other titles stay out of the payload.
    assert ov["grant_names"] == {"artifact:art_named": "Q3 revenue review"}
    listed = {r["type_key"] for r in ov["resources"]}
    assert "artifact" in asked[-1]
    assert not asked[-1] & listed
