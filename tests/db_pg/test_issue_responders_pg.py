from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from tests.db_pg._issue_helpers import add_comment, auth, file_report, repo

pytestmark = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)

RUBRIC = "/api/admin/issue-triage/rubric"
ASSIGNED = "/api/issues/assigned"
PUSH_SECRET = "push-secret-for-tests-" + "x" * 16
DECLINED = {"reason": "Your data team owns this.", "by": "Jana Novakova", "at": "2026-10-31T09:00:00.000Z"}
WITHDRAWN = {"ok": True, "issue_key": "SUP-1", "outcome": "withdrawn", "replayed": False}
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
    monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", PUSH_SECRET)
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
    queued = _get(env, ASSIGNED, env["member"]).json()["data"][0]
    assert (queued["created_by_name"], queued["created_by_email"]) == ("Analyst", "analyst@test.com")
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
    assert (last["move"], last["actor"], last["actor_email"], last["actor_source"], last["from_support"]) == (
        "resolve",
        "Member",
        "member@test.com",
        "agnes",
        False,
    )
    from src.repositories import users_repo

    users_repo().update("member1", name="")
    unnamed = _get(env, f"/api/issues/{row['id']}", env["member"]).json()["triage"]["moves"][-1]
    assert unnamed["actor"] == "member@test.com"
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
        "Member",
    )
    assert _open_items("member1") == []
    assert [i["target_id"] for i in _open_items("coord1")] == [row["id"]]


def test_lists_name_the_team_and_a_responder_whose_kind_changed_can_take_it_again(env):
    row = _triaged(env)
    data = {"id": "data", "name": "Data team", "kind": "group"}
    admin_rows = _get(env, "/api/admin/issues", env["admin_token"]).json()["data"]
    assert [r["responder"] for r in admin_rows if r["id"] == row["id"]] == [data]
    assert [r["responder"] for r in _get(env, ASSIGNED, env["member"]).json()["data"]] == [data]
    assert _get(env, f"/api/issues/{row['id']}", env["member"]).json()["responder"] == data
    assert _get(env, f"/api/issues/{row['id']}", env["analyst_token"]).json()["responder"] is None

    rubric = _get(env, RUBRIC, env["admin_token"]).json()
    tracker = {"id": "data", "name": "Data team", "description": "Numbers.", "kind": "support_tracker"}
    changed = {
        "responders": [tracker],
        "coordinators_group_id": rubric["coordinators_group_id"],
        "enabled": True,
    }
    assert env["client"].put(RUBRIC, json=changed, headers=auth(env["admin_token"])).status_code == 200
    triage = _get(env, f"/api/issues/{row['id']}", env["admin_token"]).json()["triage"]
    assert {r["id"]: r["kind"] for r in triage["reassign_to"]}["data"] == "support_tracker"

    moved = _reassign(env, row["id"], env["admin_token"], to="data", reason="now support", version=triage["version"])
    assert moved.status_code == 200, moved.text
    assert env["filed"] == [row["id"]]
    again = _reassign(env, row["id"], env["admin_token"], to="data", reason="x", version=moved.json()["version"])
    assert again.json()["detail"]["error"] == "same_responder"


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


def test_a_restricted_report_goes_to_the_coordinators_and_never_to_a_team_without_the_right(env):
    from src.issue_triage import REASON_RESTRICTED

    row = _triaged(env, page_url="https://agnes.example.com/admin/sessions/alice")

    assert _queue_ids(env, env["member"]) == set()
    assert _get(env, f"/api/issues/{row['id']}", env["member"]).status_code == 404
    triage = _get(env, f"/api/issues/{row['id']}", env["admin_token"]).json()["triage"]
    assert triage["responder"]["id"] == "default"
    assert triage["moves"][-1]["reason"] == REASON_RESTRICTED
    assert "data" not in {r["id"] for r in triage["reassign_to"]}
    refused = _reassign(env, row["id"], env["admin_token"], to="data", reason="numbers", version=triage["version"])
    assert (refused.status_code, refused.json()["detail"]["error"]) == (409, "responder_cannot_see")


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


def test_a_responder_brings_in_a_participant_who_reads_and_replies_but_does_not_work_the_report(env):
    env["flags"]["issue_participants"] = True
    row = _triaged(env)
    path = f"/api/issues/{row['id']}"
    version = _version(env, row["id"], env["member"])

    added = env["client"].post(f"{path}/participants", json={"email": "coord@test.com"}, headers=auth(env["member"]))
    assert added.status_code == 200, added.text
    seen = _get(env, path, env["coordinator"]).json()
    assert seen["triage"] is None and seen["participant_history"] is None
    reply = env["client"].post(f"{path}/comments", json={"body": "seen it too"}, headers=auth(env["coordinator"]))
    assert reply.json()["author_kind"] == "participant"
    resolve = env["client"].post(f"{path}/resolve", json={"version": version}, headers=auth(env["coordinator"]))
    assert resolve.json()["detail"]["error"] == "issue_not_found"
    moved = _reassign(env, row["id"], env["coordinator"], to="default", reason="mine now", version=version)
    assert moved.json()["detail"]["error"] == "issue_not_found"

    history = _get(env, path, env["member"]).json()["participant_history"]
    assert [(h["event"], h["actor_id"]) for h in history] == [("added", "member1")]
    assert env["client"].delete(f"{path}/participants/coord1", headers=auth(env["member"])).status_code == 204
    assert _get(env, path, env["coordinator"]).status_code == 404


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
        ("reassign", "Member"),
        ("resolve", "Coordinator"),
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


def test_admins_read_which_reports_went_to_whom_and_how_they_moved(env):
    from src.db_pg import get_engine
    from src.issue_triage import Decline, default_responder, load_rubric
    from src.repositories.issue_triage_pg import record_decline

    moved = _triaged(env)
    seen = _version(env, moved["id"], env["admin_token"])
    assert (
        _reassign(env, moved["id"], env["member"], to="default", reason="not numbers", version=seen).status_code == 200
    )
    resolved = env["client"].post(
        f"/api/issues/{moved['id']}/resolve", json={"version": seen + 1}, headers=auth(env["coordinator"])
    )
    assert resolved.status_code == 200, resolved.text
    env["picks"].responder_id = "support"
    declined = _triaged(env)
    with get_engine().begin() as conn:
        decline = Decline(responder=default_responder(load_rubric()), reason="not ours", by="L1", at=datetime.now(UTC))
        record_decline(conn, declined["id"], "SUP-1", decline, from_responder_id="support")

    path = "/api/admin/issue-triage/history"
    body = _get(env, path, env["admin_token"]).json()
    counts = {
        r["id"]: (r["received"], r["passed_on"], r["declined"], r["withdrawn"], r["resolved"])
        for r in body["responders"]
    }
    assert counts == {"default": (2, 0, 0, 0, 1), "data": (1, 1, 0, 0, 0), "support": (1, 0, 1, 0, 0)}
    assert [(m["move"], m["number"], m["actor"]) for m in body["moves"]] == [
        ("decline", declined["number"], "L1"),
        ("triage", declined["number"], None),
        ("resolve", moved["number"], "Coordinator"),
        ("reassign", moved["number"], "Member"),
        ("triage", moved["number"], None),
    ]
    assert body["total"] == 5 and body["next_cursor"] is None

    tracker = _get(env, f"{path}?responder=support", env["admin_token"]).json()
    assert [(m["move"], m["from_id"], m["to_id"]) for m in tracker["moves"]] == [
        ("decline", "support", "default"),
        ("triage", None, "support"),
    ]
    only = _get(env, f"{path}?move=resolve&move=reassign", env["admin_token"]).json()
    assert [m["move"] for m in only["moves"]] == ["resolve", "reassign"]
    first = _get(env, f"{path}?limit=2", env["admin_token"]).json()
    rest = _get(env, f"{path}?limit=3&cursor={first['next_cursor']}", env["admin_token"]).json()
    assert [m["id"] for m in first["moves"] + rest["moves"]] == [m["id"] for m in body["moves"]]
    assert (rest["next_cursor"], rest["total"], rest["responders"]) == (None, None, [])
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE issue_reports SET title = 'Tábles réndér raw' WHERE id = :id"), {"id": declined["id"]}
        )
    folded = _get(env, f"{path}?q=TABLES+render+raw", env["admin_token"]).json()
    assert folded["total"] == 5
    found = _get(env, f"{path}?q=%23{moved['number']}", env["admin_token"]).json()
    assert [m["move"] for m in found["moves"]] == ["resolve", "reassign", "triage"]
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    later = _get(env, f"{path}?since={future.replace('+', '%2B')}&until=2999-01-01T00:00:00Z", env["admin_token"])
    assert later.json()["total"] == 0 and set(counts) == {r["id"] for r in later.json()["responders"]}

    assert _get(env, f"{path}?move=nope", env["admin_token"]).status_code == 422
    assert _get(env, f"{path}?cursor=irm_gone", env["admin_token"]).json()["detail"]["error"] == "invalid_cursor"
    assert _get(env, path, env["member"]).status_code == 403
    env["flags"]["issue_triage"] = False
    assert _get(env, path, env["admin_token"]).status_code == 404


