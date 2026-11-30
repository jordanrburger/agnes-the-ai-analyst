from __future__ import annotations

import pytest

from src.data_apps import notifications_service as svc


def test_normalise_defaults_to_the_owner_and_updates():
    fields = svc.normalise({"title": "  Two   bank items "})
    assert fields == {
        "title": "Two bank items",
        "body": None,
        "severity": "info",
        "to": "owner",
        "tab": None,
        "needs_you": False,
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"title": ""},
        {"title": "x", "severity": "loud"},
        {"title": "x", "to": "everyone"},
        {"title": "x", "tab": "Not A Tab"},
        {"title": "x" * 201},
    ],
)
def test_normalise_refuses_what_it_cannot_show(bad):
    with pytest.raises(svc.NotificationError):
        svc.normalise(bad)


def test_the_key_names_the_thing_and_is_one_path_segment():
    assert svc.check_key("invoice-4411") == "invoice-4411"
    for bad in ("", "has space", "a/b", "-start", "x" * 101, "a..b"):
        with pytest.raises(svc.NotificationError):
            svc.check_key(bad)


def test_what_needs_a_person_and_what_is_only_news_are_different_kinds():
    from app.notifications import NEEDS_YOU_KINDS

    assert svc.NEEDS_YOU_KIND in NEEDS_YOU_KINDS and svc.INFO_KIND not in NEEDS_YOU_KINDS


def test_the_longest_detail_survives_the_inbox_with_the_longest_app_name():
    from app.notifications import INBOX_BODY_MAX, inbox_envelope

    row = {"id": "app-1", "slug": "app", "name": "N" * 100}
    fields = svc.normalise({"title": "t", "body": "d" * svc.BODY_MAX, "severity": "critical"})
    envelope = inbox_envelope(svc._item(row, "k", fields))
    assert envelope is not None
    assert envelope["body"].endswith("d" * svc.BODY_MAX)
    assert len(envelope["body"]) <= INBOX_BODY_MAX


def test_a_job_run_token_reaches_only_its_own_apps_notifications():
    from app.auth.token_scopes import admits, data_app_scope

    scopes = [data_app_scope("cfo")]
    assert admits(scopes, "PUT", "/api/data-apps/cfo/notifications/invoice-4411")
    assert admits(scopes, "DELETE", "/api/data-apps/cfo/notifications/invoice-4411")
    assert not admits(scopes, "PUT", "/api/data-apps/other/notifications/invoice-4411")
