from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_the_builder_serves_the_spa_shell(seeded_app):
    resp = seeded_app["client"].get("/skills?type=skill", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200
    assert 'id="agnes-spa"' in resp.text


def test_an_agent_template_is_built_on_the_agents_page(seeded_app):
    resp = seeded_app["client"].get(
        "/skills?type=agent", headers=_auth(seeded_app["analyst_token"]), follow_redirects=False
    )
    assert resp.status_code == 302
    assert resp.headers["location"] == "/agents?view=templates"


def test_the_builder_needs_a_signed_in_user(seeded_app):
    resp = seeded_app["client"].get("/skills?type=skill", follow_redirects=False)
    assert resp.status_code in (302, 303, 401)
