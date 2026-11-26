from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg import test_brain_pages_sync_pg as sync_tests

pytestmark = pytest.mark.pg

world = sync_tests.world


def _person(w, user_id: str, *, is_admin: bool = False) -> dict:
    return {**w.add_user(user_id), "is_admin": is_admin}


def _artifact(artifact_id: str) -> dict:
    from src.repositories import artifacts_repo

    return artifacts_repo().get(artifact_id)


def _finance_page() -> str:
    return str(sync_tests._topic_by_slug("payroll", everyone=False)["artifact_id"])


def _company_page() -> str:
    return str(sync_tests._topic_by_slug("revenue")["artifact_id"])


def _curator(w, user: str, domain_id: str) -> None:
    from src.repositories import resource_grants_repo

    group = w.add_group(f"Curators {user}", [user], [])
    resource_grants_repo().create(group, "memory_domain_curation", domain_id, assigned_by="admin1")


def _version(w, user: str, artifact_id: str, number: int):
    return w.client.get(f"/api/artifacts/{artifact_id}/versions/{number}", headers=w.headers(user))


def _listed_versions(w, user: str, artifact_id: str) -> set[int]:
    response = w.client.get(f"/api/artifacts/{artifact_id}/versions", headers=w.headers(user))
    assert response.status_code == 200, response.text
    return {int(v["number"]) for v in response.json()["data"]}


def _head(artifact_id: str) -> int:
    return int(_artifact(artifact_id)["head_version"])


def test_member_of_domain_group_reads_page(world):
    from app.artifacts.access import effective_level, effective_levels, readable_artifact_ids
    from src.brain_pages.access import brain_key_of, brain_read

    sync_tests._sync(world.extractor)
    finance = _finance_page()
    fin1 = _person(world, "fin1")
    assert brain_key_of(finance) == "domain:md_finance"
    assert brain_read(fin1, "domain:md_finance") is True
    assert effective_level(fin1, _artifact(finance)) == "read"
    assert effective_levels(fin1, {finance: _artifact(finance)}) == {finance: "read"}
    assert finance in (readable_artifact_ids(fin1) or set())
    space = sync_tests._home_of("domain:md_finance")["artifact_id"]
    assert effective_level(fin1, _artifact(space)) == "read"


def test_non_member_gets_no_access_even_with_old_grant(world):
    from app.artifacts.access import effective_level, effective_levels, locked_level_reader, readable_artifact_ids
    from src.repositories import artifacts_repo, resource_grants_repo

    sync_tests._sync(world.extractor)
    finance = _finance_page()
    resource_grants_repo().create(world.groups["Sales"], "artifact", finance, assigned_by="admin1")
    sales1 = _person(world, "sales1")
    row = _artifact(finance)
    assert effective_level(sales1, row) is None
    assert effective_levels(sales1, {finance: row}) == {finance: None}
    with artifacts_repo().engine.connect() as conn:
        assert locked_level_reader(sales1)(row, conn) is None
    assert finance not in (readable_artifact_ids(sales1) or set())


def test_removing_domain_grant_closes_page_in_same_request(world):
    from app.artifacts.access import effective_level
    from src.repositories import resource_grants_repo

    sync_tests._sync(world.extractor)
    finance = _finance_page()
    fin1 = _person(world, "fin1")
    before = int(_artifact(finance)["share_generation"])
    grant = next(
        g
        for g in resource_grants_repo().list_all()
        if g["resource_type"] == "memory_domain"
        and g["resource_id"] == "md_finance"
        and g["group_id"] == world.groups["Finance"]
    )
    response = world.client.delete(f"/api/admin/grants/{grant['id']}", headers=world.admin_headers)
    assert response.status_code == 204, response.text
    assert effective_level(fin1, _artifact(finance)) is None
    assert int(_artifact(finance)["share_generation"]) > before


def test_company_page_readable_by_any_person(world):
    from app.artifacts.access import effective_level

    sync_tests._sync(world.extractor)
    loner = _person(world, "loner1")
    assert effective_level(loner, _artifact(_company_page())) == "read"
    assert effective_level({"id": "ghost", "is_admin": False}, _artifact(_company_page())) is None


def test_admin_reads_domain_brain(world):
    from app.artifacts.access import effective_level

    sync_tests._sync(world.extractor)
    admin = _person(world, "admin1", is_admin=True)
    assert effective_level(admin, _artifact(_finance_page())) == "read"


