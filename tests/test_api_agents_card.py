"""/api/v1/agents gains `card` additively (spec §5.7)."""

from __future__ import annotations

import uuid

import pytest


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return seeded_app["client"]


@pytest.fixture
def seeded_agent(client):
    """One 'ready' agent owned by the seeded analyst user."""
    from src.repositories import agents_repo

    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id="analyst1",
        name="Sales",
        slug="sales-" + agent_id[:8],
        role="Answers revenue questions",
        status="ready",
        plugins_mode="selected",
        connections_mode="selected",
        tables_mode="selected",
        memory_mode="selected",
    )
    return {"id": agent_id}


def _headers(seeded_app):
    return {"Authorization": f"Bearer {seeded_app['analyst_token']}"}


def test_existing_fields_survive_and_card_is_added(client, seeded_app, seeded_agent):
    rows = client.get("/api/v1/agents", headers=_headers(seeded_app)).json()["data"]
    row = next(r for r in rows if r["id"] == seeded_agent["id"])
    for legacy in ("id", "slug", "name", "model", "token_budget_monthly", "is_default", "mine"):
        assert legacy in row, "the snapshot change is additive (spec §5.7)"
    assert set(row["card"]) == {"status", "role", "counts", "slug", "ownership", "management", "sharing"}


def test_card_status_and_role_match_the_row(client, seeded_app, seeded_agent):
    rows = client.get("/api/v1/agents", headers=_headers(seeded_app)).json()["data"]
    row = next(r for r in rows if r["id"] == seeded_agent["id"])
    assert row["card"]["status"] == "ready"
    assert row["card"]["role"] == "Answers revenue questions"
    assert row["card"]["ownership"] == {"kind": "mine", "owner_name": None}
    # An interactive session may manage its own agent.
    assert row["card"]["management"]["edit"]["available"] is True
    assert row["card"]["management"]["delete"]["available"] is True


def test_get_agent_also_carries_a_card(client, seeded_app, seeded_agent):
    row = client.get(f"/api/v1/agents/{seeded_agent['id']}", headers=_headers(seeded_app)).json()
    assert set(row["card"]) == {"status", "role", "counts", "slug", "ownership", "management", "sharing"}


def test_the_default_agent_is_never_deletable_via_the_card(client, seeded_app):
    from src.repositories import agents_repo

    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id="analyst1",
        name="Default",
        slug="default-" + agent_id[:8],
        status="ready",
        is_default=True,
        plugins_mode="all",
        connections_mode="all",
        tables_mode="all",
        memory_mode="all",
    )
    rows = client.get("/api/v1/agents", headers=_headers(seeded_app)).json()["data"]
    row = next(r for r in rows if r["id"] == agent_id)
    assert row["card"]["ownership"]["kind"] == "default"
    assert row["card"]["management"]["delete"]["available"] is False
    assert row["card"]["management"]["delete"]["reason"] == "default_agent_undeletable"
