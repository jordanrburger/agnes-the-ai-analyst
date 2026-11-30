from __future__ import annotations

import json
import subprocess
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.auth_error_literals import AUTH_DETAIL_BY_REASON

pytestmark = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)

UNKNOWN = AUTH_DETAIL_BY_REASON["pat_unknown"]
JOBS = [
    {"name": "sync", "command": "python sync.py --full", "schedule": "every 15m", "timeout_s": 600},
    {"name": "report", "command": "python report.py", "schedule": "manual"},
]
MAPPING = {"columns": [{"name": "email", "type": "VARCHAR"}], "primary_key": ["email"]}


class _Runner:
    def __init__(self):
        self.up_calls: list = []
        self.jobs: dict[str, dict] = {}
        self.removed: list[str] = []
        self.stopped: list[str] = []

    def up(self, slug, spec, config_json):
        self.up_calls.append((slug, spec, config_json))
        return {"status": "started"}

    def stop(self, *a, **kw):
        return {"status": "removed"}

    def status(self, *a, **kw):
        return {"container": "running", "ready": True}

    def logs(self, *a, **kw):
        return ""

    def containers(self):
        return [
            {"name": job["spec"]["name"], "kind": "job", "slug": job["slug"], "run_id": rid}
            for rid, job in self.jobs.items()
        ]

    def job_up(self, slug, run_id, spec, config_json, params_json="{}"):
        self.jobs[run_id] = {
            "slug": slug,
            "spec": spec,
            "config": config_json,
            "params": json.loads(params_json),
            "container": "running",
            "exit_code": None,
        }
        return {"status": "started", "name": spec["name"]}

    def job_status(self, slug, run_id):
        job = self.jobs.get(run_id)
        if job is None:
            return {"container": "absent", "exit_code": None}
        return {"container": job["container"], "exit_code": job["exit_code"]}

    def job_logs(self, slug, run_id, tail_bytes):
        return self.jobs[run_id].get("logs", "")

    def job_stop(self, slug, run_id):
        self.stopped.append(run_id)
        self.jobs[run_id].update(container="exited", exit_code=143, logs="row 40 of 90\n")
        return {"status": "stopped"}

    def job_rm(self, slug, run_id, config_dir):
        self.removed.append(run_id)
        return {"status": "removed" if self.jobs.pop(run_id, None) is not None else "absent"}

    def exit(self, run_id, exit_code, logs):
        self.jobs[run_id].update(container="exited", exit_code=exit_code, logs=logs)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    import app.api.data_apps as data_apps_api
    from app import instance_config, switches
    from app.auth.jwt import create_access_token
    from app.coordination.factory import reset_coordination_for_tests
    from src.repositories import (
        data_apps_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    real = switches.switch_value
    flags = {
        "data_app_jobs": True,
        "service_accounts_v2": True,
        "data_app_table_snapshots": True,
        "data_app_service_identity": True,
        "synced_row_rules": True,
        "owned_groups": True,
    }
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
    monkeypatch.setenv("AGNES_VAULT_KEY", "Z3Vlc3Mtd2hhdC10aGlzLWlzLWEtZmVybmV0LWtleS0wMDE=")
    instance_config._instance_config = None
    reset_coordination_for_tests()
    runner = _Runner()
    monkeypatch.setattr(data_apps_api, "_runner", lambda: runner)

    users_repo().create(id="owner1", email="owner@test.com", name="Owner")
    authors = user_groups_repo().create(name="App authors", description="test")
    user_group_members_repo().add_member("owner1", authors["id"], source="system_seed")
    resource_grants_repo().create(
        group_id=authors["id"], resource_type="data_app_authoring", resource_id="data_app_authoring"
    )
    app_id = data_apps_repo().create(slug="sync", name="Org sync", owner_user_id="owner1")
    yield {
        "client": seeded_app_both["client"],
        "admin": _auth(seeded_app_both["admin_token"]),
        "viewer": _auth(seeded_app_both["analyst_token"]),
        "owner": _auth(create_access_token("owner1", "owner@test.com")),
        "data_dir": seeded_app_both["data_dir"],
        "app_id": app_id,
        "runner": runner,
        "flags": flags,
    }
    instance_config._instance_config = None


def _commit(env, files: dict[str, str], branch: str = "main") -> None:
    from src.data_apps.git_repos import init_app_repo

    repo_dir = init_app_repo("sync")
    work = env["data_dir"] / f"work-{uuid.uuid4().hex[:8]}"
    subprocess.run(["git", "clone", str(repo_dir), str(work)], check=True, capture_output=True)
    if branch != "main":
        subprocess.run(
            ["git", "-C", str(work), "checkout", "-B", branch, f"origin/{branch}"], check=True, capture_output=True
        )
    for path, content in files.items():
        (work / path).parent.mkdir(parents=True, exist_ok=True)
        (work / path).write_text(content)
    subprocess.run(["git", "-C", str(work), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(work), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "c"],
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "-C", str(work), "push", "origin", f"HEAD:{branch}"], check=True, capture_output=True)


def _deploy(env, jobs: object) -> dict:
    _commit(env, {"agnes-config/jobs.json": jobs if isinstance(jobs, str) else json.dumps(jobs)})
    deployed = env["client"].post("/api/data-apps/sync/deploy", json={}, headers=env["owner"])
    assert deployed.status_code == 200, deployed.text
    return deployed.json()


def _sql(statement: str, **params) -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text(statement), params)


def _audit(action: str) -> list[tuple[str | None, dict]]:
    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action=action, limit=20)
    return [(r["user_id"], json.loads(r["params"]) if isinstance(r["params"], str) else r["params"]) for r in rows]


def _sweep() -> dict:
    from app.services.data_app_jobs import run_data_app_jobs_due

    return run_data_app_jobs_due({})


def _run(env, run_id: str, job: str = "sync") -> dict:
    answered = env["client"].get(f"/api/data-apps/sync/jobs/{job}/runs/{run_id}", headers=env["owner"])
    assert answered.status_code == 200, answered.text
    return answered.json()


