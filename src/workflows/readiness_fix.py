from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from src.workflows import definition_view as view
from src.workflows import rights
from src.workflows.validator import iter_steps


@dataclass(frozen=True)
class Fix:
    text: str
    actor: str
    link: str | None = None
    admin_link: bool = False
    ask_text: str | None = None
    steps: tuple[tuple[str, str], ...] = ()
    owner_only: bool = False
    others_text: str | None = None

    def project(self, *, admin: bool, owner: bool = False) -> dict[str, Any]:
        if self.owner_only and not owner:
            return {
                "fix_text": self.others_text,
                "fix_link": None,
                "fix_actor": self.actor,
                "steps": [{"id": step_id, "label": label} for step_id, label in self.steps],
            }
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


def step_label(name: str) -> str:
    words = re.sub(r"[-_]+", " ", name).strip()
    return words[:1].upper() + words[1:]


def _steps_matching(definition: dict[str, Any], wanted: Callable[[str], bool]) -> tuple[tuple[str, str], ...]:
    seen: dict[str, str] = {}
    for name, body in iter_steps(list(definition.get("do") or [])):
        if isinstance(body, dict) and any(wanted(c) for c in view.step_contracts(definition, name)):
            seen.setdefault(name, step_label(name))
    return tuple(seen.items())


def steps_calling(definition: dict[str, Any], operation: str) -> tuple[tuple[str, str], ...]:
    return _steps_matching(definition, lambda contract: contract == operation)


def steps_for_provider(
    definition: dict[str, Any], provider: str, covers: Callable[[str], bool] | None = None
) -> tuple[tuple[str, str], ...]:
    from src.workflows import contracts as contract_registry

    def wanted(name: str) -> bool:
        contract = contract_registry.get_contract(name)
        if contract is None or contract.provider.lower() != provider.lower():
            return False
        return covers is None or covers(name)

    return _steps_matching(definition, wanted)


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
