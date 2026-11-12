from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.chat.types import Surface
from src.source_access import session_origin as so
from src.source_access.refusals import SourceAccessRefusal


def _session(origin=None, *, surface="web", agent_id=None):
    return SimpleNamespace(origin=origin, surface=SimpleNamespace(value=surface), agent_id=agent_id)


@pytest.fixture
def sessions(monkeypatch):
    table: dict[str, object] = {}
    monkeypatch.setattr(so, "_get_session", lambda sid: table.get(sid))
    return table


def _refused(sessions, session) -> SourceAccessRefusal:
    sessions["s"] = session
    with pytest.raises(SourceAccessRefusal) as exc:
        so.assert_session_id_reads_as_person("s", {"id": "u1"})
    return exc.value


_LEGACY = {
    Surface.WEB: "session",
    Surface.SLACK_DM: "slack_dm",
    Surface.SLACK_THREAD: so.UNKNOWN_SLACK_THREAD,
    Surface.TEAMS_DM: "teams_dm",
    Surface.TEAMS_THREAD: "teams_thread",
    Surface.API: so.UNKNOWN_ORIGIN,
    Surface.CHANNEL: "channel",
}


def test_every_surface_has_a_legacy_mapping():
    assert set(_LEGACY) == set(Surface)
    assert set(so.LEGACY_SURFACE_ORIGINS) == {s.value for s in Surface}


@pytest.mark.parametrize("surface", list(Surface))
def test_a_session_without_an_origin_maps_by_its_surface(surface):
    assert so.effective_origin(_session(None, surface=surface.value)) == _LEGACY[surface]


@pytest.mark.parametrize("surface", list(Surface))
def test_only_web_and_slack_dm_legacy_sessions_read_as_the_person(sessions, surface):
    sessions["s"] = _session(None, surface=surface.value)
    if _LEGACY[surface] in so.ALLOWED_ORIGINS:
        so.assert_session_id_reads_as_person("s", {"id": "u1"})
    else:
        assert _refused(sessions, _session(None, surface=surface.value)).reason == "principal_unresolvable"


@pytest.mark.parametrize("origin", sorted(so.ORIGINS))
def test_only_the_person_driven_origins_read_as_the_person(sessions, origin):
    if origin in {"session", "user_pat", "schedule", "slack_dm", "teams_dm", "agent_exchange"}:
        sessions["s"] = _session(origin)
        assert so.assert_session_id_reads_as_person("s", {"id": "u1"}) is None
    else:
        refusal = _refused(sessions, _session(origin))
        assert (refusal.reason, refusal.extra["session_origin"]) == ("principal_unresolvable", origin)


@pytest.mark.parametrize("origin", ["anything", "teams", "SESSION", "slack_dm "])
def test_an_unknown_origin_string_is_refused(sessions, origin):
    assert so.effective_origin(_session(origin)) == so.UNKNOWN_ORIGIN
    assert _refused(sessions, _session(origin)).extra["session_origin"] == so.UNKNOWN_ORIGIN


def test_a_slack_thread_is_refused_with_a_channel_hint(sessions):
    refusal = _refused(sessions, _session("slack_thread", surface="slack_thread"))
    assert refusal.extra["session_origin"] == "slack_thread"
    assert "channel" in refusal.hint


@pytest.mark.parametrize(("surface", "expected"), [("slack_dm", "slack_dm"), ("slack_thread", "slack_thread")])
def test_the_legacy_slack_value_maps_by_surface(surface, expected):
    assert so.effective_origin(_session("slack", surface=surface)) == expected


@pytest.mark.parametrize(
    ("surface", "agent_id", "expected"),
    [
        (Surface.SLACK_DM, None, "slack_dm"),
        (Surface.SLACK_DM, "agent_1", "slack_dm"),
        (Surface.SLACK_THREAD, None, "slack_thread"),
        (Surface.SLACK_THREAD, "agent_1", "slack_routed"),
        (Surface.WEB, None, None),
        (Surface.API, None, None),
        (Surface.TEAMS_DM, None, "teams_dm"),
    ],
)
def test_default_origin_for_surface(surface, agent_id, expected):
    from app.chat.manager import _default_origin_for_surface

    assert _default_origin_for_surface(surface, agent_id) == expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"origin": "anything"}, so.UNKNOWN_ORIGIN),
        ({"origin": "schedule"}, "schedule"),
        ({"origin": ""}, None),
        ({"origin": 7}, so.UNKNOWN_ORIGIN),
        ({}, None),
    ],
)
def test_job_payload_origins_are_validated(payload, expected):
    from app.worker.kinds import _agent_response_origin

    assert _agent_response_origin(payload) == expected


def test_a_job_payload_origin_outside_the_list_is_refused_once_stored(sessions):
    from app.worker.kinds import _agent_response_origin

    stored = _agent_response_origin({"origin": "anything"})
    assert _refused(sessions, _session(stored, surface="api", agent_id="a1")).reason == "principal_unresolvable"
