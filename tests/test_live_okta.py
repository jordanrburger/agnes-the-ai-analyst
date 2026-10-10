from __future__ import annotations

import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.live

DOMAIN = os.environ.get("OKTA_LIVE_DOMAIN", "")
CLIENT_ID = os.environ.get("OKTA_LIVE_CLIENT_ID", "")
KEY_FILE = os.environ.get("OKTA_LIVE_KEY_FILE", "")
LOGIN = os.environ.get("OKTA_LIVE_LOGIN", "")


@pytest.fixture
def client():
    if not (DOMAIN and CLIENT_ID and KEY_FILE and LOGIN):
        pytest.skip(
            "Set OKTA_LIVE_DOMAIN, OKTA_LIVE_CLIENT_ID, OKTA_LIVE_KEY_FILE and OKTA_LIVE_LOGIN; "
            "run with: pytest tests/test_live_okta.py -m live"
        )
    from app.auth.group_sources.okta_client import OktaClient

    return OktaClient(DOMAIN, CLIENT_ID, Path(KEY_FILE).read_text(encoding="utf-8"))


def test_login_lookup_finds_exactly_one_user(client):
    hits = client.find_by_login(LOGIN)
    assert len(hits) == 1 and hits[0].login.lower() == LOGIN.lower()


def test_login_lookup_ignores_case(client):
    expected = client.find_by_login(LOGIN)
    hits = client.find_by_login(LOGIN.upper())
    assert len(hits) == 1 and hits[0].id == expected[0].id


def test_the_app_sees_users(client):
    assert client.can_see_users() is True


def test_groups_are_listed_by_stored_id(client):
    user = client.find_by_login(LOGIN)[0]
    assert client.get_user(user.id).id == user.id
    groups = client.list_groups(user.id)
    assert groups, "the live user must be in at least one group"
    assert all(g.id and g.type for g in groups)


def test_unknown_login_is_empty_and_unknown_id_is_not_found(client):
    from app.auth.group_sources.okta_client import OktaNotFound

    assert client.find_by_login("nobody-" + LOGIN) == []
    with pytest.raises(OktaNotFound):
        client.get_user("00uDOESNOTEXIST0000")
