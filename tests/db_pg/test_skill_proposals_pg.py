from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from tests.db_pg.test_session_taxonomy_health_pg import World

FINDINGS = "/api/admin/session-analysis/taxonomy/findings"
PROPOSALS = "/api/memory/proposals"
NOW = datetime(2026, 10, 20, 12, tzinfo=UTC)
BODY = "1. List the invoice tables first.\n2. Filter on the posting date.\n3. Check the total against the ledger."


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
            "description": "Use when someone asks for an invoice total.",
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
