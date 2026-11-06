from __future__ import annotations

import pytest

from scripts.ci.migration_reparent_notice import Posted, decide, notice
from scripts.dev.renumber_migration import Revision


def _chain(*pairs: tuple[str, str | None], body: str = "same") -> dict[str, Revision]:
    return {rid: Revision(rid, (parent,) if parent else (), f"{rid}.py", body) for rid, parent in pairs}


BASE = _chain(("0001_base", None), ("0002_tables", "0001_base"))
MAIN = {**BASE, **_chain(("0003_theirs", "0002_tables"))}


@pytest.mark.parametrize(
    ("own_id", "expected"),
    [
        ("0003_mine", "`0003_mine` on `0002_tables` → `0004_mine` on `0003_theirs`"),
        ("0003_theirs", "A person has to decide"),
    ],
)
def test_a_pr_left_on_an_old_parent_gets_the_plan_or_a_person(own_id, expected):
    branch = {**BASE, **_chain((own_id, "0002_tables"), body="mine")}

    text = notice(MAIN, branch, frozenset(), 42, frozenset({f"{own_id}.py"}))

    assert text is not None
    assert expected in text


def test_a_pr_already_on_mains_head_or_without_a_revision_gets_nothing():
    on_head = {**MAIN, **_chain(("0004_mine", "0003_theirs"), body="mine")}

    assert notice(MAIN, on_head, frozenset(), 42, frozenset({"0004_mine.py"})) is None
    assert notice(MAIN, dict(MAIN), frozenset(), 42, frozenset()) is None


def test_a_revision_main_rewrote_after_the_pr_branched_is_not_the_prs_collision():
    inherited = _chain(("0002_tables", "0001_old"), body="before the lift")
    pr_without_a_revision = {**BASE, **inherited}
    pr_with_its_own = {**pr_without_a_revision, **_chain(("0003_mine", "0002_tables"), body="mine")}

    assert notice(MAIN, pr_without_a_revision, frozenset(), 42, frozenset()) is None
    planned = notice(MAIN, pr_with_its_own, frozenset(), 42, frozenset({"0003_mine.py"}))
    assert planned is not None
    assert "`0003_mine` on `0002_tables` → `0004_mine` on `0003_theirs`" in planned
    reused = notice(MAIN, pr_without_a_revision, frozenset(), 42, frozenset({"0002_tables.py"}))
    assert reused is not None
    assert "A person has to decide" in reused


@pytest.mark.parametrize(
    ("posted", "action"),
    [
        (None, "post"),
        (Posted(1, "0003_theirs", "abc"), "skip"),
        (Posted(1, "0002_tables", "abc"), "edit"),
        (Posted(1, "0002_tables", "old"), "post"),
    ],
)
def test_one_notice_per_push_is_edited_until_the_author_pushes(posted, action):
    assert decide(posted, "0003_theirs", "abc") == action


@pytest.mark.parametrize(
    ("posted", "action"), [(None, "skip"), (Posted(1, "0002_tables", "old"), "edit"), (Posted(1, "resolved", "abc"), "skip")]
)
def test_a_fixed_pr_marks_its_notice_resolved_once(posted, action):
    assert decide(posted, "resolved", "abc") == action