def test_a_deploy_applies_the_jobs_file_and_a_rollback_restores_its_jobs(env):
    client, owner = env["client"], env["owner"]

    first = _deploy(env, JOBS)["jobs"]
    assert (first["status"], first["jobs"], first["added"], first["enabled"]) == (
        "applied",
        ["sync", "report"],
        ["sync", "report"],
        True,
    )
    listed = client.get("/api/data-apps/sync/jobs", headers=owner).json()
    assert [(j["name"], j["schedule"], j["timeout_s"], j["last_run"]) for j in listed["data"]] == [
        ("sync", "every 15m", 600, None),
        ("report", "manual", 3600, None),
    ]
    assert (listed["enabled"], listed["data"][1]["next_run_at"]) == (True, None)
    deployment = client.get("/api/data-apps/sync/deployments", headers=owner).json()["deployments"][0]["id"]

    refused = _deploy(env, [{**JOBS[0], "schedule": "every 2m"}])["jobs"]
    assert (refused["status"], refused["error"], refused["removed"]) == (
        "error",
        "job_schedule_too_frequent",
        ["report", "sync"],
    )
    assert client.get("/api/data-apps/sync/jobs", headers=owner).json()["data"] == []
    for broken, code in (
        ("[{", "jobs_file_invalid_json"),
        ('[{"name": "Sync", "command": "x", "schedule": "manual"}]', "job_name_invalid"),
    ):
        assert _deploy(env, broken)["jobs"]["error"] == code

    assert (
        client.post(f"/api/data-apps/sync/deployments/{deployment}/approve", json={}, headers=owner).status_code == 200
    )
    rolled = client.post(f"/api/data-apps/sync/deployments/{deployment}/rollback", json={}, headers=owner)
    assert rolled.status_code == 200, rolled.text
    assert rolled.json()["jobs"]["added"] == ["sync", "report"]
    assert [j["name"] for j in client.get("/api/data-apps/sync/jobs", headers=owner).json()["data"]] == [
        "sync",
        "report",
    ]
    applied = _audit("data_app.jobs_apply")
    assert [(actor, params["status"]) for actor, params in applied][-1] == ("owner1", "applied")

    assert client.get("/api/data-apps/sync/jobs", headers=env["viewer"]).status_code == 403


def test_a_run_by_hand_starts_a_one_off_container_and_the_sweep_records_how_it_ended(env):
    from src.repositories import access_token_repo, data_app_jobs_repo

    client, owner, runner = env["client"], env["owner"], env["runner"]
    _deploy(env, JOBS)

    assert client.post("/api/data-apps/sync/jobs/sync/runs", headers=env["viewer"]).status_code == 403
    assert client.post("/api/data-apps/sync/jobs/nope/runs", headers=owner).status_code == 404
    started = client.post("/api/data-apps/sync/jobs/sync/runs", headers=owner)
    assert started.status_code == 202, started.text
    run = started.json()
    assert (run["status"], run["triggered_by"], run["triggered_by_email"]) == ("running", "owner1", "owner@test.com")
    again = client.post("/api/data-apps/sync/jobs/sync/runs", headers=owner)
    assert (again.status_code, again.json()["detail"]["error"]) == (409, "data_app_job_running")

    container = runner.jobs[run["id"]]
    spec = container["spec"]
    assert spec["name"] == f"agnes-dataapp-sync_job-{run['id']}"
    assert (spec["env"]["AGNES_JOB_COMMAND"], spec["env"]["PYTHONUNBUFFERED"], spec["entrypoint"][:3]) == (
        "python sync.py --full",
        "1",
        ["/usr/bin/timeout", "--kill-after=30", "600"],
    )
    assert spec["labels"]["agnes.data-app-job-run"] == run["id"]
    token = container["config"]["dataApp"]["secrets"]["AGNES_TOKEN"]
    credentials = data_app_jobs_repo().running_runs(env["app_id"])[0]["credential_ids"]
    minted = access_token_repo().get_by_id(credentials[0])
    assert (minted["user_id"], minted["name"]) == ("owner1", "data-app-job:sync")
    assert client.get("/api/data-apps/sync/tables", headers=_auth(token)).status_code == 200

    runner.exit(run["id"], 0, "starting\n\x1b[32mpushed 3 rows\x1b[0m\n\n")
    assert _sweep()["reaped"]["finished"] == 1
    done = _run(env, run["id"])
    assert (done["status"], done["exit_code"], done["summary"]) == ("succeeded", 0, "pushed 3 rows")
    assert "starting" in done["log_tail"]
    assert run["id"] in runner.removed
    assert [access_token_repo().get_by_id(token_id) for token_id in credentials] == [None, None]
    assert client.get("/api/data-apps/sync/tables", headers=_auth(token)).json()["detail"] == UNKNOWN

    second = client.post("/api/data-apps/sync/jobs/sync/runs", headers=owner).json()
    runner.exit(second["id"], 3, "Traceback\nValueError: no rows\n")
    _sweep()
    assert (_run(env, second["id"])["status"], _run(env, second["id"])["exit_code"]) == ("failed", 3)
    page = client.get("/api/data-apps/sync/jobs/sync/runs?limit=1", headers=owner).json()
    assert ([r["id"] for r in page["data"]], page["has_more"], page["next_cursor"]) == (
        [second["id"]],
        True,
        second["id"],
    )
    rest = client.get(f"/api/data-apps/sync/jobs/sync/runs?limit=1&cursor={page['next_cursor']}", headers=owner).json()
    assert [r["id"] for r in rest["data"]] == [run["id"]]
    listed = client.get("/api/data-apps/sync/jobs", headers=owner).json()["data"][0]
    assert (listed["last_run"]["status"], listed["last_run"]["summary"]) == ("failed", "ValueError: no rows")
    starts = [
        (actor, params["triggered_by"], params["outcome"])
        for actor, params in _audit("data_app.job_run")
        if "triggered_by" in params
    ]
    assert starts == [("owner1", "owner1", "started")] * 2

    third = client.post("/api/data-apps/sync/jobs/sync/runs", headers=owner).json()
    assert client.delete("/api/data-apps/sync", headers=owner).status_code == 204
    assert third["id"] in runner.removed
    assert data_app_jobs_repo().running_runs() == []


