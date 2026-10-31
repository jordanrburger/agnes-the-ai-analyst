from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from tests.db_pg._issue_helpers import auth, file_report, repo

pytestmark = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)

RUBRIC = "/api/admin/issue-triage/rubric"
ASSIGNED = "/api/issues/assigned"
TRACKER = {"id": "support", "name": "Support", "description": "Agnes itself is broken.", "kind": "support_tracker"}


class _Picks:
    def __init__(self) -> None:
        self.responder_id = "data"

    def factory(self, ai_config, *, model=None):
        picks = self

        class _Extractor:
            model = "instance-model"

            def extract_json(self, *_a, **_kw):
                return {"responder_id": picks.responder_id, "confidence": 0.9, "reason": "fits"}

        return _Extractor()


def _group_with(name: str, *user_ids: str) -> str:
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=name, description="t", created_by="test")
    for user_id in user_ids:
        user_group_members_repo().add_member(user_id, group["id"], source="admin", added_by="test")
    return str(group["id"])


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", (datetime.now(UTC) - timedelta(days=7)).isoformat())
    import app.services.support_sender as sender
    from app import switches

    def _no_wire(*_a, **_kw):
        raise AssertionError("a test reached the real HTTP layer")

    filed: list[str] = []
    during_filing: list = []

    def _file(row):
        filed.append(row["id"])
        for step in during_filing:
            step(row)
        return sender.SendResult(external_id=f"SUP-{len(filed)}")

    real_post_file = sender.post_file
    monkeypatch.setattr(sender, "_post", _no_wire)
    monkeypatch.setattr(sender, "post_file", _file)
    real = switches.switch_value
    flags = {"issue_triage": True, "issue_responders": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    picks = _Picks()
    monkeypatch.setattr("connectors.llm.create_extractor_from_env_or_config", picks.factory)
    monkeypatch.setattr("src.issue_triage._extractor_cache", None)
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="member1", email="member@test.com", name="Member")
    users_repo().create(id="coord1", email="coord@test.com", name="Coordinator")
    data = _group_with("data-team", "member1")
    coordinators = _group_with("coordinators", "coord1")
    body = {
        "responders": [
            {"id": "data", "name": "Data team", "description": "Numbers.", "kind": "group", "group_id": data},
            TRACKER,
        ],
        "coordinators_group_id": coordinators,
        "enabled": True,
    }
    r = seeded_app_both["client"].put(RUBRIC, json=body, headers=auth(seeded_app_both["admin_token"]))
    assert r.status_code == 200, r.text
    return {
        **seeded_app_both,
        "flags": flags,
        "filed": filed,
        "during_filing": during_filing,
        "picks": picks,
        "post_file": real_post_file,
        "member": create_access_token("member1", "member@test.com"),
        "coordinator": create_access_token("coord1", "coord@test.com"),
    }


def _triaged(env, **body) -> dict:
    from app.worker.kinds_issue_triage import run

    row = file_report(env["client"], env["analyst_token"], **body)
    run({"issue_id": row["id"]})
    return row


def _get(env, path: str, token: str):
    return env["client"].get(path, headers=auth(token))


def _reassign(env, issue_id: str, token: str, **body):
    return env["client"].post(f"/api/issues/{issue_id}/reassign", json=body, headers=auth(token))


def _version(env, issue_id: str, token: str) -> int:
    detail = _get(env, f"/api/issues/{issue_id}", token)
    assert detail.status_code == 200, detail.text
    return detail.json()["triage"]["version"]


def _queue_ids(env, token: str) -> set[str]:
    r = _get(env, ASSIGNED + "?status=all", token)
    assert r.status_code == 200, r.text
    return {row["id"] for row in r.json()["data"]}


def _open_items(user_id: str) -> list[dict]:
    from src.repositories import notifications_inbox_repo

    rows = notifications_inbox_repo().list_for_user(user_id, limit=50)
    return [r for r in rows if r["kind"] == "issue_responder" and r.get("resolved_at") is None]


