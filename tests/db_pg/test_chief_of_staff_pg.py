from __future__ import annotations

import pytest

from tests.db_pg.test_agent_share_approval_pg import _auth, _make_owner_and_group, _pg_client

pytestmark = pytest.mark.pg_only


def _switches(monkeypatch, *on: str) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name in on else real(name))


def test_off_answers_disabled(tmp_path, monkeypatch, pg_engine):
    client, _ = _pg_client(tmp_path, monkeypatch, pg_engine)
    tokens = _make_owner_and_group()
    resp = client.get("/api/v1/me/chief-of-staff", headers=_auth(tokens["owner_token"]))
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "chief_of_staff_disabled"


def test_artifact_agent_becomes_the_undeletable_chief_of_staff(tmp_path, monkeypatch, pg_engine):
    _switches(monkeypatch, "personal_artifact_agent", "chief_of_staff")
    client, _ = _pg_client(tmp_path, monkeypatch, pg_engine)
    tokens = _make_owner_and_group()
    from app.chat.agent_profile import build_profile
    from src.chief_of_staff.provisioning import NAME, instructions
    from src.personal_agent.provisioning import ensure_personal_agent
    from src.repositories import agents_repo

    artifact = ensure_personal_agent("owner1")
    headers = _auth(tokens["owner_token"])

    mine = client.get("/api/v1/me/chief-of-staff", headers=headers)
    assert mine.status_code == 200, mine.text
    assert mine.json()["id"] == artifact["agent_id"]
    agent = agents_repo().get_by_id(artifact["agent_id"])
    assert agent["name"] == NAME
    assert agent["system_prompt"] == instructions()
    assert agent["memory_write_mode"] == "propose"
    assert client.get("/api/v1/me/chief-of-staff", headers=headers).json()["id"] == artifact["agent_id"]

    about = client.put("/api/v1/me/chief-of-staff/about", headers=headers, json={"about": "I lead the data team."})
    assert about.status_code == 200, about.text
    assert about.json()["about"] == "I lead the data team."
    profile = build_profile(agents_repo().get_by_id(artifact["agent_id"]), surface="web")
    assert profile is not None
    assert "You are the Chief of Staff of Owner (owner@test.com)" in profile.claude_md
    assert "I lead the data team." in profile.claude_md

    listed = client.get("/api/v1/agents", headers=headers).json()["data"]
    row = next(r for r in listed if r["id"] == artifact["agent_id"])
    assert row["personal_agent"] is True
    assert row["card"]["management"]["delete"]["available"] is False

    refused = client.delete(f"/api/v1/agents/{artifact['agent_id']}", headers=headers)
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "chief_of_staff_undeletable"


def test_new_person_gets_one_and_the_audience_decides(tmp_path, monkeypatch, pg_engine):
    _switches(monkeypatch, "chief_of_staff")
    client, _ = _pg_client(tmp_path, monkeypatch, pg_engine)
    tokens = _make_owner_and_group(group_name="no-cos")
    from src.personal_agent import audience
    from src.repositories import personal_agents_repo

    mine = client.get("/api/v1/me/chief-of-staff", headers=_auth(tokens["grantee_token"]))
    assert mine.status_code == 200, mine.text
    assert mine.json()["slug"] == "chief-of-staff"
    assert personal_agents_repo().get("grantee1")["agent_id"] == mine.json()["id"]

    real = audience.setting
    monkeypatch.setattr(audience, "setting", lambda key: ["no-cos"] if key == "exclude_groups" else real(key))
    excluded = client.get("/api/v1/me/chief-of-staff", headers=_auth(tokens["owner_token"]))
    assert excluded.status_code == 409
    assert excluded.json()["detail"]["code"] == "chief_of_staff_not_available"


def test_landing_is_onboarding_then_the_chief_of_staff_unless_the_operator_set_a_home(tmp_path, monkeypatch, pg_engine):
    _switches(monkeypatch, "chief_of_staff")
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    monkeypatch.delenv("AGNES_HOME_ROUTE", raising=False)
    from app.auth._common import resolve_post_login_redirect
    from src.repositories import personal_agents_repo, users_repo

    assert resolve_post_login_redirect("owner1") == "/home#connect"
    bound = personal_agents_repo().get("owner1")["agent_id"]

    users_repo().update("owner1", onboarded=True)
    landing = resolve_post_login_redirect("owner1")
    assert landing == f"/agents?open={bound}"

    monkeypatch.setenv("AGNES_HOME_ROUTE", "/catalog")
    assert resolve_post_login_redirect("owner1") == "/catalog"


