# ruff: noqa: F811
from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.artifacts import certified_entries
from src.artifacts.errors import ArtifactError, InsufficientLevel
from src.artifacts.queries import parse_manifest
from tests.artifacts.test_certified_entries import (  # noqa: F401
    BOUND_NEW_SQL,
    ENTRY,
    NEW_SQL,
    VIEWER,
    FakeResult,
    _artifact,
    access,
    audience,
    catalog,
    certified,
    limits,
    live,
    repos,
    runner,
    store,
    svc,
    sync_states,
    two_tables,
)
from tests.artifacts.test_certified_entries import SQL as FIRST_SQL
from tests.artifacts.test_certified_input_entries import (  # noqa: F401
    MISSING,
    NO_ID,
    PLAIN_SQL,
    _refresh,
    _standing,
    joined,
    switch,
)
from tests.artifacts.test_certified_input_entries import pub as viewer_pub  # noqa: F401
from tests.artifacts.test_fetch_live import cache, registry, upstream  # noqa: F401
from tests.artifacts.test_verified_numbers import _metric_governance_on  # noqa: F401

BOUND_FIRST_SQL = FIRST_SQL.replace("$n", "3")


@pytest.fixture
def report(svc, repos, certified, live, runner, two_tables, monkeypatch):
    monkeypatch.setattr(live, "next_allowed_at", lambda artifact, viewer=None: None)
    certified["check"](certified["certify"]())
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    live.refresh_shared(pub, actor_user_id="u1")
    return pub


def _set(svc, pub, **choices) -> list[dict]:
    return svc.set_data_settings(actor={"id": "u1"}, artifact_id=pub["id"], certified_locks=choices)["certified_locks"]


def _publish(svc, pub, queries, **fields):
    return svc.submit_version(
        **{
            "actor": {"id": "u1"},
            "artifact_id": pub["id"],
            "content": {"html": "<p>b</p>"},
            "note": None,
            "base_version": 1,
            "title": None,
            "design_system_ref": None,
            "queries": queries,
            **fields,
        }
    )


def _locks(svc, pub) -> list[dict]:
    return svc.data_settings(pub["id"])["certified_locks"]


def _shown(live, pub) -> tuple:
    snapshot = live.snapshot(pub, "big")
    verification = snapshot["verification"]
    return snapshot["rows"], verification["status"], verification["reason"], verification["behind"]


def test_a_locked_entry_keeps_its_definition_until_it_is_unlocked(svc, repos, certified, live, runner, report):
    (lock,) = _set(svc, report, big=True)
    assert (lock["behind"], lock["revoked"], lock["in_use"]) == (False, False, True)
    assert "SELECT" not in json.dumps(_locks(svc, report))
    assert repos["pub"].get(report["id"])["share_generation"] == report["share_generation"]
    assert _shown(live, report) == ([[1]], "verified", None, False)
    assert live.snapshot(report, "big")["verification"]["locked"] is True

    certified["change"](NEW_SQL)
    assert _shown(live, report) == ([[1]], "unverified", "locked_to_earlier_definition", True)
    certified["certify"]()
    assert _set(svc, report, big=True)[0]["certification_id"] == lock["certification_id"]
    live.refresh_shared(report, actor_user_id="u1")
    assert {call["sql"] for call in runner.calls} == {BOUND_FIRST_SQL}
    assert _shown(live, report) == ([[1]], "unverified", "locked_to_earlier_definition", True)
    assert repos["data"].get(report["id"], "big")["evidence"]["certification_id"] == lock["certification_id"]
    assert live.auto_refresh_candidates(report) == []

    assert _set(svc, report, big=False) == []
    assert _shown(live, report) == ([], "lapsed", "certification_superseded", False)
    runner.results[BOUND_NEW_SQL] = FakeResult(columns=["total"], rows=[[7]])
    live.refresh_shared(report, actor_user_id="u1")
    assert live.snapshot(report, "big")["rows"] == [[7]]


def test_a_revoked_lock_withholds_its_rows_and_can_still_be_unlocked(svc, certified, live, report):
    _set(svc, report, big=True)
    certified["repo"].revoke_active(certified["query"]["id"], "u1", "wrong")
    certified["recertify"](NEW_SQL)
    assert _shown(live, report) == ([], "lapsed", "certification_revoked", True)
    entry = certified_entries.version_locks(live.manifest(report))["big"]
    (lock,) = _locks(svc, report)
    assert (entry["behind"], entry["revoked"]) == (lock["behind"], lock["revoked"]) == (True, True)
    assert "unlock" in live.snapshot(report, "big")["last_error"]
    with pytest.raises(ArtifactError) as refused:
        _publish(svc, report, [dict(ENTRY)])
    assert refused.value.code == "certified_query_not_certified" and "unlock" in refused.value.hint
    _publish(svc, report, [])
    assert _locks(svc, report)[0]["in_use"] is False
    assert _set(svc, report, big=False) == _set(svc, report, big=False) == []
    assert _shown(live, {**report, "head_version": 1})[2] == "certification_superseded"