def test_old_version_with_deleted_fact_is_curator_only(world):
    from src.brain_pages.access import version_readable

    sync_tests._sync(world.extractor)
    page = _company_page()
    sync_tests._approve("Revenue counts only paid invoices.", "revenue extra", ["md_company"])
    sync_tests._sync(world.extractor)
    old = _head(page)
    world.retire(world.ids["revenue2"])
    sync_tests._sync(world.extractor)
    assert _head(page) > old
    world.add_user("reader1")
    _curator(world, "cur1", "md_finance")
    assert _version(world, "reader1", page, old).status_code == 404
    assert old not in _listed_versions(world, "reader1", page)
    assert _version(world, "reader1", page, _head(page)).status_code == 200
    assert _version(world, "cur1", page, old).status_code == 200
    assert old in _listed_versions(world, "cur1", page)
    assert version_readable(_person(world, "admin1", is_admin=True), page, old) is True
    assert version_readable(_person(world, "reader1"), page, old) is False


def test_old_version_with_corrected_fact_stays_readable(world):
    from src.db_pg import get_engine

    sync_tests._sync(world.extractor)
    page = _company_page()
    sync_tests._approve("Revenue counts only paid invoices.", "revenue extra", ["md_company"])
    sync_tests._sync(world.extractor)
    old = _head(page)
    successor = sync_tests._approve("Revenue is reported in EUR and CZK.", "revenue corrected", ["md_company"])
    world.retire(world.ids["revenue2"])
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE memory_items SET replaces_item_id = :old WHERE id = :new"),
            {"old": world.ids["revenue2"], "new": successor},
        )
    sync_tests._sync(world.extractor)
    assert _head(page) > old
    world.add_user("reader1")
    assert _version(world, "reader1", page, old).status_code == 200
    assert old in _listed_versions(world, "reader1", page)


def test_list_shows_only_readable_brain_pages_for_origin_brain(world, monkeypatch):
    sync_tests._sync(world.extractor)
    sync_tests._switches(monkeypatch, confluence_import=True)
    finance, company = _finance_page(), _company_page()
    world.add_user("sales1")

    def listed(user: str) -> set[str]:
        response = world.client.get(
            "/api/artifacts", params={"origin": "brain", "limit": 200}, headers=world.headers(user)
        )
        assert response.status_code == 200, response.text
        return {row["id"] for row in response.json()["data"]}

    assert {finance, company} <= listed("fin1")
    sales = listed("sales1")
    assert company in sales and finance not in sales


def test_closed_page_answers_none_for_member(world):
    from app.artifacts.access import effective_level
    from src.brain_pages.publish import NOBODY, Publisher

    sync_tests._sync(world.extractor)
    finance = _finance_page()
    assert Publisher(sync_tests._brain_actor()).share(finance, NOBODY)
    assert effective_level(_person(world, "fin1"), _artifact(finance)) is None


def test_admin_list_hides_closed_pages_and_all_pages_while_off(world, monkeypatch):
    from app.artifacts.access import readable_artifact_ids
    from src.brain_pages.publish import NOBODY, Publisher

    sync_tests._sync(world.extractor)
    sync_tests._switches(monkeypatch, confluence_import=True)
    finance, company = _finance_page(), _company_page()
    Publisher(sync_tests._brain_actor()).share(finance, NOBODY)
    admin = _person(world, "admin1", is_admin=True)

    def listed() -> set[str]:
        response = world.client.get(
            "/api/artifacts",
            params={"view": "instance", "origin": "brain", "limit": 200},
            headers=world.admin_headers,
        )
        assert response.status_code == 200, response.text
        return {row["id"] for row in response.json()["data"]}

    assert company in listed() and finance not in listed()
    readable = readable_artifact_ids(admin)
    assert readable is not None and company in readable and finance not in readable
    sync_tests._switches(monkeypatch, confluence_import=True, brain_pages=False)
    assert not {company, finance} & listed()
    assert not {company, finance} & (readable_artifact_ids(admin) or set())


def test_old_version_hidden_after_reach_narrows(world):
    from src.db_pg import get_engine

    sync_tests._sync(world.extractor)
    page = _company_page()
    old = _head(page)
    sync_tests._approve("Revenue counts only paid invoices.", "revenue extra", ["md_company"])
    sync_tests._sync(world.extractor)
    assert _head(page) > old
    world.add_user("reader1")
    _curator(world, "cur1", "md_company")
    assert _version(world, "reader1", page, old).status_code == 200
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE memory_item_domains SET domain_id = 'md_finance' WHERE item_id = :id"),
            {"id": world.ids["revenue2"]},
        )
    assert _version(world, "reader1", page, old).status_code == 404
    assert _version(world, "cur1", page, old).status_code == 200


