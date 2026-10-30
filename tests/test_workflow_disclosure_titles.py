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
    assert 'in the artifact “Ten” (art-10).' in texts[1]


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
    assert out["disclosure"] == {"acknowledgements_required": [], "blocked": []}
    assert out["checks"][0]["message"] == ""
