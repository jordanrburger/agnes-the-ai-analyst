from __future__ import annotations

import io
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

import httpx
import yaml

from scripts.bench_memory.budget import Budget
from scripts.bench_memory.cbb_agnes import OPEN_PROPOSALS, REVIEWER, Driver
from scripts.eval.checks import (
    BASELINE_REPLAY,
    BASELINE_STACK,
    TIER_COMPARISON,
    TIER_PROPOSAL,
    ChangeKind,
    agent_by_slug,
    share_with_askers,
)
from src.claude_md import _load_default_template
from src.corporate_memory.check_expect import normalise_text

BENCH_OWNER = "bench-owner@bench.invalid"
WORKSPACE_PROMPT_PATH = "/api/admin/prompts/workspace"
INITIAL_WORKSPACE_PATH = "/api/initial-workspace"
CANDIDATE_SLUG = "eval-candidate"
GRAPH_ON_SLUG = "eval-graph-on"
GRAPH_OFF_SLUG = "eval-graph-off"
IMPROVE_JOB = "corporate-memory-improve"
IMPROVE_ROUNDS = 3
CURATOR_NOTE = "change check: scripted curator"
SKILL_FILE = "SKILL.md"
PLATFORM_NOTE = (
    "platform: the baseline is plain Claude given the eval agent's instructions and every tool result "
    "of the matching Agnes run (A3r)"
)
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
    driver: Driver,
    token: str,
    agent_id: str,
    source: dict[str, Any],
    overrides: dict[str, Any],
    extra_scope: tuple[dict[str, str], ...] = (),
) -> None:
    settings = {k: source[k] for k in CLONED_SETTINGS if source.get(k) is not None}
    graph = {"graph_mode": source.get("graph_mode") or "all"}
    driver.call("PUT", f"/api/v1/agents/{agent_id}", json=settings | graph | overrides)
    scope = scope_body(source)
    items = {(r["item_type"], r["item_id"]) for r in [*scope["items"], *extra_scope]}
    scope["items"] = [{"item_type": t, "item_id": i} for t, i in sorted(items)]
    driver.admin.request("PUT", f"/api/v1/agents/{agent_id}/scope", token=token, json=scope)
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


def job_cost(driver: Driver, job: dict[str, Any], estimate: float) -> float:
    if not job.get("id"):
        return estimate
    try:
        params = {"job_id": str(job["id"]), "limit": 1000}
        rows = driver.call("GET", "/api/admin/telemetry/llm-calls", params=params)["rows"]
        return round(sum(float(r.get("cost_usd") or 0) for r in rows), 6)
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return estimate


def reviewer_token(driver: Driver) -> str | None:
    reviewer = driver.people().get(REVIEWER)
    return reviewer.pat if reviewer else None


def skill_archive(directory: Path) -> bytes:
    if not directory.is_dir() or not (directory / SKILL_FILE).is_file():
        raise KindError(f"{directory} is not a skill directory with a {SKILL_FILE}")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(p for p in directory.rglob("*") if p.is_file()):
            archive.write(path, f"{directory.name}/{path.relative_to(directory).as_posix()}")
    return buffer.getvalue()


def plugin_overrides(source: dict[str, Any], entity_id: str) -> dict[str, Any]:
    mode = source.get("plugins_mode") or "all"
    if mode == "all":
        return {}
    kept = [str(p) for p in source.get("plugins") or []] if mode == "selected" else []
    return {"plugins": [*kept, entity_id], "plugins_mode": "selected"}


def differences(clone: dict[str, Any], source: dict[str, Any]) -> list[str]:
    changed = [k for k in COMPARED_SETTINGS if clone.get(k) != source.get(k)]
    if scope_body(clone) != scope_body(source):
        changed.append("scope")
    return changed


