import pytest
from pydantic import ValidationError

from app.api.admin_service_accounts import MintServiceAccountTokenRequest
from app.api.tokens import TOKEN_NAME_MAX_LENGTH, server_token_name


def _create(seeded_app, name):
    return seeded_app["client"].post(
        "/auth/tokens",
        json={"name": name},
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )


@pytest.mark.parametrize(
    "name",
    [
        "x" * (TOKEN_NAME_MAX_LENGTH + 1),
        "invoice‮gnp.exe",
        "laptop⁦admin⁩",
        "first line\nsecond line",
        "tab\tname",
        "c1\u0085name",
    ],
)
def test_a_token_name_that_is_too_long_or_not_plain_text_is_refused(seeded_app, name):
    resp = _create(seeded_app, name)

    assert resp.status_code == 422, resp.text
    listed = seeded_app["client"].get(
        "/auth/tokens", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    )
    assert all(row["name"] != name for row in listed.json())


def test_a_plain_name_at_the_bound_is_accepted(seeded_app):
    name = "\U0001f469‍\U0001f4bb " + "y" * (TOKEN_NAME_MAX_LENGTH - 4)

    resp = _create(seeded_app, f"  {name}  ")

    assert resp.status_code == 201, resp.text
    assert resp.json()["name"] == name


def test_a_service_account_token_name_is_held_to_the_same_rule():
    with pytest.raises(ValidationError):
        MintServiceAccountTokenRequest(name="ci‮loper")


def test_a_server_built_name_from_an_admin_chosen_label_is_made_plain_and_bounded():
    name = server_token_name("SharePoint site registration: sales‮\nteam" + "z" * 500)

    assert len(name) == TOKEN_NAME_MAX_LENGTH
    assert name.startswith("SharePoint site registration: sales team")
