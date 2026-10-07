from __future__ import annotations

from pathlib import Path

import pytest

from app.auth.session_principal import AgentPrincipal


class _StubAgentsRepo:
    def __init__(self, state):
        self.state = state

    def get_by_id(self, agent_id):
        agent = self.state["agent"]
        return agent if agent and agent["id"] == agent_id else None

    def get_scope(self, agent_id):
        return list(self.state["scope"])


def _agent_row(**modes):
    row = {
        "id": "agent-alias",
        "owner_user_id": "owner-1",
        "deleted_at": None,
        "tables_mode": "all",
        "plugins_mode": "selected",
        "connections_mode": "all",
        "memory_mode": "all",
    }
    row.update(modes)
    return row


@pytest.fixture
def scope_state(monkeypatch):
    import src.agent_scope_intersection as mod

    state = {
        "agent": _agent_row(),
        "scope": [],
        "marketplaces": {"team"},
        "admins": set(),
        "grants": {"owner-1": {"team/p1"}},
    }
    monkeypatch.setattr("src.repositories.agents_repo", lambda: _StubAgentsRepo(state))
    monkeypatch.setattr(mod, "_marketplace_exists", lambda slug: slug in state["marketplaces"])
    monkeypatch.setattr(mod, "_is_user_admin", lambda uid, conn=None: uid in state["admins"])

    def _owner_ids(uid, rt, conn=None, owner_pkgs=None):
        if rt == "marketplace_plugin":
            return frozenset(state["grants"].get(uid, set()))
        return frozenset()

    monkeypatch.setattr(mod, "_owner_ids_for_type", _owner_ids)
    monkeypatch.setattr(mod, "_owner_package_ids", lambda uid, conn=None: frozenset())
    return state


def _plugin_row(item_id, granted_by=None):
    return {"item_type": "plugin", "item_id": item_id, "granted_by": granted_by}


def _authority():
    from src.agent_scope_intersection import resolve_agent_authority

    return resolve_agent_authority("agent-alias").get("marketplace_plugin", frozenset())


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("flea-0123abcd", "0123abcd"),
        ("curated-team/p1", "team/p1"),
        ("team/p1", "team/p1"),
        ("0123abcd", "0123abcd"),
        ("store/notes", "store/notes"),
        ("flea-", "flea-"),
        ("curated-/p1", "curated-/p1"),
        ("curated-team", "curated-team"),
        ("curated-team/", "curated-team/"),
        ("flea-mk/p1", "flea-mk/p1"),
    ],
)
def test_canonical_plugin_scope_id(scope_state, raw, expected):
    from src.agent_scope_intersection import canonical_plugin_scope_id

    assert canonical_plugin_scope_id(raw) == expected


def test_curated_alias_colliding_with_a_real_marketplace_keeps_its_canonical_meaning(scope_state):
    from src.agent_scope_intersection import canonical_plugin_scope_id

    scope_state["marketplaces"] = {"team", "curated-team"}
    assert canonical_plugin_scope_id("curated-team/p1") == "curated-team/p1"


def test_registry_failure_keeps_the_raw_id(scope_state, monkeypatch):
    import src.agent_scope_intersection as mod

    def _boom(slug):
        raise RuntimeError("registry down")

    monkeypatch.setattr(mod, "_marketplace_exists", _boom)
    assert mod.canonical_plugin_scope_id("curated-team/p1") == "curated-team/p1"


def test_builder_curated_listing_id_resolves_against_owner_grants(scope_state):
    scope_state["scope"] = [_plugin_row("curated-team/p1")]
    assert _authority() == frozenset({"team/p1"})


def test_canonical_curated_id_is_unaffected(scope_state):
    scope_state["scope"] = [_plugin_row("team/p1")]
    assert _authority() == frozenset({"team/p1"})


def test_curated_alias_does_not_widen_beyond_owner_grants(scope_state):
    scope_state["scope"] = [_plugin_row("curated-team/secret")]
    assert _authority() == frozenset()


def test_ambiguous_curated_alias_is_not_granted_under_both_meanings(scope_state):
    scope_state["marketplaces"] = {"team", "curated-team"}
    scope_state["grants"] = {"owner-1": {"team/p1", "curated-team/p1"}}
    scope_state["scope"] = [_plugin_row("curated-team/p1")]
    assert _authority() == frozenset({"curated-team/p1"})


def test_ambiguous_curated_alias_only_owner_holds_stripped_meaning_grants_nothing(scope_state):
    scope_state["marketplaces"] = {"team", "curated-team"}
    scope_state["grants"] = {"owner-1": {"team/p1"}}
    scope_state["scope"] = [_plugin_row("curated-team/p1")]
    assert _authority() == frozenset()


def test_alias_stops_resolving_when_owner_grant_is_revoked(scope_state):
    scope_state["scope"] = [_plugin_row("curated-team/p1")]
    assert _authority() == frozenset({"team/p1"})
    scope_state["grants"] = {"owner-1": set()}
    assert _authority() == frozenset()


def test_third_party_admin_alias_grant_stays_unconditioned_and_canonical(scope_state):
    scope_state["admins"] = {"admin1"}
    scope_state["grants"] = {"owner-1": set()}
    scope_state["scope"] = [_plugin_row("curated-team/p9", granted_by="admin1")]
    assert _authority() == frozenset({"team/p9"})


def test_admin_owner_alias_still_narrows_to_owner_grants(scope_state):
    scope_state["admins"] = {"owner-1"}
    scope_state["grants"] = {"owner-1": set()}
    scope_state["scope"] = [_plugin_row("curated-team/p1", granted_by="owner-1")]
    assert _authority() == frozenset()


