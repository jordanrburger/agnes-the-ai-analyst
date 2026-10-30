from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from fastapi import BackgroundTasks, HTTPException, Request

from src.corporate_memory.check_summary import SCORED_REASONS
from src.corporate_memory.scope import MemoryReader
from src.repositories.improvement_proposals_pg import (
    STATUS_DRAFTED,
    STATUS_EVALUATING,
    STATUS_UNVERIFIED,
    STATUS_VERIFIED,
)
from src.session_analysis.skill_checks import (
    REASON_REGRESSION,
    drafted_skill,
    skill_apply_enabled,
    skill_markdown,
)

logger = logging.getLogger(__name__)

DESTINATION_STORE = "store"
DESTINATION_MARKETPLACE_MANUAL = "marketplace_manual"
REQUIRED = "required"
INLINE_SECTIONS = ("manifest", "static_security", "content")


@dataclass
class SkillApplyError(Exception):
    code: str
    status: int
    detail: dict[str, Any] = field(default_factory=dict)


def ensure_approvable(proposal: Mapping) -> None:
    if not skill_apply_enabled():
        raise SkillApplyError("skill_apply_unavailable", 409)
    status = proposal.get("status")
    if status in (STATUS_DRAFTED, STATUS_EVALUATING):
        raise SkillApplyError("skill_checks_running", 409)
    if status not in (STATUS_UNVERIFIED, STATUS_VERIFIED):
        raise SkillApplyError("proposal_not_open", 409)
    if status == STATUS_UNVERIFIED:
        from src.repositories import memory_checks_repo

        latest = memory_checks_repo().latest_evaluation(
            str(proposal["id"]), reader=MemoryReader.organisation()
        )
        if latest is None:
            raise SkillApplyError("skill_not_checked", 409)
        if latest.get("reason") == REASON_REGRESSION:
            raise SkillApplyError("skill_check_failed", 409)
        if latest.get("reason") not in SCORED_REASONS:
            raise SkillApplyError("skill_check_incomplete", 409)


def _store_error(exc: HTTPException) -> SkillApplyError:
    detail = exc.detail if isinstance(exc.detail, dict) else {"reason": str(exc.detail)}
    code = str(detail.get("code") or detail.get("reason") or "")
    if exc.status_code == 409 and "pending" in code:
        return SkillApplyError("skill_target_pending", 409)
    return SkillApplyError(
        "skill_store_refused", 409 if exc.status_code < 500 else 502, {"store": detail}
    )


def _known_groups(groups: Sequence[str]) -> list[str]:
    from src.grant_scopes import EVERYONE_TARGET_ID, carrier_group_id
    from src.repositories import user_groups_repo

    chosen = list(dict.fromkeys(g for g in groups if g))
    if not chosen:
        raise SkillApplyError("skill_groups_required", 422)
    repo = user_groups_repo()
    unknown = [g for g in chosen if g != EVERYONE_TARGET_ID and repo.get(g) is None]
    if unknown:
        raise SkillApplyError("unknown_group", 422, {"groups": unknown})
    if EVERYONE_TARGET_ID in chosen and carrier_group_id() is None:
        raise SkillApplyError("everyone_unavailable", 409)
    return chosen


def _grant(
    entity_id: str, groups: Sequence[str], *, user: dict, background_tasks: BackgroundTasks
) -> tuple[list[str], list[str]]:
    from app.api.access import CreateGrantRequest, create_grant
    from src.grant_scopes import EVERYONE_TARGET_ID, carrier_group_id

    granted: list[str] = []
    failed: list[str] = []
    for group_id in groups:
        everyone = group_id == EVERYONE_TARGET_ID
        request = CreateGrantRequest(
            group_id=str(carrier_group_id() or "") if everyone else group_id,
            resource_type="store_entity",
            resource_id=entity_id,
            requirement=REQUIRED,
            scope="everyone" if everyone else None,
        )
        try:
            create_grant(request, background_tasks, user=user, conn=None)
        except Exception:
            logger.warning("skill apply: granting %s to %s failed", entity_id, group_id, exc_info=True)
            failed.append(group_id)
        else:
            granted.append(group_id)
    return granted, failed


def _precheck(response: Any) -> str | None:
    body = json.loads(bytes(response.body).decode("utf-8"))
    inline = body.get("inline") or {}
    failed = [
        s for s in INLINE_SECTIONS if (inline.get(s) or {}).get("status") != "pass"
    ]
    if failed:
        raise SkillApplyError(
            "skill_store_refused", 422, {"inline": {s: inline.get(s) for s in failed}}
        )
    if body.get("guardrails_active") and not body.get("llm_safe"):
        raise SkillApplyError("skill_store_blocked", 409)
    token = body.get("verdict_token")
    return str(token) if token else None


