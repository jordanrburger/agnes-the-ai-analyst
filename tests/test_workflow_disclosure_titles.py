from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from app.api import workflows_authority as api
from app.auth.session_principal import AgentPrincipal
from src.workflows import activation as act
from src.workflows import readiness as rd

TAIL = "Anyone who can open that artifact could read the shared data."


def _report(pairs: list[dict], acknowledged: set[str] | None = None) -> dict:
    run = rd._Run("wf", datetime.now(UTC))
    report = rd.ReadinessReport("wf", 1, "d", False, 1)
    required = [p for p in pairs if p["source"].get("kind")]
    blocked = [p for p in pairs if not p["source"].get("kind")]
    definition = {"bindings": {}}
    rd._disclosure_checks(
        run,
        report,
        {
            "acknowledgements_required": [{**p, "source": dict(p["source"])} for p in required],
            "blocked": [{**p, "source": dict(p["source"])} for p in blocked],
        },
        acknowledged or set(),
        definition,
    )
    report.checks = run.checks
    return report.public()


def _p(source_kind: str | None, source_value: str | None, artifact_id: str) -> dict:
    return {
        "source": {"kind": source_kind, "value": source_value},
        "destination": {"kind": "artifact", "value": artifact_id},
    }


def _repo(monkeypatch, artifacts: dict[str, dict]):
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: SimpleNamespace(get=artifacts.get))


def _art(artifact_id: str, title: str = "Weekly\n report", **extra) -> dict:
    return {"id": artifact_id, "title": title, "owner_user_id": "o", "status": "active", **extra}


def _level(allowed: set[str]):
    return lambda user, artifact: "read" if artifact["id"] in allowed else None


def _by_code(out: dict, code: str) -> list[dict]:
    return [c for c in out["checks"] if c["code"] == code]


def test_a_reader_sees_the_title_in_text_and_the_matching_check(monkeypatch):
    _repo(monkeypatch, {"art-1": _art("art-1")})
    monkeypatch.setattr(api, "effective_level", _level({"art-1"}))
    source = _report([_p("agnes_table", "orders", "art-1")])
    pair_id = source["disclosure"]["acknowledgements_required"][0]["pair_id"]
    out = api._with_artifact_titles(source, object())
    text = out["disclosure"]["acknowledgements_required"][0]["text"]
    assert text == f"Data from the table orders may be shared in the artifact “Weekly report” (art-1). {TAIL}"
    assert out["disclosure"]["acknowledgements_required"][0]["pair_id"] == pair_id
    assert _by_code(out, "disclosure_unacknowledged")[0]["message"].endswith(text)


def test_the_report_is_copied_and_each_viewer_gets_their_own_text(monkeypatch):
    _repo(monkeypatch, {"art-1": _art("art-1")})
    source = _report([_p("agnes_table", "orders", "art-1")])
    before = repr(source)
    monkeypatch.setattr(api, "effective_level", _level({"art-1"}))
    reader = api._with_artifact_titles(source, object())
    monkeypatch.setattr(api, "effective_level", _level(set()))
    other = api._with_artifact_titles(source, object())
    assert repr(source) == before
    assert other == source
    assert "Weekly report" in reader["disclosure"]["acknowledgements_required"][0]["text"]
    assert "Weekly report" not in repr(other)


def test_a_source_that_contains_the_destination_phrase_keeps_its_own_text(monkeypatch):
    _repo(monkeypatch, {"art-1": _art("art-1")})
    monkeypatch.setattr(api, "effective_level", _level({"art-1"}))
    source = _report([_p("collection", "Notes in the artifact art-1.", "art-1")])
    text = api._with_artifact_titles(source, object())["disclosure"]["acknowledgements_required"][0]["text"]
    assert text.startswith("Data from the collection Notes in the artifact art-1. may be shared in the artifact")
    assert "in the artifact “Weekly report” (art-1). Anyone" in text


def test_a_source_quoting_another_pairs_sentence_does_not_change_that_pairs_check(monkeypatch):
    _repo(monkeypatch, {"art-1": _art("art-1")})
    monkeypatch.setattr(api, "effective_level", _level({"art-1"}))
    first = _p("agnes_table", "orders", "art-1")
    quoted = rd._describe_pair({**first, "source": first["source"]})
    second = _p("collection", quoted, "art-2")
    out = api._with_artifact_titles(_report([first, second]), object())
    messages = [c["message"] for c in _by_code(out, "disclosure_unacknowledged")]
    assert any("\u201cWeekly report\u201d" in m for m in messages)
    untouched = [m for m in messages if m.startswith("the owner has to acknowledge this: Data from the collection")]
    assert len(untouched) == 1 and "\u201cWeekly report\u201d" not in untouched[0].split(" may be shared ")[0]
    assert untouched[0].endswith(f"in the artifact art-2. {TAIL}")


