# ruff: noqa: F811
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from app.services.passthrough_call import FORBIDDEN, NEEDS_CONNECTION, UPSTREAM_ERROR, PassthroughOutcome
from src.artifacts import certified_input_live
from src.artifacts.errors import ArtifactError
from src.semantic import certified_query_inputs as query_inputs
from tests.artifacts.test_certified_entries import (  # noqa: F401
    ENTRY,
    VIEWER,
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
)
from tests.artifacts.test_fetch_live import OTHER, cache, registry, upstream  # noqa: F401
from tests.artifacts.test_verified_numbers import _metric_governance_on  # noqa: F401

SQL = "SELECT s.amount, i.id FROM subs s JOIN issues i ON i.id > $n"
PLAIN_SQL = "SELECT SUM(amount) AS total FROM subs WHERE amount > $n"
BAD = PassthroughOutcome(UPSTREAM_ERROR, "upstream_failed", "down", source_id="src-gh")


def _input(tool: str = "search_issues") -> dict:
    return {
        "name": "issues",
        "source": "github",
        "tool": tool,
        "arguments": {},
        "rows_path": "items",
        "columns": [{"name": "id", "path": "id", "type": "BIGINT"}],
    }


@pytest.fixture
def switch(monkeypatch):
    state = {"on": True}
    monkeypatch.setattr(query_inputs, "enabled", lambda: state["on"])
    monkeypatch.setattr("app.auth.access.is_user_admin", lambda *_a, **_k: False)
    return state


@pytest.fixture
def joined(certified, registry, switch):
    certified["check"](certified["recertify"](SQL, inputs=[_input()]))
    return certified


@pytest.fixture
def pub(svc, repos, joined):
    return _artifact(svc, repos, mode="viewer", queries=[dict(ENTRY)])


def _refresh(live, pub, viewer=VIEWER) -> dict:
    return live.refresh_viewer(pub, viewer=viewer)["results"]["big"]


def _age(live, pub, cache, name: str) -> None:
    key = certified_input_live._key(pub, live.manifest(pub), VIEWER, name)
    entry = json.loads(cache.kv_get(key))
    entry["last_attempt_at"] = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    cache.kv_set(key, json.dumps(entry), ttl_s=3600)


def test_each_reader_gets_rows_fetched_with_their_own_sign_in(live, pub, upstream, runner, cache):
    before = datetime.now(UTC)
    assert _refresh(live, pub)["rows"] == [[1]]
    assert live.snapshot(pub, "big", viewer=OTHER) is None
    _refresh(live, pub, OTHER)
    assert [c["user"] for c in upstream.calls] == ["u2", "u1"]
    assert [c["user"]["id"] for c in runner.calls] == ["u2", "u1"]
    assert runner.calls[0]["inputs"]["issues"].rows == ((900001,), (900002,))

    snapshot = live.snapshot(pub, "big", viewer=VIEWER)
    verification = snapshot["verification"]
    assert snapshot["rows"] == [[1]] and snapshot["complete"] is True
    assert (verification["status"], verification["reason"]) == ("verified", None)
    assert datetime.fromisoformat(verification["data_as_of"]) < before
    assert snapshot["result_id"] is None
    assert not {"input_binding", "evidence"} & set(live.refresh_viewer(pub, viewer=VIEWER)["results"]["big"])
    assert len(upstream.calls) == 2


def test_a_reader_without_a_connection_sees_the_remedy_and_no_call_is_made(live, pub, upstream):
    _refresh(live, pub, OTHER)
    upstream.check = PassthroughOutcome(NEEDS_CONNECTION, "credential_missing", "connect", source_id="src-gh")
    assert _refresh(live, pub)["rows"] == []
    snapshot = live.snapshot(pub, "big", viewer=VIEWER)
    assert snapshot["rows"] == [] and snapshot["error_connection"] == "github"
    assert snapshot["refusal"]["kind"] == "needs_connection"
    assert snapshot["refusal"]["connect_url"].endswith("source=src-gh")
    assert [c["user"] for c in upstream.calls] == ["u1"]