class PromptKind:
    name: str = "prompt"
    tiers: tuple[str, ...] = (TIER_PROPOSAL, TIER_COMPARISON)
    cacheable_baseline: bool = True
    baseline_mode: str = BASELINE_STACK
    default_targets: str | None = None
    setup_jobs: int = 0

    def report(self) -> tuple[str, ...]:
        return ()

    def __init__(self) -> None:
        self.run_slug = CANDIDATE_SLUG
        self.created_id: str | None = None

    def baseline_slug(self, eval_agent: str) -> str:
        return eval_agent

    def candidate_slug(self, eval_agent: str) -> str:
        return self.run_slug

    def prepare(self, driver: Driver, *, eval_agent: str, answer_model: str) -> None:
        require_eval_agent(driver, eval_agent, model=answer_model)

    def apply(
        self, driver: Driver, candidate: Path | None, *, eval_agent: str, answer_model: str, budget: Budget
    ) -> None:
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


class WorkspacePromptKind:
    name: str = "workspace_prompt"
    tiers: tuple[str, ...] = (TIER_PROPOSAL, TIER_COMPARISON)
    cacheable_baseline: bool = False
    baseline_mode: str = BASELINE_STACK
    default_targets: str | None = "regression"
    setup_jobs: int = 0

    def __init__(self) -> None:
        self.applied = False

    def report(self) -> tuple[str, ...]:
        return ("workspace_prompt: the candidate is the shipped workspace template plus the candidate section",)

    def baseline_slug(self, eval_agent: str) -> str:
        return eval_agent

    def candidate_slug(self, eval_agent: str) -> str:
        return eval_agent

    def prepare(self, driver: Driver, *, eval_agent: str, answer_model: str) -> None:
        agent = require_eval_agent(driver, eval_agent, model=answer_model)
        if str(agent.get("system_prompt") or "").strip():
            raise KindError(
                f"the eval agent {eval_agent!r} has its own instructions, so it never reads the workspace prompt"
            )
        origin = driver.admin.request("GET", WORKSPACE_PROMPT_PATH, token=session_token(driver)).json().get("origin")
        if origin != "builtin":
            raise KindError(
                f"the workspace prompt on the stack comes from {origin!r}; reset it to the shipped template first"
            )
        template = driver.admin.request("GET", INITIAL_WORKSPACE_PATH, token=session_token(driver)).json()
        if template.get("configured") and template.get("synced"):
            raise KindError(
                "the stack's initial workspace template repo supplies the chat sandbox's CLAUDE.md, "
                "so a workspace prompt candidate would never reach the answers; unregister it first"
            )

    def apply(
        self, driver: Driver, candidate: Path | None, *, eval_agent: str, answer_model: str, budget: Budget
    ) -> None:
        if candidate is None:
            raise KindError("the workspace_prompt kind needs --candidate <section file>")
        section = candidate.read_text().strip()
        if not section:
            raise KindError(f"{candidate} is empty")
        content = f"{_load_default_template().rstrip()}\n\n{section}\n"
        self.applied = True
        driver.admin.request("PUT", WORKSPACE_PROMPT_PATH, token=session_token(driver), json={"content": content})

    def revert(self, driver: Driver, *, eval_agent: str) -> None:
        if self.applied:
            driver.admin.request("DELETE", WORKSPACE_PROMPT_PATH, token=session_token(driver))
            self.applied = False


class GraphKind:
    name: str = "graph"
    tiers: tuple[str, ...] = (TIER_PROPOSAL, TIER_COMPARISON)
    cacheable_baseline: bool = True
    baseline_mode: str = BASELINE_STACK
    default_targets: str | None = "graph"
    setup_jobs: int = 0

    def report(self) -> tuple[str, ...]:
        return ()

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

    def apply(
        self, driver: Driver, candidate: Path | None, *, eval_agent: str, answer_model: str, budget: Budget
    ) -> None:
        return None

    def revert(self, driver: Driver, *, eval_agent: str) -> None:
        return None