def test_a_blocked_pair_with_an_unavailable_source_gets_the_title_in_both_places(monkeypatch):
    _repo(monkeypatch, {"art-1": _art("art-1")})
    monkeypatch.setattr(api, "effective_level", _level({"art-1"}))
    out = api._with_artifact_titles(_report([_p(None, None, "art-1")]), object())
    text = out["disclosure"]["blocked"][0]["text"]
    assert text == "artifact “Weekly report” (art-1) may see None (unspecified)"
    assert _by_code(out, "disclosure_blocked")[0]["message"].endswith(text)


def test_ids_that_share_a_prefix_are_titled_separately(monkeypatch):
    _repo(monkeypatch, {"art-1": _art("art-1", "One"), "art-10": _art("art-10", "Ten")})
    monkeypatch.setattr(api, "effective_level", _level({"art-10"}))
    out = api._with_artifact_titles(
        _report([_p("agnes_table", "a", "art-1"), _p("agnes_table", "b", "art-10")]), object()
    )
    texts = [p["text"] for p in out["disclosure"]["acknowledgements_required"]]
    assert "in the artifact art-1. " in texts[0] and "One" not in texts[0]
    assert "in the artifact “Ten” (art-10)." in texts[1]


def test_a_restricted_agent_sees_a_title_only_inside_its_intersection(monkeypatch):
    _repo(monkeypatch, {"art-1": _art("art-1")})
    source = _report([_p("agnes_table", "orders", "art-1")])

    def agent(intersection):
        return AgentPrincipal(
            session_id="s", agent_id="a", owner_user_id="u", owner_email="x@example.com", intersection=intersection
        )

    inside = api._with_artifact_titles(source, agent({"artifact": frozenset({"art-1"})}))
    assert "Weekly report" in inside["disclosure"]["acknowledgements_required"][0]["text"]
    assert api._with_artifact_titles(source, agent({})) == source


def test_a_trashed_destination_shows_only_the_id_to_a_non_owner(monkeypatch):
    _repo(monkeypatch, {"art-1": _art("art-1", status="trashed")})
    monkeypatch.setattr("app.artifacts.access._live_level", lambda user, artifact: "read")
    source = _report([_p("agnes_table", "orders", "art-1")])
    assert api._with_artifact_titles(source, object()) == source


def test_the_not_ready_answer_is_titled_for_a_reader(monkeypatch):
    _repo(monkeypatch, {"art-1": _art("art-1")})
    monkeypatch.setattr(api, "effective_level", _level({"art-1"}))
    report = rd.ReadinessReport("wf", 1, "d", False, 1)
    run = rd._Run("wf", datetime.now(UTC))
    rd._disclosure_checks(
        run,
        report,
        {"acknowledgements_required": [_p("agnes_table", "orders", "art-1")], "blocked": []},
        set(),
        {"bindings": {}},
    )
    report.checks = run.checks
    detail = api._http(act.NotReady(report), viewer={}, user=object()).detail
    assert (
        "\u201cWeekly report\u201d (art-1)" in detail["readiness"]["disclosure"]["acknowledgements_required"][0]["text"]
    )
    assert (
        "\u201cWeekly report\u201d (art-1)" in _by_code(detail["readiness"], "disclosure_unacknowledged")[0]["message"]
    )
    assert "Weekly report" not in report.disclosure["acknowledgements_required"][0]["text"]


def test_an_acknowledged_check_keeps_its_recorded_provenance_message(monkeypatch):
    _repo(monkeypatch, {"art-1": _art("art-1")})
    monkeypatch.setattr(api, "effective_level", _level({"art-1"}))
    source = _report([_p("agnes_table", "orders", "art-1")])
    pair_id = source["disclosure"]["acknowledgements_required"][0]["pair_id"]
    message = "acknowledged by Alice when version 3 was activated on 2026-10-29"
    source["checks"] = [
        {"code": "disclosure_acknowledged", "message": message, "subject": pair_id},
    ]
    out = api._with_artifact_titles(source, object())
    assert out["checks"][0]["message"] == message
    assert "Weekly report" in out["disclosure"]["acknowledgements_required"][0]["text"]


def test_the_reduced_deputy_view_stays_blank():
    out = api._reduced_readiness(
        {
            "artifact_id": "art-1",
            "version_number": 1,
            "ready": False,
            "readiness_state": "needs_attention",
            "authority_epoch": 1,
            "checks": [{"code": "c", "status": "red", "kind": "local", "message": "x"}],
            "duration_ms": 0,
            "probed_connections": 0,
            "blocking_count": 0,
            "to_confirm_count": 0,
            "probe_scope": "local",
        }
    )
    assert out["disclosure"] == {"acknowledgements_required": [], "blocked": [], "acknowledgements": []}
    assert out["checks"][0]["message"] == ""


