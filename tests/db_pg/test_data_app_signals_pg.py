from __future__ import annotations

import pytest

from src.data_apps import signals_service
from src.data_apps.views import ViewsError, parse_views_file
from src.repositories.data_app_signals_pg import DataAppSignalsPgRepository
from src.repositories.users_pg import UsersPgRepository

DECLARATION = parse_views_file(
    '{"signals": [{"kind": "cash", "label": "Cash"}, {"kind": "close", "label": "Close"}], '
    '"tabs": [{"id": "bank", "label": "Bank", "path": "/bank"}]}'
)


def _signal(signal_id: str, **over) -> dict:
    return {
        "signal_id": signal_id,
        "kind": "cash",
        "severity": "warning",
        "title": "T",
        "body": None,
        "tab_id": None,
        **over,
    }


def test_snapshot_adds_changes_and_resolves(pg_engine_at_head):
    repo = DataAppSignalsPgRepository(pg_engine_at_head)
    first = repo.replace_snapshot("app1", [_signal("a"), _signal("b")])
    assert [s["signal_id"] for s in first["added"]] == ["a", "b"]

    again = repo.replace_snapshot("app1", [_signal("a"), _signal("b", title="Changed")])
    assert again["added"] == [] and [s["signal_id"] for s in again["changed"]] == ["b"]

    gone = repo.replace_snapshot("app1", [_signal("a")])
    assert [s["signal_id"] for s in gone["resolved"]] == ["b"]
    assert [s["signal_id"] for s in repo.list_signals("app1")] == ["a"]

    assert repo.last_reported("app1")["via"] == "publish"
    repo.replace_snapshot("app1", [_signal("a")], via="refresh")
    assert repo.last_reported("app1")["via"] == "refresh"

    back = repo.replace_snapshot("app1", [_signal("a"), _signal("b")])
    assert [s["signal_id"] for s in back["added"]] == ["b"]


def test_follow_roundtrip(pg_engine_at_head):
    UsersPgRepository(pg_engine_at_head).create(id="u1", email="u1@test.local", name="u1")
    repo = DataAppSignalsPgRepository(pg_engine_at_head)
    assert repo.get_follow("u1", "app1") is None
    repo.set_follow("u1", "app1", ["cash"])
    assert repo.get_follow("u1", "app1")["kinds"] == ["cash"]
    repo.set_follow("u1", "app1", None)
    assert repo.get_follow("u1", "app1")["kinds"] is None
    repo.delete_for_app("app1")
    assert repo.list_follows("app1") == []


def test_normalise_checks_kind_tab_and_severity():
    ok = signals_service.normalise([{"id": "x", "kind": "cash", "title": "  Two   items ", "tab": "bank"}], DECLARATION)
    assert ok[0]["title"] == "Two items" and ok[0]["severity"] == "warning"
    for bad in (
        {"id": "x", "kind": "other", "title": "T"},
        {"id": "x", "kind": "cash", "title": "T", "tab": "nope"},
        {"id": "x", "kind": "cash", "title": "T", "severity": "loud"},
        {"id": "x", "kind": "cash", "title": ""},
    ):
        with pytest.raises(signals_service.SignalError):
            signals_service.normalise([bad], DECLARATION)


def test_declaration_rejects_duplicate_kinds():
    with pytest.raises(ViewsError):
        parse_views_file('{"signals": [{"kind": "a", "label": "A"}, {"kind": "a", "label": "B"}]}')