def test_the_sweep_starts_due_jobs_stops_a_run_past_its_time_and_marks_a_lost_one(env):
    from src.repositories import data_app_jobs_repo

    runner = env["runner"]
    _deploy(env, JOBS)
    assert _sweep()["started"] == 0

    _sql("UPDATE data_app_jobs SET defined_at = now() - interval '1 hour'")
    assert _sweep()["started"] == 1
    [scheduled] = data_app_jobs_repo().running_runs()
    assert (scheduled["job_name"], scheduled["triggered_by"]) == ("sync", "schedule")
    assert [(actor, params["triggered_by"]) for actor, params in _audit("data_app.job_run")] == [(None, "schedule")]
    assert _sweep() == {
        "reaped": {"finished": 0, "timed_out": 0, "lost": 0, "unreachable": 0, "orphans": 0},
        "started": 0,
    }

    _sql("UPDATE data_app_job_runs SET started_at = now() - interval '2 hours'")
    assert _sweep()["reaped"]["timed_out"] == 1
    timed_out = _run(env, scheduled["id"])
    assert (timed_out["status"], timed_out["exit_code"], timed_out["summary"]) == ("timed_out", 143, "row 40 of 90")
    assert runner.stopped == [scheduled["id"]]

    _sql("UPDATE data_app_job_runs SET started_at = now() - interval '2 hours'")
    assert _sweep()["started"] == 1
    [next_run] = data_app_jobs_repo().running_runs()
    runner.jobs.pop(next_run["id"])
    runner.jobs["0" * 32] = {"slug": "sync", "spec": {"name": "agnes-dataapp-sync_job-" + "0" * 32}}
    _sql("UPDATE data_app_job_runs SET started_at = now() - interval '1 hour' WHERE id = :id", id=next_run["id"])
    swept = _sweep()
    assert (swept["reaped"]["lost"], swept["reaped"]["orphans"]) == (1, 1)
    assert _run(env, next_run["id"])["status"] == "lost"
    assert "0" * 32 in runner.removed


def test_off_no_run_starts_but_a_running_one_is_still_recorded_and_its_tokens_deleted(env):
    from services.scheduler.__main__ import _data_app_jobs_due_schedule
    from src.repositories import access_token_repo, data_app_jobs_repo

    client, owner, runner = env["client"], env["owner"], env["runner"]
    _deploy(env, JOBS)
    run = client.post("/api/data-apps/sync/jobs/sync/runs", headers=owner).json()
    credentials = data_app_jobs_repo().running_runs(env["app_id"])[0]["credential_ids"]

    env["flags"]["data_app_jobs"] = False
    assert _data_app_jobs_due_schedule() == "every 1m"
    assert client.get("/api/data-apps/sync/jobs", headers=owner).json()["enabled"] is False
    off = client.post("/api/data-apps/sync/jobs/report/runs", headers=owner)
    assert (off.status_code, off.json()["detail"]["error"]) == (409, "data_app_jobs_disabled")
    assert off.json()["detail"]["setting_href"].endswith("#setting-features-data-app-jobs")
    _sql("UPDATE data_app_jobs SET defined_at = now() - interval '1 hour'")

    runner.exit(run["id"], 0, "pushed 3 rows\n")
    swept = _sweep()
    assert (swept["reaped"]["finished"], swept["started"]) == (1, 0)
    assert _run(env, run["id"])["status"] == "succeeded"
    assert run["id"] in runner.removed
    assert [access_token_repo().get_by_id(token_id) for token_id in credentials] == [None, None]
    assert _sweep() == {"reaped": {}, "started": 0, "switched_off": "data_app_jobs"}


def test_a_bound_app_job_runs_as_its_account_and_tells_admins_when_it_fails(env):
    from app.services.data_app_jobs import problem_source, settle_run
    from app.services.service_problems import EVENT_PREFIX, KIND
    from src.repositories import access_token_repo, data_app_jobs_repo, notifications_inbox_repo

    client, owner, admin, runner = env["client"], env["owner"], env["admin"], env["runner"]
    _deploy(env, JOBS)
    account = client.post("/api/admin/service-accounts", json={"name": "Sync HR", "slug": "sync-hr"}, headers=admin)
    assert account.status_code == 201, account.text
    account_id = account.json()["id"]
    bound = client.patch("/api/data-apps/sync", json={"data_identity": f"service_account:{account_id}"}, headers=admin)
    assert bound.status_code == 200, bound.text

    def open_problems() -> list[str]:
        prefix = f"{EVENT_PREFIX}{problem_source('sync')}:"
        return sorted({str(r["event_key"]) for r in notifications_inbox_repo().open_by_event_prefix(KIND, prefix)})

    run = client.post("/api/data-apps/sync/jobs/sync/runs", headers=owner).json()
    assert runner.jobs[run["id"]]["spec"]["env"]["AGNES_DATA_IDENTITY"] == "service_account"
    credentials = data_app_jobs_repo().running_runs()[0]["credential_ids"]
    assert access_token_repo().get_by_id(credentials[0])["user_id"] == account_id
    token = _auth(runner.jobs[run["id"]]["config"]["dataApp"]["secrets"]["AGNES_TOKEN"])
    assert client.get("/api/data-apps/sync/tables", headers=token).status_code == 200
    assert client.get("/api/admin/service-accounts", headers=token).status_code == 401
    runner.exit(run["id"], 3, "ValueError: the source said 401\n")
    _sweep()
    assert open_problems() == [f"{EVENT_PREFIX}job:sync:sync"]

    retry = client.post("/api/data-apps/sync/jobs/sync/runs", headers=owner).json()
    other = client.post("/api/data-apps/sync/jobs/report/runs", headers=owner).json()
    runner.exit(other["id"], 0, "ok\n")
    _sweep()
    assert open_problems() == [f"{EVENT_PREFIX}job:sync:sync"]

    runner.exit(retry["id"], 0, "pushed 1 row\n")
    settle_run(retry["id"])
    assert _run(env, retry["id"])["status"] == "succeeded"
    tick = _sweep()
    assert tick["started"] == 0 and not any(tick["reaped"].values())
    assert open_problems() == []

    retry = client.post("/api/data-apps/sync/jobs/sync/runs", headers=owner).json()
    unbound = client.patch("/api/data-apps/sync", json={"data_identity": "owner"}, headers=admin)
    assert unbound.status_code == 200, unbound.text
    assert [access_token_repo().get_by_id(t) for t in data_app_jobs_repo().running_runs()[0]["credential_ids"]] == [
        None,
        None,
    ]
    assert open_problems() == []
    runner.exit(retry["id"], 0, "pushed 1 row\n")
    _sweep()

    rebound = client.patch(
        "/api/data-apps/sync", json={"data_identity": f"service_account:{account_id}"}, headers=admin
    )
    assert rebound.status_code == 200, rebound.text
    detail = client.get(f"/api/admin/service-accounts/{account_id}", headers=admin).json()
    [app] = detail["bound_apps"]
    assert [(j["name"], j["last_run_status"], j["last_run_summary"]) for j in app["jobs"]] == [
        ("sync", "succeeded", "pushed 1 row"),
        ("report", "succeeded", "ok"),
    ]


