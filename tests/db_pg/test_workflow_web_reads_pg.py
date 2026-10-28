from __future__ import annotations

import dataclasses
from types import SimpleNamespace

import httpx
import pytest

from src.workflows import activation as act
from src.workflows import service as workflows
from src.workflows import web_sources
from src.workflows.actions import web_reads
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.engine.executors import AttemptRef, StepContext
from src.workflows.readiness import readiness
from tests.db_pg.test_workflow_actions_pg import FakeBudget
from tests.db_pg.test_workflows_pg import OWNER, _artifacts_env, _running_run, svc  # noqa: F401

pytestmark = pytest.mark.pg_only

ON = {"agent_workflows", "workflow_web_reads"}
ATTEMPT = AttemptRef("inv", "att", 1, False)
URL = "https://example.com/partners"


@pytest.fixture
def state(monkeypatch):
    from app import switches

    real = switches.switch_value
    holder = {"on": set(ON)}
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, *a, **k: name in holder["on"] if name in ON else real(name, *a, **k),
    )
    return holder


def _definition(domain: str = "example.com") -> dict:
    return {
        "workflow": "event-scout",
        "goal": "Scout the partner pages",
        "owner": "owner@example.com",
        "trigger": "manual",
        "budget": {"usd": 5},
        "bindings": {"site": {"web_domain": domain}},
        "do": [{"pages": {"call": "web.fetch", "input": {"domains": ["$bindings.site"], "urls": [URL]}}}],
    }


@pytest.fixture
def world(svc, state):  # noqa: F811
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo

    admin = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    user_group_members_repo().add_member(OWNER, admin["id"], source="system_seed")
    return SimpleNamespace(svc=svc)


def _save(world, raw: dict | None = None) -> str:
    saved = workflows.create_workflow(
        actor={"id": OWNER}, title=None, raw=raw or _definition(), artifacts_service=world.svc
    )
    return saved["artifact_id"]


def _ctx(run: dict) -> StepContext:
    return StepContext(
        run_id=run["id"],
        root_run_id=run["root_run_id"],
        depth=0,
        artifact_id=run["artifact_id"],
        activation_id=run["activation_id"],
        owner_user_id=OWNER,
        initiator_user_id=OWNER,
        mode="live",
        authority_epoch=run["authority_epoch"],
        step_run_id="sr",
        step_name="pages",
        step_path="pages",
        branch="",
        iteration=0,
        attempt=1,
        max_attempts=1,
        invocation_key="pages#0",
        kind="call",
        body={"call": "web.fetch", "input": {"domains": ["$bindings.site"], "urls": [URL]}},
        resolved={"input": {"domains": ["example.com"], "urls": [URL]}},
        bindings={"site": {"kind": "web_domain", "value": "example.com"}},
        execution_snapshot={},
        worker="w",
        budget=FakeBudget(),
    )


@pytest.fixture
def served(monkeypatch):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<title>Partners</title><p>Bank</p>")

    monkeypatch.setattr(web_sources, "make_transport", lambda deadline_at: httpx.MockTransport(handler))
    return requests


def _chained_definition() -> dict:
    raw = _definition()
    raw["do"].append(
        {
            "more": {
                "call": "web.fetch",
                "input": {"domains": ["$bindings.site"], "urls": ["$pages.output.results[0].links[0].url"]},
            }
        }
    )
    return raw


def _more_ctx(run: dict, link: str, source: str = "pages") -> StepContext:
    base = _ctx(run)
    return dataclasses.replace(
        base,
        step_name="more",
        step_path="more",
        invocation_key="more#0",
        body={
            "call": "web.fetch",
            "input": {
                "domains": ["$bindings.site"],
                "urls": [f"${source}.output.results[0].links[0].url"],
            },
        },
        resolved={"input": {"domains": ["example.com"], "urls": [link]}},
    )


def _finish_step(run: dict, name: str, *, seeded: bool) -> None:
    from src.repositories import workflow_engine_repo

    repo = workflow_engine_repo()
    step = repo.ensure_step(run["root_run_id"], run["id"], name, "", 0, 1, fence=None)
    output = {"results": [{"links": [{"text": "Bank", "url": "https://example.com/partners/bank"}]}], "sources": []}
    decision = {"seeded": True, "from_run": "earlier"} if seeded else {"recovered": True}
    assert repo.finish_step(run["root_run_id"], step["id"], "succeeded", decision, output, fence=None)


def test_a_web_read_is_pinned_authorized_fetched_and_chained_through_seeded_links(world, served, state):
    artifact_id = _save(world, _chained_definition())
    report = readiness(artifact_id, 1, probe=False)
    assert report.ready, [c.code for c in report.checks if c.status == "red"]
    assert report.pins["web_domains"] == {"pages": ["example.com"], "more": ["example.com"]}

    run = _running_run(
        act.activate(user_id=OWNER, artifact_id=artifact_id, version_number=1, acknowledged=[], prober=None)
    )
    executor = web_reads.WebFetch()
    ctx = _ctx(run)
    plan = executor.plan(ctx)
    result = executor.send(ctx, plan, ATTEMPT)
    assert result.outcome == "accepted" and result.output["sources"] == ["web:example.com"]
    assert [request.url.host for request in served] == ["example.com"]

    other = dataclasses.replace(ctx, bindings={"site": {"kind": "web_domain", "value": "other.example"}})
    with pytest.raises(ActionRefused) as rebound:
        executor.plan(other)
    assert rebound.value.code == "destination_changed"

    _finish_step(run, "pages", seeded=True)
    link = "https://example.com/partners/bank"
    chained = executor.plan(_more_ctx(run, link))
    assert chained.payload["input"]["urls"] == [link]
    with pytest.raises(ActionRefused) as invented:
        executor.plan(_more_ctx(run, "https://example.com/secret"))
    assert invented.value.code == "url_not_from_fetch"

    _finish_step(run, "ghost", seeded=True)
    _finish_step(run, "plain", seeded=False)
    for source in ("ghost", "plain"):
        with pytest.raises(ActionRefused) as forged:
            executor.plan(_more_ctx(run, link, source))
        assert forged.value.code == "url_not_from_fetch"

    served.clear()
    state["on"].discard("workflow_web_reads")
    with pytest.raises(ActionBlocked):
        executor.send(ctx, plan, ATTEMPT)
    assert served == []
