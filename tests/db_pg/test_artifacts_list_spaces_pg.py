from __future__ import annotations

import pytest

from tests.db_pg.test_artifacts_list_facets_pg import _art, _facets, _list, repos  # noqa: F401


@pytest.fixture
def spaces_world(repos):  # noqa: F811
    repo, _tags = repos
    from src.repositories.artifact_spaces_pg import ArtifactSpacesPgRepository

    spaces = ArtifactSpacesPgRepository(repo.engine)
    handbook = _art(repo, "u1", "Finance handbook")
    policies = _art(repo, "u1", "Team policies")
    travel = _art(repo, "u1", "Travel rules")
    expenses = _art(repo, "u2", "Expense policy")
    loose = _art(repo, "u2", "Loose note")
    spaces.enable(handbook["id"], "u1")
    spaces.enable(policies["id"], "u1")
    for member in (travel, expenses, policies):
        spaces.put_member(handbook["id"], member["id"], position=None, created_by="u1")
    spaces.put_member(policies["id"], travel["id"], position=None, created_by="u1")
    ids = {"handbook": handbook, "policies": policies, "travel": travel, "expenses": expenses, "loose": loose}
    return repo, spaces, {key: row["id"] for key, row in ids.items()}


def _ids(rows):
    return {row["id"] for row in rows}


def test_space_filter_keeps_only_that_spaces_documents(spaces_world):
    repo, _spaces, ids = spaces_world
    rows, total = _list(repo, space=ids["handbook"])
    assert _ids(rows) == {ids["travel"], ids["expenses"], ids["policies"]}
    assert total == 3
    rows, _ = _list(repo, space=ids["policies"])
    assert _ids(rows) == {ids["travel"]}


def test_is_space_keeps_or_drops_spaces(spaces_world):
    repo, _spaces, ids = spaces_world
    rows, _ = _list(repo, is_space=True)
    assert _ids(rows) == {ids["handbook"], ids["policies"]}
    rows, _ = _list(repo, is_space=False)
    assert ids["handbook"] not in _ids(rows)
    assert ids["loose"] in _ids(rows)


def test_spaces_first_orders_visible_spaces_before_paging(spaces_world):
    repo, spaces, ids = spaces_world
    hidden = _art(repo, "u2", "Private space", audience="shared")
    spaces.enable(hidden["id"], "u2")

    for offset, expected in enumerate(("policies", "handbook", "loose")):
        rows, total = repo.list_view(
            "u1", group_ids=[], include_everyone=True, sort="spaces_first", limit=1, offset=offset
        )
        assert [row["id"] for row in rows] == [ids[expected]]
        assert total == 5


def test_facets_count_the_same_rows_as_the_space_filter(spaces_world):
    repo, _spaces, ids = spaces_world
    facets = _facets(repo, space=ids["handbook"])
    assert facets["total"] == 3


def test_summaries_name_spaces_counts_and_memberships(spaces_world):
    _repo, spaces, ids = spaces_world
    summary = spaces.list_summaries(list(ids.values()))
    assert summary["spaces"] == {ids["handbook"], ids["policies"]}
    assert {k: len(v) for k, v in summary["counts"].items()} == {ids["handbook"]: 3, ids["policies"]: 1}
    assert sorted(summary["memberships"][ids["travel"]]) == sorted([ids["handbook"], ids["policies"]])
    assert ids["loose"] not in summary["memberships"]
    assert spaces.list_summaries([]) == {"spaces": set(), "counts": {}, "memberships": {}}


def test_space_counts_ignore_the_space_filter_but_keep_the_others(spaces_world):
    repo, _spaces, ids = spaces_world
    counts = {row["space"]: row["count"] for row in _facets(repo, space=ids["policies"])["spaces"]}
    assert counts == {ids["handbook"]: 3, ids["policies"]: 1}
    counts = {row["space"]: row["count"] for row in _facets(repo, q="Travel")["spaces"]}
    assert counts == {ids["handbook"]: 1, ids["policies"]: 1}
