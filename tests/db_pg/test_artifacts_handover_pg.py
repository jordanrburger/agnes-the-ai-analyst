from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only

BASE = "/api/admin/artifacts"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def world(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Artifacts are Postgres-only (A3 ratchet)")
    from src.repositories import users_repo

    users_repo().create(id="new1", email="new1@test.com", name="New One")
    users_repo().create(id="new2", email="new2@test.com", name="New Two")
    client = seeded_app_both["client"]
    owner = _auth(seeded_app_both["analyst_token"])

    def make(n: int) -> list[str]:
        return [
            client.post("/api/artifacts", json={"markdown": f"# Doc {i}"}, headers=owner).json()["id"] for i in range(n)
        ]

    return {
        "c": client,
        "admin": _auth(seeded_app_both["admin_token"]),
        "owner": owner,
        "make": make,
    }


def _reassign(w, ids=None, to="new1", **extra):
    body = {"from_user_id": "analyst1", "new_owner_user_id": to, **extra}
    if ids is not None:
        body["artifact_ids"] = ids
    return w["c"].post(f"{BASE}/reassign", json=body, headers=w["admin"])


def _outcomes(response) -> dict[str, str]:
    assert response.status_code == 200, response.text
    return {r["artifact_id"]: r["outcome"] for r in response.json()["results"]}


def _generation(artifact_id: str) -> int:
    from src.repositories import artifacts_repo

    return artifacts_repo().get(artifact_id)["share_generation"]


def _transfer_rows(artifact_id: str) -> int:
    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action="artifact.ownership.transfer", resource=artifact_id, limit=50)
    return len(rows)


def test_partial_success_then_retry_with_the_same_ids_writes_nothing_twice(world):
    a, b = world["make"](2)
    ids = [a, b, "art_missing"]
    first = _reassign(world, ids)
    assert _outcomes(first) == {a: "moved", b: "moved", "art_missing": "failed"}
    assert (first.json()["moved"], first.json()["failed"]) == (2, 1)
    generation, rows = _generation(a), _transfer_rows(a)

    second = _reassign(world, ids)
    assert _outcomes(second) == {a: "already_owned", b: "already_owned", "art_missing": "failed"}
    assert _generation(a) == generation
    assert _transfer_rows(a) == rows == 1


def test_a_drain_retried_after_a_lost_response_selects_only_what_is_still_owned(world):
    ids = world["make"](3)
    first = _reassign(world)
    assert set(_outcomes(first)) == set(ids) and first.json()["next_after"] is None
    retry = _reassign(world)
    assert retry.json()["results"] == [] and retry.json()["remaining_owned"] == 0


def test_a_drain_larger_than_one_batch_continues_through_next_after(world, monkeypatch):
    monkeypatch.setattr("app.api.artifacts_handover.DRAIN_BATCH", 2)
    ids = world["make"](5)
    seen, after, calls = [], None, 0
    while True:
        extra = {"after": after} if after else {}
        body = _reassign(world, **extra).json()
        seen += [r["artifact_id"] for r in body["results"]]
        after, calls = body["next_after"], calls + 1
        if not after:
            break
    assert sorted(seen) == sorted(ids) and calls == 3 and body["remaining_owned"] == 0


def test_an_artifact_already_owned_by_the_target_causes_no_write_and_no_workflow_handover(world, monkeypatch):
    (a,) = world["make"](1)
    moved = world["c"].post(
        f"{BASE}/{a}/transfer-ownership", json={"new_owner_user_id": "new1"}, headers=world["admin"]
    )
    assert moved.status_code == 200
    generation, rows = _generation(a), _transfer_rows(a)
    calls = []
    monkeypatch.setattr("src.workflows.lifecycle.handover_in", lambda *args, **kw: calls.append(args) or {})

    response = _reassign(world, [a])
    assert _outcomes(response) == {a: "already_owned"}
    assert calls == [] and _generation(a) == generation and _transfer_rows(a) == rows