def test_an_entry_with_inputs_follows_the_newest_certification(live, pub, joined, upstream, runner):
    _refresh(live, pub)
    joined["change"](SQL + " AND s.amount > 0", inputs=[_input()])
    withheld = live.snapshot(pub, "big", viewer=VIEWER)
    assert (withheld["rows"], withheld["verification"]["reason"]) == ([], "definition_changed")
    assert _refresh(live, pub)["rows"] == [] and len(upstream.calls) == 1

    joined["certify"]()
    assert live.snapshot(pub, "big", viewer=VIEWER) is None
    assert _refresh(live, pub)["rows"] == [[1]]
    assert len(upstream.calls) == 2 and "s.amount > 0" in runner.calls[-1]["sql"]


def test_a_certification_during_the_run_stores_no_rows(live, pub, joined, upstream):
    upstream.on_call = lambda: joined["recertify"](SQL + " AND s.amount > 0", inputs=[_input()])
    result = _refresh(live, pub)
    assert result["rows"] == [] and result["reason"] == "certification_superseded"


@pytest.mark.parametrize("change", ["grant_revoked", "credential_replaced", "signed_out"])
def test_rows_are_dropped_when_access_changes_between_the_run_and_the_serve(live, pub, upstream, registry, change):
    _refresh(live, pub)
    if change == "grant_revoked":
        upstream.check = PassthroughOutcome(FORBIDDEN, "grant_denied", "no grant", source_id="src-gh")
        snapshot = live.snapshot(pub, "big", viewer=VIEWER)
        assert snapshot["rows"] == [] and snapshot["refusal"]["kind"] == "forbidden"
        assert snapshot["verification"]["status"] == "unverified"
        return
    registry.tokens.delete("src-gh", "u2")
    if change == "credential_replaced":
        registry.tokens.upsert("src-gh", "u2", "access-new", refresh_token="refresh-new")
    assert live.snapshot(pub, "big", viewer=VIEWER) is None


def test_a_failed_input_drops_the_earlier_rows(live, pub, upstream, cache):
    _refresh(live, pub)
    _age(live, pub, cache, "big")
    upstream.answer = BAD
    live._interval = lambda _artifact: 60
    failed = _refresh(live, pub)
    assert failed["rows"] == [] and failed["error"] and failed["refreshed_at"] is None
    assert live.snapshot(pub, "big", viewer=VIEWER)["rows"] == []


def test_the_switch_off_withholds_rows_and_refuses_publishing(live, pub, svc, repos, switch, upstream):
    _refresh(live, pub)
    switch["on"] = False
    snapshot = live.snapshot(pub, "big", viewer=VIEWER)
    verification = snapshot["verification"]
    assert snapshot["rows"] == []
    assert (verification["status"], verification["reason"]) == ("unverified", "feature_disabled")
    for queries in (None, [dict(ENTRY)]):
        with pytest.raises(ArtifactError) as refused:
            svc.submit_version(
                actor={"id": "u1"},
                artifact_id=pub["id"],
                content={"html": "<p>b</p>"},
                note=None,
                base_version=1,
                title=None,
                design_system_ref=None,
                queries=queries,
            )
        assert (refused.value.code, refused.value.status) == ("feature_disabled", 422)


def test_the_switch_turned_off_during_the_run_stores_no_rows(live, pub, switch, upstream, runner):
    upstream.on_call = lambda: switch.update(on=False)
    assert _refresh(live, pub)["rows"] == []
    assert runner.calls == []


def test_shared_data_is_refused_at_create_publish_and_settings(svc, repos, pub, joined):
    def submit():
        svc.submit_version(
            actor={"id": "u1"},
            artifact_id=pub["id"],
            content={"html": "<p>b</p>"},
            note=None,
            base_version=1,
            title=None,
            design_system_ref=None,
        )

    def settings():
        svc.set_data_settings(
            actor={"id": "u1"}, artifact_id=pub["id"], data_mode="shared", data_identity_user_id="svc"
        )

    def create():
        svc.create(
            actor={"id": "u1"},
            title="t",
            content={"html": "<p>a</p>"},
            visibility="instance",
            instance_audience="everyone",
            comments_open=False,
            reader_menu=True,
            password=None,
            design_system_ref=None,
            queries=[dict(ENTRY)],
            data_settings={"data_mode": "shared", "data_identity_user_id": "svc"},
        )

    def refused(attempt) -> None:
        with pytest.raises(ArtifactError) as exc:
            attempt()
        assert (exc.value.code, exc.value.status) == ("input_needs_viewer_mode", 409)

    refused(settings)
    refused(create)
    repos["pub"].set_data_settings(pub["id"], data_mode="shared", data_identity_user_id="svc")
    refused(submit)


