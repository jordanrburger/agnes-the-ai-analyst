from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from connectors.llm.exceptions import LLMQuotaExhaustedError, LLMTimeoutError, LLMTruncatedError
from src.issue_triage import TRIAGE_SYSTEM
from src.models.issue_triage import TRIAGE_JOB_KIND
from tests.db_pg._issue_helpers import add_comment, auth, file_report, repo

pytestmark = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)

RUBRIC = "/api/admin/issue-triage/rubric"
PUSH_SECRET = "push-secret-for-tests-" + "x" * 16
DECLINED = {"reason": "Your **data team** owns this.", "by": "Jana Novakova", "at": "2026-10-28T21:57:28.456Z"}
T0 = "2026-10-28T21:57:29+00:00"
TRACKER = {"id": "support", "name": "Support", "description": "Agnes itself is broken.", "kind": "support_tracker"}


class _FakeLLM:
    def __init__(self) -> None:
        self.answer: dict | Exception = {"responder_id": "default", "confidence": 0.9, "reason": "fits nobody"}
        self.calls: list[dict] = []

    def factory(self, ai_config, *, model=None):
        llm = self

        class _Extractor:
            def __init__(self) -> None:
                self.model = model or (ai_config or {}).get("model") or "instance-model"

            def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, **kwargs):
                from src.observability.llm_context import current_llm_context

                llm.calls.append(
                    {
                        "model": self.model,
                        "prompt": prompt,
                        "max_tokens": max_tokens,
                        "schema": json_schema,
                        "system": system,
                        "workload": current_llm_context().workload,
                        **kwargs,
                    }
                )
                if isinstance(llm.answer, Exception):
                    raise llm.answer
                return llm.answer

        return _Extractor()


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

    def _file(row):
        filed.append(row["id"])
        return sender.SendResult(external_id=f"SUP-{len(filed)}")

    monkeypatch.setattr(sender, "_post", _no_wire)
    monkeypatch.setattr(sender, "post_file", _file)
    real = switches.switch_value
    flags = {"issue_triage": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    llm = _FakeLLM()
    monkeypatch.setattr("connectors.llm.create_extractor_from_env_or_config", llm.factory)
    monkeypatch.setattr("src.issue_triage._extractor_cache", None)
    return {**seeded_app_both, "flags": flags, "filed": filed, "llm": llm}


def _put_rubric(env, **body) -> object:
    return env["client"].put(RUBRIC, json=body, headers=auth(env["admin_token"]))


def _rubric_on(env, *responders) -> None:
    r = _put_rubric(env, responders=list(responders), enabled=True)
    assert r.status_code == 200, r.text


def _triage(issue_id: str) -> dict | None:
    from src.repositories import issue_triage_repo

    return issue_triage_repo().get(issue_id)


def _triage_jobs(issue_id: str) -> list[str]:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return list(
            conn.execute(
                sa.text("SELECT status FROM jobs WHERE idempotency_key = :k"), {"k": f"{TRIAGE_JOB_KIND}:{issue_id}"}
            ).scalars()
        )


def _run_triage(issue_id: str) -> dict:
    from app.worker.kinds_issue_triage import run

    return run({"issue_id": issue_id})


def test_a_new_report_waits_for_triage_and_goes_to_the_coordinators(env):
    _rubric_on(env, TRACKER)
    row = file_report(env["client"], env["analyst_token"])

    assert _triage(row["id"])["state"] == "waiting"
    assert _triage_jobs(row["id"]) == ["queued"]
    from app.services.support_sender import deliver_report

    assert deliver_report(row["id"]) is False
    cutover = datetime.now(UTC) - timedelta(days=7)
    assert row["id"] not in {r["id"] for r in repo().list_pending_reports(cutover_at=cutover)}

    assert _run_triage(row["id"]) == {"state": "decided", "responder_id": "default"}
    assert _run_triage(row["id"]) == {"skipped": "not_waiting"}
    triage = _triage(row["id"])
    assert (triage["responder_id"], triage["responder_kind"]) == ("default", "group")
    from src.repositories import issue_triage_repo

    moves = issue_triage_repo().list_moves(row["id"])
    assert [(m["move"], m["from_responder_id"], m["to_responder_id"]) for m in moves] == [("triage", None, "default")]
    assert deliver_report(row["id"]) is False
    assert env["filed"] == []


def _moves(issue_id: str) -> list[dict]:
    from src.repositories import issue_triage_repo

    return issue_triage_repo().list_moves(issue_id)


def test_a_report_triage_gives_the_support_tracker_is_sent(env):
    _rubric_on(env, TRACKER)
    row = file_report(env["client"], env["analyst_token"])
    env["llm"].answer = {"responder_id": "support", "confidence": 0.9, "reason": "Agnes\u0000 itself fails"}

    assert _run_triage(row["id"]) == {"state": "decided", "responder_id": "support"}
    assert env["filed"] == [row["id"]]
    assert repo().get(row["id"])["external_key"] == "SUP-1"
    [call] = env["llm"].calls
    assert call["model"] == "claude-sonnet-5-5"
    assert call["workload"] == "issue_triage"
    assert call["schema"]["properties"]["responder_id"]["enum"] == ["support", "default"]
    assert call["system"] == TRIAGE_SYSTEM + (
        "- `support`: Support. Takes: Agnes itself is broken.\n"
        "- `default`: the coordinators. Takes every report no other responder clearly takes."
    )
    assert '<untrusted field="title">' in call["prompt"]
    assert call["timeout_s"] == 60.0
    assert call["max_tokens"] == 1024
    [move] = _moves(row["id"])
    assert (move["move"], move["to_responder_id"], move["confidence"], move["reason"]) == (
        "triage",
        "support",
        0.9,
        "Agnes itself fails",
    )


def test_a_pinned_triage_model_replaces_the_default(env):
    r = env["client"].post(
        "/api/admin/server-config",
        json={"sections": {"issue_triage": {"model": "claude-haiku-5-5"}}},
        headers=auth(env["admin_token"]),
    )
    assert r.status_code == 200, r.text
    _rubric_on(env, TRACKER)
    row = file_report(env["client"], env["analyst_token"])

    _run_triage(row["id"])
    assert [c["model"] for c in env["llm"].calls] == ["claude-haiku-5-5"]


def test_the_triage_client_is_rebuilt_when_the_llm_runtime_switch_flips(env):
    from src.issue_triage import triage_extractor

    first = triage_extractor()
    assert triage_extractor() is first
    env["flags"]["inprocess_llm_runtime"] = True
    assert triage_extractor() is not first


def test_an_unsure_decision_goes_to_the_coordinators_with_the_pick_recorded(env):
    _rubric_on(env, TRACKER)
    row = file_report(env["client"], env["analyst_token"])
    env["llm"].answer = {"responder_id": "support", "confidence": 0.3, "reason": "maybe Agnes"}

    assert _run_triage(row["id"]) == {"state": "decided", "responder_id": "default"}
    assert env["filed"] == []
    [move] = _moves(row["id"])
    assert (move["move"], move["to_responder_id"], move["confidence"], move["reason"]) == (
        "triage_unsure",
        "default",
        0.3,
        "picked `support`: maybe Agnes",
    )
    assert _triage(row["id"])["confidence"] == 0.3
    thin = file_report(env["client"], env["analyst_token"])
    env["llm"].answer = {"responder_id": "default", "confidence": 0.2, "reason": "too thin"}
    _run_triage(thin["id"])
    assert [m["move"] for m in _moves(thin["id"])] == ["triage"]


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ({"responder_id": "billing", "confidence": 0.9, "reason": "r"}, "TriageAnswerError"),
        ({"responder_id": "support", "confidence": 1.5, "reason": "r"}, "TriageAnswerError"),
        ({"responder_id": "support", "confidence": "high", "reason": "r"}, "TriageAnswerError"),
        ({"responder_id": "support", "confidence": 0.9}, "TriageAnswerError"),
        (LLMQuotaExhaustedError("the provider budget is spent"), "LLMQuotaExhaustedError"),
        (LLMTruncatedError("the answer stopped at max_tokens"), "LLMTruncatedError"),
    ],
)
def test_a_failed_decision_goes_to_the_coordinators(env, answer, error):
    _rubric_on(env, TRACKER)
    row = file_report(env["client"], env["analyst_token"])
    env["llm"].answer = answer

    assert _run_triage(row["id"]) == {"state": "failed", "responder_id": "default"}
    assert env["filed"] == []
    [move] = _moves(row["id"])
    assert (move["move"], move["to_responder_id"], move["reason"]) == (
        "triage_failed",
        "default",
        f"triage failed: {error}",
    )


