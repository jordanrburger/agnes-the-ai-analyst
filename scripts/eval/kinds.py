from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from scripts.bench_memory.cbb_agnes import Driver
from scripts.eval.checks import TIER_COMPARISON, TIER_PROPOSAL, ChangeKind, agent_by_slug

BENCH_OWNER = "bench-owner@bench.invalid"
EVERYONE = "Everyone"
CANDIDATE_SLUG = "eval-candidate"
GRAPH_ON_SLUG = "eval-graph-on"
GRAPH_OFF_SLUG = "eval-graph-off"
CARRIED_SETTINGS = (
    "memory_mode",
    "tables_mode",
    "plugins_mode",
    "connections_mode",
    "plugins",
    "knowledge",
)


class KindError(RuntimeError):
    pass


def session_token(driver: Driver) -> str:
    password_file = driver.instance_dir / "admin.pw"
    if not password_file.exists():
        raise KindError(f"no bench owner password at {password_file}; agent create and delete need a session token")
    body = {"email": BENCH_OWNER, "password": password_file.read_text().strip()}
    response = driver.admin.request("POST", "/auth/password/login", json=body)
    return str(response.json()["access_token"])


def share_with_everyone(driver: Driver, agent_id: str) -> None:
    driver.grant(driver.groups()[EVERYONE], "agent", agent_id)


def create_agent(driver: Driver, token: str, body: dict[str, Any]) -> dict[str, Any]:
    created = dict(driver.admin.request("POST", "/api/v1/agents", token=token, json=body).json())
    share_with_everyone(driver, str(created["id"]))
    return created


def delete_agent(driver: Driver, slug: str, token: str | None = None) -> bool:
    agent = agent_by_slug(driver, slug)
    if agent is None:
        return False
    driver.admin.request("DELETE", f"/api/v1/agents/{agent['id']}", token=token or session_token(driver))
    return True


def candidate_agents(driver: Driver) -> list[dict[str, Any]]:
    listing = driver.call("GET", "/api/v1/agents")
    return [a for a in (listing or {}).get("data") or [] if str(a.get("slug") or "").startswith(f"{CANDIDATE_SLUG}-")]


def ensure_agent(driver: Driver, slug: str, *, model: str, graph_mode: str = "all") -> dict[str, Any]:
    agent = agent_by_slug(driver, slug)
    if agent is None:
        body = {"name": slug, "slug": slug, "model": model, "graph_mode": graph_mode}
        agent = create_agent(driver, session_token(driver), body)
    elif agent.get("graph_mode") != graph_mode or agent.get("model") != model:
        driver.call("PUT", f"/api/v1/agents/{agent['id']}", json={"graph_mode": graph_mode, "model": model})
    else:
        share_with_everyone(driver, str(agent["id"]))
    return agent


class PromptKind:
    name: str = "prompt"
    tiers: tuple[str, ...] = (TIER_PROPOSAL, TIER_COMPARISON)
    cacheable_baseline: bool = True

    def baseline_slug(self, eval_agent: str) -> str:
        return eval_agent

    def __init__(self) -> None:
        self.run_slug = CANDIDATE_SLUG

    def candidate_slug(self, eval_agent: str) -> str:
        return self.run_slug

    def prepare(self, driver: Driver, *, eval_agent: str, answer_model: str) -> None:
        ensure_agent(driver, eval_agent, model=answer_model)

    def apply(self, driver: Driver, candidate: Path | None, *, eval_agent: str, answer_model: str) -> None:
        self.run_slug = f"{CANDIDATE_SLUG}-{uuid.uuid4().hex[:8]}"
        if candidate is None:
            raise KindError("the prompt kind needs --candidate <system prompt file>")
        prompt = candidate.read_text()
        if not prompt.strip():
            raise KindError(f"{candidate} is empty")
        source = agent_by_slug(driver, eval_agent)
        if source is None:
            raise KindError(f"the eval agent {eval_agent!r} is not on the stack")
        token = session_token(driver)
        for leftover in candidate_agents(driver):
            driver.admin.request("DELETE", f"/api/v1/agents/{leftover['id']}", token=token)
        body = {
            "name": self.run_slug,
            "slug": self.run_slug,
            "model": source.get("model") or answer_model,
            "graph_mode": source.get("graph_mode") or "all",
        }
        clone = create_agent(driver, token, body)
        settings = {k: source[k] for k in CARRIED_SETTINGS if source.get(k) is not None}
        driver.call("PUT", f"/api/v1/agents/{clone['id']}", json={**settings, "system_prompt": prompt})

    def revert(self, driver: Driver, *, eval_agent: str) -> None:
        delete_agent(driver, self.run_slug)


class GraphKind:
    name: str = "graph"
    tiers: tuple[str, ...] = (TIER_PROPOSAL, TIER_COMPARISON)
    cacheable_baseline: bool = True

    def baseline_slug(self, eval_agent: str) -> str:
        return GRAPH_OFF_SLUG

    def candidate_slug(self, eval_agent: str) -> str:
        return GRAPH_ON_SLUG

    def prepare(self, driver: Driver, *, eval_agent: str, answer_model: str) -> None:
        ensure_agent(driver, GRAPH_OFF_SLUG, model=answer_model, graph_mode="none")
        ensure_agent(driver, GRAPH_ON_SLUG, model=answer_model, graph_mode="all")

    def apply(self, driver: Driver, candidate: Path | None, *, eval_agent: str, answer_model: str) -> None:
        problems = []
        for slug, mode in ((GRAPH_OFF_SLUG, "none"), (GRAPH_ON_SLUG, "all")):
            agent = agent_by_slug(driver, slug)
            if agent is None:
                problems.append(f"agent {slug!r} is missing")
            elif agent.get("graph_mode") != mode:
                problems.append(f"agent {slug!r} has graph_mode {agent.get('graph_mode')!r}, needs {mode!r}")
        if problems:
            raise KindError("; ".join(problems))

    def revert(self, driver: Driver, *, eval_agent: str) -> None:
        return None


KINDS: dict[str, ChangeKind] = {kind.name: kind for kind in (PromptKind(), GraphKind())}
