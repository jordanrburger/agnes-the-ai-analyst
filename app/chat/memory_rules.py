"""Deliver corporate memory to a chat sandbox as ``.claude/rules/km_*.md``.

The sandbox half of the channel ``agnes pull`` has always written on a laptop
(``cli/lib/pull.py::_fetch_and_write_rules``), so an active memory item reaches
a chat session the same way it reaches an analyst workspace.

One renderer, two runtimes — the same shape as ``app/chat/workspace_prompt.py``:

- the native/docker sandbox gets the files written into the user's chat
  workspace, which ``WorkdirManager`` links (or copies) into every session dir;
- the embedded ``kai-agent`` engine mounts nothing, so ``app/api/kai.py`` packs
  the SAME bytes into the workspace tarball at the same arcnames.

Both go through :func:`render_memory_rule_files`, and both render through
``src/memory_rules.py`` — the module ``agnes pull`` renders through too, so a
note reads identically wherever an agent meets it.

Never raises. A memory-delivery failure must cost the user their corporate
memory for that session, never the session — the same posture as
``agent_profile.materialize_memories`` at the neighbouring seam.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.memory_rules import DECISIONS_FILENAME, WRITER_SANDBOX, render_rule_files, write_rule_files

if TYPE_CHECKING:
    from src.corporate_memory.overlay import CheckDelivery

logger = logging.getLogger(__name__)

#: Where the files land, relative to a workspace root or a tarball arcname.
RULES_SUBDIR = ".claude/rules"


def render_memory_rule_files(
    user_email: str,
    *,
    principal: Any | None = None,
    conn: Any | None = None,
    now: datetime | None = None,
    delivery: CheckDelivery | None = None,
) -> dict[str, str] | None:
    """``{filename: content}`` — the corporate-memory rule files for a session.

    Filenames only (``km_<id>.md`` / ``km_approved.md``); the caller decides
    whether they become paths under a workspace or arcnames in a tarball.

    RBAC comes from ``app.api.memory.build_agent_bundle``, the same selection
    ``GET /api/memory/bundle`` answers with, so a sandbox can never receive an
    item the caller's own ``agnes pull`` would not: audience groups, domain
    grants and the token budget are applied there, once.

    ``principal`` is the session's effective identity
    (``app.chat.session_identity.content_principal``) when it NARROWS the
    caller — a scoped agent, a co-session. Pass it and the bundle is resolved
    against that authority instead of the user's own grants: an agent scoped
    to one memory domain must not begin its turn holding every rule its caller
    can reach, which is text its declared scope exists to withhold. The tool
    seams enforce the narrower authority at call time either way; the file on
    disk is the part that has to be narrowed here, and only here.
    ``build_agent_bundle`` already understands a principal (through
    ``src.corporate_memory.delivery.audience_for``), so this passes it through
    rather than re-deriving anything.

    Omit it for a plain solo session, where the caller's own grants ARE the
    answer (and for the workspace convergence, whose files belong to the user,
    not to any one session).

    ``conn`` is optional and stays optional: this module opens no connection
    of its own (on Postgres opening the system DuckDB is a forbidden
    invariant), and every helper underneath resolves through the repository
    factory when given nothing.

    ``now`` pins the recency clock — pass the session's ``started_at`` where
    byte-stability matters (the engine re-fetches its tarball on every SDK
    respawn).

    ``{}`` means "this caller genuinely has no corporate memory" and ``None``
    means "the answer is unknown" (unresolvable user, repo error). The two are
    NOT interchangeable: the empty dict prunes the `km_*.md` a revoked item
    left behind, and answering it for a transient failure would strip a user's
    corporate memory off disk because a query timed out.
    """
    try:
        from app.api.memory import build_agent_bundle
        from src.repositories import users_repo

        subject: Any
        if delivery is not None:
            subject = {}
        elif principal is not None:
            subject = principal
        else:
            # Read via the factory so it honors use_pg() — a direct DuckDB read
            # would hit the frozen system file on a Postgres instance (#518).
            user = users_repo().get_by_email(user_email)
            if not user:
                return None
            subject = dict(user)
        bundle = build_agent_bundle(subject, conn, now=now, delivery=delivery)
        decisions = None if delivery is not None else _decisions_payload(subject, user_email, now)
        return _rendered(bundle, decisions)
    except Exception:
        logger.exception("corporate memory render failed for %s — session continues without it", user_email)
        return None


def _decisions_payload(subject: Any, user_email: str, now: datetime | None) -> dict | None:
    try:
        from app.auth.system_users import is_check_runner
        from src.company_decisions.delivery import bundle_for

        if is_check_runner(user_email):
            return None
        return bundle_for(subject, now=now, writer=WRITER_SANDBOX).payload()
    except Exception:
        logger.exception("company decisions render failed for %s — session continues without them", user_email)
        return None


def _rendered(bundle: dict, decisions: dict | None = None) -> dict[str, str]:
    return render_rule_files(
        bundle.get("mandatory") or [], bundle.get("approved") or [], writer=WRITER_SANDBOX, decisions=decisions
    )


def render_check_session_rules(session: Any) -> dict[str, str] | None:
    session_id = getattr(session, "id", None)
    try:
        from app.api.memory import build_agent_bundle
        from src.corporate_memory.check_sessions import check_delivery_for_session, rules_fingerprint
        from src.repositories import memory_checks_repo

        delivery = check_delivery_for_session(session_id, getattr(session, "user_email", None))
        if delivery is None:
            return None
        bundle = build_agent_bundle({}, None, now=getattr(session, "started_at", None), delivery=delivery)
        files = _rendered(bundle)
        memory_checks_repo().mark_materialised(
            delivery.session_id,
            rules_fingerprint=rules_fingerprint(files),
            overlay_fingerprint=delivery.overlay.fingerprint() if delivery.overlay else None,
            delivered_ids=[item["id"] for item in bundle.get("approved") or []],
        )
        return files
    except Exception:
        logger.exception("memory check rules were not materialised for session %s", session_id)
        return None


def materialize_memory_rules(user_email: str, workspace: Path, *, conn: Any | None = None) -> int:
    """Write this user's corporate-memory rules into ``workspace``.

    Returns the number of files written (``0`` when the caller's bundle is
    empty — then nothing is created, per the lazy-mkdir contract shared with
    ``agnes pull``, though an existing directory is still pruned so a revoked
    item leaves). A render that FAILED writes and prunes nothing at all: the
    rules already on disk are better than none, and the next convergence
    re-renders them.

    Called on every workspace convergence rather than at init only: a grant,
    an approval or a new required item is not something ``needs_reinit``
    compares, and an item marked required today has to reach the next session,
    not the next Agnes upgrade. The ``km_*.md`` namespace is server-managed —
    every run prunes whatever it did not just write, which is what makes a
    revoked item leave the sandbox.
    """
    try:
        files = render_memory_rule_files(user_email, conn=conn)
        if files is None:
            return 0
        return write_rule_files(workspace / RULES_SUBDIR, files)
    except Exception:
        logger.exception("corporate memory materialization failed for %s — session continues without it", user_email)
        return 0


def delivered_memory_refs(session: Any, *, owner: dict | None = None) -> list[tuple[str, int]]:
    from src.corporate_memory.delivery import delivery_enabled

    if session is None or getattr(session, "is_co_session", False) or not delivery_enabled():
        return []
    user_email = getattr(session, "user_email", None)
    if not user_email or not getattr(session, "id", None):
        return []
    from src.corporate_memory.check_sessions import is_check_runner

    if is_check_runner(user_email):
        return []
    from app.api.memory import build_agent_bundle
    from app.chat.session_identity import content_principal, narrows_the_caller
    from src.repositories import users_repo

    person = owner or users_repo().get_by_email(user_email)
    if not person:
        return []
    person = dict(person)
    subject: Any = person
    if getattr(session, "agent_id", None):
        principal = content_principal(session, person)
        if principal is None:
            return []
        if narrows_the_caller(principal, person):
            subject = principal
    bundle = build_agent_bundle(subject, None, now=getattr(session, "started_at", None))
    return [(item["id"], item["revision"]) for item in bundle.get("approved") or [] if "revision" in item]


def links_user_rules(session: Any) -> bool:
    if session is None or getattr(session, "is_co_session", False):
        return False
    if not getattr(session, "agent_id", None):
        return True
    from app.chat.session_identity import content_principal, narrows_the_caller
    from src.repositories import users_repo

    person = users_repo().get_by_email(getattr(session, "user_email", None) or "")
    if not person:
        return False
    principal = content_principal(session, dict(person))
    return principal is not None and not narrows_the_caller(principal, dict(person))


def user_memory_refs(user_email: str) -> list[tuple[str, int]]:
    from src.corporate_memory.delivery import delivery_enabled

    if not delivery_enabled():
        return []
    from app.api.memory import build_agent_bundle
    from src.repositories import users_repo

    person = users_repo().get_by_email(user_email)
    if not person:
        return []
    bundle = build_agent_bundle(dict(person), None)
    return [(item["id"], item["revision"]) for item in bundle.get("approved") or [] if "revision" in item]


def record_session_memory_delivery(session: Any, *, owner: dict | None = None) -> int:
    try:
        refs = delivered_memory_refs(session, owner=owner)
        if not refs:
            return 0
        from src.corporate_memory.usage import CHAT_SOURCE, record_delivered
        from src.repositories import users_repo

        person = owner or users_repo().get_by_email(session.user_email)
        return record_delivered(
            str(session.id), refs, user_id=dict(person).get("id") if person else None, source=CHAT_SOURCE
        )
    except Exception:
        logger.exception("corporate memory delivery could not be recorded for session %s", getattr(session, "id", None))
        return 0


DECISION_ID_IN_TEXT_RE = re.compile(r"\bdec_[0-9a-f]{1,64}\b")


def session_decisions_text(session_dir: Path | str) -> str | None:
    try:
        return (Path(session_dir) / RULES_SUBDIR / DECISIONS_FILENAME).read_text(encoding="utf-8", errors="replace")
    except (OSError, TypeError, ValueError):
        return None


def record_session_decision_delivery(
    session: Any, subject: Any, owner: dict | None = None, *, rendered: str | None
) -> int:
    try:
        if session is None or getattr(session, "is_co_session", False) or not rendered:
            return 0
        in_file = set(DECISION_ID_IN_TEXT_RE.findall(rendered))
        if not in_file:
            return 0
        from app.auth.system_users import is_check_runner
        from src.company_decisions.delivery import bundle_for
        from src.company_decisions.usage import record_delivered
        from src.repositories import users_repo
        from src.repositories.company_decision_usage_pg import SOURCE_CHAT

        if is_check_runner(session.user_email):
            return 0
        person = owner or users_repo().get_by_email(session.user_email)
        if not person:
            return 0
        ids = [
            decision_id
            for decision_id in bundle_for(
                subject if subject is not None else dict(person),
                now=getattr(session, "started_at", None),
                writer=WRITER_SANDBOX,
            ).ids()
            if decision_id in in_file
        ]
        return record_delivered(ids, user_id=dict(person).get("id"), source=SOURCE_CHAT, thread_id=str(session.id))
    except Exception:
        logger.exception("company decision delivery could not be recorded for session %s", getattr(session, "id", None))
        return 0