def _wire(monkeypatch, answers: dict) -> list:
    import app.services.support_sender as sender

    sent: list = []

    def _post(payload, *, op):
        sent.append((op, payload))
        if op not in answers:
            raise AssertionError(f"op {op} reached the tracker")
        return answers[op]

    monkeypatch.setattr(sender, "_post", _post)
    return sent


def _withdrawn(env, monkeypatch, answer) -> tuple[dict, dict, list]:
    env["picks"].responder_id = "support"
    row = _triaged(env)
    assert repo().get(row["id"])["external_key"] == "SUP-1"
    env["flags"]["issue_withdraw"] = True
    answers = {"withdraw": answer}
    sent = _wire(monkeypatch, answers)
    version = _version(env, row["id"], env["coordinator"])
    moved = _reassign(env, row["id"], env["coordinator"], to="data", reason="our numbers", version=version)
    assert moved.status_code == 200, moved.text
    assert moved.json()["withdrawn_key"] == "SUP-1"
    return row, answers, sent


def _staff_triage(env, issue_id: str) -> dict:
    return _get(env, f"/api/issues/{issue_id}", env["admin_token"]).json()["triage"]


def _sync() -> dict:
    from app.worker.kinds_support_sync import run_support_sync
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE issue_released_keys SET withdraw_next_attempt_at = current_timestamp"))
        conn.execute(sa.text("UPDATE issue_relinks SET next_attempt_at = current_timestamp WHERE answered_at IS NULL"))
    return run_support_sync({})


def _push(env, **over) -> dict:
    change = {"issue_id": over.pop("issue_id"), "issue_key": over.pop("issue_key", "SUP-1"), "status": "resolved"}
    change.update(over)
    r = env["client"].post(
        "/api/support/changes",
        json={"contract_version": 1, "per_change_results": True, "changes": [change]},
        headers=auth(PUSH_SECRET),
    )
    assert r.status_code == 200, r.text
    return r.json()


def _assert_held(issue_id: str, comment_id: str, sent: list) -> None:
    import app.services.support_sender as sender

    ops = [op for op, _ in sent]
    assert repo().list_pending_comments() == []
    assert repo().list_pending_uploads() == []
    assert sender.deliver_comment(repo().get_comment(comment_id)) is False
    assert sender.deliver_comment_after_upload(comment_id) is False
    assert sender.send_pending_uploads() == 0
    assert [op for op, _ in sent] == ops
    assert not {"comment", "comment_attachment", "rebind", "file"} & set(ops)
    assert issue_id not in {
        r["id"] for r in repo().list_pending_reports(cutover_at=datetime.now(UTC) - timedelta(days=7))
    }


def test_a_coordinator_withdraws_a_report_and_nothing_more_reaches_its_ticket(env, monkeypatch):
    import app.services.support_sender as sender

    env["picks"].responder_id = "support"
    row = _triaged(env)
    assert _get(env, f"/api/issues/{row['id']}", env["coordinator"]).status_code == 404
    env["flags"]["issue_withdraw"] = True
    assert _queue_ids(env, env["coordinator"]) == {row["id"]}
    assert _queue_ids(env, env["member"]) == set()
    triage = _get(env, f"/api/issues/{row['id']}", env["coordinator"]).json()["triage"]
    assert (triage["withdraws"], triage["withdrawal"]) == (True, None)
    answers = {"withdraw": sender.SendResult()}
    sent = _wire(monkeypatch, answers)

    moved = _reassign(env, row["id"], env["coordinator"], to="data", reason="our numbers", version=triage["version"])
    assert moved.status_code == 200, moved.text
    assert sent == [
        (
            "withdraw",
            {
                "contract_version": 1,
                "op": "withdraw",
                "issue_id": row["id"],
                "issue_number": row["number"],
                "key": "SUP-1",
                "by": "Coordinator",
                "reason": "our numbers",
            },
        )
    ]
    assert repo().get(row["id"])["external_key"] == "SUP-1"
    triage = _get(env, f"/api/issues/{row['id']}", env["member"]).json()["triage"]
    assert triage["version"] == moved.json()["version"]
    assert (triage["moves"][-1]["move"], triage["moves"][-1]["reason"]) == ("withdraw", "our numbers")
    assert (triage["withdrawal"]["state"], triage["withdraws"]) == ("sending", False)

    comment = add_comment(env["client"], row["id"], env["analyst_token"], "still broken")
    upload = env["client"].post(
        f"/api/issues/{row['id']}/comments/{comment['id']}/uploads?filename=a.png&media_type=image/png",
        content=b"\x89PNG not really",
        headers={**auth(env["analyst_token"]), "Content-Type": "application/octet-stream"},
    )
    assert upload.status_code == 201, upload.text
    _assert_held(row["id"], comment["id"], sent)
    reporter = _get(env, f"/api/issues/{row['id']}", env["analyst_token"])
    assert reporter.json()["triage"] is None and "our numbers" not in reporter.text

    answers["withdraw"] = WITHDRAWN
    assert _sync()["withdrawals_answered"] == 1
    stored = repo().get(row["id"])
    assert (stored["external_key"], stored["external_key_history"], stored["status"]) == (None, ["SUP-1"], "open")
    assert _staff_triage(env, row["id"])["withdrawal"]["outcome"] == "withdrawn"
    _assert_held(row["id"], comment["id"], sent)
    assert [op for op, _ in sent] == ["withdraw", "withdraw"]
    assert _sync()["withdrawals_answered"] == 0
    other = _push(env, issue_id=row["id"], issue_key="SUP-9", status="open", updated_at=datetime.now(UTC).isoformat())
    assert [c["reason"] for c in other["ignored_changes"]] == ["released"]
    assert repo().get(row["id"])["external_key"] is None

    triage = _staff_triage(env, row["id"])
    assert "support" not in {r["id"] for r in triage["reassign_to"]}
    back = _reassign(env, row["id"], env["member"], to="support", reason="theirs", version=triage["version"])
    assert back.json()["detail"]["error"] == "withdrawn_from_support"


@pytest.mark.parametrize("decline_lands", ["before_the_answer", "after_the_answer"])
def test_a_decline_crossing_a_withdraw_ends_the_same_whichever_lands_first(env, monkeypatch, decline_lands):
    import app.services.support_sender as sender

    declined = {"ok": True, "issue_key": "SUP-1", "outcome": "declined", "replayed": False}
    first = sender.SendResult() if decline_lands == "before_the_answer" else declined
    row, answers, _ = _withdrawn(env, monkeypatch, first)
    push = _push(env, issue_id=row["id"], updated_at=datetime.now(UTC).isoformat(), declined=DECLINED)
    assert [c["reason"] for c in push["ignored_changes"]] == ["released"]
    answers["withdraw"] = declined
    _sync()

    stored = repo().get(row["id"])
    assert (stored["external_key"], stored["external_key_history"], stored["status"]) == (None, ["SUP-1"], "open")
    triage = _staff_triage(env, row["id"])
    assert triage["responder"]["id"] == "data"
    assert [m["move"] for m in triage["moves"]] == ["triage", "withdraw"]
    assert (triage["withdrawal"]["state"], triage["withdrawal"]["outcome"]) == ("answered", "declined")


def test_a_withdraw_after_a_decline_refuses_and_sends_nothing(env, monkeypatch):
    env["picks"].responder_id = "support"
    row = _triaged(env)
    env["flags"]["issue_withdraw"] = True
    sent = _wire(monkeypatch, {})
    version = _version(env, row["id"], env["coordinator"])
    assert _push(env, issue_id=row["id"], updated_at=datetime.now(UTC).isoformat(), declined=DECLINED)["applied"] == 1

    late = _reassign(env, row["id"], env["coordinator"], to="data", reason="our numbers", version=version)
    assert late.json()["detail"]["error"] == "changed_meanwhile"
    triage = _staff_triage(env, row["id"])
    assert [m["move"] for m in triage["moves"]] == ["triage", "decline"]
    assert triage["withdrawal"] is None
    assert sent == []


