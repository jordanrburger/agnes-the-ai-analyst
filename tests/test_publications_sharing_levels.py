"""``levels`` on ``PUT /api/sharing/publication/{id}`` obey the same group
containment as ``group_ids`` (review NB-1)."""

from __future__ import annotations

import pytest

from app.api import sharing


class _Repo:
    def __init__(self):
        self.grants: dict[str, str] = {}

    def grants_for(self, resource_id):
        return [{"group_id": g, "level": lv} for g, lv in self.grants.items()]

    def set_grant(self, resource_id, group_id, level):
        self.grants[group_id] = level

    def remove_grant(self, resource_id, group_id):
        self.grants.pop(group_id, None)


@pytest.fixture
def repo(monkeypatch):
    r = _Repo()
    monkeypatch.setattr("src.repositories.publications_repo", lambda: r)
    monkeypatch.setattr(sharing, "shareable_group_ids", lambda actor_id, *, is_admin=False: {"g-mine"})
    return r


def test_level_for_a_group_outside_the_shareable_set_is_refused(repo):
    with pytest.raises(ValueError, match="group_not_shareable"):
        sharing._apply_publication_levels("p1", {"g-foreign": "manage"}, actor_id="u1", is_admin=False)
    assert repo.grants == {}


def test_level_for_a_shareable_group_is_written(repo):
    out = sharing._apply_publication_levels("p1", {"g-mine": "contribute"}, actor_id="u1", is_admin=False)
    assert out == {"g-mine": "contribute"}


def test_invalid_level_is_refused(repo):
    with pytest.raises(ValueError, match="invalid_level"):
        sharing._apply_publication_levels("p1", {"g-mine": "owner"}, actor_id="u1", is_admin=False)
