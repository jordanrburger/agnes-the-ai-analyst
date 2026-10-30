from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from tests.db_pg.test_session_taxonomy_health_pg import World

FINDINGS = "/api/admin/session-analysis/taxonomy/findings"
PROPOSALS = "/api/memory/proposals"
NOW = datetime(2026, 10, 20, 12, tzinfo=UTC)
BODY = (
    "1. List the invoice tables first and confirm which one holds posted invoices.\n"
    "2. Filter on the posting date, not the invoice date, for the period the person asked about.\n"
    "3. Check the total against the ledger and say which currency every figure is in."
)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class _Extractor:
    model = "fake-model"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def extract_json(self, *, prompt, max_tokens, json_schema, schema_name, system=None, timeout_s=None):
        self.prompts.append(prompt)
        return {
            "procedural": True,
            "reason": "The assistant keeps skipping the date check.",
            "name": "invoice-totals",
            "description": "Use when someone asks for an invoice total for a period: it checks dates and currency.",
            "body": BODY,
            "overlaps": "",
        }


def _write_config(static: Path, analysis: dict) -> None:
    (static / "instance.yaml").write_text(yaml.safe_dump(
            {"instance": {"name": "Test"}, "session_analysis": analysis, "corporate_memory_v2": {"enabled": True}}
        ))


@pytest.fixture
def world(seeded_app_both, monkeypatch, tmp_path):
    if seeded_app_both["backend"] != "pg":
        pytest.skip("Skill proposals are Postgres-only")
    static = tmp_path / "config"
    static.mkdir()
    analysis = {
        "enabled": True,
        "findings": {"enabled": True, "low_success_min_conversations": 3, "low_success_min_users": 2},
        "skill_proposals": {"enabled": True},
    }
    _write_config(static, analysis)
    monkeypatch.setenv("CONFIG_DIR", str(static))
    from config import loader

    monkeypatch.setattr(loader, "CONFIG_DIR", Path(static))
    from app.instance_config import reset_cache
    from src.db_pg import get_engine

    reset_cache()
    w = World(get_engine())
    w.node("theme", "theme")
    w.node("billing", "category", parent="theme")
    w.node("invoices", "topic", parent="billing")
    w.node("forecasts", "topic", parent="billing")
    w.run({1: "invoices", 2: "forecasts"})
    for i, user in enumerate(["u1", "u2", "u3"]):
        w.conversation(f"inv{i}", cluster=1, user=user, ok=False, failure="misunderstanding")
    for i in range(12):
        w.conversation(f"fc{i}", cluster=2, user=f"u{i}")
    return {**seeded_app_both, "static": static, "analysis": analysis}


