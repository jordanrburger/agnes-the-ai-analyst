"""When a Store submission IS the whole item, and when it is only a version.

One rule, stated once, because two destructive paths need it and they had
each answered it their own way (TCRD-276):

  * ``DELETE /api/admin/store/submissions/{id}`` — an admin rejecting a
    spam upload from the review queue.
  * ``src.store_guardrails.purge.purge_blocked_bundles`` — the nightly
    sweep that reclaims the bytes of rejected uploads.

**A version-scoped event may only destroy the item when removing the item
takes nothing away from anybody.** Otherwise it touches that version's own
bytes and nothing else.

That is a stronger test than "is this the item's only version", which is
where a first pass at this landed and which is wrong in the common case: a
published skill that only ever had one version is still somebody's skill,
and a queue action must not remove it. So the reach is bounded by what
people actually depend on — never published, and nobody has it installed —
not by how the item's history happens to be shaped.

Both paths used to break the rule. The admin route dropped the entity,
its directory and every install behind a confirm that said "Delete
submission and its bundle?". The purge did the same thing on a timer,
which is worse: a rejected v3 on a live skill with existing installs took
the whole skill with it after the TTL, with nobody clicking anything.
``purge.py``'s comment claiming it "excludes approved (live entity, never
purge)" reads the SUBMISSION's status, not whether the item is live, so it
never covered that case.

Repositories are injected rather than resolved here so this module stays
free of both the FastAPI layer and the repository factory — ``purge.py``
is deliberately importable without ``app`` (see its docstring), and this
sits underneath both callers.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, Optional

from src.repositories.store_submissions import BLOCKING_SUBMISSION_STATUSES

# The two statuses under which an item is being served to somebody:
# ``approved`` is live and installable, ``archived`` is soft-deleted but
# deliberately keeps serving existing installs. Mirrors the
# ``visibility_status IN (...)`` clause in
# ``user_store_installs.list_for_user``.
LIVE_VISIBILITY_STATUSES = ("approved", "archived")


def version_no_for_submission(
    entity_row: Dict[str, Any],
    submission_id: str,
) -> Optional[int]:
    """The ``n`` of the ``version_history`` entry ``submission_id`` produced.

    ``None`` when the submission has no entry — a pre-v37 row whose version
    dir was never seeded, or an entity row that has since been replaced.
    Callers resolve the version by submission id and never by bundle hash:
    re-uploading byte-identical bundles gives several history entries the
    same hash, and a hash-first lookup always returns the earliest of them
    (see the promotion notes in ``src/store_guardrails/runner.py``).
    """
    for entry in entity_row.get("version_history") or []:
        if entry.get("submission_id") == submission_id:
            try:
                return int(entry.get("n"))
            except (TypeError, ValueError):
                return None
    return None


def live_submission_id(entity_row: Dict[str, Any]) -> Optional[str]:
    live_n = str(entity_row.get("version_no") or "")
    for entry in entity_row.get("version_history") or []:
        if str(entry.get("n")) == live_n:
            return entry.get("submission_id") or None
    return None


def review_quarantined(entity_row: Dict[str, Any], submissions: Iterable[Dict[str, Any]]) -> bool:
    by_id = {s.get("id"): s for s in submissions}
    blocking = [s for s in by_id.values() if (s.get("status") or "") in BLOCKING_SUBMISSION_STATUSES]
    live = by_id.get(live_submission_id(entity_row))
    if live is None:
        return bool(blocking)
    linked = {entry.get("submission_id") for entry in entity_row.get("version_history") or []}
    return any(s is live or (s.get("id") not in linked and _not_older(s, live)) for s in blocking)


def _not_older(submission: Dict[str, Any], live: Dict[str, Any]) -> bool:
    try:
        return bool(submission["created_at"] >= live["created_at"])
    except (KeyError, TypeError):
        return True


def safe_to_remove_whole_item(
    entity_id: str,
    *,
    subs_repo: Any,
    ents_repo: Any,
    installs_repo: Any,
    grants_repo: Any = None,
) -> bool:
    """True when removing ``entity_id`` outright takes nothing from anyone.

    Five conditions, all required. Any one of them alone is defeatable, and
    each was reached by getting a narrower version of this wrong:

    1. **One submission row.** More than one and this upload is an edit to
       something, not the thing itself.
    2. **Still on v1.** A version can exist with no submission row —
       guardrails disabled at upload writes none — so counting rows alone
       reads a v3 item as a sole upload and destroys it.
    3. **Never published.** ``approved`` means it is live and installable;
       ``archived`` means it is soft-deleted but existing installs are
       deliberately still served. A skill that only ever had one version is
       still somebody's skill once it ships, and "sole version" on its own
       waved through the majority of published items.
    4. **Nobody has it installed.** ``visibility_status`` does not tell the
       whole story: a ``hidden`` item reaches a group through a
       ``resource_grant``, so people can be depending on something that was
       never ``approved``.
    5. **No group is granted it.** A ``store_entity`` grant lets every
       member of that group install the item with no install row existing
       yet, so "nobody has it installed" alone under-counts who depends on
       it. ``grants_repo`` defaults to the factory-backed repository.

    A rejected upload satisfies all five — it is never installable, so it
    carries no installs (see the 409 in ``POST /entities/{id}/install``) —
    which is why the one case this is meant to allow still works.

    A missing entity row counts as safe: nothing is left to protect, and the
    caller should be free to clear the debris (installs, votes, lint
    findings, a directory) that outlived it.
    """
    try:
        siblings = subs_repo.list_for_entity(entity_id)
    except Exception:
        # Unreadable history → never destroy. Same posture as
        # _entity_review_blocked, which refuses rather than failing open.
        return False
    if len(siblings) > 1:
        return False

    entity = ents_repo.get(entity_id)
    if not entity:
        return True
    try:
        if int(entity.get("version_no") or 1) > 1:
            return False
    except (TypeError, ValueError):
        pass
    if (entity.get("visibility_status") or "") in LIVE_VISIBILITY_STATUSES:
        return False
    try:
        if int(installs_repo.installer_count(entity_id) or 0) > 0:
            return False
    except Exception:
        return False  # can't prove nobody depends on it → don't destroy it
    try:
        if grants_repo is None:
            from src.repositories import resource_grants_repo

            grants_repo = resource_grants_repo()
        for grant in grants_repo.list_all(resource_type="store_entity"):
            if grant.get("resource_id") == entity_id:
                return False
    except Exception:
        return False  # same posture: an unreadable grant table is not a "no"
    return True