def _required_report(pairs: list[dict], acknowledged: set[str]) -> rd.ReadinessReport:
    run = rd._Run("wf", datetime.now(UTC))
    report = rd.ReadinessReport("wf", 1, "d", False, 1)
    rd._disclosure_checks(run, report, {"acknowledgements_required": pairs, "blocked": []}, acknowledged, {})
    report.checks = run.checks
    return report


def _codes(report: rd.ReadinessReport) -> list[tuple[str, str | None]]:
    return [(c.code, c.subject) for c in report.checks]


def test_one_acknowledgement_per_destination_names_every_source():
    pairs = [_p("agnes_table", t, art) for art in ("art-1", "art-2") for t in ("orders", "vendors", "lines")]
    report = _required_report(pairs, set())
    groups = report.disclosure["acknowledgements"]
    assert len(groups) == 2 and [len(g["pair_ids"]) for g in groups] == [3, 3]
    assert (
        groups[0]["text"]
        == f"Data from the tables orders, vendors and lines may be shared in the artifact art-1. {TAIL}"
    )
    assert _codes(report) == [("disclosure_unacknowledged", g["acknowledgement_id"]) for g in groups]
    assert {p["acknowledgement_id"] for p in report.disclosure["acknowledgements_required"]} == {
        g["acknowledgement_id"] for g in groups
    }


def test_a_destination_is_acknowledged_by_its_id_or_by_every_one_of_its_pairs():
    pairs = [_p("agnes_table", "orders", "art-1"), _p("collection", "col-1", "art-1")]
    group = _required_report(pairs, set()).disclosure["acknowledgements"][0]
    by_id = _required_report(pairs, {group["acknowledgement_id"]})
    by_pairs = _required_report(pairs, set(group["pair_ids"]))
    one_pair = _required_report(pairs, {group["pair_ids"][0]})
    assert [c.code for c in by_id.checks] == ["disclosure_acknowledged"]
    assert [c.code for c in by_pairs.checks] == ["disclosure_acknowledged"]
    assert [c.code for c in one_pair.checks] == ["disclosure_unacknowledged"]


def test_a_table_added_later_needs_a_new_acknowledgement():
    before = [_p("agnes_table", "orders", "art-1")]
    old = _required_report(before, set()).disclosure["acknowledgements"][0]["acknowledgement_id"]
    after = _required_report([*before, _p("agnes_table", "salaries", "art-1")], {old})
    assert after.disclosure["acknowledgements"][0]["acknowledgement_id"] != old
    assert [c.code for c in after.checks] == ["disclosure_unacknowledged"]


def test_an_uploaded_table_is_named_by_its_file(monkeypatch):
    rows = {
        "collection_col_1_ax_invoices_f67": {
            "id": "collection_col_1_ax_invoices_f67",
            "name": "collection_col_1_ax_invoices_f67",
            "source_type": "collection",
            "description": "Uploaded file ax_invoices in collection Axentra",
        },
        "collection_col_2_ax_invoices_a11": {
            "id": "collection_col_2_ax_invoices_a11",
            "name": "collection_col_2_ax_invoices_a11",
            "source_type": "collection",
            "description": "Uploaded file ax_invoices in collection Other",
        },
        "collection_col_1_ax_vendors_b22": {
            "id": "collection_col_1_ax_vendors_b22",
            "name": "collection_col_1_ax_vendors_b22",
            "source_type": "collection",
            "description": "Uploaded file ax_vendors in collection Axentra",
        },
    }
    monkeypatch.setattr("src.repositories.table_registry_repo", lambda: SimpleNamespace(get=rows.get))
    pairs = [_p("agnes_table", table, "art-1") for table in rows]
    report = _required_report(pairs, set())
    text = report.disclosure["acknowledgements"][0]["text"]
    assert text.startswith(
        "Data from the tables ax_invoices (collection_col_1_ax_invoices_f67), "
        "ax_invoices (collection_col_2_ax_invoices_a11) and ax_vendors may be shared"
    )
    assert report.disclosure["acknowledgements_required"][2]["source"] == {
        "kind": "agnes_table",
        "value": "collection_col_1_ax_vendors_b22",
        "label": "ax_vendors",
    }


def test_mixed_sources_read_as_one_sentence():
    pairs = [_p("agnes_table", "orders", "art-1"), _p("web", "example.com", "art-1"), _p("web", "acme.io", "art-1")]
    text = _required_report(pairs, set()).disclosure["acknowledgements"][0]["text"]
    assert text == (
        f"Data from the table orders and content from the web pages example.com and acme.io may be shared "
        f"in the artifact art-1. {TAIL}"
    )