def test_an_artifact_another_admin_moved_first_is_owner_changed(world):
    (a,) = world["make"](1)
    world["c"].post(f"{BASE}/{a}/transfer-ownership", json={"new_owner_user_id": "new2"}, headers=world["admin"])
    assert _outcomes(_reassign(world, [a])) == {a: "owner_changed"}


def test_a_trashed_artifact_named_by_id_is_refused(world):
    a, b = world["make"](2)
    assert world["c"].delete(f"/api/artifacts/{a}", headers=world["owner"]).status_code == 204
    assert _outcomes(_reassign(world, [a, b])) == {a: "trashed", b: "moved"}


def test_the_target_deactivated_between_items_stops_the_rest(world, monkeypatch):
    from app.api import artifacts_handover as mod
    from src.repositories import users_repo

    ids = sorted(world["make"](3))
    real = mod.transfer_ownership_locked

    def deactivate_after_first(*args, **kwargs):
        out = real(*args, **kwargs)
        users_repo().update(id="new1", active=False, deactivated_at=datetime.now(UTC))
        return out

    monkeypatch.setattr(mod, "transfer_ownership_locked", deactivate_after_first)
    response = _reassign(world, ids)
    assert _outcomes(response) == {ids[0]: "moved", ids[1]: "new_owner_inactive", ids[2]: "new_owner_inactive"}
    assert response.json()["remaining_owned"] == 2


def test_audience_exceeded_on_one_item_is_reported_with_its_gap_and_the_loop_continues(world, monkeypatch):
    a, b, c = sorted(world["make"](3))
    real = __import__("src.artifacts.audience", fromlist=["audience_covers"]).audience_covers
    monkeypatch.setattr(
        "src.artifacts.audience.audience_covers",
        lambda pub, **kw: False if pub["id"] == b else real(pub, **kw),
    )
    response = _reassign(world, [a, b, c])
    assert _outcomes(response) == {a: "moved", b: "failed", c: "moved"}
    error = next(r["error"] for r in response.json()["results"] if r["artifact_id"] == b)
    assert error["error"] == "audience_exceeded"


def test_an_unexpected_error_in_one_item_does_not_stop_the_others_and_warning_errors_never_unmove(world, monkeypatch):
    from app.api import artifacts_handover as mod
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    a, b, c = sorted(world["make"](3))
    real = mod.transfer_ownership_locked

    def boom_on_b(repo, artifact_id, *args, **kwargs):
        if artifact_id == b:
            raise RuntimeError("boom")
        return real(repo, artifact_id, *args, **kwargs)

    def broken(*args, **kwargs):
        raise RuntimeError("no context")

    monkeypatch.setattr(mod, "transfer_ownership_locked", boom_on_b)
    monkeypatch.setattr("src.artifacts.handover_warnings.handover_warnings", broken)
    monkeypatch.setattr(ArtifactsPgRepository, "handover_rows", broken)
    response = _reassign(world, [a, b, c])
    assert _outcomes(response) == {a: "moved", b: "failed", c: "moved"}
    assert next(r["error"]["error"] for r in response.json()["results"] if r["artifact_id"] == b) == "internal"
    assert next(r["warnings"] for r in response.json()["results"] if r["artifact_id"] == a) == []


