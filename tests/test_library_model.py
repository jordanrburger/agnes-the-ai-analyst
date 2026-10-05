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
        # A SECOND package, granted at the "available" (not required) tier.
        # Under auto-membership (the default) the grant IS the membership
        # either way — StackResolver.stack returns required ∪ available
        # regardless of subscription — so this row is ALSO `member=True`
        # and ALSO not the caller's to drop, but for a different reason
        # than the required package above (Finding 18's second, previously
        # unpinned tier: granted-but-not-droppable, `requirement=
        # "available"` rather than `"required"`).
        available_pkg_id = data_packages_repo().create(
            name="Model Test Available Package",
            slug="model-test-available-package",
            description="fixture",
            icon=None,
            color=None,
            created_by="admin1",
        )
        ResourceGrantsRepository(conn).create(
            group_id=grp["id"],
            resource_type="data_package",
            resource_id=available_pkg_id,
            assigned_by="admin1",
            requirement="available",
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


def _model(query: LibraryQuery | None = None) -> dict:
    return build_library_model(build_auth_context(_MEMBER), query or LibraryQuery(), conn=None)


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


def test_store_entity_grants_are_read_exactly_once(ctx, monkeypatch):
    """TEAG-128: the store-entity sweep reads `resource_grants` ONCE for the
    whole sweep (mirroring the per-file `file_shared_groups` read above it
    in the source), not once per row — a `visibility_for()`-per-row approach
    would re-read every `resource_grants` row once per store entity."""
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.store_entities import StoreEntitiesRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    StoreEntitiesRepository(conn).create(
        id="model-test-shared-skill",
        owner_user_id=_MEMBER["id"],
        owner_username=_MEMBER["id"],
        type="skill",
        name="Model Test Shared Skill",
        description="fixture",
        category=None,
        version="v1",
        visibility_status="hidden",
    )
    grp = UserGroupsRepository(conn).create(name="model-test-store-share-grp")
    UserGroupMembersRepository(conn).add_member(_MEMBER["id"], grp["id"], source="admin", added_by="admin1")
    ResourceGrantsRepository(conn).create(
        group_id=grp["id"], resource_type="store_entity", resource_id="model-test-shared-skill"
    )
    conn.close()

    calls: list[str | None] = []
    real = ResourceGrantsRepository.list_all

    def counting(self, resource_type=None, group_id=None):
        calls.append(resource_type)
        return real(self, resource_type=resource_type, group_id=group_id)

    monkeypatch.setattr(ResourceGrantsRepository, "list_all", counting)

    model = _model()
    assert model["rows"]

    store_calls = [c for c in calls if c == "store_entity"]
    assert store_calls == ["store_entity"], f"expected exactly one store_entity grants read, got {calls}"


def test_single_row_lookup_on_another_section_skips_the_store_grants_read(ctx, monkeypatch):
    """The sweep-wide store-grants read is gated like every other sweep read:
    a `only_key` lookup for a data package must not pay for every store-entity
    grant in the instance (Devin Review on #2695)."""
    from src.repositories.resource_grants import ResourceGrantsRepository

    calls: list[str | None] = []
    real = ResourceGrantsRepository.list_all

    def counting(self, resource_type=None, group_id=None):
        calls.append(resource_type)
        return real(self, resource_type=resource_type, group_id=group_id)

    monkeypatch.setattr(ResourceGrantsRepository, "list_all", counting)

    _model(LibraryQuery(section="data_package", only_key="data_package:does-not-exist"))

    assert "store_entity" not in calls, f"a data-package lookup read the store-entity grants: {calls}"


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


def test_available_tier_data_package_is_a_locked_member_too(ctx):
    """Finding 18's second tier: granted but not droppable for a DIFFERENT
    reason than the required package above. Under auto-membership the
    grant already put the package in reach regardless of tier, so this row
    is `member=True` like the required one — but its own `requirement`
    reads `available`, not `required`, and the remove control is still
    locked with the identical `required_by_admin`/`LOCKED_LABEL` pair: the
    caller cannot drop either tier, only an admin can, and the tooltip
    (not this structured block) is where the two tiers say why differently."""
    model = _model()
    rows = _by_wire_kind(model)["data_package"]
    row = next(r for r in rows if r.wire["name"] == "Model Test Available Package")
    access = row.wire["access"]
    assert access["member"] is True
    assert access["requirement"] == "available"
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


def test_unsupported_filter_raises_even_with_an_empty_library(ctx):
    """N2 (fix round 2): validation must not depend on there being any rows
    to check the filter against. Every approved skill/plugin/agent-template
    is visible to every authenticated user regardless of grants, so no
    seeded user's Library is EVER naturally empty here — a `query` that
    matches nothing is what actually empties the candidate set. The OLD
    per-row `all(_row_matches_filter(c, tok) for tok in query.filters)`
    check never even evaluated `tok` for a row set this small (zero rows),
    so the unsupported token silently returned an empty result instead of
    raising."""
    empty = LibraryQuery(query="zzz-matches-nothing-at-all")
    assert _model(empty)["rows"] == []  # the precondition this pins
    with pytest.raises(UnsupportedLibraryQueryError):
        _model(LibraryQuery(query="zzz-matches-nothing-at-all", filters=("not_a_real_filter",)))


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


def test_unsupported_sort_raises_even_with_an_empty_library(ctx):
    """N2 (fix round 2): `_sort_rows` used to run only inside the per-section
    loop, which iterates zero times when the query's `query` text matches no
    row at all — so a bogus `sort` against an empty result silently never
    raised."""
    empty = LibraryQuery(query="zzz-matches-nothing-at-all")
    assert _model(empty)["rows"] == []  # the precondition this pins
    with pytest.raises(UnsupportedLibraryQueryError):
        _model(LibraryQuery(query="zzz-matches-nothing-at-all", sort="not_a_real_sort"))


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


def test_agent_principals_intersection_is_honoured_not_widened(ctx):
    """N1 (fix round 2): an `AgentPrincipal` must never be downgraded to a
    bare `{"id", "email"}` dict before a table/model visibility check —
    `src/rbac.py` handles the real principal natively via its own
    `intersection`, and downgrading it routes the call down the ORDINARY
    dict branch, which re-derives admin status from the id and can hand
    back the `None` "all tables" sentinel for an agent owned by an admin —
    exactly the god-mode `AuthContext` otherwise withholds from it.

    Pinned on the Definitions strip, the one place `build_library_model`
    calls `get_accessible_tables`: a metric tied to a table the agent's
    (empty) intersection does not cover must NOT appear, even though its
    owner is `admin1` and, downgraded to a dict, `is_user_admin("admin1")`
    would be True.
    """
    from src.db import get_system_db
    from src.repositories import metric_repo, table_registry_repo

    conn = get_system_db()
    try:
        table_registry_repo().register(
            id="n1-fixture-table",
            name="n1_fixture_table",
            source_type="local",
            registered_by="admin1",
        )
    finally:
        conn.close()
    metric_repo().create(
        id="n1-fixture-metric",
        name="n1_fixture_metric",
        display_name="N1 Fixture Metric",
        category="fixture",
        sql="SELECT 1",
        table_name="n1_fixture_table",
    )

    principal = AgentPrincipal(
        session_id="s1",
        agent_id="agent1",
        owner_user_id="admin1",
        owner_email="admin@test.com",
        intersection={},
    )
    auth = build_auth_context(principal)
    assert auth.credential == CREDENTIAL_AGENT_PAT
    model = build_library_model(auth, LibraryQuery(), conn=None)
    # An empty intersection reaches no table at all, so the metric tied to
    # one must be invisible — the Definitions strip renders nothing rather
    # than a metric count borrowed from its admin owner's own access.
    assert model["definitions"] == {}


def test_building_the_model_does_not_write_the_onboarding_journey(ctx, monkeypatch):
    """`build_library_model` is shared with a read-only CLI listing and an
    API poll (Task 2) — it must not have a side effect merely for being
    called. The journey write belongs to `library_page` now."""
    import app.services.journey as journey_module

    def _boom(*args, **kwargs):
        raise AssertionError("build_library_model must not call mark_journey")

    monkeypatch.setattr(journey_module, "mark_journey", _boom)
    _model()


def test_build_library_model_refuses_an_unusable_cursor(ctx):
    """The model layer fails closed too (Devin #2529 round 8): whatever the
    caller, an unusable cursor raises rather than returning page one as if
    the caller had asked for it."""
    import pytest as _pytest

    from app.cursor import encode_cursor, encode_key_cursor
    from app.library_model import InvalidLibraryCursorError, library_cursor_scope

    scope = library_cursor_scope(LibraryQuery(limit=1))
    unusable = [
        "bzox!!",  # corrupt
        encode_cursor(2),  # an offset cursor
        encode_key_cursor(("some-other-scope", "files", "0", "0", "files:x")),
        encode_key_cursor((scope, "files", "x", "0", "files:x")),  # rank not a number
        encode_key_cursor((scope, "files", "0", "0")),  # too few fields
    ]
    for cursor in unusable:
        with _pytest.raises(InvalidLibraryCursorError):
            _model(LibraryQuery(limit=1, cursor=cursor))


def test_resume_after_a_deleted_boundary_row_lands_on_its_successor(ctx):
    """Devin #2529 round 9: when the cursor's row is deleted, its successor
    shifts into that index — resuming at `index + 1` skipped that successor
    for good. `[A, B, C]` paged to B, B deleted -> page two must start at C."""
    from app.library_model import _resume_index

    coords = [("files", 0, 0, "files:A", ""), ("files", 0, 1, "files:C", "")]  # B is gone
    # The cursor named B, which sat at index 1 of the `files` section.
    assert _resume_index(("files", 0, 1, "files:B", ""), coords) == 1  # -> C
    # The deleted row was the section's LAST entry: nothing of it is left,
    # so paging continues after the section.
    assert _resume_index(("files", 0, 5, "files:Z", ""), coords) == 2
    # The row is still there: resume right after it, as before.
    assert _resume_index(("files", 0, 0, "files:A", ""), coords) == 1


def test_a_boundary_row_that_moves_later_does_not_skip_the_rows_between(ctx):
    """Devin #2529 round 11: with an active sort the boundary used to be the
    ROW, so renaming it moved the boundary with it. Page one ends at `B`;
    `B` is renamed to `Z`; the rebuilt order is `A, C, D, Z` — resuming
    after the ROW returned nothing and `C`/`D` were never delivered.
    Resuming after the boundary's ORIGINAL sort value returns `C`."""
    from app.library_model import _resume_index

    # The order AFTER the rename, under `name_asc`.
    coords = [
        ("files", 0, 0, "files:A", "a"),
        ("files", 0, 1, "files:C", "c"),
        ("files", 0, 2, "files:D", "d"),
        ("files", 0, 3, "files:B", "z"),  # the boundary row, renamed to "z"
    ]
    # The cursor was minted when B sorted as "b" at index 1.
    assert _resume_index(("files", 0, 1, "files:B", "b"), coords, sort="name_asc") == 1  # -> C

    # Descending sorts compare the other way round.
    desc = [
        ("files", 0, 0, "files:D", "d"),
        ("files", 0, 1, "files:C", "c"),
        ("files", 0, 2, "files:A", "a"),
    ]
    assert _resume_index(("files", 0, 0, "files:D", "d"), desc, sort="name_desc") == 1  # -> C


def test_the_keyset_crosses_into_the_next_section(ctx):
    from app.library_model import _resume_index

    coords = [
        ("files", 0, 0, "files:A", "a"),
        ("recipe", 1, 0, "recipe:R", "r"),
    ]
    # The boundary was the last row of section 0 — the next page starts at
    # the first row of the next section, whatever its sort value is.
    assert _resume_index(("files", 0, 0, "files:A", "a"), coords, sort="name_asc") == 1


def test_a_section_that_empties_does_not_renumber_the_ones_after_it(ctx):
    """Devin #2529 round 14: the cursor's section rank used to be the index
    into the current NON-EMPTY sections, so deleting every row of an earlier
    section shifted the later ones down — a cursor from the old numbering
    then found no section ranked after it and the rest of the Library simply
    stopped being delivered."""
    from app.library_model import _resume_index, _stable_section_rank

    files_rank = _stable_section_rank("knowledge", "files")
    apps_rank = _stable_section_rank("knowledge", "data_app")
    assert files_rank < apps_rank, "sections keep the canonical order"

    # The Library AFTER every `files` row was deleted: only apps are left,
    # and they keep their own rank rather than sliding into 0.
    coords = [("data_app", apps_rank, 0, "data_app:app-1", "")]
    # The cursor was minted in `files`, whose section is now gone.
    assert _resume_index(("files", files_rank, 0, "files:gone", ""), coords) == 0


def test_the_stable_rank_matches_the_flatten_order(ctx):
    """The rank must agree with the order rows are actually emitted in, or a
    keyset comparison over it would be comparing against a different list."""
    from app.library_model import _SECTION_ORDER, _SECTION_TAB, _TAB_KNOWLEDGE, _TAB_LABELS, _stable_section_rank

    emitted = [
        (tab_key, section)
        for tab_key, _label in _TAB_LABELS
        for section in _SECTION_ORDER
        if _SECTION_TAB.get(section, _TAB_KNOWLEDGE) == tab_key
    ]
    ranks = [_stable_section_rank(tab, section) for tab, section in emitted]
    assert ranks == sorted(ranks), f"rank order disagrees with the flatten order: {list(zip(emitted, ranks))}"
    assert len(set(ranks)) == len(ranks), "every section needs its own rank"
