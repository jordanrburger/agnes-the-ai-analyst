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
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups: False)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: None)
    monkeypatch.setattr(access, "_level_for_user", lambda pid, uid: None)
    assert access.effective_level({"id": "owner"}, _pub()) == "owner"
    assert access.effective_level({"id": "x", "is_admin": True}, _pub()) == "admin"
    assert access.effective_level({"id": "x"}, _pub()) is None
    assert access.effective_level({"id": "x"}, _pub(instance_audience="everyone")) == "read"


def test_grant_levels_dominate_read(monkeypatch):
    monkeypatch.setattr(access, "_group_ids", lambda uid: ["g1"])
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups: True)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: "manage")
    monkeypatch.setattr(access, "_level_for_user", lambda pid, uid: None)
    assert access.effective_level({"id": "x"}, _pub()) == "manage"


def test_direct_read_grant_opens(monkeypatch):
    monkeypatch.setattr(access, "_group_ids", lambda uid: [])
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups: False)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: None)
    monkeypatch.setattr(access, "_level_for_user", lambda pid, uid: "read")
    assert access.effective_level({"id": "x"}, _pub()) == "read"


def test_direct_manage_beats_group_read(monkeypatch):
    monkeypatch.setattr(access, "_group_ids", lambda uid: ["g1"])
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups: True)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: None)
    monkeypatch.setattr(access, "_level_for_user", lambda pid, uid: "manage")
    assert access.effective_level({"id": "x"}, _pub()) == "manage"


def test_group_manage_beats_direct_read(monkeypatch):
    monkeypatch.setattr(access, "_group_ids", lambda uid: ["g1"])
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups: False)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: "manage")
    monkeypatch.setattr(access, "_level_for_user", lambda pid, uid: "read")
    assert access.effective_level({"id": "x"}, _pub()) == "manage"


def test_group_manage_skips_the_direct_grant_query(monkeypatch):
    """A group grant already at the ceiling (``manage``) short-circuits — no
    direct-grant lookup needed since it could never beat ``manage``."""
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(access, "_group_ids", lambda uid: ["g1"])
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups: False)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: "manage")

    def _spy(pid, uid):
        calls.append((pid, uid))
        return "manage"

    monkeypatch.setattr(access, "_level_for_user", _spy)
    assert access.effective_level({"id": "x"}, _pub()) == "manage"
    assert calls == []


def test_removed_direct_grant_revokes(monkeypatch):
    monkeypatch.setattr(access, "_group_ids", lambda uid: [])
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups: False)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: None)
    monkeypatch.setattr(access, "_level_for_user", lambda pid, uid: None)
    assert access.effective_level({"id": "x"}, _pub()) is None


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
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups: False)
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