def test_a_failure_whose_report_failed_part_way_reaches_every_admin_once_later(env, monkeypatch):
    from app.auth.jwt import create_access_token
    from app.services import service_problems
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo
    from src.repositories.notifications_inbox_pg import NotificationsInboxPgRepository

    client, owner, admin, runner = env["client"], env["owner"], env["admin"], env["runner"]
    users_repo().create(id="admin2", email="admin2@test.com", name="Second admin")
    admins = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    user_group_members_repo().add_member("admin2", admins["id"], source="system_seed")
    second = _auth(create_access_token("admin2", "admin2@test.com"))
    _deploy(env, JOBS)
    account = client.post("/api/admin/service-accounts", json={"name": "Sync HR", "slug": "sync-hr"}, headers=admin)
    identity = {"data_identity": f"service_account:{account.json()['id']}"}
    assert client.patch("/api/data-apps/sync", json=identity, headers=admin).status_code == 200
    posts: list[dict] = []
    monkeypatch.setattr("app.services.sync_notifier._alert_webhook_url", lambda: "https://hooks.example/outages")
    monkeypatch.setattr("services.telegram_bot.sender.post_webhook", lambda url, body: posts.append(body))
    real_upsert = NotificationsInboxPgRepository.upsert_rolling
    writes: list[str] = []

    def second_write_fails(self, **kwargs):
        writes.append(kwargs["user_id"])
        if len(writes) == 2:
            raise RuntimeError("the inbox did not answer")
        return real_upsert(self, **kwargs)

    def alerts() -> list[dict]:
        items = [i for h in (admin, second) for i in client.get("/api/notifications", headers=h).json()["items"]]
        return [i for i in items if i["kind"] == service_problems.KIND]

    run = client.post("/api/data-apps/sync/jobs/sync/runs", headers=owner).json()
    monkeypatch.setattr(NotificationsInboxPgRepository, "upsert_rolling", second_write_fails)
    runner.exit(run["id"], 3, "ValueError: the source said 401\n")
    _sweep()
    [first] = alerts()
    assert (_run(env, run["id"])["status"], posts) == ("failed", [])

    for _ in range(2):
        _sweep()
        assert [(i["title"], i["resolved_at"]) for i in alerts()] == [("App Org sync jobs: Job sync failed", None)] * 2
        assert first in alerts() and len(posts) == 1


def test_a_job_token_reaches_only_its_app_and_the_job_rights_of_its_account(env):
    import jwt as pyjwt

    from src.repositories import data_app_jobs_repo

    client, owner, admin, runner = env["client"], env["owner"], env["admin"], env["runner"]
    refused = client.post(
        "/api/admin/service-accounts",
        json={"name": "Bad", "slug": "bad", "job_scopes": ["read:data"]},
        headers=admin,
    )
    assert (refused.status_code, refused.json()["detail"]["error"]) == (422, "job_scope_invalid")
    plain = client.post("/api/admin/service-accounts", json={"name": "Plain", "slug": "plain"}, headers=admin).json()
    assert plain["job_scopes"] == []
    granted = client.post(
        "/api/admin/service-accounts",
        json={"name": "Sync", "slug": "sync-acct", "job_scopes": ["write:own-groups"]},
        headers=admin,
    ).json()
    assert granted["job_scopes"] == ["write:own-groups"]
    _deploy(env, JOBS)

    def job_token(account_id: str | None) -> tuple[dict, dict]:
        identity = f"service_account:{account_id}" if account_id else "owner"
        assert client.patch("/api/data-apps/sync", json={"data_identity": identity}, headers=admin).status_code == 200
        run = client.post("/api/data-apps/sync/jobs/sync/runs", headers=owner).json()
        token = runner.jobs[run["id"]]["config"]["dataApp"]["secrets"]["AGNES_TOKEN"]
        return run, _auth(token)

    run, token = job_token(granted["id"])
    claims = pyjwt.decode(token["Authorization"].split()[1], options={"verify_signature": False})
    assert (claims["scopes"], claims["job_run"]) == (["data-app:sync", "write:own-groups"], run["id"])
    assert client.get("/api/own-groups", headers=token).status_code == 200
    assert client.get("/api/data-apps/sync/tables", headers=token).status_code == 200
    assert client.get("/api/data-apps/other/tables", headers=token).status_code == 401
    assert client.get("/api/admin/service-accounts", headers=token).status_code == 401
    assert client.post("/auth/tokens", json={"name": "x", "expires_in_days": 1}, headers=token).status_code == 401
    web = runner.up_calls[-1][2]["dataApp"]["secrets"]["AGNES_TOKEN"]
    assert "scopes" not in pyjwt.decode(web, options={"verify_signature": False})
    assert client.get("/api/own-groups", headers=_auth(web)).status_code == 401
    _sql("UPDATE data_app_job_runs SET status = 'succeeded' WHERE id = :id", id=run["id"])
    assert client.get("/api/data-apps/sync/tables", headers=token).status_code == 401

    run, token = job_token(plain["id"])
    assert client.get("/api/own-groups", headers=token).status_code == 401
    assert client.get("/api/data-apps/sync/tables", headers=token).status_code == 200
    _sql("UPDATE data_app_job_runs SET status = 'succeeded' WHERE id = :id", id=run["id"])

    run, token = job_token(None)
    claims = pyjwt.decode(token["Authorization"].split()[1], options={"verify_signature": False})
    assert claims["scopes"] == ["data-app:sync"]
    assert client.get("/api/own-groups", headers=token).status_code == 401
    assert data_app_jobs_repo().running_runs()[0]["id"] == run["id"]

    changed = client.patch(
        f"/api/admin/service-accounts/{plain['id']}", json={"job_scopes": ["write:service-problems"]}, headers=admin
    )
    assert changed.json()["job_scopes"] == ["write:service-problems"]
    _sql("UPDATE data_app_job_runs SET status = 'succeeded' WHERE id = :id", id=run["id"])
    run, token = job_token(granted["id"])
    assert client.get("/api/own-groups", headers=token).status_code == 200
    taken = client.patch(f"/api/admin/service-accounts/{granted['id']}", json={"job_scopes": []}, headers=admin)
    assert taken.json()["job_scopes"] == []
    assert client.get("/api/own-groups", headers=token).status_code == 401
    env["flags"]["data_app_jobs"] = False
    off = client.patch(f"/api/admin/service-accounts/{plain['id']}", json={"job_scopes": []}, headers=admin)
    assert (off.status_code, off.json()["detail"]["error"]) == (409, "data_app_jobs_disabled")