def test_a_timeout_is_retried_by_the_job_then_goes_to_the_coordinators(env):
    from src.db_pg import get_engine

    _rubric_on(env, TRACKER)
    row = file_report(env["client"], env["analyst_token"])
    env["llm"].answer = LLMTimeoutError("the call budget ran out")

    with pytest.raises(LLMTimeoutError):
        _run_triage(row["id"])
    assert _triage(row["id"])["state"] == "waiting"
    assert env["llm"].calls[0]["max_attempts"] == 1
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE issue_triage SET set_at = set_at - interval '2 minutes' WHERE issue_id = :id"),
            {"id": row["id"]},
        )

    assert _run_triage(row["id"]) == {"state": "failed", "responder_id": "default"}
    assert _moves(row["id"])[0]["reason"] == "triage failed: LLMTimeoutError"


def test_no_ai_key_fails_triage_to_the_coordinators(env, monkeypatch):
    from connectors.llm import factory

    monkeypatch.setattr(
        "connectors.llm.create_extractor_from_env_or_config", factory.create_extractor_from_env_or_config
    )
    for name in ("ANTHROPIC_API_KEY", "LLM_API_KEY", "ANTHROPIC_VERTEX_PROJECT_ID"):
        monkeypatch.delenv(name, raising=False)
    _rubric_on(env, TRACKER)
    row = file_report(env["client"], env["analyst_token"])

    assert _run_triage(row["id"]) == {"state": "failed", "responder_id": "default"}
    assert _moves(row["id"])[0]["reason"] == "triage failed: ValueError"


