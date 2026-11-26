from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from src.corporate_memory.delivery import AUDIENCE_ALL, GROUP_PREFIX
from src.corporate_memory.sharing import SHARED_WITH_EVERYONE, DomainSharing
from src.sharepoint_access.dependencies import SubjectKind, file_sets
from src.sharepoint_access.manifest import memory_revision_subject_id
from src.sharepoint_access.scope import sp_enforced_now

logger = logging.getLogger(__name__)

EVERYONE_KEY = "everyone"
DOMAIN_PREFIX = "domain:"


@dataclass(frozen=True)
class Audience:
    key: str
    everyone: bool
    group_ids: tuple[str, ...]
    domain_id: str | None = None


COMPANY = Audience(EVERYONE_KEY, True, (), None)


def _files_state(label: str, row: Mapping[str, Any], files: Callable[[], Any]) -> bool | None:
    if not sp_enforced_now():
        return True
    try:
        found = files()
    except Exception:
        logger.warning("brain-pages: SharePoint check failed for %s %s", label, row.get("id"), exc_info=True)
        return None
    return not found.unknown and not found.files


def _files_clear(label: str, row: Mapping[str, Any], files: Callable[[], Any]) -> bool:
    return _files_state(label, row, files) is True


def _item_files(item: Mapping[str, Any]) -> Any:
    subject_id = memory_revision_subject_id(item)
    return file_sets(SubjectKind.MEMORY_REVISION, [subject_id])[subject_id]


def _proposal_files(proposal: Mapping[str, Any]) -> Any:
    from src.corporate_memory.proposal_dependencies import proposal_files

    return proposal_files(proposal)


def brain_from_key(key: str) -> Audience | None:
    if key == EVERYONE_KEY:
        return COMPANY
    domain_id = key.removeprefix(DOMAIN_PREFIX) if key.startswith(DOMAIN_PREFIX) else ""
    return Audience(key, False, (), domain_id) if domain_id else None


def domain_brain(domain_id: str, sharing: DomainSharing) -> Audience | None:
    groups = sharing.domain_groups(domain_id)
    if not groups or sharing.shared_with_everyone(domain_id):
        return None
    return Audience(DOMAIN_PREFIX + domain_id, False, groups, domain_id)


def resolve_brain(key: str, sharing: DomainSharing) -> Audience | None:
    found = brain_from_key(key)
    if found is None or found.domain_id is None:
        return found
    return domain_brain(found.domain_id, sharing)


def _scope_group(scope: Any) -> str | None:
    text = str(scope or AUDIENCE_ALL)
    if text == AUDIENCE_ALL:
        return None
    return text.removeprefix(GROUP_PREFIX) if text.startswith(GROUP_PREFIX) else ""


def autopilot() -> bool:
    from app.switches import switch_value

    return bool(switch_value("brain_autopilot"))


def brains_for(scope: Any, domain_ids: Any, sharing: DomainSharing) -> list[Audience]:
    if autopilot():
        return [COMPANY] if str(scope or AUDIENCE_ALL) == AUDIENCE_ALL else []
    shared = sharing.describe(audience=scope, domain_ids=domain_ids)
    if shared.narrowed_by:
        return []
    if shared.kind == SHARED_WITH_EVERYONE:
        return [COMPANY]
    group = _scope_group(scope)
    found = []
    for domain_id in sorted({str(d) for d in domain_ids or []}):
        brain = domain_brain(domain_id, sharing)
        if brain is not None and (group is None or brain.group_ids == (group,)):
            found.append(brain)
    return found


def brains_of(item: Mapping[str, Any], sharing: DomainSharing, *, unchecked: set[str] | None = None) -> list[Audience]:
    found = brains_for(item["scope"], item["domain_ids"], sharing)
    if not found or (item.get("private_source_at") is not None and autopilot()):
        return []
    state = _files_state("item", item, lambda: _item_files(item))
    if state is None and unchecked is not None:
        unchecked.add(str(item["id"]))
    return found if state else []


def item_in_brain(
    item: Mapping[str, Any], brain: Audience, sharing: DomainSharing, *, unchecked: set[str] | None = None
) -> bool:
    return any(found.key == brain.key for found in brains_of(item, sharing, unchecked=unchecked))


def proposal_in_brain(proposal: Mapping[str, Any], brain: Audience, sharing: DomainSharing) -> bool:
    payload = proposal.get("payload") or {}
    found = brains_for(payload.get("scope"), payload.get("domain_ids"), sharing)
    return any(b.key == brain.key for b in found) and _files_clear(
        "proposal", proposal, lambda: _proposal_files(proposal)
    )


def key_tag(key: str) -> str:
    if key == EVERYONE_KEY:
        return EVERYONE_KEY
    return hashlib.sha256(key.encode()).hexdigest()[:10]


def audience_tag(audience: Audience) -> str:
    return EVERYONE_KEY if audience.everyone else key_tag(audience.key)