_RUN_JOB = """
workflow: sync-rules
goal: Start the row rule sync
trigger:
  schedule: every 15m
budget:
  usd: 1
  minutes: 9
do:
  - sync:
      call: app.run_job
      approval: none
      input:
        app: sync
        job: sync
"""


class _Crash(BaseException):
    pass


def _instance_job(env, monkeypatch, job_scopes=None, jobs=None, definition=_RUN_JOB):
    from src.workflows.actions import install_action_executors
    from tests.artifacts.fakes import FakeObjectStore

    install_action_executors()
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    client, admin = env["client"], env["admin"]
    env["flags"].update(agent_workflows=False, agent_workflows_engine=True)
    _deploy(env, jobs or [{**JOBS[0], "schedule": "manual"}, *JOBS[1:]])
    account = client.post(
        "/api/admin/service-accounts",
        json={"name": "Sync HR", "slug": "sync-hr", "job_scopes": job_scopes or []},
        headers=admin,
    )
    assert account.status_code == 201, account.text
    bound = client.patch(
        "/api/data-apps/sync", json={"data_identity": f"service_account:{account.json()['id']}"}, headers=admin
    )
    assert bound.status_code == 200, bound.text
    created = client.post("/api/workflows", json={"yaml": definition, "instance": True}, headers=admin)
    assert created.status_code == 201, created.text
    wf = created.json()["artifact_id"]
    granted = client.put(f"/api/workflows/{wf}/job-grant", json={"app": "sync", "job": "sync"}, headers=admin)
    assert granted.status_code == 200, granted.text
    activated = client.post(f"/api/workflows/{wf}/activation", json={}, headers=admin)
    assert activated.status_code == 200, activated.text
    return wf


_PARAMS = {"dry_run?": {"type": "bool", "help": "Report the changes, write nothing."}, "mode": ["full", "delta"]}


def test_a_job_gets_its_declared_params_from_a_run_by_hand_and_from_a_workflow(env, monkeypatch):
    from src.workflows.engine.coordinator import Coordinator
    from tests.db_pg.test_workflows_engine_pg import _fence

    refused = _deploy(env, [{**JOBS[0], "params": {"mode": ["full", "delta"]}}])["jobs"]
    assert refused["error"] == "job_params_required_on_schedule"
    with_params = _RUN_JOB.replace("        job: sync\n", "        job: sync\n        params:\n          mode: delta\n")
    wf = _instance_job(
        env, monkeypatch, jobs=[{**JOBS[0], "schedule": "manual", "params": _PARAMS}], definition=with_params
    )
    client, admin, owner, runner = env["client"], env["admin"], env["owner"], env["runner"]
    listed = client.get("/api/data-apps/sync/jobs", headers=owner).json()["data"][0]["params"]
    assert (list(listed["properties"]), listed["required"], listed["properties"]["dry_run"]) == (
        ["dry_run", "mode"],
        ["mode"],
        {"type": "boolean", "description": "Report the changes, write nothing."},
    )

    wrong = with_params.replace("mode: delta", "mode: weekly")
    saved = client.post("/api/workflows", json={"yaml": wrong, "instance": True}, headers=admin)
    assert saved.status_code == 422, saved.text
    assert "job_params_invalid" in saved.text and "weekly" in saved.text
    bare = client.post("/api/workflows", json={"yaml": _RUN_JOB, "instance": True}, headers=admin)
    assert bare.status_code == 201 and "job_param_missing" in bare.text, bare.text
    bare_id = bare.json()["artifact_id"]
    grant = client.put(f"/api/workflows/{bare_id}/job-grant", json={"app": "sync", "job": "sync"}, headers=admin)
    assert grant.status_code == 200, grant.text
    refused = client.post(f"/api/workflows/{bare_id}/activation", json={}, headers=admin)
    assert refused.status_code != 200 and "job_params_invalid" in refused.text, refused.text
    env["flags"]["agent_workflows"] = True
    personal = client.post("/api/workflows", json={"yaml": wrong}, headers=env["viewer"])
    env["flags"]["agent_workflows"] = False
    assert personal.status_code == 422 and "app_job_instance_only" in personal.text, personal.text
    assert "job_params_invalid" not in personal.text and "'full', 'delta'" not in personal.text

    for body in ({}, {"params": {"mode": "full", "extra": 1}}, {"params": {"mode": "full", "dry_run": "yes"}}):
        bad = client.post("/api/data-apps/sync/jobs/sync/runs", json=body, headers=owner)
        assert (bad.status_code, bad.json()["detail"]["error"]) == (422, "data_app_job_params_invalid")
    started = client.post(
        "/api/data-apps/sync/jobs/sync/runs", json={"params": {"mode": "full", "dry_run": True}}, headers=owner
    )
    assert started.status_code == 202, started.text
    run = started.json()
    container = runner.jobs[run["id"]]
    assert run["params"] == container["params"] == {"mode": "full", "dry_run": True}
    assert {k: v for k, v in container["spec"]["env"].items() if k.startswith("AGNES_JOB_PARAM")} == {
        "AGNES_JOB_PARAM_DRY_RUN": "true",
        "AGNES_JOB_PARAM_MODE": "full",
        "AGNES_JOB_PARAMS_FILE": "/data/params.json",
    }
    assert [p["param_names"] for _, p in _audit("data_app.job_run") if "param_names" in p] == [["dry_run", "mode"]]
    runner.exit(run["id"], 0, "dry run: 2 changes\n")
    _sweep()

    root = client.post(f"/api/workflows/{wf}/runs", json={}, headers=admin).json()["id"]
    assert not Coordinator(fence=_fence()).tick(root).done
    [job] = [r for r in runner.jobs.values() if r["spec"]["env"].get("AGNES_JOB_RUN_ID") != run["id"]]
    assert (job["params"], job["spec"]["env"]["AGNES_JOB_PARAM_MODE"]) == ({"mode": "delta"}, "delta")