def test_a_refused_withdraw_stops_retrying_and_keeps_the_ticket_held(env, monkeypatch):
    import app.services.support_sender as sender
    from src.repositories import issue_triage_repo

    refused = sender.SendResult(permanent_error="400 jira_rejected from support intake")
    row, _, sent = _withdrawn(env, monkeypatch, refused)
    comment = add_comment(env["client"], row["id"], env["analyst_token"], "still broken")

    assert issue_triage_repo().list_pending_withdrawals() == []
    assert _sync()["withdrawals_answered"] == 0
    withdrawal = _staff_triage(env, row["id"])["withdrawal"]
    assert (withdrawal["state"], withdrawal["error"]) == ("refused", "400 jira_rejected from support intake")
    assert repo().get(row["id"])["external_key"] == "SUP-1"
    _assert_held(row["id"], comment["id"], sent)
    assert [op for op, _ in sent] == ["withdraw"]
    seen = _version(env, row["id"], env["member"])
    done = env["client"].post(f"/api/issues/{row['id']}/resolve", json={"version": seen}, headers=auth(env["member"]))
    assert done.status_code == 200, done.text
    assert repo().get(row["id"])["status"] == "resolved"
    again = env["client"].post(f"/api/issues/{row['id']}/resolve", json={"version": seen}, headers=auth(env["member"]))
    assert again.json()["detail"]["error"] == "already_resolved"

    assert repo().record_withdraw_answer(row["id"], key="SUP-1", outcome="withdrawn", answered_key="SUP-1") is True
    stored = repo().get(row["id"])
    assert (stored["external_key"], stored["external_key_history"]) == (None, ["SUP-1"])
    assert _staff_triage(env, row["id"])["withdrawal"]["state"] == "answered"


@pytest.mark.parametrize(
    ("reason", "sent_reason"), [("ours", "ours"), ("", "Left the support tracker while it was being filed")]
)
def test_a_ticket_filed_while_the_report_was_reassigned_away_is_withdrawn(env, monkeypatch, reason, sent_reason):
    from src.issue_triage import default_responder, load_rubric
    from src.repositories import issue_triage_repo

    env["picks"].responder_id = "support"
    env["flags"]["issue_withdraw"] = True
    sent = _wire(monkeypatch, {"withdraw": WITHDRAWN})

    def _reassign_away(report):
        current = issue_triage_repo().get(report["id"])
        issue_triage_repo().reassign(
            report["id"],
            responder=default_responder(load_rubric()),
            reason=reason,
            actor_id="coord1",
            version=current["version"],
        )

    env["during_filing"].append(_reassign_away)
    row = _triaged(env)

    assert repo().get(row["id"])["external_key"] is None
    assert [(op, p["key"], p["reason"]) for op, p in sent] == [("withdraw", "SUP-1", sent_reason)]
    assert _staff_triage(env, row["id"])["withdrawal"]["outcome"] == "withdrawn"


def _declined(env) -> dict:
    env["picks"].responder_id = "support"
    row = _triaged(env)
    assert _push(env, issue_id=row["id"], updated_at=datetime.now(UTC).isoformat(), declined=DECLINED)["applied"] == 1
    return row


def _assert_not_filed(issue_id: str, sent: list) -> None:
    import app.services.support_sender as sender

    assert issue_id not in {
        r["id"] for r in repo().list_pending_reports(cutover_at=datetime.now(UTC) - timedelta(days=7))
    }
    assert sender.deliver_report(issue_id) is False
    assert "file" not in {op for op, _ in sent}


def test_a_declined_report_sent_back_to_support_is_linked_to_the_ticket_support_reopens(env, monkeypatch):
    import app.services.support_sender as sender

    row = _declined(env)
    filed = list(env["filed"])
    comment = add_comment(env["client"], row["id"], env["analyst_token"], "still broken")
    triage = _staff_triage(env, row["id"])
    assert (triage["relinks"], "support" in {r["id"] for r in triage["reassign_to"]}) == (False, False)
    off = _reassign(env, row["id"], env["coordinator"], to="support", reason="ours", version=triage["version"])
    assert off.json()["detail"]["error"] == "declined_by_support"

    env["flags"]["issue_relink"] = True
    triage = _staff_triage(env, row["id"])
    assert (triage["relinks"], "support" in {r["id"] for r in triage["reassign_to"]}) == (True, True)
    answers = {"rebind": sender.SendResult()}
    sent = _wire(monkeypatch, answers)
    moved = _reassign(env, row["id"], env["coordinator"], to="support", reason="misrouted", version=triage["version"])
    assert moved.status_code == 200, moved.text
    assert moved.json()["relinked_key"] == "SUP-1"
    assert sent == [
        (
            "rebind",
            {
                "contract_version": 1,
                "op": "rebind",
                "issue_id": row["id"],
                "from_key": "SUP-1",
                "issue_number": row["number"],
                "by": "Coordinator",
            },
        )
    ]
    triage = _staff_triage(env, row["id"])
    assert (triage["moves"][-1]["move"], triage["moves"][-1]["reason"]) == ("relink", "misrouted")
    assert (triage["relink"]["state"], triage["relinks"], triage["responder"]["id"]) == ("sending", False, "support")
    assert repo().get(row["id"])["external_key"] is None
    _assert_not_filed(row["id"], sent)
    assert _sync()["reports_sent"] == 0
    assert env["filed"] == filed
    assert _get(env, f"/api/issues/{row['id']}", env["coordinator"]).status_code == 404
    away = _reassign(env, row["id"], env["admin_token"], to="data", reason="no", version=triage["version"])
    assert away.json()["detail"]["error"] == "relink_pending"
    done = env["client"].post(
        f"/api/issues/{row['id']}/resolve", json={"version": triage["version"]}, headers=auth(env["admin_token"])
    )
    assert done.json()["detail"]["error"] == "externally_managed"
    reporter = _get(env, f"/api/issues/{row['id']}", env["analyst_token"])
    assert reporter.json()["triage"] is None and "misrouted" not in reporter.text

    again = _push(env, issue_id=row["id"], updated_at=datetime.now(UTC).isoformat(), declined=DECLINED)
    assert (again["applied"], again["stale"], again.get("ignored_changes", [])) == (0, 1, [])
    assert _staff_triage(env, row["id"])["responder"]["id"] == "support"
    reopened = _push(env, issue_id=row["id"], status="open", updated_at=datetime.now(UTC).isoformat())
    assert reopened["applied"] == 1
    assert repo().get(row["id"])["external_key"] == "SUP-1"

    answers["rebind"] = {"ok": True, "issue_key": "SUP-1", "replayed": False}
    assert _sync()["relinks_answered"] == 1
    stored = repo().get(row["id"])
    assert (stored["external_key"], stored["external_key_history"], stored["status"]) == ("SUP-1", [], "open")
    assert _staff_triage(env, row["id"])["relink"]["state"] == "answered"
    assert [c["id"] for c in repo().list_pending_comments()] == [comment["id"]]

    later = {**DECLINED, "at": (datetime.now(UTC) + timedelta(minutes=1)).isoformat()}
    push = _push(
        env, issue_id=row["id"], updated_at=(datetime.now(UTC) + timedelta(minutes=1)).isoformat(), declined=later
    )
    assert push["applied"] == 1
    assert _staff_triage(env, row["id"])["moves"][-1]["move"] == "decline"