def test_an_exhausted_request_budget_reports_not_attempted_and_a_drain_cursor(world, monkeypatch):
    from app.api import artifacts_handover as mod

    ids = sorted(world["make"](3))
    real = mod.transfer_ownership_locked
    clock = [0.0]

    def slow(*args, **kwargs):
        out = real(*args, **kwargs)
        clock[0] += 1.0
        return out

    monkeypatch.setattr(mod, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(mod, "transfer_ownership_locked", slow)
    monkeypatch.setattr(mod, "_budget_s", lambda: 0.1)
    explicit = _reassign(world, ids)
    assert _outcomes(explicit) == {ids[0]: "moved", ids[1]: "not_attempted", ids[2]: "not_attempted"}

    drained = _reassign(world, to="new2")
    assert drained.json()["moved"] == 1 and drained.json()["next_after"] == drained.json()["results"][0]["artifact_id"]


def test_an_empty_id_list_is_refused_and_not_treated_as_a_drain(world):
    assert _reassign(world, []).status_code == 422


def test_an_unknown_or_inactive_target_moves_nothing(world):
    from src.repositories import users_repo

    (a,) = world["make"](1)
    assert _reassign(world, [a], to="ghost").status_code == 422
    users_repo().update(id="new2", active=False, deactivated_at=datetime.now(UTC))
    assert _reassign(world, [a], to="new2").status_code == 422
    assert _transfer_rows(a) == 0 and _outcomes(_reassign(world, [a])) == {a: "moved"}


def test_the_lists_show_deactivated_owners_and_warning_counts(world):
    from src.repositories import users_repo

    world["make"](2)
    users_repo().update(id="analyst1", active=False, deactivated_at=datetime.now(UTC))
    owners = world["c"].get(f"{BASE}/deactivated-owners", headers=world["admin"]).json()
    assert [o["owner"]["id"] for o in owners["data"]] == ["analyst1"]
    assert owners["data"][0]["artifact_count"] == 2 and owners["data"][0]["can_reassign"] is True
    owned = world["c"].get(f"{BASE}/owned-by/analyst1", headers=world["admin"]).json()
    assert owned["artifact_count"] == 2 and len(owned["data"]) == 2 and owned["warning_counts"] == {}
    assert world["c"].get(f"{BASE}/owned-by/ghost", headers=world["admin"]).status_code == 404


def test_an_agent_surface_credential_is_refused_by_reassign_and_the_reads_need_admin(world):
    from tests.db_pg.test_artifact_admin_surface_pg import _connector_token

    (a,) = world["make"](1)
    refused = world["c"].post(
        f"{BASE}/reassign",
        json={"from_user_id": "analyst1", "new_owner_user_id": "new1", "artifact_ids": [a]},
        headers=_connector_token(),
    )
    assert refused.status_code == 403
    assert world["c"].get(f"{BASE}/deactivated-owners", headers=world["owner"]).status_code == 403


def _hold_transcript_access(user_id: str) -> None:
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=f"Compliance {user_id}", description="test", created_by="test")
    user_group_members_repo().add_member(user_id=user_id, group_id=group["id"], source="admin", added_by="test")
    right = ResourceType.TRANSCRIPT_ACCESS.value
    resource_grants_repo().create(group_id=group["id"], resource_type=right, resource_id=right, assigned_by="test")


@pytest.fixture
def content_admin_mode(world, super_admin_on):
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="root1", email="root@test.com", name="Root")
    super_admin_on(["root@test.com"])
    world["root"] = _auth(create_access_token("root1", "root@test.com"))
    return world


def test_a_protected_owners_artifacts_need_a_super_admin_but_the_list_still_loads(content_admin_mode):
    w = content_admin_mode
    (a,) = w["make"](1)
    _hold_transcript_access("analyst1")
    refused = w["c"].post(f"{BASE}/{a}/transfer-ownership", json={"new_owner_user_id": "new1"}, headers=w["admin"])
    assert refused.status_code == 403
    assert _outcomes(_reassign(w, [a])) == {a: "forbidden"}
    listing = w["c"].get(f"{BASE}/owned-by/analyst1", headers=w["admin"])
    assert listing.status_code == 200 and listing.json()["can_reassign"] is False
    allowed = w["c"].post(
        f"{BASE}/reassign", json={"from_user_id": "analyst1", "new_owner_user_id": "new1"}, headers=w["root"]
    )
    assert allowed.status_code == 200 and allowed.json()["moved"] == 1


def test_cli_deactivate_with_an_unknown_or_inactive_target_deactivates_nobody(world, cli_client_both):
    from src.repositories import users_repo

    invoke = cli_client_both["invoke"]
    world["make"](1)
    unknown = invoke(["admin", "deactivate", "analyst1", "--reassign-artifacts-to", "ghost"])
    assert unknown.exit_code == 1
    users_repo().update(id="new2", active=False, deactivated_at=datetime.now(UTC))
    inactive = invoke(["admin", "deactivate", "analyst1", "--reassign-artifacts-to", "new2"])
    assert inactive.exit_code == 1
    assert users_repo().get_by_id("analyst1")["active"] is True


