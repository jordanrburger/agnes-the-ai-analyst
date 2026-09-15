from app.publications import access


def _pub(**kw):
    base = {
        "id": "p1",
        "owner_user_id": "owner",
        "visibility": "instance",
        "instance_audience": "shared",
        "accept_versions_mode": "off",
        "comments_mode": "anyone",
        "status": "draft",
    }
    base.update(kw)
    return base


def test_owner_and_admin_levels(monkeypatch):
    monkeypatch.setattr(access, "_group_ids", lambda uid: [])
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups: False)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: None)
    assert access.effective_level({"id": "owner"}, _pub()) == "owner"
    assert access.effective_level({"id": "x", "is_admin": True}, _pub()) == "admin"
    assert access.effective_level({"id": "x"}, _pub()) is None
    assert access.effective_level({"id": "x"}, _pub(instance_audience="everyone")) == "read"


def test_grant_levels_dominate_read(monkeypatch):
    monkeypatch.setattr(access, "_group_ids", lambda uid: ["g1"])
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups: True)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: "manage")
    assert access.effective_level({"id": "x"}, _pub()) == "manage"


def test_submit_and_comment_matrix():
    assert access.may_submit_version("owner", _pub()) == "live"
    assert access.may_submit_version("manage", _pub()) == "live"
    assert access.may_submit_version("read", _pub(accept_versions_mode="anyone")) == "proposed"
    assert access.may_submit_version("read", _pub(accept_versions_mode="shared")) is None
    assert access.may_submit_version("contribute", _pub(accept_versions_mode="shared")) == "proposed"
    assert access.may_submit_version("contribute", _pub(accept_versions_mode="off")) is None
    assert access.may_comment("read", _pub(comments_mode="shared"), is_guest=False) is False
    assert access.may_comment(None, _pub(comments_mode="off"), is_guest=True) is True
