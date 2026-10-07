import html
import json
import re

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _bootstrap(page: str) -> dict:
    match = re.search(r'<script id="agnes-bootstrap" type="application/json">(.*?)</script>', page, re.DOTALL)
    assert match, "the page is not the SPA shell"
    return json.loads(html.unescape(match.group(1)))


@pytest.fixture
def ungranted_table(seeded_app):
    from src.repositories import table_registry_repo

    table_registry_repo().register(id="spa_orders", name="spa_orders", source_type="keboola", query_mode="local")
    return {**seeded_app, "table_id": "spa_orders"}


def test_canonical_path_serves_the_spa_shell_and_no_legacy_twin_exists(ungranted_table):
    client, token = ungranted_table["client"], ungranted_table["admin_token"]
    spa = client.get("/catalog/t/spa_orders", headers=_auth(token))
    assert spa.status_code == 200
    assert 'id="agnes-spa"' in spa.text and 'id="agnes-bootstrap"' in spa.text
    assert re.search(r'<body[^>]*class="[^"]*\bpage-sheet\b', spa.text)
    assert client.get("/_legacy/catalog/t/spa_orders", headers=_auth(token)).status_code == 404


def test_an_unknown_table_is_a_404(seeded_app):
    resp = seeded_app["client"].get("/catalog/t/no_such_table", headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 404
    assert 'id="agnes-spa"' not in resp.text


def test_a_table_not_shared_with_the_caller_is_a_403(ungranted_table):
    resp = ungranted_table["client"].get("/catalog/t/spa_orders", headers=_auth(ungranted_table["analyst_token"]))
    assert resp.status_code == 403
    assert 'id="agnes-spa"' not in resp.text


def test_an_anonymous_visitor_is_sent_to_sign_in(ungranted_table):
    client = ungranted_table["client"]
    client.cookies.clear()
    resp = client.get("/catalog/t/spa_orders", follow_redirects=False)
    assert resp.status_code in (302, 303, 401)
    assert 'id="agnes-spa"' not in resp.text


def test_from_chat_hands_the_page_a_way_back_to_the_conversation(ungranted_table):
    client, token = ungranted_table["client"], ungranted_table["admin_token"]
    plain = _bootstrap(client.get("/catalog/t/spa_orders", headers=_auth(token)).text)
    assert "chat_return" not in plain

    from_chat = _bootstrap(
        client.get("/catalog/t/spa_orders", params={"from_chat": "chat_abc-1"}, headers=_auth(token)).text
    )
    assert from_chat["chat_return"] == {"href": "/chat?session=chat_abc-1", "label": "Back to the conversation"}


def test_a_from_chat_value_that_is_not_a_session_id_is_ignored(ungranted_table):
    client, token = ungranted_table["client"], ungranted_table["admin_token"]
    page = _bootstrap(
        client.get("/catalog/t/spa_orders", params={"from_chat": "https://evil.example"}, headers=_auth(token)).text
    )
    assert "chat_return" not in page