def _warning_codes(result: dict) -> set[str]:
    return {w["code"] for w in result["warnings"]}


def test_a_moved_artifact_reports_the_agent_content_grant_of_its_old_owner(world):
    from src.repositories import agents_repo, artifact_agent_content_grants_repo

    (a,) = world["make"](1)
    agents_repo().create(id="agt_g", owner_user_id="analyst1", name="Bot", slug="g-bot")
    artifact_agent_content_grants_repo().grant(a, "agt_g", "analyst1")
    result = _reassign(world, [a]).json()["results"][0]
    assert result["outcome"] == "moved" and "agent_content_grants" in _warning_codes(result)


def test_a_refused_shared_artifact_still_carries_its_warnings(world, monkeypatch):
    from src.repositories import artifacts_repo

    (a,) = world["make"](1)
    artifacts_repo().set_data_settings(a, data_mode="shared", data_identity_user_id="new2")
    monkeypatch.setattr("src.artifacts.audience.audience_covers", lambda pub, **kw: False)
    result = _reassign(world, [a]).json()["results"][0]
    assert result["outcome"] == "failed"
    assert {"live_data", "shared_audience"} <= _warning_codes(result)


def test_a_drain_with_a_spent_budget_still_attempts_one_artifact(world, monkeypatch):
    monkeypatch.setattr("app.api.artifacts_handover._budget_s", lambda: 0.0)
    ids = sorted(world["make"](2))
    body = _reassign(world).json()
    assert body["moved"] == 1 and body["next_after"] == body["results"][0]["artifact_id"]
    assert body["remaining_owned"] == 1 and ids[0] == body["next_after"]


def test_the_request_budget_is_capped_at_sixty_seconds(monkeypatch):
    from app.api import artifacts_handover as mod

    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: 999)
    assert mod._budget_s() == 60.0


def test_a_trashed_refusal_from_the_transfer_core_is_a_trashed_outcome(monkeypatch):
    from fastapi import HTTPException

    from app.api import artifacts_handover as mod

    def refuse(*args, **kwargs):
        raise HTTPException(status_code=409, detail={"error": "artifact_trashed", "message": "in the trash"})

    monkeypatch.setattr(mod, "transfer_ownership_locked", refuse)
    outcome, error, handover, _ = mod._transfer_one(object(), {"id": "admin1"}, "art1", "analyst1", "new1")
    assert (outcome, error["error"], handover) == ("trashed", "artifact_trashed", None)


class _Lookups:
    def __init__(self, active: bool = True, approved: bool = True):
        self._active, self._approved = active, approved

    def user_active(self, user_id):
        return self._active

    def author_approved(self, user_id):
        return self._approved

    def status_enabled(self):
        return True


def test_the_warning_codes_follow_the_artifacts_live_data_setup():
    from src.artifacts.handover_warnings import handover_warnings

    def codes(row, lookups=None):
        return {w["code"] for w in handover_warnings(row, lookups or _Lookups())}

    assert codes({"data_mode": "none"}) == set()
    assert codes({"data_mode": "viewer"}) == {"live_data"}
    assert codes({"data_mode": "shared", "data_identity_user_id": "x"}, _Lookups(active=False)) == {
        "live_data",
        "shared_identity_inactive",
        "shared_audience",
    }
    assert codes({"data_mode": "viewer"}, _Lookups(approved=False)) == {"live_data", "viewer_author_not_approved"}
    assert codes({"data_mode": "none", "expiry_reminder_agent_id": "agt"}) == {"expiry_reminder_agent"}


