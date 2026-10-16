from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from scripts.bench_memory.cbb_agnes import Driver
from scripts.eval.checks import (
    TIER_COMPARISON,
    TIER_PROPOSAL,
    ChangeKind,
    agent_by_slug,
    share_with_askers,
)

BENCH_OWNER = "bench-owner@bench.invalid"
CANDIDATE_SLUG = "eval-candidate"
GRAPH_ON_SLUG = "eval-graph-on"
GRAPH_OFF_SLUG = "eval-graph-off"
AUDIENCE_PIN = "audience_class_pin"
CLONED_SETTINGS = (
    "memory_mode",
    "memory_write_mode",
    "action_policy",
    "connections",
    "role",
    "tone",
    "tables_mode",
    "plugins_mode",
    "connections_mode",
    "plugins",
    "knowledge",
    "system_prompt",
)
COMPARED_SETTINGS = ("model", *CLONED_SETTINGS)


class KindError(RuntimeError):
    pass


def session_token(driver: Driver) -> str:
    password_file = driver.instance_dir / "admin.pw"
    if not password_file.exists():
        raise KindError(f"no bench owner password at {password_file}; agent create and delete need a session token")
    body = {"email": BENCH_OWNER, "password": password_file.read_text().strip()}
    response = driver.admin.request("POST", "/auth/password/login", json=body)
    return str(response.json()["access_token"])


def scope_body(agent: dict[str, Any]) -> dict[str, Any]:
    rows = [r for r in agent.get("scope") or [] if r.get("item_type") and r.get("item_id")]
    items = sorted(
        (
            {"item_type": str(r["item_type"]), "item_id": str(r["item_id"])}
            for r in rows
            if r["item_type"] != AUDIENCE_PIN
        ),
        key=lambda r: (r["item_type"], r["item_id"]),
    )
    pins = dict(
        str(r["item_id"]).split(":", 1) for r in rows if r["item_type"] == AUDIENCE_PIN and ":" in str(r["item_id"])
    )
    return {"items": items, "audience_class": dict(sorted(pins.items()))}


def configure_clone(
    driver: Driver, token: str, agent_id: str, source: dict[str, Any], overrides: dict[str, Any]
) -> None:
    settings = {k: source[k] for k in CLONED_SETTINGS if source.get(k) is not None}
    graph = {"graph_mode": source.get("graph_mode") or "all"}
    driver.call("PUT", f"/api/v1/agents/{agent_id}", json=settings | graph | overrides)
    driver.admin.request("PUT", f"/api/v1/agents/{agent_id}/scope", token=token, json=scope_body(source))
    share_with_askers(driver, agent_id)


def create_clone(driver: Driver, token: str, source: dict[str, Any], slug: str, answer_model: str) -> str:
    body = {"name": slug, "slug": slug, "model": source.get("model") or answer_model}
    return str(driver.admin.request("POST", "/api/v1/agents", token=token, json=body).json()["id"])


def delete_agent_id(driver: Driver, agent_id: str, token: str | None = None) -> None:
    driver.admin.request("DELETE", f"/api/v1/agents/{agent_id}", token=token or session_token(driver))


def require_eval_agent(driver: Driver, eval_agent: str, *, model: str) -> dict[str, Any]:
    agent = agent_by_slug(driver, eval_agent)
    if agent is None:
        body = {"name": eval_agent, "slug": eval_agent, "model": model, "graph_mode": "all"}
        driver.admin.request("POST", "/api/v1/agents", token=session_token(driver), json=body)
        agent = agent_by_slug(driver, eval_agent)
        if agent is None:
            raise KindError(f"created {eval_agent!r} but cannot read it back")
    share_with_askers(driver, str(agent["id"]))
    return agent


def differences(clone: dict[str, Any], source: dict[str, Any]) -> list[str]:
    changed = [k for k in COMPARED_SETTINGS if clone.get(k) != source.get(k)]
    if scope_body(clone) != scope_body(source):
        changed.append("scope")
    return changed


class PromptKind:
    name: str = "prompt"
    tiers: tuple[str, ...] = (TIER_PROPOSAL, TIER_COMPARISON)
    cacheable_baseline: bool = True

    def __init__(self) -> None:
        self.run_slug = CANDIDATE_SLUG
        self.created_id: str | None = None

    def baseline_slug(self, eval_agent: str) -> str:
        return eval_agent

    def candidate_slug(self, eval_agent: str) -> str:
        return self.run_slug

    def prepare(self, driver: Driver, *, eval_agent: str, answer_model: str) -> None:
        require_eval_agent(driver, eval_agent, model=answer_model)

    def apply(self, driver: Driver, candidate: Path | None, *, eval_agent: str, answer_model: str) -> None:
        self.run_slug = f"{CANDIDATE_SLUG}-{uuid.uuid4().hex[:8]}"
        self.created_id = None
        if candidate is None:
            raise KindError("the prompt kind needs --candidate <system prompt file>")
        prompt = candidate.read_text()
        if not prompt.strip():
            raise KindError(f"{candidate} is empty")
        source = agent_by_slug(driver, eval_agent)
        if source is None:
            raise KindError(f"the eval agent {eval_agent!r} is not on the stack")
        token = session_token(driver)
        self.created_id = create_clone(driver, token, source, self.run_slug, answer_model)
        configure_clone(driver, token, self.created_id, source, {"system_prompt": prompt})

    def revert(self, driver: Driver, *, eval_agent: str) -> None:
        if self.created_id:
            delete_agent_id(driver, self.created_id)
            self.created_id = None


class GraphKind:
    name: str = "graph"
    tiers: tuple[str, ...] = (TIER_PROPOSAL, TIER_COMPARISON)
    cacheable_baseline: bool = True
    arms: tuple[tuple[str, str], ...] = ((GRAPH_OFF_SLUG, "none"), (GRAPH_ON_SLUG, "all"))

    def baseline_slug(self, eval_agent: str) -> str:
        return GRAPH_OFF_SLUG

    def candidate_slug(self, eval_agent: str) -> str:
        return GRAPH_ON_SLUG

    def prepare(self, driver: Driver, *, eval_agent: str, answer_model: str) -> None:
        source = require_eval_agent(driver, eval_agent, model=answer_model)
        token: str | None = None
        problems = []
        for slug, mode in self.arms:
            arm = agent_by_slug(driver, slug)
            if arm is None:
                token = token or session_token(driver)
                arm_id = create_clone(driver, token, source, slug, answer_model)
                configure_clone(driver, token, arm_id, source, {"graph_mode": mode})
                continue
            changed = differences(arm, source)
            if arm.get("graph_mode") != mode:
                changed.append("graph_mode")
            if changed:
                problems.append(f"{slug!r} differs from {eval_agent!r} in {', '.join(changed)}")
            else:
                share_with_askers(driver, str(arm["id"]))
        if problems:
            raise KindError(
                "; ".join(problems) + "; delete the graph arm agents so the next check clones them from the eval agent"
            )

    def apply(self, driver: Driver, candidate: Path | None, *, eval_agent: str, answer_model: str) -> None:
        return None

    def revert(self, driver: Driver, *, eval_agent: str) -> None:
        return None


KINDS: dict[str, ChangeKind] = {kind.name: kind for kind in (PromptKind(), GraphKind())}
