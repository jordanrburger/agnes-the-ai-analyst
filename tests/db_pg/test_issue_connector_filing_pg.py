from __future__ import annotations

import pytest
import yaml

pytestmark = pytest.mark.pg_only

REPORTS = "/api/issue-connector/v1/reports"
COMMENTS = "/api/issue-connector/v1/comments"
RESOLVE = "/api/issue-connector/v1/resolve"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _features(tmp_path, monkeypatch, **flags: bool) -> None:
    from app import instance_config

    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "state" / "instance.yaml").write_text(yaml.dump({"features": flags}))
    monkeypatch.setattr(instance_config, "_instance_config", None)


@pytest.fixture
def env(state_backend, seeded_app_both, tmp_path, monkeypatch):
    if state_backend != "pg":
        pytest.skip("Issue Connectors need Postgres app-state")
    _features(tmp_path, monkeypatch, issue_connectors=True, issue_participants=True)
    s = seeded_app_both
    client, admin = s["client"], _auth(s["admin_token"])
    body = {"name": "The fake connector", "match_email_domains": ["test.com"]}
    created = client.post("/api/admin/issue-connectors", json=body, headers=admin)
    assert created.status_code == 201, created.text
    return {
        **s,
        "admin": admin,
        "token": _auth(created.json()["token"]["token"]),
        "connector": created.json()["connector"],
        "flags": lambda **f: _features(tmp_path, monkeypatch, **f),
    }


def _file(env, thread="T1", message="M1", poster=None, **extra):
    poster = poster or {"user_id": "U1", "name": "Ana Outside"}
    body = {"thread_ref": thread, "message_id": message, "poster": poster, "body": "The table is empty", **extra}
    return env["client"].post(REPORTS, json=body, headers=env["token"])


def _say(env, message, poster, thread="T1", text="Still broken"):
    body = {"thread_ref": thread, "message_id": message, "poster": poster, "body": text}
    return env["client"].post(COMMENTS, json=body, headers=env["token"])


def _detail(env, issue_id):
    r = env["client"].get(f"/api/issues/{issue_id}", headers=env["admin"])
    assert r.status_code == 200, r.text
    return r.json()


def test_an_external_reporter_files_and_replays_return_the_first_result(env, monkeypatch):
    import app.services.support_sender as sender
    from src.repositories import issue_reports_repo

    first = _file(env, context={"channel": "help", "connector": "spoofed"})
    assert first.status_code == 201, first.text
    report = first.json()["report"]
    again = _file(env, message="M1b", title="different")
    assert again.status_code == 200 and again.json()["replayed"] is True, again.text
    assert again.json()["report"]["id"] == report["id"] and again.json()["link_id"] == first.json()["link_id"]

    row = issue_reports_repo().get(report["id"])
    assert row["created_by"] == env["connector"]["service_account_id"] and row["created_by_email"] is None
    assert row["title"] == "The table is empty" and row["source_surface"] == "connector"
    sent: list[dict] = []
    monkeypatch.setattr(sender, "_post", lambda payload, *, op: sent.append(payload) or {"issue_key": "SUP-1"})
    assert sender.post_file(row).ok
    assert sent[0]["reporter"] == {"email": None}
    assert sent[0]["context"]["connector"] == "The fake connector" and sent[0]["context"]["channel"] == "help"

    said = _say(env, "M2", {"user_id": "U1", "name": "Ana Outside"})
    assert said.status_code == 201, said.text
    replay = _say(env, "M2", {"user_id": "U1", "name": "Ana Outside"}, text="edited")
    assert replay.status_code == 200 and replay.json() == {
        "comment_id": said.json()["comment_id"],
        "replayed": True,
        "echo": False,
        "verdict_applied": None,
    }

    queue = env["client"].get("/api/admin/issues", headers=env["admin"]).json()["data"]
    assert [(r["via"]["name"], r["external_reporter"]) for r in queue] == [
        ("The fake connector", {"name": "Ana Outside"})
    ]
    detail = _detail(env, report["id"])
    assert detail["via"]["name"] == "The fake connector"
    assert detail["external_reporter"] == {"name": "Ana Outside"}
    (comment,) = detail["comments"]
    assert comment["author_kind"] == "reporter" and comment["author_id"] is None
    assert comment["author_display_name"] == "Ana Outside" and comment["via"] == {"name": "The fake connector"}


def _group_with(name: str, *user_ids: str) -> str:
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=name, description="t", created_by="test")
    for user_id in user_ids:
        user_group_members_repo().add_member(user_id, group["id"], source="admin", added_by="test")
    return str(group["id"])