def test_mostly_unsure_triage_warns_in_the_doctor(env):
    from app.services.instance_doctor import check_issue_triage

    _rubric_on(env, TRACKER)
    env["llm"].answer = {"responder_id": "support", "confidence": 0.1, "reason": "unclear"}
    for n in range(10):
        _run_triage(_create(f"report {n}")["id"])

    assert check_issue_triage()["status"] == "warning"
    env["llm"].answer = {"responder_id": "default", "confidence": 0.9, "reason": "nobody"}
    for n in range(10):
        _run_triage(_create(f"clear {n}")["id"])
    assert check_issue_triage()["status"] == "ok"
    _rubric_on(env)
    assert check_issue_triage()["status"] == "warning"


def _create(title: str, **over: object) -> dict:
    fields = {
        "body": None,
        "kind": "bug",
        "created_by": "analyst1",
        "created_by_email": "analyst@test.com",
        "source_surface": "web",
        "page_url": None,
        "context": None,
    }
    return repo().create(title=title, **{**fields, **over})


def test_the_rubric_date_decides_for_a_report_with_no_triage(env):
    before = _create("before")
    _rubric_on(env, TRACKER)
    env["flags"]["issue_triage"] = False
    after = _create("after")
    env["flags"]["issue_triage"] = True
    from app.services.support_sender import deliver_report

    assert deliver_report(before["id"]) is True
    assert deliver_report(after["id"]) is False
    assert env["filed"] == [before["id"]]
    assert _triage(before["id"]) is None
    assert _triage(after["id"])["state"] == "waiting"
    assert _triage_jobs(after["id"]) == ["queued"]