def test_a_withdrawn_report_goes_back_to_support_on_a_follow_up_once_the_withdraw_is_answered(env, monkeypatch):
    import app.services.support_sender as sender

    row, answers, sent = _withdrawn(env, monkeypatch, sender.SendResult())
    env["flags"]["issue_relink"] = True
    triage = _staff_triage(env, row["id"])
    assert "support" not in {r["id"] for r in triage["reassign_to"]}
    early = _reassign(env, row["id"], env["member"], to="support", reason="back", version=triage["version"])
    assert early.json()["detail"]["error"] == "withdraw_pending"

    answers["withdraw"] = WITHDRAWN
    assert _sync()["withdrawals_answered"] == 1
    answers["rebind"] = sender.SendResult()
    moved = _reassign(env, row["id"], env["member"], to="support", reason="back", version=triage["version"])
    assert moved.status_code == 200, moved.text
    assert _staff_triage(env, row["id"])["withdrawal"] is None
    _assert_not_filed(row["id"], sent)
    for status in ("resolved", "open"):
        late = _push(env, issue_id=row["id"], status=status, updated_at=datetime.now(UTC).isoformat())
        assert (late["applied"], late["stale"]) == (0, 1)
    assert repo().get(row["id"])["external_key"] is None

    follow_up = _push(
        env, issue_id=row["id"], issue_key="SUP-2", status="open", updated_at=datetime.now(UTC).isoformat()
    )
    assert follow_up["applied"] == 1
    answers["rebind"] = {"ok": True, "issue_key": "SUP-2", "replayed": False}
    assert _sync()["relinks_answered"] == 1
    stored = repo().get(row["id"])
    assert (stored["external_key"], stored["external_key_history"]) == ("SUP-2", ["SUP-1"])
    assert [(op, p.get("from_key")) for op, p in sent if op == "rebind"] == [("rebind", "SUP-1")] * 2
    assert _staff_triage(env, row["id"])["relink"]["answered_key"] == "SUP-2"


def test_a_refused_relink_keeps_the_report_held_until_it_is_moved_again(env, monkeypatch):
    import app.services.support_sender as sender

    row = _declined(env)
    env["flags"]["issue_relink"] = True
    answers = {"rebind": sender.SendResult(permanent_error="400 invalid_payload from support intake")}
    sent = _wire(monkeypatch, answers)
    version = _version(env, row["id"], env["coordinator"])
    assert (
        _reassign(env, row["id"], env["coordinator"], to="support", reason="ours", version=version).status_code == 200
    )
    relink = _staff_triage(env, row["id"])["relink"]
    assert (relink["state"], relink["error"]) == ("refused", "400 invalid_payload from support intake")
    _assert_not_filed(row["id"], sent)
    assert _sync()["relinks_answered"] == 0
    triage = _staff_triage(env, row["id"])
    assert (triage["relinks"], "support" in {r["id"] for r in triage["reassign_to"]}) == (True, True)
    retry = _reassign(env, row["id"], env["admin_token"], to="support", reason="again", version=triage["version"])
    assert retry.json()["relinked_key"] == "SUP-1"
    assert [op for op, _ in sent] == ["rebind", "rebind"]

    version = _version(env, row["id"], env["admin_token"])
    away = _reassign(env, row["id"], env["admin_token"], to="data", reason="ours", version=version)
    assert away.status_code == 200, away.text
    assert _staff_triage(env, row["id"])["relinks"] is True
    answers["rebind"] = {"ok": True, "issue_key": "SUP-1", "replayed": False}
    back = _reassign(env, row["id"], env["member"], to="support", reason="try again", version=away.json()["version"])
    assert back.json()["relinked_key"] == "SUP-1"
    assert repo().get(row["id"])["external_key"] == "SUP-1"
    assert [op for op, _ in sent] == ["rebind", "rebind", "rebind"]


def test_a_reply_support_refused_during_a_withdraw_goes_to_the_ticket_a_relink_binds(env, monkeypatch):
    import app.services.support_sender as sender

    row, answers, sent = _withdrawn(env, monkeypatch, sender.SendResult())
    comment = add_comment(env["client"], row["id"], env["analyst_token"], "still broken")
    refused = "400 invalid_payload from support intake"
    assert repo().mark_comment_external_error(comment["id"], error=refused, issue_key="SUP-1") is True
    answers["withdraw"] = WITHDRAWN
    assert _sync()["withdrawals_answered"] == 1
    assert repo().get_comment(comment["id"])["external_error"] is None
    assert repo().list_pending_comments() == []

    env["flags"]["issue_relink"] = True
    answers["rebind"] = {"ok": True, "issue_key": "SUP-2", "replayed": False}
    answers["comment"] = {"ok": True, "external_comment_id": "10001"}
    version = _version(env, row["id"], env["member"])
    assert _reassign(env, row["id"], env["member"], to="support", reason="back", version=version).status_code == 200
    assert repo().get(row["id"])["external_key"] == "SUP-2"
    assert [c["id"] for c in repo().list_pending_comments()] == [comment["id"]]
    assert sender.deliver_comment(repo().get_comment(comment["id"])) is True
    assert [p["comment"]["id"] for op, p in sent if op == "comment"] == [comment["id"]]
    assert repo().get_comment(comment["id"])["external_comment_id"] == "10001"


def _mark(env, issue_id: str, token: str, **body):
    return env["client"].post(f"/api/issues/{issue_id}/duplicate", json=body, headers=auth(token))


def _people(count: int) -> dict[str, str]:
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    tokens = {}
    for i in range(count):
        users_repo().create(id=f"dup{i}", email=f"dup{i}@test.com", name=f"Dup {i}")
        tokens[f"dup{i}"] = create_access_token(f"dup{i}", f"dup{i}@test.com")
    return tokens


def _filed_by(env, token: str) -> dict:
    from app.worker.kinds_issue_triage import run

    row = file_report(env["client"], token)
    run({"issue_id": row["id"]})
    return row


def _invite(env, issue_id: str, token: str, email: str) -> None:
    r = env["client"].post(f"/api/issues/{issue_id}/participants", json={"email": email}, headers=auth(token))
    assert r.status_code == 200, r.text


def test_a_responder_marks_a_duplicate_its_people_join_the_original_and_it_takes_no_more_replies(env):
    env["flags"]["issue_participants"] = True
    people = _people(2)
    original = _triaged(env)
    duplicate = _filed_by(env, people["dup0"])
    _invite(env, duplicate["id"], people["dup0"], "dup1@test.com")
    early = add_comment(env["client"], duplicate["id"], people["dup0"], "also broken")
    n = original["number"]
    version = _version(env, duplicate["id"], env["member"])
    body = {"of": f"#{n}", "reason": "same broken table", "version": version}
    assert _mark(env, duplicate["id"], env["member"], **body).status_code == 404

    env["flags"]["issue_duplicates"] = True
    assert _staff_triage(env, duplicate["id"])["marks_duplicate"] is True
    assert _mark(env, duplicate["id"], people["dup0"], **body).status_code == 404
    assert _mark(env, duplicate["id"], env["member"], **{**body, "of": duplicate["id"]}).json()["detail"]["error"] == (
        "same_report"
    )
    stale = _mark(env, duplicate["id"], env["member"], **{**body, "version": version - 1})
    assert stale.json()["detail"]["error"] == "changed_meanwhile"

    marked = _mark(env, duplicate["id"], env["member"], **body)
    assert marked.status_code == 200, marked.text
    assert marked.json() == {
        "number": duplicate["number"],
        "version": version + 1,
        "duplicate_of": {"id": original["id"], "number": n},
        "withdrawn_key": None,
        "added": ["dup0", "dup1"],
        "left_out": [],
    }

    seen = _get(env, f"/api/issues/{duplicate['id']}", people["dup0"])
    view = seen.json()
    assert (view["status"], view["resolution_note"], view["duplicate_of"], view["replies_open"]) == (
        "resolved",
        f"Tracked in #{n}.",
        {"id": original["id"], "number": n, "can_open": True},
        False,
    )
    assert view["triage"] is None and "same broken table" not in seen.text
    for token in (people["dup0"], env["admin_token"]):
        reply = env["client"].post(
            f"/api/issues/{duplicate['id']}/comments", json={"body": "still broken"}, headers=auth(token)
        )
        assert reply.status_code == 409 and reply.json()["detail"]["error"] == "marked_duplicate"
    assert _get(env, f"/api/issues/{original['id']}", people["dup1"]).status_code == 200
    assert add_comment(env["client"], original["id"], people["dup1"], "same here")["author_kind"] == "participant"

    staff = _staff_triage(env, duplicate["id"])
    last = staff["moves"][-1]
    assert (last["move"], last["related_number"], last["reason"], last["to_name"]) == (
        "duplicate",
        n,
        "same broken table",
        "Data team",
    )
    assert staff["marks_duplicate"] is False
    merged = _staff_triage(env, original["id"])["moves"][-1]
    assert (merged["move"], merged["related_number"]) == ("duplicate_received", duplicate["number"])
    history = _get(env, f"/api/issues/{original['id']}", env["admin_token"]).json()["participant_history"]
    assert [(h["event"], h["user_id"], h["actor_id"]) for h in history] == [
        ("added", "dup0", "member1"),
        ("added", "dup1", "member1"),
    ]

    back = _mark(
        env,
        original["id"],
        env["member"],
        of=duplicate["id"],
        reason="other way round",
        version=_version(env, original["id"], env["member"]),
    )
    assert back.json()["detail"]["error"] == "original_is_duplicate" and "hint" not in back.json()["detail"]
    third = _triaged(env)
    chained = _mark(
        env,
        third["id"],
        env["member"],
        of=str(duplicate["number"]),
        reason="same",
        version=_version(env, third["id"], env["member"]),
    )
    assert chained.json()["detail"]["error"] == "original_is_duplicate"
    assert f"#{n} instead" in chained.json()["detail"]["hint"]
    again = _mark(env, duplicate["id"], env["member"], **{**body, "version": version + 1})
    assert again.json()["detail"]["error"] == "report_resolved"
    upload = env["client"].post(
        f"/api/issues/{duplicate['id']}/comments/{early['id']}/uploads?filename=a.png&media_type=image/png",
        content=b"\x89PNG not really",
        headers={**auth(people["dup0"]), "Content-Type": "application/octet-stream"},
    )
    assert upload.status_code == 409 and upload.json()["detail"]["error"] == "marked_duplicate"
    rooted = _mark(
        env,
        original["id"],
        env["member"],
        of=third["id"],
        reason="same",
        version=_version(env, original["id"], env["member"]),
    )
    assert rooted.json()["detail"]["error"] == "has_duplicates"
    _resolve = env["client"].post(
        f"/api/issues/{third['id']}/resolve",
        json={"version": _version(env, third["id"], env["member"])},
        headers=auth(env["member"]),
    )
    assert _resolve.status_code == 200, _resolve.text
    fourth = _triaged(env)
    closed = _mark(
        env,
        fourth["id"],
        env["member"],
        of=third["id"],
        reason="same",
        version=_version(env, fourth["id"], env["member"]),
    )
    assert closed.json()["detail"]["error"] == "original_resolved"