def _responders_on(env, monkeypatch, pick: str = "data", coordinators: bool = True) -> dict:
    from src.repositories import users_repo

    class _Picks:
        model = "instance-model"

        def extract_json(self, *_a, **_kw):
            return {"responder_id": pick, "confidence": 0.9, "reason": "fits"}

    for user_id, email in (("member1", "member@test.com"), ("other1", "other@test.com"), ("coord1", "coord@x.org")):
        users_repo().create(id=user_id, email=email, name=user_id)
    env["flags"](issue_connectors=True, issue_participants=True, issue_triage=True, issue_responders=True)
    monkeypatch.setattr("connectors.llm.create_extractor_from_env_or_config", lambda *_a, **_kw: _Picks())
    monkeypatch.setattr("src.issue_triage._extractor_cache", None)
    rubric = {
        "responders": [
            {
                "id": "data",
                "name": "Data team",
                "description": "Numbers.",
                "kind": "group",
                "group_id": _group_with("data-team", "member1"),
            },
        ],
        "coordinators_group_id": _group_with("coordinators", "coord1") if coordinators else None,
        "enabled": True,
    }
    r = env["client"].put("/api/admin/issue-triage/rubric", json=rubric, headers=env["admin"])
    assert r.status_code == 200, r.text
    return rubric


def test_each_poster_gets_the_identity_the_table_names(env, monkeypatch):
    from app.worker.kinds_issue_triage import run

    _responders_on(env, monkeypatch)
    filed = _file(env, thread="T2", poster={"user_id": "UA", "name": "Analyst", "email": "Analyst@TEST.com"})
    assert filed.status_code == 201, filed.text
    issue_id = filed.json()["report"]["id"]
    run({"issue_id": issue_id})
    detail = _detail(env, issue_id)
    assert detail["created_by"] == "analyst1" and detail["created_by_email"] == "analyst@test.com"
    assert detail["external_reporter"] is None and detail["triage"]["responder"]["id"] == "data"

    cases = [
        ({"user_id": "UA", "name": "Analyst", "email": "analyst@test.com"}, "reporter", "analyst1", "Analyst"),
        ({"user_id": "UR", "name": "Member", "email": "member@test.com"}, "admin", "member1", "member1"),
        ({"user_id": "UO", "name": "Other", "email": "other@test.com"}, "participant", "other1", "other1"),
        ({"user_id": "UB", "name": " Bo Outside "}, "participant", None, "Bo Outside"),
        ({"user_id": "UM", "name": "Admin", "email": "admin@test.com"}, "participant", "admin1", "Admin"),
        ({"user_id": "UX", "name": "Elsewhere", "email": "x@elsewhere.org"}, "participant", None, "Elsewhere"),
    ]
    for index, (poster, _kind, _author, _shown) in enumerate(cases):
        r = _say(env, f"C{index}", poster, thread="T2")
        assert r.status_code == 201, (poster, r.text)

    detail = _detail(env, issue_id)
    got = [(c["author_kind"], c["author_id"], c["author_display_name"]) for c in detail["comments"]]
    assert got == [(kind, author, shown) for _, kind, author, shown in cases]
    assert [p["user_id"] for p in detail["participants"]["people"]] == ["other1", "admin1"]

    blank = _say(env, "C8", {"user_id": "UB", "name": "   "}, thread="T2")
    assert blank.status_code == 400 and blank.json()["detail"]["error"] == "invalid_payload", blank.text
    neither = _say(env, "C9", {"user_id": "UB", "name": "Bo"}, thread=None)
    assert neither.status_code == 400 and neither.json()["detail"]["error"] == "invalid_payload", neither.text
    body = {"report_id": issue_id, "message_id": "C10", "poster": {"user_id": "UB", "name": "Bo"}, "body": "hi"}
    assert env["client"].post(COMMENTS, json=body, headers=env["token"]).status_code == 201
    unknown = _say(env, "C11", {"user_id": "UB", "name": "Bo"}, thread="T-none")
    assert unknown.status_code == 404 and unknown.json()["detail"]["error"] == "unknown_thread", unknown.text


def test_an_echo_is_answered_and_not_stored(env):
    import sqlalchemy as sa

    from src.db_pg import get_engine

    issue_id = _file(env).json()["report"]["id"]
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO issue_connector_messages (connector_id, external_message_id, issue_id, direction) "
                "VALUES (:c, 'OUT1', :i, 'out')"
            ),
            {"c": env["connector"]["id"], "i": issue_id},
        )
    echo = _say(env, "OUT1", {"user_id": "U1", "name": "Ana"})
    assert echo.status_code == 200 and echo.json()["echo"] is True, echo.text
    assert _detail(env, issue_id)["comments"] == []


