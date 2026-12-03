from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = REPO_ROOT / "migrations" / "shipped"
MANIFEST_README = "README"
LAST_NUMBERED_ON_MAIN = 731
NUMBERED_STILL_IN_REVIEW = frozenset(
    {"0732_agent_flag_details", "0732_brain_test_real_rows", "0732_package_access_proposals"}
)
SHIPPED_REDUNDANT_PARENTS = ["0211_wallet_scan_failure"]


def _script_directory():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    return ScriptDirectory.from_config(cfg)


def _manifest_ids() -> list[str]:
    return sorted(p.name for p in MANIFEST_PATH.iterdir() if p.name != MANIFEST_README)


def _chain_ids(script) -> set[str]:
    """Every revision id in the live migration chain (base..heads)."""
    return {r.revision for r in script.walk_revisions("base", "heads")}


def _unresolvable_manifest_ids(script, manifest_ids: list[str]) -> list[str]:
    """Manifest ids that ``ScriptDirectory.get_revision`` cannot resolve."""
    unresolvable = []
    for rev_id in manifest_ids:
        try:
            script.get_revision(rev_id)
        except Exception:
            unresolvable.append(rev_id)
    return unresolvable


def _chain_ids_missing_from_manifest(script, manifest_ids: list[str]) -> list[str]:
    """Chain ids that the manifest has not (yet) recorded."""
    return sorted(_chain_ids(script) - set(manifest_ids))


# ---------------------------------------------------------------------------
# (a) + (b): the two directions of the ratchet, run for real against the
# live manifest and migration chain.
# ---------------------------------------------------------------------------


def _resolves(script, revision_id: str) -> bool:
    """Whether `ScriptDirectory` still knows this id — the same question the
    ratchet above asks, reused so the two cannot drift."""
    try:
        return script.get_revision(revision_id) is not None
    except Exception:
        return False


def test_every_manifest_id_still_resolves_in_the_live_chain():
    """A renumbered or deleted shipped id must fail loudly, not silently."""
    script = _script_directory()
    manifest_ids = _manifest_ids()

    unresolvable = _unresolvable_manifest_ids(script, manifest_ids)

    assert not unresolvable, (
        "revision ids are immutable once shipped; renumbering strands every "
        "database that applied the old id (issue #2086); insert new "
        "revisions at the head instead. The following id(s) recorded in "
        f"{MANIFEST_PATH.relative_to(REPO_ROOT)} no longer resolve via "
        f"ScriptDirectory.get_revision(): {unresolvable}"
    )


def test_every_chain_id_is_recorded_in_the_manifest():
    """A new migration must append its id to the manifest before this
    passes — the message says exactly what to add."""
    script = _script_directory()
    manifest_ids = _manifest_ids()

    missing = _chain_ids_missing_from_manifest(script, manifest_ids)

    assert not missing, (
        "new Alembic revision(s) are missing from the append-only ratchet "
        f"manifest. Create an empty marker file "
        f"for each of the following in {MANIFEST_PATH.relative_to(REPO_ROOT)}/ (never renumber or reuse "
        f"an id that already shipped elsewhere):\n" + "\n".join(missing)
    )


def test_migration_chain_has_a_single_root():
    script = _script_directory()

    assert script.get_bases() == ["0001_baseline"], script.get_bases()


def _redundant_parents(graph) -> list[str]:
    from scripts.ops.alembic_downgrade import closure

    return sorted(
        revision
        for revision, parents in graph.items()
        if len(parents) > 1 and any(parent in closure(graph, parents - {parent}) for parent in parents)
    )


def test_no_revision_names_a_parent_that_another_parent_already_includes():
    from scripts.ops.alembic_downgrade import local_graph

    assert _redundant_parents({"a": frozenset(), "b": frozenset("a"), "c": frozenset("ab")}) == ["c"]
    assert _redundant_parents(local_graph(_script_directory())) == SHIPPED_REDUNDANT_PARENTS, (
        "down_revision must not list a revision that another listed parent descends from: drop the older one"
    )


def test_no_revision_uses_depends_on():
    script = _script_directory()

    assert [r.revision for r in script.walk_revisions("base", "heads") if r.dependencies] == []


def test_a_new_revision_has_a_dated_id():
    def allowed(revision: str) -> bool:
        numbered = re.match(r"(\d{4})_", revision)
        if numbered:
            return int(numbered[1]) <= LAST_NUMBERED_ON_MAIN or revision in NUMBERED_STILL_IN_REVIEW
        return re.match(r"\d{6}_", revision) is not None

    offenders = sorted(r for r in _chain_ids(_script_directory()) if not allowed(r))

    assert not offenders, f"create revisions with scripts/dev/new_migration.py <slug>, not by hand: {offenders}"


@pytest.mark.parametrize(
    "heads, down_revision",
    [(["0722_embedding_fill"], '"0722_embedding_fill"'), (["a_rev", "b_rev"], '("a_rev", "b_rev")')],
)
def test_new_migration_descends_from_every_head_it_sees(heads, down_revision):
    from datetime import date

    from scripts.dev.new_migration import render

    revision, text = render("add_thing", date(2026, 12, 2), heads)

    assert revision == "261202_add_thing"
    assert f"down_revision: str | Sequence[str] | None = {down_revision}" in text
    assert f"Revises: {', '.join(heads)}" in text