def test_people_past_the_originals_twenty_participants_are_left_out_and_listed(env):
    env["flags"]["issue_participants"] = True
    env["flags"]["issue_duplicates"] = True
    people = _people(22)
    original = _triaged(env)
    for i in range(2, 21):
        _invite(env, original["id"], env["analyst_token"], f"dup{i}@test.com")
    duplicate = _filed_by(env, people["dup0"])
    for email in ("dup1@test.com", "dup2@test.com", "analyst@test.com", "dup21@test.com"):
        _invite(env, duplicate["id"], people["dup0"], email)

    version = _version(env, duplicate["id"], env["admin_token"])
    marked = _mark(env, duplicate["id"], env["admin_token"], of=original["id"], reason="same", version=version)
    assert marked.status_code == 200, marked.text
    assert marked.json()["added"] == ["dup0"]
    assert marked.json()["left_out"] == [
        {"user_id": "dup1", "email": "dup1@test.com", "reason": "limit"},
        {"user_id": "dup21", "email": "dup21@test.com", "reason": "limit"},
    ]
    detail = _get(env, f"/api/issues/{original['id']}", env["admin_token"]).json()
    assert len(detail["participants"]["people"]) == 20
    skipped = [(h["user_id"], h["reason"]) for h in detail["participant_history"] if h["event"] == "skipped"]
    assert skipped == [("dup1", "limit"), ("dup21", "limit")]
    left = _get(env, f"/api/issues/{duplicate['id']}", people["dup1"]).json()["duplicate_of"]
    assert left == {"id": None, "number": original["number"], "can_open": False}
    joined = _get(env, f"/api/issues/{duplicate['id']}", people["dup0"]).json()["duplicate_of"]
    assert joined == {"id": original["id"], "number": original["number"], "can_open": True}


def test_marking_needs_the_right_to_add_people_to_the_original(env):
    env["flags"].update(issue_participants=True, issue_duplicates=True)
    env["picks"].responder_id = "support"
    original = _triaged(env)
    _invite(env, original["id"], env["analyst_token"], "member@test.com")
    env["picks"].responder_id = "data"
    duplicate = _triaged(env)
    version = _version(env, duplicate["id"], env["member"])
    refused = _mark(env, duplicate["id"], env["member"], of=original["id"], reason="same", version=version)
    assert refused.status_code == 403 and refused.json()["detail"]["error"] == "cannot_add_participants"
    assert repo().get(duplicate["id"])["status"] == "open"


def test_a_duplicate_the_support_tracker_holds_is_withdrawn_and_only_the_withdraw_reaches_its_ticket(env, monkeypatch):
    import app.services.support_sender as sender

    env["flags"]["issue_participants"] = True
    env["flags"]["issue_duplicates"] = True
    people = _people(1)
    env["picks"].responder_id = "support"
    original = _triaged(env)
    duplicate = _filed_by(env, people["dup0"])
    assert (repo().get(original["id"])["external_key"], repo().get(duplicate["id"])["external_key"]) == (
        "SUP-1",
        "SUP-2",
    )
    answers: dict = {}
    sent = _wire(monkeypatch, answers)
    version = _version(env, duplicate["id"], env["admin_token"])
    body = {"of": str(original["number"]), "reason": "same table", "version": version}
    assert _staff_triage(env, duplicate["id"])["marks_duplicate"] is False
    off = _mark(env, duplicate["id"], env["admin_token"], **body)
    assert off.status_code == 409 and off.json()["detail"]["error"] == "withdraw_not_available"
    assert repo().get(duplicate["id"])["status"] == "open" and repo().list_participants(original["id"]) == []
    assert sent == []

    env["flags"]["issue_withdraw"] = True
    answers["withdraw"] = sender.SendResult()
    answers["participant"] = {"ok": True, "outcome": "added", "external_participant_id": "acc-dup0"}
    marked = _mark(env, duplicate["id"], env["coordinator"], **body)
    assert marked.status_code == 200, marked.text
    assert (marked.json()["withdrawn_key"], marked.json()["added"]) == ("SUP-2", ["dup0"])
    assert [(op, p["issue_id"]) for op, p in sent] == [("participant", original["id"]), ("withdraw", duplicate["id"])]
    assert sent[0][1]["participant"]["email"] == "dup0@test.com"
    assert sent[1][1]["reason"] == f"Duplicate of #{original['number']} (SUP-1): same table"
    stored = repo().get(duplicate["id"])
    assert (stored["status"], stored["external_key"]) == ("resolved", "SUP-2")
    triage = _staff_triage(env, duplicate["id"])
    assert (triage["responder"]["id"], triage["withdrawal"]["state"], triage["moves"][-1]["move"]) == (
        "default",
        "sending",
        "duplicate",
    )

    answers["withdraw"] = WITHDRAWN | {"issue_key": "SUP-2"}
    assert _sync()["withdrawals_answered"] == 1
    stored = repo().get(duplicate["id"])
    assert (stored["status"], stored["external_key"], stored["external_key_history"]) == ("resolved", None, ["SUP-2"])
    push = _push(
        env, issue_id=duplicate["id"], issue_key="SUP-2", status="open", updated_at=datetime.now(UTC).isoformat()
    )
    assert [c["reason"] for c in push["ignored_changes"]] == ["released"]
    assert repo().get(duplicate["id"])["status"] == "resolved"
    assert [op for op, p in sent if p["issue_id"] == duplicate["id"]] == ["withdraw", "withdraw"]


