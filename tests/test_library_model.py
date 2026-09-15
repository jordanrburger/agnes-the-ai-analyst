"""build_library_model — the rows the Library page and GET /api/library share.

Every test here runs against a user who actually HAS rows: a required data
package, an owned collection, an approved skill, an approved plugin, an
approved agent template and a data app. A prior round's tests built the
model for a user with zero seeded content, so the structured-block
assertions never executed a single iteration — this file's fixture exists
specifically so that mistake cannot recur (see the `assert model["rows"]`
guard in every test that iterates them).
"""

from __future__ import annotations

import pytest

from app.auth.session_principal import AgentPrincipal
from app.auth_context import CREDENTIAL_AGENT_PAT, build_auth_context
from app.library_model import (
    LOCKED_LABEL,
    REASON_INTERACTIVE_SESSION_REQUIRED,
    REASON_REQUIRED_BY_ADMIN,
    REASON_UNSUPPORTED_KIND,
    LibraryQuery,
    LibraryRowModel,
    UnsupportedLibraryQueryError,
    build_library_model,
)

_MEMBER = {"id": "analyst1", "email": "analyst@test.com"}
_MEMBER_GROUP_NAME = "library-model-test-group"


def _seed_rows(seeded_app: dict, member_user_id: str) -> None:
    """Seed one row of every kind the enum tests below need.

    Uses the exact repository calls `tests/test_web_library*.py` already use
    for the same fixtures (data package + group grant, collection via the
    real API, store entities, data app), so a change to the seeding contract
    breaks those tests too rather than only this one.
    """
    from src.db import get_system_db
    from src.repositories import data_packages_repo, store_entities_repo
    from src.repositories.data_apps import DataAppsRepository
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    try:
        groups = UserGroupsRepository(conn)
        grp = groups.get_by_name(_MEMBER_GROUP_NAME) or groups.create(
            name=_MEMBER_GROUP_NAME, description="fixture", created_by="admin1"
        )
        UserGroupMembersRepository(conn).add_member(member_user_id, grp["id"], source="admin", added_by="admin1")
        pkg_id = data_packages_repo().create(
            name="Model Test Package",
            slug="model-test-package",
            description="fixture",
            icon=None,
            color=None,
            created_by="admin1",
        )
        ResourceGrantsRepository(conn).create(
            group_id=grp["id"],
            resource_type="data_package",
            resource_id=pkg_id,
            assigned_by="admin1",
            requirement="required",
        )
        DataAppsRepository(conn).create(
            slug="model-test-app",
            name="Model Test App",
            owner_user_id=member_user_id,
            description="fixture",
        )
    finally:
        conn.close()

    resp = seeded_app["client"].post(
        "/api/collections",
        json={"name": "Model Test Collection"},
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert resp.status_code == 201, resp.text

    for etype, name in (("skill", "Model Test Skill"), ("plugin", "Model Test Plugin"), ("agent", "Model Test Agent")):
        store_entities_repo().create(
            id=f"model-test-{etype}",
            owner_user_id="admin1",
            owner_username="admin",
            type=etype,
            name=name,
            description="fixture",
            category=None,
            version="v1",
            visibility_status="approved",
        )


@pytest.fixture
def ctx(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
    _seed_rows(seeded_app, _MEMBER["id"])
    return seeded_app


def _model(query: LibraryQuery = LibraryQuery()) -> dict:
    return build_library_model(build_auth_context(_MEMBER), query, conn=None)


def _by_wire_kind(model: dict) -> dict[str, list]:
    out: dict[str, list] = {}
    for tab in model["tabs"]:
        for section in tab["sections"]:
            for row in section["rows"]:
                out.setdefault(row.wire["kind"], []).append(row)
    return out


def test_model_has_both_tabs_in_web_order(ctx):
    model = _model()
    assert [t["key"] for t in model["tabs"]] == ["knowledge", "capabilities"]
    assert [t["label"] for t in model["tabs"]] == ["Knowledge", "Capabilities"]


def test_model_returns_rows_for_the_seeded_user(ctx):
    """Guard against the vacuous-test regression: if seeding ever breaks,
    every other test in this file that iterates `model["rows"]` would
    silently stop asserting anything, exactly as happened before this fix
    round. This test is the one that must fail first."""
    model = _model()
    assert model["rows"], "expected at least one seeded row for the test user"
    kinds = {row.wire["kind"] for row in model["rows"]}
    assert kinds == {"data_package", "files", "skill", "plugin", "agent_template", "data_app"}


def test_every_row_carries_the_structured_access_block(ctx):
    model = _model()
    assert model["rows"]
    for row in model["rows"]:
        access = row.wire["access"]
        assert set(access) == {"member", "requirement", "label", "actions"}
        assert set(access["actions"]) == {"add", "remove"}
        assert access["requirement"] in {"required", "available", "none"}
        assert row.wire["owner"]["kind"] in {"me", "user", "workspace", "organization"}
        assert row.wire["sharing"]["kind"] in {"private", "everyone", "shared_with_me", "group"}


def test_required_data_package_is_locked_not_removable(ctx):
    model = _model()
    rows = _by_wire_kind(model)["data_package"]
    row = next(r for r in rows if r.wire["name"] == "Model Test Package")
    access = row.wire["access"]
    assert access["member"] is True
    assert access["requirement"] == "required"
    assert access["actions"]["add"] == {"available": False, "reason": "already_member", "label": None}
    assert access["actions"]["remove"]["available"] is False
    assert access["actions"]["remove"]["reason"] == REASON_REQUIRED_BY_ADMIN
    assert access["actions"]["remove"]["label"] == LOCKED_LABEL


def test_data_app_row_is_unsupported_kind_with_no_requirement(ctx):
    model = _model()
    rows = _by_wire_kind(model)["data_app"]
    row = next(r for r in rows if r.wire["name"] == "Model Test App")
    access = row.wire["access"]
    assert access["requirement"] == "none"
    assert access["actions"]["add"] == {"available": False, "reason": REASON_UNSUPPORTED_KIND, "label": None}
    assert access["actions"]["remove"] == {"available": False, "reason": REASON_UNSUPPORTED_KIND, "label": None}


def test_agent_template_wire_kind_is_not_ambiguous_with_a_running_agent(ctx):
    """Spec 5.1: `kind` distinguishes `agent_template` from a runnable agent
    (which never appears in Library) — `type_key`'s own spelling ("agent")
    is exactly the ambiguity the spec rules out."""
    model = _model()
    kinds = _by_wire_kind(model)
    assert "agent_template" in kinds
    assert "agent" not in kinds
    row = next(r for r in kinds["agent_template"] if r.wire["name"] == "Model Test Agent")
    assert row.wire["key"] == f"agent_template:{row.wire['id']}"
    assert row.wire["backing"]["type"] == "agent_template"


def test_wire_never_carries_page_only_fields(ctx):
    """`page` holds the template-only vocabulary (`stack_endpoint`,
    `owner_key`, the legacy `kind`, `search`, ...); `wire` must never leak
    any of it — Task 2's serializer trusts `wire` to already be the public
    shape."""
    model = _model()
    assert model["rows"]
    # Not every page-only key is on every row (`children` is artifact-only,
    # `stack_body` only on a classic-membership subscribe row, ...) — the
    # invariant is that none of them ever leaks into `wire`, and every row's
    # `page` carries the ones that DO apply to it (`owner_key`, always set
    # by `_library_row_base`, is the one universal example).
    page_only_examples = {"stack_endpoint", "stack_body", "owner_key", "search", "children", "tab", "href"}
    for row in model["rows"]:
        assert isinstance(row, LibraryRowModel)
        assert set(row.wire) == {
            "key",
            "kind",
            "id",
            "backing",
            "name",
            "description",
            "owner",
            "sharing",
            "access",
            "detail_path",
        }
        assert not (page_only_examples & set(row.wire))
        # `page` is the full legacy row and still carries the fields every
        # row always has — the split is additive, not a second copy
        # stripped of information the template still needs.
        assert "owner_key" in row.page
        assert "href" in row.page


def test_section_total_is_authorized_matches_not_page_size(ctx):
    full = _model(LibraryQuery())
    paged = _model(LibraryQuery(limit=1))
    assert len(paged["rows"]) <= 1
    totals_full = {s["key"]: s["total"] for t in full["tabs"] for s in t["sections"]}
    totals_paged = {s["key"]: s["total"] for t in paged["tabs"] for s in t["sections"]}
    assert totals_paged == totals_full
    assert sum(totals_full.values()) == len(full["rows"])


def test_tab_filter_restricts_both_tabs_and_rows(ctx):
    model = _model(LibraryQuery(tab="capabilities"))
    assert [t["key"] for t in model["tabs"]] == ["capabilities"]
    for row in model["rows"]:
        assert row.wire["kind"] in {"skill", "plugin", "agent_template"}


def test_section_filter_restricts_to_one_section(ctx):
    model = _model(LibraryQuery(tab="knowledge", section="data_package"))
    sections = [s["key"] for t in model["tabs"] for s in t["sections"]]
    assert sections == ["data_package"]


def test_query_matches_name_case_insensitively(ctx):
    model = _model(LibraryQuery(query="MODEL TEST SKILL"))
    names = {row.wire["name"] for row in model["rows"]}
    assert names == {"Model Test Skill"}


def test_query_with_no_match_returns_no_rows(ctx):
    model = _model(LibraryQuery(query="nothing matches this at all"))
    assert model["rows"] == []
    assert model["tabs"] == []


def test_filter_kind_restricts_to_that_kind(ctx):
    model = _model(LibraryQuery(filters=("kind=skill",)))
    assert model["rows"]
    assert {row.wire["kind"] for row in model["rows"]} == {"skill"}


def test_filter_not_added_excludes_the_locked_package(ctx):
    model = _model(LibraryQuery(filters=("not_added",)))
    names = {row.wire["name"] for row in model["rows"]}
    assert "Model Test Package" not in names


def test_filter_yours_keeps_only_caller_owned_rows(ctx):
    model = _model(LibraryQuery(filters=("yours",)))
    names = {row.wire["name"] for row in model["rows"]}
    assert "Model Test App" in names  # owned by analyst1
    assert "Model Test Package" not in names  # granted, not owned


def test_filter_shared_excludes_caller_owned_rows(ctx):
    model = _model(LibraryQuery(filters=("shared",)))
    names = {row.wire["name"] for row in model["rows"]}
    assert "Model Test Package" in names
    assert "Model Test App" not in names


def test_unsupported_filter_raises(ctx):
    with pytest.raises(UnsupportedLibraryQueryError):
        _model(LibraryQuery(filters=("not_a_real_filter",)))


def test_in_stack_filter_keeps_only_members(ctx):
    model = _model(LibraryQuery(in_stack=True))
    for row in model["rows"]:
        # Every kind reaching here must actually be a stack member; the
        # required data package always is.
        assert row.wire["access"]["member"] is True


def test_sort_name_asc_orders_within_a_section(ctx):
    model = _model(LibraryQuery(tab="capabilities", sort="name_asc"))
    for tab in model["tabs"]:
        for section in tab["sections"]:
            names = [r.wire["name"] for r in section["rows"]]
            assert names == sorted(names, key=str.lower)


def test_sort_name_desc_reverses_it(ctx):
    model = _model(LibraryQuery(tab="capabilities", sort="name_desc"))
    for tab in model["tabs"]:
        for section in tab["sections"]:
            names = [r.wire["name"] for r in section["rows"]]
            assert names == sorted(names, key=str.lower, reverse=True)


def test_unsupported_sort_raises(ctx):
    with pytest.raises(UnsupportedLibraryQueryError):
        _model(LibraryQuery(sort="not_a_real_sort"))


def test_limit_and_cursor_page_the_flattened_rows_in_order(ctx):
    full = _model(LibraryQuery())
    full_ids = [row.wire["id"] for row in full["rows"]]
    assert len(full_ids) >= 3

    page1 = _model(LibraryQuery(limit=2))
    assert len(page1["rows"]) == 2
    assert page1["next_cursor"] is not None
    page2 = _model(LibraryQuery(limit=2, cursor=page1["next_cursor"]))
    seen = [row.wire["id"] for row in page1["rows"]] + [row.wire["id"] for row in page2["rows"]]
    assert seen == full_ids[: len(seen)]


def test_limit_zero_means_unbounded(ctx):
    model = _model(LibraryQuery(limit=0))
    assert model["next_cursor"] is None
    assert len(model["rows"]) == sum(s["total"] for t in model["tabs"] for s in t["sections"])


def test_agent_pat_credential_cannot_mutate_the_library(ctx):
    """An agent-scoped run must never appear able to change its owner's
    Library membership on its own initiative — no browser, no session, and
    never an elevation of the agent's own restricted authority."""
    principal = AgentPrincipal(
        session_id="s1",
        agent_id="agent1",
        owner_user_id=_MEMBER["id"],
        owner_email=_MEMBER["email"],
        intersection={},
    )
    auth = build_auth_context(principal)
    assert auth.credential == CREDENTIAL_AGENT_PAT
    model = build_library_model(auth, LibraryQuery(), conn=None)
    assert model["rows"]
    for row in model["rows"]:
        access = row.wire["access"]
        if access["actions"]["add"]["reason"] == REASON_UNSUPPORTED_KIND:
            continue  # a kind with no membership action at all (data_app)
        assert access["actions"]["add"]["reason"] == REASON_INTERACTIVE_SESSION_REQUIRED
        assert access["actions"]["remove"]["reason"] == REASON_INTERACTIVE_SESSION_REQUIRED


def test_building_the_model_does_not_write_the_onboarding_journey(ctx, monkeypatch):
    """`build_library_model` is shared with a read-only CLI listing and an
    API poll (Task 2) — it must not have a side effect merely for being
    called. The journey write belongs to `library_page` now."""
    import app.services.journey as journey_module

    def _boom(*args, **kwargs):
        raise AssertionError("build_library_model must not call mark_journey")

    monkeypatch.setattr(journey_module, "mark_journey", _boom)
    _model()