def test_settings_keep_one_previous_version_and_empty_priorities_clear(tmp_path, monkeypatch, pg_engine):
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    from src.repositories import agent_settings_versions_repo, agents_repo

    agents_repo().create(id="ag-self", owner_user_id="owner1", name="Self", slug="self", status="ready")
    repo = agent_settings_versions_repo()

    repo.save("ag-self", {"tone": "warm"}, by_user_id="owner1", reason="update")
    second = repo.save("ag-self", {"tone": "short"}, by_user_id="owner1", reason="update")
    latest = repo.get_latest("ag-self")
    assert latest["id"] == second["id"]
    assert latest["snapshot"] == {"tone": "short"}
    repo.delete(second["id"])
    assert repo.get_latest("ag-self") is None

    repo.set_priorities("ag-self", "1. Hiring\n2. Q4 plan")
    repo.set_priorities("ag-self", "1. Q4 plan")
    assert repo.get_priorities("ag-self") == "1. Q4 plan"
    repo.set_priorities("ag-self", "  ")
    assert repo.get_priorities("ag-self") == ""


def test_own_settings_see_an_instructions_change_and_a_failed_change_keeps_undo(tmp_path, monkeypatch, pg_engine):
    _switches(monkeypatch, "chief_of_staff")
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    from datetime import UTC, datetime

    from app.api import agent_self_settings as own
    from src.repositories import agent_settings_versions_repo, agents_repo

    agents_repo().create(
        id="ag-own", owner_user_id="owner1", name="Own", slug="own", status="ready", system_prompt="Be brief."
    )
    before = own.own_settings_version("ag-own")
    agents_repo().update("ag-own", system_prompt="Answer in Czech.")
    assert own.own_settings_version("ag-own") != before
    assert "Answer in Czech." in own.own_settings_turn_note("ag-own")

    agent = own._with_priorities(agents_repo().get_by_id("ag-own"))
    agent_settings_versions_repo().save("ag-own", {"tone": "kept"}, by_user_id="owner1", reason="update")

    def broken(*_args, **_kwargs):
        agents_repo().update("ag-own", tone="from the other session")
        raise RuntimeError("schedules store down")

    monkeypatch.setattr(own, "_replace_schedules", broken)
    with pytest.raises(RuntimeError):
        own._apply_keeping_undo(
            agent, "owner1", {"system_prompt": "Changed."}, [], datetime.now(UTC), reason="update"
        )
    restored = agents_repo().get_by_id("ag-own")
    assert restored["system_prompt"] == "Answer in Czech."
    assert restored["tone"] == "from the other session"
    assert agent_settings_versions_repo().get_latest("ag-own")["snapshot"] == {"tone": "kept"}

    agents_repo().update("ag-own", system_prompt="")
    assert "Answer in Czech." not in own.own_settings_turn_note("ag-own")
    assert "no instructions" in own.own_settings_turn_note("ag-own")


def test_setup_lock_refuses_at_once_and_writers_outnumbering_the_pool_all_finish(tmp_path, monkeypatch, pg_engine):
    _pg_client(tmp_path, monkeypatch, pg_engine)
    _make_owner_and_group()
    import threading
    from concurrent.futures import ThreadPoolExecutor

    import sqlalchemy as sa

    from src.repositories import agent_settings_versions_repo, agents_repo
    from src.repositories.agent_settings_versions_pg import AgentSettingsVersionsPgRepository, SetupBusy

    repo = agent_settings_versions_repo()
    with repo.setup_lock("ag-1"):
        with pytest.raises(SetupBusy):
            with repo.setup_lock("ag-1"):
                pass
        with repo.setup_lock("ag-2"):
            pass

    writers = 8
    for n in range(writers):
        agents_repo().create(id=f"ag-w{n}", owner_user_id="owner1", name=f"W{n}", slug=f"w{n}", status="ready")
    small = sa.create_engine(repo._engine.url, pool_size=2, max_overflow=0, pool_timeout=3)
    tight = AgentSettingsVersionsPgRepository(small)
    all_holding = threading.Barrier(writers, timeout=20)

    def write(n: int) -> None:
        with tight.setup_lock(f"ag-w{n}"):
            all_holding.wait()
            tight.set_priorities(f"ag-w{n}", f"priority {n}")

    try:
        with ThreadPoolExecutor(writers) as pool:
            for result in [pool.submit(write, n) for n in range(writers)]:
                result.result()
    finally:
        small.dispose()
    assert [repo.get_priorities(f"ag-w{n}") for n in range(writers)] == [f"priority {n}" for n in range(writers)]
