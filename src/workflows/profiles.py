from __future__ import annotations

from typing import Any

from app.agent_execution_policy import (
    PROFILE_FIELDS,
    ExecutionPolicy,
    ProfileValidationError,
    is_empty,
    validate_profile,
)
from services.apps_runner.step_network import MAX_HOSTS as STEP_MAX_HOSTS

NUMERIC_FIELDS = ("max_turns", "tool_timeout_s", "run_budget_usd")


def check_step_profile(raw: Any, policy: ExecutionPolicy) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ProfileValidationError("invalid_profile", "a step profile is an object")
    unknown = sorted(set(raw) - set(PROFILE_FIELDS))
    if unknown:
        raise ProfileValidationError(
            "unknown_profile_field", f"unknown step profile field {unknown[0]!r}; allowed: {', '.join(PROFILE_FIELDS)}"
        )
    try:
        checked = validate_profile(raw, policy)
    except ProfileValidationError as exc:
        if exc.code == "too_many_egress_hosts":
            raise _too_many_hosts() from exc
        raise
    if len(checked.get("egress_allow") or []) > STEP_MAX_HOSTS:
        raise _too_many_hosts()
    return checked


def _too_many_hosts() -> ProfileValidationError:
    return ProfileValidationError(
        "too_many_egress_hosts",
        f"a workflow step lists at most {STEP_MAX_HOSTS} egress hosts, because its network cannot start with more",
    )


def widening(agent_profile: dict[str, Any] | None, step_profile: dict[str, Any]) -> list[str]:
    base = agent_profile or {}
    problems: list[str] = []
    for name in NUMERIC_FIELDS:
        asked, held = step_profile.get(name), base.get(name)
        if asked is not None and held is not None and asked > held:
            problems.append(f"{name} {asked} is above the agent's {held}")
    held_hosts = {h.lower() for h in (base.get("egress_allow") or [])}
    for host in step_profile.get("egress_allow") or []:
        if host.lower() not in held_hosts:
            problems.append(f"egress host {host} is not among the agent's own")
    return problems


def compose_step_profile(
    agent_profile: dict[str, Any] | None, step_profile: dict[str, Any] | None
) -> dict[str, Any] | None:
    base = dict(agent_profile or {})
    if not step_profile:
        return base or None
    held_hosts = {h.lower() for h in (base.get("egress_allow") or [])}
    out: dict[str, Any] = {
        "sandbox_template": step_profile.get("sandbox_template") or base.get("sandbox_template"),
    }
    if "egress_allow" in step_profile:
        out["egress_allow"] = [h for h in step_profile["egress_allow"] if h.lower() in held_hosts]
    else:
        out["egress_allow"] = list(base.get("egress_allow") or [])
    for name in NUMERIC_FIELDS:
        values = [v for v in (base.get(name), step_profile.get(name)) if v is not None]
        out[name] = min(values) if values else None
    if "egress_allow" in step_profile or not is_empty(out):
        return out
    return None
