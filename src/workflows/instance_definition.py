from __future__ import annotations

from typing import Any

INSTANCE_ACTIONS = frozenset({"app.run_job"})
CODE = "instance_definition_refused"
_ALLOWED_TOP = frozenset(
    {"dsl", "workflow", "version", "owner", "goal", "description", "trigger", "budget", "do", "tests"}
)
_ALLOWED_STEP = frozenset({"title", "call", "action", "input", "output_schema", "approval", "dedupe_by", "as", "retry"})


def issues(raw: dict[str, Any]) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for key in sorted(k for k in set(raw) - _ALLOWED_TOP if raw[k] not in (None, {}, [])):
        found.append((key, f"a service workflow may not declare {key}"))
    if not _admin_or_schedule(raw.get("trigger")):
        found.append(("trigger", "a service workflow starts only on a schedule or by an admin"))
    for index, item in enumerate(raw.get("do") or []):
        for name, body in (item or {}).items():
            path = f"do[{index}].{name}"
            if not isinstance(body, dict):
                found.append((path, "a service workflow step is a call of app.run_job"))
                continue
            tool = body.get("call") or body.get("action")
            if tool not in INSTANCE_ACTIONS or set(body) - _ALLOWED_STEP:
                found.append((path, "a service workflow may only start its granted job (app.run_job)"))
            elif body.get("approval") not in (None, "none"):
                found.append((f"{path}.approval", "a service workflow step has no approval"))
    return found


def _admin_or_schedule(trigger: Any) -> bool:
    if trigger is None or trigger == "manual":
        return True
    if isinstance(trigger, dict) and set(trigger) == {"schedule", "timezone"}:
        return True
    if not isinstance(trigger, dict) or len(trigger) != 1:
        return False
    kind, value = next(iter(trigger.items()))
    return kind == "schedule" or (kind == "manual" and value in (True, {}))