def test_only_a_reader_gets_the_destination_title_and_who_can_open_it(monkeypatch):
    artifacts = {"art-1": _art("art-1")}
    monkeypatch.setattr(
        "src.repositories.artifacts_repo",
        lambda: SimpleNamespace(get=artifacts.get, user_grants_for=lambda artifact_id: []),
    )
    monkeypatch.setattr(
        "app.web.artifact_page_state.artifact_shared_with",
        lambda repo, artifact_id: [{"id": "g1", "name": "Finance", "level": "read", "is_everyone": False}],
    )
    monkeypatch.setattr(api, "effective_level", _level({"art-1"}))
    source = _report([_p("agnes_table", "orders", "art-1")])
    group = api._with_artifact_titles(source, object())["disclosure"]["acknowledgements"][0]
    assert group["destination_title"] == "Weekly report"
    assert group["destination_sharing"] == {"level": "groups", "groups": ["Finance"], "people": None}
    monkeypatch.setattr(api, "effective_level", _level(set()))
    assert api._with_artifact_titles(source, object()) == source


def test_a_reader_sees_the_title_in_the_destination_and_its_check(monkeypatch):
    _repo(monkeypatch, {"art-1": _art("art-1")})
    monkeypatch.setattr(api, "effective_level", _level({"art-1"}))
    source = _report([_p("agnes_table", "orders", "art-1"), _p("agnes_table", "vendors", "art-1")])
    out = api._with_artifact_titles(source, object())
    text = out["disclosure"]["acknowledgements"][0]["text"]
    assert (
        text == f"Data from the tables orders and vendors may be shared in the artifact “Weekly report” (art-1). {TAIL}"
    )
    assert _by_code(out, "disclosure_unacknowledged")[0]["message"].endswith(text)


def test_pairs_recorded_at_an_earlier_activation_still_count():
    pairs = [_p("agnes_table", "orders", "art-1"), _p("agnes_table", "vendors", "art-1")]
    report = _required_report(pairs, set())
    recorded = [
        {"pair_id": p["pair_id"], "acknowledged_by": "", "at": "2026-11-01T10:00:00+00:00"}
        for p in report.disclosure["acknowledgements_required"]
    ]
    report.current_activation_id = "a-1"
    report.active_snapshot = {"id": "a-1", "version_number": 1, "definition_digest": "d", "acknowledgements": recorded}
    act._show_recorded_acknowledgements(report)
    assert [c.code for c in report.checks] == ["disclosure_acknowledged"]
    assert report.checks[0].message == "acknowledged by the owner when version 1 was activated on 2026-11-01"
    report.active_snapshot["acknowledgements"] = recorded[:1]
    partial = _required_report(pairs, set())
    partial.current_activation_id = "a-1"
    partial.active_snapshot = report.active_snapshot
    act._show_recorded_acknowledgements(partial)
    assert [c.code for c in partial.checks] == ["disclosure_unacknowledged"]


def test_a_version_test_lists_each_destination_once(monkeypatch):
    from src.workflows.engine import console

    snapshot = {
        "acknowledgements": [
            {"pair_id": "pair_a", "text": "orders to art-1", "acknowledgement_text": "orders and vendors to art-1"},
            {"pair_id": "pair_b", "text": "vendors to art-1", "acknowledgement_text": "orders and vendors to art-1"},
            {"pair_id": "pair_c", "text": "an older run's pair"},
        ]
    }
    monkeypatch.setattr("src.repositories.workflow_activations_repo", lambda: SimpleNamespace(get=lambda _id: snapshot))
    out = console._version_test({"activation_id": "a-1"}, {"activation_state": "test"})
    assert out == {
        "version_test": True,
        "disclosure_not_acknowledged": ["orders and vendors to art-1", "an older run's pair"],
    }


def test_only_an_unchanged_disclosure_is_offered_for_reuse():
    kept = {
        "pair_id": "pair_a",
        "source": {"kind": "table", "value": "t"},
        "destination": {"kind": "slack"},
        "text": "one",
    }
    moved = {
        "pair_id": "pair_b",
        "source": {"kind": "table", "value": "u"},
        "destination": {"kind": "slack"},
        "text": "two",
    }
    added = {
        "pair_id": "pair_c",
        "source": {"kind": "table", "value": "v"},
        "destination": {"kind": "email"},
        "text": "three",
    }
    report = SimpleNamespace(
        active_snapshot={"acknowledgements": [kept, {**moved, "text": "older wording"}]},
        disclosure={
            "acknowledgements_required": [kept, moved, added],
            "acknowledgements": [
                {"acknowledgement_id": "ack_1", "pair_ids": ["pair_a"]},
                {"acknowledgement_id": "ack_2", "pair_ids": ["pair_b"]},
                {"acknowledgement_id": "ack_3", "pair_ids": ["pair_c"]},
            ],
        },
    )
    assert act.reusable_acknowledgements(report) == ["ack_1"]
    assert act.reusable_acknowledgements(SimpleNamespace(active_snapshot=None, disclosure={})) == []