def test_viewer_author_approval_follows_activity_and_the_authors_group(world):
    from src.artifacts.handover_warnings import Lookups
    from src.artifacts.viewer_authors import authors_group_id
    from src.repositories import user_group_members_repo, users_repo

    group = authors_group_id()
    user_group_members_repo().add_member("new1", group, source="admin", added_by="test")
    assert Lookups().author_approved("new1") is True
    user_group_members_repo().remove_member("new1", group)
    assert Lookups().author_approved("new1") is False
    user_group_members_repo().add_member("new1", group, source="admin", added_by="test")
    users_repo().update(id="new1", active=False, deactivated_at=datetime.now(UTC))
    assert Lookups().author_approved("new1") is False


def test_results_for_artifacts_never_reached_carry_no_warning_list(world, monkeypatch):
    from app.api import artifacts_handover as mod
    from src.repositories import users_repo

    ids = sorted(world["make"](2))
    real = mod.transfer_ownership_locked

    def deactivate_after_first(*args, **kwargs):
        out = real(*args, **kwargs)
        users_repo().update(id="new1", active=False, deactivated_at=datetime.now(UTC))
        return out

    monkeypatch.setattr(mod, "transfer_ownership_locked", deactivate_after_first)
    results = _reassign(world, ids).json()["results"]
    assert results[0]["warnings"] == [] and results[1]["warnings"] is None


def test_the_workflow_flag_and_the_pin_warning_need_no_object_store(world, monkeypatch):
    from src.artifacts.handover_warnings import handover_warnings
    from src.repositories import artifacts_repo, workflows_repo

    (a,) = world["make"](1)
    with artifacts_repo().engine.begin() as conn:
        workflows_repo().create_in(conn, a, "analyst1", 1)
    row = artifacts_repo().handover_rows([a])[a]
    assert row["is_workflow"] is True

    def no_store():
        raise AssertionError("the warning helpers must not touch the object store")

    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", no_store)
    codes = {w["code"] for w in handover_warnings(row, _Lookups())}
    assert "workflow" in codes

    pin = {
        "data_mode": "viewer",
        "owner_user_id": "analyst1",
        "created_by_context": {"source": "chat_pin", "user_id": "analyst1", "query_key": "k"},
    }
    plain = {**pin, "created_by_context": {"source": "api"}}
    elsewhere = {**pin, "owner_user_id": "someone"}
    assert "owner_only_pin" in {w["code"] for w in handover_warnings(pin, _Lookups())}
    assert "owner_only_pin" not in {w["code"] for w in handover_warnings(plain, _Lookups())}
    assert "owner_only_pin" not in {w["code"] for w in handover_warnings(elsewhere, _Lookups())}


def test_cli_reassign_of_named_artifacts_succeeds_while_others_remain_with_the_source(world, cli_client_both):
    a, _b = world["make"](2)
    invoke = cli_client_both["invoke"]
    done = invoke(["admin", "artifacts", "reassign", "--from", "analyst1", "--to", "new1", "--artifact", a])
    assert done.exit_code == 0, done.output
    as_json = invoke(
        ["admin", "artifacts", "reassign", "--from", "analyst1", "--to", "new1", "--artifact", a, "--json"]
    )
    assert as_json.exit_code == 0, as_json.output
    everything = invoke(["admin", "artifacts", "reassign", "--from", "analyst1", "--to", "new1"])
    assert everything.exit_code == 0, everything.output


def test_an_artifact_missing_from_the_readability_lookup_is_treated_as_hidden(world, monkeypatch):
    world["make"](2)
    monkeypatch.setattr("app.api.artifacts_handover._title_view", lambda *args, **kwargs: {})
    owned = world["c"].get(f"{BASE}/owned-by/analyst1", headers=world["admin"]).json()
    assert [row["details_hidden"] for row in owned["data"]] == [True, True]
    assert owned["warning_counts"] == {} and owned["hidden_count"] == 2


def test_the_cli_continuation_hint_quotes_a_cursor_with_a_pipe(capsys):
    from cli.commands.admin_artifacts import _more_hint

    _more_hint({"has_more": True, "next_cursor": "2026-01-01T00:00:00+00:00|abc"})
    assert "--cursor '2026-01-01T00:00:00+00:00|abc'" in capsys.readouterr().out


def _deactivate(user_id: str) -> None:
    from src.repositories import users_repo

    users_repo().update(id=user_id, active=False, deactivated_at=datetime.now(UTC))


