from __future__ import annotations

import pytest

pytestmark = pytest.mark.pg


@pytest.fixture
def env(pg_engine_with_schema, monkeypatch, tmp_path):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    build_seeded_client("pg", tmp_path, monkeypatch, pg_engine_with_schema)


def test_the_profile_is_seeded_once_and_admin_editable(env):
    from app.agents_model import is_admin_manageable_system_agent
    from app.services.memory_improvement_profile import ensure_memory_improvement_agent_profile
    from src.corporate_memory.improvement_prompt import DEFAULT_POLICY

    first = ensure_memory_improvement_agent_profile()
    assert first["slug"] == "memory-improvement"
    assert first["system_prompt"] == DEFAULT_POLICY
    assert first["memory_write_mode"] == "off"
    assert is_admin_manageable_system_agent(first) is True
    assert ensure_memory_improvement_agent_profile()["id"] == first["id"]


def test_an_edited_policy_is_used_and_survives_reseeding(env):
    from app.services.memory_improvement_profile import (
        ensure_memory_improvement_agent_profile,
        get_memory_improvement_policy_text,
    )
    from src.repositories import agents_repo

    profile = ensure_memory_improvement_agent_profile()
    agents_repo().update(profile["id"], system_prompt="Only propose metric definitions.")
    ensure_memory_improvement_agent_profile()
    assert get_memory_improvement_policy_text() == "Only propose metric definitions."


def test_an_unedited_superseded_default_reads_as_the_current_default(env, monkeypatch):
    import hashlib

    from app.services import memory_improvement_profile
    from src.corporate_memory.improvement_prompt import DEFAULT_POLICY
    from src.repositories import agents_repo

    profile = memory_improvement_profile.ensure_memory_improvement_agent_profile()
    agents_repo().update(profile["id"], system_prompt="An older built-in policy.")
    monkeypatch.setattr(
        memory_improvement_profile,
        "SUPERSEDED_DEFAULT_POLICY_SHA256",
        frozenset({hashlib.sha256(b"An older built-in policy.").hexdigest()}),
    )
    assert memory_improvement_profile.get_memory_improvement_policy_text() == DEFAULT_POLICY
    assert agents_repo().get_by_id(profile["id"])["system_prompt"] == "An older built-in policy."


def test_a_missing_profile_falls_back_to_the_default(env):
    from app.services.memory_improvement_profile import get_memory_improvement_policy_text
    from src.corporate_memory.improvement_prompt import DEFAULT_POLICY

    assert get_memory_improvement_policy_text() == DEFAULT_POLICY
