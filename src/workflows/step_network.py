from __future__ import annotations

import json
import re
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from services.apps_runner.step_network import MAX_LEASE_SECONDS

WEB_HOSTS_ENV = "AGNES_STEP_WEB_HOSTS"
WEB_TOOL = "mcp__agnes__web_fetch"
REFUSAL_CODE = "egress_refused"
REFUSAL_MARK = "egress_refused:"
DEFAULT_LEASE_MINUTES = 120
SIDECAR_PROBE = "agnes-chatsbx-readiness-probe"
SIDECAR_TIMEOUT_SECONDS = 3.0


def declared_hosts(step_profile: Mapping[str, Any] | None) -> list[str]:
    return sorted({str(h).strip().lower() for h in (step_profile or {}).get("egress_allow") or [] if str(h).strip()})


def confined_hosts(step_profile: Mapping[str, Any] | None, limits: Mapping[str, Any]) -> list[str]:
    declared = set(declared_hosts(step_profile))
    return sorted({str(h).lower() for h in limits.get("egress_allow") or []} & declared)


def narrow_hosts(hosts: list[str] | tuple[str, ...], current: Mapping[str, Any] | None) -> list[str]:
    held = {str(h).lower() for h in (current or {}).get("egress_allow") or []}
    return sorted(h for h in hosts if h in held)


def lease(
    hosts: list[str] | tuple[str, ...],
    profile: Mapping[str, Any] | None,
    *,
    started_at: datetime | None = None,
    now: float | None = None,
) -> dict:
    minutes = (profile or {}).get("max_run_minutes") or DEFAULT_LEASE_MINUTES
    current = time.time() if now is None else now
    start = current
    if isinstance(started_at, datetime):
        aware = started_at if started_at.tzinfo is not None else started_at.replace(tzinfo=UTC)
        start = min(aware.timestamp(), current)
    return {"hosts": list(hosts), "expires_at": start + min(60 * int(minutes), MAX_LEASE_SECONDS)}


def web_hosts_env(hosts: list[str] | tuple[str, ...]) -> dict[str, str]:
    return {WEB_HOSTS_ENV: json.dumps(list(hosts))} if hosts else {}


UNAVAILABLE_CODE = "step_network_unavailable"


def unavailable_message(state: str) -> str:
    reason = (
        "did not answer"
        if state == "unreachable"
        else "is from an older release that cannot create a step's own network"
    )
    return (
        "each agent step runs in a network of its own that the apps-runner sidecar creates, and the "
        f"sidecar {reason}, so the step cannot start"
    )


_CONNECTION_FAILURE = re.compile(
    r"errno|name resolution|getaddrinfo|connection (refused|reset|error|failed)|connecterror|unreachable", re.I
)


def sidecar_problem(error: str) -> str | None:
    if not _CONNECTION_FAILURE.search(error):
        return None
    try:
        state = sidecar_state()
    except Exception:
        return None
    return None if state == "ok" else unavailable_message(state)


def sidecar_state() -> str:
    import httpx

    from app.chat.sandbox_runner_client import SandboxRunnerClient

    client = SandboxRunnerClient()
    try:
        response = httpx.get(
            f"{client.base_url}/sandboxes/{SIDECAR_PROBE}/status",
            headers={"X-Runner-Token": client.token},
            timeout=SIDECAR_TIMEOUT_SECONDS,
        )
        body = response.json() if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return "unreachable"
    if not isinstance(body, dict):
        return "unreachable"
    return "ok" if body.get("step_network") is True else "unsupported"