@pytest.mark.parametrize("mode", [True, False])
def test_a_restricted_report_skips_triage(env, super_admin_on, mode):
    from src.issue_triage import REASON_RESTRICTED, REASON_WITHHELD
    from src.repositories import issue_triage_repo

    if mode:
        super_admin_on(["admin@test.com"])
    _rubric_on(env, TRACKER)
    row = file_report(env["client"], env["admin_token"], page_url="https://agnes.example.com/admin/sessions/s1")

    triage = _triage(row["id"])
    assert (triage["state"], triage["responder_id"]) == ("skipped", "default")
    [move] = issue_triage_repo().list_moves(row["id"])
    assert move["reason"] == (REASON_WITHHELD if mode else REASON_RESTRICTED)
    assert _triage_jobs(row["id"]) == []
    assert repo().get(row["id"])["external_error"] is None
    assert env["filed"] == []
    assert env["llm"].calls == []


def _signals_report() -> dict:
    from src.session_analysis.failure_issues import SIGNALS_SURFACE, SYSTEM_REPORTER_ID

    return _create(
        "Recurring platform failure: unpaired_tool_call",
        created_by=SYSTEM_REPORTER_ID,
        created_by_email=None,
        source_surface=SIGNALS_SURFACE,
    )


@pytest.mark.parametrize(
    ("setting", "super_admin", "restricted_page", "sent"),
    [
        (None, False, False, True),
        (None, True, False, False),
        ("send", True, False, True),
        ("withhold", False, False, False),
        ("send", True, True, False),
    ],
)
def test_the_session_analysis_reports_setting_decides_what_reaches_the_tracker(
    env, super_admin_on, setting, super_admin, restricted_page, sent
):
    from app.services.issue_responders import tracker_refusal
    from app.services.support_sender import RESTRICTED_WITHHELD, deliver_report
    from src.issue_privacy import SIGNALS_TRACKER_SWITCH

    env["flags"]["issue_triage"] = False
    if setting is not None:
        env["flags"][SIGNALS_TRACKER_SWITCH] = setting
    if super_admin:
        super_admin_on(["admin@test.com"])
    if restricted_page:
        row = file_report(env["client"], env["admin_token"], page_url="https://agnes.example.com/admin/sessions/s1")
    else:
        row = _signals_report()

    assert (tracker_refusal(repo().get(row["id"])) is None) is sent
    assert deliver_report(row["id"]) is sent
    assert env["filed"] == ([row["id"]] if sent else [])
    assert repo().get(row["id"])["external_error"] == (None if sent else RESTRICTED_WITHHELD)


def test_triage_never_offers_a_support_tracker_that_would_refuse_the_report(env):
    from src.issue_privacy import SIGNALS_TRACKER_SWITCH
    from src.issue_triage import REASON_TRACKER_REFUSED
    from src.repositories import issue_triage_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="data-team", description="t", created_by="test")
    user_group_members_repo().add_member("analyst1", group["id"], source="admin", added_by="test")
    data = {"id": "data", "name": "Data", "description": "Numbers.", "kind": "group", "group_id": group["id"]}
    _rubric_on(env, TRACKER, data)
    env["flags"][SIGNALS_TRACKER_SWITCH] = "send"
    env["llm"].answer = {"responder_id": "support", "confidence": 0.9, "reason": "a platform code"}
    sent = _signals_report()
    assert _run_triage(sent["id"]) == {"state": "decided", "responder_id": "support"}
    assert env["filed"] == [sent["id"]]

    env["flags"][SIGNALS_TRACKER_SWITCH] = "withhold"
    env["llm"].answer = {"responder_id": "default", "confidence": 0.9, "reason": "fits nobody"}
    kept = _signals_report()
    assert _run_triage(kept["id"]) == {"state": "decided", "responder_id": "default"}
    offered = [call["schema"]["properties"]["responder_id"]["enum"] for call in env["llm"].calls]
    assert offered == [["support", "data", "default"], ["data", "default"]]

    _rubric_on(env, TRACKER)
    alone = _signals_report()
    assert _run_triage(alone["id"]) == {"state": "decided", "responder_id": "default"}
    [move] = issue_triage_repo().list_moves(alone["id"])
    assert move["reason"] == REASON_TRACKER_REFUSED
    assert len(env["llm"].calls) == 2

    from app.services.support_sender import deliver_report
    from src.issue_triage import load_rubric

    env["flags"][SIGNALS_TRACKER_SWITCH] = "send"
    pending = _signals_report()
    assigned = issue_triage_repo().assign(
        pending["id"],
        state="decided",
        responder=load_rubric().responder("support"),
        confidence=None,
        reason="a platform code",
        actor_id=None,
        move="triage",
        from_states=("waiting",),
    )
    assert assigned is not None
    env["flags"][SIGNALS_TRACKER_SWITCH] = "withhold"
    assert deliver_report(pending["id"]) is False
    assert (_triage(pending["id"])["responder_id"], repo().get(pending["id"])["external_error"]) == ("default", None)
    assert issue_triage_repo().list_moves(pending["id"])[-1]["reason"] == REASON_TRACKER_REFUSED
    assert env["filed"] == [sent["id"]]


