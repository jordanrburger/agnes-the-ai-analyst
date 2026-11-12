from __future__ import annotations

import pytest
from alembic import command
from alembic.script import ScriptDirectory

from scripts.ops import alembic_downgrade as helper
from tests.db_pg.snapshot import snapshot_schema
from tests.db_pg.test_alembic_roundtrip import _alembic_config

DEPTH = 6


def test_merge_graph_reverts_one_leaf_at_a_time():
    graph = {
        "x": frozenset(),
        "a": frozenset({"x"}),
        "b": frozenset({"x"}),
        "c": frozenset({"a", "b"}),
        "d": frozenset({"x", "a"}),
    }
    applied = helper.closure(graph, ["c", "d"])
    steps = helper.plan_steps(graph, applied, {"x", "a"})
    assert set(steps) == {"b", "c", "d"}
    assert steps.index("c") < steps.index("b")
    assert helper.plan_steps(graph, applied, applied) == []


def test_dependency_edges_and_unknown_revisions_are_respected():
    graph = {"x": frozenset(), "a": frozenset({"x"}), "b": frozenset({"x", "a"})}
    assert helper.plan_steps(graph, {"x", "a", "b"}, {"x"}) == ["b", "a"]
    with pytest.raises(helper.DowngradeError):
        helper.closure(graph, ["ghost"])
    with pytest.raises(helper.DowngradeError):
        helper.closure({"a": frozenset({"missing"})}, ["a"])


def test_target_revision_missing_from_database_is_refused():
    helper.require_target_applied({"base"}, {"base", "left"})
    with pytest.raises(helper.DowngradeError, match="right"):
        helper.require_target_applied({"base", "right"}, {"base", "left"})


def test_static_parser_matches_alembic_graph():
    cfg = _alembic_config("postgresql://unused/unused")
    script = ScriptDirectory.from_config(cfg)
    parsed = {}
    for path in (helper.REPO_ROOT / helper.VERSIONS_DIR).glob("*.py"):
        entry = helper.parse_revision_source(path.read_text())
        if entry is not None:
            parsed[entry[0]] = entry[1]
    assert parsed == helper.local_graph(script)


@pytest.mark.timeout(600)
def test_downgrade_to_earlier_set_matches_straight_upgrade(pg_engine):
    from tests.db_pg.conftest import drop_public

    cfg = _alembic_config(str(pg_engine.url))
    script = ScriptDirectory.from_config(cfg)
    graph = helper.local_graph(script)
    applied = helper.closure(graph, helper.graph_heads(graph))
    remaining = set(applied)
    for _ in range(DEPTH):
        remaining.discard(helper.next_revert(graph, remaining, set()))
    target_revs = sorted(helper.graph_heads({rev: graph[rev] for rev in remaining}))
    expected = len(applied - helper.closure(graph, target_revs))

    command.upgrade(cfg, "heads")
    url = pg_engine.url.render_as_string(hide_password=False)
    assert len(helper.downgrade(url, None, target_revs, dry_run=True)) == expected
    steps = helper.downgrade(url, None, target_revs, dry_run=False)
    assert len(steps) == expected
    downgraded = snapshot_schema(pg_engine)

    drop_public(pg_engine)
    for rev in target_revs:
        command.upgrade(cfg, rev)
    assert snapshot_schema(pg_engine) == downgraded