def test_publishing_locks_keeps_and_unlocks(svc, repos, certified, live, store, report):
    first = certified["repo"].newest_active_certifications([certified["query"]["id"]])[certified["query"]["id"]]
    _publish(svc, report, [{**ENTRY, "lock": True}])
    (lock,) = _locks(svc, report)
    stored = store.objects[repos["pub"].get_version(report["id"], 2)["queries_key"]].decode()
    assert '"lock"' not in stored and "SELECT" not in stored

    certified["recertify"](NEW_SQL, [{"name": "n", "type": "int", "max": 1}])
    _publish(svc, report, [{**ENTRY, "lock": True}], base_version=2)
    _publish(svc, report, None, base_version=3)
    pin = live.manifest(repos["pub"].get(report["id"])).get("big").pin
    assert pin["certification_id"] == lock["certification_id"] == first["id"]
    assert _locks(svc, report)[0]["certification_id"] == first["id"]
    assert certified_entries.fresh(live.manifest({**report, "head_version": 1}).get("big")).locked

    with pytest.raises(ArtifactError):
        _publish(svc, report, [{**ENTRY, "lock": False}], base_version=4)
    assert len(_locks(svc, report)) == 1
    _publish(svc, report, [{**ENTRY, "params": {"n": 1}, "lock": False}], base_version=4)
    assert _locks(svc, report) == []


@pytest.mark.parametrize(
    "entry",
    [
        {**ENTRY, "lock": "yes"},
        {"name": "s", "sql": "SELECT 1", "lock": True},
        {"name": "m", "metric": "revenue", "time_range": {"last": "30d"}, "lock": True},
    ],
)
def test_a_lock_is_a_boolean_on_a_certified_entry_only(svc, report, entry):
    with pytest.raises(ArtifactError) as refused:
        _publish(svc, report, [entry])
    assert refused.value.code == "invalid_queries"
    assert "lock" in refused.value.findings[0]["error"]


def _during_upload(svc, monkeypatch, act) -> None:
    upload = svc._upload_version_blobs

    def uploading(**kwargs):
        upload(**kwargs)
        act()

    monkeypatch.setattr(svc, "_upload_version_blobs", uploading)


def _nothing_published(svc, repos, pub) -> bool:
    return _locks(svc, pub) == [] and repos["pub"].get_version(pub["id"], 2) is None


def test_a_publish_whose_query_moved_changes_nothing(svc, repos, certified, report, monkeypatch):
    _during_upload(svc, monkeypatch, lambda: certified["recertify"](NEW_SQL))
    with pytest.raises(ArtifactError) as refused:
        _publish(svc, report, [{**ENTRY, "lock": True}])
    assert (refused.value.code, refused.value.status) == ("certification_moved", 409)
    assert _nothing_published(svc, repos, report)


def test_a_publisher_who_lost_access_during_the_upload_locks_nothing(svc, repos, report, monkeypatch):
    def lose_access():
        def refuse(*_args):
            raise InsufficientLevel("this change needs the manage level")

        monkeypatch.setattr(svc, "_reauthorize", refuse)

    _during_upload(svc, monkeypatch, lose_access)
    with pytest.raises(InsufficientLevel):
        _publish(svc, report, [{**ENTRY, "lock": True}])
    assert _nothing_published(svc, repos, report)


def test_a_version_that_does_not_become_the_head_locks_nothing(svc, repos, report, monkeypatch):
    monkeypatch.setattr(repos["pub"], "recompute_head", lambda conn, artifact_id, **kwargs: 1)
    _publish(svc, report, [{**ENTRY, "lock": True}])
    assert _locks(svc, report) == []


def test_an_agent_content_editor_cannot_lock(svc, report, monkeypatch):
    from src.artifacts.content_access import ArtifactContentAccess

    def refuse(*_args):
        raise InsufficientLevel("this change needs the manage level")

    monkeypatch.setattr(ArtifactContentAccess, "require_edit", lambda *_args: None)
    monkeypatch.setattr(svc, "_reauthorize", refuse)
    with pytest.raises(InsufficientLevel):
        _publish(svc, report, [{**ENTRY, "lock": True}])
    with pytest.raises(InsufficientLevel):
        _set(svc, report, big=True)
    assert _locks(svc, report) == []