def test_new_migration_refuses_an_id_longer_than_alembic_version_holds():
    from datetime import date

    from scripts.dev.new_migration import render

    with pytest.raises(ValueError):
        render("x" * 30, date(2026, 12, 2), ["0722_embedding_fill"])


# ---------------------------------------------------------------------------
# Meta-tests: prove the ratchet's own assertions actually fire, using
# fabricated manifests/chains rather than mutating the real ones (which
# would either be a no-op — the real chain has no such gap — or would break
# the real guards above for the rest of the suite).
# ---------------------------------------------------------------------------


def test_ratchet_catches_a_renumbered_or_deleted_shipped_id():
    """A manifest id that no longer resolves must be flagged — using the
    ACTUAL legacy id issue #2086 orphaned, which by construction cannot
    resolve against the current chain (it was renumbered to
    ``0078_facts_ingest_runs``)."""
    script = _script_directory()
    fabricated_manifest = ["0001_baseline", "0077_facts_ingest_runs"]

    unresolvable = _unresolvable_manifest_ids(script, fabricated_manifest)

    assert unresolvable == ["0077_facts_ingest_runs"]


def test_ratchet_catches_a_chain_id_missing_from_the_manifest():
    """Dropping one real id from an otherwise-complete manifest must be
    flagged by name."""
    script = _script_directory()
    real_manifest_ids = _manifest_ids()
    incomplete_manifest = [rev_id for rev_id in real_manifest_ids if rev_id != "0095_memory_detection_runs"]

    missing = _chain_ids_missing_from_manifest(script, incomplete_manifest)

    assert missing == ["0095_memory_detection_runs"]


def test_every_migration_file_declares_a_distinct_revision_id():
    """Alembic only warns when two files declare the same id and keeps one,
    which would silently hide the other from the chain and the markers."""
    script = _script_directory()
    revision_files = [p for p in (REPO_ROOT / "migrations" / "versions").glob("*.py") if p.name != "__init__.py"]

    assert len(revision_files) == len(_chain_ids(script)), (
        "migrations/versions holds more revision files than distinct revision ids in the chain; "
        "two files declare the same revision id"
    )


# ---------------------------------------------------------------------------
# (c) the repair map's own shape. `RENUMBERED_REVISION_REPAIRS` is read by
# `ensure_pg_at_head()`, which runs DDL and re-stamps `alembic_version` at
# BOOT. Nothing checked that the map's ids line up with the chain and the
# manifest, and each way of getting one wrong misfires differently.
# ---------------------------------------------------------------------------


def test_a_repair_key_is_a_revision_the_chain_no_longer_has():
    """The key is the STRANDED id — the string a database is stuck on because
    that id was renumbered away.

    A key that still resolves is not stranded at all, and the boot path would
    then run a repair's DDL and re-stamp `alembic_version` on a database
    sitting at a perfectly good revision. That is the one way to get this map
    wrong that damages a healthy instance rather than failing to help a broken
    one, so it is worth a guard of its own.
    """
    from src.db_pg import RENUMBERED_REVISION_REPAIRS

    script = _script_directory()
    resolvable = sorted(k for k in RENUMBERED_REVISION_REPAIRS if _resolves(script, k))
    assert not resolvable, (
        "these RENUMBERED_REVISION_REPAIRS keys still resolve in the current "
        "chain, so they name revisions no database is stranded on — "
        f"ensure_pg_at_head() would run their DDL against a healthy schema: {resolvable}"
    )
    for key in RENUMBERED_REVISION_REPAIRS:
        assert key not in _manifest_ids(), (
            f"{key!r} is a stranded id and cannot resolve, so listing it in the "
            "manifest would fail the resolve ratchet; it belongs only in the repair map"
        )


def test_a_repair_only_names_revisions_that_still_exist():
    """Everything a repair APPLIES and the id it STAMPS TO must be part of the
    current chain.

    A stamp target that no longer resolves would move a stranded database from
    one unknown id to another — stranding it again, this time with no entry to
    recover it. An `apply` id that no longer resolves fails at boot, inside the
    transaction, on an instance that is already broken.
    """
    from src.db_pg import RENUMBERED_REVISION_REPAIRS

    script = _script_directory()
    missing: dict = {}
    for key, repair in RENUMBERED_REVISION_REPAIRS.items():
        gone = [r for r in (*repair["apply"], repair["stamp"]) if not _resolves(script, r)]
        if gone:
            missing[key] = gone
    assert not missing, (
        "a repair may only reference revisions the current chain still has — "
        f"otherwise it strands the database it was meant to rescue: {missing}"
    )


def test_a_renumbered_repair_file_never_shadows_a_cataloged_repair():
    from src.db_pg import CATALOGED_REVISION_REPAIRS, RENUMBERED_REPAIRS_DIR, load_renumbered_revision_repairs

    shadowed = sorted(set(load_renumbered_revision_repairs(RENUMBERED_REPAIRS_DIR)) & set(CATALOGED_REVISION_REPAIRS))
    assert not shadowed, (
        f"migrations/renumbered/ repeats keys CATALOGED_REVISION_REPAIRS already repairs: {shadowed}; "
        "keep one repair per stranded id"
    )


def test_every_revision_id_fits_the_alembic_version_column():
    script = _script_directory()
    too_long = sorted(rev_id for rev_id in _chain_ids(script) if len(rev_id) > 32)
    assert not too_long, (
        "alembic_version.version_num is varchar(32); an `alembic upgrade` to a longer id fails with "
        f"StringDataRightTruncation on every database. Shorten: {too_long}"
    )
