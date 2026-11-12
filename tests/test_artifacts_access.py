import pytest

from app.artifacts import access


def _pub(**kw):
    base = {
        "id": "p1",
        "owner_user_id": "owner",
        "visibility": "instance",
        "instance_audience": "shared",
        "comments_open": True,
        "comments_visible": True,
        "status": "draft",
    }
    base.update(kw)
    return base


def test_owner_and_admin_levels(monkeypatch):
    monkeypatch.setattr(access, "_group_ids", lambda uid: [])
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups, **kw: False)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: None)
    monkeypatch.setattr(access, "_level_for_user", lambda pid, uid: None)
    assert access.effective_level({"id": "owner"}, _pub()) == "owner"
    assert access.effective_level({"id": "x", "is_admin": True}, _pub()) == "admin"
    assert access.effective_level({"id": "x"}, _pub()) is None
    assert access.effective_level({"id": "x"}, _pub(instance_audience="everyone")) == "read"


@pytest.mark.parametrize(
    ("groups", "read_match", "group_level", "user_level", "expected"),
    [
        pytest.param(["g1"], True, "manage", None, "manage", id="grant_levels_dominate_read"),
        pytest.param([], False, None, "read", "read", id="direct_read_grant_opens"),
        pytest.param(["g1"], True, None, "manage", "manage", id="direct_manage_beats_group_read"),
        pytest.param(["g1"], False, "manage", "read", "manage", id="group_manage_beats_direct_read"),
    ],
)
def test_effective_level_combines_group_and_direct_grants(
    monkeypatch, groups, read_match, group_level, user_level, expected
):
    monkeypatch.setattr(access, "_group_ids", lambda uid: groups)
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, g, **kw: read_match)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, g: group_level)
    monkeypatch.setattr(access, "_level_for_user", lambda pid, uid: user_level)
    assert access.effective_level({"id": "x"}, _pub()) == expected


def test_group_manage_skips_the_direct_grant_query(monkeypatch):
    """A group grant already at the ceiling (``manage``) short-circuits — no
    direct-grant lookup needed since it could never beat ``manage``."""
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(access, "_group_ids", lambda uid: ["g1"])
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups, **kw: False)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: "manage")

    def _spy(pid, uid):
        calls.append((pid, uid))
        return "manage"

    monkeypatch.setattr(access, "_level_for_user", _spy)
    assert access.effective_level({"id": "x"}, _pub()) == "manage"
    assert calls == []


def test_comment_matrix():
    # Commenters and Editors always; Readers only while comments are open.
    for level in ("contribute", "manage", "owner", "admin"):
        assert access.may_comment(level, _pub(comments_open=False)) is True
    assert access.may_comment("read", _pub()) is True
    assert access.may_comment("read", _pub(comments_open=False)) is False
    # No identity, no comment.
    assert access.may_comment(None, _pub()) is False


def test_visibility_matrix():
    assert access.may_see_all_comments("read", _pub()) is True
    assert access.may_see_all_comments(None, _pub()) is True
    assert access.may_see_all_comments("read", _pub(comments_visible=False)) is False
    assert access.may_see_all_comments("contribute", _pub(comments_visible=False)) is False
    assert access.may_see_all_comments("manage", _pub(comments_visible=False)) is True
    assert access.may_see_all_comments("owner", _pub(comments_visible=False)) is True


def test_role_names_are_accepted_as_level_aliases():
    assert access.normalize_level("Reader") == "read"
    assert access.normalize_level(" COMMENTER ") == "contribute"
    assert access.normalize_level("editor") == "manage"
    assert access.normalize_level("manage") == "manage"
    assert access.normalize_level("Read") == "read"
    for bad in ("owner", "admin", "", None, 3, "propose"):
        assert access.normalize_level(bad) is None
    assert access.role_name("contribute") == "Commenter"
    assert access.role_name("manage") == "Editor"
    assert access.role_name("read") == "Reader"


def _no_grants(monkeypatch):
    monkeypatch.setattr(access, "_group_ids", lambda uid: [])
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups, **kw: False)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: None)
    monkeypatch.setattr(access, "_level_for_user", lambda pid, uid: None)


def test_agent_read_level_opens_a_public_link_addressed_by_its_share_id(monkeypatch):
    _no_grants(monkeypatch)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"external_access": "allow"})
    pub = _pub(visibility="public", share_id="shr_cur")
    assert access.effective_level({"id": "x"}, pub) is None
    assert access.agent_read_level({"id": "x"}, pub, "shr_cur") == "read"
    # A grant or ownership is never lowered, whichever identifier.
    assert access.agent_read_level({"id": "owner"}, pub, "p1") == "owner"


def test_agent_read_level_by_internal_id_is_grants_only(monkeypatch):
    """The internal id outlives a link rotation, so it never opens a public
    link — only the CURRENT share id does, as on the reader host."""
    _no_grants(monkeypatch)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"external_access": "allow"})
    pub = _pub(visibility="public", share_id="shr_cur")
    assert access.agent_read_level({"id": "x"}, pub, "p1") is None
    assert access.agent_read_level({"id": "x"}, pub, "shr_old") is None


def test_agent_read_level_keeps_the_narrow_rule_where_the_reader_host_would(monkeypatch):
    _no_grants(monkeypatch)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"external_access": "deny"})
    assert access.agent_read_level({"id": "x"}, _pub(visibility="public", share_id="s"), "s") is None

    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"external_access": "allow"})
    assert access.agent_read_level({"id": "x"}, _pub(visibility="public", share_id="s", password_hash="h"), "s") is None
    assert access.agent_read_level({"id": "x"}, _pub(visibility="public", share_id="s", status="trashed"), "s") is None
    assert access.agent_read_level({"id": "x"}, _pub(visibility="instance", share_id="s"), "s") is None


def test_agent_read_level_never_widens_a_restricted_principal(monkeypatch):
    from app.auth.session_principal import AgentPrincipal

    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"external_access": "allow"})
    principal = AgentPrincipal(
        session_id="s",
        agent_id="a",
        owner_user_id="owner1",
        owner_email="o@test.com",
        intersection={},
    )
    assert access.agent_read_level(principal, _pub(visibility="public", share_id="s"), "s") is None