def test_non_admin_third_party_alias_narrows_to_that_granter(scope_state):
    scope_state["grants"] = {"owner-1": set(), "other-1": {"team/p1"}}
    scope_state["scope"] = [
        _plugin_row("curated-team/p1", granted_by="other-1"),
        _plugin_row("curated-team/p2", granted_by="other-1"),
    ]
    assert _authority() == frozenset({"team/p1"})


def test_all_mode_ignores_scope_rows_and_passes_owner_set(scope_state):
    scope_state["agent"] = _agent_row(plugins_mode="all")
    scope_state["scope"] = [_plugin_row("curated-team/p1")]
    scope_state["grants"] = {"owner-1": {"team/p1", "team/p2"}}
    assert _authority() == frozenset({"team/p1", "team/p2"})


def test_agent_scope_filter_normalizes_plugin_aliases_only(scope_state):
    from src.agent_scope_intersection import agent_scope_filter

    scope_state["agent"] = _agent_row(connections_mode="selected")
    scope_state["scope"] = [
        _plugin_row("flea-0123abcd"),
        _plugin_row("curated-team/p1"),
        {"item_type": "connection", "item_id": "flea-src"},
    ]
    assert agent_scope_filter("agent-alias", "plugins_mode", "plugin") == frozenset({"0123abcd", "team/p1"})
    assert agent_scope_filter("agent-alias", "connections_mode", "connection") == frozenset({"flea-src"})


def test_agent_scope_filter_all_mode_is_still_none(scope_state):
    from src.agent_scope_intersection import agent_scope_filter

    scope_state["agent"] = _agent_row(plugins_mode="all")
    scope_state["scope"] = [_plugin_row("flea-0123abcd")]
    assert agent_scope_filter("agent-alias", "plugins_mode", "plugin") is None


def _install(entity_id, name, type_="plugin"):
    return {
        "id": entity_id,
        "owner_username": "someone",
        "name": name,
        "synthetic_name": f"store-{name}",
        "type": type_,
        "version": "0.1.0",
        "description": "",
    }


def _curated(slug, name):
    return {
        "marketplace_id": slug,
        "marketplace_slug": slug,
        "original_name": name,
        "prefixed_name": f"{slug}-{name}",
        "manifest_name": name,
        "version": "1.0.0",
        "raw": {},
        "plugin_dir": Path("/nonexistent") / slug / name,
    }


@pytest.fixture
def served_state(scope_state, monkeypatch):
    import src.marketplace_filter as mf

    scope_state["installs"] = [_install("ent1", "notes"), _install("ent2", "secrets")]
    monkeypatch.setattr(mf, "resolve_allowed_plugins", lambda conn, user: [_curated("team", "p1")])
    monkeypatch.setattr(mf, "required_plugin_keys", lambda conn, user_id: {("team", "p1")})

    class _Subs:
        def subscribed_set(self, user_id):
            return set()

    class _Installs:
        def list_for_user(self, user_id, granted_ids=()):
            assert user_id == "owner-1"
            return list(scope_state["installs"])

    monkeypatch.setattr(mf, "user_curated_subscriptions_repo", lambda: _Subs())
    monkeypatch.setattr(mf, "user_store_installs_repo", lambda: _Installs())
    return scope_state


def _principal(caller_user_id=None):
    from src.agent_scope_intersection import resolve_agent_authority

    return AgentPrincipal(
        session_id="chat_alias",
        agent_id="agent-alias",
        owner_user_id="owner-1",
        owner_email="owner@example.com",
        intersection=resolve_agent_authority("agent-alias"),
        caller_user_id=caller_user_id,
    )


def _served_names(principal):
    from src.marketplace_filter import resolve_user_marketplace

    return sorted(e["original_name"] for e in resolve_user_marketplace(None, principal))


def test_flea_listing_id_delivers_the_owners_store_install(served_state):
    served_state["scope"] = [_plugin_row("flea-ent1")]
    assert _served_names(_principal()) == ["notes"]


def test_curated_listing_id_delivers_the_curated_plugin(served_state):
    served_state["scope"] = [_plugin_row("curated-team/p1")]
    assert _served_names(_principal()) == ["p1"]


def test_shared_caller_receives_the_owners_attached_plugins(served_state):
    served_state["scope"] = [_plugin_row("flea-ent1"), _plugin_row("curated-team/p1")]
    assert _served_names(_principal(caller_user_id="second-user")) == ["notes", "p1"]


def test_flea_alias_for_an_uninstalled_entity_is_not_delivered(served_state):
    served_state["scope"] = [_plugin_row("flea-ent-not-installed")]
    assert _served_names(_principal()) == []


def test_flea_alias_store_bundle_does_not_leak_siblings(served_state):
    from src.marketplace_filter import resolve_user_marketplace

    served_state["installs"] = [_install("ent1", "notes", "skill"), _install("ent2", "secrets", "skill")]
    served_state["scope"] = [_plugin_row("flea-ent1")]
    served = resolve_user_marketplace(None, _principal())
    bundles = [e for e in served if e["source"] == "store-bundle"]
    assert len(bundles) == 1
    assert bundles[0]["bundle_entity_ids"] == ["ent1"]


def test_all_mode_agent_keeps_every_owner_plugin(served_state):
    served_state["agent"] = _agent_row(plugins_mode="all")
    served_state["grants"] = {"owner-1": {"team/p1"}}
    served_state["scope"] = [_plugin_row("flea-ent1")]
    assert _served_names(_principal()) == ["notes", "p1", "secrets"]