def _agent(owner: str, domains: set[str], *, agent_id: str = "agent-1"):
    from app.auth.session_principal import AgentPrincipal

    return AgentPrincipal(
        session_id="co_1",
        agent_id=agent_id,
        owner_user_id=owner,
        owner_email=f"{owner}@example.com",
        intersection={"memory_domain": frozenset(domains)},
    )


def test_agent_with_domain_in_scope_reads_page(world):
    from app.artifacts.access import effective_level, effective_levels, readable_artifact_ids
    from src.brain_pages.access import brain_read

    sync_tests._sync(world.extractor)
    _person(world, "fin1")
    finance = _finance_page()
    agent = _agent("fin1", {"md_finance"})
    assert brain_read(agent, "domain:md_finance") is True
    assert effective_level(agent, _artifact(finance)) == "read"
    assert effective_levels(agent, {finance: _artifact(finance)}) == {finance: "read"}
    assert finance in (readable_artifact_ids(agent) or set())
    assert effective_level(agent, _artifact(_company_page())) == "read"


def test_agent_without_domain_in_scope_cannot_read(world):
    from app.artifacts.access import effective_level, readable_artifact_ids

    sync_tests._sync(world.extractor)
    _person(world, "fin1")
    finance = _finance_page()
    agent = _agent("fin1", set())
    assert effective_level(agent, _artifact(finance)) is None
    assert finance not in (readable_artifact_ids(agent) or set())
    assert effective_level(_agent("fin1", {"md_company"}), _artifact(finance)) is None


def test_agent_cannot_edit_brain_page(world):
    from src.artifacts import service as artifacts_service
    from src.artifacts.content_access import ArtifactContentAccess
    from src.artifacts.errors import ArtifactError

    sync_tests._sync(world.extractor)
    _person(world, "fin1")
    agent = _agent("fin1", {"md_finance"})
    artifact = _artifact(_finance_page())
    access = ArtifactContentAccess(artifacts_service.service())
    assert access.may_edit(agent, artifact) is False
    with pytest.raises(ArtifactError) as raised:
        access.require_edit(agent, artifact)
    assert raised.value.code == "brain_page_read_only"


def _brain_pages_closed(artifact_ids: list[str]) -> bool:
    from src.repositories import brain_pages_repo

    open_ids = set(brain_pages_repo().open_artifact_keys())
    return not open_ids & set(artifact_ids)


def test_widening_domain_grant_closes_pages_until_the_sync(world):
    from app.artifacts.access import effective_level
    from app.services.library_sharing import set_shares

    sync_tests._sync(world.extractor)
    finance = _finance_page()
    space = str(sync_tests._home_of("domain:md_finance")["artifact_id"])
    sales1, fin1 = _person(world, "sales1"), _person(world, "fin1")
    before = int(_artifact(finance)["share_generation"])
    set_shares(
        resource_type="memory_domain",
        resource_id="md_finance",
        group_ids=[world.groups["Finance"], world.groups["Sales"]],
        actor_id="admin1",
        is_admin=True,
    )
    assert _brain_pages_closed([finance, space])
    assert int(_artifact(finance)["share_generation"]) > before
    assert effective_level(sales1, _artifact(finance)) is None
    assert effective_level(fin1, _artifact(finance)) is None
    sync_tests._sync(world.extractor)
    assert effective_level(fin1, _artifact(_finance_page())) == "read"
    assert effective_level(sales1, _artifact(_finance_page())) == "read"


def test_adding_domain_grant_through_admin_api_closes_pages(world):
    from app.artifacts.access import effective_level

    sync_tests._sync(world.extractor)
    finance = _finance_page()
    response = world.client.post(
        "/api/admin/grants",
        json={"group_id": world.groups["Sales"], "resource_type": "memory_domain", "resource_id": "md_finance"},
        headers=world.admin_headers,
    )
    assert response.status_code in (200, 201), response.text
    assert _brain_pages_closed([finance])
    assert effective_level(_person(world, "sales1"), _artifact(finance)) is None


def _set_kind(user_id: str, kind: str) -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE users SET kind = :kind WHERE id = :id"), {"kind": kind, "id": user_id})


def test_company_page_refuses_service_accounts_and_system_identities(world):
    from app.artifacts.access import effective_level
    from src.brain_pages.access import brain_read

    sync_tests._sync(world.extractor)
    company = _artifact(_company_page())
    robot, seeded, person = _person(world, "robot1"), _person(world, "seeded1"), _person(world, "person1")
    _set_kind("robot1", "service")
    _set_kind("seeded1", "system")
    assert brain_read(robot, "everyone") is False
    assert effective_level(robot, company) is None
    assert effective_level(seeded, company) is None
    assert effective_level(person, company) == "read"
    assert effective_level(_agent("person1", set()), company) == "read"
    assert effective_level(_agent("robot1", set()), company) is None