def test_a_workflow_starts_its_granted_job_once_and_finds_it_again_after_a_crash(env, monkeypatch):
    from src.repositories import data_app_jobs_repo, workflow_engine_repo, workflow_job_links_pg
    from src.workflows.engine.coordinator import Coordinator
    from tests.db_pg.test_workflows_engine_pg import _fence

    wf = _instance_job(env, monkeypatch)
    client, admin, runner = env["client"], env["admin"], env["runner"]

    def start() -> str:
        started = client.post(f"/api/workflows/{wf}/runs", json={}, headers=admin)
        assert started.status_code in (200, 201, 202), started.text
        return started.json()["id"]

    def tick(root: str):
        return Coordinator(fence=_fence()).tick(root)

    def job_runs() -> list[dict]:
        return data_app_jobs_repo().list_runs(env["app_id"], "sync", limit=20)

    real_up = runner.job_up

    def up_then_crash(slug, run_id, spec, config_json, params_json="{}"):
        real_up(slug, run_id, spec, config_json, params_json)
        raise _Crash()

    monkeypatch.setattr(runner, "job_up", up_then_crash)
    root = start()
    with pytest.raises(_Crash):
        tick(root)
    monkeypatch.setattr(runner, "job_up", real_up)
    assert not tick(root).done
    [job] = job_runs()
    runner.exit(job["id"], 0, "pushed 3 rules\n")
    _sweep()
    assert tick(root).state == "succeeded"
    assert len(job_runs()) == 1
    [step] = [s for s in workflow_engine_repo().steps_for_root(root) if s["step_path"] == "sync"]
    assert (step["output"]["job_run_id"], step["output"]["status"]) == (job["id"], "succeeded")
    shown = client.get(f"/api/workflow-runs/{root}", headers=admin).json()["console"]["job_runs"][step["id"]]
    assert (shown["job_name"], shown["status"], shown["summary"]) == ("sync", "succeeded", "pushed 3 rules")
    assert shown["href"] == f"/apps/detail/sync?job=sync&job_run={job['id']}#jobs"
    [as_admin] = client.get("/api/data-apps/sync/jobs/sync/runs", headers=admin).json()["data"]
    assert (as_admin["started_by"], as_admin["started_by_workflow"]["run_id"]) == ("Workflow sync-rules", root)
    [as_owner] = client.get("/api/data-apps/sync/jobs/sync/runs", headers=env["owner"]).json()["data"]
    assert (as_owner["started_by"], as_owner["started_by_workflow"]) == ("A workflow", None)

    def crash_before_commit(conn, **kwargs):
        raise _Crash()

    real_insert = workflow_job_links_pg.insert_link_in
    monkeypatch.setattr(workflow_job_links_pg, "insert_link_in", crash_before_commit)
    second = start()
    with pytest.raises(_Crash):
        tick(second)
    monkeypatch.setattr(workflow_job_links_pg, "insert_link_in", real_insert)
    assert tick(second).state == "failed"
    assert len(job_runs()) == 1


def test_a_new_job_grant_lands_with_the_version_that_starts_it(env, monkeypatch):
    from src.workflows.job_grants import job_grant

    wf = _instance_job(env, monkeypatch)
    client, admin = env["client"], env["admin"]
    report = _RUN_JOB.replace("        job: sync\n", "        job: report\n")
    saved = client.post(f"/api/workflows/{wf}/versions", json={"yaml": report, "base_version": 1}, headers=admin)
    assert saved.status_code == 201, saved.text
    active = client.get(f"/api/workflows/{wf}", headers=admin).json()["active_activation_id"]

    def activate(job: str, headers: dict) -> object:
        body = {"version": 2, "job_grant": {"app": "sync", "job": job}, "expected_active_activation_id": active}
        return client.post(f"/api/workflows/{wf}/activation", json=body, headers=headers)

    assert activate("report", env["owner"]).status_code in (403, 404)
    unready = activate("sync", admin)
    assert unready.status_code == 422 and "job_not_granted" in unready.text, unready.text
    assert job_grant(wf)["job_name"] == "sync"
    switched = activate("report", admin)
    assert switched.status_code == 200, switched.text
    assert (switched.json()["version_number"], job_grant(wf)["job_name"]) == (2, "report")
    assert switched.json()["id"] in [params.get("with_activation") for _, params in _audit("workflow.job_grant")]


def test_an_instance_job_has_one_outage_then_escalates_without_hiding_other_problems(env, monkeypatch):
    from app.services.service_problems import EVENT_PREFIX, KIND
    from src.repositories import data_app_jobs_repo, notifications_inbox_repo
    from src.workflows import watcher
    from src.workflows.engine.coordinator import Coordinator
    from tests.db_pg.test_workflows_engine_pg import _fence

    wf = _instance_job(env, monkeypatch, ["write:service-problems"])
    client, admin, runner = env["client"], env["admin"], env["runner"]
    posts = []
    monkeypatch.setattr("app.services.sync_notifier._alert_webhook_url", lambda: "https://hooks.example/outages")
    monkeypatch.setattr("services.telegram_bot.sender.post_webhook", lambda url, body: posts.append(body))
    repo = data_app_jobs_repo()

    def open_items():
        return {
            item["id"]
            for item in client.get("/api/notifications", headers=admin).json()["items"]
            if item["kind"] == KIND and not item["resolved_at"]
        }

    def start():
        response = client.post(f"/api/workflows/{wf}/runs", json={}, headers=admin)
        assert response.status_code in (200, 201, 202), response.text
        root = response.json()["id"]
        assert not Coordinator(fence=_fence()).tick(root).done
        [run] = repo.running_runs(env["app_id"])
        token = runner.jobs[run["id"]]["config"]["dataApp"]["secrets"]["AGNES_TOKEN"]
        return root, run, _auth(token)

    def finish(root, run, code):
        runner.exit(run["id"], code, "failed: upstream_denied\n" if code else "synced\n")
        _sweep()
        state = Coordinator(fence=_fence()).tick(root).state
        watcher.sweep(datetime.now(UTC))
        return state

    baseline_problem = {"key": "role_member_left_out:baseline", "title": "A member was left out", "body": "object-id"}
    root, run, token = start()
    assert client.put("/api/service-problems", json={"problems": [baseline_problem]}, headers=token).status_code == 200
    assert finish(root, run, 0) == "succeeded"
    baseline = open_items()
    assert len(baseline) == 1 and len(posts) == 1

    failure = {"key": "run_failed:sync", "title": "Run failed", "body": "upstream_denied", "run_failure": True}
    for complete in (False, True):
        root, run, token = start()
        before_report = open_items()
        invalid = client.put("/api/service-problems", json={"problems": [failure | {"key": "Bad Key"}]}, headers=token)
        assert invalid.status_code == 422 and invalid.json()["detail"]["error"] == "service_problem_invalid"
        response = client.put(
            "/api/service-problems", json={"problems": [failure], "complete": complete}, headers=token
        )
        assert response.status_code == 200 and response.json()["handled"] == []
        assert open_items() >= before_report and len(open_items() - baseline) == 1 and len(posts) == 2
        assert finish(root, run, 1) == "failed"
        assert len(open_items() - baseline) == 1 and len(posts) == 2
        assert not notifications_inbox_repo().open_by_event_prefix(KIND, f"{EVENT_PREFIX}job:sync:")
    outage = open_items() - baseline
    prefix = f"{EVENT_PREFIX}workflow:{wf}:"
    outage_rows = notifications_inbox_repo().open_by_event_prefix(KIND, prefix)
    assert {row["event_key"] for row in outage_rows} == {prefix + "outage"}
    outage_items = [
        item for item in client.get("/api/notifications", headers=admin).json()["items"] if item["id"] in outage
    ]
    assert all("upstream_denied" in (item["body"] or "") for item in outage_items)

    future = datetime.now(UTC) + timedelta(minutes=61)
    watcher.sweep(future)
    assert len(open_items() - baseline) == 2 and len(posts) == 3
    escalated = open_items() - baseline
    watcher.sweep(future)
    assert open_items() - baseline == escalated and len(posts) == 3

    manual = client.post("/api/data-apps/sync/jobs/report/runs", headers=admin)
    assert manual.status_code == 202, manual.text
    manual_id = manual.json()["id"]
    manual_token = _auth(runner.jobs[manual_id]["config"]["dataApp"]["secrets"]["AGNES_TOKEN"])
    reported = client.put(
        "/api/service-problems", json={"problems": [failure], "job_run_id": run["id"]}, headers=manual_token
    )
    assert reported.status_code == 200 and reported.json()["new"] == [failure["key"]]
    assert len(open_items() - baseline - escalated) == 1 and len(posts) == 4
    assert client.put("/api/service-problems", json={"problems": []}, headers=manual_token).json()["handled"] == [
        failure["key"]
    ]
    assert open_items() == baseline | escalated and len(posts) == 4
    runner.exit(manual_id, 1, "failed independently\n")
    _sweep()
    assert len(open_items() - baseline - escalated) == 1 and len(posts) == 5
    manual_retry = client.post("/api/data-apps/sync/jobs/report/runs", headers=admin)
    assert manual_retry.status_code == 202, manual_retry.text
    runner.exit(manual_retry.json()["id"], 0, "done\n")
    _sweep()
    assert open_items() == baseline | escalated

    root, run, token = start()
    assert client.put("/api/service-problems", json={"problems": [baseline_problem]}, headers=token).status_code == 200
    assert finish(root, run, 0) == "succeeded"
    assert open_items() == baseline and len(posts) == 5
    handled = {
        item["id"]
        for item in client.get("/api/notifications", headers=admin).json()["items"]
        if item["id"] in escalated and item["resolved_at"]
    }
    assert handled == escalated and outage <= handled

    root, run, token = start()
    assert client.put("/api/service-problems", json={"problems": [failure]}, headers=token).status_code == 200
    assert len(open_items() - baseline) == 1 and len(posts) == 6
    assert finish(root, run, 0) == "succeeded"
    assert open_items() == baseline


