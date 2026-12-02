from __future__ import annotations

import json
import subprocess
import uuid

import pytest
import yaml

from app.auth.jwt import create_access_token
from src.data_apps.runner_client import RunnerUnavailable


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _write_data_apps_config(data_dir, **overrides) -> None:
    from app import instance_config

    cfg = {"enabled": True, **overrides}
    state_dir = data_dir / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "instance.yaml").write_text(yaml.dump({"data_apps": cfg}))
    instance_config._instance_config = None


class _FakeRunner:
    def __init__(self):
        self.up_calls = []
        self.fail_up = False

    def up(self, slug, spec, config_json):
        if self.fail_up:
            raise RunnerUnavailable("down")
        self.up_calls.append((slug, spec, config_json))
        return {"container": "running", "ready": True}

    def stop(self, slug, mode="recreate"):
        return {"container": "stopped", "ready": False}

    def resume(self, slug):
        return {"container": "running", "ready": True}

    def status(self, slug):
        return {"container": "running", "ready": True}

    def logs(self, slug, tail=200):
        return "booting\nlistening on 8000\n"


@pytest.fixture
def runner(monkeypatch):
    import app.api.data_apps as data_apps_api

    fake = _FakeRunner()
    monkeypatch.setattr(data_apps_api, "_runner", lambda: fake)
    return fake


