from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.api import workflows_authority as api
from app.auth.session_principal import AgentPrincipal

ID = "art-1"
OLD = f"Data from the table orders may be shared in the artifact {ID}. Anyone who can open that artifact could read the shared data."
NEW = f'Data from the table orders may be shared in the artifact "Weekly report" ({ID}). Anyone who can open that artifact could read the shared data.'


def _pair(kind: str = "artifact", value: str = ID, text: str = OLD) -> dict:
    return {
        "pair_id": "pair_abc",
        "source": {"kind": "agnes_table", "value": "orders"},
        "destination": {"kind": kind, "value": value},
        "text": text,
    }


def _public() -> dict:
    return {
        "disclosure": {"acknowledgements_required": [_pair()], "blocked": [_pair(text=OLD)]},
        "checks": [
            {"code": "disclosure_unacknowledged", "message": f"the owner has to acknowledge this: {OLD}"},
            {"code": "disclosure_blocked", "message": f"this pair is not supported, so it is blocked: {OLD}"},
            {"code": "other", "message": "unrelated"},
        ],
    }


def _repo(monkeypatch, artifact: dict | None):
    monkeypatch.setattr(
        "src.repositories.artifacts_repo", lambda: SimpleNamespace(get=lambda i: artifact if artifact else None)
    )


def _artifact(**extra) -> dict:
    return {"id": ID, "title": "  Weekly\n report ", "owner_user_id": "o", "status": "active", **extra}


def test_a_reader_sees_the_title_in_the_text_and_the_check_message(monkeypatch):
    _repo(monkeypatch, _artifact())
    monkeypatch.setattr(api, "effective_level", lambda user, artifact: "read")
    out = api._with_artifact_titles(_public(), object())
    assert out["disclosure"]["acknowledgements_required"][0]["text"] == NEW
    assert out["disclosure"]["blocked"][0]["text"] == NEW
    assert out["checks"][0]["message"].endswith(NEW)
    assert out["checks"][1]["message"].endswith(NEW)
    assert out["checks"][2]["message"] == "unrelated"
    assert out["disclosure"]["acknowledgements_required"][0]["pair_id"] == "pair_abc"


def test_a_non_reader_keeps_the_id_only_text(monkeypatch):
    _repo(monkeypatch, _artifact())
    monkeypatch.setattr(api, "effective_level", lambda user, artifact: None)
    source = _public()
    assert api._with_artifact_titles(source, object()) == _public()


def test_a_restricted_agent_sees_a_title_only_inside_its_intersection(monkeypatch):
    _repo(monkeypatch, _artifact())
    inside = AgentPrincipal(
        session_id="s",
        agent_id="a",
        owner_user_id="u",
        owner_email="x@example.com",
        intersection={"artifact": frozenset({ID})},
    )
    outside = AgentPrincipal(
        session_id="s", agent_id="a", owner_user_id="u", owner_email="x@example.com", intersection={}
    )
    assert api._with_artifact_titles(_public(), inside)["disclosure"]["blocked"][0]["text"] == NEW
    assert api._with_artifact_titles(_public(), outside)["disclosure"]["blocked"][0]["text"] == OLD


def test_a_trashed_destination_shows_only_the_id_to_a_non_owner(monkeypatch):
    _repo(monkeypatch, _artifact(status="trashed"))
    monkeypatch.setattr("app.artifacts.access._live_level", lambda user, artifact: "read")
    assert api._with_artifact_titles(_public(), object())["disclosure"]["blocked"][0]["text"] == OLD


def test_the_report_is_copied_not_changed_and_other_destinations_are_left_alone(monkeypatch):
    _repo(monkeypatch, _artifact())
    monkeypatch.setattr(api, "effective_level", lambda user, artifact: "read")
    source = _public()
    first = api._with_artifact_titles(source, object())
    assert source == _public()
    assert api._with_artifact_titles(source, object()) == first
    slack = {
        "disclosure": {"acknowledgements_required": [_pair("slack_channel", "C1", "x")], "blocked": []},
        "checks": [],
    }
    assert api._with_artifact_titles(slack, object()) == slack


def test_the_reduced_deputy_view_stays_blank():
    out = api._reduced_readiness(
        {
            "artifact_id": ID,
            "version_number": 1,
            "ready": False,
            "readiness_state": "needs_attention",
            "authority_epoch": 1,
            "checks": [{"code": "c", "status": "red", "kind": "local", "message": OLD}],
            "duration_ms": 0,
            "probed_connections": 0,
            "blocking_count": 0,
            "to_confirm_count": 0,
            "probe_scope": "local",
        }
    )
    assert out["disclosure"] == {"acknowledgements_required": [], "blocked": []}
    assert out["checks"][0]["message"] == ""