def test_a_shared_entry_that_gains_inputs_runs_and_serves_nothing(
    svc, repos, live, certified, registry, switch, upstream, runner
):
    certified["recertify"](PLAIN_SQL)
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    live.refresh_shared(pub, actor_user_id="u1")
    assert live.snapshot(pub, "big")["rows"] == [[1]]
    ran = len(runner.calls)
    certified["recertify"](SQL, inputs=[_input()])
    snapshot = live.snapshot(pub, "big")
    assert (snapshot["rows"], snapshot["verification"]["reason"]) == ([], "input_needs_viewer_mode")
    live.refresh_shared(pub, actor_user_id="u1", only=["big"])
    assert len(runner.calls) == ran and upstream.calls == []
    assert live.auto_refresh_candidates(pub) == []


def test_a_view_as_session_and_an_agent_never_fetch(live, pub, upstream, monkeypatch):
    from src.artifacts import agent_access
    from src.source_access.refusals import SourceAccessRefusal

    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *_a, **_k: None)
    with pytest.raises(ArtifactError) as missing:
        agent_access.read_query(pub, "big", level="read", viewer=VIEWER, live=live, schedule_review=False)
    assert missing.value.code == "no_snapshot"
    monkeypatch.setattr("src.source_access.principal.is_view_as", lambda _user: True)
    with pytest.raises(SourceAccessRefusal):
        live.refresh_viewer(pub, viewer=VIEWER)
    with pytest.raises(SourceAccessRefusal):
        live.snapshot(pub, "big", viewer=VIEWER)
    assert upstream.calls == []


def test_a_failing_entry_never_refetches_the_one_that_succeeded(svc, repos, live, joined, upstream, cache):
    from src.semantic import certified_query as binder

    stored = query_inputs.stored(query_inputs.normalize_inputs([_input("search_prs")]))
    specs = binder.normalize_parameters([{"name": "n", "type": "int"}])
    snapshot = binder.definition_snapshot(binder.parse_template(SQL).canonical_sql(), specs, None, stored)
    second = joined["repo"].create(
        slug="other",
        title="Other",
        question="q",
        sql=SQL,
        parameters=[{"name": "n", "type": "int"}],
        inputs=stored,
        metric_id=None,
        definition=snapshot,
        definition_hash=binder.hash_snapshot(snapshot),
        canon_version=binder.CANON_VERSION,
        created_by="u1",
    )
    joined["repo"].set_owner(second["id"], "svc")
    joined["repo"].certify(
        query_id=second["id"],
        expected_definition_hash=second["definition_hash"],
        owner_user_id="svc",
        reference_params={"n": 1},
        expected_result={"columns": ["amount"], "rows": [[1]]},
        tolerance={},
        certified_by="u1",
        admin_override=False,
    )
    both = [dict(ENTRY), {"name": "other", "certified_query": "other", "params": {"n": 3}}]
    pub = _artifact(svc, repos, mode="viewer", queries=both)
    upstream.answers = {"t-search_prs": BAD}
    results = live.refresh_viewer(pub, viewer=VIEWER)["results"]
    assert results["big"]["rows"] == [[1]] and results["other"]["error"]
    assert live.next_allowed_at(pub, VIEWER) is not None

    _age(live, pub, cache, "other")
    assert live.next_allowed_at(pub, VIEWER) is None
    results = live.refresh_viewer(pub, viewer=VIEWER)["results"]
    assert results["big"]["rows"] == [[1]]
    assert sorted(c["tool_id"] for c in upstream.calls) == ["t-search_issues", "t-search_prs", "t-search_prs"]
