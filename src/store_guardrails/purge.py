"""TTL-based purge of blocked-bundle bytes.

Run daily by the scheduler. Walks every submission whose status is in
the terminal-blocked set AND whose `bundle_purged_at` is still NULL AND
whose `created_at` is older than the configured TTL, reclaims its bundle
bytes, and stamps `bundle_purged_at` on the submission row.

How much it reclaims depends on whether the rejected upload IS the item
(``src.store_versions.safe_to_remove_whole_item`` — the same rule the admin
queue's delete uses):

* **The upload is the item** — a first upload nothing has superseded. The
  entity directory and the entity row both go, so quarantined spam does
  not accumulate on disk forever.
* **The upload is one version of an item** — only that version's
  ``versions/v<N>/`` bytes go. The item, its live bundle and every install
  are left alone, and the submission keeps its ``entity_id``.

That split is TCRD-276. This sweep used to take the entity directory and
the entity row for EVERY candidate, so a rejected v3 on a published skill
deleted the skill and uninstalled it from everyone once the TTL elapsed,
with no admin action at all. The `approved` exclusion below reads the
SUBMISSION's status, not whether the item is live, so it never covered
this.

The submission row + SHA256 + size are intentionally preserved so
forensic correlation across the purge horizon still works.

Backend-agnostic: repositories are resolved from the ``src.repositories``
factory (mirrors ``src/store_guardrails/reaper.py``), so the sweep reads
and writes whichever backend (DuckDB or Postgres) the deployment runs on.
The pre-fix API took a raw DuckDB ``conn`` and ran the candidate-SELECT
against it directly, which silently found nothing on Postgres-backed
instances (submission rows live in PG, the conn pointed at an empty
local DuckDB).
"""

from __future__ import annotations

import logging
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.store_purge import purge_entity_records
from src.store_versions import (
    safe_to_remove_whole_item,
    version_no_for_submission,
)

logger = logging.getLogger(__name__)


# Statuses considered "terminal blocked" — bundle is no longer needed to
# serve the user, but admins can still want it for forensics. Excludes
# `approved` (live entity, never purge), `overridden` (admin already
# decided to publish), and `pending_*` (still in review).
#
# Inline-tier failures on the upload path are hard-rejected and never
# create rows here. The only writer of `blocked_inline` post-v30 is
# `admin_rescan_store_submission` — an admin-initiated rescan that
# re-fails inline produces a `blocked_inline` row pointing at the
# already-quarantined bundle. Sweeping these here matches operator
# expectation: an admin Rescan should not cause a previously-purged
# bundle to outlive its TTL just because the verdict changed.
#
# `review_error` is deliberately NOT here. It is not a verdict — it means the
# LLM call crashed or timed out, so the submission was never judged at all,
# and `store_guardrails/llm_review.py` documents it as the state that "exposes
# a retry path" with "a retry button" in the admin queue. Purging its bundle
# silently makes that documented retry impossible: seen in production, a skill
# whose inline checks all passed sat in `review_error` for a month, had its
# bundle purged by this sweep, and can now never be reviewed or recovered.
# Bytes for un-judged content are the cheaper side of that trade — an admin
# who wants them gone can still Delete the submission by hand.
TERMINAL_BLOCKED_STATUSES = (
    "blocked_inline",
    "blocked_llm",
)


