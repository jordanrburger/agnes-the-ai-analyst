from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

DESCRIPTION_LIMIT = 2000

Outcome = Literal["added", "declined", "removed", "owner_only", "unchanged", "skipped"]


def available() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_status") and switch_value("corporate_memory_v2"))


def route(title: str, description: str | None, profiles: Any = None) -> str | None:
    from src.corporate_memory.curator_routing import domain_from_wording, domain_profiles

    found = domain_profiles() if profiles is None else profiles
    return domain_from_wording([title, description or ""], found, confident=True)


def domain_label(domain_id: str | None) -> str | None:
    if not domain_id:
        return None
    from src.repositories import memory_domains_repo

    row = memory_domains_repo().get(domain_id)
    return str(row["name"]) if row and row.get("name") else None


@dataclass
class BrainResult:
    state: str | None
    result: Outcome
    domain_id: str | None
    domain_label: str | None
    listed_on_brain_page: bool
    description: str | None
    message: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def message(result: BrainResult, artifact_id: str) -> str:
    if result.result == "owner_only":
        return "Only the owner or an admin can source it for the Brain."
    if result.result == "removed":
        return "Removed from the Brain."
    if result.state != "added":
        return f"Not in the Brain. Add it later: agnes artifact brain add {artifact_id}"
    text = f"Sourced for the Brain · {result.domain_label or 'Company'}."
    if result.description:
        shown = result.description.rstrip()
        text += f" Search shows: “{shown}”" + ("" if shown.endswith((".", "!", "?")) else ".")
    if not result.listed_on_brain_page:
        text += " Not listed on the Brain page: not everyone there can open it."
    if not result.description:
        text += f' Add a description so search can show it: agnes artifact brain add {artifact_id} --description "..."'
    text += f" Remove: agnes artifact brain remove {artifact_id}"
    return text
