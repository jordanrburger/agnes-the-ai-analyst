"""Admin-triggered publications garbage collection (Task 8, spec §6, §18).

One route: ``POST /api/admin/publications/gc``. A thin enqueue, same shape
as ``app/api/admin.py::run_knowledge_packaging`` — the actual work
(``src.publications.gc.drain_blob_deletions`` / ``.expire_reserved`` /
``.reconcile``) runs as the three ``publications-*`` worker job kinds
registered in ``app/worker/kinds.py``, so this handler never touches the
object store or the publications database itself; it just queues the three
jobs and hands back their ids. The scheduler hits this same route daily
(``services/scheduler/__main__.py``'s ``publications-gc`` tuple) — an admin
calling it manually gets the identical behavior, not a separate code path.

A deliberately NEW router module, not an addition to
``app/api/publications_admin.py`` (Task 6's file, not yet landed when this
task was built) — see the sync-map in ``CONTRIBUTING.md`` and this task's
own instructions for why the two stay apart.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends

from app.auth.access import require_admin
from src.audit_helpers import client_kind_from_user, log_safe

router = APIRouter(prefix="/api/admin/publications", tags=["admin", "publications"])

#: The three GC job kinds, in the order they are enqueued. Each is
#: independent and idempotent (see ``src.publications.gc``'s module
#: docstring) — there is no ordering dependency between them, this is just
#: a stable, readable enqueue order.
_GC_JOB_KINDS = ("publications-blob-delete", "publications-reserved-expire", "publications-reconcile")


@router.post("/gc", status_code=202)
def trigger_publications_gc(user: dict = Depends(require_admin)) -> dict:
    """Enqueue the three publications GC job kinds.

    Self-gates on ``publications.enabled``: when the feature switch is off
    this is a no-op 200 rather than queuing jobs nothing will ever look at
    (or, on an instance with no publications bucket configured at all, jobs
    that would just fail every retry — see ``src.publications.store
    .publications_object_store``'s ``PublicationsStoreUnavailable``). The
    daily scheduler tuple hits this same route, so the self-gate also keeps
    a disabled instance's scheduler quiet without a separate check there.

    Returns ``{"status": "queued", "jobs": {<kind>: <job_id>, ...}}`` on a
    fresh enqueue (idempotency-keyed per kind+day, so a burst of manual
    triggers on the same day coalesces rather than piling up duplicate
    sweeps), or ``{"status": "skipped", "reason": "publications_disabled"}``
    when the switch is off.
    """
    from app.instance_config import publications_config
    from src.repositories import jobs_repo

    if not publications_config().get("enabled"):
        log_safe(
            user_id=user.get("id"),
            client_kind=client_kind_from_user(user),
            action="publication.gc",
            resource="job:publications-gc",
            params={"outcome": "skipped", "reason": "publications_disabled"},
            result="skipped",
        )
        return {"status": "skipped", "reason": "publications_disabled"}

    today = datetime.now(UTC).date().isoformat()
    jobs = jobs_repo()
    job_ids = {kind: jobs.enqueue(kind, payload={}, idempotency_key=f"{kind}:{today}")["id"] for kind in _GC_JOB_KINDS}

    log_safe(
        user_id=user.get("id"),
        client_kind=client_kind_from_user(user),
        action="publication.gc",
        resource="job:publications-gc",
        params={"outcome": "queued", "jobs": job_ids},
        result="success",
    )

    return {"status": "queued", "jobs": job_ids}