def test_a_bad_payload_is_refused_with_the_connector_envelope(env):
    page = _file(env, page_url="https://example.com/x")
    assert page.status_code == 400 and page.json()["detail"]["error"] == "invalid_payload", page.text
    text = env["client"].post(REPORTS, content=b"thread_ref=T1", headers={**env["token"], "Content-Type": "text/plain"})
    assert text.status_code == 415, text.text
    assert _file(env, thread="T9", message="M9").status_code == 201
    taken = _file(env, thread="T10", message="M9")
    assert taken.status_code == 409 and taken.json()["detail"]["error"] == "message_id_taken", taken.text
    assert _file(env, thread="T11", message="M11").status_code == 201
    root = _say(env, "M9", {"user_id": "U1", "name": "Ana"}, thread="T9")
    assert root.status_code == 409 and root.json()["detail"]["error"] == "message_id_taken", root.text
    assert _say(env, "M12", {"user_id": "U1", "name": "Ana"}, thread="T9").status_code == 201
    elsewhere = _say(env, "M12", {"user_id": "U1", "name": "Ana"}, thread="T11")
    assert elsewhere.status_code == 409 and elsewhere.json()["detail"]["error"] == "message_id_taken", elsewhere.text
    big = env["client"].post(
        REPORTS,
        content=b"{" + b" " * (1024 * 1024) + b"}",
        headers={**env["token"], "Content-Type": "application/json"},
    )
    assert big.status_code == 413, big.text


def _overrun_earlier(connector_id: str, seconds: int) -> None:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE issue_connectors SET last_filing_overrun_at = now() - make_interval(secs => :s) WHERE id = :id"
            ),
            {"s": seconds, "id": connector_id},
        )


def _paused_alerts(connector_id: str) -> list:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return list(
            conn.execute(
                sa.text("SELECT resolution FROM notifications WHERE user_id = 'admin1' AND event_key = :k"),
                {"k": f"issue_connector_paused:{connector_id}"},
            ).scalars()
        )


def test_over_the_filing_cap_then_the_breaker(env):
    client, admin, connector_id = env["client"], env["admin"], env["connector"]["id"]
    base = f"/api/admin/issue-connectors/{connector_id}"
    patched = client.patch(base, json={"filing_cap_per_min": 1, "comment_cap_per_min": 1}, headers=admin)
    assert patched.status_code == 200, patched.text
    assert _file(env, thread="A", message="A").status_code == 201
    capped = _file(env, thread="B", message="B")
    assert capped.status_code == 429 and capped.json()["detail"]["error"] == "rate_limited", capped.text
    assert 1 <= int(capped.headers["Retry-After"]) <= 61
    assert _file(env, thread="C", message="C").status_code == 429
    assert client.get(base, headers=admin).json()["filing_paused_at"] is None

    _overrun_earlier(connector_id, 120)
    assert _file(env, thread="D", message="D").status_code == 429
    assert client.get(base, headers=admin).json()["filing_paused_at"] is not None
    held = _file(env, thread="E", message="E")
    assert held.status_code == 409 and held.json()["detail"]["error"] == "filing_paused", held.text
    assert _file(env, thread="A", message="A").status_code == 200

    assert _say(env, "X1", {"user_id": "U1", "name": "Ana"}, thread="A").status_code == 201
    over = _say(env, "X2", {"user_id": "U1", "name": "Ana"}, thread="A")
    assert over.status_code == 429 and "Retry-After" in over.headers, over.text

    assert _paused_alerts(connector_id) == [None]
    resumed = client.patch(base, json={"resume_filing": True}, headers=admin)
    assert resumed.json()["filing_paused_at"] is None
    assert _paused_alerts(connector_id) == ["Filing resumed"]
    from src.repositories import issue_connectors_repo

    _overrun_earlier(connector_id, 120)
    client.patch(base, json={"resume_filing": True}, headers=admin)
    assert _file(env, thread="F", message="F").status_code == 429
    assert issue_connectors_repo().get(connector_id)["filing_paused_at"] is None


def _resolve(env, actor, thread="T1"):
    return env["client"].post(
        RESOLVE, json={"thread_ref": thread, "actor": actor, "note": "Fixed"}, headers=env["token"]
    )


