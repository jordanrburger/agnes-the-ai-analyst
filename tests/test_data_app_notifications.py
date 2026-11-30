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
    for bad in ("", "has space", "a/b", "-start", "x" * 101):
        with pytest.raises(svc.NotificationError):
            svc.check_key(bad)


def test_what_needs_a_person_and_what_is_only_news_are_different_kinds():
    from app.notifications import NEEDS_YOU_KINDS

    assert svc.NEEDS_YOU_KIND in NEEDS_YOU_KINDS and svc.INFO_KIND not in NEEDS_YOU_KINDS