def test_a_lock_keeps_running_while_governance_is_off(svc, certified, live, runner, report, monkeypatch):
    _set(svc, report, big=True)
    monkeypatch.setattr("app.instance_config.get_metric_governance_enabled", lambda: False)
    certified["recertify"](NEW_SQL)
    ran = len(runner.calls)
    live.refresh_shared(report, actor_user_id="u1")
    assert [call["sql"] for call in runner.calls[ran:]] == [BOUND_FIRST_SQL]
    assert _shown(live, report) == ([[1]], "unverified", "feature_disabled", True)
    assert _set(svc, report, big=False) == []
    with pytest.raises(ArtifactError) as refused:
        _set(svc, report, big=True)
    assert refused.value.code == "feature_disabled"


def test_a_behind_lock_keeps_the_reason_of_its_result(svc, repos, certified, live, report):
    _set(svc, report, big=True)
    certified["recertify"](NEW_SQL)
    query, now = live.manifest(report).get("big"), datetime.now(UTC)
    row = repos["data"].get(report["id"], "big")

    def reason(at=now, **changed):
        out = certified_entries.evaluate(query, row={**row, **changed}, has_object=True, now=at, mode="shared")
        assert (out["locked"], out["behind"], out["check_health"]) == (True, True, None)
        return out["reason"]

    assert reason() == "locked_to_earlier_definition"
    assert reason(truncated=True) == "row_cap_exceeded"
    assert reason(at=now + timedelta(hours=40)) == "data_too_old"
    assert reason(evidence={**row["evidence"], "unverified": "missing_column"}) == "missing_column"


@pytest.mark.parametrize("unlock", [False, True])
def test_the_commit_fence_knows_the_lock(svc, repos, certified, live, runner, report, monkeypatch, unlock):
    _set(svc, report, big=True)
    run = runner.run

    def meanwhile(sql, **kwargs):
        monkeypatch.setattr(runner, "run", run)
        certified["recertify"](NEW_SQL)
        if unlock:
            _set(svc, report, big=False)
        return FakeResult(rows=[[5]])

    monkeypatch.setattr(runner, "run", meanwhile)
    live.refresh_shared(report, actor_user_id="u1")
    shown = live.snapshot(report, "big")
    if unlock:
        assert (shown["rows"], shown["verification"]["reason"]) == ([], "certification_superseded")
    else:
        assert (shown["rows"], shown["verification"]["reason"]) == ([[5]], "locked_to_earlier_definition")


def test_an_entry_resolves_only_with_its_artifact(svc, repos, certified, live, report, monkeypatch):
    other = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    _set(svc, report, big=True)
    reads = []
    real = certified["repo"].certifications
    monkeypatch.setattr(certified["repo"], "certifications", lambda ids: reads.append(ids) or real(ids))
    with certified_entries.run_scope():
        mine, theirs = (live.manifest(p).get("big") for p in (report, other))
        assert [certified_entries.current(q).locked for q in (mine, theirs)] == [True, False]
        assert certified_entries.current(replace(mine, certified={**mine.certified, "params": {"n": 4}})).locked
    assert [len(ids) for ids in reads] == [1, 0]
    with pytest.raises(RuntimeError, match="without its artifact"):
        certified_entries.fresh(parse_manifest(live._stored_manifest(report)).get("big"))


def test_an_unlocked_entry_is_not_held_back_by_the_cadence(svc, certified, live, runner, report, monkeypatch):
    real = type(live).next_allowed_at
    monkeypatch.setattr(live, "next_allowed_at", lambda artifact, viewer=None: real(live, artifact, viewer))
    _set(svc, report, big=True)
    certified["change"](NEW_SQL)
    certified["certify"]()
    assert live.next_allowed_at(report) is not None
    _set(svc, report, big=False)
    assert live.next_allowed_at(report) is None
    runner.results[BOUND_NEW_SQL] = FakeResult(columns=["total"], rows=[[7]])
    live.refresh_shared(report, actor_user_id="u1")
    assert live.snapshot(report, "big")["rows"] == [[7]]
    assert live.next_allowed_at(report) is not None


