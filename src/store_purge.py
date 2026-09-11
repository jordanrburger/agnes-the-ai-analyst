"""Remove a store entity's records and everything that points at them.

The one cleanup both destructive paths share (TCRD-276): the admin hard
delete (``app.api.store._purge_entity``, which also removes the directory
and writes the audit row) and the nightly blocked-bundle sweep
(``src.store_guardrails.purge``) when an upload nobody depends on takes its
item with it. The sweep used to drop only the directory and the entity row,
leaving grants, votes and lint findings pointing at an id that no longer
existed — the same orphaning the admin route was fixed for. It lives in
``src`` so the scheduler-side sweep can call it without importing FastAPI.

Order matters in one place: the submission chain is tombstoned BEFORE the
entity row goes, because ``mark_deleted_for_entity`` finds those rows by
``entity_id``.
"""

from __future__ import annotations

from typing import Any


def purge_entity_records(
    entity_id: str,
    *,
    tombstone_submissions: bool = True,
    subs_repo: Any = None,
    ents_repo: Any = None,
    installs_repo: Any = None,
    votes_repo: Any = None,
    lint_repo: Any = None,
    grants_repo: Any = None,
) -> dict[str, int]:
    """Delete every row that hangs off ``entity_id``, then the entity row.

    ``tombstone_submissions`` — the admin delete marks the submission chain
    ``status='deleted'`` (the sha256 / size / verdict is the forensic
    record and stays readable under the queue's Deleted filter). The TTL
    sweep passes ``False``: its candidate keeps its rejected status and is
    stamped ``bundle_purged_at`` by the sweep itself, which is the state the
    detail page already knows how to read.

    Repositories default to the factory-backed instances; callers that hold
    their own (the sweep, tests) pass them in so one connection is used.

    Returns the counts the admin route puts in its audit params.
    """
    from src.repositories import (
        resource_grants_repo,
        store_entities_repo,
        store_entity_votes_repo,
        store_lint_repo,
        store_submissions_repo,
        user_store_installs_repo,
    )

    subs = subs_repo if subs_repo is not None else store_submissions_repo()
    ents = ents_repo if ents_repo is not None else store_entities_repo()
    installs = installs_repo if installs_repo is not None else user_store_installs_repo()
    votes = votes_repo if votes_repo is not None else store_entity_votes_repo()
    lint = lint_repo if lint_repo is not None else store_lint_repo()
    grants = grants_repo if grants_repo is not None else resource_grants_repo()

    installs_removed = installs.installer_count(entity_id)
    submissions_tombstoned = subs.mark_deleted_for_entity(entity_id) if tombstone_submissions else 0
    installs.delete_all_for_entity(entity_id)
    votes_removed = votes.delete_all_for_entity(entity_id)
    lint.delete_for_entity(entity_id)
    # A group grant naming this entity's id would otherwise dangle forever —
    # `resource_grants` has no FK to `store_entities`, so nothing else prunes it.
    grants.delete_by_resource("store_entity", entity_id)
    ents.delete(entity_id)
    return {
        "installs_removed": int(installs_removed or 0),
        "submissions_tombstoned": int(submissions_tombstoned or 0),
        "votes_removed": int(votes_removed or 0),
    }