@pytest.mark.parametrize("decline_lands", ["before_the_mark", "after_the_mark"])
def test_a_decline_crossing_a_duplicate_mark_ends_resolved_with_the_ticket_released(env, monkeypatch, decline_lands):
    env["flags"].update(issue_participants=True, issue_duplicates=True, issue_withdraw=True)
    original = _triaged(env)
    env["picks"].responder_id = "support"
    duplicate = _triaged(env)
    sent = _wire(monkeypatch, {"withdraw": WITHDRAWN})
    version = _version(env, duplicate["id"], env["admin_token"])
    body = {"of": original["id"], "reason": "same", "version": version}

    def decline() -> dict:
        return _push(env, issue_id=duplicate["id"], updated_at=datetime.now(UTC).isoformat(), declined=DECLINED)

    if decline_lands == "before_the_mark":
        assert decline()["applied"] == 1
        stale = _mark(env, duplicate["id"], env["admin_token"], **body)
        assert stale.json()["detail"]["error"] == "changed_meanwhile"
        marked = _mark(env, duplicate["id"], env["admin_token"], **{**body, "version": version + 1})
        assert marked.status_code == 200, marked.text
        assert marked.json()["withdrawn_key"] is None
        assert sent == []
        moves = ["triage", "decline", "duplicate"]
    else:
        marked = _mark(env, duplicate["id"], env["admin_token"], **body)
        assert marked.json()["withdrawn_key"] == "SUP-1"
        assert [c["reason"] for c in decline()["ignored_changes"]] == ["released"]
        assert [op for op, _ in sent] == ["withdraw"]
        moves = ["triage", "duplicate"]

    stored = repo().get(duplicate["id"])
    assert (stored["status"], stored["external_key"], stored["external_key_history"]) == ("resolved", None, ["SUP-1"])
    assert [m["move"] for m in _staff_triage(env, duplicate["id"])["moves"]] == moves


def test_a_ticket_filed_while_the_report_was_marked_a_duplicate_is_withdrawn(env, monkeypatch):
    from src.issue_triage import default_responder, load_rubric
    from src.repositories import issue_triage_repo

    env["flags"].update(issue_participants=True, issue_duplicates=True, issue_withdraw=True)
    original = _triaged(env)
    env["picks"].responder_id = "support"
    sent = _wire(monkeypatch, {"withdraw": WITHDRAWN})

    def _mark_meanwhile(report):
        repo().mark_duplicate(
            report["id"],
            original_id=original["id"],
            reason="same",
            actor_id="coord1",
            resolved_by="coord@test.com",
            version=issue_triage_repo().get(report["id"])["version"],
            default_responder=default_responder(load_rubric()),
            allow_withdraw=True,
        )

    env["during_filing"].append(_mark_meanwhile)
    row = _triaged(env)

    stored = repo().get(row["id"])
    assert (stored["status"], stored["external_key"]) == ("resolved", None)
    assert [(op, p["key"], p["reason"]) for op, p in sent] == [
        ("withdraw", "SUP-1", f"Duplicate of #{original['number']}: same")
    ]


def _await(env, issue_id: str, token: str, **body):
    return env["client"].post(f"/api/issues/{issue_id}/awaiting-reporter", json=body, headers=auth(token))


def _items(user_id: str, kind: str) -> list[dict]:
    from src.repositories import notifications_inbox_repo

    return [r for r in notifications_inbox_repo().list_for_user(user_id, limit=50) if r["kind"] == kind]


def _awaiting_items(user_id: str) -> list[str]:
    from app.notifications import needs_you

    rows = _items(user_id, "issue_awaiting_reply")
    assert all(needs_you(r) == (r["resolved_at"] is None) for r in rows)
    return [r["body"] for r in rows]


def _open_awaiting(user_id: str) -> int:
    return sum(1 for r in _items(user_id, "issue_awaiting_reply") if r["resolved_at"] is None)


def _bodies(user_id: str, kind: str) -> list[str]:
    return sorted(r["body"] for r in _items(user_id, kind))


def test_a_responder_marks_a_report_waiting_on_its_reporter_and_a_reply_reopens_it(env):
    env["flags"]["issue_awaiting_reporter"] = True
    row = _triaged(env)
    member, reporter = env["member"], env["analyst_token"]
    assert _get(env, f"/api/issues/{row['id']}", member).json()["awaiting_reporter"] == "mark"
    assert _get(env, f"/api/issues/{row['id']}", reporter).json()["awaiting_reporter"] is None

    version = _version(env, row["id"], member)
    assert _await(env, row["id"], reporter, version=version).status_code == 404
    stale = _await(env, row["id"], member, version=version + 1)
    assert (stale.status_code, stale.json()["detail"]["error"]) == (409, "changed_meanwhile")

    marked = _await(env, row["id"], member, version=version)
    assert (marked.status_code, marked.json()["status"]) == (200, "awaiting_customer"), marked.text
    again = _await(env, row["id"], member, version=version)
    assert (again.status_code, again.json()["detail"]["error"]) == (409, "already_awaiting")
    assert _get(env, f"/api/issues/{row['id']}", member).json()["awaiting_reporter"] == "undo"
    assert _awaiting_items("analyst1") == [f"Waiting for your reply · #{row['number']}"]

    assert _open_awaiting("analyst1") == 1

    undone = _await(env, row["id"], member, version=version, waiting=False)
    assert (undone.status_code, undone.json()["status"]) == (200, "open")
    assert len(_awaiting_items("analyst1")) == 1
    assert [r["resolution"] for r in _items("analyst1", "issue_awaiting_reply")] == ["No longer waiting"]

    assert _await(env, row["id"], env["admin_token"], version=version).status_code == 200
    assert len(_awaiting_items("analyst1")) == 2
    add_comment(env["client"], row["id"], member, "any news?")
    assert repo().get(row["id"])["status"] == "awaiting_customer"
    assert _open_awaiting("analyst1") == 1
    add_comment(env["client"], row["id"], reporter, "here is the detail")
    assert repo().get(row["id"])["status"] == "open"
    assert _open_awaiting("analyst1") == 0
    assert "Replied" in {r["resolution"] for r in _items("analyst1", "issue_awaiting_reply")}

    moves = _get(env, f"/api/issues/{row['id']}", member).json()["triage"]["moves"]
    assert [(m["move"], m["actor"]) for m in moves[-4:]] == [
        ("await_reporter", "Member"),
        ("await_undone", "Member"),
        ("await_reporter", "Admin"),
        ("reporter_replied", "Analyst"),
    ]


def test_the_support_tracker_keeps_the_status_of_a_report_it_holds(env):
    env["flags"]["issue_awaiting_reporter"] = True
    admin = env["admin_token"]
    row = _triaged(env)
    version = _version(env, row["id"], env["member"])
    assert _await(env, row["id"], env["member"], version=version).status_code == 200

    sent = _reassign(env, row["id"], env["member"], to="support", reason="Agnes bug", version=version)
    assert sent.status_code == 200, sent.text
    held = repo().get(row["id"])
    assert (held["status"], held["external_key"]) == ("open", "SUP-1")
    assert _open_awaiting("analyst1") == 0
    assert _get(env, f"/api/issues/{row['id']}", admin).json()["awaiting_reporter"] is None
    refused = env["client"].post(f"/api/admin/issues/{row['id']}/awaiting-reporter", json={}, headers=auth(admin))
    assert (refused.status_code, refused.json()["detail"]["error"]) == (409, "externally_managed")

    untriaged = file_report(env["client"], env["analyst_token"])
    pending = env["client"].post(f"/api/admin/issues/{untriaged['id']}/awaiting-reporter", json={}, headers=auth(admin))
    assert (pending.status_code, pending.json()["detail"]["error"]) == (409, "externally_managed")

    applied = repo().apply_external_change(
        row["id"],
        status="awaiting_customer",
        external_category=None,
        external_updated_at=datetime.now(UTC),
        comments=[],
        external_key="SUP-1",
    )
    assert applied["applied"], applied
    add_comment(env["client"], row["id"], env["analyst_token"], "here you go")
    assert repo().get(row["id"])["status"] == "awaiting_customer"
    assert _open_awaiting("analyst1") == 0
    add_comment(env["client"], row["id"], admin, "checking with support")
    assert _bodies("analyst1", "issue_support_reply") == []

    env["flags"]["issue_awaiting_reporter"] = False
    off = env["client"].post(f"/api/admin/issues/{row['id']}/awaiting-reporter", json={}, headers=auth(admin))
    assert (off.status_code, off.json()["detail"]["error"]) == (404, "not_found")


