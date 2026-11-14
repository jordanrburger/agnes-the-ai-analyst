"""The reader host's recorded open emits one ``agnes.artifact.read`` usage
event (spec 2026-09-26 §2), independent of ``readership_enabled`` and of a
readership failure. The dedupe itself is pinned against Postgres in
``tests/db_pg/test_artifacts_usage_telemetry_pipeline_pg.py``."""

from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.fixture
def emitted(monkeypatch):
    from app.api import artifacts_reader

    calls: list[tuple] = []
    monkeypatch.setattr(
        "src.artifacts.usage_telemetry.emit",
        lambda name, artifact, **kw: calls.append((name, artifact, kw.get("actor"), kw.get("attributes"))),
    )
    monkeypatch.setattr(artifacts_reader, "_mark_user_grant_seen", lambda ctx: None)
    return calls


def _ctx(actor):
    return SimpleNamespace(
        artifact_id="p1",
        artifact={"id": "p1", "readership_enabled": False, "data_mode": "none"},
        actor=actor,
        user=None,
        read_only=False,
        guest=None,
    )


def test_a_signed_in_open_emits_one_read_event(emitted, monkeypatch):
    from app.api import artifacts_reader

    monkeypatch.setattr(artifacts_reader, "_service", lambda: SimpleNamespace(record_read=lambda **_k: False))
    ctx = _ctx({"id": "u1", "email": "a@example.com"})
    artifacts_reader._record_read(ctx, 3, source="raw")
    assert emitted == [
        (
            "agnes.artifact.read",
            ctx.artifact,
            ctx.actor,
            {"agnes.read.route": "raw", "agnes.artifact.version": 3},
        )
    ]


def test_an_anonymous_open_passes_no_actor(emitted, monkeypatch):
    from app.api import artifacts_reader

    monkeypatch.setattr(artifacts_reader, "_service", lambda: SimpleNamespace(record_read=lambda **_k: False))
    artifacts_reader._record_read(_ctx(None), 1)
    ((_name, _art, actor, attrs),) = emitted
    assert actor is None and attrs["agnes.read.route"] == "page"


def test_a_readership_failure_does_not_stop_the_event(emitted, monkeypatch):
    from app.api import artifacts_reader

    def boom(**_k):
        raise RuntimeError("readership down")

    monkeypatch.setattr(artifacts_reader, "_service", lambda: SimpleNamespace(record_read=boom))
    artifacts_reader._record_read(_ctx({"id": "u1"}), 1, source="review")
    assert len(emitted) == 1 and emitted[0][3]["agnes.read.route"] == "review"


def test_emit_itself_never_raises_into_the_reader(monkeypatch):
    from src.artifacts import usage_telemetry as ut

    monkeypatch.setattr(ut, "_telemetry_config", lambda: {"enabled": True, "events": True, "scope": "all"})
    monkeypatch.setattr(ut, "_use_pg", lambda: True)

    def boom():
        raise RuntimeError("no database")

    monkeypatch.setattr(ut, "_repo", boom)
    assert ut.emit(ut.EVENT_READ, {"id": "p1", "data_mode": "none"}, actor=None) is None


@pytest.mark.parametrize(
    ("sharer", "expect_emails"),
    [({"id": "u1"}, True), ({"id": "u1", "principal": "agent", "agent_id": "a1"}, False)],
)
def test_sharing_added_emails_only_for_a_human_sharer(monkeypatch, sharer, expect_emails):
    from app.api import sharing
    from src.artifacts.grants import GrantDiff

    calls: list[dict] = []
    monkeypatch.setattr(
        "src.artifacts.usage_telemetry.emit", lambda name, artifact, **kw: calls.append(kw.get("attributes"))
    )
    monkeypatch.setattr("src.artifacts.usage_telemetry.identity_enabled", lambda: True)
    monkeypatch.setattr("src.artifacts.usage_telemetry.added_user_emails", lambda ids: ["bob@example.com"])
    diff = GrantDiff(added=[("bob1", "read")], raised=[], removed=[])
    sharing._emit_share_telemetry("p1", {"group_ids": []}, [{"user_id": "bob1"}], diff, sharer)
    (attrs,) = calls
    assert ("agnes.sharing.added_user_emails" in attrs) is expect_emails


def test_a_view_as_open_emits_no_read_event(emitted, monkeypatch):
    """An admin viewing AS someone (``read_only``) is not that person
    reading: no read event, so the impersonated user's identity is never
    exported and their read never counted."""
    from app.api import artifacts_reader

    monkeypatch.setattr(artifacts_reader, "_service", lambda: SimpleNamespace(record_read=lambda **_k: False))
    ctx = _ctx({"id": "u2", "email": "viewed-as@example.com"})
    ctx.read_only = True
    artifacts_reader._record_read(ctx, 1)
    assert emitted == []


def test_a_sharing_put_that_changed_nothing_emits_nothing(monkeypatch):
    from app.api import sharing
    from src.artifacts.grants import GrantDiff

    calls: list = []
    monkeypatch.setattr("src.artifacts.usage_telemetry.emit", lambda *a, **kw: calls.append(a))
    result = {"group_ids": ["g1"], "added": [], "removed": [], "levels_changed": False}
    sharing._emit_share_telemetry("p1", result, [{"user_id": "bob1"}], GrantDiff(), {"id": "u1"})
    sharing._emit_share_telemetry("p1", result, None, None, {"id": "u1"})
    assert calls == []
    sharing._emit_share_telemetry("p1", {**result, "levels_changed": True}, None, None, {"id": "u1"})
    sharing._emit_share_telemetry("p1", result, None, GrantDiff(lowered=[("bob1", "read")]), {"id": "u1"})
    sharing._emit_share_telemetry("p1", {**result, "removed": ["g2"]}, None, None, {"id": "u1"})
    assert len(calls) == 3