def test_a_group_member_works_the_reports_assigned_to_its_group(env):
    row = _triaged(env)

    assert _queue_ids(env, env["member"]) == {row["id"]}
    assert _get(env, "/api/issues/mine", env["member"]).json()["responder_queue"] is True
    assert _queue_ids(env, env["coordinator"]) == set()
    assert _get(env, ASSIGNED, env["analyst_token"]).json()["detail"]["error"] == "not_a_responder"
    assert _get(env, f"/api/issues/{row['id']}", env["coordinator"]).status_code == 404

    detail = _get(env, f"/api/issues/{row['id']}", env["member"]).json()
    assert detail["triage"]["responder"] == {"id": "data", "name": "Data team", "kind": "group"}
    assert [m["move"] for m in detail["triage"]["moves"]] == ["triage"]
    assert {r["id"] for r in detail["triage"]["reassign_to"]} == {"default", "support"}
    assert _get(env, f"/api/issues/{row['id']}", env["analyst_token"]).json()["triage"] is None

    reply = env["client"].post(f"/api/issues/{row['id']}/comments", json={"body": "on it"}, headers=auth(env["member"]))
    assert reply.status_code == 201, reply.text
    assert reply.json()["author_kind"] == "admin"
    assert [i["target_id"] for i in _open_items("member1")] == [row["id"]]

    version = detail["triage"]["version"]
    done = env["client"].post(
        f"/api/issues/{row['id']}/resolve", json={"version": version}, headers=auth(env["member"])
    )
    assert done.status_code == 200, done.text
    assert repo().get(row["id"])["status"] == "resolved"
    last = _get(env, f"/api/issues/{row['id']}", env["member"]).json()["triage"]["moves"][-1]
    assert (last["move"], last["actor"], last["actor_source"], last["from_support"]) == (
        "resolve",
        "member@test.com",
        "agnes",
        False,
    )
    assert _open_items("member1") == []
    assert env["filed"] == []


def test_a_reassign_carries_the_version_and_moves_the_report(env):
    row = _triaged(env)
    version = _version(env, row["id"], env["member"])

    assert _reassign(env, row["id"], env["member"], to="default", reason=" ", version=version).status_code == 400
    unknown = _reassign(env, row["id"], env["member"], to="nobody", reason="x", version=version)
    assert unknown.json()["detail"]["error"] == "unknown_responder"
    same = _reassign(env, row["id"], env["member"], to="data", reason="x", version=version)
    assert same.json()["detail"]["error"] == "same_responder"

    moved = _reassign(env, row["id"], env["member"], to="default", reason="not numbers", version=version)
    assert moved.status_code == 200, moved.text
    assert moved.json()["version"] == version + 1
    stale = _reassign(env, row["id"], env["coordinator"], to="data", reason="back", version=version)
    assert (stale.status_code, stale.json()["detail"]["error"]) == (409, "changed_meanwhile")

    assert _queue_ids(env, env["member"]) == set()
    assert _queue_ids(env, env["coordinator"]) == {row["id"]}
    assert _get(env, f"/api/issues/{row['id']}", env["member"]).status_code == 404
    moves = _get(env, f"/api/issues/{row['id']}", env["coordinator"]).json()["triage"]["moves"]
    last = moves[-1]
    assert (last["move"], last["from_name"], last["to_name"], last["reason"], last["actor"]) == (
        "reassign",
        "Data team",
        "Coordinators",
        "not numbers",
        "member@test.com",
    )
    assert _open_items("member1") == []
    assert [i["target_id"] for i in _open_items("coord1")] == [row["id"]]


def test_a_report_reassigned_to_the_tracker_is_sent_and_then_cannot_leave_it(env):
    env["picks"].responder_id = "default"
    row = _triaged(env)
    assert env["filed"] == []

    version = _version(env, row["id"], env["coordinator"])
    sent = _reassign(env, row["id"], env["coordinator"], to="support", reason="Agnes bug", version=version)
    assert sent.status_code == 200, sent.text
    assert env["filed"] == [row["id"]]
    assert repo().get(row["id"])["external_key"] == "SUP-1"

    admin = env["admin_token"]
    back = _reassign(env, row["id"], admin, to="default", reason="ours after all", version=version + 1)
    assert (back.status_code, back.json()["detail"]["error"]) == (409, "withdraw_not_available")
    assert _get(env, f"/api/issues/{row['id']}", env["coordinator"]).status_code == 404


def _sent_contexts(env, monkeypatch) -> list[dict]:
    import app.services.support_sender as sender

    sent: list[dict] = []

    def _capture(payload, *, op):
        sent.append(payload["context"])
        return {"issue_key": f"SUP-{len(sent)}"}

    monkeypatch.setattr(sender, "post_file", env["post_file"])
    monkeypatch.setattr(sender, "_post", _capture)
    return sent


TRIAGE_LINES = {"triage_responder", "passed_on_by", "passed_on_at", "reported_at"}


