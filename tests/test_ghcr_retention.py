from __future__ import annotations

from datetime import UTC, datetime, timedelta

from scripts.ci.ghcr_retention import Policy, Version, plan

NOW = datetime(2026, 11, 11, tzinfo=UTC)
POLICY = Policy(
    cutoff=NOW - timedelta(days=7), protected_tags=frozenset({"stable", "daily"}), protected_prefixes=("deprecated-",)
)


def version(id: int, days_old: int, *tags: str) -> Version:
    return Version(id=id, digest=f"sha256:{id:064x}", created_at=NOW - timedelta(days=days_old), tags=tags)


def test_old_builds_go_and_everything_a_kept_index_needs_stays():
    rolled_back_stable = version(1, 40, "stable", "stable-2026.10.1")
    its_child = version(2, 40)
    deprecated = version(3, 30, "deprecated-2026.10.2", "stable-2026.10.2")
    old_branch_build = version(4, 9, "dev-2026.11.5", "sha-abc")
    old_build_child = version(5, 9)
    orphan = version(6, 20)
    fresh_build = version(7, 1, "dev-2026.11.99")
    fresh_child = version(8, 1)
    reused_old_child = version(9, 15)
    tagged_child_of_kept = version(10, 30, "sha-def")
    untagged_nested_index = version(11, 20)
    its_old_leaf = version(12, 20)
    fresh_untagged_index = version(13, 2)
    reused_by_fresh_untagged = version(14, 12)
    children = {
        rolled_back_stable.digest: {its_child.digest},
        fresh_build.digest: {fresh_child.digest, reused_old_child.digest, tagged_child_of_kept.digest},
        tagged_child_of_kept.digest: set(),
        deprecated.digest: {untagged_nested_index.digest},
        untagged_nested_index.digest: {its_old_leaf.digest},
        fresh_untagged_index.digest: {reused_by_fresh_untagged.digest},
    }

    result = plan(
        [
            rolled_back_stable,
            its_child,
            deprecated,
            old_branch_build,
            old_build_child,
            orphan,
            fresh_build,
            fresh_child,
            reused_old_child,
            tagged_child_of_kept,
            untagged_nested_index,
            its_old_leaf,
            fresh_untagged_index,
            reused_by_fresh_untagged,
        ],
        POLICY,
        lambda versions: {v.digest: children.get(v.digest, set()) for v in versions},
    )

    assert {v.id for v in result.kept} == {1, 3, 7, 10}
    assert [v.id for v in result.delete_tagged] == [4]
    assert [v.id for v in result.delete_untagged] == [5, 6]
