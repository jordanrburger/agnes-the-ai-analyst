import html
import json
import re

import pytest

from tests._page_refusal import page_refusal


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _bootstrap(page: str) -> dict:
    match = re.search(r'<script id="agnes-bootstrap" type="application/json">(.*?)</script>', page, re.DOTALL)
    assert match, "the page is not the SPA shell"
    return json.loads(html.unescape(match.group(1)))


@pytest.fixture
def ungranted_table(seeded_app):
    from src.repositories import table_registry_repo

    table_registry_repo().register(id="spa_orders", name="Spa Orders Q3", source_type="keboola", query_mode="local")
    return {**seeded_app, "table_id": "spa_orders"}


def test_a_table_not_shared_with_the_caller_is_a_403(ungranted_table):
    error = page_refusal(
        ungranted_table["client"], "/catalog/t/spa_orders", headers=_auth(ungranted_table["analyst_token"])
    )
    assert error is not None and error["code"] == 403
    assert "spa_orders" in json.dumps(error)
    assert "Spa Orders Q3" not in json.dumps(error)
    api = ungranted_table["client"].get(
        "/api/catalog/tables/spa_orders", headers=_auth(ungranted_table["analyst_token"])
    )
    assert api.status_code == 403
    assert api.json()["detail"] == "not_shared:table:spa_orders"


def test_an_anonymous_visitor_is_sent_to_sign_in(ungranted_table):
    client = ungranted_table["client"]
    client.cookies.clear()
    resp = client.get("/catalog/t/spa_orders", follow_redirects=False)
    assert resp.status_code in (302, 303, 401)
    assert 'id="agnes-spa"' not in resp.text