def test_the_filing_names_who_triage_picked_and_who_passed_the_report_on(env, monkeypatch):
    import app.services.support_sender as sender
    from src.repositories import issue_triage_repo

    sent = _sent_contexts(env, monkeypatch)

    env["picks"].responder_id = "support"
    picked = _triaged(env)
    assert TRIAGE_LINES & sent[0].keys() == {"triage_responder"}
    assert sent[0]["triage_responder"] == "Support"

    env["picks"].responder_id = "default"
    passed = _triaged(env)
    version = _version(env, passed["id"], env["coordinator"])
    r = _reassign(env, passed["id"], env["coordinator"], to="support", reason="secret reason", version=version)
    assert r.status_code == 200, r.text

    lines = {k: v for k, v in sent[1].items() if k in TRIAGE_LINES}
    moved = issue_triage_repo().list_moves(passed["id"])[-1]["created_at"]
    reported = repo().get(passed["id"])["created_at"]
    assert lines == {
        "triage_responder": "Coordinators",
        "passed_on_by": "Coordinator",
        "passed_on_at": moved.astimezone(UTC).isoformat(),
        "reported_at": reported.astimezone(UTC).isoformat(),
    }
    flat = repr(sent)
    assert "secret reason" not in flat and "fits" not in flat and "@test.com" not in flat
    assert not {0.9, "0.9"} & set(sent[1].values())

    env["flags"]["issue_triage"] = False
    report = repo().get(picked["id"])
    sender.post_file(report)
    assert TRIAGE_LINES & sent[2].keys() == set()


def test_a_filing_in_flight_does_not_link_a_report_reassigned_away(env):
    from src.issue_triage import default_responder, load_rubric
    from src.repositories import issue_triage_repo

    env["picks"].responder_id = "support"

    def _reassign_away(report):
        current = issue_triage_repo().get(report["id"])
        issue_triage_repo().reassign(
            report["id"],
            responder=default_responder(load_rubric()),
            reason="ours",
            actor_id="coord1",
            version=current["version"],
        )

    env["during_filing"].append(_reassign_away)
    row = _triaged(env)

    assert env["filed"] == [row["id"]]
    assert repo().get(row["id"])["external_key"] is None
    assert issue_triage_repo().get(row["id"])["responder_id"] == "default"


def test_a_restricted_report_stays_out_of_a_queue_without_the_right(env):
    row = _triaged(env, page_url="https://agnes.example.com/admin/sessions/alice")

    assert _queue_ids(env, env["member"]) == set()
    assert _get(env, f"/api/issues/{row['id']}", env["member"]).status_code == 404
    assert _get(env, f"/api/issues/{row['id']}", env["admin_token"]).json()["triage"]["responder"]["id"] == "data"


@pytest.mark.parametrize("off", ["issue_responders", "issue_triage"])
def test_with_either_switch_off_only_admins_work_other_peoples_reports(env, off):
    from app.worker.kinds_issue_triage import sweep

    row = _triaged(env)
    assert [i["target_id"] for i in _open_items("member1")] == [row["id"]]
    env["flags"][off] = False
    sweep({})
    assert _open_items("member1") == []
    env["flags"][off] = True
    sweep({})
    assert [i["target_id"] for i in _open_items("member1")] == [row["id"]]
    env["flags"][off] = False

    assert _get(env, ASSIGNED, env["member"]).status_code == 404
    assert _get(env, f"/api/issues/{row['id']}", env["member"]).status_code == 404
    assert _reassign(env, row["id"], env["admin_token"], to="default", reason="x", version=2).status_code == 404
    assert (
        env["client"]
        .post(f"/api/issues/{row['id']}/resolve", json={"version": 2}, headers=auth(env["admin_token"]))
        .status_code
        == 404
    )
    assert _get(env, f"/api/issues/{row['id']}", env["admin_token"]).json()["triage"] is None
    assert _get(env, "/api/issues/mine", env["member"]).json()["responder_queue"] is False


def test_the_tracker_is_neither_offered_nor_taken_when_it_would_never_file_the_report(env, monkeypatch):
    row = _triaged(env)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", (datetime.now(UTC) + timedelta(days=1)).isoformat())

    triage = _get(env, f"/api/issues/{row['id']}", env["member"]).json()["triage"]
    assert [r["id"] for r in triage["reassign_to"]] == ["default"]
    refused = _reassign(env, row["id"], env["member"], to="support", reason="Agnes bug", version=triage["version"])
    assert (refused.status_code, refused.json()["detail"]["error"]) == (409, "tracker_unavailable")
    assert _queue_ids(env, env["member"]) == {row["id"]}


def test_someone_who_does_not_respond_to_a_report_cannot_resolve_or_reassign_it(env):
    row = _triaged(env)
    version = _version(env, row["id"], env["member"])

    for token in (env["analyst_token"], env["coordinator"]):
        resolve = env["client"].post(f"/api/issues/{row['id']}/resolve", json={"version": version}, headers=auth(token))
        assert resolve.json()["detail"]["error"] == "issue_not_found"
        moved = _reassign(env, row["id"], token, to="default", reason="mine now", version=version)
        assert moved.json()["detail"]["error"] == "issue_not_found"
    assert repo().get(row["id"])["status"] == "open"
    assert _version(env, row["id"], env["member"]) == version