def test_company_page_refuses_agent_called_by_service_account(world):
    from dataclasses import replace

    from app.artifacts.access import effective_level

    sync_tests._sync(world.extractor)
    _person(world, "person1")
    _person(world, "robot1")
    _set_kind("robot1", "service")
    agent = replace(_agent("person1", set()), caller_user_id="robot1")
    assert effective_level(agent, _artifact(_company_page())) is None


def _deleted_fact_version(w) -> tuple[str, int]:
    sync_tests._sync(w.extractor)
    page = _company_page()
    sync_tests._approve("Revenue counts only paid invoices.", "revenue extra", ["md_company"])
    sync_tests._sync(w.extractor)
    old = _head(page)
    w.retire(w.ids["revenue2"])
    sync_tests._sync(w.extractor)
    assert _head(page) > old
    w.add_user("reader1")
    _curator(w, "cur1", "md_finance")
    return page, old


def test_old_version_rule_covers_every_version_read(world):
    page, old = _deleted_fact_version(world)

    def get(user: str, path: str, **params):
        return world.client.get(path, params=params, headers=world.headers(user))

    sentences = get("cur1", f"/api/brain-pages/pages/{page}/sentences", revision=old)
    assert sentences.status_code == 200, sentences.text
    sentence = sentences.json()["sentences"][0]["id"]
    reads = [
        (f"/api/artifacts/{page}/content", {"version": old}, 200),
        (f"/api/artifacts/{page}/pages/home/content", {"version": old}, 200),
        (f"/api/artifacts/{page}/pages/home/outline", {"version": old}, 403),
        (f"/api/artifacts/{page}/pages/home/sections/s1", {"version": old}, 403),
        (f"/api/brain-pages/pages/{page}/sentences", {"revision": old}, 200),
        (f"/api/brain-pages/pages/{page}/sentences/{sentence}", {"revision": old}, 200),
    ]
    for path, params, curator in reads:
        assert get("reader1", path, **params).status_code == 404, path
        assert get("cur1", path, **params).status_code == curator, path
    head = {"version": _head(page)}
    assert get("reader1", f"/api/artifacts/{page}/content", **head).status_code == 200
    assert get("reader1", f"/api/brain-pages/pages/{page}/sentences", revision=_head(page)).status_code == 200


def test_old_version_rule_covers_embed_codes(world, monkeypatch):
    page, old = _deleted_fact_version(world)
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")

    def mint(user: str, number: int, purpose: str):
        return world.client.post(
            f"/api/artifacts/{page}/embed-codes",
            json={"versions": [number], "purpose": purpose},
            headers=world.headers(user),
        )

    for purpose in ("view", "embed"):
        refused = mint("reader1", old, purpose)
        assert refused.status_code == 404, refused.text
        assert refused.json()["detail"]["error"] == "version_not_found"
    assert mint("cur1", old, "view").status_code == 200
    assert mint("reader1", _head(page), "view").status_code == 200


def test_restricted_principal_ignores_leftover_grant_on_brain_page(world):
    from dataclasses import replace

    from app.artifacts.access import readable_artifact_ids
    from src.repositories import artifacts_repo

    sync_tests._sync(world.extractor)
    _person(world, "fin1")
    finance = _finance_page()
    base = _agent("fin1", set())
    agent = replace(base, intersection={**base.intersection, "artifact": frozenset({finance})})
    assert finance not in (readable_artifact_ids(agent) or set())
    rows, _total = artifacts_repo().list_view(
        "fin1",
        group_ids=[],
        include_everyone=False,
        view="all",
        principal_ids=[finance],
        brain_ids=[],
        limit=200,
    )
    assert finance not in {row["id"] for row in rows}


def _everyone_grant(domain_id: str) -> dict:
    from src.repositories import resource_grants_repo

    return next(
        g
        for g in resource_grants_repo().list_all()
        if g["resource_type"] == "memory_domain" and g["resource_id"] == domain_id and g.get("scope") == "everyone"
    )


