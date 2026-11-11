"""Unit tests for ``app.artifacts.reader_auth`` helpers that do not need the
reader host's routes."""

from __future__ import annotations

from app.artifacts import access, reader_auth


def _pub(**kw):
    base = {
        "id": "p1",
        "owner_user_id": "owner",
        "visibility": "instance",
        "instance_audience": "shared",
        "comments_open": True,
        "comments_visible": True,
        "status": "draft",
    }
    base.update(kw)
    return base


def test_reader_level_uses_direct_grant(monkeypatch):
    monkeypatch.setattr(access, "_group_ids", lambda uid: [])
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups, **kw: False)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: None)
    monkeypatch.setattr(access, "_level_for_user", lambda pid, uid: "manage")
    assert reader_auth.reader_level({"id": "x"}, _pub()) == "manage"