def test_the_rubric_as_shown_saves_back_unchanged_and_unknown_fields_are_still_refused(env):
    _rubric_on(env, TRACKER)
    shown = env["client"].get(RUBRIC, headers=auth(env["admin_token"])).json()
    assert {"default_group_id", "enabled_at", "updated_at", "updated_by"} <= shown.keys()
    assert shown["coordinators_description"] is None

    saved = _put_rubric(env, **shown)
    assert saved.status_code == 200, saved.text
    assert (saved.json()["responders"], saved.json()["enabled"]) == (shown["responders"], True)
    assert _put_rubric(env, **shown, colour="red").status_code == 422


def test_the_coordinators_description_round_trips_through_the_cli_and_reaches_the_prompt(env, tmp_path, monkeypatch):
    from cli.main import app
    from tests._cli import CliRunner

    headers = auth(env["admin_token"])
    monkeypatch.setattr("cli.commands.admin_issue.api_get", lambda path, **kw: env["client"].get(path, headers=headers))
    monkeypatch.setattr(
        "cli.commands.admin_issue.api_put", lambda path, **kw: env["client"].put(path, headers=headers, **kw)
    )
    takes = "Requests only a super admin can run, such as moving an app to another owner."
    rubric = tmp_path / "rubric.json"
    rubric.write_text(json.dumps({"responders": [TRACKER], "coordinators_description": takes, "enabled": True}))
    runner = CliRunner()
    assert runner.invoke(app, ["admin", "issue", "rubric", "set", str(rubric)]).exit_code == 0
    shown = runner.invoke(app, ["admin", "issue", "rubric", "show"])
    assert takes in shown.output
    as_json = json.loads(runner.invoke(app, ["admin", "issue", "rubric", "show", "--json"]).output)
    assert as_json["coordinators_description"] == takes

    row = file_report(env["client"], env["analyst_token"])
    _run_triage(row["id"])
    [call] = env["llm"].calls
    assert call["system"].endswith(
        f"- `default`: the coordinators. Takes every report no other responder clearly takes. Also takes: {takes}"
    )

    too_long = _put_rubric(env, responders=[TRACKER], coordinators_description="x" * 2001)
    assert too_long.status_code == 400, too_long.text
    assert too_long.json()["detail"]["error"] == "invalid_rubric"
    assert (
        _put_rubric(env, responders=[TRACKER], coordinators_description="  ").json()["coordinators_description"] is None
    )


def test_the_rubric_refuses_coordinators_nobody_staffs(env):
    from src.repositories import user_groups_repo

    empty = user_groups_repo().create(name="coordinators-empty", description="t", created_by="test")
    refused = _put_rubric(env, responders=[TRACKER], coordinators_group_id=empty["id"], enabled=True)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["error"] == "coordinators_empty"
    unknown = _put_rubric(
        env,
        responders=[{"id": "data", "name": "Data", "description": "d", "kind": "group", "group_id": "nope"}],
    )
    assert unknown.status_code == 400, unknown.text
    env["flags"]["issue_triage"] = False
    assert env["client"].get(RUBRIC, headers=auth(env["admin_token"])).status_code == 404


def test_switching_triage_off_releases_a_waiting_report(env):
    _rubric_on(env, TRACKER)
    row = file_report(env["client"], env["analyst_token"])
    env["flags"]["issue_triage"] = False

    assert _run_triage(row["id"]) == {"released": "triage_off"}
    assert _triage(row["id"]) is None
    assert env["filed"] == [row["id"]]