def test_data_approvals_judge_the_tables_of_the_locked_version(svc, repos, certified, live, report, monkeypatch):
    from src.artifacts.data_approvals import prepare_manifest, version_tables

    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: live)
    monkeypatch.setattr(repos["pub"], "has_data_approvals", lambda artifact_id: True)
    _set(svc, report, big=True)
    certified["change"](NEW_SQL.replace("FROM subs", "FROM orders"))
    certified["certify"]()

    def tables():
        (version,) = repos["pub"].list_versions(report["id"])
        prepared = prepare_manifest(repos["pub"], report["id"], 1, live.manifest(report))
        return version_tables(report["id"], version), prepared[1]

    assert tables() == (["subs_tbl"], ["subs_tbl"])
    _set(svc, report, big=False)
    assert tables() == (["orders_tbl"], ["orders_tbl"])


def test_the_number_of_locks_is_bounded_and_only_certified_entries_lock(svc, report, monkeypatch):
    with pytest.raises(ArtifactError) as refused:
        _set(svc, report, other=True)
    assert refused.value.code == "not_a_certified_entry"
    both = [dict(ENTRY), {**ENTRY, "name": "again"}]
    _publish(svc, report, both)
    _set(svc, report, big=True)
    monkeypatch.setattr("src.artifacts.service.MAX_CERTIFIED_LOCKS", 1)
    with pytest.raises(ArtifactError) as refused:
        _set(svc, report, again=True)
    assert (refused.value.code, refused.value.status) == ("too_many_certified_locks", 409)


def test_a_locked_entry_keeps_its_mcp_inputs(svc, live, viewer_pub, joined, upstream, switch, runner):
    _refresh(live, viewer_pub)
    _set(svc, viewer_pub, big=True)
    assert live.snapshot(viewer_pub, "big", viewer=VIEWER)["rows"] == [[1]]
    joined["recertify"](PLAIN_SQL)
    snapshot = live.snapshot(viewer_pub, "big", viewer=VIEWER)
    assert (snapshot["rows"], snapshot["verification"]["reason"]) == ([[1]], "locked_to_earlier_definition")
    assert "JOIN issues" in runner.calls[-1]["sql"] and len(upstream.calls) == 1
    switch["on"] = False
    off = live.snapshot(viewer_pub, "big", viewer=VIEWER)
    assert (off["rows"], off["verification"]["reason"]) == ([], "feature_disabled")
    switch["on"] = True
    _set(svc, viewer_pub, big=False)
    assert live.snapshot(viewer_pub, "big", viewer=VIEWER) is None


def test_a_locked_entry_names_a_missing_input_column(svc, live, viewer_pub, joined, upstream):
    _set(svc, viewer_pub, big=True)
    joined["recertify"](PLAIN_SQL)
    upstream.answer = NO_ID
    assert _standing(_refresh(live, viewer_pub)["verification"]) == MISSING
    verification = live.snapshot(viewer_pub, "big", viewer=VIEWER)["verification"]
    assert _standing(verification) == MISSING and verification["behind"] is True


def test_locking_a_name_again_for_another_query_replaces_the_lock(svc, certified, live, report, pg_engine):
    _set(svc, report, big=True)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO certified_queries (id, slug, title, question, sql, parameters, inputs, definition, "
                "definition_hash, canon_version, created_by, owner_user_id) SELECT 'q2', 'second', title, question, "
                "sql, parameters, inputs, definition, definition_hash, canon_version, created_by, owner_user_id "
                "FROM certified_queries WHERE slug = 'big_values'"
            )
        )
    certified["repo"].certify(
        query_id="q2",
        expected_definition_hash=certified["query"]["definition_hash"],
        owner_user_id="svc",
        reference_params={"n": 1},
        expected_result={"columns": ["total"], "rows": [[1]]},
        tolerance={},
        certified_by="u1",
        admin_override=False,
    )
    _publish(svc, report, [{**ENTRY, "certified_query": "second"}])
    assert _locks(svc, report)[0]["in_use"] is False
    (lock,) = _set(svc, report, big=True)
    assert (lock["certified_query_slug"], lock["in_use"]) == ("second", True)
    assert not certified_entries.fresh(live.manifest({**report, "head_version": 1}).get("big")).locked


def test_publish_lock_choices_are_listed_for_the_card_and_the_audit():
    from app.api.artifacts import _lock_params
    from app.chat.approval_preview import build_artifact_preview

    queries = [{"name": f"q{n}", "certified_query": "s", "lock": n != 29} for n in range(30)]
    assert _lock_params(queries)["certified_locks"] == {q["name"]: q["lock"] for q in queries}
    assert _lock_params([dict(ENTRY)]) == {}
    preview = build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": "x", "html": "<p>a</p>", "queries": queries}, None
    )
    assert "q28" in preview["facts"][0]["value"] and preview["facts"][1]["value"] == "q29"
    assert "cannot lock back" in preview["warnings"][0]
