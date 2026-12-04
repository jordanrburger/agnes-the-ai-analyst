from __future__ import annotations

import pytest

from src.corporate_memory.scope import MemoryReader

pytestmark = pytest.mark.pg

GROUP = "group:g_eng"
TOKEN = "Deploy with ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"


@pytest.fixture
def store(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg
    from src.corporate_memory import autopilot, reach

    db_pg.dispose()
    db_pg.get_engine()
    monkeypatch.setattr(autopilot, "autopilot_on", lambda: True)
    monkeypatch.setattr(reach, "autopilot_reach", lambda: reach.REACH_EVERYONE)
    from src.repositories import improvement_proposals_repo, memory_domains_repo, memory_items_repo

    hr = memory_domains_repo().create(name="HR", slug="hr", description=None, icon=None, color=None, created_by="u")
    monkeypatch.setattr(reach, "_listed_sensitive_domains", lambda: ["hr"])
    items = memory_items_repo()
    for item_id, statement, domains in (
        ("mem_eng", "Releases go out on Tuesdays.", []),
        ("mem_hr", "Salary bands are reviewed in March.", [hr]),
        ("mem_secret", TOKEN, []),
        ("mem_password", "The warehouse password is Hunter2024!", []),
        ("mem_all", "The warehouse is Snowflake.", []),
    ):
        items.create_item(
            item_id=item_id,
            title=item_id,
            statement=statement,
            entities=[],
            scope="all" if item_id == "mem_all" else GROUP,
            domain_ids=domains,
            provenance="proposal",
            proposal_id="prop_" + item_id,
            created_by="u",
        )
    proposals = improvement_proposals_repo()
    open_update = proposals.create(
        action="update",
        subject="releases",
        target_id="mem_eng",
        payload={"title": "releases", "statement": "Releases go out on Tuesdays and Thursdays.", "scope": GROUP},
    )
    return items, proposals, open_update["id"]


def _scopes(items) -> dict[str, str]:
    return {r["id"]: r["scope"] for r in items.list_active_for_delivery(reader=MemoryReader.organisation())}


def test_widening_reaches_everyone_except_sensitive_domains_and_secrets_and_is_safe_to_rerun(store):
    from src.corporate_memory.autopilot import held_for_people
    from src.corporate_memory.reach import widen_to_everyone

    items, proposals, update_id = store
    dry = widen_to_everyone(actor_id="u_admin", dry_run=True)
    assert [r["id"] for r in dry.items] == ["mem_eng"] and _scopes(items)["mem_eng"] == GROUP

    done = widen_to_everyone(actor_id="u_admin")
    assert {r["id"] for r in done.items} == {"mem_eng"} and [r["id"] for r in done.proposals] == [update_id]
    kept = {(r["id"], r["reason"]) for r in done.kept}
    assert kept == {("mem_hr", "sensitive_domain"), ("mem_secret", "secret"), ("mem_password", "secret")}
    assert _scopes(items) == {
        "mem_eng": "all",
        "mem_hr": GROUP,
        "mem_secret": GROUP,
        "mem_password": GROUP,
        "mem_all": "all",
    }
    widened = items.get("mem_eng", reader=MemoryReader.organisation())
    assert (widened["revision"], widened["proposal_id"]) == (2, "prop_mem_eng")
    assert proposals.get(update_id, reader=MemoryReader.organisation())["payload"]["scope"] == "all"

    again = widen_to_everyone(actor_id="u_admin")
    assert again.items == [] and again.proposals == [] and len(again.kept) == 3

    widen_hr = {"action": "update", "target_id": "mem_hr", "payload": {"title": "t", "statement": "s", "scope": "all"}}
    assert held_for_people(widen_hr, target_scope=GROUP) == "widens_item"
    widen_eng = {**widen_hr, "target_id": "mem_eng"}
    assert held_for_people(widen_eng, target_scope=GROUP) is None


def test_an_update_of_a_group_item_is_proposed_for_everyone_unless_kept_narrow(store):
    from types import SimpleNamespace

    from src.corporate_memory.improvement_agent import _Run
    from src.corporate_memory.improvement_decision import Decision
    from src.corporate_memory.reach import sensitive_domain_ids

    hr = sorted(sensitive_domain_ids())
    run = SimpleNamespace(reach_everyone=True, sensitive_domains=frozenset(hr))
    signal = {"signal_kind": "user_corrected"}

    def scope_of(statement, domains):
        decision = Decision("update", "mem_eng", (), "releases", statement, (), "correction", False)
        return _Run._reach_scope(run, GROUP, domains, decision, signal)

    assert scope_of("Releases go out on Thursdays.", []) == "all"
    assert scope_of("Salary bands move in April.", hr) == GROUP
    assert scope_of(TOKEN, []) == GROUP
    assert _Run._reach_scope(SimpleNamespace(reach_everyone=False), GROUP, [], None, signal) == GROUP