class MemoryItemKind:
    name: str = "memory_item"
    tiers: tuple[str, ...] = (TIER_PROPOSAL, TIER_COMPARISON)
    cacheable_baseline: bool = True
    baseline_mode: str = BASELINE_STACK
    default_targets: str | None = None
    setup_jobs: int = IMPROVE_ROUNDS

    def __init__(self) -> None:
        self.item_id: str | None = None
        self.proposal_id: str | None = None
        self.notes: list[str] = []

    def report(self) -> tuple[str, ...]:
        return tuple(self.notes)

    def baseline_slug(self, eval_agent: str) -> str:
        return eval_agent

    def candidate_slug(self, eval_agent: str) -> str:
        return eval_agent

    def prepare(self, driver: Driver, *, eval_agent: str, answer_model: str) -> None:
        require_eval_agent(driver, eval_agent, model=answer_model)

    def apply(
        self, driver: Driver, candidate: Path | None, *, eval_agent: str, answer_model: str, budget: Budget
    ) -> None:
        self.item_id = self.proposal_id = None
        self.notes = []
        if candidate is None:
            raise KindError("the memory_item kind needs --candidate <item YAML with statement and audience>")
        spec = yaml.safe_load(candidate.read_text()) or {}
        statement, audience = str(spec.get("statement") or "").strip(), str(spec.get("audience") or "").strip()
        if not statement or not audience:
            raise KindError(f"{candidate} needs a statement and an audience (a memory domain slug)")
        domains = {str(d["slug"]): str(d["id"]) for d in driver.call("GET", "/api/admin/memory-domains")}
        if audience not in domains:
            raise KindError(f"audience {audience!r} is not a memory domain; known: {', '.join(sorted(domains))}")
        started = time.monotonic()
        before = {str(p["id"]) for status in OPEN_PROPOSALS for p in driver.proposals(status=status)}
        driver.call("POST", "/api/me/memory/notes", json={"content": statement, "scope": "organization"})
        self.proposal_id = self._await_proposal(driver, statement, before, budget)
        body = {"decision": "approve", "note": CURATOR_NOTE, "statement": statement, "domain_ids": [domains[audience]]}
        decided = driver.decide(self.proposal_id, body, token=reviewer_token(driver))
        item = decided.get("item") or {}
        if not item.get("id"):
            raise KindError(f"approving proposal {self.proposal_id} produced no memory item")
        self.item_id = str(item["id"])
        self.notes.append(
            f"memory_item: item {self.item_id} approved {time.monotonic() - started:.0f}s after the note, "
            "through the improvement pipeline"
        )

    def _await_proposal(self, driver: Driver, statement: str, before: set[str], budget: Budget) -> str:
        wanted = normalise_text(statement)
        for _ in range(IMPROVE_ROUNDS):
            job = self._run_improve(driver, budget)
            if job.get("status") != "done":
                raise KindError(f"{IMPROVE_JOB} ended {job.get('status')}: {job.get('error')}")
            for status in OPEN_PROPOSALS:
                for summary in driver.proposals(status=status):
                    if str(summary["id"]) in before:
                        continue
                    detail = driver.proposal(str(summary["id"]))
                    if not any(
                        normalise_text(e.get("statement") or "") == wanted for e in detail.get("evidence") or []
                    ):
                        continue
                    if detail.get("action") != "create":
                        raise KindError(
                            f"the note became a {detail.get('action')!r} proposal {detail['id']}, which would change "
                            "existing memory; the memory_item kind only approves a new item"
                        )
                    return str(detail["id"])
        raise KindError(f"no new proposal carries the note after {IMPROVE_ROUNDS} {IMPROVE_JOB} runs")

    def _run_improve(self, driver: Driver, budget: Budget) -> dict[str, Any]:
        estimate = budget.reserve("improve")
        job: dict[str, Any] = {}
        try:
            job = driver.run_job(IMPROVE_JOB)
        finally:
            budget.settle("improve", estimate, job_cost(driver, job, estimate))
        return job

    def revert(self, driver: Driver, *, eval_agent: str) -> None:
        if self.item_id:
            driver.call("POST", f"/api/memory/items/{self.item_id}/retire", json={"note": CURATOR_NOTE})
        elif self.proposal_id:
            driver.decide(self.proposal_id, {"decision": "reject", "note": CURATOR_NOTE}, token=reviewer_token(driver))