def _make_curator() -> None:
    from src.repositories import (
        memory_domains_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    group = user_groups_repo().create("Finance curators", created_by="admin1")
    user_group_members_repo().add_member("analyst1", group["id"], "admin", "admin1")
    resource_grants_repo().create(group["id"], "memory_domain_curation", "md_finance", assigned_by="admin1")


def _draft(extractor):
    from app.worker.kinds_session_topic_findings import run as findings
    from app.worker.kinds_skill_draft import run

    findings(now=NOW)
    return run(now=NOW, extractor=extractor)


def test_a_low_success_topic_gets_a_skill_proposal_only_an_admin_reviews_and_can_only_reject(world):
    client, admin, analyst = world["client"], _auth(world["admin_token"]), _auth(world["analyst_token"])
    extractor = _Extractor()

    assert _draft(extractor) == {
        "status": "ok",
        "findings": 1,
        "drafted": 1,
        "to_memory": 0,
        "held": 0,
        "undecided": 0,
        "superseded": 0,
    }
    assert not any(f"inv{i}" in extractor.prompts[0] for i in range(3))
    finding = next(f for f in client.get(FINDINGS, headers=admin).json()["findings"] if f["kind"] == "low_success")
    assert (finding["status"], finding["routing"]["route"], finding["routing"]["model"]) == (
        "acted",
        "skill",
        "fake-model",
    )

    listed = client.get(PROPOSALS, params={"target_kind": "skill", "status": "open"}, headers=admin).json()
    [proposal] = listed["proposals"]
    assert proposal["id"] == finding["proposal_id"]
    assert (proposal["skill"]["finding_id"], proposal["skill"]["target"]["kind"]) == (finding["id"], "new")
    assert proposal["skill"]["body"] == BODY and proposal["support_distinct_users"] == 0
    detail = client.get(f"{PROPOSALS}/{proposal['id']}", headers=admin).json()
    assert detail["evidence"] == [] and "inv0" not in repr(detail)

    _make_curator()
    assert client.get(PROPOSALS, params={"target_kind": "skill"}, headers=analyst).status_code == 403
    assert client.get(f"{PROPOSALS}/{proposal['id']}", headers=analyst).status_code == 403
    curator_reject = client.patch(f"{PROPOSALS}/{proposal['id']}", json={"decision": "reject"}, headers=analyst)
    assert curator_reject.status_code == 403
    approve = client.patch(f"{PROPOSALS}/{proposal['id']}", json={"decision": "approve"}, headers=admin)
    assert approve.status_code == 409 and approve.json()["detail"]["error"] == "skill_apply_unavailable"
    reject = client.patch(f"{PROPOSALS}/{proposal['id']}", json={"decision": "reject"}, headers=admin)
    assert reject.status_code == 200 and reject.json()["proposal"]["status"] == "rejected"

    assert _draft(extractor)["findings"] == 0
    assert len(extractor.prompts) == 1

    from app.instance_config import reset_cache

    _write_config(world["static"], {**world["analysis"], "skill_proposals": {"enabled": False}})
    reset_cache()
    assert client.get(PROPOSALS, params={"target_kind": "skill"}, headers=admin).status_code == 404
    assert client.get(f"{PROPOSALS}/{proposal['id']}", headers=admin).status_code == 404
    hidden = next(f for f in client.get(FINDINGS, headers=admin).json()["findings"] if f["id"] == finding["id"])
    assert hidden["routing"] is None and hidden["proposal_id"] is None

def _turn_on_apply(monkeypatch) -> None:
    import os

    from app.instance_config import reset_cache

    path = Path(os.environ["CONFIG_DIR"]) / "instance.yaml"
    config = yaml.safe_load(path.read_text())
    config["session_analysis"]["skill_proposals"]["apply"] = True
    path.write_text(yaml.safe_dump(config))
    reset_cache()


def _settle_checks(proposal_id: str, *, verdict: str, reason: str) -> None:
    from src.repositories import improvement_proposals_repo, memory_checks_repo
    from src.session_analysis.skill_checks import checked_target_kinds

    proposals, checks = improvement_proposals_repo(), memory_checks_repo()
    assert [p["id"] for p in proposals.claim_for_evaluation(limit=5, target_kinds=checked_target_kinds())] == [
        proposal_id
    ]
    evaluation = checks.open_evaluation(
        proposal_id=proposal_id, trigger="proposal", runs_per_arm=1, margin=0.0, leased_by="test", lease_seconds=60
    )
    assert checks.close_evaluation(
        evaluation["id"], status=verdict, reason=reason, baseline_rate=None, candidate_rate=None, cost_usd=0.0
    )
    assert proposals.finish_evaluation(proposal_id, status=verdict)


def test_with_apply_on_a_skill_is_checked_then_published_to_the_store_for_the_chosen_groups(world, monkeypatch):
    from src.repositories import improvement_proposals_repo, resource_grants_repo, store_entities_repo
    from src.session_analysis.skill_checks import checked_target_kinds

    client, admin = world["client"], _auth(world["admin_token"])
    proposals = improvement_proposals_repo()
    assert "skill" not in checked_target_kinds()
    _draft(_Extractor())
    [proposal] = client.get(PROPOSALS, params={"target_kind": "skill"}, headers=admin).json()["proposals"]
    assert proposal["status"] == "unverified"
    url = f"{PROPOSALS}/{proposal['id']}"
    _turn_on_apply(monkeypatch)
    assert "skill" in checked_target_kinds()

    unchecked = client.patch(url, json={"decision": "approve", "groups": ["everyone"]}, headers=admin)
    assert unchecked.status_code == 409 and unchecked.json()["detail"]["error"] == "skill_not_checked"
    assert proposals.requeue_for_evaluation(
        proposal["id"], statuses=("unverified",), target_kinds=checked_target_kinds()
    )
    memory = proposals.create(action="create", subject="later memory", payload={"statement": "s", "domain_ids": []})
    [first] = proposals.claim_for_evaluation(limit=1, target_kinds=checked_target_kinds())
    assert first["id"] == memory["id"]

    running = client.patch(url, json={"decision": "approve", "groups": ["everyone"]}, headers=admin)
    assert running.status_code == 409 and running.json()["detail"]["error"] == "skill_checks_running"

    _settle_checks(proposal["id"], verdict="unverified", reason="budget_exhausted")
    incomplete = client.patch(url, json={"decision": "approve", "groups": ["everyone"]}, headers=admin)
    assert incomplete.status_code == 409 and incomplete.json()["detail"]["error"] == "skill_check_incomplete"
    assert proposals.requeue_for_evaluation(
        proposal["id"], statuses=("unverified",), target_kinds=checked_target_kinds()
    )
    _settle_checks(proposal["id"], verdict="verified", reason="verified")
    no_groups = client.patch(url, json={"decision": "approve"}, headers=admin)
    assert no_groups.status_code == 422 and no_groups.json()["detail"]["error"] == "skill_groups_required"

    approved = client.patch(url, json={"decision": "approve", "groups": ["everyone"]}, headers=admin)
    assert approved.status_code == 200, approved.text
    applied = approved.json()["proposal"]["skill"]["applied"]
    assert (approved.json()["proposal"]["status"], applied["destination"], applied["groups"]) == (
        "applied",
        "store",
        ["everyone"],
    )
    assert applied["groups_failed"] == []
    entity = store_entities_repo().get(applied["entity_id"])
    assert (entity["type"], entity["name"], entity["publisher_kind"]) == ("skill", "invoice-totals", "organization")
    from app.services.skill_apply import _published_before
    from src.corporate_memory.scope import MemoryReader
    from src.session_analysis.skill_checks import drafted_skill

    name, description, body = drafted_skill(proposals.get(proposal["id"], reader=MemoryReader.organisation()))
    owner = {"id": entity["owner_user_id"]}
    assert _published_before(name, description, body, user=owner) == (entity["id"], entity["version"])
    assert _published_before(name, description, body + "\n4. Changed.", user=owner) is None
    grants = [g for g in resource_grants_repo().list_all("store_entity") if g["resource_id"] == applied["entity_id"]]
    assert [(g["requirement"], g.get("scope")) for g in grants] == [("required", "everyone")]
