from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

from src.workflows import service as workflows
from src.workflows.canonical import parse_definition_text
from src.workflows.readiness import readiness
from tests.db_pg.test_workflows_authority_pg import (  # noqa: F401
    LENDER,
    OWNER,
    Prober,
    _artifacts_env,
    _grant,
    _save,
    switch,
    world,
)

pytestmark = pytest.mark.pg_only

TEMPLATE = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "_builtin_marketplace"
    / "plugins"
    / "workflow-designer"
    / "skills"
    / "workflow-designer"
    / "examples"
    / "campaign-with-partner-email.yaml"
)
ON = {
    "agent_workflows",
    "workflow_data_reads",
    "workflow_jira_actions",
    "workflow_email_send",
    "workflow_rework_loops",
    "workflow_shared_agents",
}
OWN_AGENTS = {
    "your-sales-analyst": "wfa-sales",
    "your-market-analyst": "wfa-market",
    "your-compliance-agent": "wfa-compliance",
    "your-writer-agent": "wfa-writer",
}
LENT_AGENTS = {"your-reviewer-agent": "wfa-reviewer", "your-chief-of-staff": "wfa-cos"}


@pytest.fixture(autouse=True)
def _all_on(monkeypatch):
    monkeypatch.setattr("app.switches.switch_value", lambda name, *a, **k: name in ON)


def _seed(world):  # noqa: F811
    from src.repositories import agents_repo, file_corpora_repo, mcp_sources_repo, table_registry_repo

    for slug, agent_id in OWN_AGENTS.items():
        agents_repo().create(id=agent_id, owner_user_id=OWNER, name=slug, slug=slug, status="ready")
    for slug, agent_id in LENT_AGENTS.items():
        agents_repo().create(id=agent_id, owner_user_id=LENDER, name=slug, slug=slug, status="ready")
    table_registry_repo().register(id="t_sales", name="your_sales_table", source_type="keboola", query_mode="local")
    table_registry_repo().register(
        id="t_campaigns", name="your_campaigns_table", source_type="keboola", query_mode="local"
    )
    collection = file_corpora_repo().create(name="Campaigns", slug="campaigns", description=None, created_by=OWNER)
    mcp_sources_repo().upsert(id="src-jira", name="Jira", transport="http", url="https://src-jira.example.com/mcp")
    from src.db import SYSTEM_EVERYONE_GROUP

    with world.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO tool_registry (tool_id, source_id, original_name, exposed_name, mode, mutating) "
                "VALUES ('t-jira', 'src-jira', 'createJiraIssue', 'createJiraIssue', 'passthrough', TRUE)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO tool_grants (tool_id, group_id, allow_mutating) "
                "SELECT 't-jira', id, TRUE FROM user_groups WHERE name = :n"
            ),
            {"n": SYSTEM_EVERYONE_GROUP},
        )
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo

    admin = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    user_group_members_repo().add_member(OWNER, admin["id"], source="system_seed")
    return collection if isinstance(collection, str) else collection["id"]


def _definition(world, collection: str) -> dict:  # noqa: F811
    raw = parse_definition_text(TEMPLATE.read_text(encoding="utf-8"))
    b = raw["bindings"]
    b["owner"] = {"person": f"{OWNER}@example.com"}
    b["sender_person"] = {"person": f"{LENDER}@example.com"}
    for name, slug in (
        ("analyst_sales", "your-sales-analyst"),
        ("analyst_market", "your-market-analyst"),
        ("compliance", "your-compliance-agent"),
        ("writer", "your-writer-agent"),
    ):
        b[name] = {"agent": slug}
    b["reviewer"] = {"agent": "your-reviewer-agent", "owner": "$bindings.sender_person"}
    b["cos"] = {"agent": "your-chief-of-staff", "owner": "$bindings.sender_person"}
    b["brief"] = {"artifact": _save(world)}
    b["campaigns"] = {"collection": collection}
    b["slack"] = {"connection": "Slack"}
    b["jira"] = {"connection": "Jira"}
    return raw


def test_the_campaign_template_is_ready_but_for_the_owners_own_steps(world):  # noqa: F811
    collection = _seed(world)
    raw = _definition(world, collection)
    assert list(raw["trigger"]) == ["form"]
    assert not any("by" in next(iter(s.values())) for s in raw["do"])
    aid = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=raw, artifacts_service=world.svc)[
        "artifact_id"
    ]
    for slug, step in (("your-reviewer-agent", "hand_off"), ("your-chief-of-staff", "mail")):
        _grant(aid, connection=f"agent:{slug}", operations=[f"approve:{step}"])
    prober = Prober()
    first = readiness(aid, 1, probe=False, prober=prober)
    pairs = first.disclosure["acknowledgements_required"]
    assert first.disclosure["blocked"] == []
    assert {(p["source"]["kind"], p["destination"]["kind"]) for p in pairs} >= {
        ("agnes_table", "email"),
        ("collection", "email"),
        ("email_reply", "slack_channel"),
        ("email_reply", "jira_project"),
        ("email_reply", "artifact"),
    }
    report = readiness(aid, 1, acknowledged=[p["pair_id"] for p in pairs], probe=False, prober=prober)
    reds = {c.code for c in report.checks if c.status != "ok"}
    assert reds == {
        "mail_not_configured",
        "replies_authserv_missing",
        "replies_mailbox_missing",
        "replies_template_invalid",
        "sender_consent_missing",
    }
