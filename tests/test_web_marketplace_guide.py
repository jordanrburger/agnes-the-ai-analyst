import json
from pathlib import Path

import pytest

GUIDES = ["/marketplace/guide/curated", "/marketplace/guide/flea"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("path", GUIDES)
def test_the_guide_is_a_react_page_with_no_legacy_twin(path):
    routes = json.loads(Path(__file__).resolve().parents[1].joinpath("web", "spa-routes.json").read_text())["routes"]
    entry = next(r for r in routes if r["path"] == path)
    assert entry["spa"] is True
    assert entry["legacy"] is False
    assert entry["admin"] is False


@pytest.mark.parametrize("path", GUIDES)
@pytest.mark.parametrize("role", ["admin_token", "analyst_token", "viewer_token"])
def test_every_signed_in_role_gets_the_spa_shell(seeded_app, path, role):
    client = seeded_app["client"]
    resp = client.get(path, headers=_auth(seeded_app[role]))
    assert resp.status_code == 200
    assert 'id="agnes-spa"' in resp.text and 'id="agnes-bootstrap"' in resp.text
    assert client.get(f"/_legacy{path}", headers=_auth(seeded_app[role])).status_code == 404


@pytest.mark.parametrize("path", GUIDES)
def test_an_anonymous_visitor_is_sent_to_sign_in(seeded_app, path):
    client = seeded_app["client"]
    client.cookies.clear()
    resp = client.get(path, follow_redirects=False)
    assert resp.status_code in (302, 303, 401)
    assert 'id="agnes-spa"' not in resp.text