def purge_blocked_bundles(
    *,
    ttl_days: int,
    store_dir_resolver=None,
    now: Optional[datetime] = None,
    subs_repo: Any = None,
    ents_repo: Any = None,
    installs_repo: Any = None,
    votes_repo: Any = None,
    lint_repo: Any = None,
    grants_repo: Any = None,
) -> Dict[str, Any]:
    """Remove bundle bytes for terminal-blocked submissions older than TTL.

    Args:
        ttl_days: bundles whose ``created_at < now - ttl_days`` qualify.
            ``ttl_days <= 0`` short-circuits to a no-op so operators
            can disable cleanly without ripping the scheduler job.
        store_dir_resolver: callable returning the store-dir root.
            Defaults to ``app.utils.get_store_dir`` (lazy import to keep
            this module independent of the FastAPI layer for tests).
        now: clock injection for tests; defaults to ``datetime.now(UTC)``.
        subs_repo: injectable ``store_submissions`` repo (tests); defaults
            to ``store_submissions_repo()``.
        ents_repo: injectable ``store_entities`` repo (tests); defaults to
            ``store_entities_repo()``.
        installs_repo: injectable ``user_store_installs`` repo (tests);
            defaults to ``user_store_installs_repo()``. Needed to tell an
            upload nobody has from one people are depending on.
        votes_repo, lint_repo, grants_repo: the rest of what the record
            cleanup touches. The sweep does not use them itself, but it
            resolves them so ``purge_entity_records`` gets EVERY repo from
            one place. Injecting a subset would leave the remainder to the
            factory, so a caller holding repos on its own connection would
            clean votes, lint and grants somewhere else than the entity.

    Returns dict with ``purged`` (int), ``ids`` (list[str]),
    ``items_spared`` (int — candidates whose item was left standing) and
    ``retained_ids`` (list[str] — candidates whose bytes were NOT actually
    reclaimed this run, either because no version-history entry pointed at
    them or because the filesystem removal itself failed, so they stay
    un-stamped and eligible for the next sweep) so the admin endpoint can
    emit a sensible audit row. Every return path — including the early
    ``ttl_days <= 0`` and "nothing to do" no-ops — carries the same keys, so
    a caller reading e.g. ``result["items_spared"]`` never has to
    special-case an empty sweep.
    """
    if ttl_days <= 0:
        return {"purged": 0, "ids": [], "items_spared": 0, "retained_ids": [], "skipped": True}

    if store_dir_resolver is None:
        from app.utils import get_store_dir as _get_store

        store_dir_resolver = _get_store

    if subs_repo is None:
        from src.repositories import store_submissions_repo

        subs_repo = store_submissions_repo()
    if ents_repo is None:
        from src.repositories import store_entities_repo

        ents_repo = store_entities_repo()
    if installs_repo is None:
        from src.repositories import user_store_installs_repo

        installs_repo = user_store_installs_repo()
    if votes_repo is None:
        from src.repositories import store_entity_votes_repo

        votes_repo = store_entity_votes_repo()
    if lint_repo is None:
        from src.repositories import store_lint_repo

        lint_repo = store_lint_repo()
    if grants_repo is None:
        from src.repositories import resource_grants_repo

        grants_repo = resource_grants_repo()

    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=int(ttl_days))

    candidates = subs_repo.find_purge_candidates(
        statuses=list(TERMINAL_BLOCKED_STATUSES),
        older_than=cutoff,
    )

    if not candidates:
        return {"purged": 0, "ids": [], "items_spared": 0, "retained_ids": []}

    store_root: Path = store_dir_resolver()

    purged_ids: List[str] = []
    retained_ids: List[str] = []
    spared_items = 0
    for sub_id, entity_id in candidates:
        item_survived = False
        # Whether bytes were actually reclaimed for THIS candidate this run.
        # No entity_id means there is nothing on disk tied to an entity to
        # reclaim in the first place, so there is nothing to fail at.
        bytes_reclaimed = True
        if entity_id:
            # TCRD-276. This sweep used to rmtree the entity directory and
            # drop the entity row for EVERY candidate, so a rejected v3 on a
            # published skill took the skill, its live bundle and every
            # install with it once the TTL elapsed — automatically, with no
            # admin action. Reclaiming a rejected version's bytes must not
            # unpublish the item that version was an edit to; only an upload
            # that IS the item may take the item down.
            if safe_to_remove_whole_item(
                entity_id,
                subs_repo=subs_repo,
                ents_repo=ents_repo,
                installs_repo=installs_repo,
            ):
                bytes_reclaimed = _rmtree(store_root / entity_id, sub_id)
                if bytes_reclaimed:
                    try:
                        # The same record cleanup as the admin hard delete
                        # (grants, votes, lint findings, installs, entity
                        # row). Dropping only the entity row here left every
                        # one of those pointing at an id that no longer
                        # existed. The candidate keeps its rejected status;
                        # the sweep stamps it below.
                        purge_entity_records(
                            entity_id,
                            tombstone_submissions=False,
                            subs_repo=subs_repo,
                            ents_repo=ents_repo,
                            installs_repo=installs_repo,
                            votes_repo=votes_repo,
                            lint_repo=lint_repo,
                            grants_repo=grants_repo,
                        )
                    except Exception as e:
                        # The directory is already gone, but the entity row
                        # is not — reporting bytes_reclaimed=True here would
                        # stamp bundle_purged_at on this submission, and a
                        # stamped submission is skipped by every later sweep
                        # (find_purge_candidates filters on bundle_purged_at
                        # IS NULL), so the dangling bundle-less entity row
                        # would never get another delete attempt. Falling
                        # back to "not reclaimed" costs nothing extra:
                        # _rmtree is idempotent against an already-removed
                        # directory, so the next sweep's retry only has the
                        # entity delete left to redo.
                        bytes_reclaimed = False
                        logger.warning(
                            "purge: failed to delete entity %s for sub=%s: %s",
                            entity_id,
                            sub_id,
                            e,
                        )
                else:
                    # Directory removal failed (permissions, a held handle,
                    # …). Stamping bundle_purged_at here would report bytes
                    # as reclaimed when they are still on disk, and nulling
                    # entity_id would make the leftover directory
                    # unreachable from any admin surface. Leave the entity
                    # row and the bytes both alone so the next sweep retries
                    # cleanly.
                    logger.warning(
                        "purge: sub=%s entity=%s bundle not fully removed; retaining for next sweep",
                        sub_id,
                        entity_id,
                    )
            else:
                # Live or multi-version item: reclaim only the staged bytes
                # this submission brought. Live `plugin/` holds the last
                # approved version and is left exactly as it is.
                entity = ents_repo.get(entity_id) or {}
                version_no = version_no_for_submission(entity, sub_id)
                if version_no is not None:
                    bytes_reclaimed = _rmtree(
                        store_root / entity_id / "versions" / f"v{int(version_no)}",
                        sub_id,
                    )
                    if not bytes_reclaimed:
                        logger.warning(
                            "purge: sub=%s entity=%s version bytes not fully removed; retaining for next sweep",
                            sub_id,
                            entity_id,
                        )
                else:
                    # No version entry to aim at (pre-v37 row). Reclaiming
                    # nothing is the safe miss: the alternative is guessing at
                    # a directory, and guessing here is what this fix is
                    # about. Nothing was removed, so this candidate is
                    # retained rather than reported as purged.
                    bytes_reclaimed = False
                    logger.info(
                        "purge: sub=%s has no version entry on entity %s; leaving bytes in place rather than guessing",
                        sub_id,
                        entity_id,
                    )
                spared_items += 1
                item_survived = True
        if bytes_reclaimed:
            # mark_bundle_purged nulls entity_id so the admin UI shows the
            # bundle is gone without orphaning a foreign-key-shaped
            # reference to a deleted entity. When the item SURVIVED there is
            # no such reference to avoid, and dropping the pointer would
            # lose the version switcher, the entity audit timeline, and —
            # on a hidden item — the rejected row that keeps it quarantined.
            subs_repo.mark_bundle_purged(sub_id, keep_entity_link=item_survived)
            purged_ids.append(sub_id)
        else:
            retained_ids.append(sub_id)

    return {
        "purged": len(purged_ids),
        "ids": purged_ids,
        "items_spared": spared_items,
        "retained_ids": retained_ids,
    }


def _rmtree(path: Path, sub_id: str) -> bool:
    """Best-effort recursive delete. Returns True iff ``path`` is gone
    afterward — either it never existed, or the removal succeeded.

    The caller uses the return value to tell reclaimed bytes from a failed
    attempt, so it never stamps ``bundle_purged_at`` on bytes that are
    still on disk. A caught exception is logged, never raised: one bad
    path must not abort the whole sweep and leave every later candidate
    un-reclaimed.
    """
    try:
        if path.exists():
            shutil.rmtree(path)
    except OSError as e:
        logger.warning("purge: failed to rmtree %s for sub=%s: %s", path, sub_id, e)
    return not path.exists()