class SkillKind:
    name: str = "skill"
    tiers: tuple[str, ...] = (TIER_PROPOSAL, TIER_COMPARISON)
    cacheable_baseline: bool = True
    baseline_mode: str = BASELINE_STACK
    default_targets: str | None = None
    setup_jobs: int = 0

    def __init__(self) -> None:
        self.run_slug = CANDIDATE_SLUG
        self.created_id: str | None = None
        self.entity_id: str | None = None
        self.installed = False
        self.notes: list[str] = []

    def report(self) -> tuple[str, ...]:
        return tuple(self.notes)

    def baseline_slug(self, eval_agent: str) -> str:
        return eval_agent

    def candidate_slug(self, eval_agent: str) -> str:
        return self.run_slug

    def prepare(self, driver: Driver, *, eval_agent: str, answer_model: str) -> None:
        require_eval_agent(driver, eval_agent, model=answer_model)

    def apply(
        self, driver: Driver, candidate: Path | None, *, eval_agent: str, answer_model: str, budget: Budget
    ) -> None:
        self.run_slug = f"{CANDIDATE_SLUG}-{uuid.uuid4().hex[:8]}"
        self.created_id = self.entity_id = None
        self.installed = False
        self.notes = []
        if candidate is None:
            raise KindError("the skill kind needs --candidate <skill directory with a SKILL.md>")
        archive = skill_archive(candidate)
        source = agent_by_slug(driver, eval_agent)
        if source is None:
            raise KindError(f"the eval agent {eval_agent!r} is not on the stack")
        files = {"file": (f"{candidate.name}.zip", archive, "application/zip")}
        entity = driver.call("POST", "/api/store/entities", files=files, data={"type": "skill", "access": "private"})
        self.entity_id = str(entity["id"])
        driver.call("POST", f"/api/store/entities/{self.entity_id}/install")
        self.installed = True
        token = session_token(driver)
        self.created_id = create_clone(driver, token, source, self.run_slug, answer_model)
        overrides = plugin_overrides(source, self.entity_id)
        extra = ({"item_type": "plugin", "item_id": self.entity_id},) if overrides else ()
        configure_clone(driver, token, self.created_id, source, overrides, extra)
        self.notes.append(f"skill: {candidate.name} uploaded as store entity {self.entity_id} and installed")

    def revert(self, driver: Driver, *, eval_agent: str) -> None:
        failures: list[str] = []
        steps = []
        if self.created_id:
            steps.append(("delete the clone", lambda: delete_agent_id(driver, str(self.created_id))))
        if self.installed:
            steps.append(
                ("uninstall the skill", lambda: driver.call("DELETE", f"/api/store/entities/{self.entity_id}/install"))
            )
        if self.entity_id:
            steps.append(("archive the skill", lambda: driver.call("DELETE", f"/api/store/entities/{self.entity_id}")))
        for label, step in steps:
            try:
                step()
            except Exception as exc:  # noqa: BLE001
                failures.append(f"{label}: {exc}")
        self.created_id = self.entity_id = None
        self.installed = False
        if failures:
            raise KindError("; ".join(failures))


class PlatformKind:
    name: str = "platform"
    tiers: tuple[str, ...] = (TIER_COMPARISON,)
    cacheable_baseline: bool = False
    baseline_mode: str = BASELINE_REPLAY
    default_targets: str | None = "regression"
    setup_jobs: int = 0

    def report(self) -> tuple[str, ...]:
        return (PLATFORM_NOTE,)

    def baseline_slug(self, eval_agent: str) -> str:
        return eval_agent

    def candidate_slug(self, eval_agent: str) -> str:
        return eval_agent

    def prepare(self, driver: Driver, *, eval_agent: str, answer_model: str) -> None:
        require_eval_agent(driver, eval_agent, model=answer_model)

    def apply(
        self, driver: Driver, candidate: Path | None, *, eval_agent: str, answer_model: str, budget: Budget
    ) -> None:
        return None

    def revert(self, driver: Driver, *, eval_agent: str) -> None:
        return None


KINDS: dict[str, ChangeKind] = {
    kind.name: kind
    for kind in (PromptKind(), WorkspacePromptKind(), GraphKind(), MemoryItemKind(), SkillKind(), PlatformKind())
}