def test_a_decline_bumps_the_version_and_its_report_does_not_go_back_to_the_tracker(env):
    from src.db_pg import get_engine
    from src.issue_triage import Decline, default_responder, load_rubric
    from src.repositories.issue_triage_pg import record_decline

    env["picks"].responder_id = "support"
    row = _triaged(env)
    before = _version(env, row["id"], env["admin_token"])
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE issue_reports SET external_key = NULL WHERE id = :id"), {"id": row["id"]})
        decline = Decline(responder=default_responder(load_rubric()), reason="not ours", by="L1", at=datetime.now(UTC))
        record_decline(conn, row["id"], "SUP-1", decline, from_responder_id="support")

    stale = _reassign(env, row["id"], env["coordinator"], to="data", reason="numbers", version=before)
    assert stale.json()["detail"]["error"] == "changed_meanwhile"
    triage = _get(env, f"/api/issues/{row['id']}", env["coordinator"]).json()["triage"]
    assert triage["version"] == before + 1
    declined = triage["moves"][-1]
    assert (declined["move"], declined["actor"], declined["actor_source"], declined["from_support"]) == (
        "decline",
        "L1",
        "support_tracker",
        True,
    )
    assert "support" not in {r["id"] for r in triage["reassign_to"]}
    back = _reassign(env, row["id"], env["coordinator"], to="support", reason="ours", version=before + 1)
    assert back.json()["detail"]["error"] == "declined_by_support"


def test_a_resolve_is_refused_once_the_report_moved_and_every_resolve_and_reopen_is_in_the_history(env):
    from src.repositories.issue_reports_pg import IssueChangedMeanwhile

    row = _triaged(env)
    seen = _version(env, row["id"], env["admin_token"])
    assert _reassign(env, row["id"], env["member"], to="default", reason="not numbers", version=seen).status_code == 200

    path = f"/api/issues/{row['id']}/resolve"
    stale = env["client"].post(path, json={"version": seen}, headers=auth(env["admin_token"]))
    assert (stale.status_code, stale.json()["detail"]["error"]) == (409, "changed_meanwhile")
    with pytest.raises(IssueChangedMeanwhile):
        repo().resolve(row["id"], resolved_by="x", resolution_note=None, actor_id="x", triage_version=seen)
    assert repo().get(row["id"])["status"] == "open"
    done = env["client"].post(path, json={"version": seen + 1}, headers=auth(env["coordinator"]))
    assert done.status_code == 200, done.text

    env["picks"].responder_id = "support"
    linked = _triaged(env)
    key = repo().get(linked["id"])["external_key"]
    now = datetime.now(UTC)
    for status, at in (
        ("resolved", now),
        ("open", now + timedelta(seconds=1)),
        ("resolved", now + timedelta(seconds=2)),
    ):
        applied = repo().apply_external_change(
            linked["id"], status=status, external_category=None, external_updated_at=at, comments=[], external_key=key
        )
        assert applied["applied"], applied
    assert repo().rebind_external_key(linked["id"], from_key=key, to_key="SUP-99")

    moves = {
        r["id"]: _get(env, f"/api/issues/{r['id']}", env["admin_token"]).json()["triage"]["moves"]
        for r in (row, linked)
    }
    assert [(m["move"], m["actor"]) for m in moves[row["id"]][-2:]] == [
        ("reassign", "member@test.com"),
        ("resolve", "coord@test.com"),
    ]
    assert [(m["move"], m["reason"], m["from_support"]) for m in moves[linked["id"]][-4:]] == [
        ("support_resolve", None, True),
        ("support_reopen", None, True),
        ("support_resolve", None, True),
        ("support_follow_up", "follow-up ticket SUP-99", True),
    ]


def test_admins_see_open_reports_per_responder_and_how_triage_decided(env):
    from src.db_pg import get_engine

    assigned = _triaged(env)
    waiting = file_report(env["client"], env["analyst_token"])
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO issue_responder_moves (id, issue_id, move, to_responder_id, to_responder_kind, created_at) "
                "VALUES ('irm_unsure', :id, 'triage_unsure', 'default', 'group', current_timestamp)"
            ),
            {"id": assigned["id"]},
        )

    path = "/api/admin/issue-triage/health"
    health = _get(env, path, env["admin_token"])
    assert health.status_code == 200, health.text
    body = health.json()
    assert (body["waiting_count"], [r["id"] for r in body["waiting"]]) == (1, [waiting["id"]])
    loads = {r["id"]: r for r in body["responders"]}
    assert set(loads) == {"default", "data", "support"}
    assert (loads["data"]["open"], [r["id"] for r in loads["data"]["reports"]]) == (1, [assigned["id"]])
    assert loads["default"]["open"] == 0
    assert (body["rates"]["triaged"], body["rates"]["unsure"], body["rates"]["unsure_rate"]) == (2, 1, 0.5)

    assert _get(env, path, env["member"]).status_code == 403
    env["flags"]["issue_triage"] = False
    assert _get(env, path, env["admin_token"]).status_code == 404
