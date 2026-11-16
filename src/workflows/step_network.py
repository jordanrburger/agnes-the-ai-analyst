from __future__ import annotations

import json
import time
from collections.abc import Mapping
from typing import Any

SWITCH = "workflow_step_network"
WEB_HOSTS_ENV = "AGNES_STEP_WEB_HOSTS"
WEB_TOOL = "mcp__agnes__web_fetch"
REFUSAL_CODE = "egress_refused"
REFUSAL_MARK = "egress_refused:"
DEFAULT_LEASE_MINUTES = 120


def enabled() -> bool:
    from app.switches import switch_value

    try:
        return bool(switch_value(SWITCH))
    except Exception:
        return False


def declared_hosts(step_profile: Mapping[str, Any] | None) -> list[str]:
    return sorted({str(h).strip().lower() for h in (step_profile or {}).get("egress_allow") or [] if str(h).strip()})


def confined_hosts(step_profile: Mapping[str, Any] | None, limits: Mapping[str, Any]) -> list[str]:
    declared = set(declared_hosts(step_profile))
    return sorted({str(h).lower() for h in limits.get("egress_allow") or []} & declared)


def narrow_hosts(hosts: list[str] | tuple[str, ...], current: Mapping[str, Any] | None) -> list[str]:
    held = {str(h).lower() for h in (current or {}).get("egress_allow") or []}
    return sorted(h for h in hosts if h in held)


def lease(hosts: list[str] | tuple[str, ...], profile: Mapping[str, Any] | None, *, now: float | None = None) -> dict:
    minutes = (profile or {}).get("max_run_minutes") or DEFAULT_LEASE_MINUTES
    start = time.time() if now is None else now
    return {"hosts": list(hosts), "expires_at": start + 60 * int(minutes)}


def web_hosts_env(hosts: list[str] | tuple[str, ...]) -> dict[str, str]:
    return {WEB_HOSTS_ENV: json.dumps(list(hosts))} if hosts else {}
