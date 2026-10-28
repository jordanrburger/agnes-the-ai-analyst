from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from src.workflows import definition_view as view
from src.workflows import rights


@dataclass(frozen=True)
class Fix:
    text: str
    actor: str
    link: str | None = None
    admin_link: bool = False
    ask_text: str | None = None
    steps: tuple[tuple[str, str], ...] = ()

    def project(self, *, admin: bool) -> dict[str, Any]:
        show_link = self.link is not None and (admin or not self.admin_link)
        text = self.text if admin or self.ask_text is None else self.ask_text
        return {
            "fix_text": text,
            "fix_link": self.link if show_link else None,
            "fix_actor": self.actor,
            "steps": [{"id": step_id, "label": label} for step_id, label in self.steps],
        }


EMPTY_PROJECTION: dict[str, Any] = {"fix_text": None, "fix_link": None, "fix_actor": None, "steps": []}


def source_link(source_id: str) -> str:
    return f"/admin/mcp-sources/{quote(source_id, safe='')}"


def tool_grants_link(tool_id: str) -> str:
    return f"/admin/mcp-tools/{quote(tool_id, safe='')}/grants"


def own_connection_link(source_id: str) -> str:
    return f"/connections/{quote(source_id, safe='')}"


def steps_calling(definition: dict[str, Any], operation: str) -> tuple[tuple[str, str], ...]:
    seen: dict[str, str] = {}
    for step, contract, _input in view.call_steps(definition):
        if contract == operation:
            seen.setdefault(step, step)
    return tuple(seen.items())


def steps_for_provider(definition: dict[str, Any], provider: str) -> tuple[tuple[str, str], ...]:
    from src.workflows import contracts as contract_registry

    seen: dict[str, str] = {}
    for step, contract_name, _input in view.call_steps(definition):
        contract = contract_registry.get_contract(contract_name)
        if contract is not None and contract.provider.lower() == provider.lower():
            seen.setdefault(step, step)
    return tuple(seen.items())


def ask_admin(action: str) -> str:
    return f"Ask an admin to {action}"


def admin_fix(action: str, link: str | None, steps: tuple[tuple[str, str], ...] = (), actor: str = "admin") -> Fix:
    return Fix(
        text=action[:1].upper() + action[1:],
        actor=actor,
        link=link,
        admin_link=True,
        ask_text=ask_admin(action),
        steps=steps,
    )


def mutating_fix(
    gap: rights.MutatingGap,
    source: dict[str, Any],
    whose: str,
    steps: tuple[tuple[str, str], ...],
) -> Fix:
    name = source.get("name") or source["id"]
    tool = gap.tool_name or "the tool"
    if gap.reason == "not_registered":
        return admin_fix(
            f"register {tool} as an enabled passthrough tool on connection {name}", source_link(source["id"]), steps
        )
    if gap.reason == "disabled":
        return admin_fix(f"enable {tool} on connection {name}", source_link(source["id"]), steps)
    if gap.reason == "not_passthrough":
        return admin_fix(f"set {tool} on connection {name} to passthrough mode", source_link(source["id"]), steps)
    if gap.reason == "duplicate":
        return admin_fix(
            f"remove the duplicate registrations of {tool} on connection {name}", source_link(source["id"]), steps
        )
    if gap.reason == "no_mutating_grant" and gap.tool_id:
        return admin_fix(
            f"give a group that {whose} belongs to a mutating grant on {tool}", tool_grants_link(gap.tool_id), steps
        )
    return Fix(text="Change the workflow so the step names a passthrough tool", actor="none", steps=steps)
