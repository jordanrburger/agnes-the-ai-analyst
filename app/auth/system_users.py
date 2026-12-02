"""Non-human system identities that back a headless internal caller.

Sibling to ``app/auth/scheduler_token.py``'s ``ensure_scheduler_user`` — the
same idempotent-seed pattern (a real ``users`` row, provisioned on demand,
never a bare string the broker can't mint a JWT for: ``app/api/broker.py``'s
``_mint_identity_jwt`` does an unconditional ``users_repo().get_by_email(...)``
and 401s ``ticket_user_not_found`` on a miss). Kept in its own module rather
than folded into ``scheduler_token.py`` because it carries no shared-secret /
token-verification concerns — only the identity-provisioning half applies.

``semantic-drafter@system.local`` is the identity a later, headless
auto-drafting chat session (semantic-layer V0 wave 2) authenticates as when
proposing semantic-model edits. Critically UNLIKE the scheduler user, it is
never added to the Admin group: ``POST /api/semantic-models/apply``
(``Depends(get_current_user)``, not ``require_admin`` — see
``app/api/semantic_models.py``) routes a non-admin caller's document to the
``submitted_for_review`` moderation queue instead of writing it directly, and
that moderation gate is the entire safety property this identity exists to
preserve. Admin-promoting it would let a compromised or malfunctioning
drafting session write semantic models straight to the flat query tables
projection reads, unreviewed.

``memory-curator@system.local`` is a different shape of identity: it owns no
sandbox and runs no chat turn. It exists purely so the ``memory-curator``
agent profile (issue #1971 — corporate-memory detection as an editable,
observable "agent") has an OWNER, because ``agents.owner_user_id`` is
NOT NULL.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Mapping
from typing import Any, Optional

logger = logging.getLogger(__name__)

# Identity of the synthetic user that backs the headless semantic-model
# auto-drafting session. Kept stable so audit-log entries and moderation
# queue submissions attributed to it are easy to filter.
SEMANTIC_DRAFTER_USER_EMAIL = "semantic-drafter@system.local"
SEMANTIC_DRAFTER_USER_NAME = "Semantic Drafter"


def ensure_semantic_drafter_user(conn: Optional[object] = None) -> dict:
    """Idempotently provision the semantic-drafter user — no group
    membership beyond whatever ``Everyone``/default RBAC a plain user gets.

    ``conn`` retained for signature stability, mirroring
    ``ensure_scheduler_user`` — actual repo lookups go through the factory
    in ``src.repositories``, so this works unchanged on either the DuckDB or
    Postgres backend.
    """
    from src.repositories import users_repo

    users = users_repo()
    user = users.get_by_email(SEMANTIC_DRAFTER_USER_EMAIL)
    if not user:
        user_id = str(uuid.uuid4())
        users.create(
            id=user_id,
            email=SEMANTIC_DRAFTER_USER_EMAIL,
            name=SEMANTIC_DRAFTER_USER_NAME,
            password_hash=None,
        )
        users.mark_system_identity(user_id)
        user = users.get_by_email(SEMANTIC_DRAFTER_USER_EMAIL)
        logger.info("Seeded semantic-drafter service user: %s", SEMANTIC_DRAFTER_USER_EMAIL)

    return user


MEMORY_CURATOR_USER_EMAIL = "memory-curator@system.local"


MEMORY_CURATOR_USER_NAME = "Memory Curator"


def ensure_memory_curator_user(conn: Optional[object] = None) -> dict:
    """Idempotently provision the memory-curator service user.

    Same shape as :func:`ensure_semantic_drafter_user` — ``conn`` is accepted
    for signature stability but unused, since every read/write goes through
    the ``src.repositories`` factory and therefore works unchanged on either
    the DuckDB or Postgres backend.
    """
    from src.repositories import users_repo

    users = users_repo()
    user = users.get_by_email(MEMORY_CURATOR_USER_EMAIL)
    if not user:
        user_id = str(uuid.uuid4())
        users.create(
            id=user_id,
            email=MEMORY_CURATOR_USER_EMAIL,
            name=MEMORY_CURATOR_USER_NAME,
            password_hash=None,
        )
        users.mark_system_identity(user_id)
        user = users.get_by_email(MEMORY_CURATOR_USER_EMAIL)
        logger.info("Seeded memory-curator service user: %s", MEMORY_CURATOR_USER_EMAIL)

    return user


AGNES_INSTANCE_USER_EMAIL = "agnes@system.local"
AGNES_INSTANCE_USER_NAME = "Agnes"


def ensure_agnes_instance_user() -> dict:
    from src.repositories import users_repo
    from src.service_accounts import SYSTEM_IDENTITY_KIND

    users = users_repo()
    user = users.get_by_email(AGNES_INSTANCE_USER_EMAIL)
    if not user:
        try:
            users.create(
                id=str(uuid.uuid4()),
                email=AGNES_INSTANCE_USER_EMAIL,
                name=AGNES_INSTANCE_USER_NAME,
                password_hash=None,
            )
        except Exception:
            if users.get_by_email(AGNES_INSTANCE_USER_EMAIL) is None:
                raise
        user = users.get_by_email(AGNES_INSTANCE_USER_EMAIL)
        logger.info("Seeded the Agnes instance identity: %s", AGNES_INSTANCE_USER_EMAIL)
    if user.get("kind") != SYSTEM_IDENTITY_KIND:
        users.mark_system_identity(user["id"])
        user = users.get_by_email(AGNES_INSTANCE_USER_EMAIL)
    return user


MEMORY_CHECK_RUNNER_USER_EMAIL = "memory-check-runner@system.local"
MEMORY_CHECK_RUNNER_USER_NAME = "Memory Check Runner"


def is_check_runner(email: Optional[str]) -> bool:
    return (email or "").strip().lower() == MEMORY_CHECK_RUNNER_USER_EMAIL


def ensure_memory_check_runner_user(conn: Optional[object] = None) -> dict:
    from src.repositories import users_repo

    users = users_repo()
    user = users.get_by_email(MEMORY_CHECK_RUNNER_USER_EMAIL)
    if not user:
        user_id = str(uuid.uuid4())
        users.create(
            id=user_id,
            email=MEMORY_CHECK_RUNNER_USER_EMAIL,
            name=MEMORY_CHECK_RUNNER_USER_NAME,
            password_hash=None,
        )
        users.mark_system_identity(user_id)
        user = users.get_by_email(MEMORY_CHECK_RUNNER_USER_EMAIL)
        logger.info("Seeded memory-check-runner service user: %s", MEMORY_CHECK_RUNNER_USER_EMAIL)

    from app.auth.group_sync import ensure_everyone_membership

    ensure_everyone_membership(user["id"], added_by="app.auth.system_users:ensure_memory_check_runner_user")
    return user


BRAIN_SCORE_RUNNER_USER_EMAIL = "brain-score-runner@system.local"
BRAIN_SCORE_RUNNER_USER_NAME = "Brain Score Runner"


def ensure_brain_score_runner_user() -> dict:
    from src.repositories import users_repo
    from src.service_accounts import SYSTEM_IDENTITY_KIND

    users = users_repo()
    user = users.get_by_email(BRAIN_SCORE_RUNNER_USER_EMAIL)
    if not user:
        try:
            users.create(
                id=str(uuid.uuid4()),
                email=BRAIN_SCORE_RUNNER_USER_EMAIL,
                name=BRAIN_SCORE_RUNNER_USER_NAME,
                password_hash=None,
            )
        except Exception:
            if users.get_by_email(BRAIN_SCORE_RUNNER_USER_EMAIL) is None:
                raise
        user = users.get_by_email(BRAIN_SCORE_RUNNER_USER_EMAIL)
        logger.info("Seeded the Brain Score runner identity: %s", BRAIN_SCORE_RUNNER_USER_EMAIL)
    if user.get("kind") != SYSTEM_IDENTITY_KIND:
        users.mark_system_identity(user["id"])
        user = users.get_by_email(BRAIN_SCORE_RUNNER_USER_EMAIL)
    return user


BRAIN_USER_EMAIL = "brain@system.local"
BRAIN_USER_NAME = "Agnes Brain"
BRAIN_ORIGIN = "brain"
BRAIN_ID_MISS_TTL_S = 60.0
_brain_id: list[tuple[Any, str | None, float]] = []


def brain_user_id() -> str | None:
    from src.db_pg import get_engine
    from src.repositories import use_pg, users_repo

    if not use_pg():
        return None
    engine = get_engine()
    now = time.monotonic()
    if _brain_id and _brain_id[0][0] is engine:
        _, known, at = _brain_id[0]
        if known is not None or now - at < BRAIN_ID_MISS_TTL_S:
            return known
    user = users_repo().get_by_email(BRAIN_USER_EMAIL)
    found = str(user["id"]) if user else None
    _brain_id[:] = [(engine, found, now)]
    return found


def is_brain_artifact(artifact: Mapping[str, Any]) -> bool:
    return artifact.get("origin") == BRAIN_ORIGIN


def ensure_brain_user(conn: Optional[object] = None) -> dict:
    from src.repositories import users_repo
    from src.service_accounts import SYSTEM_IDENTITY_KIND

    users = users_repo()
    user = users.get_by_email(BRAIN_USER_EMAIL)
    if not user:
        try:
            users.create(
                id=str(uuid.uuid4()),
                email=BRAIN_USER_EMAIL,
                name=BRAIN_USER_NAME,
                password_hash=None,
            )
        except Exception:
            if users.get_by_email(BRAIN_USER_EMAIL) is None:
                raise
        user = users.get_by_email(BRAIN_USER_EMAIL)
        logger.info("Seeded the Agnes Brain identity: %s", BRAIN_USER_EMAIL)
    if user.get("kind") != SYSTEM_IDENTITY_KIND:
        users.mark_system_identity(user["id"])
        user = users.get_by_email(BRAIN_USER_EMAIL)
    _brain_id.clear()
    return user