def test_a_content_admin_hands_a_deactivated_owners_artifact_to_themselves_and_sees_everything(
    content_admin_mode, monkeypatch
):
    w = content_admin_mode
    a, b, c = sorted(w["make"](3))
    _deactivate("analyst1")
    single = w["c"].post(f"{BASE}/{a}/transfer-ownership", json={"new_owner_user_id": "admin1"}, headers=w["admin"])
    assert single.status_code == 200 and single.json()["owner_user_id"] == "admin1"
    assert single.json()["title"] and "title_hidden" not in single.json()

    listed = w["c"].get(f"{BASE}/owned-by/analyst1", headers=w["admin"]).json()
    assert listed["can_reassign"] is True and listed["hidden_count"] == 0
    assert all(row["details_hidden"] is False and row["title"] and row["status"] for row in listed["data"])

    monkeypatch.setattr("src.artifacts.audience.audience_covers", lambda pub, **kw: pub["id"] != c)
    results = {r["artifact_id"]: r for r in _reassign(w, to="admin1").json()["results"]}
    assert results[b]["outcome"] == "moved" and results[b]["title"] and results[b]["warnings"] == []
    assert results[c]["outcome"] == "failed" and results[c]["error"]["error"] == "audience_exceeded"
    assert "details_hidden" not in results[c]["error"] and results[c]["title"]


def test_a_content_admin_is_refused_an_active_owners_artifact_single_and_bulk(content_admin_mode):
    w = content_admin_mode
    a, b = w["make"](2)
    single = w["c"].post(f"{BASE}/{a}/transfer-ownership", json={"new_owner_user_id": "new1"}, headers=w["admin"])
    assert single.status_code == 403 and single.json()["detail"]["error"] == "super_admin_required"
    bulk = _reassign(w, [b]).json()
    assert bulk["moved"] == 0 and bulk["results"][0]["outcome"] == "forbidden"
    assert bulk["results"][0]["title_hidden"] is True and bulk["results"][0]["details_hidden"] is True
    listing = w["c"].get(f"{BASE}/owned-by/analyst1", headers=w["admin"]).json()
    assert listing["can_reassign"] is False and listing["hidden_count"] == 2
    assert all(row["details_hidden"] and row["status"] is None and row["warnings"] is None for row in listing["data"])
    allowed = w["c"].post(f"{BASE}/{a}/transfer-ownership", json={"new_owner_user_id": "new1"}, headers=w["root"])
    assert allowed.status_code == 200


def test_an_owner_reactivated_between_items_makes_the_rest_forbidden(content_admin_mode, monkeypatch):
    from app.api import artifacts_handover as mod
    from src.repositories import users_repo

    w = content_admin_mode
    ids = sorted(w["make"](3))
    _deactivate("analyst1")
    real = mod.transfer_ownership_locked

    def reactivate_after_first(*args, **kwargs):
        out = real(*args, **kwargs)
        users_repo().update(id="analyst1", active=True, deactivated_at=None)
        return out

    monkeypatch.setattr(mod, "transfer_ownership_locked", reactivate_after_first)
    outcomes = _outcomes(_reassign(w, ids, to="admin1"))
    assert outcomes == {ids[0]: "moved", ids[1]: "forbidden", ids[2]: "forbidden"}


def test_read_access_revoked_before_the_locked_step_hides_a_forbidden_result(content_admin_mode, monkeypatch):
    from app.api import artifacts_handover as mod
    from src.repositories import artifacts_repo

    w = content_admin_mode
    (a,) = w["make"](1)
    with artifacts_repo().engine.begin() as conn:
        artifacts_repo().replace_user_grants(conn, a, {"admin1": "read"}, actor_id="analyst1")
    real = mod.transfer_ownership_locked

    def revoke_first(*args, **kwargs):
        with artifacts_repo().engine.begin() as conn:
            artifacts_repo().replace_user_grants(conn, a, {}, actor_id="analyst1")
        return real(*args, **kwargs)

    monkeypatch.setattr(mod, "transfer_ownership_locked", revoke_first)
    result = _reassign(w, [a]).json()["results"][0]
    assert result["outcome"] == "forbidden" and result["details_hidden"] is True and result["title"] is None


