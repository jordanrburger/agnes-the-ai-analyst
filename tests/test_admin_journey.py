"""The `/admin` setup chain — the guided six-step journey
(`app/services/admin_dashboard.py::resolve_journey`).

A different contract from the signal zones, so a different suite:

  * the chain ALWAYS has something to say — the healthy state ("every table
    is in a package") is information, not noise — where a zone renders only
    when something needs an admin;
  * it is ONE list: the gap that used to live in a separate card is now the
    health line under the step that owns it, so the thing to pin is that a
    step's counts and its gap derive from the same read;
  * a step is guidance, not a status: every one of them carries the WHY that
    makes the step make sense to someone meeting the object for the first
    time, and a CTA whose verb matches its state;
  * a broken repo degrades the steps that read it to "could not be checked",
    never to a green tick and never to a 500;
  * every href lands on a page where the named work can actually be done —
    the same rule the signal registry enforces.
"""

from __future__ import annotations

import re
from pathlib import Path

import markupsafe
import pytest

from app.services import admin_dashboard
from app.services.admin_dashboard import resolve_journey

_SERVICE_SRC = Path("app/services/admin_dashboard.py").read_text(encoding="utf-8")

# The chain, in the order the work happens: get data in, get people in,
# connect the two, then look at the result the way they will.
_STEPS = ["connect", "tables", "package", "people", "share", "verify"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class _Raises:
    """A repo factory stand-in whose every method raises — the 'one broken
    backend' the isolation rule exists for."""

    def __getattr__(self, name):  # pragma: no cover - trivial
        raise RuntimeError("repo unavailable")


class TestChainShape:
    def test_the_six_steps_in_order(self, seeded_app):
        setup = resolve_journey()["setup"]
        assert setup is not None
        assert [s["key"] for s in setup["steps"]] == _STEPS

    def test_every_step_is_guidance_not_a_status(self, seeded_app):
        """Title + state + WHY + somewhere to go. The `why` is what separates
        onboarding from a checklist, so a step without one is a regression
        even when it renders fine."""
        for s in resolve_journey()["setup"]["steps"]:
            assert s["title"] and s["detail"]
            assert len(s["why"]) > 40, f"{s['key']} has no real 'why'"
            assert s["href"].startswith("/admin")
            assert s["cta"] and s["done_cta"]
            assert s["state"] in {"done", "current", "later"}

    def test_exactly_one_step_is_current_until_complete(self, seeded_app):
        setup = resolve_journey()["setup"]
        current = [s for s in setup["steps"] if s["current"]]
        if setup["complete"]:
            assert current == []
        else:
            assert len(current) == 1
            # ...and it is the FIRST not-done step: the chain is a sequence,
            # not six alarms.
            first_undone = next(s for s in setup["steps"] if not s["done"])
            assert current[0] is first_undone

    def test_progress_matches_the_steps(self, seeded_app):
        setup = resolve_journey()["setup"]
        assert setup["total"] == len(setup["steps"]) == len(_STEPS)
        assert setup["done_count"] == sum(1 for s in setup["steps"] if s["done"])
        assert setup["complete"] == (setup["done_count"] == setup["total"])
        assert setup["summary"]

    def test_verify_is_the_chain_read_back(self, seeded_app):
        setup = resolve_journey()["setup"]
        steps = {s["key"]: s for s in setup["steps"]}
        earlier_all_done = all(steps[k]["done"] for k in _STEPS[:-1])
        delivers = admin_dashboard._area_people()["delivers_to_person"]
        assert steps["verify"]["done"] == (earlier_all_done and delivers)

    @staticmethod
    def _areas(monkeypatch, *, data=None, people=None, access=None):
        base_data = {
            "sources": 1,
            "sources_unhealthy": 0,
            "tables": 40,
            "packages": 3,
            "packages_with_tables": 2,
            "unpackaged": 0,
        }
        base_people = {
            "people": 12,
            "groups": 4,
            "covered": 12,
            "uncovered": 0,
            "delivers_to_person": True,
            "reached_people": 9,
            "reached_packages": 2,
        }
        base_access = {"packages": 3, "shared": 3, "unshared": 0, "grants": 3, "groups_granted": 2}
        monkeypatch.setattr(admin_dashboard, "_area_data", lambda: {**base_data, **(data or {})})
        monkeypatch.setattr(admin_dashboard, "_area_people", lambda: {**base_people, **(people or {})})
        monkeypatch.setattr(admin_dashboard, "_area_access", lambda: {**base_access, **(access or {})})

    def test_coverage_gaps_do_not_keep_the_chain_open_forever(self, monkeypatch):
        self._areas(
            monkeypatch,
            data={"unpackaged": 25},
            people={"uncovered": 3, "covered": 9},
            access={"unshared": 1, "shared": 2},
        )
        setup = resolve_journey()["setup"]
        steps = {s["key"]: s for s in setup["steps"]}
        assert steps["verify"]["done"] is True
        assert setup["complete"] is True
        assert steps["package"]["health"]["level"] == "warn"
        assert steps["people"]["health"]["level"] == "warn"
        assert steps["share"]["health"]["level"] == "warn"

    def test_verify_stays_open_while_only_admins_are_reached(self, monkeypatch):
        self._areas(monkeypatch, people={"delivers_to_person": False, "reached_people": 0, "reached_packages": 0})
        steps = {s["key"]: s for s in resolve_journey()["setup"]["steps"]}
        assert all(steps[k]["done"] for k in _STEPS[:-1])
        assert steps["verify"]["done"] is False

    def test_an_unreadable_source_still_keeps_verify_open(self, monkeypatch):
        self._areas(monkeypatch, data={"sources_unhealthy": 1})
        steps = {s["key"]: s for s in resolve_journey()["setup"]["steps"]}
        assert steps["verify"]["done"] is False

    @staticmethod
    def _granted_group(*, with_table: bool = True, status: str = "prod", requirement: str = "required"):
        from src.repositories import (
            data_packages_repo,
            resource_grants_repo,
            table_registry_repo,
            user_groups_repo,
        )

        group = user_groups_repo().create(name="journey-analysts")
        packages = data_packages_repo()
        pkg_id = packages.create(
            name="journey-pkg",
            slug="journey-pkg",
            description=None,
            icon=None,
            color=None,
            created_by="admin1",
            status=status,
        )
        if with_table:
            table_registry_repo().register(id="journey_t", name="journey_t", query_mode="local")
            packages.add_table(pkg_id, "journey_t", added_by="admin1")
        resource_grants_repo().create(group["id"], "data_package", pkg_id, requirement=requirement)
        return group["id"]

    @staticmethod
    def _delivers_after_adding(member_id: str, **package) -> bool:
        from src.repositories import user_group_members_repo

        assert admin_dashboard._area_people()["delivers_to_person"] is False
        group_id = TestChainShape._granted_group(**package)
        user_group_members_repo().add_member(member_id, group_id, source="admin")
        return admin_dashboard._area_people()["delivers_to_person"]

    def test_a_person_granted_a_package_with_tables_is_delivered_to(self, seeded_app):
        assert self._delivers_after_adding("analyst1") is True

    def test_an_admin_granted_a_package_is_not_the_person_it_reaches(self, seeded_app):
        assert self._delivers_after_adding("admin1") is False

    def test_a_grant_to_an_empty_package_reaches_nobody(self, seeded_app):
        assert self._delivers_after_adding("analyst1", with_table=False) is False

    @pytest.mark.parametrize("status", ["draft", "coming-soon"])
    def test_an_undeliverable_package_reaches_nobody(self, seeded_app, status):
        assert self._delivers_after_adding("analyst1", status=status) is False

    def test_an_unsubscribed_available_grant_reaches_nobody_in_classic_mode(self, seeded_app, monkeypatch):
        import app.instance_config as instance_config

        monkeypatch.setattr(instance_config, "get_stack_auto_membership", lambda: False)
        assert self._delivers_after_adding("analyst1", requirement="available") is False

    def test_an_available_grant_reaches_its_members_under_auto_membership(self, seeded_app, monkeypatch):
        import app.instance_config as instance_config

        monkeypatch.setattr(instance_config, "get_stack_auto_membership", lambda: True)
        assert self._delivers_after_adding("analyst1", requirement="available") is True

    @staticmethod
    def _verify_detail() -> str:
        return {s["key"]: s for s in resolve_journey()["setup"]["steps"]}["verify"]["detail"]

    def test_verify_detail_counts_the_people_a_package_reaches(self, seeded_app):
        assert self._delivers_after_adding("analyst1") is True
        assert self._verify_detail().startswith("1 package reaches 1 person besides admins")

    def test_verify_detail_reads_as_totals_not_a_per_person_entitlement(self, monkeypatch):
        self._areas(monkeypatch, people={"reached_people": 2, "reached_packages": 2})
        assert self._verify_detail() == "2 packages reach 2 people besides admins."

    def test_verify_detail_does_not_claim_a_draft_reaches_anyone(self, seeded_app):
        assert self._delivers_after_adding("analyst1", status="draft") is False
        assert self._verify_detail() == "No package has reached anyone besides admins yet."

    def test_an_unsubscribed_everyone_grant_does_not_hide_later_recipients(self, seeded_app, monkeypatch):
        import app.instance_config as instance_config
        from src.repositories import data_packages_repo, user_group_members_repo, users_repo

        monkeypatch.setattr(instance_config, "get_stack_auto_membership", lambda: False)
        group_id = self._granted_group()
        user_group_members_repo().add_member("analyst1", group_id, source="admin")
        packages = data_packages_repo()
        optional_id = packages.create(
            name="journey-optional",
            slug="journey-optional",
            description=None,
            icon=None,
            color=None,
            created_by="admin1",
        )
        packages.add_table(optional_id, "journey_t", added_by="admin1")
        required_id = next(p["id"] for p in packages.list() if p["slug"] == "journey-pkg")
        grants = [
            {"group_id": "everyone", "resource_id": optional_id, "requirement": "available", "scope": "everyone"},
            {"group_id": group_id, "resource_id": required_id, "requirement": "required", "scope": "group"},
        ]
        active = [u for u in users_repo().list_all() if u.get("active", True)]
        assert admin_dashboard._delivery(active, grants, {"admin1"})["delivers_to_person"] is True

    def test_a_duckdb_grant_on_the_everyone_group_reaches_only_its_members(self, seeded_app):
        from src.repositories import (
            resource_grants_repo,
            user_group_members_repo,
            user_groups_repo,
            users_repo,
        )

        everyone = next(g for g in user_groups_repo().list_all() if g.get("is_system") and g["name"] == "Everyone")
        group_id = self._granted_group()
        pkg_id = next(g["resource_id"] for g in resource_grants_repo().list_all() if g["group_id"] == group_id)
        resource_grants_repo().create(everyone["id"], "data_package", pkg_id, requirement="required")
        member_ids = {m["id"] for m in user_group_members_repo().list_members_for_group(everyone["id"])}
        for uid in ("aaa1", "aaa2", "aaa3"):
            users_repo().create(id=uid, email=f"{uid}@example.com", name=uid)
            assert uid not in member_ids
        users_repo().create(id="zzz9", email="zzz9@example.com", name="Member")
        user_group_members_repo().add_member("zzz9", everyone["id"], source="admin")
        assert admin_dashboard._area_people()["delivers_to_person"] is True

    def test_stack_resolution_is_bounded_however_many_people_are_granted(self, seeded_app, monkeypatch):
        from app.services import stack_resolver
        from src.repositories import user_group_members_repo, users_repo

        group_id = self._granted_group()
        for i in range(25):
            users_repo().create(id=f"bulk{i}", email=f"bulk{i}@example.com", name=f"Bulk {i}")
            user_group_members_repo().add_member(f"bulk{i}", group_id, source="admin")
        calls = []
        monkeypatch.setattr(
            stack_resolver.StackResolver,
            "stack",
            lambda self, uid, rt: calls.append(uid) or [],
        )
        assert admin_dashboard._area_people()["delivers_to_person"] is False
        assert 0 < len(calls) <= admin_dashboard._DELIVERY_CONFIRMATIONS

    def test_a_system_identity_is_not_a_person_reached(self, seeded_app):
        from src.repositories import users_repo
        from src.service_accounts import SYSTEM_IDENTITY_EMAILS

        users = users_repo()
        email = SYSTEM_IDENTITY_EMAILS[0]
        existing = users.get_by_email(email)
        uid = existing["id"] if existing else "journey-system"
        if not existing:
            users.create(id=uid, email=email, name="System")
        assert self._delivers_after_adding(uid) is False

    def test_every_journey_href_is_a_real_admin_route(self):
        """Same dead-link rule as the signal registry: these URLs are
        hardcoded in a module the router does not import, so nothing else
        notices when a destination moves. Query strings are stripped — the
        wizard deep link is `/admin/data-sources?add=1`."""
        router_src = Path("app/web/router.py").read_text(encoding="utf-8")
        declared = {d.split("?", 1)[0] for d in re.findall(r'"(/admin[^"]*)"', _SERVICE_SRC)}
        routes = set(re.findall(r'@router\.get\("(/admin[^"]*)"', router_src))
        prefixes = tuple(routes)
        missing = [d for d in declared if d not in routes and not d.startswith(prefixes)]
        assert not missing, f"journey hrefs with no matching /admin route: {missing}"


class TestStepIsolation:
    def test_a_raising_repo_degrades_only_the_steps_that_read_it(self, seeded_app, monkeypatch):
        import src.repositories as repos

        monkeypatch.setattr(repos, "users_repo", lambda: _Raises())
        steps = {s["key"]: s for s in resolve_journey()["setup"]["steps"]}
        assert steps["people"]["failed"] is True
        assert steps["people"]["done"] is False
        # ...and the data steps, which never touch that repo, still resolved.
        assert not steps["tables"]["failed"]
        # The end-to-end step reads all three areas, so it must not claim the
        # chain is healthy while one of them is unreadable.
        assert steps["verify"]["failed"] is True
        assert steps["verify"]["done"] is False

    def test_a_raising_repo_never_500s_the_admin_page(self, seeded_app, monkeypatch):
        import src.repositories as repos

        monkeypatch.setattr(repos, "data_packages_repo", lambda: _Raises())
        c = seeded_app["client"]
        resp = c.get("/admin", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        assert "Could not be checked" in resp.text


class TestChainSemantics:
    def test_everyone_grant_covers_every_account(self, seeded_app):
        """Auto-membership: a data-package grant to the system Everyone group
        means nobody is uncovered, without enumerating a single membership."""
        from src.repositories import resource_grants_repo, user_groups_repo

        everyone = next(g for g in user_groups_repo().list_all() if g.get("is_system") and g["name"] == "Everyone")
        grants = resource_grants_repo()
        grant_id = grants.create(group_id=everyone["id"], resource_type="data_package", resource_id="pkg-x")
        try:
            people = next(s for s in resolve_journey()["setup"]["steps"] if s["key"] == "people")
            assert people["health"]["level"] == "ok"
        finally:
            grants.delete(grant_id)

    def test_unpackaged_counts_only_distributable_modes(self):
        """`remote` tables are reachable without a package (server-side
        execution), so counting them as 'analysts cannot pull them' would be
        a false alarm — while a blank query_mode folds to `local`, the same
        rule the manifest and the distribution gate apply."""
        assert admin_dashboard._is_distributable({"query_mode": ""})
        assert admin_dashboard._is_distributable({"query_mode": None})
        assert admin_dashboard._is_distributable({"query_mode": "local"})
        assert admin_dashboard._is_distributable({"query_mode": "materialized"})
        assert not admin_dashboard._is_distributable({"query_mode": "remote"})

    def test_a_warn_health_line_always_has_somewhere_to_go(self, seeded_app):
        for s in resolve_journey()["setup"]["steps"]:
            health = s.get("health")
            if health and health["level"] == "warn":
                assert health["text"] and health["href"].startswith("/admin")
            elif health:
                assert health["text"]

    def test_people_step_is_about_the_other_people(self, seeded_app):
        """An instance only its own admin can sign into has not finished
        setup, however healthy its data is."""
        from src.repositories import users_repo

        active = [u for u in users_repo().list_all() if u.get("active", True)]
        people = next(s for s in resolve_journey()["setup"]["steps"] if s["key"] == "people")
        assert people["done"] == (len(active) > 1)


class TestHubRendersTheChain:
    def test_steps_render_on_admin(self, seeded_app):
        c = seeded_app["client"]
        body = c.get("/admin", headers=_auth(seeded_app["admin_token"])).text
        for key in _STEPS:
            assert f'data-step="{key}"' in body

    def test_the_open_panel_leads_with_the_next_step(self, seeded_app):
        c = seeded_app["client"]
        body = c.get("/admin", headers=_auth(seeded_app["admin_token"])).text
        setup = resolve_journey()["setup"]
        if setup["complete"]:
            pytest.skip("fixture instance is fully set up")
        current = next(s for s in setup["steps"] if s["current"])
        assert "Do this next" in body
        # The current step's WHY is on the page — the reason the panel exists.
        # Escaped: the copy carries apostrophes, which Jinja renders as `&#39;`.
        assert markupsafe.escape(current["why"])[:40] in body

    def test_a_completed_chain_graduates_instead_of_disappearing(self, seeded_app, monkeypatch):
        """The old path deleted itself once done, taking the guidance with it
        exactly when a second admin inherited the instance. It now collapses
        to a summary row that reopens the list."""
        real = admin_dashboard.resolve_journey

        def _complete():
            journey = real()
            for s in journey["setup"]["steps"]:
                s.update(done=True, current=False, state="done", failed=False)
            journey["setup"].update(
                complete=True,
                done_count=journey["setup"]["total"],
            )
            return journey

        monkeypatch.setattr(admin_dashboard, "resolve_journey", _complete)
        body = seeded_app["client"].get("/admin", headers=_auth(seeded_app["admin_token"])).text
        assert "This instance is set up" in body
        # Still reachable — every step is still in the DOM, behind the summary.
        assert 'data-step="verify"' in body
        # ...and the panel no longer claims the setup is unfinished.
        assert "Set up this instance" not in body


@pytest.fixture(autouse=True)
def _fresh_cache():
    admin_dashboard.invalidate_cache()
    yield
    admin_dashboard.invalidate_cache()


class TestEveryStepLandsWhereItsButtonSays:
    """A step's CTA is a promise about where the click goes.

    `verify` shipped saying "Simulate a person" with `href="/admin/access"`,
    which is the Groups workspace — Simulate is a sibling LENS on that path
    (`?lens=simulate`), so the one button whose entire purpose is "see the
    instance as they see it" opened the grant editor instead. The done-state
    sibling had it too: "Manage packages" shared the open state's href and
    opened the Tables lens, a page about something else. Structural, not a
    copy review: the pairs below are (CTA text, required href substring), so
    a renamed lens or a moved page fails here.
    """

    # CTA phrase → what its href must contain for the phrase to be true.
    # Each state is checked against ITS OWN destination: `cta` against
    # `href`, `done_cta` against `done_href` — sharing one href is what made
    # the done row's "Manage packages" open the Tables lens.
    _PROMISES = {
        "Simulate a person": "lens=simulate",
        "Manage packages": "/admin/data-packages",
        "Manage people": "/admin/users",
    }

    def test_a_cta_naming_a_destination_carries_it(self, seeded_app):
        from app.services.admin_dashboard import resolve_journey

        steps = resolve_journey()["setup"]["steps"]
        assert steps, "the journey must have steps to check"
        for step in steps:
            for key, href_key in (("cta", "href"), ("done_cta", "done_href")):
                phrase = (step.get(key) or "").strip()
                required = self._PROMISES.get(phrase)
                if not required:
                    continue
                href = step.get(href_key) or ""
                assert required in href, (
                    f"step {step.get('key')!r}: {key} says {phrase!r} but {href_key} is "
                    f"{href!r} — it must carry {required!r} or the button lies"
                )

    def test_a_done_step_keeps_its_own_destination(self, seeded_app):
        """`done_href` defaults to `href`, so a step that needs no second
        destination is unaffected — but the key must always be present, or the
        template's `s.done_href` silently renders an empty link."""
        from app.services.admin_dashboard import resolve_journey

        for step in resolve_journey()["setup"]["steps"]:
            assert step.get("done_href"), f"step {step.get('key')!r} has no done_href"

    def test_the_verify_step_opens_the_simulate_lens(self, seeded_app):
        """The specific regression, pinned by name so the fix is legible."""
        from app.services.admin_dashboard import resolve_journey

        verify = {s["key"]: s for s in resolve_journey()["setup"]["steps"]}["verify"]
        assert verify["cta"] == "Simulate a person"
        assert verify["href"] == "/admin/access?lens=simulate"