def test_a_report_whose_triage_job_was_lost_is_queued_again(env):
    from src.db_pg import get_engine
    from src.repositories import issue_triage_repo

    _rubric_on(env, TRACKER)
    row = file_report(env["client"], env["analyst_token"])
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE jobs SET status = 'failed' WHERE idempotency_key = :k"),
            {"k": f"{TRIAGE_JOB_KIND}:{row['id']}"},
        )
        conn.execute(
            sa.text("UPDATE issue_triage SET set_at = set_at - interval '1 hour' WHERE issue_id = :id"),
            {"id": row["id"]},
        )

    assert issue_triage_repo().requeue_stale_waiting(older_than_seconds=600) == 1
    assert issue_triage_repo().requeue_stale_waiting(older_than_seconds=600) == 0
    assert sorted(_triage_jobs(row["id"])) == ["failed", "queued"]


def _push(env, *changes: dict) -> dict:
    r = env["client"].post(
        "/api/support/changes",
        json={"contract_version": 1, "per_change_results": True, "changes": list(changes)},
        headers=auth(PUSH_SECRET),
    )
    assert r.status_code == 200, r.text
    return r.json()


def _change(issue_id: str, key: str, updated_at: str, **over) -> dict:
    return {"issue_id": issue_id, "issue_key": key, "status": "resolved", "updated_at": updated_at, **over}


def _comment(comment_id: str, created_at: str) -> dict:
    return {"id": comment_id, "body": "L1 reply", "author_kind": "admin", "created_at": created_at}


def _sent_to_tracker(env) -> dict:
    env["llm"].answer = {"responder_id": "support", "confidence": 0.9, "reason": "Agnes fails"}
    _rubric_on(env, TRACKER)
    row = file_report(env["client"], env["analyst_token"])
    _run_triage(row["id"])
    assert repo().get(row["id"])["external_key"] == "SUP-1"
    return row


def _pending(issue_id: str) -> bool:
    cutover = datetime.now(UTC) - timedelta(days=7)
    return issue_id in {r["id"] for r in repo().list_pending_reports(cutover_at=cutover)}


def _assert_held(issue_id: str) -> None:
    from app.services.support_sender import deliver_report

    assert deliver_report(issue_id) is False
    assert not _pending(issue_id)


def _reassign(issue_id: str, responder, reason: str) -> bool:
    from src.repositories import issue_triage_repo

    return issue_triage_repo().assign(
        issue_id,
        state="decided",
        responder=responder,
        confidence=None,
        reason=reason,
        actor_id="admin1",
        move="reassign",
        from_states=("decided",),
    )


def test_a_decline_hands_the_report_to_the_coordinators_and_releases_the_key(env):
    row = _sent_to_tracker(env)
    body = _push(
        env,
        _change(
            row["id"],
            "SUP-1",
            T0,
            comments=[_comment("c1", T0)],
            declined=DECLINED,
            replies_closed=True,
            resolved_by="Jana Novakova",
        ),
    )
    assert (body["applied"], body["ignored_changes"], body["rejected_changes"]) == (1, [], [])

    report = repo().get(row["id"])
    assert (report["status"], report["external_key"], report["external_key_history"]) == ("open", None, ["SUP-1"])
    assert (report["resolved_at"], report["resolved_by"], report["external_replies_closed"]) == (None, None, False)
    assert [c["external_comment_id"] for c in repo().list_comments(row["id"])] == ["c1"]
    triage = _triage(row["id"])
    assert (triage["state"], triage["responder_id"], triage["responder_kind"]) == ("decided", "default", "group")
    decline = _moves(row["id"])[-1]
    assert (decline["move"], decline["from_responder_id"], decline["to_responder_id"]) == (
        "decline",
        "support",
        "default",
    )
    assert (decline["reason"], decline["actor_id"], decline["actor_name"]) == (
        DECLINED["reason"],
        None,
        "Jana Novakova",
    )

    _assert_held(row["id"])
    from src.issue_triage import load_rubric, resolve_responder

    assert _reassign(row["id"], resolve_responder(load_rubric(), "support"), "back to support")
    _assert_held(row["id"])
    add_comment(env["client"], row["id"], env["analyst_token"])
    assert row["id"] not in {c["issue_id"] for c in repo().list_pending_comments()}
    assert env["filed"] == [row["id"]]

    t1 = "2026-10-29T08:00:00+00:00"
    later = _push(env, _change(row["id"], "SUP-1", t1, comments=[_comment("c1", T0), _comment("c2", t1)]))
    assert later["applied"] == 0
    assert later["ignored_changes"] == [
        {"index": 0, "issue_id": row["id"], "issue_key": "SUP-1", "reason": "released", "linked_key": None}
    ]
    assert len(repo().list_comments(row["id"])) == 2
    assert repo().get(row["id"])["external_key"] is None
    seen = env["client"].get(f"/api/issues/{row['id']}", headers=auth(env["analyst_token"]))
    assert seen.status_code == 200 and "data team" not in seen.text