def test_a_staff_reply_and_a_resolve_inside_agnes_tell_the_reporter_and_participants_never_the_actor(env):
    env["flags"]["issue_participants"] = True
    people = _people(1)
    row = _triaged(env)
    n = row["number"]
    _invite(env, row["id"], env["analyst_token"], "dup0@test.com")
    _invite(env, row["id"], env["analyst_token"], "member@test.com")

    replies = [
        add_comment(env["client"], row["id"], env["member"], "on it"),
        add_comment(env["client"], row["id"], env["admin_token"], "seen"),
        add_comment(env["client"], row["id"], env["analyst_token"], "thanks"),
        add_comment(env["client"], row["id"], people["dup0"], "noted"),
    ]
    assert [(c["author_kind"], c["author_team"]) for c in replies] == [
        ("admin", "Data team"),
        ("admin", "Data team"),
        ("reporter", None),
        ("participant", None),
    ]
    thread = _get(env, f"/api/issues/{row['id']}", env["analyst_token"]).json()["comments"]
    assert [c["author_team"] for c in thread] == ["Data team", "Data team", None, None]

    version = _version(env, row["id"], env["member"])
    resolved = env["client"].post(
        f"/api/issues/{row['id']}/resolve", json={"version": version}, headers=auth(env["member"])
    )
    assert resolved.status_code == 200, resolved.text

    news = [f"New reply · #{n}", f"New reply · #{n}", f"Resolved · #{n}"]
    assert _bodies("analyst1", "issue_support_reply") == sorted(news)
    assert _bodies("dup0", "issue_participant") == sorted([*news, f"You were added to this report · #{n}"])
    assert _bodies("member1", "issue_participant") == [f"New reply · #{n}", f"You were added to this report · #{n}"]


def test_a_participant_who_leaves_a_waiting_report_loses_its_waiting_item(env):
    env["flags"]["issue_awaiting_reporter"] = True
    env["flags"]["issue_participants"] = True
    people = _people(1)
    row = _triaged(env)
    _invite(env, row["id"], env["analyst_token"], "dup0@test.com")
    assert _await(env, row["id"], env["member"], version=_version(env, row["id"], env["member"])).status_code == 200
    assert (_open_awaiting("analyst1"), _open_awaiting("dup0")) == (1, 1)

    left = env["client"].delete(f"/api/issues/{row['id']}/participants/me", headers=auth(people["dup0"]))
    assert left.status_code == 204, left.text
    assert (_open_awaiting("analyst1"), _open_awaiting("dup0")) == (1, 0)

    _invite(env, row["id"], env["analyst_token"], "dup0@test.com")
    assert (_open_awaiting("analyst1"), _open_awaiting("dup0")) == (1, 1)


def _reply_items(user_id: str) -> list[tuple[str, str | None]]:
    return [(r["target_id"], r["resolution"]) for r in _items(user_id, "issue_responder_reply")]


def test_a_reporter_reply_gives_the_group_one_needs_you_item_until_the_group_answers(env):
    from app.services.issue_responders import close_reply_items

    env["flags"]["issue_responder_reply_items"] = True
    row = _triaged(env)
    reporter, member = env["analyst_token"], env["member"]

    add_comment(env["client"], row["id"], reporter, "here is more")
    add_comment(env["client"], row["id"], reporter, "and more")
    assert _reply_items("member1") == [(row["id"], None)]
    assert _reply_items("analyst1") == [] and _reply_items("coord1") == []

    add_comment(env["client"], row["id"], member, "thanks")
    assert _reply_items("member1") == [(row["id"], "Answered")]
    add_comment(env["client"], row["id"], reporter, "still broken")
    assert _reply_items("member1") == [(row["id"], None)]
    close_reply_items(row["id"], "member1")
    assert _reply_items("member1") == [(row["id"], None)]
    version = _version(env, row["id"], member)
    done = env["client"].post(f"/api/issues/{row['id']}/resolve", json={"version": version}, headers=auth(member))
    assert done.status_code == 200, done.text
    assert _reply_items("member1") == [(row["id"], "Resolved")]
    add_comment(env["client"], row["id"], reporter, "thanks")
    assert _reply_items("member1") == [(row["id"], "Resolved")]

    env["flags"]["issue_awaiting_reporter"] = True
    moved = _triaged(env)
    add_comment(env["client"], moved["id"], reporter, "any news?")
    version = _version(env, moved["id"], member)
    assert _await(env, moved["id"], member, version=version).status_code == 200
    assert dict(_reply_items("member1"))[moved["id"]] == "Answered"
    add_comment(env["client"], moved["id"], reporter, "here you go")
    assert dict(_reply_items("member1"))[moved["id"]] is None
    assert _reassign(env, moved["id"], member, to="default", reason="theirs", version=version).status_code == 200
    assert dict(_reply_items("member1"))[moved["id"]] == "Assigned to another responder"


class _Held:
    def __init__(self, monkeypatch, name: str) -> None:
        import app.services.issue_responders as responders

        self._monkeypatch, self._module, self._name = monkeypatch, responders, name
        self._real = getattr(responders, name)
        self.calls: list[tuple] = []
        monkeypatch.setattr(responders, name, lambda *args, **_kw: self.calls.append(args))

    def stop(self) -> None:
        self._monkeypatch.setattr(self._module, self._name, self._real)

    def release(self) -> None:
        self.stop()
        assert len(self.calls) == 1
        self._real(*self.calls[0])


def _settle(env, issue_id: str, move: str) -> None:
    member = env["member"]
    if move == "answer":
        add_comment(env["client"], issue_id, member, "fixed now")
        return
    version = _version(env, issue_id, member)
    if move == "resolve":
        done = env["client"].post(f"/api/issues/{issue_id}/resolve", json={"version": version}, headers=auth(member))
    else:
        done = _await(env, issue_id, member, version=version)
    assert done.status_code == 200, done.text


@pytest.mark.parametrize("move", ["answer", "resolve", "await"])
def test_an_announcement_delayed_past_the_group_settling_the_report_writes_no_item(env, monkeypatch, move):
    env["flags"]["issue_responder_reply_items"] = True
    env["flags"]["issue_awaiting_reporter"] = True
    row = _triaged(env)
    held = _Held(monkeypatch, "announce_reply")
    add_comment(env["client"], row["id"], env["analyst_token"], "still broken")
    held.stop()
    _settle(env, row["id"], move)
    held.release()
    assert _reply_items("member1") == []


@pytest.mark.parametrize("delayed", ["announce_reply", "close_reply_items"])
def test_a_delayed_step_after_the_group_answers_keeps_the_newer_reply_item_open(env, monkeypatch, delayed):
    env["flags"]["issue_responder_reply_items"] = True
    row = _triaged(env)
    reporter = env["analyst_token"]
    held = _Held(monkeypatch, delayed) if delayed == "announce_reply" else None
    add_comment(env["client"], row["id"], reporter, "still broken")
    if held is None:
        held = _Held(monkeypatch, delayed)
    else:
        held.stop()
    add_comment(env["client"], row["id"], env["member"], "fixed now")
    held.stop()
    add_comment(env["client"], row["id"], reporter, "no, still broken")
    assert _reply_items("member1") == [(row["id"], None)]
    held.release()
    assert _reply_items("member1") == [(row["id"], None)]


def test_a_reply_item_is_written_while_the_report_row_is_locked(env, monkeypatch):
    from src.repositories import notifications_inbox_repo

    env["flags"]["issue_responder_reply_items"] = True
    row = _triaged(env)
    inbox = notifications_inbox_repo()
    original = type(inbox).upsert_rolling_many_on
    probed: list[bool] = []

    def _probe(self, conn, **kw):
        with inbox.engine.connect() as other, pytest.raises(sa.exc.OperationalError):
            other.execute(sa.text("SELECT 1 FROM issue_reports WHERE id = :id FOR UPDATE NOWAIT"), {"id": row["id"]})
        probed.append(True)
        return original(self, conn, **kw)

    monkeypatch.setattr(type(inbox), "upsert_rolling_many_on", _probe)
    add_comment(env["client"], row["id"], env["analyst_token"], "still broken")
    assert probed == [True]
    assert _reply_items("member1") == [(row["id"], None)]


def _wait_for_a_lock_waiter(engine) -> None:
    import time

    deadline = time.monotonic() + 30
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            waiting = probe.execute(
                sa.text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND wait_event_type = 'Lock' AND query ILIKE '%issue_reports%'"
                )
            ).scalar()
            probe.rollback()
            if waiting:
                return
            time.sleep(0.01)
    raise AssertionError("nothing waited on the report lock")