def test_only_a_responder_resolves_and_the_move_names_them(env, monkeypatch):
    import sqlalchemy as sa

    from app.worker.kinds_issue_triage import run
    from src.db_pg import get_engine

    _responders_on(env, monkeypatch)
    member = {"user_id": "UR", "name": "Member", "email": "member@test.com"}
    issue_id = _file(env).json()["report"]["id"]
    own_id = _file(env, thread="T2", message="M2", poster=member).json()["report"]["id"]
    run({"issue_id": issue_id})
    run({"issue_id": own_id})

    refused = [
        (member, "T2"),
        ({"user_id": "U1", "name": "Ana Outside"}, "T1"),
        ({"user_id": "UO", "name": "Other", "email": "other@test.com"}, "T1"),
    ]
    for actor, thread in refused:
        r = _resolve(env, actor, thread)
        assert r.status_code == 403 and r.json()["detail"]["error"] == "actor_cannot_resolve", (actor, r.text)

    done = _resolve(env, member)
    assert done.status_code == 200 and done.json()["report"]["status"] == "resolved", done.text
    again = _resolve(env, member)
    assert again.status_code == 409 and again.json()["detail"]["error"] == "already_resolved", again.text
    detail = _detail(env, issue_id)
    assert detail["resolved_by"] == "member@test.com" and detail["resolution_note"] == "Fixed"
    with get_engine().connect() as conn:
        move = conn.execute(
            sa.text("SELECT actor_id FROM issue_responder_moves WHERE issue_id = :i AND move = 'resolve'"),
            {"i": issue_id},
        ).scalar_one()
        audit = conn.execute(
            sa.text("SELECT user_id, params FROM audit_log WHERE resource = :i AND action LIKE 'issue.%resolved'"),
            {"i": issue_id},
        ).all()
    assert move == "member1"
    assert [(a.user_id, a.params["actor_user_id"]) for a in audit] == [
        (env["connector"]["service_account_id"], "member1")
    ]

    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE issue_reports SET external_key = 'SUP-1' WHERE id = :i"), {"i": issue_id})
    held = _resolve(env, member)
    assert held.status_code == 409 and held.json()["detail"]["error"] == "externally_managed", held.text


def test_a_matched_admin_acts_with_the_rights_of_a_non_admin(env, monkeypatch):
    from app.worker.kinds_issue_triage import run

    rubric = _responders_on(env, monkeypatch, pick="default", coordinators=False)
    admin = {"user_id": "UM", "name": "Admin", "email": "admin@test.com"}
    own = _file(env, thread="T3", message="M3", poster=admin)
    assert own.status_code == 201, own.text
    own_id = own.json()["report"]["id"]
    detail = _detail(env, own_id)
    assert detail["created_by"] == "admin1" and detail["created_by_email"] == "admin@test.com"
    assert _say(env, "C1", admin, thread="T3").status_code == 201

    issue_id = _file(env).json()["report"]["id"]
    run({"issue_id": issue_id})
    assert _detail(env, issue_id)["triage"]["responder"]["id"] == "default"
    assert _say(env, "C2", admin).status_code == 201
    refused = _resolve(env, admin)
    assert refused.status_code == 403 and refused.json()["detail"]["error"] == "actor_cannot_resolve", refused.text
    assert [(c["author_kind"], c["author_id"]) for c in _detail(env, own_id)["comments"]] == [("reporter", "admin1")]
    assert [(c["author_kind"], c["author_id"]) for c in _detail(env, issue_id)["comments"]] == [
        ("participant", "admin1")
    ]

    rubric["coordinators_group_id"] = _group_with("coordinators", "admin1")
    assert env["client"].put("/api/admin/issue-triage/rubric", json=rubric, headers=env["admin"]).status_code == 200
    assert _say(env, "C3", admin).json()["comment_id"]
    assert _detail(env, issue_id)["comments"][-1]["author_kind"] == "admin"
    done = _resolve(env, admin)
    assert done.status_code == 200 and done.json()["report"]["status"] == "resolved", done.text


def test_switched_off_every_new_route_answers_404(env):
    issue_id = _file(env).json()["report"]["id"]
    env["flags"](issue_connectors=False)
    assert _file(env, thread="T5", message="M5").status_code == 404
    assert _say(env, "M6", {"user_id": "U1", "name": "Ana"}).status_code == 404
    assert _resolve(env, {"user_id": "U1", "name": "Ana"}).status_code == 404
    detail = env["client"].get(f"/api/issues/{issue_id}", headers=env["admin"]).json()
    assert detail["via"] is None and detail["external_reporter"] is None