@pytest.mark.parametrize("legacy", [False, True])
def test_pruning_a_workflow_run_does_not_reopen_its_retained_job_failure(env, monkeypatch, legacy):
    from app.services.service_problems import EVENT_PREFIX, KIND
    from src.db_pg import get_engine
    from src.repositories import (
        data_app_jobs_repo,
        notifications_inbox_repo,
        workflow_retention_repo,
        workflow_runs_repo,
    )
    from src.repositories.workflow_retention_pg import KEEP_NEWEST_PER_WORKFLOW
    from src.workflows import watcher
    from src.workflows.engine.coordinator import Coordinator
    from tests.db_pg.test_workflows_engine_pg import _fence

    wf = _instance_job(env, monkeypatch)
    client, admin, runner = env["client"], env["admin"], env["runner"]
    posts = []
    monkeypatch.setattr("app.services.sync_notifier._alert_webhook_url", lambda: "https://hooks.example/outages")
    monkeypatch.setattr("services.telegram_bot.sender.post_webhook", lambda url, body: posts.append(body))
    jobs = data_app_jobs_repo()

    def start():
        response = client.post(f"/api/workflows/{wf}/runs", json={}, headers=admin)
        assert response.status_code in (200, 201, 202), response.text
        return response.json()["id"]

    root = start()
    assert not Coordinator(fence=_fence()).tick(root).done
    [run] = jobs.running_runs(env["app_id"])
    if legacy:
        _sql(
            "UPDATE data_app_job_runs SET triggered_by = :origin WHERE id = :id",
            origin=f"workflow:{root}",
            id=run["id"],
        )
    runner.exit(run["id"], 1, "failed: upstream_denied\n")
    _sweep()
    assert Coordinator(fence=_fence()).tick(root).state == "failed"
    assert bool(notifications_inbox_repo().open_by_event_prefix(KIND, f"{EVENT_PREFIX}job:sync:")) is legacy
    with get_engine().connect() as conn:
        assert conn.execute(
            sa.text("SELECT 1 FROM workflow_job_links WHERE job_run_id = :id"), {"id": run["id"]}
        ).first()
    for _ in range(KEEP_NEWEST_PER_WORKFLOW):
        newer = start()
        workflow_runs_repo().request_cancel(newer)
        assert Coordinator(fence=_fence()).tick(newer).state == "cancelled"
    watcher.sweep(datetime.now(UTC))
    cutoff = datetime.now(UTC) + timedelta(days=1)
    workflow_retention_repo().prune_finished_runs(
        all_before=cutoff, instance_before=None, instance_owner_id=None, audit_before=cutoff
    )
    assert workflow_runs_repo().get(root) is None
    with get_engine().connect() as conn:
        assert not conn.execute(
            sa.text("SELECT 1 FROM workflow_job_links WHERE job_run_id = :id"), {"id": run["id"]}
        ).first()
    assert jobs.last_runs([env["app_id"]], finished_only=True)[(env["app_id"], "sync")]["id"] == run["id"]
    before_posts = len(posts)
    before_items = client.get("/api/notifications", headers=admin).json()["items"]
    before_generic = notifications_inbox_repo().open_by_event_prefix(KIND, f"{EVENT_PREFIX}job:sync:")
    env["flags"]["agent_workflows_engine"] = False
    manual = client.post("/api/data-apps/sync/jobs/report/runs", headers=env["owner"])
    assert manual.status_code == 202, manual.text
    runner.exit(manual.json()["id"], 0, "done\n")
    _sweep()
    assert notifications_inbox_repo().open_by_event_prefix(KIND, f"{EVENT_PREFIX}job:sync:") == before_generic
    assert client.get("/api/notifications", headers=admin).json()["items"] == before_items
    assert len(posts) == before_posts
    spoofed = client.post(
        "/api/data-apps/sync/jobs/sync/runs", json={"triggered_by": run["triggered_by"]}, headers=env["owner"]
    )
    assert spoofed.status_code == 202, spoofed.text
    assert spoofed.json()["triggered_by"] == "owner1"
    runner.exit(spoofed.json()["id"], 1, "manual failure\n")
    _sweep()
    assert notifications_inbox_repo().open_by_event_prefix(KIND, f"{EVENT_PREFIX}job:sync:")
    assert len(posts) == before_posts + (not legacy)


