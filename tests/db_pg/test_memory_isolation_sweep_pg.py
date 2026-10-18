from __future__ import annotations

import inspect
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.routing import APIRoute

from src.corporate_memory.scope import MemoryReader
from tests.test_memory_reader_guard import ERASURE, REPOSITORIES, WRITES, _public_methods

pytestmark = pytest.mark.pg

SECRET = "zz-private-marker-7f3a"

PREFIXES = ("/api/memory", "/api/knowledge/search", "/api/sync", "/api/v1/agents/{agent_id}/memories")

SINCE = datetime(2000, 1, 1, tzinfo=UTC)

EXEMPT_READS = {
    "MemoryItemsPgRepository.chat_conversations": "reads session facets, not memory rows",
}


@pytest.fixture
def isolation_world(tmp_path, monkeypatch, pg_engine):
    from app.auth.jwt import create_access_token
    from src.repositories import (
        agents_repo,
        improvement_proposals_repo,
        memory_checks_repo,
        memory_item_usage_repo,
        memory_items_repo,
        memory_signals_repo,
        user_groups_repo,
    )
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    agent = agents_repo().get_or_create_default("analyst1")
    closed = user_groups_repo().create("Closed group", created_by="admin1")
    statement = f"The analyst keeps {SECRET} private."
    items = memory_items_repo()
    for item_id, scope in (
        ("mi_personal", "user:analyst1"),
        ("mi_agent", f"agent:{agent['id']}/user:analyst1"),
    ):
        items.create_item(
            item_id=item_id,
            title=SECRET,
            statement=statement,
            entities=[],
            scope=scope,
            domain_ids=[],
            provenance="proposal",
            proposal_id=None,
            created_by="admin1",
        )
    items.create_item(
        item_id="mi_closed",
        title="closed",
        statement="A closed group keeps this.",
        entities=[],
        scope=f"group:{closed['id']}",
        domain_ids=[],
        provenance="proposal",
        proposal_id=None,
        created_by="admin1",
    )
    proposal = improvement_proposals_repo().create(
        action="create",
        subject=SECRET,
        payload={"statement": statement, "scope": "user:analyst1", "domain_ids": []},
        created_by="admin1",
    )
    signal = {
        "signal_ordinal": 0,
        "user_id": "analyst1",
        "signal_kind": "user_stated_self",
        "subject": SECRET,
        "statement": statement,
        "evidence_quote": "kept private",
        "evidence_turn_ids": [0],
        "audience_hint": "personal",
        "entities": [],
        "pii_findings": [],
        "model": "m",
        "content_hash": "h-secret",
    }
    signals = memory_signals_repo()
    signals.record_personal_signals(
        source="chat",
        thread_id="t-secret",
        conversation_end=datetime.now(UTC),
        prompt_version=5,
        rows=[{**signal, "owner_user_id": "analyst1"}],
    )
    signals.record_agent_signals(
        source="chat",
        thread_id="t-secret",
        conversation_end=datetime.now(UTC),
        prompt_version=5,
        rows=[{**signal, "signal_kind": "user_taught", "audience_hint": "org-wide", "agent_id": agent["id"]}],
    )
    checks = memory_checks_repo()
    check = checks.create_check(
        question=statement, expectations={}, runs_per_check=1, created_by="admin1", item_id="mi_personal"
    )
    evaluation = checks.open_evaluation(
        proposal_id=proposal["id"],
        trigger="proposal",
        runs_per_arm=1,
        margin=0.0,
        leased_by=SECRET,
        lease_seconds=0,
    )
    checks.open_recheck(
        item_id="mi_personal", item_revision=1, runs_per_arm=1, margin=0.0, leased_by=SECRET, lease_seconds=0
    )
    run = checks.ensure_run(
        evaluation_id=evaluation["id"], check_id=check["id"], arm="candidate", role="proposal", overlay=[SECRET]
    )
    checks.add_attempt(
        session_id=f"s-{SECRET}",
        run_id=run["id"],
        evaluation_id=evaluation["id"],
        check_id=check["id"],
        arm="candidate",
        ordinal=0,
        proposal_ids=[proposal["id"]],
    )
    memory_item_usage_repo().record(
        source="chat", thread_id="t-secret", kind="retrieved", refs=[("mi_personal", 1)], user_id=SECRET
    )
    return SimpleNamespace(
        client=client,
        admin={"Authorization": f"Bearer {admin_token}"},
        analyst={"Authorization": f"Bearer {create_access_token('analyst1', 'analyst@test.com')}"},
        ids={
            "item_id": "mi_personal",
            "proposal_id": proposal["id"],
            "agent_id": agent["id"],
            "memory_id": "mi_personal",
            "check_id": check["id"],
            "evaluation_id": evaluation["id"],
        },
        agent=agent,
        proposal=proposal,
        check=check,
        evaluation=evaluation,
        run=run,
    )


def _routes(app):
    return sorted(
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute) and route.path.startswith(PREFIXES)
        for method in route.methods & {"GET"}
    )


