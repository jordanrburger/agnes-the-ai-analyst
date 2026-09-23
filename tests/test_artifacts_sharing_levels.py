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


# -- the level vocabulary a caller may send (demo-kit finding) --------------


def test_the_documented_level_names_are_accepted_case_insensitively():
    finer, read_groups = sharing._normalize_publication_levels(
        {"g-a": "read", "g-b": "Contribute", "g-c": "MANAGE", "g-d": " Read "}
    )
    assert finer == {"g-b": "contribute", "g-c": "manage"}
    assert read_groups == ["g-a", "g-d"]


@pytest.mark.parametrize("level", ["owner", "admin", "write", ""])
def test_an_unknown_level_is_a_422_not_a_403(level):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as caught:
        sharing._normalize_publication_levels({"g-a": level})
    assert caught.value.status_code == 422
    assert caught.value.detail["error"] == "invalid_level"
    assert caught.value.detail["allowed"] == ["read", "contribute", "manage", "reader", "commenter", "editor"]


def test_the_role_names_are_aliases_of_the_stored_levels():
    """Reader / Commenter / Editor, any case, map onto read / contribute /
    manage — the stored values never changed."""
    finer, read_groups = sharing._normalize_publication_levels(
        {"g-a": "Reader", "g-b": "commenter", "g-c": " EDITOR ", "g-d": "manage"}
    )
    assert finer == {"g-b": "contribute", "g-c": "manage", "g-d": "manage"}
    assert read_groups == ["g-a"]


# -- levels the caller may not share with survive the owner's save ----------


def test_saving_keeps_an_admin_given_level_on_a_group_the_owner_is_not_in(repo):
    """PO bug: an admin gave group g-foreign Manage; the owner (not a member,
    so the group is outside their shareable set) saves their own groups —
    the page leaves the foreign row out of the payload, and the reconcile
    used to clear its level, dropping the group back to Read."""
    repo.grants = {"g-foreign": "manage", "g-mine": "contribute"}
    out = sharing._apply_publication_levels("p1", {"g-mine": "manage"}, actor_id="u1", is_admin=False)
    assert out == {"g-foreign": "manage", "g-mine": "manage"}


def test_the_owner_can_still_lower_their_own_group_to_read(repo):
    repo.grants = {"g-foreign": "contribute", "g-mine": "manage"}
    out = sharing._apply_publication_levels("p1", {}, actor_id="u1", is_admin=False)
    assert out == {"g-foreign": "contribute"}