def test_a_closer_that_waited_on_the_report_lock_keeps_the_reply_committed_meanwhile(env):
    import threading

    from app.services.issue_responders import REPLY_KIND, _payload, close_reply_items
    from src.repositories import notifications_inbox_repo

    env["flags"]["issue_responder_reply_items"] = True
    row = _triaged(env)
    add_comment(env["client"], row["id"], env["analyst_token"], "still broken")
    add_comment(env["client"], row["id"], env["member"], "fixed now")
    assert _reply_items("member1") == [(row["id"], "Answered")]
    inbox = notifications_inbox_repo()
    payload = _payload(row, REPLY_KIND, f"{REPLY_KIND}:{row['id']}", "Report has a new reply")
    closer = threading.Thread(target=close_reply_items, args=(row["id"], "member1"))
    with inbox.engine.connect() as holder:
        with holder.begin():
            holder.execute(sa.text("SELECT 1 FROM issue_reports WHERE id = :id FOR UPDATE"), {"id": row["id"]})
            closer.start()
            _wait_for_a_lock_waiter(inbox.engine)
            holder.execute(
                sa.text(
                    "INSERT INTO issue_comments (id, issue_id, issue_owner_id, author_id, author_kind, body) "
                    "SELECT 'isc_meanwhile', r.id, r.created_by, r.created_by, 'reporter', 'no, still broken' "
                    "FROM issue_reports r WHERE r.id = :id"
                ),
                {"id": row["id"]},
            )
            assert inbox.upsert_rolling_many_on(holder, user_ids=["member1"], **payload) == ["member1"]
        closer.join(timeout=30)
    assert not closer.is_alive()
    assert _reply_items("member1") == [(row["id"], None)]


def test_an_await_that_takes_the_report_lock_after_a_reply_counts_as_settling_it(env):
    import threading

    from app.services.issue_responders import REPLY_KIND, _payload, close_reply_items
    from src.repositories import notifications_inbox_repo

    env["flags"]["issue_responder_reply_items"] = True
    env["flags"]["issue_awaiting_reporter"] = True
    row = _triaged(env)
    inbox = notifications_inbox_repo()
    payload = _payload(row, REPLY_KIND, f"{REPLY_KIND}:{row['id']}", "Report has a new reply")

    def _await_then_close() -> None:
        repo().set_awaiting(row["id"], waiting=True, actor_id="member1")
        close_reply_items(row["id"], "member1")

    waiter = threading.Thread(target=_await_then_close)
    with inbox.engine.connect() as holder:
        with holder.begin():
            holder.execute(sa.text("SELECT 1 FROM issue_reports WHERE id = :id FOR UPDATE"), {"id": row["id"]})
            waiter.start()
            _wait_for_a_lock_waiter(inbox.engine)
            holder.execute(
                sa.text(
                    "INSERT INTO issue_comments (id, issue_id, issue_owner_id, author_id, author_kind, body, created_at) "
                    "SELECT 'isc_before_await', r.id, r.created_by, r.created_by, 'reporter', 'still broken', "
                    "clock_timestamp() FROM issue_reports r WHERE r.id = :id"
                ),
                {"id": row["id"]},
            )
            assert inbox.upsert_rolling_many_on(holder, user_ids=["member1"], **payload) == ["member1"]
        waiter.join(timeout=30)
    assert not waiter.is_alive()
    assert repo().get(row["id"])["status"] == "awaiting_customer"
    assert _reply_items("member1") == [(row["id"], "Answered")]


def _move_to(env, issue_id: str, to: str) -> None:
    admin = env["admin_token"]
    version = _version(env, issue_id, admin)
    moved = _reassign(env, issue_id, admin, to=to, reason="theirs", version=version)
    assert moved.status_code == 200, moved.text


def test_an_announcement_delayed_past_a_reassignment_writes_no_item_for_the_old_group(env, monkeypatch):
    env["flags"]["issue_responder_reply_items"] = True
    row = _triaged(env)
    held = _Held(monkeypatch, "announce_reply")
    add_comment(env["client"], row["id"], env["analyst_token"], "still broken")
    held.stop()
    _move_to(env, row["id"], "default")
    held.release()
    assert _reply_items("member1") == []


def test_a_delayed_reassignment_cleanup_keeps_the_items_of_the_group_now_assigned(env, monkeypatch):
    env["flags"]["issue_responder_reply_items"] = True
    row = _triaged(env)
    held = _Held(monkeypatch, "announce_assignment")
    _move_to(env, row["id"], "default")
    held.stop()
    _move_to(env, row["id"], "data")
    add_comment(env["client"], row["id"], env["analyst_token"], "still broken")
    assert _reply_items("member1") == [(row["id"], None)]
    assert [i["target_id"] for i in _open_items("member1")] == [row["id"]]
    held.release()
    assert _reply_items("member1") == [(row["id"], None)]
    assert [i["target_id"] for i in _open_items("member1")] == [row["id"]]
    assert _open_items("coord1") == []


def test_an_assignment_announced_after_the_report_was_resolved_writes_no_item(env, monkeypatch):
    held = _Held(monkeypatch, "announce_assignment")
    row = _triaged(env)
    held.stop()
    _settle(env, row["id"], "resolve")
    held.release()
    assert _open_items("member1") == []


def test_a_decline_announced_after_a_reassignment_writes_no_item_for_the_group_it_declined_to(env, monkeypatch):
    held = _Held(monkeypatch, "announce_assignment")
    row = _declined(env)
    held.stop()
    _move_to(env, row["id"], "data")
    assert [i["target_id"] for i in _open_items("member1")] == [row["id"]]
    held.release()
    assert _open_items("coord1") == []
    assert [i["target_id"] for i in _open_items("member1")] == [row["id"]]


def test_reply_items_skip_the_support_tracker_and_wait_for_the_switch_and_participants(env):
    from app.services.issue_responders import reconcile_items

    off = _triaged(env)
    add_comment(env["client"], off["id"], env["analyst_token"], "switch is off")
    assert _reply_items("member1") == []

    env["flags"]["issue_responder_reply_items"] = True
    env["picks"].responder_id = "support"
    held = _triaged(env)
    add_comment(env["client"], held["id"], env["analyst_token"], "for the tracker")
    assert _reply_items("member1") == [] and _reply_items("coord1") == []

    env["flags"]["issue_participants"] = True
    path = f"/api/issues/{off['id']}"
    added = env["client"].post(f"{path}/participants", json={"email": "coord@test.com"}, headers=auth(env["member"]))
    assert added.status_code == 200, added.text
    add_comment(env["client"], off["id"], env["coordinator"], "seen it too")
    assert _reply_items("member1") == [(off["id"], None)]

    env["flags"]["issue_responder_reply_items"] = False
    reconcile_items()
    assert _reply_items("member1") == [(off["id"], "Responder queues are off")]


def test_a_reporter_is_never_handed_their_own_report(env):
    from src.issue_triage import REASON_REPORTER_ALONE, load_rubric
    from src.repositories import admin_queue_items_repo, issue_triage_repo, user_group_members_repo

    env["flags"]["issue_responder_reply_items"] = True
    env["flags"]["issue_participants"] = True
    triage = issue_triage_repo()

    alone = _filed_by(env, env["member"])
    assert triage.get(alone["id"])["responder_id"] == "default"
    [move] = triage.list_moves(alone["id"])
    assert move["reason"].startswith(f"{REASON_REPORTER_ALONE}: picked `data`")
    assert [i["target_id"] for i in _open_items("coord1")] == [alone["id"]]
    assert _open_items("member1") == []
    version = _version(env, alone["id"], env["coordinator"])
    moved = _reassign(env, alone["id"], env["coordinator"], to="data", reason="theirs", version=version)
    assert moved.status_code == 200, moved.text
    assert triage.get(alone["id"])["responder_id"] == "data"
    assert [i["target_id"] for i in _open_items("member1")] == [alone["id"]]

    _people(1)
    group_id = load_rubric().responder("data").group_id
    user_group_members_repo().add_member("dup0", group_id, source="admin", added_by="test")
    shared = _filed_by(env, env["member"])
    assert triage.get(shared["id"])["responder_id"] == "data"
    assert [i["target_id"] for i in _open_items("dup0")] == [shared["id"]]
    _invite(env, shared["id"], env["member"], "coord@test.com")
    add_comment(env["client"], shared["id"], env["coordinator"], "seen it too")
    assert _reply_items("dup0") == [(shared["id"], None)]
    assert [i["target_id"] for i in _open_items("member1")] == [alone["id"]] and _reply_items("member1") == []

    env["picks"].responder_id = "default"
    coordinated = _filed_by(env, env["coordinator"])
    assert triage.get(coordinated["id"])["responder_id"] == "default"
    assert _open_items("coord1") == []
    assert coordinated["id"] in admin_queue_items_repo().waiting_ids("issue_reports")