async def _publish_new(
    name: str,
    description: str,
    text: str,
    *,
    user: dict,
    request: Request,
    background_tasks: BackgroundTasks,
    conn: Any,
) -> Any:
    from app.api.store import CreateFromMarkdownBody, create_entity_from_markdown

    def body(**extra: Any) -> CreateFromMarkdownBody:
        return CreateFromMarkdownBody(
            type="skill",
            name=name,
            description=description,
            skill_md=text,
            access="everyone",
            publisher_kind="organization",
            **extra,
        )

    try:
        checked = await create_entity_from_markdown(
            body(dry_run=True, include_llm=True),
            background_tasks,
            request,
            user=user,
            conn=conn,
        )
        token = _precheck(checked)
        return await create_entity_from_markdown(
            body(precheck_verdict_token=token),
            background_tasks,
            request,
            user=user,
            conn=conn,
        )
    except HTTPException as exc:
        raise _store_error(exc) from exc


def _published_before(name: str, description: str, body: str, *, user: dict) -> tuple[str, Any] | None:
    from src.repositories import store_entities_repo
    from src.skill_catalog import current_skill_text

    entity = store_entities_repo().get_by_owner_and_name(str(user["id"]), name, exclude_archived=True)
    if entity is None or entity.get("type") != "skill" or entity.get("publisher_kind") != "organization":
        return None
    current = current_skill_text({"source": "store", "entity_id": str(entity["id"])})
    if current is None or (entity.get("description") or "").strip() != description.strip():
        return None
    if current.split("\n---\n", 1)[-1].strip() != body.strip():
        return None
    return str(entity["id"]), entity.get("version")


async def _revise(
    entity_id: str,
    description: str,
    text: str,
    *,
    user: dict,
    request: Request,
    background_tasks: BackgroundTasks,
    conn: Any,
) -> Any:
    from app.api.store import (
        CreateFromMarkdownBody,
        UpdateFromMarkdownBody,
        create_entity_from_markdown,
        update_entity_from_markdown,
    )
    from src.repositories import store_entities_repo

    entity = store_entities_repo().get(entity_id)
    if entity is None or entity.get("type") != "skill":
        raise SkillApplyError("skill_target_missing", 409)
    try:
        _precheck(
            await create_entity_from_markdown(
                CreateFromMarkdownBody(
                    type="skill",
                    name=str(entity["name"]),
                    description=description,
                    skill_md=text,
                    dry_run=True,
                    include_llm=True,
                ),
                background_tasks,
                request,
                user=user,
                conn=conn,
            )
        )
        return await update_entity_from_markdown(
            entity_id,
            UpdateFromMarkdownBody(
                name=str(entity["name"]), description=description, skill_md=text
            ),
            background_tasks,
            request,
            user=user,
            conn=conn,
        )
    except HTTPException as exc:
        raise _store_error(exc) from exc


async def apply_skill(
    proposal: Mapping,
    *,
    user: dict,
    groups: Sequence[str],
    request: Request,
    background_tasks: BackgroundTasks,
    conn: Any,
) -> dict[str, Any]:
    target = (proposal.get("payload") or {}).get("target") or {}
    name, description, body = drafted_skill(proposal)
    text = skill_markdown(name, description, body)
    if target.get("kind") == "update" and target.get("source") == "marketplace":
        if groups:
            raise SkillApplyError("groups_not_applicable", 422)
        return {
            "destination": DESTINATION_MARKETPLACE_MANUAL,
            "marketplace_id": target.get("marketplace_id"),
            "plugin": target.get("plugin"),
            "path": target.get("path"),
            "groups": [],
        }
    if target.get("kind") == "update" and target.get("source") == "store":
        if groups:
            raise SkillApplyError("groups_not_applicable", 422)
        entity_id = str(target.get("entity_id") or "")
        revised = await _revise(
            entity_id,
            description,
            text,
            user=user,
            request=request,
            background_tasks=background_tasks,
            conn=conn,
        )
        return {
            "destination": DESTINATION_STORE,
            "entity_id": entity_id,
            "version": revised.version,
            "groups": [],
        }
    chosen = _known_groups(groups)
    published = _published_before(name, description, body, user=user)
    if published is None:
        created = await _publish_new(
            name,
            description,
            text,
            user=user,
            request=request,
            background_tasks=background_tasks,
            conn=conn,
        )
        published = (str(created.id), created.version)
    entity_id, version = published
    granted, failed = _grant(entity_id, chosen, user=user, background_tasks=background_tasks)
    return {
        "destination": DESTINATION_STORE,
        "entity_id": entity_id,
        "version": version,
        "groups": granted,
        "groups_failed": failed,
    }
