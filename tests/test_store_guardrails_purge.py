"""TTL-purge of blocked-bundle bytes.

Covers:
* Bundles older than TTL get rmtree'd, entity row deleted, submission
  row stamped with bundle_purged_at and entity_id nulled. Sha + size
  survive on the row for forensic correlation.
* Approved / overridden / pending submissions are not touched.
* Idempotent — running twice doesn't re-purge.
* ttl_days=0 short-circuits to a no-op.
* TCRD-276 — a rejected version on a LIVE item reclaims only that
  version's staged bytes. The item, its live bundle and every install
  survive the sweep.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db

    db._system_db_conn = None
    db._system_db_path = None
    c = db.get_system_db()
    yield c
    c.close()


def _seed_with_bundle(conn, store_root: Path, owner_id: str, name: str, status: str, days_old: int) -> tuple[str, str]:
    """Stage entity + bundle on disk + submission row at a given age."""
    import uuid
    from src.repositories.store_entities import StoreEntitiesRepository
    from src.repositories.store_submissions import StoreSubmissionsRepository
    from src.repositories.users import UserRepository

    UserRepository(conn).create(id=owner_id, email=f"{owner_id}@x.com", name=owner_id)

    eid = uuid.uuid4().hex
    plugin_dir = store_root / eid / "plugin" / "skills" / name
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "SKILL.md").write_text(f"---\nname: {name}\n---\nbody", encoding="utf-8")

    StoreEntitiesRepository(conn).create(
        id=eid,
        owner_user_id=owner_id,
        owner_username=owner_id,
        type="skill",
        name=name,
        description="x",
        category=None,
        version="1.0.0",
        file_size=10,
        visibility_status="hidden",
    )

    sub_id = StoreSubmissionsRepository(conn).create(
        submitter_id=owner_id,
        submitter_email=f"{owner_id}@x.com",
        type="skill",
        name=name,
        version="1.0.0",
        status=status,
        entity_id=eid,
        file_size=42,
        bundle_sha256="deadbeef" * 8,
    )
    # Backdate created_at so the TTL test sees the row as old.
    if days_old > 0:
        old = datetime.now(timezone.utc) - timedelta(days=days_old)
        conn.execute(
            "UPDATE store_submissions SET created_at = ? WHERE id = ?",
            [old, sub_id],
        )
    return sub_id, eid


class TestPurgeBlockedBundles:
    def test_purges_old_blocked_bundle(self, conn, tmp_path):
        from src.store_guardrails.purge import purge_blocked_bundles
        from src.repositories.store_submissions import StoreSubmissionsRepository
        from src.repositories.store_entities import StoreEntitiesRepository

        sub_id, eid = _seed_with_bundle(
            conn,
            tmp_path / "store",
            "u1",
            "old-bad",
            status="blocked_llm",
            days_old=45,
        )
        plugin_dir = tmp_path / "store" / eid / "plugin"
        assert plugin_dir.exists()

        result = purge_blocked_bundles(
            ttl_days=30,
            store_dir_resolver=lambda: tmp_path / "store",
        )
        assert result["purged"] == 1
        assert sub_id in result["ids"]

        sub = StoreSubmissionsRepository(conn).get(sub_id)
        assert sub["bundle_purged_at"] is not None
        assert sub["entity_id"] is None
        # SHA + size survive for forensics
        assert sub["bundle_sha256"] == "deadbeef" * 8
        assert sub["file_size"] == 42

        assert not plugin_dir.exists()
        assert StoreEntitiesRepository(conn).get(eid) is None

    def test_skips_recent_blocked(self, conn, tmp_path):
        from src.store_guardrails.purge import purge_blocked_bundles
        from src.repositories.store_submissions import StoreSubmissionsRepository

        sub_id, eid = _seed_with_bundle(
            conn,
            tmp_path / "store",
            "u1",
            "fresh-bad",
            status="blocked_llm",
            days_old=2,
        )
        result = purge_blocked_bundles(
            ttl_days=30,
            store_dir_resolver=lambda: tmp_path / "store",
        )
        assert result["purged"] == 0
        sub = StoreSubmissionsRepository(conn).get(sub_id)
        assert sub["bundle_purged_at"] is None
        assert (tmp_path / "store" / eid / "plugin").exists()

    def test_skips_approved(self, conn, tmp_path):
        from src.store_guardrails.purge import purge_blocked_bundles

        sub_id, eid = _seed_with_bundle(
            conn,
            tmp_path / "store",
            "u1",
            "old-approved",
            status="approved",
            days_old=100,
        )
        result = purge_blocked_bundles(
            ttl_days=30,
            store_dir_resolver=lambda: tmp_path / "store",
        )
        assert result["purged"] == 0
        assert (tmp_path / "store" / eid / "plugin").exists()

    def test_skips_overridden(self, conn, tmp_path):
        from src.store_guardrails.purge import purge_blocked_bundles

        sub_id, eid = _seed_with_bundle(
            conn,
            tmp_path / "store",
            "u1",
            "old-override",
            status="overridden",
            days_old=100,
        )
        result = purge_blocked_bundles(
            ttl_days=30,
            store_dir_resolver=lambda: tmp_path / "store",
        )
        assert result["purged"] == 0

    def test_skips_review_error(self, conn, tmp_path):
        """A crashed review is not a verdict — its bundle must survive.

        `review_error` means the LLM call timed out or crashed, so the
        submission was never judged; `llm_review.py` documents it as the state
        that "exposes a retry path". Sweeping it here made that retry
        impossible without saying so. Seen in production: a skill whose inline
        checks all passed sat in `review_error` for a month, lost its bundle to
        this sweep, and can now never be reviewed or recovered.
        """
        from src.store_guardrails.purge import (
            TERMINAL_BLOCKED_STATUSES,
            purge_blocked_bundles,
        )
        from src.repositories.store_submissions import StoreSubmissionsRepository

        assert "review_error" not in TERMINAL_BLOCKED_STATUSES

        sub_id, eid = _seed_with_bundle(
            conn,
            tmp_path / "store",
            "u1",
            "crashed-review",
            status="review_error",
            days_old=100,
        )
        result = purge_blocked_bundles(
            ttl_days=30,
            store_dir_resolver=lambda: tmp_path / "store",
        )
        assert result["purged"] == 0
        sub = StoreSubmissionsRepository(conn).get(sub_id)
        assert sub["bundle_purged_at"] is None
        assert (tmp_path / "store" / eid / "plugin").exists()

    def test_idempotent(self, conn, tmp_path):
        from src.store_guardrails.purge import purge_blocked_bundles

        _seed_with_bundle(
            conn,
            tmp_path / "store",
            "u1",
            "x",
            status="blocked_llm",
            days_old=45,
        )
        first = purge_blocked_bundles(
            ttl_days=30,
            store_dir_resolver=lambda: tmp_path / "store",
        )
        assert first["purged"] == 1
        # Second run must purge nothing (bundle_purged_at already set,
        # entity_id is null).
        second = purge_blocked_bundles(
            ttl_days=30,
            store_dir_resolver=lambda: tmp_path / "store",
        )
        assert second["purged"] == 0

    def test_ttl_zero_is_noop(self, conn, tmp_path):
        from src.store_guardrails.purge import purge_blocked_bundles

        sub_id, eid = _seed_with_bundle(
            conn,
            tmp_path / "store",
            "u1",
            "x",
            status="blocked_llm",
            days_old=999,
        )
        result = purge_blocked_bundles(
            ttl_days=0,
            store_dir_resolver=lambda: tmp_path / "store",
        )
        assert result == {
            "purged": 0,
            "ids": [],
            "items_spared": 0,
            "retained_ids": [],
            "skipped": True,
        }
        assert (tmp_path / "store" / eid / "plugin").exists()

    def test_no_candidates_still_carries_the_full_result_shape(self, conn, tmp_path):
        """The early "nothing to do" return must not omit keys the normal
        return path always has — a caller reading ``result["items_spared"]``
        should not have to special-case an empty sweep.
        """
        from src.store_guardrails.purge import purge_blocked_bundles

        result = purge_blocked_bundles(
            ttl_days=30,
            store_dir_resolver=lambda: tmp_path / "store",
        )
        assert result == {"purged": 0, "ids": [], "items_spared": 0, "retained_ids": []}


class TestPurgeSparesLiveItems:
    """TCRD-276 — the sweep must not unpublish an item on a timer.

    It used to rmtree the entity directory and drop the entity row for
    every candidate, so a rejected v3 on a published skill took the skill,
    its live bundle and all of its installs once the TTL elapsed — with
    nobody clicking anything. The existing tests all seed a sole hidden
    upload, which is why this went unnoticed.
    """

    @staticmethod
    def _seed_live_item_with_rejected_v3(conn, store_root: Path):
        import json
        import uuid

        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository
        from src.repositories.user_store_installs import UserStoreInstallsRepository
        from src.repositories.users import UserRepository

        users = UserRepository(conn)
        users.create(id="author", email="author@x.com", name="author")
        eid = uuid.uuid4().hex

        # Live v2 bytes people installed, plus v3's staged bytes.
        (store_root / eid / "plugin").mkdir(parents=True)
        (store_root / eid / "plugin" / "SKILL.md").write_text("live v2", encoding="utf-8")
        (store_root / eid / "versions" / "v3" / "plugin").mkdir(parents=True)
        (store_root / eid / "versions" / "v3" / "plugin" / "SKILL.md").write_text(
            "rejected v3", encoding="utf-8"
        )

        StoreEntitiesRepository(conn).create(
            id=eid, owner_user_id="author", owner_username="author", type="skill",
            name="csv-cleaner", description="x", category=None,
            version="2.0.0", file_size=10, visibility_status="approved",
        )
        subs = StoreSubmissionsRepository(conn)
        v1 = subs.create(
            submitter_id="author", submitter_email="author@x.com", type="skill",
            name="csv-cleaner", version="1.0.0", status="approved", entity_id=eid,
        )
        v3 = subs.create(
            submitter_id="author", submitter_email="author@x.com", type="skill",
            name="csv-cleaner", version="3.0.0", status="blocked_llm", entity_id=eid,
            file_size=42, bundle_sha256="deadbeef" * 8,
        )
        conn.execute(
            "UPDATE store_entities SET version_no = 2, version_history = ? WHERE id = ?",
            [json.dumps([{"n": 1, "submission_id": v1}, {"n": 3, "submission_id": v3}]), eid],
        )
        conn.execute(
            "UPDATE store_submissions SET created_at = ? WHERE id = ?",
            [datetime.now(timezone.utc) - timedelta(days=90), v3],
        )
        installs = UserStoreInstallsRepository(conn)
        for n in range(12):
            users.create(id=f"holder{n}", email=f"holder{n}@x.com", name=f"holder{n}")
            installs.install(f"holder{n}", eid)
        return eid, v1, v3

    def test_live_item_survives_its_rejected_version_being_reclaimed(self, conn, tmp_path):
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository
        from src.repositories.user_store_installs import UserStoreInstallsRepository
        from src.store_guardrails.purge import purge_blocked_bundles

        store_root = tmp_path / "store"
        eid, v1, v3 = self._seed_live_item_with_rejected_v3(conn, store_root)

        result = purge_blocked_bundles(
            ttl_days=30,
            store_dir_resolver=lambda: store_root,
        )
        assert result["purged"] == 1
        assert result["items_spared"] == 1

        # The rejected version's staged bytes are what gets reclaimed.
        assert not (store_root / eid / "versions" / "v3").exists()

        # Everything the item's users depend on is untouched.
        ent = StoreEntitiesRepository(conn).get(eid)
        assert ent is not None, "the nightly sweep unpublished a live item"
        assert ent["version_no"] == 2, "live version must not move"
        assert (store_root / eid / "plugin" / "SKILL.md").read_text() == "live v2"
        installs = UserStoreInstallsRepository(conn)
        assert installs.installer_count(eid) == 12
        assert len(installs.list_for_user("holder0")) == 1, (
            "an installer stopped being served the bundle they had"
        )

        # The verdict row is still stamped and still forensically intact.
        subs = StoreSubmissionsRepository(conn)
        row = subs.get(v3)
        assert row["bundle_purged_at"] is not None
        assert row["bundle_sha256"] == "deadbeef" * 8
        assert row["file_size"] == 42
        # The item survived, so the row keeps pointing at it. Nulling the
        # link would cost the detail page its version switcher and entity
        # timeline, and would hide the verdict from _entity_review_blocked,
        # which finds rejected rows by entity_id.
        assert row["entity_id"] == eid, "spared item lost its submission link"
        # And the approved sibling is left completely alone.
        assert subs.get(v1)["status"] == "approved"

    def test_upload_nobody_depends_on_is_still_purged_whole(self, conn, tmp_path):
        """The narrowing must not stop the sweep doing its actual job.

        A rejected upload nobody depends on — never published, nothing
        installed, no later versions — still takes the item with it, or
        quarantined spam accumulates on disk forever.
        """
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.store_guardrails.purge import purge_blocked_bundles

        store_root = tmp_path / "store"
        sub_id, eid = _seed_with_bundle(
            conn, store_root, "spammer", "free-airdrop",
            status="blocked_llm", days_old=45,
        )

        result = purge_blocked_bundles(
            ttl_days=30,
            store_dir_resolver=lambda: store_root,
        )
        assert result["purged"] == 1
        assert result["items_spared"] == 0
        assert not (store_root / eid).exists()
        assert StoreEntitiesRepository(conn).get(eid) is None

    def test_published_single_version_item_is_spared(self, conn, tmp_path):
        """An admin rescan can put a blocked row on a PUBLISHED item.

        That item has one version and one blocking submission, so a
        version-count bound reads it as a sole upload and the sweep deletes
        a live skill on a timer. The bound is what people depend on, so a
        published item is spared however its history is shaped.
        """
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.user_store_installs import UserStoreInstallsRepository
        from src.repositories.users import UserRepository
        from src.store_guardrails.purge import purge_blocked_bundles

        store_root = tmp_path / "store"
        sub_id, eid = _seed_with_bundle(
            conn, store_root, "pubowner", "popular-thing",
            status="blocked_llm", days_old=45,
        )
        conn.execute(
            "UPDATE store_entities SET visibility_status = 'approved' WHERE id = ?", [eid]
        )
        users = UserRepository(conn)
        installs = UserStoreInstallsRepository(conn)
        for n in range(7):
            users.create(id=f"fan{n}", email=f"fan{n}@x.com", name=f"fan{n}")
            installs.install(f"fan{n}", eid)

        result = purge_blocked_bundles(
            ttl_days=30,
            store_dir_resolver=lambda: store_root,
        )
        assert result["items_spared"] == 1
        assert StoreEntitiesRepository(conn).get(eid) is not None, (
            "the nightly sweep deleted a published skill"
        )
        assert installs.installer_count(eid) == 7
        assert (store_root / eid / "plugin").exists()

    def test_multi_submission_hidden_item_is_spared_too(self, conn, tmp_path):
        """Not published is not the same as not depended on.

        A Private item with an approved v1 and a rejected v2 is still
        somebody's working skill, so the sweep spares it even though it never
        went public.
        """
        import json

        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository
        from src.store_guardrails.purge import purge_blocked_bundles

        store_root = tmp_path / "store"
        sub_id, eid = _seed_with_bundle(
            conn, store_root, "owner2", "private-thing",
            status="approved", days_old=200,
        )
        subs = StoreSubmissionsRepository(conn)
        v2 = subs.create(
            submitter_id="owner2", submitter_email="owner2@x.com", type="skill",
            name="private-thing", version="2.0.0", status="blocked_llm", entity_id=eid,
        )
        conn.execute(
            "UPDATE store_entities SET version_no = 1, version_history = ? WHERE id = ?",
            [json.dumps([{"n": 2, "submission_id": v2}]), eid],
        )
        conn.execute(
            "UPDATE store_submissions SET created_at = ? WHERE id = ?",
            [datetime.now(timezone.utc) - timedelta(days=90), v2],
        )

        result = purge_blocked_bundles(
            ttl_days=30,
            store_dir_resolver=lambda: store_root,
        )
        assert result["items_spared"] == 1
        assert StoreEntitiesRepository(conn).get(eid) is not None, (
            "a private item with a good v1 was deleted over its rejected v2"
        )
        assert (store_root / eid / "plugin").exists()
        # The quarantine must not lift just because the TTL elapsed. The
        # blocking row is found BY entity_id, so nulling the link on a spared
        # item would silently make a rejected upload's item servable again.
        from app.api.store import _entity_review_blocked

        assert StoreSubmissionsRepository(conn).get(v2)["entity_id"] == eid
        assert _entity_review_blocked(StoreEntitiesRepository(conn).get(eid)), "TTL expiry lifted a quarantine"


class TestPurgeRetainsUnreclaimedBytes:
    """A candidate whose bytes did NOT actually leave disk this run must
    not be stamped ``bundle_purged_at`` — that would report reclaimed bytes
    that are still there, and a submission stamped purged is skipped by
    every later sweep, so the retained bytes would outlive the TTL forever
    with no further attempt to reclaim them.
    """

    def test_missing_version_history_entry_is_retained_not_purged(self, conn, tmp_path):
        """A pre-v37 row has no version_history entry to aim the rmtree at.

        Guessing a directory is what TCRD-276 explicitly refused to do
        (see the code comment), so nothing is removed — but the submission
        must stay un-stamped and in ``retained_ids`` rather than being
        reported as purged.
        """
        import json
        import uuid

        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository
        from src.repositories.user_store_installs import UserStoreInstallsRepository
        from src.repositories.users import UserRepository
        from src.store_guardrails.purge import purge_blocked_bundles

        store_root = tmp_path / "store"
        users = UserRepository(conn)
        users.create(id="author", email="author@x.com", name="author")
        eid = uuid.uuid4().hex

        (store_root / eid / "plugin").mkdir(parents=True)
        (store_root / eid / "plugin" / "SKILL.md").write_text("live v2", encoding="utf-8")
        (store_root / eid / "versions" / "v3" / "plugin").mkdir(parents=True)
        (store_root / eid / "versions" / "v3" / "plugin" / "SKILL.md").write_text(
            "rejected v3", encoding="utf-8"
        )

        StoreEntitiesRepository(conn).create(
            id=eid, owner_user_id="author", owner_username="author", type="skill",
            name="legacy-item", description="x", category=None,
            version="2.0.0", file_size=10, visibility_status="approved",
        )
        subs = StoreSubmissionsRepository(conn)
        v1 = subs.create(
            submitter_id="author", submitter_email="author@x.com", type="skill",
            name="legacy-item", version="1.0.0", status="approved", entity_id=eid,
        )
        v3 = subs.create(
            submitter_id="author", submitter_email="author@x.com", type="skill",
            name="legacy-item", version="3.0.0", status="blocked_llm", entity_id=eid,
            file_size=42, bundle_sha256="deadbeef" * 8,
        )
        # v3 never got a version_history entry — the pre-v37 shape this
        # branch has to handle. version_no stays at the v1-only history.
        conn.execute(
            "UPDATE store_entities SET version_no = 2, version_history = ? WHERE id = ?",
            [json.dumps([{"n": 1, "submission_id": v1}]), eid],
        )
        conn.execute(
            "UPDATE store_submissions SET created_at = ? WHERE id = ?",
            [datetime.now(timezone.utc) - timedelta(days=90), v3],
        )
        installs = UserStoreInstallsRepository(conn)
        installs.install("holder0", eid)

        result = purge_blocked_bundles(
            ttl_days=30,
            store_dir_resolver=lambda: store_root,
        )

        assert result["purged"] == 0
        assert v3 in result["retained_ids"]
        assert result["items_spared"] == 1

        row = subs.get(v3)
        assert row["bundle_purged_at"] is None, "retained bytes must not be stamped purged"
        assert row["entity_id"] == eid
        # Nothing was removed — the alternative was guessing a directory.
        assert (store_root / eid / "versions" / "v3" / "plugin" / "SKILL.md").exists()
        assert StoreEntitiesRepository(conn).get(eid) is not None

    def test_rmtree_failure_is_retained_not_purged(self, conn, tmp_path, monkeypatch):
        """A filesystem error removing the bundle must not be reported as a
        successful purge — the next sweep needs another chance at it.
        """
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.store_guardrails import purge as purge_module

        store_root = tmp_path / "store"
        sub_id, eid = _seed_with_bundle(
            conn, store_root, "spammer2", "broken-rmtree",
            status="blocked_llm", days_old=45,
        )

        def _boom(path, *args, **kwargs):
            raise OSError("permission denied")

        monkeypatch.setattr(purge_module.shutil, "rmtree", _boom)

        result = purge_module.purge_blocked_bundles(
            ttl_days=30,
            store_dir_resolver=lambda: store_root,
        )

        assert result["purged"] == 0
        assert sub_id in result["retained_ids"]

        from src.repositories.store_submissions import StoreSubmissionsRepository

        row = StoreSubmissionsRepository(conn).get(sub_id)
        assert row["bundle_purged_at"] is None, "a failed rmtree must not be stamped purged"
        assert row["entity_id"] == eid, "entity_id must not be nulled when nothing was removed"
        assert StoreEntitiesRepository(conn).get(eid) is not None, (
            "the entity row must survive a failed directory removal"
        )
        assert (store_root / eid).exists()

    def test_entity_delete_failure_after_directory_removed_is_retained_not_purged(
        self, conn, tmp_path
    ):
        """The directory can be gone while the entity row delete itself
        fails (a lock, a constraint, a transient backend error). Reporting
        that as a successful purge would stamp bundle_purged_at, which
        ``find_purge_candidates`` filters out — so the bundle-less entity
        row would never get another delete attempt from any later sweep.
        """
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository
        from src.store_guardrails.purge import purge_blocked_bundles

        store_root = tmp_path / "store"
        sub_id, eid = _seed_with_bundle(
            conn, store_root, "spammer3", "broken-entity-delete",
            status="blocked_llm", days_old=45,
        )

        ents_repo = StoreEntitiesRepository(conn)
        real_delete = ents_repo.delete

        def _boom(entity_id):
            raise RuntimeError("simulated delete failure")

        ents_repo.delete = _boom  # type: ignore[method-assign]

        result = purge_blocked_bundles(
            ttl_days=30,
            store_dir_resolver=lambda: store_root,
            ents_repo=ents_repo,
        )

        assert result["purged"] == 0
        assert sub_id in result["retained_ids"]

        row = StoreSubmissionsRepository(conn).get(sub_id)
        assert row["bundle_purged_at"] is None, (
            "a failed entity delete must not be stamped purged"
        )
        assert row["entity_id"] == eid, "entity_id must not be nulled when the row survives"

        ents_repo.delete = real_delete  # type: ignore[method-assign]
        assert ents_repo.get(eid) is not None, (
            "the entity row must still exist — the delete never actually happened"
        )
        # The directory itself IS gone — _rmtree already succeeded before
        # the entity delete raised, and a retried _rmtree against an
        # already-removed path is a harmless no-op on the next sweep.
        assert not (store_root / eid / "plugin").exists()


class TestRetentionDocMatchesCode:
    """`docs/STORE_GUARDRAILS.md`'s "Retention model" section must state the
    exact same status set as `TERMINAL_BLOCKED_STATUSES`.

    Regression: the doc kept saying the TTL job purges
    `{blocked_inline, blocked_llm, review_error}` after `review_error` was
    removed from the code's set (see `test_skips_review_error` above) — an
    operator reading the page would expect bytes to disappear that are now
    deliberately retained.
    """

    def test_doc_status_set_matches_terminal_blocked_statuses(self):
        import re
        from pathlib import Path

        from src.store_guardrails.purge import TERMINAL_BLOCKED_STATUSES

        doc = Path("docs/STORE_GUARDRAILS.md").read_text(encoding="utf-8")
        m = re.search(r"still in `\{([^}]+)\}`", doc)
        assert m, "expected a `` `still in {...}` `` status set in the Retention model section"
        doc_statuses = {s.strip().strip("`") for s in m.group(1).split(",")}
        assert doc_statuses == set(TERMINAL_BLOCKED_STATUSES), (
            "docs/STORE_GUARDRAILS.md's Retention model section has drifted from "
            f"TERMINAL_BLOCKED_STATUSES: doc says {doc_statuses!r}, code says "
            f"{set(TERMINAL_BLOCKED_STATUSES)!r}"
        )


# ---------------------------------------------------------------------------
# TCRD-276 — the unattended job reports what it spared
# ---------------------------------------------------------------------------


class TestTheAuditRowNamesWhatWasSpared:
    """`store-blocked-purge` runs at 04:00 with nobody watching.

    Sparing a live item is the whole point of the TCRD-276 change to this
    sweep, and the count was already returned — `purge_blocked_bundles`'
    docstring says `items_spared` exists "so the admin endpoint can emit a
    sensible audit row". The row dropped it, so the one destructive job that
    fires unattended reported nothing about the case it was fixed for, and
    an admin had to read server logs to confirm the fix was working.

    Mirrors TestRunAuditPruneEndpoint::test_writes_its_own_audit_row for the
    sibling scheduler job.
    """

    def _row_params(self):
        import json

        from src.db import get_system_db

        conn = get_system_db()
        row = conn.execute(
            "SELECT params FROM audit_log WHERE action = 'run_blocked_purge' "
            "ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
        conn.close()
        assert row is not None, "the job must write its own audit row"
        return json.loads(row[0]) if isinstance(row[0], str) else row[0]

    def test_the_row_carries_items_spared(self, seeded_app, admin_user):
        c = seeded_app["client"]
        resp = c.post("/api/admin/run-blocked-purge", headers=admin_user)
        assert resp.status_code == 200, resp.text

        params = self._row_params()
        assert "items_spared" in params, (
            "an admin reading /admin/activity must be able to see that the "
            "sweep left a live item standing"
        )
        assert params["items_spared"] == resp.json()["details"].get("items_spared", 0), (
            "the audit row must agree with what the sweep actually did"
        )

    def test_the_row_still_carries_what_it_always_did(self, seeded_app, admin_user):
        """Additive: the existing keys are what /admin/activity already reads."""
        c = seeded_app["client"]
        resp = c.post("/api/admin/run-blocked-purge", headers=admin_user)
        assert resp.status_code == 200, resp.text

        params = self._row_params()
        for key in ("ttl_days", "purged", "skipped"):
            assert key in params, f"{key} went missing from the audit row"


class TestWholeItemSweepCleansLikeTheAdminPath:
    """The sweep's whole-item removal goes through the same record cleanup as
    the admin hard delete (src/store_purge.py), and a group grant is a
    dependency the sweep must respect (TCRD-276, surfaced in review)."""

    def test_grant_only_item_is_spared(self, conn, tmp_path):
        from src.db import SYSTEM_EVERYONE_GROUP
        from src.repositories import resource_grants_repo, user_groups_repo
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.store_guardrails.purge import purge_blocked_bundles

        store_root = tmp_path / "store"
        sub_id, eid = _seed_with_bundle(
            conn, store_root, "spammer4", "granted-not-installed",
            status="blocked_llm", days_old=45,
        )
        everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
        resource_grants_repo().create(everyone["id"], "store_entity", eid)

        result = purge_blocked_bundles(ttl_days=30, store_dir_resolver=lambda: store_root)

        assert result["items_spared"] == 1
        assert StoreEntitiesRepository(conn).get(eid) is not None, "a granted item was removed"
        assert (store_root / eid / "plugin").exists(), "the live bundle must survive"

    def test_whole_item_purge_removes_votes_and_lint_findings(self, conn, tmp_path):
        from src.repositories.store_entities import StoreEntitiesRepository
        from src.repositories.store_entity_votes import StoreEntityVotesRepository
        from src.repositories.store_lint import StoreLintRepository
        from src.repositories.store_submissions import StoreSubmissionsRepository
        from src.store_guardrails.purge import purge_blocked_bundles

        store_root = tmp_path / "store"
        sub_id, eid = _seed_with_bundle(
            conn, store_root, "spammer5", "voted-on-spam",
            status="blocked_llm", days_old=45,
        )
        StoreEntityVotesRepository(conn).vote(eid, "spammer5", 1)
        lint = StoreLintRepository(conn)
        lint.replace_findings(
            eid, lint.start_run("test"),
            [{"rule_id": "r1", "severity": "warn", "message": "m"}], "h",
        )
        assert StoreEntityVotesRepository(conn).get_aggregate(eid)["up"] == 1
        assert lint.latest_findings(eid)

        result = purge_blocked_bundles(ttl_days=30, store_dir_resolver=lambda: store_root)

        assert result["purged"] == 1
        assert StoreEntitiesRepository(conn).get(eid) is None
        assert StoreEntityVotesRepository(conn).get_aggregate(eid)["up"] == 0, "votes orphaned"
        assert StoreLintRepository(conn).latest_findings(eid) == [], "lint findings orphaned"
        row = StoreSubmissionsRepository(conn).get(sub_id)
        assert row["status"] == "blocked_llm", "the sweep keeps the candidate's verdict, it does not tombstone it"
        assert row["bundle_purged_at"] is not None



def test_the_sweep_hands_the_record_cleanup_every_repo_it_resolved():
    """Partial injection is the footgun: the sweep used to pass three repos
    into ``purge_entity_records`` and leave votes, lint and grants to the
    factory. A caller holding its own repos (a test on a tmp database, an
    admin path on one connection) would then clean half the records
    somewhere else than the entity. Whatever the sweep resolves, it hands
    over — asserted on the call itself, since production resolves every repo
    the same way and cannot show the difference."""
    from unittest.mock import patch

    import src.store_guardrails.purge as purge_mod

    sentinels = {name: object() for name in ("subs", "ents", "installs", "votes", "lint", "grants")}

    class _Subs:
        def find_purge_candidates(self, **_):
            return [("sub-1", "entity-1")]

        def mark_bundle_purged(self, *a, **k):
            return None

    subs = _Subs()
    seen: dict = {}

    def _fake_purge(entity_id, **kwargs):
        seen.update(kwargs)
        seen["entity_id"] = entity_id
        return {"installs_removed": 0, "submissions_tombstoned": 0, "votes_removed": 0}

    with (
        patch.object(purge_mod, "safe_to_remove_whole_item", return_value=True),
        patch.object(purge_mod, "_rmtree", return_value=True),
        patch.object(purge_mod, "purge_entity_records", _fake_purge),
    ):
        purge_mod.purge_blocked_bundles(
            ttl_days=1,
            store_dir_resolver=lambda: Path("/nonexistent"),
            subs_repo=subs,
            ents_repo=sentinels["ents"],
            installs_repo=sentinels["installs"],
            votes_repo=sentinels["votes"],
            lint_repo=sentinels["lint"],
            grants_repo=sentinels["grants"],
        )

    assert seen.get("entity_id") == "entity-1", seen
    for name in ("ents", "installs", "votes", "lint", "grants"):
        assert seen.get(f"{name}_repo") is sentinels[name], (
            f"{name}_repo was not handed to purge_entity_records — it would fall back to the factory"
        )
    assert seen.get("subs_repo") is subs