def test_removing_everyone_grant_closes_company_pages_showing_that_domain(world):
    from app.artifacts.access import effective_level
    from app.services.library_sharing import set_shares
    from src.grant_scopes import EVERYONE_TARGET_ID

    world.add_domain("md_ops", "ops", "Operations")
    set_shares(
        resource_type="memory_domain",
        resource_id="md_ops",
        group_ids=[EVERYONE_TARGET_ID],
        actor_id="admin1",
        is_admin=True,
    )
    for n, statement in enumerate(
        ("Pipeline reviews run weekly.", "Pipeline owners update stages.", "Pipeline data lives in the CRM.")
    ):
        sync_tests._approve(statement, f"pipeline {n}", ["md_ops"])
    set_shares(
        resource_type="memory_domain",
        resource_id="md_company",
        group_ids=[EVERYONE_TARGET_ID, world.groups["Finance"]],
        actor_id="admin1",
        is_admin=True,
    )
    sync_tests._sync(world.extractor)
    revenue, refunds = _company_page(), str(sync_tests._topic_by_slug("refunds")["artifact_id"])
    pipeline = str(sync_tests._topic_by_slug("pipeline")["artifact_id"])
    space = str(sync_tests._home_of("everyone")["artifact_id"])
    loner = _person(world, "loner1")
    assert {effective_level(loner, _artifact(a)) for a in (revenue, refunds, pipeline)} == {"read"}
    before = int(_artifact(revenue)["share_generation"])
    untouched = int(_artifact(pipeline)["share_generation"])
    response = world.client.delete(
        f"/api/admin/grants/{_everyone_grant('md_company')['id']}", headers=world.admin_headers
    )
    assert response.status_code == 204, response.text
    assert effective_level(loner, _artifact(revenue)) is None
    assert effective_level(loner, _artifact(refunds)) is None
    assert int(_artifact(revenue)["share_generation"]) > before
    assert effective_level(loner, _artifact(pipeline)) == "read"
    assert int(_artifact(pipeline)["share_generation"]) == untouched
    assert effective_level(loner, _artifact(space)) == "read"


def test_sync_running_during_grant_change_keeps_closed_pages_closed(world, monkeypatch):
    from app.artifacts.access import effective_level
    from src.brain_pages import publish
    from src.brain_pages.access import close_tokens

    sync_tests._sync(world.extractor)
    finance = _finance_page()
    space = str(sync_tests._home_of("domain:md_finance")["artifact_id"])
    world.add_user("sales1")
    real = publish.Publisher._share
    fired: list[str] = []

    def share(self, artifact_id, audience):
        if not fired:
            fired.append(artifact_id)
            close_tokens("md_finance")
        return real(self, artifact_id, audience)

    monkeypatch.setattr(publish.Publisher, "_share", share)
    sync_tests._sync(world.extractor)
    assert fired
    assert _brain_pages_closed([finance, space])
    assert effective_level(_person(world, "fin1"), _artifact(finance)) is None
    monkeypatch.setattr(publish.Publisher, "_share", real)
    sync_tests._sync(world.extractor)
    assert effective_level(_person(world, "fin1"), _artifact(finance)) == "read"


def test_second_close_keeps_a_sync_started_between_closes_from_reopening(world):
    from src.repositories import brain_pages_repo

    sync_tests._sync(world.extractor)
    finance = _finance_page()
    repo = brain_pages_repo()
    assert repo.set_closed(finance, True) is True
    opened = repo.clock()
    assert repo.set_closed(finance, True) is False
    assert repo.set_closed(finance, False, closed_before=opened) is False
    assert _brain_pages_closed([finance])


def test_review_narrowing_an_item_closes_the_pages_showing_it_at_once(world):
    from app.artifacts.access import effective_level

    sync_tests._sync(world.extractor)
    company = _company_page()
    loner = _person(world, "loner1")
    assert effective_level(loner, _artifact(company)) == "read"
    before = int(_artifact(company)["share_generation"])
    sync_tests._approve(
        sync_tests.REVENUE, "revenue", ["md_finance"], action="update", target_id=world.ids["revenue"]
    )
    assert _brain_pages_closed([company])
    assert effective_level(loner, _artifact(company)) is None
    assert int(_artifact(company)["share_generation"]) > before


def test_old_version_without_a_record_is_curator_only(world):
    import sqlalchemy as sa

    from src.brain_pages.access import version_readable
    from src.db_pg import get_engine

    sync_tests._sync(world.extractor)
    page = _company_page()
    sync_tests._approve("Revenue counts only paid invoices.", "revenue extra", ["md_company"])
    sync_tests._sync(world.extractor)
    old = _head(page) - 1
    assert old >= 1
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE brain_page_state SET sentences = sentences - CAST(:n AS text) WHERE page_id = :p"),
            {"n": old, "p": page},
        )
    world.add_user("reader1")
    _curator(world, "cur1", "md_company")
    assert version_readable(_person(world, "reader1"), page, old) is False
    assert version_readable(_person(world, "reader1"), page, _head(page)) is True
    assert version_readable(_person(world, "admin1", is_admin=True), page, old) is True
    assert _version(world, "cur1", page, old).status_code == 200
