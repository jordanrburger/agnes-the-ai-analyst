from __future__ import annotations

import yaml

from ._parity_sweep_util import build_seeded_client


def _client(tmp_path, monkeypatch, pg_engine):
    from app import instance_config

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    overlay = {"features": {"service_accounts_v2": True, "data_app_jobs": True}}
    (tmp_path / "state" / "instance.yaml").write_text(yaml.dump(overlay))
    instance_config._instance_config = None
    return client, {"Authorization": f"Bearer {admin_token}"}


def _job_token(client, admin, slug: str) -> dict:
    from app.api.tokens import CreateTokenRequest, mint_pat

    r = client.post("/api/admin/service-accounts", json={"name": slug, "slug": slug}, headers=admin)
    assert r.status_code == 201, r.text
    account = r.json()
    minted = mint_pat(
        account["id"],
        account["email"],
        CreateTokenRequest(name="job run", expires_in_days=1),
        scopes=["write:service-problems"],
    )
    return {"Authorization": f"Bearer {minted.token}"}


def _open_problems(client, admin) -> list[str]:
    r = client.get("/api/notifications", headers=admin)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    return sorted(
        i["title"].rsplit(" ", 1)[-1] for i in items if i["kind"] == "service_problem" and not i["resolved_at"]
    )


def _report(client, token, keys: list[str], complete: bool = True):
    problems = [{"key": key, "title": f"Problem {key}"} for key in keys]
    return client.put("/api/service-problems", json={"problems": problems, "complete": complete}, headers=token)


def test_a_job_tells_admins_once_per_outage_and_closes_what_it_no_longer_reports(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    posts: list[str] = []
    monkeypatch.setattr("app.services.sync_notifier._alert_webhook_url", lambda: "https://hooks.example/x")
    monkeypatch.setattr("services.telegram_bot.sender.post_webhook", lambda url, body: posts.append(body["text"]))
    job = _job_token(client, admin, "group-sync")
    other = _job_token(client, admin, "other-job")

    first = _report(client, job, ["run_failed", "table_skipped"])
    assert first.status_code == 200, first.text
    assert first.json()["new"] == ["run_failed", "table_skipped"]
    assert _report(client, job, ["run_failed", "table_skipped"]).json()["new"] == []
    assert len(posts) == 1

    baseline = {
        item["id"]
        for item in client.get("/api/notifications", headers=admin).json()["items"]
        if item["kind"] == "service_problem" and not item["resolved_at"]
    }
    members = ["role_member_left_out:a", "role_member_left_out:b"]
    expanded = ["run_failed", "table_skipped", *members]
    assert _report(client, job, expanded).json()["new"] == members
    assert len(posts) == 2
    assert all(key in posts[1] for key in members)
    assert not any(key in posts[1] for key in ["run_failed", "table_skipped"])
    opened = {
        item["id"]
        for item in client.get("/api/notifications", headers=admin).json()["items"]
        if item["kind"] == "service_problem" and not item["resolved_at"]
    }
    assert baseline <= opened
    member_ids = opened - baseline
    assert len(member_ids) == len(members)
    assert _report(client, job, expanded).json()["new"] == []
    assert len(posts) == 2
    assert _report(client, job, ["run_failed", "table_skipped"]).json()["handled"] == members
    closed = {
        item["id"]
        for item in client.get("/api/notifications", headers=admin).json()["items"]
        if item["id"] in member_ids and item["resolved_at"]
    }
    assert closed == member_ids
    assert len(posts) == 2

    assert _report(client, other, []).json() == {"open": [], "new": [], "handled": []}
    assert _report(client, job, [], complete=False).json()["handled"] == []
    assert _open_problems(client, admin) == ["run_failed", "table_skipped"]

    assert _report(client, job, ["table_skipped"]).json()["handled"] == ["run_failed"]
    assert _report(client, job, []).json()["handled"] == ["table_skipped"]
    assert _open_problems(client, admin) == []

    assert _report(client, job, ["run_failed"]).json()["new"] == ["run_failed"]
    assert len(posts) == 3

    assert _report(client, job, ["Bad Key"]).status_code == 422
    assert client.put("/api/service-problems", json={"problems": []}, headers=admin).status_code == 403
