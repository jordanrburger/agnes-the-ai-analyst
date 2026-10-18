from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.source_access.principal import (
    VIEW_AS_HINT,
    is_view_as,
    resolve_passthrough_human,
    with_read_actor,
)
from src.source_access.refusals import SourceAccessRefusal

TARGET = {"id": "u_target", "email": "target@x.com", "kind": "person"}


@pytest.fixture(autouse=True)
def _persons(monkeypatch):
    from src.source_access import principal

    monkeypatch.setattr(principal, "_is_person", lambda user: True)


def test_a_view_as_reader_never_reads_as_the_viewed_as_person():
    marked = with_read_actor(TARGET, actor_user_id="u_admin", via="reader_host_view_as")
    with pytest.raises(SourceAccessRefusal) as exc:
        resolve_passthrough_human(marked)
    assert exc.value.reason == "principal_unresolvable"
    assert exc.value.hint == VIEW_AS_HINT


def test_an_unknown_view_as_actor_is_refused_too():
    with pytest.raises(SourceAccessRefusal):
        resolve_passthrough_human(with_read_actor(TARGET, actor_user_id=None, via="reader_host_view_as"))


def test_the_person_reading_as_themselves_is_unaffected():
    assert not is_view_as(TARGET)
    assert resolve_passthrough_human(TARGET).user_id == "u_target"
    same = with_read_actor(TARGET, actor_user_id="u_target", via="self")
    assert resolve_passthrough_human(same).user_id == "u_target"


def test_the_main_host_view_as_identity_carries_the_actor(monkeypatch):
    from app.auth import dependencies, view_as

    ticket = SimpleNamespace(viewer_user_id="u_admin", target_user_id="u_target")
    monkeypatch.setattr(view_as, "active_ticket", lambda: ticket)
    monkeypatch.setattr("app.auth.access.is_user_admin", lambda uid, conn: True)
    monkeypatch.setattr("src.repositories.users_repo", lambda: SimpleNamespace(get_by_id=lambda uid: dict(TARGET)))
    target = dependencies._maybe_view_as({"id": "u_admin"}, conn=None)
    monkeypatch.setattr(view_as, "active_ticket", lambda: None)
    assert target["id"] == "u_target"
    assert is_view_as(target)
    with pytest.raises(SourceAccessRefusal):
        resolve_passthrough_human(target)


def _live(monkeypatch, *, passthrough: bool):
    from src.artifacts.live_data import LiveDataService

    live = object.__new__(LiveDataService)
    monkeypatch.setattr(LiveDataService, "_reads_passthrough_bigquery", lambda self, artifact: passthrough)
    monkeypatch.setattr(LiveDataService, "manifest", lambda self, artifact: SimpleNamespace(names={"q"}, queries=[]))
    return live


ARTIFACT = {"id": "art_1", "data_mode": "viewer"}


def test_a_view_as_viewer_refresh_of_passthrough_data_is_refused_before_any_read(monkeypatch):
    live = _live(monkeypatch, passthrough=True)
    viewer = with_read_actor(TARGET, actor_user_id=None, via="reader_host_view_as")
    with pytest.raises(SourceAccessRefusal) as exc:
        live.refresh_viewer(ARTIFACT, viewer=viewer)
    assert exc.value.hint == VIEW_AS_HINT


def test_cached_viewer_rows_of_passthrough_data_are_not_served_under_view_as(monkeypatch):
    live = _live(monkeypatch, passthrough=True)
    viewer = with_read_actor(TARGET, actor_user_id="u_admin", via="view_as_ticket")
    with pytest.raises(SourceAccessRefusal):
        live.snapshot(ARTIFACT, "q", viewer=viewer)


def test_view_as_over_service_data_is_not_refused_here(monkeypatch):
    live = _live(monkeypatch, passthrough=False)
    viewer = with_read_actor(TARGET, actor_user_id="u_admin", via="view_as_ticket")
    assert live.refuse_view_as_passthrough(ARTIFACT, viewer) is None


def test_no_viewer_token_is_minted_for_a_view_as_reader(monkeypatch):
    from app.auth import data_app_viewer

    monkeypatch.setattr("src.source_access.modes.any_bigquery_passthrough", lambda: True)
    minted: list[object] = []
    monkeypatch.setattr(data_app_viewer, "mint_viewer_assertion", lambda row, user, via: None)
    monkeypatch.setattr(data_app_viewer, "viewer_mode", lambda row: True)
    monkeypatch.setattr(data_app_viewer, "mint_viewer_data_token", lambda *a: minted.append(a) or "tok")
    marked = with_read_actor(TARGET, actor_user_id="u_admin", via="view_as_ticket")
    with pytest.raises(SourceAccessRefusal) as exc:
        data_app_viewer.build_viewer_headers({"slug": "app"}, marked, "proxy", None)
    assert exc.value.reason == "principal_unresolvable"
    assert minted == []
    assert data_app_viewer.build_viewer_headers({"slug": "app"}, dict(TARGET), "proxy", None)
    assert len(minted) == 1