@pytest.mark.parametrize("off", ["switch", "rubric", "no_key"])
def test_without_triage_a_decline_resolves_the_report_as_today(env, off):
    row = _sent_to_tracker(env)
    change = _change(row["id"], "SUP-1", T0, declined=DECLINED, resolved_by="Jana Novakova")
    if off == "switch":
        env["flags"]["issue_triage"] = False
    elif off == "rubric":
        _put_rubric(env, responders=[TRACKER], enabled=False)
    else:
        del change["declined"]

    assert _push(env, change)["applied"] == 1
    report = repo().get(row["id"])
    assert (report["status"], report["external_key"], report["resolved_by"]) == ("resolved", "SUP-1", "Jana Novakova")
    assert [m["move"] for m in _moves(row["id"])] == ["triage", "support_resolve"]


def test_a_decline_of_a_report_filed_before_the_rubric_gives_it_a_responder(env):
    from app.services.support_sender import deliver_report

    before = _create("before")
    assert deliver_report(before["id"]) is True
    _rubric_on(env, TRACKER)

    declined = {**DECLINED, "reason": None}
    _push(env, _change(before["id"], "SUP-1", T0, declined=declined))

    triage = _triage(before["id"])
    assert (triage["state"], triage["responder_id"]) == ("decided", "default")
    [move] = _moves(before["id"])
    assert (move["move"], move["from_responder_id"], move["reason"]) == ("decline", None, "no reason given")
    _assert_held(before["id"])


def test_a_decline_after_the_report_left_the_support_tracker_applies_nothing_of_it(env):
    from src.issue_triage import default_responder, load_rubric

    row = _sent_to_tracker(env)
    assert _reassign(row["id"], default_responder(load_rubric()), "taken back")

    assert _push(env, _change(row["id"], "SUP-1", T0, declined=DECLINED, resolved_by="Jana Novakova"))["applied"] == 1
    report = repo().get(row["id"])
    assert (report["status"], report["external_key"], report["resolved_by"]) == ("open", "SUP-1", None)
    assert [m["move"] for m in _moves(row["id"])] == ["triage", "reassign"]


@pytest.mark.parametrize(
    "declined, status, key",
    [
        ("yes", "resolved", "SUP-1"),
        ({**DECLINED, "by": ""}, "resolved", "SUP-1"),
        ({**DECLINED, "at": "2026-10-28T21:57:28"}, "resolved", "SUP-1"),
        (DECLINED, "open", "SUP-1"),
        (DECLINED, "resolved", None),
    ],
)
def test_a_malformed_decline_refuses_its_change(env, declined, status, key):
    row = _sent_to_tracker(env)
    change = _change(row["id"], key, T0, status=status, declined=declined)

    body = _push(env, change)
    assert body["applied"] == 0
    assert [r["index"] for r in body["rejected_changes"]] == [0]
    assert repo().get(row["id"])["status"] == "open"


def test_a_filing_answer_arriving_after_a_decline_does_not_link_the_report_again(env):
    row = _sent_to_tracker(env)
    _push(env, _change(row["id"], "SUP-1", T0, declined=DECLINED))

    assert repo().mark_external_filed(row["id"], external_key="SUP-1") is False
    assert repo().get(row["id"])["external_key"] is None
