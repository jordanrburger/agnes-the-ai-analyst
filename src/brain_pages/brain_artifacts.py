from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.brain_pages.audience import COMPANY, Audience, domain_brain

GROUP_LABEL = "Brain Artifacts"


def brain_of(domain_id: str | None, sharing: Any) -> Audience:
    if not domain_id:
        return COMPANY
    return domain_brain(domain_id, sharing) or COMPANY


def covers(artifact: Mapping[str, Any], audience: Audience) -> bool:
    from app.artifacts.access import everyone_column_active
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    artifact_id = str(artifact["id"])
    full = dict(artifact) if "everyone_ended" in artifact else (repo.get(artifact_id) or {})
    if everyone_column_active(full):
        return True
    if repo.has_read_grant(artifact_id, [], include_everyone=True):
        return True
    if audience.everyone or not audience.group_ids:
        return False
    return all(repo.has_read_grant(artifact_id, [group_id], include_everyone=False) for group_id in audience.group_ids)


def members_for(audience: Audience, sharing: Any) -> list[tuple[str, str]]:
    from src.repositories import artifacts_repo

    return [
        (str(row["id"]), GROUP_LABEL)
        for row in artifacts_repo().list_brain_added()
        if brain_of(row.get("brain_domain_id"), sharing).key == audience.key and covers(row, audience)
    ]


def listed_on_brain_page(artifact: Mapping[str, Any], sharing: Any) -> bool:
    from app.switches import switch_value

    if not switch_value("brain_pages"):
        return False
    return covers(artifact, brain_of(artifact.get("brain_domain_id"), sharing))