def test_no_memory_route_returns_a_personal_or_agent_scoped_row_to_anyone(isolation_world):
    client, seeded = isolation_world.client, isolation_world.ids
    reached = []
    for method, path in _routes(client.app):
        url = re.sub(r"\{(\w+)\}", lambda m: seeded.get(m.group(1), "missing"), path)
        for headers in (isolation_world.admin, isolation_world.analyst):
            params = {"q": "analyst keeps private"} if "search" in path else {}
            response = client.request(method, url, headers=headers, params=params)
            assert SECRET not in response.text, f"{method} {path} returned a personal or agent row"
            reached.append(path)
    assert reached, "the sweep reached no route"


def _argument(name, world, conn):
    values = {
        "item_id": "mi_personal",
        "item_ids": ["mi_personal", "mi_agent"],
        "proposal_id": world.proposal["id"],
        "proposal_ids": [world.proposal["id"]],
        "source": "chat",
        "thread_id": "t-secret",
        "thread_ids": ["t-secret"],
        "owner_user_id": "analyst1",
        "agent_id": world.agent["id"],
        "content_hash": "h-secret",
        "since": SINCE,
        "until": datetime.now(UTC) + timedelta(days=1),
        "now": datetime.now(UTC),
        "idle_before": datetime.now(UTC) + timedelta(days=1),
        "updated_before": datetime.now(UTC) + timedelta(days=1),
        "limit": 100,
        "prompt_version": 5,
        "people": ["analyst1"],
        "user_ids": ["analyst1", "admin1"],
        "stale_after_days": 0,
        "origin": "explicit",
        "source_ref": "missing",
        "user_id": "analyst1",
        "external_id": "missing",
        "include_decided": True,
        "question_key": "missing",
        "statement_norm": f"the analyst keeps {SECRET} private.",
        "target_id": "mi_personal",
        "action": "create",
        "target_kind": "memory",
        "key": "scope",
        "value": "user:analyst1",
        "interval_days": 0,
        "cutoff": datetime.now(UTC) + timedelta(days=1),
        "conn": conn,
        "created_by": "admin1",
        "evaluation_id": world.evaluation["id"],
        "check_id": world.check["id"],
        "run_id": world.run["id"],
        "session_id": f"s-{SECRET}",
        "question_id": None,
        "k": "missing",
        "domain_id": None,
        "id": "mi_personal",
        "session_ids": ["t-secret"],
    }
    return values[name]


def test_no_memory_repository_read_returns_a_personal_or_agent_row_to_the_organisation(isolation_world):
    from src import db_pg
    from src.repositories import (
        improvement_proposals_repo,
        memory_checks_repo,
        memory_item_usage_repo,
        memory_items_repo,
        memory_notes_repo,
        memory_open_questions_repo,
        memory_signals_repo,
    )

    instances = {
        "MemoryNotesPgRepository": memory_notes_repo(),
        "MemoryItemsPgRepository": memory_items_repo(),
        "ImprovementProposalsPgRepository": improvement_proposals_repo(),
        "MemorySignalsPgRepository": memory_signals_repo(),
        "MemoryChecksPgRepository": memory_checks_repo(),
        "MemoryItemUsagePgRepository": memory_item_usage_repo(),
        "MemoryOpenQuestionsPgRepository": memory_open_questions_repo(),
    }
    swept, unbuildable = [], []
    with db_pg.get_engine().connect() as conn:
        for cls in REPOSITORIES:
            for name, method in _public_methods(cls).items():
                key = f"{cls.__name__}.{name}"
                if name in WRITES or name in ERASURE or key in EXEMPT_READS:
                    continue
                kwargs, args = {}, []
                try:
                    for param in list(inspect.signature(method).parameters.values())[1:]:
                        if param.name == "reader" or param.default is not inspect.Parameter.empty:
                            continue
                        value = _argument(param.name, isolation_world, conn)
                        if param.kind is inspect.Parameter.KEYWORD_ONLY:
                            kwargs[param.name] = value
                        else:
                            args.append(value)
                except KeyError as missing:
                    unbuildable.append(f"{key} needs {missing}")
                    continue
                try:
                    result = getattr(instances[cls.__name__], name)(*args, reader=MemoryReader.organisation(), **kwargs)
                except ValueError:
                    result = None
                assert SECRET not in repr(result), f"{key} returned a personal or agent row to the organisation"
                swept.append(key)
    assert not unbuildable, f"reads the sweep cannot call; add an argument or an EXEMPT_READS reason: {unbuildable}"
    assert not set(EXEMPT_READS) - {f"{c.__name__}.{n}" for c in REPOSITORIES for n in _public_methods(c)}
    reads = {
        f"{cls.__name__}.{name}"
        for cls in REPOSITORIES
        for name in _public_methods(cls)
        if name not in WRITES and name not in ERASURE and f"{cls.__name__}.{name}" not in EXEMPT_READS
    }
    assert set(swept) == reads
    assert {key.split(".")[0] for key in swept} == {cls.__name__ for cls in REPOSITORIES}