def _draft(env, jobs: object) -> dict:
    from src.data_apps.git_repos import resolve_ref

    _commit(env, {"agnes-config/jobs.json": json.dumps([JOBS[1]])})
    created = env["client"].post("/api/data-apps/sync/drafts", json={"branch": "feat"}, headers=env["owner"])
    assert created.status_code == 201, created.text
    _commit(env, {"agnes-config/jobs.json": jobs if isinstance(jobs, str) else json.dumps(jobs)}, branch="feat")
    return {"slug": "sync--feat", "head": resolve_ref("sync", "refs/heads/feat")}


def test_draft_job_runs_from_the_draft_head_as_the_owner(env):
    from src.repositories import access_token_repo, data_app_jobs_repo, data_apps_repo

    client, owner, runner = env["client"], env["owner"], env["runner"]
    draft = _draft(env, JOBS)
    draft_id = data_apps_repo().get_by_slug(draft["slug"])["id"]

    listed = client.get(f"/api/data-apps/{draft['slug']}/jobs", headers=owner).json()
    assert [(j["name"], j["schedule"], j["applies_after_publish"], j["next_run_at"]) for j in listed["data"]] == [
        ("sync", "every 15m", True, None),
        ("report", "manual", False, None),
    ]
    assert client.post(f"/api/data-apps/{draft['slug']}/jobs/nope/runs", headers=owner).status_code == 404
    assert client.post(f"/api/data-apps/{draft['slug']}/jobs/sync/runs", headers=env["viewer"]).status_code == 403

    started = client.post(f"/api/data-apps/{draft['slug']}/jobs/sync/runs", headers=owner)
    assert started.status_code == 202, started.text
    run = started.json()
    again = client.post(f"/api/data-apps/{draft['slug']}/jobs/sync/runs", headers=owner)
    assert (again.status_code, again.json()["detail"]["error"]) == (409, "data_app_job_running")

    container = runner.jobs[run["id"]]
    spec = container["spec"]
    assert (spec["env"]["AGNES_RUN_MODE"], spec["env"]["AGNES_JOB_SHA"]) == ("draft", draft["head"])
    assert spec["env"]["AGNES_APP_SLUG"] == draft["slug"]
    assert container["slug"] == draft["slug"]
    assert container["config"]["dataApp"]["git"]["repository"].endswith("/data-apps.git/sync")
    stored = data_app_jobs_repo().running_runs(draft_id)[0]
    assert stored["app_id"] == draft_id
    minted = access_token_repo().get_by_id(stored["credential_ids"][0])
    assert (minted["user_id"], minted["name"]) == ("owner1", f"data-app-job:{draft['slug']}")
    token = container["config"]["dataApp"]["secrets"]["AGNES_TOKEN"]
    assert client.get(f"/api/data-apps/{draft['slug']}/tables", headers=_auth(token)).status_code == 200

    runner.exit(run["id"], 0, "pushed 3 rows\n")
    _sweep()
    done = client.get(f"/api/data-apps/{draft['slug']}/jobs/sync/runs/{run['id']}", headers=owner).json()
    assert (done["status"], done["exit_code"], done["summary"]) == ("succeeded", 0, "pushed 3 rows")
    last = client.get(f"/api/data-apps/{draft['slug']}/jobs", headers=owner).json()["data"][0]["last_run"]
    assert last["id"] == run["id"]
    audited = [params for _, params in _audit("data_app.job_run") if params.get("outcome") == "started"]
    assert audited[-1]["draft"] is True
    assert data_app_jobs_repo().list_runs(env["app_id"], "sync", limit=5) == []

    env["flags"]["data_app_jobs"] = False
    off = client.post(f"/api/data-apps/{draft['slug']}/jobs/sync/runs", headers=owner)
    assert (off.status_code, off.json()["detail"]["error"]) == (409, "data_app_jobs_disabled")


def test_live_container_gets_agnes_run_mode_live(env):
    client, owner, runner = env["client"], env["owner"], env["runner"]
    _deploy(env, JOBS)
    run = client.post("/api/data-apps/sync/jobs/report/runs", headers=owner).json()
    assert runner.jobs[run["id"]]["spec"]["env"]["AGNES_RUN_MODE"] == "live"
    assert "draft" not in [params for _, params in _audit("data_app.job_run")][-1]


def test_draft_jobs_are_never_scheduled(env):
    from src.repositories import data_app_jobs_repo, data_apps_repo

    draft = _draft(env, JOBS)
    draft_id = data_apps_repo().get_by_slug(draft["slug"])["id"]
    assert _sweep()["started"] == 0
    assert env["runner"].jobs == {}
    assert data_app_jobs_repo().list_jobs(draft_id) == []
    broken = _draft_file_error(env)
    assert broken["jobs_file_error"] == "jobs_file_invalid_json"
    assert broken["data"] == []


def _draft_file_error(env) -> dict:
    _commit(env, {"agnes-config/jobs.json": "[{"}, branch="feat")
    return env["client"].get("/api/data-apps/sync--feat/jobs", headers=env["owner"]).json()


def test_a_draft_owned_by_a_service_account_refuses_to_run_and_mints_nothing(env):
    from src.repositories import access_token_repo, data_app_jobs_repo

    client, admin = env["client"], env["admin"]
    draft = _draft(env, JOBS)
    account = client.post("/api/admin/service-accounts", json={"name": "Sync HR", "slug": "sync-hr"}, headers=admin)
    assert account.status_code == 201, account.text
    account_id = account.json()["id"]
    _sql("UPDATE data_apps SET owner_user_id = :owner WHERE slug = :slug", owner=account_id, slug=draft["slug"])

    refused = client.post(f"/api/data-apps/{draft['slug']}/jobs/sync/runs", headers=admin)
    assert (refused.status_code, refused.json()["detail"]["error"]) == (409, "draft_owner_is_service_account")
    assert env["runner"].jobs == {}
    assert access_token_repo().list_for_user(account_id, include_revoked=False) == []
    assert data_app_jobs_repo().running_runs() == []