def test_a_stale_deactivated_at_on_an_active_account_does_not_make_it_a_leaver(content_admin_mode):
    from src.repositories import users_repo

    w = content_admin_mode
    (a,) = w["make"](1)
    users_repo().update(id="analyst1", active=True, deactivated_at=datetime.now(UTC))
    single = w["c"].post(f"{BASE}/{a}/transfer-ownership", json={"new_owner_user_id": "new1"}, headers=w["admin"])
    assert single.status_code == 403
    assert w["c"].get(f"{BASE}/deactivated-owners", headers=w["admin"]).json()["data"] == []


def test_a_read_only_grant_on_a_leavers_artifact_still_gets_the_full_single_transfer_body(content_admin_mode):
    from src.repositories import artifacts_repo

    w = content_admin_mode
    (a,) = w["make"](1)
    with artifacts_repo().engine.begin() as conn:
        artifacts_repo().replace_user_grants(conn, a, {"admin1": "read"}, actor_id="analyst1")
    before = artifacts_repo().get(a)
    _deactivate("analyst1")
    response = w["c"].post(f"{BASE}/{a}/transfer-ownership", json={"new_owner_user_id": "new1"}, headers=w["admin"])
    body = response.json()
    assert response.status_code == 200 and body["title"] and "title_hidden" not in body
    assert body["owner_user_id"] == "new1" and body["expiry_reminder_agent_id"] is None
    assert body["share_generation"] == artifacts_repo().get(a)["share_generation"] == before["share_generation"] + 1


def test_unreached_results_stay_hidden_when_a_leaver_visibility_ends_mid_batch(content_admin_mode, monkeypatch):
    from types import SimpleNamespace

    from app.api import artifacts_handover as mod
    from src.repositories import users_repo

    w = content_admin_mode
    ids = sorted(w["make"](3))
    _deactivate("analyst1")
    real = mod.transfer_ownership_locked
    clock = [0.0]

    def reactivate_and_spend_the_budget(*args, **kwargs):
        out = real(*args, **kwargs)
        users_repo().update(id="analyst1", active=True, deactivated_at=None)
        clock[0] += 1.0
        return out

    monkeypatch.setattr(mod, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(mod, "_budget_s", lambda: 0.1)
    monkeypatch.setattr(mod, "transfer_ownership_locked", reactivate_and_spend_the_budget)
    results = _reassign(w, ids, to="admin1").json()["results"]
    assert results[0]["outcome"] == "moved" and results[0]["title"] and results[0]["details_hidden"] is False
    for row in results[1:]:
        assert row["outcome"] == "not_attempted" and row["details_hidden"] is True and row["title"] is None


def test_moving_a_workflow_records_what_the_handover_ended_on_both_admin_routes(world):
    import json

    from src.repositories import artifacts_repo, audit_repo, workflows_repo

    a, b = world["make"](2)
    with artifacts_repo().engine.begin() as conn:
        for artifact_id in (a, b):
            workflows_repo().create_in(conn, artifact_id, "analyst1", 1)
    single = world["c"].post(
        f"{BASE}/{a}/transfer-ownership", json={"new_owner_user_id": "new1"}, headers=world["admin"]
    )
    assert single.status_code == 200, single.text
    assert _outcomes(_reassign(world, [b])) == {b: "moved"}
    for artifact_id, by in ((a, "admin"), (b, "admin_bulk")):
        rows, _ = audit_repo().query(action="workflow.handover", resource=artifact_id, limit=5)
        params = [json.loads(r["params"]) if isinstance(r["params"], str) else r["params"] for r in rows]
        assert [(p["by"], p["new_owner_user_id"]) for p in params] == [(by, "new1")], artifact_id
        assert {"authority_epoch", "approvals_voided", "consents_lapsed", "deputies_removed"} <= set(params[0])