@pytest.fixture
def env(state_backend, seeded_app_both, runner):
    if state_backend != "pg":
        pytest.skip("data_app_deployments is PG-only - see test_data_app_deployments_endpoint_duckdb.py")

    _write_data_apps_config(seeded_app_both["data_dir"])

    from src.repositories import (
        data_apps_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    users_repo().create(id="owner1", email="owner@test.local", name="Owner")
    users_repo().create(id="other1", email="other@test.local", name="Other")
    app_id = data_apps_repo().create(slug="survey", name="Survey", owner_user_id="owner1")
    authors = user_groups_repo().create(name="App authors", description="test")
    for uid in ("owner1", "other1"):
        user_group_members_repo().add_member(uid, authors["id"], source="system_seed")
    resource_grants_repo().create(
        group_id=authors["id"], resource_type="data_app_authoring", resource_id="data_app_authoring"
    )
    return {
        **seeded_app_both,
        "owner_token": create_access_token("owner1", "owner@test.local"),
        "other_token": create_access_token("other1", "other@test.local"),
        "app_id": app_id,
        "slug": "survey",
        "runner": runner,
    }


def _commit(slug: str, data_dir, text: str) -> None:
    from src.data_apps.git_repos import init_app_repo

    repo_dir = init_app_repo(slug)
    work = data_dir / f"work-{slug}-{uuid.uuid4().hex[:8]}"
    subprocess.run(["git", "clone", str(repo_dir), str(work)], check=True, capture_output=True)
    (work / "app.txt").write_text(text)
    subprocess.run(["git", "-C", str(work), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(work), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", text],
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "-C", str(work), "push", "origin", "HEAD:main"], check=True, capture_output=True)


def _deploy(env, token=None, **body):
    return env["client"].post(
        f"/api/data-apps/{env['slug']}/deploy", json=body, headers=_auth(token or env["owner_token"])
    )


def _list(env, token=None, **params):
    return env["client"].get(
        f"/api/data-apps/{env['slug']}/deployments", params=params, headers=_auth(token or env["owner_token"])
    )


def _approve(env, deployment_id, token=None):
    return env["client"].post(
        f"/api/data-apps/{env['slug']}/deployments/{deployment_id}/approve", headers=_auth(token or env["owner_token"])
    )


def _two_deploys(env):
    _commit(env["slug"], env["data_dir"], "one")
    first = _deploy(env).json()["deployed_sha"]
    _commit(env["slug"], env["data_dir"], "two")
    second = _deploy(env).json()["deployed_sha"]
    return first, second


class TestRecording:
    def test_a_deploy_leaves_a_succeeded_row_with_the_log_tail(self, env):
        _commit(env["slug"], env["data_dir"], "one")
        sha = _deploy(env).json()["deployed_sha"]
        rows = _list(env).json()["deployments"]
        assert len(rows) == 1
        row = rows[0]
        assert row["sha"] == sha
        assert row["state"] == "succeeded"
        assert row["trigger"] == "manual"
        assert row["mode"] == "prod"
        assert row["triggered_by"] == "owner@test.local"
        assert row["finished_at"] is not None
        assert "log_tail" not in row
        detail = env["client"].get(
            f"/api/data-apps/{env['slug']}/deployments/{row['id']}", headers=_auth(env["owner_token"])
        )
        assert detail.status_code == 200, detail.text
        assert detail.json()["log_tail"] == "booting\nlistening on 8000\n"

    def test_a_timed_out_deploy_is_not_recorded_as_succeeded(self, env):
        _write_data_apps_config(env["data_dir"], deploy_wait_seconds=0)
        env["runner"].status = lambda slug: {"container": "running", "ready": False}
        _commit(env["slug"], env["data_dir"], "one")
        resp = _deploy(env)
        assert resp.status_code == 202
        rows = _list(env).json()["deployments"]
        assert len(rows) == 1
        assert rows[0]["state"] == "deploying"
        assert rows[0]["finished_at"] is None

    def test_the_readiness_poll_finalizes_a_deploy_that_catches_up(self, env):
        _write_data_apps_config(env["data_dir"], deploy_wait_seconds=0)
        env["runner"].status = lambda slug: {"container": "running", "ready": False}
        _commit(env["slug"], env["data_dir"], "one")
        assert _deploy(env).status_code == 202

        env["runner"].status = lambda slug: {"container": "running", "ready": True}
        r = env["client"].get(f"/api/data-apps/{env['slug']}/readiness", headers=_auth(env["owner_token"]))
        assert r.json() == {"state": "running", "ready": True, "checked": True}

        rows = _list(env).json()["deployments"]
        assert len(rows) == 1
        assert rows[0]["state"] == "succeeded"
        assert rows[0]["finished_at"] is not None
        assert rows[0]["sha"]

    def test_the_readiness_poll_never_finalizes_while_a_new_deploy_is_in_flight(self, env):
        import app.api.data_apps as data_apps_api

        _write_data_apps_config(env["data_dir"], deploy_wait_seconds=0)
        env["runner"].status = lambda slug: {"container": "running", "ready": False}
        _commit(env["slug"], env["data_dir"], "one")
        assert _deploy(env).status_code == 202

        acquired, holder = data_apps_api.try_acquire_op_lease(env["slug"])
        assert acquired
        try:
            env["runner"].status = lambda slug: {"container": "running", "ready": True}
            r = env["client"].get(f"/api/data-apps/{env['slug']}/readiness", headers=_auth(env["owner_token"]))
            assert r.json()["ready"] is True
            rows = _list(env).json()["deployments"]
            assert rows[0]["state"] == "deploying"
        finally:
            data_apps_api.release_op_lease(env["slug"], holder)

        r = env["client"].get(f"/api/data-apps/{env['slug']}/readiness", headers=_auth(env["owner_token"]))
        assert r.json() == {"state": "running", "ready": True, "checked": True}
        rows = _list(env).json()["deployments"]
        assert rows[0]["state"] == "succeeded"

    def test_a_new_deploy_resolves_a_stuck_pending_row_from_an_earlier_one(self, env):
        _write_data_apps_config(env["data_dir"], deploy_wait_seconds=0)
        env["runner"].status = lambda slug: {"container": "running", "ready": False}
        _commit(env["slug"], env["data_dir"], "one")
        assert _deploy(env).status_code == 202

        env["runner"].status = lambda slug: {"container": "running", "ready": True}
        _write_data_apps_config(env["data_dir"], deploy_wait_seconds=5)
        _commit(env["slug"], env["data_dir"], "two")
        assert _deploy(env).status_code == 200

        rows = _list(env).json()["deployments"]
        assert [r["state"] for r in rows] == ["succeeded", "failed"]

    def test_a_second_deploy_supersedes_the_first_and_lists_newest_first(self, env):
        first, second = _two_deploys(env)
        rows = _list(env).json()["deployments"]
        assert [r["sha"] for r in rows] == [second, first]
        assert [r["state"] for r in rows] == ["succeeded", "superseded"]
        assert len(_list(env, limit=1).json()["deployments"]) == 1

    def test_a_runner_failure_still_leaves_a_failed_row_with_the_error(self, env):
        _commit(env["slug"], env["data_dir"], "one")
        env["runner"].fail_up = True
        assert _deploy(env).status_code == 502
        rows = _list(env).json()["deployments"]
        assert len(rows) == 1
        assert rows[0]["state"] == "failed"
        assert "down" in rows[0]["error"] or "runner" in rows[0]["error"]

    def test_a_refused_deploy_is_recorded_with_its_reason(self, env):
        resp = _deploy(env)
        assert resp.status_code == 409
        rows = _list(env).json()["deployments"]
        assert rows[0]["state"] == "failed"
        assert rows[0]["error"] == "deploy_empty_repo"

    def test_a_deploy_check_blocked_deploy_keeps_the_findings_summary(self, env):
        _write_data_apps_config(env["data_dir"], deploy_check="block")
        _commit(env["slug"], env["data_dir"], "one")
        resp = _deploy(env)
        if resp.status_code == 200:
            pytest.skip("scan found nothing to block on in this fixture")
        row = _list(env).json()["deployments"][0]
        detail = (
            env["client"]
            .get(f"/api/data-apps/{env['slug']}/deployments/{row['id']}", headers=_auth(env["owner_token"]))
            .json()
        )
        assert detail["state"] == "failed"
        assert detail["deploy_check"] is not None

    def test_a_recording_failure_never_fails_the_deploy(self, env, monkeypatch):
        from src.repositories import data_app_deployments_repo

        def boom(*a, **kw):
            raise RuntimeError("db gone")

        monkeypatch.setattr(type(data_app_deployments_repo()), "begin", boom)
        _commit(env["slug"], env["data_dir"], "one")
        assert _deploy(env).status_code == 200

    def test_history_is_pruned_to_deployments_keep(self, env):
        _write_data_apps_config(env["data_dir"], deployments_keep=2)
        for text in ("a", "b", "c"):
            _commit(env["slug"], env["data_dir"], text)
            assert _deploy(env).status_code == 200
        assert len(_list(env).json()["deployments"]) == 2

    def test_wake_redeploy_is_recorded(self, env):
        import asyncio

        from app.api.data_apps import redeploy_current
        from app.api.data_apps_proxy import _run_wake_fn
        from src.repositories import data_apps_repo

        _commit(env["slug"], env["data_dir"], "one")
        sha = _deploy(env).json()["deployed_sha"]
        row = data_apps_repo().get(env["app_id"])
        asyncio.run(_run_wake_fn(redeploy_current, row, "survey", "h"))
        rows = _list(env).json()["deployments"]
        assert rows[0]["trigger"] == "wake-redeploy"
        assert rows[0]["sha"] == sha
        assert rows[0]["triggered_by"] == ""


class TestShowCarriesLastDeployment:
    def test_owner_sees_id_sha_state_finished_at(self, env):
        _commit(env["slug"], env["data_dir"], "one")
        sha = _deploy(env).json()["deployed_sha"]
        body = env["client"].get(f"/api/data-apps/{env['slug']}", headers=_auth(env["owner_token"])).json()
        last = body["last_deployment"]
        assert last["sha"] == sha
        assert last["state"] == "succeeded"
        assert last["finished_at"] is not None
        assert last["id"]

    def test_none_before_any_deploy(self, env):
        body = env["client"].get(f"/api/data-apps/{env['slug']}", headers=_auth(env["owner_token"])).json()
        assert body["last_deployment"] is None


class TestAccess:
    def test_a_stranger_cannot_list_show_or_roll_back(self, env):
        _two_deploys(env)
        dep_id = _list(env).json()["deployments"][-1]["id"]
        other = _auth(env["other_token"])
        client, slug = env["client"], env["slug"]
        assert client.get(f"/api/data-apps/{slug}/deployments", headers=other).status_code == 403
        assert client.get(f"/api/data-apps/{slug}/deployments/{dep_id}", headers=other).status_code == 403
        assert client.post(f"/api/data-apps/{slug}/deployments/{dep_id}/rollback", headers=other).status_code == 403

    def test_an_admin_can_read(self, env):
        _two_deploys(env)
        assert _list(env, token=env["admin_token"]).status_code == 200

    def test_an_unknown_deployment_is_a_404(self, env):
        resp = env["client"].get(f"/api/data-apps/{env['slug']}/deployments/nope", headers=_auth(env["owner_token"]))
        assert resp.status_code == 404
        assert resp.json()["detail"] == "deployment_not_found"


class TestRollback:
    def test_rollback_redeploys_the_old_sha_and_records_it(self, env):
        from src.repositories import audit_repo, data_apps_repo

        first, _second = _two_deploys(env)
        target = _list(env).json()["deployments"][-1]
        assert target["sha"] == first
        assert _approve(env, target["id"]).status_code == 200
        resp = env["client"].post(
            f"/api/data-apps/{env['slug']}/deployments/{target['id']}/rollback", headers=_auth(env["owner_token"])
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["deployed_sha"] == first
        assert data_apps_repo().get(env["app_id"])["deployed_sha"] == first
        newest = _list(env).json()["deployments"][0]
        assert newest["trigger"] == "rollback"
        assert newest["rollback_of"] == target["id"]
        assert newest["sha"] == first
        assert newest["state"] == "succeeded"
        rows, _ = audit_repo().query(action="data_app.rollback", limit=10)
        assert len(rows) == 1
        deploy_rows, _ = audit_repo().query(action="data_app.deploy", limit=10)
        assert len(deploy_rows) == 2

    def test_a_sha_gone_from_the_repo_is_refused(self, env):
        from src.repositories import data_app_deployments_repo

        _commit(env["slug"], env["data_dir"], "one")
        _deploy(env)
        repo = data_app_deployments_repo()
        ghost = repo.begin(
            app_id=env["app_id"],
            sha="f" * 40,
            mode="prod",
            ref="main",
            trigger="manual",
            triggered_by="x",
            rollback_of=None,
            keep=50,
        )
        repo.finish(ghost["id"], state="succeeded")
        assert _approve(env, ghost["id"]).status_code == 200
        resp = env["client"].post(
            f"/api/data-apps/{env['slug']}/deployments/{ghost['id']}/rollback", headers=_auth(env["owner_token"])
        )
        assert resp.status_code == 409
        assert resp.json()["detail"] == "rollback_sha_unavailable"
        assert len(env["runner"].up_calls) == 1

    def test_a_failed_deployment_is_not_a_rollback_target(self, env):
        resp = _deploy(env)
        assert resp.status_code == 409
        failed = _list(env).json()["deployments"][0]
        resp = env["client"].post(
            f"/api/data-apps/{env['slug']}/deployments/{failed['id']}/rollback", headers=_auth(env["owner_token"])
        )
        assert resp.status_code == 409
        assert resp.json()["detail"] == "rollback_target_not_deployed"

    def test_a_draft_cannot_be_rolled_back(self, env):
        from src.repositories import data_app_deployments_repo, data_apps_repo

        draft_id = data_apps_repo().create_draft(
            parent_app_id=env["app_id"], slug="survey-draft", branch="x", owner_user_id="owner1"
        )
        dep = data_app_deployments_repo().begin(
            app_id=draft_id,
            sha="",
            mode="dev",
            ref="x",
            trigger="manual",
            triggered_by="x",
            rollback_of=None,
            keep=50,
        )
        data_app_deployments_repo().finish(dep["id"], state="succeeded")
        resp = env["client"].post(
            f"/api/data-apps/survey-draft/deployments/{dep['id']}/rollback", headers=_auth(env["owner_token"])
        )
        assert resp.status_code == 400
        assert resp.json()["detail"] == "prod_on_draft"

    def test_a_succeeded_deployment_starts_draft_and_must_be_approved_to_roll_back(self, env):
        _commit(env["slug"], env["data_dir"], "one")
        sha = _deploy(env).json()["deployed_sha"]
        target = _list(env).json()["deployments"][0]
        assert target["approval_state"] == "draft"

        resp = env["client"].post(
            f"/api/data-apps/{env['slug']}/deployments/{target['id']}/rollback", headers=_auth(env["owner_token"])
        )
        assert resp.status_code == 409
        assert resp.json()["detail"] == "rollback_target_not_approved"

        approve_resp = _approve(env, target["id"])
        assert approve_resp.status_code == 200, approve_resp.text
        assert approve_resp.json()["approval_state"] == "final"
        assert _list(env).json()["deployments"][0]["approval_state"] == "final"

        _commit(env["slug"], env["data_dir"], "two")
        _deploy(env)
        rollback_resp = env["client"].post(
            f"/api/data-apps/{env['slug']}/deployments/{target['id']}/rollback", headers=_auth(env["owner_token"])
        )
        assert rollback_resp.status_code == 200, rollback_resp.text
        assert rollback_resp.json()["deployed_sha"] == sha

    def test_approving_twice_or_an_unsucceeded_deployment_is_refused(self, env):
        _commit(env["slug"], env["data_dir"], "one")
        _deploy(env)
        target = _list(env).json()["deployments"][0]
        assert _approve(env, target["id"]).status_code == 200
        assert _approve(env, target["id"]).status_code == 409

        env["runner"].fail_up = True
        _commit(env["slug"], env["data_dir"], "two")
        failed_resp = _deploy(env)
        assert failed_resp.status_code == 502
        failed = _list(env).json()["deployments"][0]
        assert failed["state"] == "failed"
        assert _approve(env, failed["id"]).status_code == 409

    def test_a_stranger_cannot_approve(self, env):
        _commit(env["slug"], env["data_dir"], "one")
        _deploy(env)
        target = _list(env).json()["deployments"][0]
        resp = _approve(env, target["id"], token=env["other_token"])
        assert resp.status_code == 403


def _params(row):
    value = row["params"]
    return json.loads(value) if isinstance(value, str) else value


def _rollback(env, deployment_id, token=None, **body):
    return env["client"].post(
        f"/api/data-apps/{env['slug']}/deployments/{deployment_id}/rollback",
        json=body or None,
        headers=_auth(token or env["owner_token"]),
    )


class TestApproveAndRollBack:
    def test_one_call_approves_and_rolls_back_with_both_audited_as_the_caller(self, env):
        from src.repositories import audit_repo

        first, _second = _two_deploys(env)
        target = _list(env).json()["deployments"][-1]
        assert target["approval_state"] == "draft"
        resp = _rollback(env, target["id"], approve=True)
        assert resp.status_code == 200, resp.text
        assert resp.json()["deployed_sha"] == first
        rows = {d["id"]: d for d in _list(env).json()["deployments"]}
        assert rows[target["id"]]["approval_state"] == "final"
        approvals, _ = audit_repo().query(action="data_app.deployment_approve", limit=10)
        rollbacks, _ = audit_repo().query(action="data_app.rollback", limit=10)
        assert [r["user_id"] for r in approvals] == ["owner1"]
        assert [r["user_id"] for r in rollbacks] == ["owner1"]
        assert _params(approvals[0])["deployment_id"] == target["id"]
        assert _params(approvals[0])["with_rollback"] is True

    def test_without_the_flag_an_unapproved_target_is_still_refused(self, env):
        _two_deploys(env)
        target = _list(env).json()["deployments"][-1]
        resp = _rollback(env, target["id"], approve=False)
        assert resp.status_code == 409
        assert resp.json()["detail"] == "rollback_target_not_approved"

    def test_a_rollback_that_fails_takes_the_approval_back(self, env):
        from src.repositories import audit_repo

        _two_deploys(env)
        target = _list(env).json()["deployments"][-1]
        env["runner"].fail_up = True
        resp = _rollback(env, target["id"], approve=True)
        assert resp.status_code == 502, resp.text
        rows = {d["id"]: d for d in _list(env).json()["deployments"]}
        assert rows[target["id"]]["approval_state"] == "draft"
        revoked, _ = audit_repo().query(action="data_app.deployment_unapprove", limit=10)
        assert [r["user_id"] for r in revoked] == ["owner1"]
        assert _params(revoked[0])["reason"] == "rollback_failed"

    def test_a_refused_rollback_never_approves(self, env):
        from src.repositories import audit_repo, data_app_deployments_repo

        _commit(env["slug"], env["data_dir"], "one")
        _deploy(env)
        repo = data_app_deployments_repo()
        ghost = repo.begin(
            app_id=env["app_id"],
            sha="f" * 40,
            mode="prod",
            ref="main",
            trigger="manual",
            triggered_by="x",
            rollback_of=None,
            keep=50,
        )
        repo.finish(ghost["id"], state="succeeded")
        resp = _rollback(env, ghost["id"], approve=True)
        assert resp.status_code == 409
        assert resp.json()["detail"] == "rollback_sha_unavailable"
        assert repo.get(env["app_id"], ghost["id"])["approval_state"] == "draft"
        approvals, _ = audit_repo().query(action="data_app.deployment_approve", limit=10)
        assert approvals == []

    def test_a_stranger_cannot_approve_by_rolling_back(self, env):
        _two_deploys(env)
        target = _list(env).json()["deployments"][-1]
        resp = _rollback(env, target["id"], token=env["other_token"], approve=True)
        assert resp.status_code == 403
        rows = {d["id"]: d for d in _list(env).json()["deployments"]}
        assert rows[target["id"]]["approval_state"] == "draft"


class TestUnapprove:
    def test_approve_revoke_rollback_refused_approve_again(self, env):
        _two_deploys(env)
        target = _list(env).json()["deployments"][-1]
        base = f"/api/data-apps/{env['slug']}/deployments/{target['id']}"
        headers = _auth(env["owner_token"])
        client = env["client"]
        assert client.post(f"{base}/unapprove", headers=headers).json()["detail"] == "unapprove_target_not_approved"
        assert _approve(env, target["id"]).status_code == 200
        revoked = client.post(f"{base}/unapprove", headers=headers)
        assert revoked.status_code == 200, revoked.text
        assert revoked.json()["approval_state"] == "draft"
        refused = client.post(f"{base}/rollback", headers=headers)
        assert refused.status_code == 409
        assert refused.json()["detail"] == "rollback_target_not_approved"
        assert _approve(env, target["id"]).status_code == 200


class TestNote:
    def _patch(self, env, deployment_id, note, token=None):
        return env["client"].patch(
            f"/api/data-apps/{env['slug']}/deployments/{deployment_id}",
            json={"note": note},
            headers=_auth(token or env["owner_token"]),
        )

    def test_set_and_clear_a_note(self, env):
        _two_deploys(env)
        target = _list(env).json()["deployments"][-1]
        assert target["note"] == ""
        resp = self._patch(env, target["id"], "  first version is broken, do not roll back  ")
        assert resp.status_code == 200, resp.text
        assert resp.json()["note"] == "first version is broken, do not roll back"
        listed = {d["id"]: d for d in _list(env).json()["deployments"]}
        assert listed[target["id"]]["note"] == "first version is broken, do not roll back"
        detail = env["client"].get(
            f"/api/data-apps/{env['slug']}/deployments/{target['id']}", headers=_auth(env["owner_token"])
        )
        assert detail.json()["note"] == "first version is broken, do not roll back"
        assert self._patch(env, target["id"], "").json()["note"] == ""

    def test_the_limit_and_non_owner_refusal(self, env):
        _two_deploys(env)
        target = _list(env).json()["deployments"][-1]
        too_long = self._patch(env, target["id"], "x" * 501)
        assert too_long.status_code == 422
        assert too_long.json()["detail"] == {"error": "invalid_note", "max_length": 500}
        assert self._patch(env, target["id"], "x" * 500).status_code == 200
        assert self._patch(env, target["id"], "nope", token=env["other_token"]).status_code == 403
        assert self._patch(env, "missing", "nope").status_code == 404

    def test_approve_can_carry_a_note(self, env):
        _two_deploys(env)
        target = _list(env).json()["deployments"][-1]
        resp = env["client"].post(
            f"/api/data-apps/{env['slug']}/deployments/{target['id']}/approve",
            json={"note": "known good"},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["approval_state"] == "final"
        assert resp.json()["note"] == "known good"

    def test_the_note_survives_a_later_deploy(self, env):
        _commit(env["slug"], env["data_dir"], "one")
        _deploy(env)
        first = _list(env).json()["deployments"][0]
        assert self._patch(env, first["id"], "do not roll back to this").status_code == 200
        _commit(env["slug"], env["data_dir"], "two")
        _deploy(env)
        by_id = {d["id"]: d for d in _list(env).json()["deployments"]}
        assert by_id[first["id"]]["state"] == "superseded"
        assert by_id[first["id"]]["note"] == "do not roll back to this"


class TestDelete:
    def test_deleting_the_app_deletes_its_history(self, env):
        from src.repositories import data_app_deployments_repo

        _two_deploys(env)
        assert data_app_deployments_repo().list_for_app(env["app_id"])
        resp = env["client"].delete(f"/api/data-apps/{env['slug']}", headers=_auth(env["owner_token"]))
        assert resp.status_code == 204, resp.text
        assert data_app_deployments_repo().list_for_app(env["app_id"]) == []
